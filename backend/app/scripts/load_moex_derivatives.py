"""Обновление биржевых фондов, фьючерсов и опционов через общий импорт ISS."""

import asyncio

from app.scripts.load_moex_catalog import load_moex_catalog
from app.services.sync_progress_reporter import SyncProgressReporter


async def load_derivatives(reporter: SyncProgressReporter | None = None):
    for asset_class in ("FUND", "FUTURES", "OPTIONS"):
        await load_moex_catalog(asset_class, reporter)


if __name__ == "__main__":
    asyncio.run(load_derivatives())
