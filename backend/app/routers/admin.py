"""Техническое администрирование. Все операции требуют актуальной роли из БД."""
import asyncio
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from redis.asyncio import Redis
from sqlalchemy import select, func, or_, delete, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import User, RefreshToken, Portfolio, MarketData, Payment, AdminAudit
from app.schemas.admin import AdminSyncScheduleUpdate, AdminUserCreate, AdminUserUpdate, UserPage, AuditPage
from app.schemas.user import UserResponse
from app.services import scheduled_data_sync_service as sync
from app.services.sync_progress_reporter import get_moex_sync_progress_snapshot
from app.utils.security import get_admin_user, get_password_hash

router = APIRouter(prefix="/admin", tags=["Administration"], dependencies=[Depends(get_admin_user)])


def record(db, actor, action, target=None, changes=None):
    db.add(AdminAudit(actor_id=actor.id, actor_username=actor.username,
                      target_user_id=target, action=action, changes=changes or {}))


@router.get("/overview")
async def overview(db: AsyncSession = Depends(get_db)):
    async def count(model, *conditions):
        return await db.scalar(select(func.count()).select_from(model).where(*conditions))

    # Одна AsyncSession не допускает параллельных SQL-запросов.
    counts = {
        "users": await count(User),
        "active_users": await count(User, User.is_active.is_(True)),
        "unverified_users": await count(User, User.is_verified.is_(False)),
        "admins": await count(User, User.role == "admin"),
        "portfolios": await count(Portfolio),
        "instruments": await count(MarketData),
        "payments": await count(Payment),
    }
    latest = await db.scalar(select(func.max(MarketData.last_updated)))
    redis_ok = False
    client = Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    try:
        redis_ok = bool(await asyncio.wait_for(client.ping(), timeout=3))
    except Exception:
        pass
    finally:
        await client.aclose()
    hour, minute = sync.get_nightly_sync_time()
    return {
        "counts": counts,
        "last_market_update": latest,
        "services": {"database": True, "redis": redis_ok, "smtp_configured": bool(settings.SMTP_HOST)},
        "sync_enabled": await sync.get_nightly_sync_enabled(db),
        "sync_at": f"{hour:02d}:{minute:02d}",
        "sync": sync.get_manual_sync_status(),
        "progress": get_moex_sync_progress_snapshot(),
    }


@router.get("/users", response_model=UserPage)
async def list_users(
    q: str = Query("", max_length=100),
    role: Optional[Literal["user", "admin"]] = None,
    active: Optional[bool] = None,
    verified: Optional[bool] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    conditions = []
    if q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(or_(User.username.ilike(f"%{escaped}%", escape="\\"),
                              User.email.ilike(f"%{escaped}%", escape="\\")))
    if role is not None:
        conditions.append(User.role == role)
    if active is not None:
        conditions.append(User.is_active == active)
    if verified is not None:
        conditions.append(User.is_verified == verified)
    total = await db.scalar(select(func.count()).select_from(User).where(*conditions))
    items = (await db.scalars(select(User).where(*conditions).order_by(User.id.desc())
                             .offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/users", response_model=UserResponse, status_code=201)
async def create_user(
    data: AdminUserCreate, actor: User = Depends(get_admin_user), db: AsyncSession = Depends(get_db),
):
    user = User(email=str(data.email), username=data.username, full_name=data.full_name,
                hashed_password=get_password_hash(data.password), role=data.role,
                is_active=True, is_verified=True)
    db.add(user)
    try:
        await db.flush()
        if user.role == "user":
            db.add(Portfolio(user_id=user.id, name="Main Portfolio", is_default=True))
        record(db, actor, "user.created", user.id, {"role": user.role, "username": user.username})
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Email или имя пользователя уже заняты")
    await db.refresh(user)
    return user


@router.patch("/users/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: int, data: AdminUserUpdate, actor: User = Depends(get_admin_user),
    db: AsyncSession = Depends(get_db),
):
    # Сериализуем изменения администраторов, чтобы параллельные запросы
    # не могли отключить двух последних администраторов одновременно.
    admins = (await db.scalars(select(User).where(User.role == "admin")
                               .order_by(User.id).with_for_update().execution_options(populate_existing=True))).all()
    await db.refresh(actor)
    if actor.role != "admin" or not actor.is_active or not actor.is_verified:
        raise HTTPException(403, "Доступ к администрированию отозван")
    target = await db.scalar(select(User).where(User.id == user_id).with_for_update()
                             .execution_options(populate_existing=True))
    if not target:
        raise HTTPException(404, "Пользователь не найден")
    updates = data.model_dump(exclude_unset=True)
    removing_access = (updates.get("role", target.role) != "admin"
                       or not updates.get("is_active", target.is_active)
                       or not updates.get("is_verified", target.is_verified))
    if target.id == actor.id and removing_access:
        raise HTTPException(409, "Нельзя отозвать собственный доступ к администрированию")
    if target.role == "admin" and target.is_active and target.is_verified and removing_access:
        if not any(u.id != target.id and u.is_active and u.is_verified for u in admins):
            raise HTTPException(409, "Нельзя отключить последнего подтверждённого администратора")
    changes = {key: {"before": getattr(target, key), "after": value}
               for key, value in updates.items() if getattr(target, key) != value}
    for key, value in updates.items():
        setattr(target, key, value)
    if updates.get("is_verified"):
        target.verification_token = None
        target.verification_token_expires = None
    elif updates.get("is_verified") is False:
        # Неподтверждённый аккаунт не должен попасть под допуск старых записей без токена.
        target.verification_token = secrets.token_urlsafe(32)
        target.verification_token_expires = datetime.now(timezone.utc) + timedelta(
            hours=settings.EMAIL_VERIFICATION_EXPIRE_HOURS
        )
    if changes:
        await db.execute(delete(RefreshToken).where(RefreshToken.user_id == target.id))
        record(db, actor, "user.updated", target.id, changes)
    await db.commit()
    await db.refresh(target)
    return target


@router.get("/audit", response_model=AuditPage)
async def audit(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    total = await db.scalar(select(func.count()).select_from(AdminAudit))
    items = (await db.scalars(select(AdminAudit).order_by(AdminAudit.id.desc())
                             .offset((page - 1) * page_size).limit(page_size))).all()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/sync", status_code=202)
async def start_sync(actor: User = Depends(get_admin_user), db: AsyncSession = Depends(get_db)):
    # Сначала фиксируем намерение; при ошибке БД фоновая задача не стартует.
    record(db, actor, "sync.requested")
    await db.commit()
    started, _ = sync.schedule_manual_full_sync()
    if not started:
        raise HTTPException(409, "Синхронизация уже выполняется")
    return {"detail": "Синхронизация запущена"}


@router.get("/sync")
async def sync_status():
    return {"job": sync.get_manual_sync_status(), "progress": get_moex_sync_progress_snapshot()}


@router.put("/sync/schedule")
async def update_sync_schedule(
    data: AdminSyncScheduleUpdate,
    actor: User = Depends(get_admin_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(text("""
        INSERT INTO data_sync_schedule (id, enabled) VALUES (1, :enabled)
        ON CONFLICT (id) DO UPDATE SET enabled = EXCLUDED.enabled
    """), {"enabled": data.enabled})
    record(db, actor, "sync.schedule_updated", changes={"enabled": data.enabled})
    await db.commit()
    return {"enabled": data.enabled}
