"""Проверки повторного импорта на схеме из текущих ORM-моделей."""

import unittest

from sqlalchemy import create_engine, text

from app.database import Base
import app.models  # noqa: F401
from app.scripts.load_moex_catalog import UPSERT, catalog_record


class MoexUpsertSchemaTest(unittest.TestCase):
    def test_import_preserves_instrument_id_and_metadata(self):
        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        security = {
            "SECID": "SBMX", "BOARDID": "TQBR", "SECTYPE": "J", "ISIN": "RU000A0ZZH92",
            "SECNAME": "Биржевой фонд", "CURRENCYID": "SUR", "PREVPRICE": 16.243,
        }
        self.assertIsNone(catalog_record(security, {}, "STOCK"))
        params = catalog_record(security, {"VOLTODAY": 2_548_800_000}, "FUND")
        self.assertEqual(params["last_price"], 16.243)
        self.assertEqual(params["asset_class"], "FUND")
        self.assertEqual(params["currency"], "RUB")

        with engine.begin() as conn:
            conn.execute(UPSERT, params)
            instrument_id = conn.scalar(text("SELECT id FROM market_data"))
            conn.execute(text("UPDATE market_data SET company_description = 'Описание', last_updated = '2000-01-01'"))
            conn.execute(UPSERT, {**params, "isin": None, "last_price": 17.12})
            row = conn.execute(text("SELECT * FROM market_data")).one()
            self.assertEqual(row.id, instrument_id)
            self.assertEqual(row.isin, "RU000A0ZZH92")
            self.assertEqual(row.company_description, "Описание")
            self.assertEqual(row.last_price, 17.12)
            self.assertEqual(row.volume, 2_548_800_000)
            self.assertGreater(str(row.last_updated), "2000-01-02")
