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
парсери, автоматизація, PostgreSQL, SQLite, Docker, Railway, Linux VPS, інтеграція API та ШІ.

Правила оцінки (score від 1 до 10):
- 9-10: Ідеальне замовлення під стек — створення або доопрацювання Telegram/Discord-бота,
  парсера, FastAPI-бекенду, або швидка задача на деплой (Docker, VPS, Railway) чи фікс багів у Python-коді,
  де адекватні умови і низька конкуренція.
- 7-8: Хороше релевантне замовлення на Python / деплой / фікс помилок, але є нюанси (вища конкуренція, трохи розмите ТЗ або скромний бюджет).
- 5-6: Частково підходить, але потребує стороннього стеку або ТЗ дуже нечітке.
- 1-4: Зовсім не наш стек (дизайн, WordPress, 1C, верстка, копірайтинг, відеомонтаж, SMM).

Додаткові правила:
- Враховуй кількість відгуків: якщо вже 15+ відгуків, знижуй оцінку на 1-2 бали; якщо 0-3 відгуки — це плюс.
- Якщо score >= 7, напиши лаконічну, професійну чернетку відгуку мовою замовлення (без води,
  з фокусом на технічне рішення і 1-2 уточнюючих питання). Якщо score < 7, залиш draft_bid порожнім.
"""

MAX_ANALYZE_ATTEMPTS = 3

async def analyze_new_orders(db: AsyncSession, limit: int = 5) -> dict[str, int]:
    if not settings.gemini_api_key:
        raise ValueError("GEMINI_API_KEY не задано у файлі .env")

    result = await db.execute(
        select(Order)
        .where(
            Order.status == "new",
            Order.analyze_attempts < MAX_ANALYZE_ATTEMPTS,
        )
        .order_by(Order.created_at.desc())
        .limit(limit)
    )
    orders = list(result.scalars().all())
    if not orders:
        return {"processed": 0, "analyzed": 0, "failed": 0}

    client = genai.Client(api_key=settings.gemini_api_key)
    analyzed = 0
    failed = 0

    for idx, order in enumerate(orders):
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
            parsed = AIAnalysisResult.model_validate_json(response.text)
            order.ai_score = parsed.score
            order.ai_reason = parsed.reason
            order.draft_bid = parsed.draft_bid or None
            order.status = "analyzed"
            analyzed += 1
            await db.commit()
        except Exception as e:
            err_text = str(e)
            failed += 1
            if "429" in err_text or "RESOURCE_EXHAUSTED" in err_text:
                print("[AI] Вичерпано квоту Gemini (429). Зупиняю поточну пачку.")
                break
            if "503" in err_text or "UNAVAILABLE" in err_text:
                print(f"[AI] Тимчасово недоступно (503) для замовлення {order.id}, спробую пізніше.")
            else:
                order.analyze_attempts += 1
                if order.analyze_attempts >= MAX_ANALYZE_ATTEMPTS:
                    order.status = "failed"
                await db.commit()
                print(f"[AI] Помилка замовлення {order.id} (спроба {order.analyze_attempts}): {type(e).__name__}")

        if idx < len(orders) - 1:
            await asyncio.sleep(13)

    return {"processed": len(orders), "analyzed": analyzed, "failed": failed}