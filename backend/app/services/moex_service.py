import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any
from urllib.parse import quote

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.portfolio import AssetClass
from app.moex_iss import MOEXImportError, iss_httpx_client, iss_rows, moex_base_url, next_iss_offset

logger = logging.getLogger(__name__)

GROUP_MARKETS = {
    "stock_shares": (AssetClass.STOCK, "stock", "shares"),
    "stock_dr": (AssetClass.STOCK, "stock", "shares"),
    "stock_foreign_shares": (AssetClass.STOCK, "stock", "foreignshares"),
    "stock_bonds": (AssetClass.BOND, "stock", "bonds"),
    "stock_eurobond": (AssetClass.BOND, "stock", "bonds"),
    "stock_ppif": (AssetClass.FUND, "stock", "shares"),
    "stock_etf": (AssetClass.ETF, "stock", "shares"),
    "currency_selt": (AssetClass.CURRENCY, "currency", "selt"),
    "futures_forts": (AssetClass.FUTURES, "futures", "forts"),
    "futures_options": (AssetClass.OPTIONS, "futures", "options"),
}


def _moex_securities_row_dict(columns: List[Any], row: List[Any]) -> Dict[str, Any]:
    """Строка таблицы securities ISS → словарь по именам колонок."""
    out: Dict[str, Any] = {}
    if not columns or not row:
        return out
    for i, col in enumerate(columns):
        if i < len(row):
            out[str(col)] = row[i]
    return out


def _pick_float(d: Dict[str, Any], *keys: str) -> Optional[float]:
    for k in keys:
        v = d.get(k)
        if v is None or v == "":
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f != 0.0:
            return f
    return None


def _price_dict_from_moex_row(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Котировки из строки marketdata по именам полей MOEX (порядок колонок в ISS не фиксирован).
    Приоритет last: LAST → LCURRENTPRICE → MARKETPRICE → WAPRICE → PREVPRICE.
    """
    if not d:
        return None
    last = _pick_float(d, "LAST", "LCURRENTPRICE", "CLOSEPRICE", "SETTLEPRICE", "MARKETPRICE", "WAPRICE", "PREVPRICE", "PREVSETTLEPRICE", "PREVWAPRICE")
    prev = _pick_float(d, "PREVPRICE", "PREVLEGALCLOSEPRICE", "PREVSETTLEPRICE")
    open_p = _pick_float(d, "OPEN")
    high = _pick_float(d, "HIGH")
    low = _pick_float(d, "LOW")
    close = _pick_float(d, "CLOSE", "CLOSEPRICE") or last
    vol_raw = d.get("VOLTODAY", d.get("VOLUME"))
    volume: Optional[int] = None
    if vol_raw is not None and vol_raw != "":
        try:
            volume = int(float(vol_raw))
        except (TypeError, ValueError):
            volume = None
    if last is None and prev is None and close is None:
        return None
    return {
        "last_price": last,
        "open_price": open_p,
        "prev_close": prev or close,
        "high_price": high,
        "low_price": low,
        "close_price": close,
        "volume": volume,
        "last_updated": datetime.now(timezone.utc),
    }


def _security_info_from_iss_row(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Имя для БД/карточки: SECNAME (полное), краткое — SHORTNAME."""
    tid = d.get("SECID")
    if not tid:
        return None
    secname = d.get("SECNAME")
    short = d.get("SHORTNAME")
    full_name = (secname or short or tid)
    short_name = (short or secname or tid)
    it = d.get("IS_TRADABLE")
    if it is None:
        is_tradable = True
    else:
        try:
            is_tradable = int(it) == 1
        except (TypeError, ValueError):
            is_tradable = bool(it)
    return {
        "ticker": tid,
        "name": str(full_name).strip()[:512],
        "short_name": str(short_name).strip()[:255],
        "is_tradable": is_tradable,
    }


class MOEXService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.base_url = moex_base_url()
        self._instruments: dict[str, dict] = {}

    async def _get_json(self, client, path, params=None):
        response = await client.get(self.base_url + path, params=params)
        response.raise_for_status()
        return response.json()

    async def _find_instrument(self, client, ticker: str) -> dict:
        if ticker not in self._instruments:
            data = await self._get_json(client, "/securities.json", {"q": ticker, "iss.meta": "off"})
            rows = iss_rows(data, "securities")
            self._instruments[ticker] = next(
                (row for row in rows if str(row.get("secid", "")).upper() == ticker), {}
            )
        return self._instruments[ticker]

    @staticmethod
    def _security_path(ticker: str, instrument: dict, *, board: bool = True) -> str:
        _, engine, market = GROUP_MARKETS.get(instrument.get("group"), GROUP_MARKETS["stock_shares"])
        path = f"/engines/{engine}/markets/{market}"
        board_id = instrument.get("primary_boardid")
        if board and board_id:
            path += f"/boards/{quote(board_id, safe='')}"
        return f"{path}/securities/{quote(ticker, safe='')}"

    async def get_security_info(self, ticker: str) -> Optional[Dict[str, Any]]:
        try:
            async with iss_httpx_client(self.base_url) as client:
                row = await self._find_instrument(client, ticker.strip().upper())
                return _security_info_from_iss_row({key.upper(): value for key, value in row.items()})
        except (httpx.HTTPError, MOEXImportError, ValueError) as exc:
            logger.warning("MOEX instrument lookup failed: %s", exc)
            return None

    async def search_securities(self, query, limit=20, asset_class="stock", market="shares"):
        groups = [group for group, (kind, _, section) in GROUP_MARKETS.items()
                  if kind.value == asset_class and section == market]
        if market == "bonds":
            groups = ["stock_bonds", "stock_eurobond"]
        try:
            async with iss_httpx_client(self.base_url) as client:
                data = await self._get_json(client, "/securities.json", {"q": query, "iss.meta": "off"})
            return [
                _security_info_from_iss_row({key.upper(): value for key, value in row.items()})
                for row in iss_rows(data, "securities")
                if row.get("secid") and (not groups or row.get("group") in groups)
            ][:limit]
        except (httpx.HTTPError, MOEXImportError, ValueError) as exc:
            logger.warning("MOEX search failed: %s", exc)
            return []

    async def get_securities_list(self, engine="stock", market="shares", limit=50, asset_class=None):
        params = {"is_trading": 1, "iss.meta": "off", "limit": limit}
        path = f"/engines/{engine}/markets/{market}/securities.json"
        if asset_class:
            groups = [group for group, (kind, group_engine, section) in GROUP_MARKETS.items()
                      if kind.value == asset_class and group_engine == engine and section == market]
            if groups:
                path = "/securities.json"
                params.update(group_by="group", group_by_filter=groups[0])
        try:
            async with iss_httpx_client(self.base_url) as client:
                data = await self._get_json(client, path, params)
            results = []
            for row in iss_rows(data, "securities"):
                fields = {key.upper(): value for key, value in row.items()}
                info = _security_info_from_iss_row(fields)
                if info and info not in results:
                    results.append(info)
                    if path == "/securities.json":
                        self._instruments[info["ticker"].upper()] = row
                    if len(results) >= limit:
                        break
            return results
        except (httpx.HTTPError, MOEXImportError, ValueError) as exc:
            logger.warning("MOEX securities list failed: %s", exc)
            return []

    async def get_market_data(self, ticker: str) -> Optional[Dict[str, Any]]:
        ticker = ticker.strip().upper()
        try:
            async with iss_httpx_client(self.base_url) as client:
                instrument = await self._find_instrument(client, ticker)
                if not instrument:
                    return None
                for board in (True, False) if instrument.get("primary_boardid") else (False,):
                    path = self._security_path(ticker, instrument, board=board)
                    data = await self._get_json(client, path + ".json", {"iss.meta": "off"})
                    quotes = {row.get("BOARDID"): row for row in iss_rows(data, "marketdata")
                              if row.get("SECID") == ticker}
                    for row in iss_rows(data, "securities"):
                        if row.get("SECID") != ticker:
                            continue
                        result = _price_dict_from_moex_row(row | quotes.get(row.get("BOARDID"), {}))
                        if result:
                            return result
        except (httpx.HTTPError, MOEXImportError, ValueError) as exc:
            logger.warning("MOEX quote failed: %s", exc)
        return None

    async def get_historical_prices(self, ticker, from_date=None, to_date=None):
        ticker = ticker.strip().upper()
        now = datetime.now(timezone.utc).date()
        params = {"from": from_date or (now - timedelta(days=365)).isoformat(),
                  "till": to_date or now.isoformat(), "iss.meta": "off", "start": 0}
        result = []
        try:
            async with iss_httpx_client(self.base_url) as client:
                instrument = await self._find_instrument(client, ticker)
                path = "/history" + self._security_path(ticker, instrument) + ".json"
                while True:
                    data = await self._get_json(client, path, params)
                    result.extend({
                        "date": row["TRADEDATE"], "open": row.get("OPEN"), "high": row.get("HIGH"),
                        "low": row.get("LOW"), "close": row.get("CLOSE"), "volume": row.get("VOLUME"),
                    } for row in iss_rows(data, "history"))
                    offset = next_iss_offset(data, "history")
                    if offset is None or offset <= params["start"]:
                        return result
                    params["start"] = offset
        except (httpx.HTTPError, MOEXImportError, ValueError) as exc:
            logger.warning("MOEX history failed: %s", exc)
            return []

    async def get_candles(self, ticker, interval="day", from_date=None, to_date=None):
        ticker = ticker.strip().upper()
        now = datetime.now(timezone.utc).date()
        params = {"from": from_date or (now - timedelta(days=30)).isoformat(),
                  "till": to_date or now.isoformat(), "interval": {"day": 24, "hour": 60}.get(interval, 24),
                  "iss.meta": "off", "start": 0}
        result = []
        try:
            async with iss_httpx_client(self.base_url) as client:
                instrument = await self._find_instrument(client, ticker)
                path = self._security_path(ticker, instrument) + "/candles.json"
                while rows := iss_rows(await self._get_json(client, path, params), "candles"):
                    if result and result[-1]["datetime"] >= rows[0]["begin"]:
                        break
                    result.extend({
                        "datetime": row["begin"], "open": row.get("open"), "high": row.get("high"),
                        "low": row.get("low"), "close": row.get("close"), "volume": row.get("volume"),
                    } for row in rows)
                    params["start"] += len(rows)
            return result
        except (httpx.HTTPError, MOEXImportError, ValueError) as exc:
            logger.warning("MOEX candles failed: %s", exc)
            return []

    async def determine_asset_class(self, ticker: str) -> AssetClass:
        ticker_upper = ticker.strip().upper()
        try:
            async with iss_httpx_client(self.base_url) as client:
                instrument = await self._find_instrument(client, ticker_upper)
            if instrument.get("group") in GROUP_MARKETS:
                return GROUP_MARKETS[instrument["group"]][0]
        except (httpx.HTTPError, MOEXImportError, ValueError) as exc:
            logger.warning("MOEX asset classification failed: %s", exc)

        
        # Опционы Мосбиржи: ключевой признак - буквы C (Call), P (Put) или O (Put) в конце
        # Примеры: AL30CC0, AL35CD6B, AL3000BF6, AL32.5CD6, CR10.5BO7
        
        # Паттерн 1: с дробным страйком (AL32.5CD6, CR10.5BO7)
        if re.match(r'^[A-Z]{2,4}\d+\.\d+[A-Z]{1,2}\d{1,2}[A-Z]?$', ticker_upper):
            return AssetClass.OPTIONS
        
        # Паттерн 2: с целым страйком (AL30CC0, AL3000BF6)
        if re.match(r'^[A-Z]{2,4}\d+[A-Z]{1,2}\d{1,2}[A-Z]?$', ticker_upper):
            return AssetClass.OPTIONS
        
        # Фьючерсы: формат BR-6.24, SBRF-3.25, GAZP-12.23
        if re.match(r'^[A-Z]{2,5}-\d\.\d{2}$', ticker_upper):
            return AssetClass.FUTURES
        # Фьючерсы без дефиса: SiZ5, RIZ5
        if re.match(r'^[A-Z]{2,4}[A-Z]\d{1,2}$', ticker_upper):
            return AssetClass.FUTURES
        
        # Облигации: ISIN начинается с RU000
        if ticker_upper.startswith('RU000') and len(ticker_upper) >= 12:
            return AssetClass.BOND
        
        return AssetClass.STOCK  # По умолчанию акции
