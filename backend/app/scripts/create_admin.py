"""Первый технический администратор: python -m app.scripts.create_admin."""
import argparse
import asyncio
from getpass import getpass

from sqlalchemy import select, or_

from app.database import AsyncSessionLocal, engine
from app.models import User, AdminAudit
from app.schemas.admin import AdminUserCreate
from app.utils.security import get_password_hash


async def create(data):
    try:
        async with AsyncSessionLocal() as db:
            async with db.begin():
                existing = await db.scalar(select(User).where(or_(
                    User.email == str(data.email), User.username == data.username)))
                if existing:
                    raise ValueError("Email или имя уже заняты. Существующий аккаунт не изменён.")
                user = User(email=str(data.email), username=data.username, role="admin",
                            hashed_password=get_password_hash(data.password),
                            is_active=True, is_verified=True)
                db.add(user)
                await db.flush()
                db.add(AdminAudit(actor_id=user.id, actor_username=user.username,
                                  target_user_id=user.id, action="admin.bootstrap",
                                  changes={"role": "admin"}))
        print("Администратор создан. Войдите по указанному email на /login.")
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="Создание технического администратора")
    parser.add_argument("--email", required=True)
    parser.add_argument("--username", required=True)
    args = parser.parse_args()
    password = getpass("Пароль администратора (8–72 байта UTF-8): ")
    if password != getpass("Повторите пароль: "):
        parser.exit(1, "Пароли не совпадают\n")
    if len(password.encode("utf-8")) > 72:
        parser.exit(1, "Пароль превышает ограничение bcrypt (72 байта)\n")
    try:
        data = AdminUserCreate(email=args.email, username=args.username, password=password)
        asyncio.run(create(data))
    except ValueError:
        parser.exit(1, "Не удалось создать администратора: проверьте уникальность email/имени и длину пароля (от 8 символов).\n")


if __name__ == "__main__":
    main()
