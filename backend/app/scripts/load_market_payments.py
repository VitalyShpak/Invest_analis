#!/usr/bin/env python
"""
Загрузка дивидендов и купонов/амортизаций из MOEX по инструментам из market_data.

Берёт из БД только:
- акции (asset_class = stock) -> dividends endpoint
- облигации (asset_class = bond) -> bondization endpoint (coupons + amortizations)

Запуск:
docker exec -e PYTHONPATH=/app investment-backend-1 python app/scripts/load_market_payments.py
"""

import asyncio
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.moex_iss import MOEXImportError, fetch_iss_json, iss_rows, iss_session, moex_base_url, next_iss_offset
from app.services.sync_progress_reporter import SyncProgressReporter
from app.models.market_data import MarketData
from app.models.payments import Currency, Payment, PaymentType
from app.models.portfolio import AssetClass


REQUEST_DELAY_SECONDS = 0.25
logger = logging.getLogger(__name__)


def parse_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


async def fetch_dividend_rows(session, ticker: str) -> list[dict] | None:
    url = f"{moex_base_url()}/securities/{quote(ticker, safe='')}/dividends.json?iss.meta=off"
    payload = await fetch_iss_json(session, url, missing_ok=True)
    if "dividends" not in payload:
        return None
    return iss_rows(payload, "dividends")


async def fetch_bond_payments(session, ticker: str) -> list[tuple[PaymentType, dict]]:
    url = (
        f"{moex_base_url()}/statistics/engines/stock/markets/bonds/bondization/"
        f"{quote(ticker, safe='')}.json?from=2020-01-01&iss.meta=off"
        "&iss.only=coupons,amortizations,coupons.cursor,amortizations.cursor"
    )
    start = 0
    rows = []
    while True:
        payload = await fetch_iss_json(session, f"{url}&start={start}", missing_ok=True)
        if not payload:
            return rows
        offsets = []
        for table, kind in (("coupons", PaymentType.COUPON), ("amortizations", PaymentType.AMORTIZATION)):
            rows.extend((kind, row) for row in iss_rows(payload, table))
            offset = next_iss_offset(payload, table)
            if offset is not None and offset > start:
                offsets.append(offset)
        if not offsets:
            return rows
        start = min(offsets)
        await asyncio.sleep(REQUEST_DELAY_SECONDS)


async def ensure_currency(db, code: str) -> None:
    result = await db.execute(select(Currency).where(Currency.code == code))
    currency = result.scalar_one_or_none()
    if currency is None:
        db.add(Currency(code=code, name=code, symbol=code))
        await db.flush()


async def get_tickers_from_market_data(db) -> Tuple[List[Tuple[int, str, str]], List[Tuple[int, str, str]]]:
    stocks_result = await db.execute(
        select(MarketData.id, MarketData.ticker, MarketData.name).where(MarketData.asset_class == AssetClass.STOCK)
    )
    bonds_result = await db.execute(
        select(MarketData.id, MarketData.ticker, MarketData.name).where(MarketData.asset_class == AssetClass.BOND)
    )
    stocks = stocks_result.all()
    bonds = bonds_result.all()
    return stocks, bonds


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _values_only_text(row_dict: Dict[str, Any]) -> str:
    """
    Convert MOEX payload to text containing only field values (no field names).
    """
    values = [str(v) for v in row_dict.values() if v is not None and str(v).strip() != ""]
    return " | ".join(values)


async def upsert_dividend(
    db, market_data_id: int, ticker: str, instrument_name: str, row_dict: Dict[str, Any],
    payment_type: PaymentType = PaymentType.DIVIDEND,
) -> str:
    record_date = parse_date(row_dict.get("registryclosedate"))
    payment_date = parse_date(row_dict.get("paymentdate"))
    declared_date = parse_date(row_dict.get("declareddate"))
    value = _to_float(row_dict.get("value"))
    if value == 0 or record_date is None:
        return "skipped"

    currency = (row_dict.get("currencyid") or "RUB").upper()
    await ensure_currency(db, currency)

    result = await db.execute(
        select(Payment).where(
            Payment.payment_type == payment_type,
            Payment.ticker == ticker,
            Payment.record_date == record_date,
        )
    )
    existing = result.scalar_one_or_none()

    extra_data = _values_only_text(row_dict)

    if existing:
        existing.market_data_id = market_data_id
        existing.payment_date = payment_date
        existing.declared_date = declared_date
        existing.value = value
        existing.gross_value = _to_float(row_dict.get("value_rub"), default=0.0) or None
        existing.currency = currency
        existing.instrument_name = instrument_name or ticker
        existing.extra_data = extra_data
        return "updated"

    db.add(
        Payment(
            payment_type=payment_type,
            market_data_id=market_data_id,
            ticker=ticker,
            instrument_name=instrument_name or ticker,
            payment_date=payment_date,
            record_date=record_date,
            declared_date=declared_date,
            value=value,
            gross_value=_to_float(row_dict.get("value_rub"), default=0.0) or None,
            currency=currency,
            extra_data=extra_data,
        )
    )
    return "inserted"


async def upsert_coupon_or_amortization(
    db,
    market_data_id: int,
    ticker: str,
    instrument_name: str,
    row_dict: Dict[str, Any],
    payment_type: PaymentType,
) -> str:
    row_dict = {key.lower(): value for key, value in row_dict.items()}
    date_field = "coupondate" if payment_type == PaymentType.COUPON else "amortdate"
    payment_date = parse_date(row_dict.get(date_field))
    value = _to_float(row_dict.get("value"))
    if value == 0 or payment_date is None:
        return "skipped"

    currency = (row_dict.get("faceunit") or "RUB").upper()
    await ensure_currency(db, currency)

    result = await db.execute(
        select(Payment).where(
            Payment.payment_type == payment_type,
            Payment.ticker == ticker,
            Payment.payment_date == payment_date,
        )
    )
    existing = result.scalar_one_or_none()

    extra_data = _values_only_text(row_dict)
    common_fields = {
        "market_data_id": market_data_id,
        "instrument_name": instrument_name or ticker,
        "payment_date": payment_date,
        "record_date": parse_date(row_dict.get("recorddate")),
        "value": value,
        "gross_value": _to_float(row_dict.get("value_rub")) or None,
        "value_percent": _to_float(row_dict.get("valueprc")) or None,
        "currency": currency,
        "extra_data": extra_data,
    }

    if payment_type == PaymentType.COUPON:
        start_date = parse_date(row_dict.get("startdate"))
        common_fields["coupon_period"] = row_dict.get("couponperiod") or (
            (payment_date - start_date).days if start_date else None
        )
    elif payment_type == PaymentType.AMORTIZATION:
        common_fields["amortization_size"] = value
        common_fields["remaining_nominal"] = _to_float(row_dict.get("facevalue")) or None

    if existing:
        for field, val in common_fields.items():
            setattr(existing, field, val)
        return "updated"

    db.add(Payment(payment_type=payment_type, ticker=ticker, **common_fields))
    return "inserted"


async def load_dividends_for_stocks(
    db,
    http_session,
    stocks: List[Tuple[int, str, str]],
    reporter: Optional[SyncProgressReporter] = None,
    payment_type: PaymentType = PaymentType.DIVIDEND,
) -> Dict[str, int]:
    stats = {"inserted": 0, "updated": 0, "skipped": 0, "with_data": 0, "without_data": 0, "unavailable": 0}
    n = len(stocks)

    for idx, (market_data_id, ticker, name) in enumerate(stocks, start=1):
        if reporter:
            reporter.progress(idx - 1, n, ticker)
        elif n:
            print(f"[{idx}/{n}] {ticker}...", end=" ")
        rows = await fetch_dividend_rows(http_session, ticker)
        if rows is None:
            stats["unavailable"] += 1
            detail = f"{ticker} — таблица выплат недоступна"
        elif not rows:
            stats["without_data"] += 1
            detail = f"{ticker} — нет выплат"
        else:
            stats["with_data"] += 1
            for row in rows:
                result = await upsert_dividend(db, market_data_id, ticker, name or ticker, row, payment_type)
                stats[result] += 1
            await db.commit()
            detail = f"{ticker} — обработано выплат {len(rows)}"
        if reporter:
            reporter.progress(idx, n, detail)
        else:
            print(detail)
        await asyncio.sleep(REQUEST_DELAY_SECONDS)

    if stats["unavailable"]:
        raise MOEXImportError(
            f"Публичный ISS не вернул таблицу dividends для {stats['unavailable']} из {n} инструментов. "
            f"Добавлено выплат {stats['inserted']}, обновлено {stats['updated']}."
        )
    return stats


async def load_coupon_and_amort_for_bonds(
    db,
    http_session,
    bonds: List[Tuple[int, str, str]],
    reporter: Optional[SyncProgressReporter] = None,
) -> Dict[str, int]:
    stats = {"inserted": 0, "updated": 0, "skipped": 0, "with_data": 0, "without_data": 0}
    n = len(bonds)

    for idx, (market_data_id, ticker, name) in enumerate(bonds, start=1):
        if reporter:
            reporter.progress(idx - 1, n, ticker)
        elif n:
            print(f"[bonds {idx}/{n}] {ticker}...", end=" ")
        rows = await fetch_bond_payments(http_session, ticker)
        if not rows:
            stats["without_data"] += 1
            if not reporter:
                print("no rows")
            await asyncio.sleep(REQUEST_DELAY_SECONDS)
            continue

        stats["with_data"] += 1

        for kind, row in rows:
            result = await upsert_coupon_or_amortization(
                db, market_data_id, ticker, name or ticker, row, kind
            )
            stats[result] += 1

        await db.commit()
        if not reporter:
            print(f"{len(rows)} выплат")
        if reporter:
            reporter.progress(idx, n, ticker)
        await asyncio.sleep(REQUEST_DELAY_SECONDS)

    return stats


async def run_stock_dividends_sync(reporter: Optional[SyncProgressReporter] = None) -> Dict[str, int]:
    async with AsyncSessionLocal() as db:
        await ensure_currency(db, "RUB")
        await ensure_currency(db, "USD")
        await ensure_currency(db, "EUR")
        await db.commit()

        stocks, _ = await get_tickers_from_market_data(db)
        if not stocks:
            if reporter:
                reporter.progress(0, 0, "нет акций в market_data")
            return {}

        async with iss_session() as http_session:
            return await load_dividends_for_stocks(db, http_session, stocks, reporter)


async def run_bond_coupons_sync(reporter: Optional[SyncProgressReporter] = None) -> Dict[str, int]:
    async with AsyncSessionLocal() as db:
        await ensure_currency(db, "RUB")
        await ensure_currency(db, "USD")
        await ensure_currency(db, "EUR")
        await db.commit()

        _, bonds = await get_tickers_from_market_data(db)
        if not bonds:
            if reporter:
                reporter.progress(0, 0, "нет облигаций в market_data")
            return {}

        async with iss_session() as http_session:
            return await load_coupon_and_amort_for_bonds(db, http_session, bonds, reporter)


async def run_payment_imports(*loaders) -> None:
    errors = []
    for load in loaders:
        try:
            print(f"{load.__name__}: {await load()}")
        except Exception as exc:
            errors.append(str(exc))
            logger.exception("Ошибка импорта выплат в %s", load.__name__)
    if errors:
        raise MOEXImportError(" · ".join(errors))


async def main() -> None:
    await run_payment_imports(run_stock_dividends_sync, run_bond_coupons_sync)


if __name__ == "__main__":
    asyncio.run(main())
