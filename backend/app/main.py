from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import asyncio

from app.config import settings
from app.database import init_db
from app.routers import auth, users, portfolio, market, analytics, maintenance, admin
from app.scripts.load_moex_currency_rates import load_moex_currency_rates
from app.services.scheduled_data_sync_service import start_data_sync_scheduler

app = FastAPI(
    title=settings.APP_NAME,
    description="Investment analysis service with MOEX integration",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(auth.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(portfolio.router, prefix="/api")
app.include_router(market.router, prefix="/api")
app.include_router(analytics.router, prefix="/api")
app.include_router(maintenance.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
_currency_rates_task = None
_data_sync_task = None


@app.on_event("startup")
async def startup_event():
    await init_db()
    global _currency_rates_task, _data_sync_task

    async def _currency_rates_loop():
        while True:
            try:
                print("[FX] scheduled update started")
                await load_moex_currency_rates()
                print("[FX] scheduled update completed")
            except Exception as e:
                print(f"[FX] scheduled update failed: {e}")
            await asyncio.sleep(60 * 60)  # every hour

    _currency_rates_task = asyncio.create_task(_currency_rates_loop())

    _data_sync_task = start_data_sync_scheduler()


@app.on_event("shutdown")
async def shutdown_event():
    global _currency_rates_task, _data_sync_task
    if _currency_rates_task:
        _currency_rates_task.cancel()
    if _data_sync_task:
        _data_sync_task.cancel()


@app.get("/health")
async def health_check():
    return {"status": "healthy"}


@app.get("/")
async def root():
    return {
        "name": settings.APP_NAME,
        "version": "1.0.0",
        "docs": "/docs",
    }
