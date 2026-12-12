"""Загрузка всех выплат. Запуск: python -m app.scripts.load_all_payments."""

import asyncio
from app.scripts.load_fund_payments import load_fund_payments
from app.scripts.load_market_payments import run_bond_coupons_sync, run_payment_imports, run_stock_dividends_sync


async def main():
    await run_payment_imports(run_stock_dividends_sync, run_bond_coupons_sync, load_fund_payments)


if __name__ == "__main__":
    asyncio.run(main())
