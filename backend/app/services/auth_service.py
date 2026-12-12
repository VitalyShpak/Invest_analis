import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.user import User, RefreshToken
from app.models.portfolio import Portfolio
from app.utils.security import (
    get_password_hash,
    verify_password,
    create_access_token,
    create_refresh_token,
    decode_token,
)
from app.schemas.user import UserCreate, TokenResponse
from app.config import settings
from app.services.email_service import EmailService

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class AuthService:
    def __init__(self, db: AsyncSession, email_service: Optional[EmailService] = None):
        self.db = db
        self._email = email_service or EmailService()

    async def register(self, user_data: UserCreate) -> User:
        # Check if email exists
        result = await self.db.execute(
            select(User).where(User.email == user_data.email)
        )
        if result.scalar_one_or_none():
            raise ValueError("Email already registered")
        
        # Check if username exists
        result = await self.db.execute(
            select(User).where(User.username == user_data.username)
        )
        if result.scalar_one_or_none():
            raise ValueError("Username already taken")

        verification_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(
            hours=settings.EMAIL_VERIFICATION_EXPIRE_HOURS
        )
        
        # Create user (вход возможен только после подтверждения email)
        user = User(
            email=user_data.email,
            username=user_data.username,
            full_name=user_data.full_name,
            hashed_password=get_password_hash(user_data.password),
            is_verified=False,
            role="user",
            verification_token=verification_token,
            verification_token_expires=expires_at,
        )
        self.db.add(user)
        await self.db.flush()
        
        # Create default portfolio
        portfolio = Portfolio(
            user_id=user.id,
            name="Main Portfolio",
            description="Default portfolio",
            is_default=True,
        )
        self.db.add(portfolio)
        await self.db.commit()
        await self.db.refresh(user)

        sent = await self._email.send_registration_verification(user.email, verification_token)
        if settings.SMTP_HOST and not sent:
            print(
                "[verify-email] Ошибка SMTP — письмо не ушло. Проверьте лог выше, логин/пароль и порт. "
                f"Ссылка: {self._email.verification_link(verification_token)}",
                flush=True,
            )

        return user

    async def verify_email(self, token: str) -> User:
        result = await self.db.execute(
            select(User).where(User.verification_token == token)
        )
        user = result.scalar_one_or_none()
        if not user:
            raise ValueError("Неверная или устаревшая ссылка подтверждения")

        if user.verification_token_expires:
            exp = user.verification_token_expires
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp < datetime.now(timezone.utc):
                raise ValueError("Срок действия ссылки истёк. Запросите повторное письмо.")

        user.is_verified = True
        user.verification_token = None
        user.verification_token_expires = None
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def resend_verification_email(self, email: str) -> None:
        result = await self.db.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()
        if not user or user.is_verified:
            return

        token = secrets.token_urlsafe(32)
        user.verification_token = token
        user.verification_token_expires = datetime.now(timezone.utc) + timedelta(
            hours=settings.EMAIL_VERIFICATION_EXPIRE_HOURS
        )
        await self.db.commit()
        sent = await self._email.send_registration_verification(user.email, token)
        if settings.SMTP_HOST and not sent:
            print(
                "[verify-email] Повторная отправка: ошибка SMTP. "
                f"Ссылка: {self._email.verification_link(token)}",
                flush=True,
            )

    def _must_verify_email(self, user: User) -> bool:
        """Новые аккаунты с ожиданием подтверждения; старые записи без токена не блокируем."""
        return not user.is_verified and user.verification_token is not None
    
    async def login(self, email: str, password: str) -> TokenResponse:
        result = await self.db.execute(
            select(User).where(User.email == email)
        )
        user = result.scalar_one_or_none()
        
        if not user or not verify_password(password, user.hashed_password):
            raise ValueError("Invalid email or password")
        
        if not user.is_active:
            raise ValueError("Account is disabled")

        if self._must_verify_email(user):
            raise ValueError("Подтвердите email по ссылке из письма перед входом")
        
        # Generate tokens
        access_token = create_access_token({"sub": str(user.id)})
        refresh_token = create_refresh_token({"sub": str(user.id)})
        
        # Store refresh token
        await self._store_refresh_token(user.id, refresh_token)
        
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )
    
    async def refresh_tokens(self, refresh_token: str) -> TokenResponse:
        payload = decode_token(refresh_token)
        
        if payload.get("type") != "refresh":
            raise ValueError("Invalid token type")
        
        user_id = int(payload.get("sub"))

        result_user = await self.db.execute(select(User).where(User.id == user_id))
        user = result_user.scalar_one_or_none()
        if not user:
            raise ValueError("Invalid or expired refresh token")
        if not user.is_active:
            raise ValueError("Account is disabled")
        if self._must_verify_email(user):
            raise ValueError("Подтвердите email по ссылке из письма перед входом")
        
        # Verify refresh token exists in database
        result = await self.db.execute(
            select(RefreshToken).where(
                RefreshToken.token == refresh_token,
                RefreshToken.user_id == user_id,
                RefreshToken.expires_at > _utc_now(),
            )
        )
        stored_token = result.scalar_one_or_none()
        
        if not stored_token:
            raise ValueError("Invalid or expired refresh token")
        
        # Delete old refresh token
        await self.db.delete(stored_token)
        
        # Generate new tokens
        access_token = create_access_token({"sub": str(user_id)})
        new_refresh_token = create_refresh_token({"sub": str(user_id)})
        
        # Store new refresh token
        await self._store_refresh_token(user_id, new_refresh_token)
        
        return TokenResponse(
            access_token=access_token,
            refresh_token=new_refresh_token,
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )
    
    async def _store_refresh_token(self, user_id: int, token: str):
        expires_at = _utc_now() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
        refresh_token = RefreshToken(
            user_id=user_id,
            token=token,
            expires_at=expires_at,
        )
        self.db.add(refresh_token)
        await self.db.commit()
    
    async def request_password_reset(self, email: str) -> bool:
        result = await self.db.execute(
            select(User).where(User.email == email)
        )
        user = result.scalar_one_or_none()
        
        if not user:
            # Don't reveal if email exists
            return True
        
        # Generate reset token
        token = secrets.token_urlsafe(32)
        expires = _utc_now() + timedelta(hours=24)
        
        user.reset_token = token
        user.reset_token_expires = expires
        await self.db.commit()

        await self._email.send_password_reset(user.email, token)

        return True
    
    async def reset_password(self, token: str, new_password: str) -> bool:
        result = await self.db.execute(
            select(User).where(User.reset_token == token)
        )
        user = result.scalar_one_or_none()
        
        if not user or not user.reset_token_expires:
            raise ValueError("Invalid or expired reset token")
        if _as_utc_aware(user.reset_token_expires) < _utc_now():
            raise ValueError("Invalid or expired reset token")
        
        user.hashed_password = get_password_hash(new_password)
        user.reset_token = None
        user.reset_token_expires = None
        await self.db.commit()
        
        return True
    
    async def change_password(self, user_id: int, old_password: str, new_password: str) -> bool:
        result = await self.db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        
        if not user or not verify_password(old_password, user.hashed_password):
            raise ValueError("Invalid old password")
        
        user.hashed_password = get_password_hash(new_password)
        await self.db.commit()
        
        return True
    
    async def logout(self, user_id: int):
        # Delete all refresh tokens for user
        result = await self.db.execute(
            select(RefreshToken).where(RefreshToken.user_id == user_id)
        )
        tokens = result.scalars().all()
        
        for token in tokens:
            await self.db.delete(token)
        
        await self.db.commit()
