"""Запуск импорта выплат MOEX: python -m app.scripts.load_dividends."""

import asyncio

from app.scripts.load_market_payments import run_stock_dividends_sync as load_dividends


if __name__ == "__main__":
    asyncio.run(load_dividends())
