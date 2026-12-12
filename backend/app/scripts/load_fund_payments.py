"""Загрузка распределений фондов и ETF из ISS в payments."""

import asyncio

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.market_data import MarketData
from app.models.payments import PaymentType
from app.models.portfolio import AssetClass
from app.moex_iss import iss_session
from app.scripts.load_market_payments import load_dividends_for_stocks
from app.services.sync_progress_reporter import SyncProgressReporter


async def load_fund_payments(reporter: SyncProgressReporter | None = None):
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(MarketData.id, MarketData.ticker, MarketData.name)
            .where(MarketData.asset_class.in_([AssetClass.FUND, AssetClass.ETF]))
            .order_by(MarketData.ticker)
        )
        funds = result.all()
        if funds:
            async with iss_session() as session:
                return await load_dividends_for_stocks(db, session, funds, reporter, PaymentType.FUND_DISTRIBUTION)
        if reporter:
            reporter.progress(0, 0, "нет фондов в market_data")
        return {}


if __name__ == "__main__":
    asyncio.run(load_fund_payments())
