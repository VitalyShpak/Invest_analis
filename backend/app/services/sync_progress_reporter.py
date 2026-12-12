"""
Единая строка прогресса для поэтапной синхронизации MOEX → БД.
Не печатает поток сообщений: одна строка обновляется через \\r, по завершении этапа — перевод строки.
Дублирует состояние в снимок для GET /api/maintenance/moex-full-sync/progress (Swagger / опрос).
"""

from __future__ import annotations

import asyncio
import sys
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

_snapshot_lock = threading.Lock()
_snapshot: Dict[str, Any] = {
    "stage": "",
    "done": 0,
    "total": 0,
    "remaining": 0,
    "detail": "",
    "updated_at": None,
    "last_message": "",
}


def reset_moex_sync_progress_snapshot() -> None:
    """Сброс перед новым запуском синхронизации."""
    with _snapshot_lock:
        _snapshot["stage"] = "старт"
        _snapshot["done"] = 0
        _snapshot["total"] = 0
        _snapshot["remaining"] = 0
        _snapshot["detail"] = ""
        _snapshot["last_message"] = ""
        _snapshot["updated_at"] = datetime.now(timezone.utc).isoformat()


def get_moex_sync_progress_snapshot() -> Dict[str, Any]:
    """Копия последнего прогресса (для API)."""
    with _snapshot_lock:
        return dict(_snapshot)


def _push_snapshot(stage: str, done: int, total: int, detail: str = "") -> None:
    total_i = max(0, int(total))
    done_i = max(0, min(int(done), total_i)) if total_i else max(0, int(done))
    rem = max(0, total_i - done_i) if total_i else 0
    with _snapshot_lock:
        _snapshot["stage"] = (stage or "").strip() or "этап"
        _snapshot["done"] = done_i
        _snapshot["total"] = total_i
        _snapshot["remaining"] = rem
        _snapshot["detail"] = (detail or "")[:200]
        _snapshot["updated_at"] = datetime.now(timezone.utc).isoformat()


def _push_message(text: str) -> None:
    with _snapshot_lock:
        _snapshot["last_message"] = text[:500]
        _snapshot["updated_at"] = datetime.now(timezone.utc).isoformat()


class SyncProgressReporter:
    """Лаконичный вывод: текущий этап, сколько обработано / всего, сколько осталось."""

    def __init__(
        self,
        width: int = 118,
        stream_queue: Optional[asyncio.Queue[str]] = None,
    ) -> None:
        self._width = width
        self._stage: str = ""
        self._stream_queue = stream_queue

    def _emit_stream(self, text: str) -> None:
        if self._stream_queue is None:
            return
        if self._stream_queue.full():
            self._stream_queue.get_nowait()
        self._stream_queue.put_nowait(text)

    def set_stage(self, title: str) -> None:
        self._stage = (title or "").strip() or "этап"
        _push_snapshot(self._stage, 0, 0, "")
        self._emit_stream(f"\n=== {self._stage} ===\n")
        # Завершаем предыдущую строку прогресса, чтобы новый этап начинался с новой строки
        sys.stdout.write("\n")
        sys.stdout.flush()

    def progress(self, done: int, total: int, detail: str = "") -> None:
        """Обновить одну строку (done — обработано/записано на этом этапе, total — всего элементов)."""
        total = max(0, int(total))
        done = max(0, min(int(done), total)) if total else max(0, int(done))
        remaining = max(0, total - done) if total else 0
        extra = f" | {detail}" if detail else ""
        line = (
            f"[DATA_SYNC] {self._stage} | обновлено: {done} | всего: {total} | осталось: {remaining}{extra}"
        )
        _push_snapshot(self._stage, done, total, detail)
        self._emit_stream(line + "\n")
        if len(line) > self._width:
            line = line[: self._width - 3] + "..."
        else:
            line = line.ljust(self._width)
        sys.stdout.write(f"\r{line}")
        sys.stdout.flush()

    def end_stage(self, summary: Optional[str] = None) -> None:
        msg = f"готово: {self._stage} — {summary}" if summary else f"готово: {self._stage}"
        _push_message(msg)
        self._emit_stream(f"[DATA_SYNC] {msg}\n")
        sys.stdout.write("\n")
        sys.stdout.flush()
        if summary:
            sys.stdout.write(f"[DATA_SYNC] {msg}\n")
            sys.stdout.flush()

    def log_line(self, message: str) -> None:
        """Редкое сообщение (ошибка, итог), с новой строки."""
        _push_message(message)
        self._emit_stream(f"[DATA_SYNC] {message}\n")
        sys.stdout.write("\n")
        sys.stdout.flush()
        sys.stdout.write(f"[DATA_SYNC] {message}\n")
        sys.stdout.flush()
