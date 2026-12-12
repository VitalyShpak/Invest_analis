"""HTTP-клиенты и разбор табличных ответов MOEX ISS."""

import asyncio
from functools import lru_cache
from pathlib import Path
import ssl
from urllib.parse import urlsplit

import aiohttp
import httpx

from app.config import settings


class MOEXImportError(RuntimeError):
    """Ошибка получения данных, которую можно показать в статусе загрузки."""


def moex_base_url() -> str:
    return settings.MOEX_BASE_URL.rstrip("/")


@lru_cache(maxsize=4)
def iss_ssl_context(base_url: str) -> ssl.SSLContext:
    context = ssl.create_default_context()
    if urlsplit(base_url).hostname == "iss.moex.com":
        # Официальный корневой сертификат НУЦ, только для клиентов ISS.
        context.load_verify_locations(
            cafile=str(Path(__file__).with_name("certs") / "moex-iss-root.pem")
        )
    return context


def iss_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(ssl=iss_ssl_context(moex_base_url())),
        timeout=aiohttp.ClientTimeout(total=settings.MOEX_TIMEOUT),
        trust_env=True,
    )


def iss_httpx_client(base_url: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=settings.MOEX_TIMEOUT,
        verify=iss_ssl_context(base_url),
    )


async def fetch_iss_json(session, url: str, *, missing_ok: bool = False) -> dict:
    path = urlsplit(url).path
    for attempt in range(3):
        try:
            async with session.get(url, allow_redirects=False) as response:
                if response.status == 404 and missing_ok:
                    return {}
                if response.status != 200:
                    message = f"MOEX ISS вернул HTTP {response.status} для {path}"
                    if response.status not in (408, 429) and response.status < 500:
                        raise MOEXImportError(message)
                else:
                    payload = await response.json()
                    if isinstance(payload, dict) and payload:
                        return payload
                    raise MOEXImportError(f"MOEX ISS вернул некорректный JSON для {path}")
        except aiohttp.ClientConnectorCertificateError as exc:
            raise MOEXImportError(f"Не удалось проверить сертификат MOEX ISS для {path}") from exc
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            message = f"Ошибка подключения или ответа MOEX ISS для {path} ({type(exc).__name__})"
        if attempt < 2:
            await asyncio.sleep(attempt + 1)
    raise MOEXImportError(message)


def iss_rows(payload: dict, table: str) -> list[dict]:
    block = payload.get(table)
    if not isinstance(block, dict) or not isinstance(block.get("columns"), list) or not isinstance(block.get("data"), list):
        raise MOEXImportError(f"В ответе MOEX ISS отсутствует таблица {table}")
    return [dict(zip(block["columns"], row)) for row in block["data"]]


def next_iss_offset(payload: dict, table: str) -> int | None:
    if f"{table}.cursor" not in payload:
        return None
    rows = iss_rows(payload, f"{table}.cursor")
    if not rows:
        return None
    cursor = rows[0]
    offset = cursor["INDEX"] + cursor["PAGESIZE"]
    return offset if cursor["PAGESIZE"] > 0 and offset < cursor["TOTAL"] else None


async def fetch_market_snapshot(session, url: str) -> list[tuple[dict, dict]]:
    data = await fetch_iss_json(session, f"{url}?iss.only=securities,marketdata&iss.meta=off")
    quotes = {
        (row.get("SECID"), row.get("BOARDID")): row
        for row in iss_rows(data, "marketdata")
        if row.get("SECID")
    }
    return [
        (row, quotes.get((row["SECID"], row.get("BOARDID")), {}))
        for row in iss_rows(data, "securities")
        if row.get("SECID")
    ]


FUND_SECURITY_TYPES = {"9": "FUND", "A": "FUND", "B": "FUND", "J": "FUND", "E": "ETF"}
FUND_BOARDS = ("TQBR", "TQIF", "TQTF", "TQFD", "TQFE", "TQTD", "TQTE", "TQTH", "TQTY")


def snapshot_prices(security: dict, quote: dict) -> dict:
    last = (
        quote.get("LAST") or quote.get("CLOSEPRICE") or quote.get("SETTLEPRICE")
        or quote.get("MARKETPRICE") or quote.get("WAPRICE")
        or security.get("PREVPRICE") or security.get("PREVSETTLEPRICE")
        or security.get("PREVLEGALCLOSEPRICE") or security.get("PREVWAPRICE")
    )
    return {
        "last_price": float(last) if last else 0.0,
        "open_price": float(quote.get("OPEN") or 0),
        "high_price": float(quote.get("HIGH") or 0),
        "low_price": float(quote.get("LOW") or 0),
        "volume": int(quote.get("VOLTODAY") or quote.get("VOLUME") or quote.get("QUANTITY") or 0),
    }
