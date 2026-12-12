from typing import Optional, List
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select, and_

from app.database import get_db
from app.models.user import User
from app.models.payments import Payment, PaymentType
from app.utils.security import get_current_user
from app.services.market_service import MarketService
from app.services.moex_service import MOEXService
from app.services.mock_payments_service import build_security_mock_payments
from app.models.currency_pair_rate import CurrencyPairRate
from app.schemas.market import (
    MarketDataResponse,
    SecurityPaymentItem,
    SecurityPaymentsPage,
    DailyPriceBar,
)

router = APIRouter(prefix="/market", tags=["Market Data"])


def _payment_kind_filter(kind: str):
    kind = (kind or "all").lower()
    if kind == "dividend":
        return Payment.payment_type == PaymentType.DIVIDEND
    if kind == "coupon":
        return Payment.payment_type == PaymentType.COUPON
    if kind == "amortization":
        return Payment.payment_type == PaymentType.AMORTIZATION
    if kind == "fund_distribution":
        return Payment.payment_type == PaymentType.FUND_DISTRIBUTION
    if kind == "all":
        return Payment.payment_type.in_(
            (
                PaymentType.DIVIDEND,
                PaymentType.COUPON,
                PaymentType.AMORTIZATION,
                PaymentType.FUND_DISTRIBUTION,
            )
        )
    raise ValueError("invalid kind")


@router.get("/securities/{ticker}/payments", response_model=SecurityPaymentsPage)
async def get_security_payments(
    ticker: str,
    kind: str = Query(
        "dividend",
        description="dividend | coupon | amortization | fund_distribution | all",
        pattern="^(dividend|coupon|amortization|fund_distribution|all)$",
    ),
    limit: int = Query(10, ge=1, le=50),
    offset: int = Query(0, ge=0, le=100_000),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Пагинированный список выплат по тикеру (из БД, MOEX-загрузчик).
    Сортировка: по дате (payment_date или record_date), новые сверху.
    """
    t = ticker.strip().upper()
    if not t:
        raise HTTPException(status_code=400, detail="Invalid ticker")

    try:
        type_filter = _payment_kind_filter(kind)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid kind")

    base_where = and_(func.upper(Payment.ticker) == t, type_filter)

    total_result = await db.execute(select(func.count()).select_from(Payment).where(base_where))
    total = int(total_result.scalar() or 0)

    order_col = func.coalesce(Payment.payment_date, Payment.record_date)

    rows_result = await db.execute(
        select(Payment)
        .where(base_where)
        .order_by(order_col.desc().nulls_last(), Payment.id.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = rows_result.scalars().all()

    if not total:
        mock_rows, mock_total = build_security_mock_payments(t, kind, limit, offset)
        items = [
            SecurityPaymentItem(
                id=-(offset + idx + 1),
                payment_type=row["payment_type"],
                payment_date=row.get("payment_date"),
                record_date=None,
                value=float(row.get("value") or 0),
                currency=(row.get("currency") or "RUB").upper(),
                value_percent=float(row["coupon_rate"]) if row.get("coupon_rate") is not None else None,
                coupon_period=row.get("coupon_period"),
            )
            for idx, row in enumerate(mock_rows)
        ]
        return SecurityPaymentsPage(items=items, total=mock_total, limit=limit, offset=offset)

    items = [
        SecurityPaymentItem(
            id=p.id,
            payment_type=p.payment_type.value if p.payment_type else "",
            payment_date=p.payment_date,
            record_date=p.record_date,
            value=float(p.value or 0),
            currency=(p.currency or "RUB").upper(),
            value_percent=float(p.value_percent) if p.value_percent is not None else None,
            coupon_period=p.coupon_period,
        )
        for p in rows
    ]

    return SecurityPaymentsPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/securities/list")
async def get_all_securities(
    limit: int = Query(100, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get all securities from DB with auto-refresh from MOEX if stale"""
    market_service = MarketService(db)
    result = await market_service.get_all_securities_from_db(limit)

    return {"securities": result, "total": len(result)}


@router.get("/securities/{ticker}", response_model=MarketDataResponse)
async def get_security_data(
    ticker: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get security data with caching - checks local DB first, then MOEX if needed"""
    market_service = MarketService(db)
    data = await market_service.get_market_data(ticker)
    
    if not data:
        raise HTTPException(status_code=404, detail="Security not found")
    
    return data


@router.get("/securities/{ticker}/history", response_model=List[dict])
async def get_security_history(
    ticker: str,
    from_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    to_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get historical price data from MOEX"""
    market_service = MarketService(db)
    return await market_service.get_historical_data(ticker, from_date, to_date)


@router.get("/securities/{ticker}/candles")
async def get_security_candles(
    ticker: str,
    interval: str = Query("day", regex="^(day|hour)$"),
    from_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    to_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get candle data for charts"""
    market_service = MarketService(db)
    return await market_service.get_candles(ticker, interval, from_date, to_date)


@router.get("/securities/{ticker}/daily-prices", response_model=List[DailyPriceBar])
async def get_security_daily_prices_db(
    ticker: str,
    period: str = Query(
        "1y",
        description="Глубина графика: 1d | 1m | 3m | 6m | 1y",
        pattern="^(1d|1m|3m|6m|1y)$",
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Дневная история цен из таблицы security_daily_prices (загрузка скриптами MOEX)."""
    market_service = MarketService(db)
    raw = await market_service.get_security_daily_prices_db(ticker, period)
    return [DailyPriceBar(**row) for row in raw]


@router.post("/securities/{ticker}/refresh", response_model=MarketDataResponse)
async def refresh_security_data(
    ticker: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Force refresh security data from MOEX"""
    market_service = MarketService(db)
    data = await market_service.refresh_market_data(ticker)
    
    if not data:
        raise HTTPException(status_code=404, detail="Security not found")
    
    return data


@router.get("/search")
async def search_securities(
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Search securities in database"""
    market_service = MarketService(db)
    
    # Search in database
    securities = await market_service.search_in_db(q, limit)
    
    return {"securities": securities, "total": len(securities)}


@router.get("/by-class/{asset_class}")
async def get_securities_by_class(
    asset_class: str,
    limit: int = Query(48, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get securities by asset class from DB with auto-refresh from MOEX if stale"""
    market_service = MarketService(db)
    result, total = await market_service.get_securities_from_db_with_refresh(asset_class, limit, offset)
    
    return {
        "securities": result, 
        "asset_class": asset_class,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + limit) < total
    }


@router.get("/validate/{ticker}")
async def validate_ticker(
    ticker: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Validate if ticker exists on MOEX"""
    moex_service = MOEXService(db)
    
    info = await moex_service.get_security_info(ticker)
    
    if info:
        return {"valid": True, "ticker": ticker.upper(), "name": info.get("name", info.get("short_name"))}
    
    return {"valid": False, "ticker": ticker.upper()}


@router.get("/search-db")
async def search_in_database(
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Search securities in database by ticker or name"""
    market_service = MarketService(db)
    results = await market_service.search_in_db(q, limit)
    
    return {"securities": results, "total": len(results)}


@router.get("/currency-rates")
async def get_currency_rates(
    base: Optional[str] = Query(None, description="Фильтр по base currency, например USD"),
    quote: Optional[str] = Query(None, description="Фильтр по quote currency, например RUB"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Курсы валютных пар из таблицы currency_pair_rates."""
    q = select(CurrencyPairRate).order_by(CurrencyPairRate.pair_code.asc())
    if base:
        q = q.where(func.upper(CurrencyPairRate.base_currency) == base.upper())
    if quote:
        q = q.where(func.upper(CurrencyPairRate.quote_currency) == quote.upper())
    res = await db.execute(q)
    rows = res.scalars().all()
    return {
        "items": [
            {
                "pair_code": r.pair_code,
                "secid": r.secid,
                "board": r.board,
                "base_currency": r.base_currency,
                "quote_currency": r.quote_currency,
                "rate": r.rate,
                "source": r.source,
                "traded_at": r.traded_at,
                "updated_at": r.updated_at,
            }
            for r in rows
        ],
        "total": len(rows),
    }
