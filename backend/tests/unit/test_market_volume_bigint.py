import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from sqlalchemy import insert
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
from sqlalchemy.schema import CreateTable

from app.database import _ensure_market_volume_bigint
from app.models.market_data import MarketData


class MarketVolumeTest(unittest.IsolatedAsyncioTestCase):
    def test_postgres_binds_large_volume_as_bigint(self):
        # Значение из реального сбоя синхронизации: больше максимума int32.
        volume = 2_548_800_000
        dialect = PGDialect_asyncpg()
        statement = insert(MarketData).values(ticker="TEST", name="Test", volume=volume)
        compiled = statement.compile(dialect=dialect)
        self.assertIn("::BIGINT", str(compiled))
        self.assertEqual(compiled.params["volume"], volume)
        self.assertIn("volume BIGINT", str(CreateTable(MarketData.__table__).compile(dialect=dialect)))

    async def test_existing_integer_column_is_widened(self):
        result = Mock()
        result.scalar_one_or_none.return_value = "integer"
        conn = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), execute=AsyncMock(return_value=result))
        await _ensure_market_volume_bigint(conn)
        self.assertEqual(conn.execute.await_count, 2)
        self.assertIn("ALTER COLUMN volume TYPE BIGINT", str(conn.execute.call_args.args[0]))

    async def test_already_bigint_does_not_repeat_table_alter(self):
        result = Mock()
        result.scalar_one_or_none.return_value = "bigint"
        conn = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), execute=AsyncMock(return_value=result))
        await _ensure_market_volume_bigint(conn)
        self.assertEqual(conn.execute.await_count, 1)

    async def test_non_postgres_database_is_untouched(self):
        conn = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"), execute=AsyncMock())
        await _ensure_market_volume_bigint(conn)
        conn.execute.assert_not_awaited()
