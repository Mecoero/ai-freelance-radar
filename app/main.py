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