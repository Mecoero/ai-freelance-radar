from fastapi import Depends, FastAPI, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.order import Order
from app.schemas.order import OrderRead
from app.services.rss_parser import sync_freelancehunt_orders

app = FastAPI(title="AI Freelance Radar", version="0.1.0")


@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.post("/orders/sync")
async def sync_orders(db: AsyncSession = Depends(get_db)):
    return await sync_freelancehunt_orders(db)


@app.get("/orders", response_model=list[OrderRead])
async def list_orders(
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Order).order_by(Order.created_at.desc()).limit(limit)
    )
    return list(result.scalars().all())
