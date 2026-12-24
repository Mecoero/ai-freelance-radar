import asyncio
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.order import Order


class AIAnalysisResult(BaseModel):
    score: int = Field(ge=1, le=10, description="Оцінка релевантності від 1 до 10")
    reason: str = Field(description="Коротке пояснення оцінки (1-2 речення українською)")
    draft_bid: str = Field(
        description="Коротка чернетка відгуку клієнту (якщо score >= 7), інакше порожній рядок"
    )


SYSTEM_PROMPT = """
Ти — асистент Python-розробника, який оцінює фріланс-замовлення.
Стек розробника: Python, FastAPI, Telegram-боти (aiogram), Discord-боти (discord.py),
парсери, автоматизація, PostgreSQL, SQLite, Docker, інтеграція API та ШІ.

Правила оцінки (score від 1 до 10):
- 8-10: ідеально підходить під стек (боти, бекенд на Python/FastAPI, парсинг, автоматизація).
- 5-7: частково підходить або розмите ТЗ, але реально зробити на Python.
- 1-4: зовсім не наш стек (дизайн, WordPress, 1C, верстка, копірайтинг, відеомонтаж тощо).

Якщо score >= 7, напиши лаконічну, професійну чернетку відгуку мовою замовлення (без води,
з фокусом на технічне рішення і 1-2 уточнюючих питання). Якщо score < 7, залиш draft_bid порожнім.
- Враховуй кількість відгуків: якщо вже 20+ відгуків, знижуй оцінку на 1-2 бали через високу конкуренцію; якщо 0-3 відгуки — це перевага.
"""


async def analyze_new_orders(db: AsyncSession, limit: int = 5) -> dict[str, int]:
    if not settings.gemini_api_key:
        raise ValueError("GEMINI_API_KEY не задано у файлі .env")

    result = await db.execute(
        select(Order)
        .where(Order.status == "new")
        .order_by(Order.created_at.desc())
        .limit(limit)
    )
    orders = list(result.scalars().all())
    if not orders:
        return {"processed": 0, "analyzed": 0, "failed": 0}

    client = genai.Client(api_key=settings.gemini_api_key)
    analyzed = 0
    failed = 0

    for order in orders:
        bids_info = (
            str(order.bids_count) if order.bids_count is not None else "невідомо"
        )
        prompt = (
            f"{SYSTEM_PROMPT}\n\n"
            f"Майданчик: {order.source}\n"
            f"Кількість відгуків/ставок: {bids_info}\n"
            f"Назва замовлення: {order.title}\n"
            f"Опис: {order.description[:2000]}"
        )
        try:
            response = await client.aio.models.generate_content(
                model=settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=AIAnalysisResult,
                    temperature=0.3,
                ),
            )
            analysis = AIAnalysisResult.model_validate_json(response.text)

            order.ai_score = analysis.score
            order.ai_reason = analysis.reason
            order.draft_bid = analysis.draft_bid or None
            order.status = "analyzed"
            analyzed += 1
        except Exception as e:
            print(f"Помилка аналізу замовлення {order.id}: {e}")
            failed += 1

        await asyncio.sleep(13)

    await db.commit()
    return {"processed": len(orders), "analyzed": analyzed, "failed": failed}