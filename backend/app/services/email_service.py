"""Отправка писем через SMTP — отдельный сервис от слоя аутентификации."""
import asyncio
import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import TYPE_CHECKING, Optional

from app.config import settings

if TYPE_CHECKING:
    from app.config import Settings

logger = logging.getLogger(__name__)


class EmailService:
    """Сервис почты: подключение к SMTP и шаблоны системных писем."""

    def __init__(self, config: Optional["Settings"] = None):
        self._cfg = config if config is not None else settings

    def verification_link(self, token: str) -> str:
        base = self._cfg.FRONTEND_URL.rstrip("/")
        return f"{base}/verify-email?token={token}"

    async def send_message(
        self,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: Optional[str] = None,
    ) -> bool:
        """Произвольное письмо. True, если отправка по SMTP прошла; без SMTP_HOST — False."""
        if not self._cfg.SMTP_HOST:
            if self._cfg.DEBUG:
                logger.info("SMTP_HOST не задан — письмо не отправлено. Текст:\n%s", text_body)
            return False

        cfg = self._cfg

        def _sync_send() -> None:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = cfg.SMTP_FROM
            msg["To"] = to_email
            msg.attach(MIMEText(text_body, "plain", "utf-8"))
            if html_body:
                msg.attach(MIMEText(html_body, "html", "utf-8"))
            if cfg.SMTP_USE_SSL:
                with smtplib.SMTP_SSL(
                    cfg.SMTP_HOST, cfg.SMTP_PORT, timeout=30, context=ssl.create_default_context()
                ) as server:
                    if cfg.SMTP_USER:
                        server.login(cfg.SMTP_USER, cfg.SMTP_PASSWORD)
                    server.sendmail(cfg.SMTP_FROM, [to_email], msg.as_string())
            else:
                with smtplib.SMTP(cfg.SMTP_HOST, cfg.SMTP_PORT, timeout=30) as server:
                    if cfg.SMTP_USE_TLS:
                        server.starttls(context=ssl.create_default_context())
                    if cfg.SMTP_USER:
                        server.login(cfg.SMTP_USER, cfg.SMTP_PASSWORD)
                    server.sendmail(cfg.SMTP_FROM, [to_email], msg.as_string())

        try:
            await asyncio.to_thread(_sync_send)
            return True
        except Exception:
            logger.exception("Ошибка отправки письма на %s", to_email)
            return False

    async def send_registration_verification(self, email: str, token: str) -> bool:
        """Письмо подтверждения регистрации. True только если реально ушло по SMTP."""
        link = self.verification_link(token)
        subject = "Подтверждение регистрации"
        text = (
            "Здравствуйте.\n\n"
            "Для завершения регистрации перейдите по ссылке:\n"
            f"{link}\n\n"
            "Если вы не регистрировались, проигнорируйте это письмо.\n"
        )
        html = (
            "<p>Здравствуйте.</p>"
            "<p>Для завершения регистрации нажмите на ссылку:</p>"
            f'<p><a href="{link}">{link}</a></p>'
            "<p>Если вы не регистрировались, проигнорируйте это письмо.</p>"
        )
        sent = await self.send_message(email, subject, text, html)
        if not self._cfg.SMTP_HOST:
            print(
                "[verify-email] SMTP не настроен (пустой SMTP_HOST в .env) — письмо не отправляется. "
                f"Ссылка для {email}: {link}",
                flush=True,
            )
            if self._cfg.DEBUG:
                logger.info("Ссылка подтверждения для %s: %s", email, link)
            return False
        return sent

    def password_reset_link(self, token: str) -> str:
        base = self._cfg.FRONTEND_URL.rstrip("/")
        return f"{base}/forgot-password?token={token}"

    async def send_password_reset(self, email: str, token: str) -> bool:
        """Письмо со ссылкой и токеном сброса пароля."""
        link = self.password_reset_link(token)
        subject = "Сброс пароля"
        text = (
            "Здравствуйте.\n\n"
            f"Для сброса пароля откройте ссылку в браузере:\n{link}\n\n"
            f"Или на странице восстановления вставьте токен:\n{token}\n\n"
            "Если вы не запрашивали сброс, проигнорируйте письмо.\n"
        )
        html = (
            "<p>Здравствуйте.</p>"
            f'<p><a href="{link}">Сбросить пароль</a></p>'
            f"<p>Или скопируйте токен: <code>{token}</code></p>"
            "<p>Если вы не запрашивали сброс, проигнорируйте письмо.</p>"
        )
        sent = await self.send_message(email, subject, text, html)
        if not self._cfg.SMTP_HOST:
            print(f"[password-reset] SMTP выкл. Ссылка для {email}: {link}", flush=True)
            if self._cfg.DEBUG:
                logger.info("Сброс пароля (SMTP выкл.) %s -> %s", email, link)
            return False
        return sent
