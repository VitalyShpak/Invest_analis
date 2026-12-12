"""Обновление курсов спот-рынка MOEX. Запуск: python -m app.scripts.load_moex_currency_rates."""

import asyncio
from datetime import datetime, time, timezone
import re
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.moex_iss import MOEXImportError, fetch_market_snapshot, iss_session, moex_base_url, snapshot_prices
from app.services.sync_progress_reporter import SyncProgressReporter


async def load_moex_currency_rates(reporter: SyncProgressReporter | None = None):
    url = moex_base_url() + "/engines/currency/markets/selt/boards/CETS/securities.json"
    async with iss_session() as session:
        snapshot = await fetch_market_snapshot(session, url)

    records = {}
    priorities = {}
    for security, quote in snapshot:
        secid = security["SECID"]
        # TOD/TOM — спот. СВОП, фьючерсы и фиксинги имеют отдельные цены.
        settlement = re.search(r"(TOD|TOM)$", secid)
        base, counter = security.get("FACEUNIT"), security.get("CURRENCYID")
        if not settlement or not base or not counter or base == counter:
            continue
        rate = snapshot_prices(security, quote)["last_price"]
        if rate <= 0:
            continue

        priority = (bool(quote.get("LAST")), settlement[0] == "TOM")
        pair = f"{base}/{counter}"
        if pair in priorities and priority <= priorities[pair]:
            continue
        priorities[pair] = priority
        traded_at = None
        if quote.get("LAST") and quote.get("SYSTIME"):
            traded_at = datetime.fromisoformat(quote["SYSTIME"]).replace(tzinfo=ZoneInfo("Europe/Moscow"))
        elif security.get("PREVDATE"):
            traded_at = datetime.combine(datetime.fromisoformat(security["PREVDATE"]).date(), time.min, timezone.utc)
        records[pair] = {
            "pair_code": pair, "secid": secid, "board": security["BOARDID"],
            "base_currency": base, "quote_currency": counter, "rate": rate,
            "source": "MOEX", "traded_at": traded_at,
        }

    if not records:
        raise MOEXImportError("MOEX ISS не вернул курсы валют спот-рынка CETS")

    async with AsyncSessionLocal() as db:
        await db.execute(
            text(
                """
                INSERT INTO currency_pair_rates (
                    pair_code, secid, board, base_currency, quote_currency, rate, source, traded_at
                ) VALUES (
                    :pair_code, :secid, :board, :base_currency, :quote_currency, :rate, :source, :traded_at
                )
                ON CONFLICT (pair_code) DO UPDATE SET
                    secid = EXCLUDED.secid,
                    board = EXCLUDED.board,
                    base_currency = EXCLUDED.base_currency,
                    quote_currency = EXCLUDED.quote_currency,
                    rate = EXCLUDED.rate,
                    source = EXCLUDED.source,
                    traded_at = EXCLUDED.traded_at,
                    updated_at = CURRENT_TIMESTAMP
                """
            ),
            list(records.values()),
        )
        await db.commit()
    if reporter:
        reporter.progress(len(records), len(records), "сохранено")
    else:
        print(f"[FX] Сохранено курсов: {len(records)}")


if __name__ == "__main__":
    asyncio.run(load_moex_currency_rates())
