import re

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.order import Order


def extract_fh_project_id(order: Order) -> str | None:
    if order.external_id.startswith("fh_"):
        return order.external_id.removeprefix("fh_")
    match = re.search(r"/(\d+)\.html", order.url)
    return match.group(1) if match else None


def parse_budget_uah(budget_str: str | None) -> tuple[int, str]:
    if budget_str:
        match = re.search(r"(\d+)\s*([A-Z]{3})?", budget_str)
        if match:
            amount = int(match.group(1))
            currency = match.group(2) or "UAH"
            if amount > 0:
                return amount, currency
    return settings.auto_bid_default_budget_uah, "UAH"


async def auto_bid_super_orders(db: AsyncSession, limit: int = 3) -> dict[str, int]:
    if not settings.auto_bid_enabled or not settings.freelancehunt_api_token:
        return {"eligible": 0, "sent": 0, "failed": 0}

    result = await db.execute(
        select(Order)
        .where(
            Order.source == "freelancehunt",
            Order.status == "analyzed",
            Order.ai_score >= settings.auto_bid_min_score,
            Order.draft_bid.is_not(None),
        )
        .order_by(Order.ai_score.desc(), Order.id.desc())
        .limit(limit)
    )
    orders = list(result.scalars().all())
    if not orders:
        return {"eligible": 0, "sent": 0, "failed": 0}

    sent = 0
    failed = 0

    async with httpx.AsyncClient(timeout=15.0) as client:
        for order in orders:
            project_id = extract_fh_project_id(order)
            if not project_id:
                failed += 1
                continue

            amount, currency = parse_budget_uah(order.budget)
            payload = {
                "days": settings.auto_bid_default_days,
                "budget": {"amount": amount, "currency": currency},
                "safe_type": "employer",
                "comment": order.draft_bid,
                "is_hidden": False,
            }

            try:
                resp = await client.post(
                    f"https://api.freelancehunt.com/v2/projects/{project_id}/bids",
                    headers={
                        "Authorization": f"Bearer {settings.freelancehunt_api_token}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                if resp.is_error:
                    print(
                        f"[AutoBid] Помилка для проєкту {project_id}: "
                        f"HTTP {resp.status_code}"
                    )
                    failed += 1
                    continue

                order.status = "auto_bid"
                await db.commit()
                sent += 1
                print(
                    f"[AutoBid] Авто-відгук відправлено на проєкт {project_id} "
                    f"({order.ai_score}/10)"
                )
            except httpx.HTTPError as e:
                print(
                    f"[AutoBid] Помилка мережі для проєкту {project_id}: "
                    f"{type(e).__name__}"
                )
                failed += 1

    return {"eligible": len(orders), "sent": sent, "failed": failed}