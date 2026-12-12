"""
Сервисное обслуживание: ручной запуск тяжёлых задач (полная синхронизация MOEX → БД).
"""
from __future__ import annotations

import asyncio
import json
from typing import Annotated, AsyncIterator, Optional, Union

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models.user import User
from app.services import scheduled_data_sync_service as moex_sync
from app.services.sync_progress_reporter import SyncProgressReporter, get_moex_sync_progress_snapshot
from app.utils.security import decode_token

router = APIRouter(prefix="/maintenance", tags=["Maintenance"])


async def _resolve_moex_sync_caller(
    request: Request,
    db: AsyncSession,
    sync_token: Optional[str],
) -> Union[User, str]:
    """
    Допуск:
    - заголовок X-MOEX-Sync-Token совпадает с DATA_SYNC_MANUAL_SECRET (если секрет задан);
    - или Bearer JWT подтверждённого администратора.
    Если секрет в .env не задан — только JWT.
    """
    secret = (settings.DATA_SYNC_MANUAL_SECRET or "").strip()
    if secret and sync_token == secret:
        return "token"

    auth = request.headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        detail = (
            "Нужен Bearer JWT"
            + (" или верный X-MOEX-Sync-Token" if secret else "")
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = auth.split(" ", 1)[1].strip()
    payload = decode_token(token)
    if payload.get("type") != "access":
        raise HTTPException(status_code=401, detail="Нужен access token")
    user_id = payload.get("sub")
    if user_id is None or not str(user_id).isdigit():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный токен")

    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Аккаунт отключён")
    if user.role != "admin" or not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Доступ только для подтверждённого администратора",
        )
    return user


async def moex_sync_auth_dependency(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_moex_sync_token: Annotated[Optional[str], Header(alias="X-MOEX-Sync-Token")] = None,
    moex_sync_token: Annotated[
        Optional[str],
        Query(
            description="Тот же секрет, что DATA_SYNC_MANUAL_SECRET — для открытия stream в новой вкладке браузера",
        ),
    ] = None,
) -> Union[User, str]:
    merged = x_moex_sync_token or moex_sync_token
    return await _resolve_moex_sync_caller(request, db, merged)


@router.post("/moex-full-sync", status_code=status.HTTP_202_ACCEPTED)
async def trigger_moex_full_sync(
    _caller: Union[User, str] = Depends(moex_sync_auth_dependency),
):
    """
    Поставить в очередь полную синхронизацию market_data + payments с MOEX (выполняется в фоне).
    Повторный запуск, пока идёт предыдущий, вернёт 409.
    """
    started, msg = moex_sync.schedule_manual_full_sync()
    if not started:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Синхронизация уже выполняется. Дождитесь завершения или проверьте GET .../moex-full-sync/status",
        )
    return {
        "detail": "Синхронизация запущена в фоне",
        "status": msg,
        "watch_progress": "GET /api/maintenance/moex-full-sync/progress (опрос в Swagger)",
        "live_console": "GET /api/maintenance/moex-full-sync/stream — лента как в консоли (curl -N или новая вкладка с moex_sync_token)",
    }


@router.get("/moex-full-sync/status")
async def moex_full_sync_status(
    _caller: Union[User, str] = Depends(moex_sync_auth_dependency),
):
    """Текущее состояние ручной синхронизации (running / completed / failed)."""
    return moex_sync.get_manual_sync_status()


@router.get("/moex-full-sync/stream")
async def moex_full_sync_stream(
    _caller: Union[User, str] = Depends(moex_sync_auth_dependency),
):
    """
    «Консоль» в реальном времени: Server-Sent Events (текстовые строки как в терминале).

    **Swagger** обычно буферизует ответ до конца — живую ленту смотрите так:
    - откройте в **новой вкладке** URL (см. ниже) с `moex_sync_token`, если задан `DATA_SYNC_MANUAL_SECRET`;
    - или в терминале: `curl -N -H "Authorization: Bearer TOKEN" http://localhost:8000/api/maintenance/moex-full-sync/stream`

    Пока идёт этот поток, параллельный POST `/moex-full-sync` вернёт 409.
    """
    async def event_source() -> AsyncIterator[bytes]:
        q: asyncio.Queue[Optional[str]] = asyncio.Queue(maxsize=2000)
        reporter = SyncProgressReporter(stream_queue=q)

        async def runner() -> Optional[str]:
            try:
                await moex_sync.run_full_data_sync(reporter)
                return None
            except Exception as exc:
                return str(exc)
            finally:
                if q.full():
                    q.get_nowait()
                q.put_nowait(None)

        task = asyncio.create_task(runner())
        try:
            while True:
                chunk = await q.get()
                if chunk is None:
                    break
                payload = json.dumps({"line": chunk}, ensure_ascii=False)
                yield f"data: {payload}\n\n".encode("utf-8")
            error = await task
            if error is not None:
                err_line = json.dumps({"error": error}, ensure_ascii=False)
                yield f"data: {err_line}\n\n".encode("utf-8")
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/moex-full-sync/progress")
async def moex_full_sync_progress(
    _caller: Union[User, str] = Depends(moex_sync_auth_dependency),
):
    """
    Текущий этап и счётчики обновления (для опроса из Swagger: нажимайте Execute снова).
    Поле `job` — только **ручной** запуск; `progress` — последнее состояние полосы синхронизации
    (подходит и для ночного авто-запуска: там будет тот же снимок).
    """
    return {
        "job": moex_sync.get_manual_sync_status(),
        "progress": get_moex_sync_progress_snapshot(),
    }
