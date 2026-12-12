"""
По расписанию поэтапно обновляет market_data и выплаты (MOEX → PostgreSQL).
Прогресс — через SyncProgressReporter (одна актуальная строка на этап).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from app.models import DataSyncSchedule
from app.moex_iss import MOEXImportError
from app.services.sync_progress_reporter import (
    SyncProgressReporter,
    reset_moex_sync_progress_snapshot,
)

logger = logging.getLogger(__name__)

# Один одновременный полный прогон (ручной stream, фон POST, ночной cron)
run_full_sync_lock = asyncio.Lock()

MSK_TZ = ZoneInfo("Europe/Moscow")


class PartialSyncError(MOEXImportError):
    """Некоторые этапы синхронизации завершились ошибкой."""


def get_nightly_sync_time() -> tuple[int, int]:
    parts = (settings.DATA_SYNC_AT or "00:00").strip().split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return 0, 0
    return max(0, min(hour, 23)), max(0, min(minute, 59))


async def get_nightly_sync_enabled(db: AsyncSession) -> bool:
    schedule = await db.get(DataSyncSchedule, 1)
    return schedule.enabled if schedule is not None else settings.DATA_SYNC_ENABLED


def seconds_until_msk(hour: int, minute: int) -> float:
    """Секунды до следующего наступления hour:minute по московскому времени (Europe/Moscow)."""
    now = datetime.now(MSK_TZ)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def run_full_data_sync(
    reporter: Optional[SyncProgressReporter] = None, *, scheduled: bool = False,
) -> bool:
    """Запускает импорт и возвращает False, если ночной запуск отключён."""
    async with run_full_sync_lock:
        if scheduled:
            async with AsyncSessionLocal() as db:
                if not await get_nightly_sync_enabled(db):
                    return False
            logger.info("Запуск ночной синхронизации данных MOEX")

        reset_moex_sync_progress_snapshot()
        r = reporter or SyncProgressReporter()

        await _run_full_data_sync_impl(r)
        return True


async def _run_full_data_sync_impl(r: SyncProgressReporter) -> None:
    from app.scripts.load_moex_stocks import load_moex_stocks
    from app.scripts.load_moex_bonds import load_moex_bonds
    from app.scripts.load_moex_currency import load_moex_currency
    from app.scripts.load_moex_funds import load_moex_funds
    from app.scripts.load_moex_currency_rates import load_moex_currency_rates
    from app.scripts.load_moex_futures import load_moex_futures
    from app.scripts.load_moex_options import load_moex_options
    from app.scripts.load_market_payments import run_stock_dividends_sync, run_bond_coupons_sync
    from app.scripts.load_fund_payments import load_fund_payments

    stages = [
        ("Акции (market_data)", load_moex_stocks),
        ("Облигации (market_data)", load_moex_bonds),
        ("Валютные пары (market_data)", load_moex_currency),
        ("Курсы валют (currency_pair_rates)", load_moex_currency_rates),
        ("Фонды и ETF (market_data)", load_moex_funds),
        ("Фьючерсы (market_data)", load_moex_futures),
        ("Опционы (market_data)", load_moex_options),
        ("Выплаты: дивиденды по акциям (payments)", run_stock_dividends_sync),
        ("Выплаты: купоны и амортизация по облигациям (payments)", run_bond_coupons_sync),
        ("Выплаты: распределения фондов/ETF (payments)", load_fund_payments),
    ]

    errors = []
    for title, fn in stages:
        r.set_stage(title)
        try:
            await fn(r)
            r.end_stage("OK")
        except Exception as exc:
            detail = str(exc) if isinstance(exc, MOEXImportError) else "подробности в журнале backend"
            errors.append(f"{title} — {detail}")
            r.log_line(f"ошибка на этапе «{title}»: {detail}")
            logger.exception("Data sync stage failed: %s", title)

    if errors:
        result = f"Успешно завершено этапов {len(stages) - len(errors)} из {len(stages)}."
        error_class = PartialSyncError if len(errors) < len(stages) else MOEXImportError
        raise error_class(f"{result} " + " · ".join(errors))


async def data_sync_scheduler_loop() -> None:
    """В назначенное время проверяет настройку и запускает синхронизацию."""
    hour, minute = get_nightly_sync_time()
    while True:
        delay = seconds_until_msk(hour, minute)
        logger.info(
            "Следующая проверка расписания MOEX через %.0f с (в %02d:%02d МСК)",
            delay,
            hour,
            minute,
        )
        await asyncio.sleep(delay)
        try:
            if await run_full_data_sync(scheduled=True):
                logger.info("Ночная синхронизация данных MOEX завершена")
            else:
                logger.info("Ночная синхронизация MOEX отключена")
        except PartialSyncError as exc:
            logger.warning("Синхронизация MOEX завершилась с ошибками. %s", exc)
        except Exception:
            logger.exception("Полная синхронизация данных MOEX прервана ошибкой")
        # небольшая пауза, чтобы не зациклиться в тот же секундный интервал
        await asyncio.sleep(2.0)


def start_data_sync_scheduler() -> asyncio.Task:
    return asyncio.create_task(data_sync_scheduler_loop(), name="moex_data_sync_scheduler")


# --- Ручной запуск (фон), независимо от ночного расписания ---

_manual_sync_task: Optional[asyncio.Task] = None


def schedule_manual_full_sync() -> tuple[bool, str]:
    """
    Старт полной синхронизации в фоне.
    Возвращает (True, 'started') или (False, 'already_running').
    """
    global _manual_sync_task

    if run_full_sync_lock.locked() or (_manual_sync_task is not None and not _manual_sync_task.done()):
        return False, "already_running"

    async def _job() -> None:
        reporter = SyncProgressReporter()
        try:
            logger.info("Ручной запуск полной синхронизации MOEX")
            await run_full_data_sync(reporter)
            logger.info("Ручная полная синхронизация MOEX завершена")
        except PartialSyncError as exc:
            logger.warning("Ручная синхронизация MOEX завершилась с ошибками. %s", exc)
            raise
        except Exception:
            logger.exception("Ручная полная синхронизация MOEX завершилась ошибкой")
            raise

    _manual_sync_task = asyncio.create_task(_job(), name="manual_moex_full_sync")
    return True, "started"


def get_manual_sync_status() -> dict:
    """Состояние последнего/текущего ручного запуска."""
    global _manual_sync_task
    if _manual_sync_task is None:
        return {"running": False, "state": "never_started"}
    if not _manual_sync_task.done():
        return {"running": True, "state": "in_progress"}
    if _manual_sync_task.cancelled():
        return {"running": False, "state": "cancelled"}
    exc = _manual_sync_task.exception()
    if exc is not None:
        state = "completed_with_errors" if isinstance(exc, PartialSyncError) else "failed"
        return {"running": False, "state": state, "error": str(exc)}
    return {"running": False, "state": "completed"}
