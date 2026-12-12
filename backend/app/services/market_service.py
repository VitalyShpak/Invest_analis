from typing import Optional, Dict, Any, List, Tuple
from datetime import date, datetime, timedelta, timezone
from collections import OrderedDict
import asyncio
import bisect
import json

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.models.portfolio import Portfolio, PortfolioAsset, AssetClass
from app.models.portfolio_free_funds_entry import PortfolioFreeFundsEntry
from app.models.user import User
from app.models.market_data import MarketData
from app.models.security_daily_price import SecurityDailyPrice
from app.models.currency_pair_rate import CurrencyPairRate
from app.services.moex_service import MOEXService
from app.services.cache_service import CacheService


def _aggregate_portfolio_assets_by_ticker(
    asset_values: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Одна строка на тикер в пределах портфеля: суммарное количество и средняя цена входа
    (взвешенная по объёму позиций).
    """
    groups: "OrderedDict[Tuple[int, str], List[Dict[str, Any]]]" = OrderedDict()
    for a in asset_values:
        pid = int(a.get("portfolio_id") or 0)
        tk = str(a.get("ticker") or "").strip().upper()
        if not tk:
            continue
        key = (pid, tk)
        groups.setdefault(key, []).append(a)

    merged: List[Dict[str, Any]] = []
    for (_pid, _tk), rows in groups.items():
        if len(rows) == 1:
            one = dict(rows[0])
            one["source_ids"] = [int(one["id"])]
            one["merged"] = False
            merged.append(one)
            continue

        total_qty = sum(float(r["quantity"] or 0) for r in rows)
        total_cost = sum(float(r["cost"] or 0) for r in rows)
        total_curr = sum(float(r["current_value"] or 0) for r in rows)
        avg_price = (total_cost / total_qty) if total_qty > 0 else 0.0
        pl = total_curr - total_cost
        name_row = max(rows, key=lambda r: len(str(r.get("name") or "")))

        merged.append(
            {
                "id": rows[0]["id"],
                "source_ids": [int(r["id"]) for r in rows],
                "merged": True,
                "portfolio_id": rows[0].get("portfolio_id"),
                "ticker": rows[0]["ticker"],
                "name": name_row.get("name") or rows[0].get("name") or rows[0]["ticker"],
                "quantity": total_qty,
                "average_price": round(avg_price, 6),
                "current_price": rows[0].get("current_price"),
                "current_value": total_curr,
                "cost": total_cost,
                "profit_loss": pl,
                "profit_loss_percent": ((pl / total_cost) * 100) if total_cost > 0 else 0.0,
                "change_1d": rows[0].get("change_1d", 0),
                "change_1m": rows[0].get("change_1m", 0),
                "change_1y": rows[0].get("change_1y", 0),
                "asset_class": rows[0].get("asset_class"),
            }
        )
    return merged


def _normalize_history_prices(price_history_field: Any) -> List[Tuple[date, float]]:
    """Дневные бары (дата торгов, close) по возрастанию даты; при дубликате даты — последняя цена."""
    if not price_history_field:
        return []
    if isinstance(price_history_field, str):
        try:
            raw = json.loads(price_history_field)
        except (json.JSONDecodeError, TypeError):
            return []
    elif isinstance(price_history_field, list):
        raw = price_history_field
    else:
        return []
    by_day: Dict[date, float] = {}
    for point in raw:
        if not isinstance(point, dict):
            continue
        try:
            ds = point.get("date") or point.get("datetime")
            if not ds:
                continue
            if isinstance(ds, str):
                ds_s = ds.replace("Z", "+00:00")
                if "T" in ds_s:
                    dt = datetime.fromisoformat(ds_s)
                    if dt.tzinfo is not None:
                        dt = dt.astimezone(timezone.utc)
                    d0 = dt.date()
                else:
                    d0 = datetime.strptime(ds_s[:10], "%Y-%m-%d").date()
            else:
                continue
            pr = point.get("close")
            if pr is None:
                pr = point.get("price")
            if pr is None:
                continue
            pv = float(pr)
            if pv <= 0:
                continue
            by_day[d0] = pv
        except (ValueError, TypeError, OSError):
            continue
    if not by_day:
        return []
    return sorted(by_day.items(), key=lambda x: x[0])


def _close_on_or_before(sorted_bars: List[Tuple[date, float]], ref_day: date, fallback: float) -> float:
    """Цена закрытия последней сессии с датой <= ref_day (для доходности за период от этой точки)."""
    if not sorted_bars:
        return fallback
    keys = [b[0] for b in sorted_bars]
    idx = bisect.bisect_right(keys, ref_day) - 1
    if idx >= 0:
        return float(sorted_bars[idx][1])
    return fallback


def _period_change_for_request(
    period: str,
    profit_loss_amount: float,
    profit_loss_percent_val: float,
    change_1d_value: float,
    change_1d_pct: float,
    change_1m_value: float,
    change_1m_pct: float,
    change_1y_value: float,
    change_1y_pct: float,
) -> Tuple[float, float]:
    """Сумма и % доходности за выбранный пользователем период (запрос /summary?period=)."""
    key = (period or "all").strip().lower()
    if key == "1d":
        return float(change_1d_value), float(change_1d_pct)
    if key == "1m":
        return float(change_1m_value), float(change_1m_pct)
    if key == "1y":
        return float(change_1y_value), float(change_1y_pct)
    return float(profit_loss_amount), float(profit_loss_percent_val)


class MarketService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.moex_service = MOEXService(db)
        self.cache_service = CacheService(db)

    async def get_currency_rate(self, base_currency: str, quote_currency: str = "RUB") -> Optional[float]:
        """
        Курс пары из currency_pair_rates.
        Возвращает base/quote (например USD/RUB).
        """
        b = (base_currency or "").upper()
        q = (quote_currency or "").upper()
        if not b or not q:
            return None
        if b == q:
            return 1.0

        pair = f"{b}/{q}"
        direct = await self.db.execute(
            select(CurrencyPairRate.rate).where(CurrencyPairRate.pair_code == pair)
        )
        r = direct.scalar_one_or_none()
        if r:
            return float(r)

        # Попытка через обратную пару
        rev_pair = f"{q}/{b}"
        rev = await self.db.execute(
            select(CurrencyPairRate.rate).where(CurrencyPairRate.pair_code == rev_pair)
        )
        rr = rev.scalar_one_or_none()
        if rr and float(rr) != 0.0:
            return 1.0 / float(rr)
        return None

    async def get_fx_rates_to_rub(self, currencies: List[str]) -> Dict[str, float]:
        """
        Возвращает курсы к RUB из currency_pair_rates.
        Хардкод-курсы не используются: если курс не найден, вернём 0.0 и лог-предупреждение.
        """
        out: Dict[str, float] = {"RUB": 1.0}
        for c in currencies:
            cc = (c or "").upper()
            if cc == "RUB":
                out["RUB"] = 1.0
                continue
            rate = await self.get_currency_rate(cc, "RUB")
            if rate is None:
                print(f"[FX] missing rate in currency_pair_rates for {cc}/RUB")
                rate = 0.0
            out[cc] = float(rate)
        return out

    async def _get_free_funds_by_currency(self, portfolios: List[Portfolio]) -> Dict[str, float]:
        if not portfolios:
            return {}

        portfolio_ids = [p.id for p in portfolios]
        entries_result = await self.db.execute(
            select(
                PortfolioFreeFundsEntry.currency,
                func.sum(PortfolioFreeFundsEntry.amount),
            )
            .where(PortfolioFreeFundsEntry.portfolio_id.in_(portfolio_ids))
            .group_by(PortfolioFreeFundsEntry.currency)
        )
        rows = entries_result.all()

        if rows:
            return {
                str(currency).upper(): float(amount or 0.0)
                for currency, amount in rows
            }

        # Legacy fallback for portfolios without new entries yet
        legacy: Dict[str, float] = {}
        for p in portfolios:
            legacy["RUB"] = legacy.get("RUB", 0.0) + float(p.free_funds_rub or 0.0)
            legacy["USD"] = legacy.get("USD", 0.0) + float(p.free_funds_usd or 0.0)
            legacy["EUR"] = legacy.get("EUR", 0.0) + float(p.free_funds_eur or 0.0)
        return legacy

    async def _convert_free_funds_to_rub(self, funds_by_currency: Dict[str, float]) -> float:
        currencies = [c for c in funds_by_currency.keys() if c != "RUB"]
        fx = await self.get_fx_rates_to_rub(currencies)
        total_rub = 0.0
        for currency, amount in funds_by_currency.items():
            rate = 1.0 if currency == "RUB" else float(fx.get(currency, 0.0))
            total_rub += float(amount or 0.0) * rate
        return total_rub
    
    async def get_market_data(self, ticker: str) -> Optional[Dict[str, Any]]:
        """Get market data with caching"""
        ticker_upper = ticker.upper()
        
        # Check cache first
        cached_data = await self.cache_service.get_cached_data(ticker_upper)
        if cached_data:
            return cached_data
        
        refreshed = await self.refresh_market_data(ticker_upper)
        if refreshed:
            return refreshed
        result = await self.db.execute(select(MarketData).where(MarketData.ticker == ticker_upper))
        stored = result.scalar_one_or_none()
        return self.cache_service._market_data_to_dict(stored) if stored else None
    
    async def get_historical_data(
        self,
        ticker: str,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Get historical price data"""
        return await self.moex_service.get_historical_prices(ticker, from_date, to_date)
    
    async def get_candles(
        self,
        ticker: str,
        interval: str = "day",
        from_date: Optional[str] = None,
        to_date: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Get candle data for charts"""
        return await self.moex_service.get_candles(ticker, interval, from_date, to_date)

    _DAILY_CHART_PERIOD_DAYS = {"1d": 1, "1m": 31, "3m": 93, "6m": 186, "1y": 366}

    async def get_security_daily_prices_db(
        self, ticker: str, period: str = "1y"
    ) -> List[Dict[str, Any]]:
        """Дневные цены из БД (security_daily_prices) для графика карточки актива."""
        t = (ticker or "").strip().upper()
        if not t:
            return []
        days = self._DAILY_CHART_PERIOD_DAYS.get(period, 366)
        to_d = date.today()
        from_d = to_d - timedelta(days=days)

        md_row = await self.db.execute(
            select(MarketData.id).where(func.upper(MarketData.ticker) == t)
        )
        md_id = md_row.scalar_one_or_none()
        if md_id is None:
            return await self.get_historical_data(t, from_d.isoformat(), to_d.isoformat())

        res = await self.db.execute(
            select(SecurityDailyPrice)
            .where(
                SecurityDailyPrice.market_data_id == md_id,
                SecurityDailyPrice.trade_date >= from_d,
                SecurityDailyPrice.trade_date <= to_d,
            )
            .order_by(SecurityDailyPrice.trade_date.asc())
        )
        out: List[Dict[str, Any]] = []
        for row in res.scalars().all():
            out.append(
                {
                    "date": row.trade_date.isoformat(),
                    "open": row.open_price,
                    "high": row.high_price,
                    "low": row.low_price,
                    "close": row.close_price,
                    "volume": row.volume,
                }
            )
        if out:
            return out
        return await self.get_historical_data(t, from_d.isoformat(), to_d.isoformat())
    
    async def refresh_market_data(self, ticker: str) -> Optional[Dict[str, Any]]:
        """Force refresh market data from MOEX"""
        ticker_upper = ticker.upper()
        
        # Fetch from MOEX
        info = await self.moex_service.get_security_info(ticker_upper)
        price_data = await self.moex_service.get_market_data(ticker_upper)
        
        if not info or not price_data:
            return None
        
        asset_class = await self.moex_service.determine_asset_class(ticker_upper)

        # Update cache (без Википедии — см. get_market_data)
        await self.cache_service.set_cached_data(
            ticker=ticker_upper,
            name=info.get("name", info.get("short_name", ticker_upper)),
            asset_class=asset_class.value,
            price_data=price_data,
            company_description=None,
        )
        
        return await self.cache_service.get_cached_data(ticker_upper)
    
    async def get_batch_market_data(self, tickers: List[str]) -> Dict[str, Dict[str, Any]]:
        """Get market data for multiple tickers in a single batch query"""
        if not tickers:
            return {}
        
        # Single query to get all market data for requested tickers
        query = select(MarketData).where(MarketData.ticker.in_([t.upper() for t in tickers]))
        result = await self.db.execute(query)
        market_data_list = result.scalars().all()
        
        # Convert to dict keyed by ticker
        result_dict = {}
        for md in market_data_list:
            data = self.cache_service._market_data_to_dict(md)
            result_dict[md.ticker.upper()] = data
        
        return result_dict
    
    async def calculate_portfolio_value(self, user_id: int, portfolio_id: Optional[int] = None, period: str = "all") -> Dict[str, Any]:
        """Calculate total portfolio value with period-based returns - OPTIMIZED"""
        # Single query with eager loading to get all assets and portfolio data together
        query = (
            select(PortfolioAsset, Portfolio)
            .join(Portfolio)
            .where(Portfolio.user_id == user_id)
            .options(selectinload(PortfolioAsset.portfolio))
        )
        
        if portfolio_id:
            query = query.where(PortfolioAsset.portfolio_id == portfolio_id)
        
        result = await self.db.execute(query)
        rows = result.all()

        if not rows:
            # Нет позиций: всё равно показываем свободные средства (кэш без бумаг)
            pq = select(Portfolio).where(Portfolio.user_id == user_id)
            if portfolio_id:
                pq = pq.where(Portfolio.id == portfolio_id)
            pr = await self.db.execute(pq)
            portfolios_only = list(pr.scalars().all())
            if not portfolios_only:
                return {
                    "total_value": 0,
                    "total_cost": 0,
                    "profit_loss": 0,
                    "profit_loss_percent": 0,
                    "change_1d": 0,
                    "change_1m": 0,
                    "change_1y": 0,
                    "change_all": 0,
                    "change_1d_value": 0,
                    "change_1m_value": 0,
                    "change_1y_value": 0,
                    "assets_value": 0,
                    "free_funds": {"RUB": 0, "USD": 0, "EUR": 0, "total_rub": 0},
                    "free_funds_by_currency": {},
                    "assets": [],
                    "requested_period": period,
                    "period_change_value": 0.0,
                    "period_change_percent": 0.0,
                }
            free_funds_by_currency = await self._get_free_funds_by_currency(portfolios_only)
            free_funds_total_rub = await self._convert_free_funds_to_rub(free_funds_by_currency)
            return {
                "total_value": round(free_funds_total_rub, 2),
                "total_cost": 0.0,
                "profit_loss": 0.0,
                "profit_loss_percent": 0.0,
                "change_1d": 0.0,
                "change_1m": 0.0,
                "change_1y": 0.0,
                "change_all": 0.0,
                "change_1d_value": 0.0,
                "change_1m_value": 0.0,
                "change_1y_value": 0.0,
                "assets_value": 0.0,
                "free_funds": {
                    "RUB": round(float(free_funds_by_currency.get("RUB", 0.0)), 2),
                    "USD": round(float(free_funds_by_currency.get("USD", 0.0)), 2),
                    "EUR": round(float(free_funds_by_currency.get("EUR", 0.0)), 2),
                    "total_rub": round(free_funds_total_rub, 2),
                },
                "free_funds_by_currency": {
                    c: round(float(v or 0.0), 2)
                    for c, v in free_funds_by_currency.items()
                },
                "assets": [],
                "requested_period": period,
                "period_change_value": 0.0,
                "period_change_percent": 0.0,
            }
        
        # Extract assets and portfolios from joined result
        assets = [row[0] for row in rows]
        portfolios = list(set(row[1] for row in rows))
        
        free_funds_by_currency = await self._get_free_funds_by_currency(portfolios)
        free_funds_total_rub = await self._convert_free_funds_to_rub(free_funds_by_currency)
        
        # OPTIMIZATION: Batch load all market data in ONE query instead of N queries
        tickers = [asset.ticker for asset in assets]
        market_data_batch = await self.get_batch_market_data(tickers)
        
        total_value = 0
        total_cost = 0
        asset_values = []
        
        # Track values for period calculations
        total_value_1d_ago = 0
        total_value_1m_ago = 0
        total_value_1y_ago = 0

        anchor_day = datetime.now(timezone.utc).date()

        for asset in assets:
            # Get market data from batch instead of individual query
            market_data = market_data_batch.get(asset.ticker.upper())
            raw_last = market_data.get("last_price") if market_data else None
            current_price = float(raw_last) if raw_last is not None else float(asset.average_price or 0)
            if current_price <= 0:
                current_price = float(asset.average_price or 0)

            bars = _normalize_history_prices((market_data or {}).get("price_history"))
            prev_close = float((market_data or {}).get("prev_close") or 0) if market_data else 0.0
            # За день: предпочтительно предыдущее закрытие MOEX; иначе последняя сессия не позже вчера по календарю
            if prev_close > 0:
                price_1d_ago = prev_close
            else:
                price_1d_ago = _close_on_or_before(bars, anchor_day - timedelta(days=1), current_price)
            # За месяц / год — закрытие на или до даты (календарные 30 и 365 дней назад)
            price_1m_ago = _close_on_or_before(bars, anchor_day - timedelta(days=30), current_price)
            price_1y_ago = _close_on_or_before(bars, anchor_day - timedelta(days=365), current_price)

            current_value = asset.quantity * current_price
            cost = asset.quantity * asset.average_price
            
            total_value += current_value
            total_cost += cost
            
            # Calculate asset-level changes
            change_1d = ((current_price - price_1d_ago) / price_1d_ago * 100) if price_1d_ago > 0 else 0
            change_1m = ((current_price - price_1m_ago) / price_1m_ago * 100) if price_1m_ago > 0 else 0
            change_1y = ((current_price - price_1y_ago) / price_1y_ago * 100) if price_1y_ago > 0 else 0
            
            # Accumulate period values
            total_value_1d_ago += asset.quantity * price_1d_ago
            total_value_1m_ago += asset.quantity * price_1m_ago
            total_value_1y_ago += asset.quantity * price_1y_ago
            
            asset_values.append({
                "id": asset.id,
                "portfolio_id": asset.portfolio_id,
                "ticker": asset.ticker,
                "name": asset.name,
                "quantity": asset.quantity,
                "average_price": asset.average_price,
                "current_price": current_price,
                "current_value": current_value,
                "cost": cost,
                "profit_loss": current_value - cost,
                "profit_loss_percent": ((current_value - cost) / cost * 100) if cost > 0 else 0,
                "change_1d": round(change_1d, 2),
                "change_1m": round(change_1m, 2),
                "change_1y": round(change_1y, 2),
                "asset_class": asset.asset_class.value if asset.asset_class else None,
            })

        asset_values = _aggregate_portfolio_assets_by_ticker(asset_values)
        
        # Стоимость активов + свободные средства; база для доходности = вложения в бумаги + кэш по номиналу
        assets_market_value = total_value
        ff = free_funds_total_rub
        nav = assets_market_value + ff
        assets_book_cost = total_cost
        basis = assets_book_cost + ff

        profit_loss_amount = nav - basis
        profit_loss_percent_val = ((profit_loss_amount / basis) * 100) if basis > 0 else 0.0

        # Стартовая стоимость портфеля в рублях на начало периода (кэш считаем тем же номиналом)
        nav_1d_start = total_value_1d_ago + ff
        nav_1m_start = total_value_1m_ago + ff
        nav_1y_start = total_value_1y_ago + ff

        change_1d_value = nav - nav_1d_start
        change_1m_value = nav - nav_1m_start
        change_1y_value = nav - nav_1y_start

        change_1d_pct = ((change_1d_value / nav_1d_start) * 100) if nav_1d_start > 0 else 0.0
        change_1m_pct = ((change_1m_value / nav_1m_start) * 100) if nav_1m_start > 0 else 0.0
        change_1y_pct = ((change_1y_value / nav_1y_start) * 100) if nav_1y_start > 0 else 0.0

        per_val, per_pct = _period_change_for_request(
            period,
            profit_loss_amount,
            profit_loss_percent_val,
            change_1d_value,
            change_1d_pct,
            change_1m_value,
            change_1m_pct,
            change_1y_value,
            change_1y_pct,
        )

        return {
            "total_value": round(nav, 2),
            "total_cost": round(assets_book_cost, 2),
            "profit_loss": round(profit_loss_amount, 2),
            "profit_loss_percent": round(profit_loss_percent_val, 2),
            "change_1d": round(change_1d_pct, 2),
            "change_1m": round(change_1m_pct, 2),
            "change_1y": round(change_1y_pct, 2),
            "change_1d_value": round(change_1d_value, 2),
            "change_1m_value": round(change_1m_value, 2),
            "change_1y_value": round(change_1y_value, 2),
            "change_all": round(profit_loss_percent_val, 2),
            "assets_value": round(assets_market_value, 2),
            "free_funds": {
                "RUB": round(float(free_funds_by_currency.get("RUB", 0.0)), 2),
                "USD": round(float(free_funds_by_currency.get("USD", 0.0)), 2),
                "EUR": round(float(free_funds_by_currency.get("EUR", 0.0)), 2),
                "total_rub": round(free_funds_total_rub, 2),
            },
            "free_funds_by_currency": {
                c: round(float(v or 0.0), 2)
                for c, v in free_funds_by_currency.items()
            },
            "assets": asset_values,
            "requested_period": period,
            "period_change_value": round(per_val, 2),
            "period_change_percent": round(per_pct, 2),
        }
    
    async def get_assets_by_class(self, user_id: int, portfolio_id: Optional[int] = None, period: str = "all") -> Dict[str, Any]:
        """Get assets grouped by asset class with period-based returns"""
        portfolio_data = await self.calculate_portfolio_value(user_id, portfolio_id, period)
        
        # Group by asset class
        by_class = {}
        for asset in portfolio_data["assets"]:
            asset_class = asset["asset_class"] or "other"
            if asset_class not in by_class:
                by_class[asset_class] = {
                    "asset_class": asset_class,
                    "assets": [],
                    "total_value": 0,
                    "total_cost": 0,
                    "change_1d": 0,
                    "change_1m": 0,
                    "change_1y": 0,
                    "profit_loss_percent": 0,
                }
            
            by_class[asset_class]["assets"].append(asset)
            by_class[asset_class]["total_value"] += asset["current_value"]
            by_class[asset_class]["total_cost"] += asset["cost"]
            # Weighted average of changes
            by_class[asset_class]["change_1d"] += asset["change_1d"] * asset["current_value"]
            by_class[asset_class]["change_1m"] += asset["change_1m"] * asset["current_value"]
            by_class[asset_class]["change_1y"] += asset["change_1y"] * asset["current_value"]
        
        # Calculate averages and percentages
        for asset_class, data in by_class.items():
            if data["total_value"] > 0:
                data["change_1d"] = data["change_1d"] / data["total_value"]
                data["change_1m"] = data["change_1m"] / data["total_value"]
                data["change_1y"] = data["change_1y"] / data["total_value"]
            
            data["profit_loss"] = data["total_value"] - data["total_cost"]
            data["profit_loss_percent"] = (
                (data["profit_loss"] / data["total_cost"] * 100) 
                if data["total_cost"] > 0 else 0
            )
            _pmap = {"1d": "change_1d", "1m": "change_1m", "1y": "change_1y", "all": "profit_loss_percent"}
            _yk = _pmap.get(period, "profit_loss_percent")
            data["avg_yield"] = float(data.get(_yk, data["profit_loss_percent"]) or 0)
        
        return by_class
    
    async def get_securities_from_db_with_refresh(self, asset_class: str, limit: int = 50, offset: int = 0) -> tuple[List[Dict[str, Any]], int]:
        """Get securities from DB, refresh stale ones from MOEX. Returns (results, total_count)"""
        
        # Map asset class string to enum
        class_map = {
            "stock": AssetClass.STOCK,
            "bond": AssetClass.BOND,
            "etf": AssetClass.ETF,
            "fund": AssetClass.FUND,
            "futures": AssetClass.FUTURES,
            "options": AssetClass.OPTIONS,
            "currency": AssetClass.CURRENCY,
            "crypto": AssetClass.CRYPTO,
            "commodity": AssetClass.COMMODITY,
        }
        
        asset_class_enum = class_map.get(asset_class.lower())
        
        # Get total count first
        if asset_class_enum:
            count_query = select(func.count(MarketData.id)).where(MarketData.asset_class == asset_class_enum)
        else:
            count_query = select(func.count(MarketData.id))
        
        count_result = await self.db.execute(count_query)
        total = count_result.scalar() or 0
        
        # Get securities from DB for this asset class with pagination
        if asset_class_enum:
            query = select(MarketData).where(MarketData.asset_class == asset_class_enum).offset(offset).limit(limit)
        else:
            query = select(MarketData).offset(offset).limit(limit)
        
        result = await self.db.execute(query)
        db_securities = result.scalars().all()
        
        now = datetime.now(timezone.utc)
        results = []
        stale_tickers = []
        
        for sec in db_securities:
            # Check if data is stale
            is_stale = False
            if sec.cache_expires:
                if sec.cache_expires.replace(tzinfo=timezone.utc) < now:
                    is_stale = True
            elif not sec.last_updated or sec.last_price is None or sec.last_price == 0:
                is_stale = True
            
            # Add to results
            data = self.cache_service._market_data_to_dict(sec)
            data["is_stale"] = is_stale
            results.append(data)
        
            if is_stale:
                stale_tickers.append(sec.ticker)
        
        # Refresh stale securities from MOEX in background (fire and forget)
        if stale_tickers:
            asyncio.create_task(self._refresh_stale_securities(stale_tickers))
        
        # If no data in DB, fetch initial list from MOEX
        if not results and total == 0 and offset == 0:
            results = await self._fetch_initial_from_moex(asset_class, limit)
            total = len(results)
        
        return results, total
    
    async def _refresh_stale_securities(self, tickers: List[str]):
        """Background task to refresh stale securities from MOEX"""
        try:
            for ticker in tickers:
                try:
                    await self.refresh_market_data(ticker)
                except Exception as e:
                    print(f"Error refreshing {ticker}: {e}")
        except Exception as e:
            print(f"Error in background refresh: {e}")
    
    async def _fetch_initial_from_moex(self, asset_class: str, limit: int) -> List[Dict[str, Any]]:
        """Fetch initial securities from MOEX when DB is empty"""
        market_map = {
            "stock": ("stock", "shares"),
            "bond": ("stock", "bonds"),
            "etf": ("stock", "shares"),
            "fund": ("stock", "shares"),
            "futures": ("futures", "forts"),
            "options": ("futures", "options"),
            "currency": ("currency", "selt"),
        }
        
        if asset_class.lower() not in market_map:
            return []
        
        engine, market = market_map[asset_class.lower()]
        
        try:
            securities = await self.moex_service.get_securities_list(engine, market, limit, asset_class.lower())
            
            results = []
            for sec in securities:
                try:
                    # Get or create market data
                    data = await self.get_market_data(sec.get("ticker"))
                    if data:
                        data["is_stale"] = False
                        results.append(data)
                except Exception as e:
                    print(f"Error fetching {sec.get('ticker')}: {e}")
            
            return results
        except Exception as e:
            print(f"Error fetching from MOEX: {e}")
            return []
    
    async def get_all_securities_from_db(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Get all securities from DB, refresh stale ones from MOEX"""
        
        # Get all securities from DB
        query = select(MarketData).limit(limit)
        
        result = await self.db.execute(query)
        db_securities = result.scalars().all()
        
        now = datetime.now(timezone.utc)
        results = []
        stale_tickers = []
        
        for sec in db_securities:
            # Check if data is stale
            is_stale = False
            if sec.cache_expires:
                if sec.cache_expires.replace(tzinfo=timezone.utc) < now:
                    is_stale = True
            elif not sec.last_updated or sec.last_price is None or sec.last_price == 0:
                is_stale = True
            
            # Add to results
            data = self.cache_service._market_data_to_dict(sec)
            data["is_stale"] = is_stale
            results.append(data)
        
            if is_stale:
                stale_tickers.append(sec.ticker)
        
        # Refresh stale securities from MOEX in background (fire and forget)
        if stale_tickers:
            asyncio.create_task(self._refresh_stale_securities(stale_tickers))
        
        # If DB is empty, fetch initial data from MOEX
        if not results:
            results = await self._fetch_initial_from_moex("stock", limit)
        
        return results
    
    async def search_in_db(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Search securities in database by ticker or name"""
        search_pattern = f"%{query}%"
        
        # Search by ticker or name
        stmt = select(MarketData).where(
            (MarketData.ticker.ilike(search_pattern)) | 
            (MarketData.name.ilike(search_pattern))
        ).limit(limit)
        
        result = await self.db.execute(stmt)
        securities = result.scalars().all()
        
        results = []
        for sec in securities:
            data = self.cache_service._market_data_to_dict(sec)
            results.append(data)
        
        return results
