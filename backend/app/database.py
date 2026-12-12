from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import settings

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def _ensure_user_email_verification_columns(conn: AsyncConnection) -> None:
    """create_all не добавляет колонки в уже существующую таблицу users — только для PostgreSQL."""
    if "postgresql" not in settings.DATABASE_URL.lower():
        return
    for stmt in (
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS verification_token VARCHAR(255)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS verification_token_expires TIMESTAMP WITH TIME ZONE",
        "CREATE INDEX IF NOT EXISTS ix_users_verification_token ON users (verification_token)",
    ):
        await conn.execute(text(stmt))


async def _ensure_market_volume_bigint(conn: AsyncConnection) -> None:
    """Расширяем старую колонку без потери данных; повторно ALTER не выполняется."""
    if conn.dialect.name != "postgresql":
        return
    result = await conn.execute(text("""
        SELECT data_type FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'market_data' AND column_name = 'volume'
    """))
    if result.scalar_one_or_none() in ("smallint", "integer"):
        await conn.execute(text("ALTER TABLE market_data ALTER COLUMN volume TYPE BIGINT"))


async def init_db():
    import app.models  # noqa: F401 — регистрация всех моделей в Base.metadata (в т.ч. security_daily_prices)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _ensure_market_volume_bigint(conn)
        await _ensure_user_email_verification_columns(conn)
        # Совместимое обновление существующей PostgreSQL БД без потери пользователей.
        if "postgresql" in settings.DATABASE_URL.lower():
            await conn.execute(text("ALTER TABLE market_data ADD COLUMN IF NOT EXISTS isin VARCHAR(12)"))
            await conn.execute(text("ALTER TABLE market_data ADD COLUMN IF NOT EXISTS secid VARCHAR(50)"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_market_data_isin ON market_data (isin)"))
            await conn.execute(text(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(16) NOT NULL DEFAULT 'user'"
            ))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_role ON users (role)"))
            await conn.execute(text("""
                DO $$ BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                                   WHERE conname = 'ck_users_role' AND conrelid = 'users'::regclass) THEN
                        ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK (role IN ('user', 'admin'));
                    END IF;
                END $$
            """))
