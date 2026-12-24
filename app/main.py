import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import get_db
from app.models.order import Order
from app.schemas.order import OrderRead
from app.services.ai_analyzer import analyze_new_orders
from app.services.rss_parser import sync_all_orders
from app.services.scheduler import scheduler_loop
from app.services.telegram_notifier import notify_top_orders


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = None
    if settings.enable_scheduler:
        task = asyncio.create_task(scheduler_loop())
    try:
        yield
    finally:
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="AI Freelance Radar", version="0.2.0", lifespan=lifespan)


@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.post("/orders/sync")
async def sync_orders(db: AsyncSession = Depends(get_db)):
    return await sync_all_orders(db)


@app.post("/orders/analyze")
async def analyze_orders(
    limit: int = Query(default=5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await analyze_new_orders(db, limit=limit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/orders/notify")
async def notify_orders(
    limit: int = Query(default=10, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await notify_top_orders(db, limit=limit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/orders", response_model=list[OrderRead])
async def list_orders(
    limit: int = Query(default=20, ge=1, le=100),
    min_score: int | None = Query(default=None, ge=1, le=10),
    db: AsyncSession = Depends(get_db),
):
    query = select(Order).order_by(Order.created_at.desc(), Order.id.desc()).limit(limit)
    if min_score is not None:
        query = query.where(Order.ai_score >= min_score)
    result = await db.execute(query)
    return list(result.scalars().all())