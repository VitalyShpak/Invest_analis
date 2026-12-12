"""
Развёрнутое описание актива для БД: 3–4 предложения из русской Википедии.

Политика: **либо уверенное описание, либо None** (в БД остаётся пусто). Слабые совпадения отбрасываются.
1) Wikidata по ISIN (MOEX) → ru.wikipedia, только если текст явно про эмитента;
2) поиск по названию (без тикера) — те же проверки по телу выдержки.

Условия: https://foundation.wikimedia.org/wiki/Policy:User-Agent_policy
Лицензия: CC BY-SA.
"""
from __future__ import annotations

import asyncio
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.moex_iss_description import parse_moex_iss_instrument_meta

from app.moex_iss import iss_httpx_client, moex_base_url

STORED_SUMMARY_MAX_SENTENCES = 4
STORED_SUMMARY_MAX_CHARS = 1800
# Минимальная длина сохраняемого текста (после limit_to_sentences).
MIN_STORED_DESCRIPTION_CHARS = 70
# Для пути Wikidata без полного совпадения по probe — минимальный rank заголовка по токенам MOEX.
MIN_TITLE_RANK_WIKIDATA_FALLBACK = 7

WIKI_HEADERS = {
    "User-Agent": "InvestmentDiplomaApp/1.0 (educational project; Python httpx; no contact)",
    "Accept": "application/json",
}

WD_HEADERS = {
    **WIKI_HEADERS,
    "Accept": "application/sparql-results+json",
}

ISIN_PATTERN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def limit_to_sentences(text: str, max_sentences: int = 4, max_chars: int = 1800) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    raw = re.sub(r"\s+", " ", raw)
    parts = re.split(r"(?<=[.!?…])\s+", raw)
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if len(p) < 12:
            continue
        out.append(p)
        if len(out) >= max_sentences:
            break
    if not out:
        out = [raw[:max_chars]]
    s = " ".join(out)
    if len(s) > max_chars:
        s = s[: max_chars + 1].rsplit(" ", 1)[0]
        if s and s[-1] not in ".!?…":
            s += "."
    return s


def _is_bad_wiki_extract(extract: str) -> bool:
    """Отсекаем дизамбиги и явно нерелевантные лиды. Не использовать общие слова вроде «компания» — они есть почти везде."""
    if len(extract) < 48:
        return True
    low = extract.lower()
    bad_markers = (
        "значения термина",
        "может означать",
        "значения —",
        "не путать с",
        "см. также:",
        "список статей",
        "многозначный термин",
        "одноимённ",
        "одноименн",
        "одноимённый населённый пункт",
        "населённый пункт",
        "известно несколько значений",
        "значения термина «",
    )
    return any(m in low for m in bad_markers)


def _significant_tokens(*parts: Optional[str]) -> List[str]:
    """Значимые слова из краткого/полного/лат. названия (для сверки с текстом статьи)."""
    out: List[str] = []
    seen: set[str] = set()
    for s in parts:
        if not s:
            continue
        s = re.sub(r'[«»"\'\[\]()]+', " ", s)
        s = re.sub(
            r"\b(ПАО|ОАО|ЗАО|НАО|АО|ап|ао|dr|etf|пиф|бпиф)\b",
            " ",
            s,
            flags=re.IGNORECASE,
        )
        for w in re.split(r"[^\wА-Яа-яЁёA-Za-z0-9]+", s):
            w = w.strip()
            if len(w) < 4:
                continue
            lw = w.lower()
            if lw in seen:
                continue
            seen.add(lw)
            out.append(w)
            if len(out) >= 14:
                return out
    return out


def _issuer_covers_text(
    haystack: str,
    short: Optional[str],
    legal: Optional[str],
    latname: Optional[str],
) -> bool:
    """Достаточно ли совпадений названия эмитента с заголовком/лидом статьи."""
    tl = haystack.lower()
    toks = _significant_tokens(short, legal, latname)
    if not toks:
        return False
    hits = sum(1 for t in toks if t.lower() in tl)
    if hits >= 2:
        return True
    if len(toks) == 1:
        return hits == 1 and len(toks[0]) >= 5
    # Один сильный токен (длинное слово из названия) в заголовке/лиде — достаточно
    return hits >= 1 and any(len(t) >= 7 and t.lower() in tl for t in toks)


def _acceptable_summary(
    extract: str, title: str, short: Optional[str], legal: Optional[str], latname: Optional[str]
) -> bool:
    """
    Эмитент должен явно «просматриваться» в теле выдержки, а не только в случайном заголовке.
    Иначе возвращаем None на уровне fetch (в БД не пишем сомнительный текст).
    """
    toks = _significant_tokens(short, legal, latname)
    if not toks:
        return False
    body = (extract or "").lower()[:1800]
    head = ((title or "") + " " + (extract or "")[:450]).lower()
    hits_b = sum(1 for t in toks if t.lower() in body)
    hits_h = sum(1 for t in toks if t.lower() in head)
    if len(toks) == 1:
        return hits_b >= 1 and len(toks[0]) >= 6
    if hits_b >= 2:
        return True
    if hits_b >= 1 and hits_h >= 2:
        return True
    if hits_b >= 1 and any(len(t) >= 9 and t.lower() in body for t in toks):
        return True
    return False


def _search_queries(
    legal: Optional[str], short: Optional[str], latname: Optional[str] = None
) -> List[str]:
    """Без тикера — тикер даёт ложные статьи (события, общие слова). LATNAME — для иностранных эмитентов."""
    seen: set[str] = set()
    out: List[str] = []

    def add(s: Optional[str]) -> None:
        if not s:
            return
        t = str(s).strip()
        if len(t) < 3 or t in seen:
            return
        seen.add(t)
        out.append(t)

    add(short)
    add(legal)
    add(latname)
    if legal:
        simplified = re.sub(
            r"\s+(ПАО|ОАО|ЗАО|НАО|АО)\s+.*$",
            "",
            legal.strip(),
            flags=re.IGNORECASE,
        ).strip()
        add(simplified)
    return out[:8]


async def _wikidata_ru_wikipedia_titles_for_isin(
    client: httpx.AsyncClient, isin: str
) -> List[str]:
    """Все варианты заголовков ru.wikipedia по ISIN (не только первый результат Wikidata)."""
    isin_u = isin.strip().upper()
    if not ISIN_PATTERN.match(isin_u):
        return []
    query = (
        "SELECT ?wp WHERE { "
        f'?item wdt:P1278 "{isin_u}" . '
        "?wp schema:about ?item . "
        'FILTER(CONTAINS(STR(?wp), "ru.wikipedia.org/wiki/")) '
        "} LIMIT 8"
    )
    titles: List[str] = []
    seen_lower: set[str] = set()
    try:
        r = await client.get(
            "https://query.wikidata.org/sparql",
            params={"query": query, "format": "json"},
            headers=WD_HEADERS,
            timeout=25.0,
        )
        if r.status_code != 200:
            return []
        data = r.json()
        bindings = (data.get("results") or {}).get("bindings") or []
        for b in bindings:
            wp = b.get("wp", {}).get("value")
            if not wp or "ru.wikipedia.org/wiki/" not in wp:
                continue
            tail = wp.split("/wiki/", 1)[-1]
            title = unquote(tail).replace("_", " ")
            if not title:
                continue
            k = title.lower()
            if k in seen_lower:
                continue
            seen_lower.add(k)
            titles.append(title)
    except Exception:
        return []
    return titles


async def _wiki_search_titles(client: httpx.AsyncClient, query: str) -> List[str]:
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "srlimit": "15",
        "srnamespace": "0",
        "format": "json",
    }
    r = await client.get(
        "https://ru.wikipedia.org/w/api.php",
        params=params,
        headers=WIKI_HEADERS,
    )
    if r.status_code != 200:
        return []
    data = r.json()
    hits = (data.get("query") or {}).get("search") or []
    titles = []
    for h in hits:
        t = h.get("title")
        if not t:
            continue
        tl = t.lower()
        if "значения" in tl or "одноим" in tl or ("список" in tl and "год" in tl):
            continue
        titles.append(t)
    return titles


def _title_rank(title: str, tokens: List[str]) -> int:
    tl = title.lower()
    score = 0
    for tok in tokens:
        if tok.lower() in tl:
            score += min(len(tok), 12)
    return score


async def _wiki_summary_extract(client: httpx.AsyncClient, title: str) -> Optional[str]:
    path_title = quote(title.replace(" ", "_"), safe="")
    url = f"https://ru.wikipedia.org/api/rest_v1/page/summary/{path_title}"
    r = await client.get(url, headers=WIKI_HEADERS)
    if r.status_code != 200:
        return None
    data = r.json()
    if data.get("type") == "disambiguation":
        return None
    extract = data.get("extract")
    if not extract or not isinstance(extract, str):
        return None
    extract = re.sub(r"<[^>]+>", "", extract).strip()
    if _is_bad_wiki_extract(extract):
        return None
    return extract


async def fetch_company_summary_ru(
    client: httpx.AsyncClient,
    moex_base: str,
    ticker: str,
) -> Optional[str]:
    """
    MOEX (NAME, SHORTNAME, ISIN, LATNAME) → Wikidata по ISIN или поиск ru.wikipedia по названию.
    Возвращает текст только при прохождении проверок; иначе None (в БД не записываем).
    """
    t = ticker.upper().strip()
    if not t:
        return None
    try:
        async with iss_httpx_client(moex_base) as iss:
            r = await iss.get(
                f"{moex_base.rstrip('/')}/securities/{t}.json",
                params={"iss.meta": "off", "iss.only": "description"},
            )
        payload: Dict[str, Any] = {}
        if r.status_code == 200:
            payload = r.json()
    except Exception:
        payload = {}

    legal, short, isin, latname = parse_moex_iss_instrument_meta(payload)
    tokens = _significant_tokens(short, legal, latname)

    # 1) Wikidata → ru.wikipedia по ISIN (пробуем все варианты ссылок из ответа)
    if isin and tokens:
        for wd_title in await _wikidata_ru_wikipedia_titles_for_isin(client, isin):
            extract = await _wiki_summary_extract(client, wd_title)
            if not extract:
                continue
            if not _acceptable_summary(extract, wd_title, short, legal, latname):
                continue
            probe = (wd_title + " " + extract[:1200]).lower()
            rank = _title_rank(wd_title, tokens)
            if not _issuer_covers_text(probe, short, legal, latname) and rank < MIN_TITLE_RANK_WIKIDATA_FALLBACK:
                continue
            clipped = limit_to_sentences(
                extract,
                max_sentences=STORED_SUMMARY_MAX_SENTENCES,
                max_chars=STORED_SUMMARY_MAX_CHARS,
            )
            if len(clipped) >= MIN_STORED_DESCRIPTION_CHARS:
                return clipped

    # 2) Поиск по названию, только если есть хотя бы одно значимое слово
    if not tokens:
        return None

    for q in _search_queries(legal, short, latname):
        titles = await _wiki_search_titles(client, q)
        ranked = sorted(titles, key=lambda ti: -_title_rank(ti, tokens))
        for title in ranked[:10]:
            extract = await _wiki_summary_extract(client, title)
            if not extract:
                continue
            probe = (title + " " + extract[:1200]).lower()
            if not _issuer_covers_text(probe, short, legal, latname):
                continue
            if not _acceptable_summary(extract, title, short, legal, latname):
                continue
            clipped = limit_to_sentences(
                extract,
                max_sentences=STORED_SUMMARY_MAX_SENTENCES,
                max_chars=STORED_SUMMARY_MAX_CHARS,
            )
            if len(clipped) >= MIN_STORED_DESCRIPTION_CHARS:
                return clipped
    return None


def print_wiki_progress_line(done: int, total: int, ticker: str, bar_width: int = 28) -> None:
    """Однострочный прогресс в stdout (\\r). После серии вызовов сделайте print() для новой строки."""
    if total <= 0:
        return
    frac = min(1.0, max(0.0, done / total))
    filled = int(bar_width * frac)
    bar = "#" * filled + "-" * (bar_width - filled)
    pct = 100.0 * frac
    tk = (ticker or "")[:12]
    sys.stdout.write(f"\r  Описания [{bar}] {done}/{total} ({pct:5.1f}%) {tk:<12}")
    sys.stdout.flush()


async def apply_company_descriptions_to_db(
    db: AsyncSession,
    tickers: List[str],
    moex_base: Optional[str] = None,
    concurrency: int = 3,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> int:
    """Пишет развёрнутый текст в market_data.company_description; commit.

    progress_callback: вызывается после каждого тикера в пакете — (done, batch_total, ticker),
    где done от 1 до batch_total (порядок завершения произвольный из-за параллелизма).
    """
    tickers_u = list({x.upper().strip() for x in tickers if x and str(x).strip()})
    if not tickers_u:
        return 0
    moex_base = moex_base or moex_base_url()
    sem = asyncio.Semaphore(concurrency)
    n_total = len(tickers_u)
    lock = asyncio.Lock()
    finished = [0]

    async with httpx.AsyncClient(timeout=45.0, headers=WIKI_HEADERS) as http_client:

        async def one(ticker: str) -> Optional[Tuple[str, str]]:
            pair: Optional[Tuple[str, str]] = None
            async with sem:
                try:
                    txt = await fetch_company_summary_ru(http_client, moex_base, ticker)
                    await asyncio.sleep(0.45)
                    if txt:
                        pair = (ticker, txt)
                except Exception:
                    pair = None
            if progress_callback:
                async with lock:
                    finished[0] += 1
                    progress_callback(finished[0], n_total, ticker)
            return pair

        pairs = [p for p in await asyncio.gather(*[one(t) for t in tickers_u]) if p]
    if not pairs:
        return 0
    for t, txt in pairs:
        await db.execute(
            text("UPDATE market_data SET company_description = :txt WHERE ticker = :t"),
            {"txt": txt, "t": t},
        )
    await db.commit()
    return len(pairs)
