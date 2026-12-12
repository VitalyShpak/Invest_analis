"""Загрузка MOEX ISS. Запуск из backend: python -m app.scripts.load_moex_etf."""

import asyncio

from app.scripts.load_moex_catalog import load_moex_catalog
from app.services.sync_progress_reporter import SyncProgressReporter


async def load_moex_etf(reporter: SyncProgressReporter | None = None):
    return await load_moex_catalog("FUND", reporter)


if __name__ == "__main__":
    asyncio.run(load_moex_etf())
