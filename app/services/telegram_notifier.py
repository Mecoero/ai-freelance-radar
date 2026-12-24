import html

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.order import Order


def format_order_message(order: Order) -> str:
    title = html.escape(order.title)
    reason = html.escape(order.ai_reason or "Без пояснення")
    url = html.escape(order.url)
    draft = html.escape((order.draft_bid or "")[:2000])

    header = (
        f"🤖 <b>АВТО-ВІДГУК ВІДПРАВЛЕНО ({order.ai_score}/10)</b>"
        if order.status == "auto_bid"
        else f"🔥 <b>Нове замовлення ({order.ai_score}/10)</b>"
    )
    bids_line = (
        f"👥 Відгуків: <b>{order.bids_count}</b>\n"
        if order.bids_count is not None
        else ""
    )

    text = (
        f"{header} [{html.escape(order.source)}]\n\n"
        f"<b>{title}</b>\n"
        f"{bids_line}"
        f"💡 <i>{reason}</i>\n\n"
        f'🔗 <a href="{url}">Відкрити на біржі</a>'
    )
    if draft:
        text += f"\n\n📝 <b>Чернетка відгуку:</b>\n<pre>{draft}</pre>"
    return text


async def notify_top_orders(db: AsyncSession, limit: int = 10) -> dict[str, int]:
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        raise ValueError("TELEGRAM_BOT_TOKEN або TELEGRAM_CHAT_ID не задано у .env")

    result = await db.execute(
        select(Order)
        .where(
            Order.status.in_(["analyzed", "auto_bid"]),
            Order.ai_score >= settings.notify_min_score,
        )
        .order_by(Order.ai_score.desc(), Order.id.desc())
        .limit(limit)
    )
    orders = list(result.scalars().all())
    if not orders:
        return {"found": 0, "sent": 0, "failed": 0}

    api_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    sent = 0
    failed = 0

    async with httpx.AsyncClient(timeout=15.0) as client:
        for order in orders:
            payload = {
                "chat_id": settings.telegram_chat_id,
                "text": format_order_message(order),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            try:
                response = await client.post(api_url, json=payload)
                if response.is_error:
                    print(
                        f"[Telegram] Помилка відправки замовлення {order.id}: "
                        f"HTTP {response.status_code}"
                    )
                    failed += 1
                    continue

                order.status = "notified"
                await db.commit()
                sent += 1
            except httpx.HTTPError as e:
                print(
                    f"[Telegram] Мережева помилка для замовлення {order.id}: "
                    f"{type(e).__name__}"
                )
                failed += 1

    return {"found": len(orders), "sent": sent, "failed": failed}