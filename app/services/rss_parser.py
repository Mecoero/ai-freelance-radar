import re
import feedparser
import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.order import Order

HTML_TAG_RE = re.compile(r"<[^>]+>")


def clean_html(raw_text: str) -> str:
    return HTML_TAG_RE.sub("", raw_text or "").strip()


async def sync_freelancehunt_orders(db: AsyncSession) -> dict[str, int]:
    headers = {"User-Agent": "AI-Freelance-Radar/0.1"}
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        response = await client.get(settings.freelancehunt_rss_url, headers=headers)
        response.raise_for_status()

    feed = feedparser.parse(response.text)
    entries = feed.entries
    if not entries:
        return {"fetched": 0, "added": 0}

    candidate_ids = [
        str(entry.get("id") or entry.get("link"))
        for entry in entries
        if entry.get("id") or entry.get("link")
    ]

    result = await db.execute(
        select(Order.external_id).where(Order.external_id.in_(candidate_ids))
    )
    existing_ids = set(result.scalars().all())

    new_orders: list[Order] = []
    seen_in_batch: set[str] = set()

    for entry in entries:
        ext_id = str(entry.get("id") or entry.get("link") or "")
        if not ext_id or ext_id in existing_ids or ext_id in seen_in_batch:
            continue

        seen_in_batch.add(ext_id)
        new_orders.append(
            Order(
                external_id=ext_id,
                source="freelancehunt",
                title=(entry.get("title") or "No title")[:500],
                description=clean_html(entry.get("summary") or entry.get("description") or ""),
                url=(entry.get("link") or "")[:1000],
            )
        )

    if new_orders:
        db.add_all(new_orders)
        await db.commit()

    return {"fetched": len(entries), "added": len(new_orders)}
