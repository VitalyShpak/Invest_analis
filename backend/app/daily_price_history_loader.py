"""
Загрузка дневной истории цен с MOEX ISS в таблицу security_daily_prices.

Используется скриптами load_daily_prices_*.py.
Прогресс в stdout: одна строка «Загружено: N / M» (обработано тикеров / всего).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

import aiohttp
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.moex_iss import MOEXImportError, fetch_iss_json, iss_session, moex_base_url, next_iss_offset
from app.models.market_data import MarketData
from app.models.portfolio import AssetClass
from app.models.security_daily_price import SecurityDailyPrice


def _engine_market_for_class(ac: AssetClass) -> Optional[Tuple[str, str]]:
    """Движок/рынок MOEX ISS для дневной истории."""
    m: Dict[AssetClass, Tuple[str, str]] = {
        AssetClass.STOCK: ("stock", "shares"),
        AssetClass.ETF: ("stock", "shares"),
        AssetClass.FUND: ("stock", "shares"),
        AssetClass.BOND: ("stock", "bonds"),
        AssetClass.FUTURES: ("futures", "forts"),
        AssetClass.OPTIONS: ("futures", "options"),
        AssetClass.CURRENCY: ("currency", "selt"),
        AssetClass.COMMODITY: ("stock", "shares"),
        AssetClass.CRYPTO: ("stock", "shares"),
    }
    return m.get(ac)


def _parse_trade_date(raw: Any) -> Optional[date]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if " " in s or "T" in s:
        s = s.replace("T", " ")[:10]
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _col_index(columns: List[str]) -> Dict[str, int]:
    return {str(c): i for i, c in enumerate(columns)}


def _parse_row_to_bar(columns: List[str], row: List[Any]) -> Optional[Dict[str, Any]]:
    if not columns or not row:
        return None
    ci = _col_index(columns)
    di = ci.get("TRADEDATE", ci.get("DATE", 0))
    if di >= len(row):
        return None
    td = _parse_trade_date(row[di])
    if td is None:
        return None

    def f(name: str, *alts: str) -> Optional[float]:
        for k in (name,) + alts:
            i = ci.get(k)
            if i is not None and i < len(row):
                v = row[i]
                if v is None or v == "":
                    continue
                try:
                    return float(Decimal(str(v)))
                except Exception:
                    try:
                        return float(v)
                    except Exception:
                        continue
        return None

    close = f("CLOSE", "LEGALCLOSEPRICE", "ADMITTEDQUOTE")
    open_ = f("OPEN")
    high = f("HIGH")
    low = f("LOW")
    if close is None:
        close = open_
    if close is None:
        return None

    vol_i = ci.get("VOLUME")
    volume = None
    if vol_i is not None and vol_i < len(row) and row[vol_i] is not None:
        try:
            volume = int(float(row[vol_i]))
        except (TypeError, ValueError):
            volume = None

    return {
        "trade_date": td,
        "open_price": open_,
        "high_price": high,
        "low_price": low,
        "close_price": close,
        "volume": volume,
    }


async def fetch_moex_daily_bars(
    session: aiohttp.ClientSession,
    base_url: str,
    engine: str,
    market: str,
    secid: str,
    date_from: str,
    date_to: str,
    page_size: int = 100,
) -> List[Dict[str, Any]]:
    """Все дневные бары за период (пагинация start)."""
    sec = quote(secid.upper(), safe="")
    out: List[Dict[str, Any]] = []
    start = 0
    while True:
        url = (
            f"{base_url.rstrip('/')}/history/engines/{engine}/markets/{market}"
            f"/securities/{sec}.json?from={date_from}&till={date_to}"
            f"&start={start}&limit={page_size}&iss.only=history,history.cursor&iss.meta=off"
        )
        data = await fetch_iss_json(session, url, missing_ok=True)
        if not data:
            break
        block = data.get("history") or {}
        columns = block.get("columns") or []
        rows = block.get("data") or []
        if not rows:
            break
        for row in rows:
            bar = _parse_row_to_bar(columns, row)
            if bar:
                out.append(bar)
        offset = next_iss_offset(data, "history")
        if offset is None or offset <= start:
            break
        start = offset
        await asyncio.sleep(0.15)
    # уникальность по дню на случай пересечения страниц
    seen = set()
    dedup: List[Dict[str, Any]] = []
    for b in sorted(out, key=lambda x: x["trade_date"]):
        k = b["trade_date"]
        if k in seen:
            continue
        seen.add(k)
        dedup.append(b)
    return dedup


async def _upsert_bars(db: AsyncSession, market_data_id: int, bars: List[Dict[str, Any]]) -> int:
    n = 0
    for b in bars:
        stmt = (
            pg_insert(SecurityDailyPrice)
            .values(
                market_data_id=market_data_id,
                trade_date=b["trade_date"],
                open_price=b.get("open_price"),
                high_price=b.get("high_price"),
                low_price=b.get("low_price"),
                close_price=b.get("close_price"),
                volume=b.get("volume"),
            )
            .on_conflict_do_update(
                index_elements=[
                    SecurityDailyPrice.market_data_id,
                    SecurityDailyPrice.trade_date,
                ],
                set_={
                    "open_price": b.get("open_price"),
                    "high_price": b.get("high_price"),
                    "low_price": b.get("low_price"),
                    "close_price": b.get("close_price"),
                    "volume": b.get("volume"),
                },
            )
        )
        await db.execute(stmt)
        n += 1
    return n


async def run_for_asset_classes(
    asset_classes: Sequence[AssetClass],
    argv: Optional[List[str]] = None,
) -> None:
    parser = argparse.ArgumentParser(description="Дневная история цен MOEX → БД")
    parser.add_argument(
        "--from-date",
        dest="from_date",
        help="YYYY-MM-DD (по умолчанию: год назад)",
    )
    parser.add_argument(
        "--to-date",
        dest="to_date",
        help="YYYY-MM-DD (по умолчанию: сегодня UTC)",
    )
    if argv is None:
        args = parser.parse_args()
    else:
        args = parser.parse_args(argv)

    today = datetime.now(timezone.utc).date()
    to_d = today
    if args.to_date:
        to_d = datetime.strptime(args.to_date, "%Y-%m-%d").date()
    if args.from_date:
        from_d = datetime.strptime(args.from_date, "%Y-%m-%d").date()
    else:
        from_d = to_d - timedelta(days=365)

    date_from = from_d.isoformat()
    date_to = to_d.isoformat()
    base_url = moex_base_url()

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(MarketData).where(MarketData.asset_class.in_(list(asset_classes)))
        )
        rows = result.scalars().all()

    total = len(rows)
    done = 0

    errors = 0
    async with iss_session() as http:
        for md in rows:
            em = _engine_market_for_class(md.asset_class)
            if not em:
                done += 1
                sys.stdout.write(f"\rЗагружено: {done} / {total}")
                sys.stdout.flush()
                continue
            engine, market = em
            try:
                bars = await fetch_moex_daily_bars(
                    http,
                    base_url,
                    engine,
                    market,
                    md.ticker,
                    date_from,
                    date_to,
                )
                async with AsyncSessionLocal() as db2:
                    await _upsert_bars(db2, md.id, bars)
                    await db2.commit()
            except Exception as exc:
                errors += 1
                print(f"\nОшибка загрузки истории для {md.ticker}: {exc}", file=sys.stderr)
            done += 1
            sys.stdout.write(f"\rЗагружено: {done} / {total}")
            sys.stdout.flush()
            await asyncio.sleep(0.1)

    sys.stdout.write("\n")
    if errors:
        raise MOEXImportError(f"Ошибка загрузки истории для {errors} из {total} инструментов")
