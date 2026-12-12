"""Запуск импорта выплат MOEX: python -m app.scripts.load_coupons."""

import asyncio

from app.scripts.load_market_payments import run_bond_coupons_sync as load_coupons


if __name__ == "__main__":
    asyncio.run(load_coupons())
