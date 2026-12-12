"""Импорт выплат с локальными настройками backend."""

import asyncio

from app.scripts.load_all_payments import main


if __name__ == "__main__":
    asyncio.run(main())
