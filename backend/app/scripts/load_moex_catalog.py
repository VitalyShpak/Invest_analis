"""Загрузка торговых инструментов и котировок из снимков ISS."""

from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.moex_iss import (
    FUND_BOARDS,
    FUND_SECURITY_TYPES,
    MOEXImportError,
    fetch_market_snapshot,
    iss_session,
    moex_base_url,
    snapshot_prices,
)
from app.services.sync_progress_reporter import SyncProgressReporter


SHARES = "/engines/stock/markets/shares/boards"
MARKETS = {
    "STOCK": (f"{SHARES}/TQBR/securities.json",),
    "BOND": ("/engines/stock/markets/bonds/securities.json",),
    "CURRENCY": ("/engines/currency/markets/selt/boards/CETS/securities.json",),
    "FUTURES": ("/engines/futures/markets/forts/securities.json",),
    "OPTIONS": ("/engines/futures/markets/options/securities.json",),
    "FUND": tuple(f"{SHARES}/{board}/securities.json" for board in FUND_BOARDS),
}

UPSERT = text("""
    INSERT INTO market_data (
        ticker, secid, name, isin, asset_class, last_price, open_price,
        prev_close, high_price, low_price, close_price, volume, currency,
        source, is_tradable, sector, country
    ) VALUES (
        :ticker, :ticker, :name, :isin, :asset_class, :last_price, :open_price,
        :prev_close, :high_price, :low_price, :close_price, :volume, :currency,
        'MOEX', true, :sector, 'RU'
    )
    ON CONFLICT (ticker) DO UPDATE SET
        secid = EXCLUDED.secid,
        name = EXCLUDED.name,
        isin = COALESCE(EXCLUDED.isin, market_data.isin),
        asset_class = EXCLUDED.asset_class,
        last_price = EXCLUDED.last_price,
        open_price = EXCLUDED.open_price,
        prev_close = COALESCE(EXCLUDED.prev_close, market_data.prev_close),
        high_price = EXCLUDED.high_price,
        low_price = EXCLUDED.low_price,
        close_price = EXCLUDED.close_price,
        volume = EXCLUDED.volume,
        currency = EXCLUDED.currency,
        sector = EXCLUDED.sector,
        source = 'MOEX',
        is_tradable = true,
        last_updated = CURRENT_TIMESTAMP
""")


def catalog_record(security: dict, quote: dict, asset_class: str) -> dict | None:
    fund_class = FUND_SECURITY_TYPES.get(security.get("SECTYPE"))
    if asset_class == "FUND":
        if not fund_class:
            return None
        asset_class = fund_class
    elif asset_class == "STOCK" and fund_class:
        return None

    prices = snapshot_prices(security, quote)
    if prices["last_price"] <= 0:
        return None

    ticker = security["SECID"]
    currency = security.get("CURRENCYID") or "RUB"
    return {
        "ticker": ticker,
        "name": (security.get("SECNAME") or security.get("SHORTNAME") or ticker)[:512],
        "isin": security.get("ISIN") or None,
        "asset_class": asset_class,
        "currency": "RUB" if currency == "SUR" else currency,
        "sector": security.get("BOARDID"),
        "prev_close": security.get("PREVLEGALCLOSEPRICE") or security.get("PREVPRICE"),
        "close_price": quote.get("CLOSEPRICE") or prices["last_price"],
        **prices,
    }


async def load_moex_catalog(
    asset_class: str, reporter: SyncProgressReporter | None = None,
) -> int:
    records_by_ticker = {}
    priorities = {}
    async with iss_session() as session:
        for path in MARKETS[asset_class]:
            for security, quote in await fetch_market_snapshot(session, moex_base_url() + path):
                record = catalog_record(security, quote, asset_class)
                if record is None:
                    continue
                ticker = record["ticker"]
                board = security.get("BOARDID", "")
                main_board = board in ("TQBR", "TQOB", "TQCB", "CETS", "RFUD", "ROPD")
                priority = (main_board, record["volume"])
                if ticker not in priorities or priority > priorities[ticker]:
                    priorities[ticker] = priority
                    records_by_ticker[ticker] = record

    records = list(records_by_ticker.values())
    if not records:
        raise MOEXImportError(f"MOEX ISS не вернул инструменты с котировками для {asset_class}")

    total = len(records)
    if reporter:
        reporter.progress(0, total, "запись в БД")
    async with AsyncSessionLocal() as db:
        for start in range(0, total, 500):
            batch = records[start:start + 500]
            await db.execute(UPSERT, batch)
            if reporter:
                reporter.progress(start + len(batch), total, "запись в БД")
        await db.commit()
    if reporter:
        reporter.progress(total, total, "сохранено")
    else:
        print(f"{asset_class}: сохранено {total} инструментов")
    return total
