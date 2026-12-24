import calendar
from datetime import datetime, timedelta, timezone
import html
import re

import feedparser
import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.order import Order

# Заборонені слова/основи в заголовку (починаються з межі слова)
EXCLUDE_TITLE_PATTERN = re.compile(
    r"\b("
    r"for hire|wordpress|tilda|1c|1с|smm|seo|tiktok|instagram|facebook ads|"
    r"таргет\w*|реклам\w*|монетизац\w*|просуван\w*|продвижен\w*|"
    r"трафік\w*|трафик\w*|маркетинг\w*|маркетолог\w*|контекст\w*|"
    r"копирайт\w*|копірайт\w*|переводчик\w*|перекладач\w*|"
    r"видеомонтаж\w*|відеомонтаж\w*|линкбилд\w*|лінкбілд\w*|"
    r"дизайн лого|баннер\w*"
    r")\b",
    re.IGNORECASE,
)

# Точні слова (англійські/короткі) + основи українських/російських слів
INCLUDE_PATTERN = re.compile(
    r"\b("
    r"python|fastapi|django|aiogram|telethon|pyrogram|telebot|"
    r"discord\.py|discord-бот|discord бот|discord bot|дискорд бот|"
    r"telegram-бот|telegram бот|telegram bot|телеграм-бот|телеграм бот|tg-бот|tg бот|"
    r"bot|bots|бот|бота|боту|ботів|ботов|"
    r"parser|scraping|scraper|парсер\w*|парсинг\w*|"
    r"script|scripts|скрипт\w*|automation|автоматизац\w*|"
    r"backend|бекенд|api|postgres|postgresql|sqlite|llm|gemini|openai|"
    r"docker|deploy|деплой\w*|розгорнут\w*|развернут\w*|"
    r"vps|vds|сервер\w*|server|хостинг\w*|hosting|railway|heroku|nginx|systemd|linux|ubuntu|"
    r"bug|bugs|fix|troubleshoot|debug|баг\w*|пофіксит\w*|пофиксит\w*|виправит\w*|исправит\w*|"
    r"допрацюват\w*|доработат\w*|"
    r"vibe coding|vibecoding|вайбкод\w*|cursor|lovable|bolt\.new|replit|windsurf|ai-generated"
    r")\b",
    re.IGNORECASE,
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, application/rss+xml, application/xml, text/xml, */*",
}


def clean_html(raw_text: str) -> str:
    text = html.unescape(raw_text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def is_relevant_order(title: str, description: str) -> bool:
    if EXCLUDE_TITLE_PATTERN.search(title):
        return False
    return bool(INCLUDE_PATTERN.search(f"{title} {description}"))


def is_fresh(published_at: datetime | None, max_age_hours: int | None = None) -> bool:
    if published_at is None:
        return True
    hours = max_age_hours if max_age_hours is not None else settings.max_order_age_hours
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    return published_at >= cutoff


def parse_rss_date(entry) -> datetime | None:
    struct_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if not struct_time:
        return None
    ts = calendar.timegm(struct_time)
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def parse_iso_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def save_if_valid(
    db: AsyncSession,
    seen_ids: set[str],
    *,
    external_id: str,
    source: str,
    title: str,
    description: str,
    url: str,
    published_at: datetime | None,
    bids_count: int | None = None,
    budget: str | None = None,
    max_age_hours: int | None = None,
) -> str:
    if not external_id or external_id in seen_ids:
        return "duplicate"
    if not is_fresh(published_at, max_age_hours=max_age_hours):
        return "stale"
    if bids_count is not None and bids_count > settings.max_bids_count:
        return "too_many_bids"
    if not is_relevant_order(title, description):
        return "filtered_out"

    order = Order(
        external_id=external_id,
        source=source,
        title=title[:500],
        description=description,
        url=url,
        budget=budget,
        bids_count=bids_count,
        status="new",
    )
    db.add(order)
    seen_ids.add(external_id)
    return "added"


async def fetch_freelancehunt_api(
    client: httpx.AsyncClient, db: AsyncSession, seen_ids: set[str]
) -> dict:
    stats = {"fetched": 0, "added": 0, "stale": 0, "too_many_bids": 0, "filtered_out": 0}
    resp = await client.get(
        "https://api.freelancehunt.com/v2/projects",
        headers={"Authorization": f"Bearer {settings.freelancehunt_api_token}"},
    )
    resp.raise_for_status()
    data = resp.json().get("data", [])

    for item in data:
        stats["fetched"] += 1
        attrs = item.get("attributes", {})
        budget_obj = attrs.get("budget")
        budget = (
            f"{budget_obj['amount']} {budget_obj['currency']}"
            if isinstance(budget_obj, dict) and budget_obj.get("amount")
            else None
        )
        link = item.get("links", {}).get("self", {}).get("web") or ""
        res = save_if_valid(
            db,
            seen_ids,
            external_id=f"fh_{item.get('id')}",
            source="freelancehunt",
            title=clean_html(attrs.get("name", "Без назви")),
            description=clean_html(attrs.get("description", "")),
            url=link,
            published_at=parse_iso_date(attrs.get("published_at")),
            bids_count=attrs.get("bid_count"),
            budget=budget,
        )
        if res in stats:
            stats[res] += 1
    return stats


async def fetch_rss_source(
    client: httpx.AsyncClient,
    name: str,
    url: str,
    db: AsyncSession,
    seen_ids: set[str],
    max_age_hours: int | None = None,
) -> dict:
    stats = {"fetched": 0, "added": 0, "stale": 0, "too_many_bids": 0, "filtered_out": 0}
    resp = await client.get(url)
    resp.raise_for_status()
    feed = feedparser.parse(resp.text)

    for entry in feed.entries:
        stats["fetched"] += 1
        external_id = (entry.get("id") or entry.get("link") or "").strip()
        res = save_if_valid(
            db,
            seen_ids,
            external_id=external_id,
            source=name,
            title=clean_html(entry.get("title", "Без назви")),
            description=clean_html(entry.get("summary") or entry.get("description") or ""),
            url=(entry.get("link") or external_id).strip(),
            published_at=parse_rss_date(entry),
            bids_count=None,
            max_age_hours=max_age_hours,
        )
        if res in stats:
            stats[res] += 1
    return stats


async def sync_all_orders(db: AsyncSession) -> dict:
    existing_result = await db.execute(select(Order.external_id))
    seen_ids = set(existing_result.scalars().all())
    report: dict[str, dict] = {}
    total_added = 0

    async with httpx.AsyncClient(
        headers=HEADERS, timeout=20.0, follow_redirects=True
    ) as client:
        try:
            if settings.freelancehunt_api_token:
                report["freelancehunt"] = await fetch_freelancehunt_api(
                    client, db, seen_ids
                )
            else:
                report["freelancehunt"] = await fetch_rss_source(
                    client, "freelancehunt", settings.freelancehunt_rss_url, db, seen_ids
                )
            total_added += report["freelancehunt"]["added"]
        except Exception as e:
            report["freelancehunt"] = {"error": str(e)}

        try:
            report["freelancer_com"] = await fetch_freelancer_com(client, db, seen_ids)
            total_added += report["freelancer_com"]["added"]
        except Exception as e:
            report["freelancer_com"] = {"error": str(e)}

    await db.commit()
    return {"total_added": total_added, "sources": report}

FREELANCER_QUERIES = (
    "python bot",
    "telegram bot",
    "discord bot",
    "python scraping",
    "docker deploy",
)


async def fetch_freelancer_com(
    client: httpx.AsyncClient, db: AsyncSession, seen_ids: set[str]
) -> dict:
    stats = {"fetched": 0, "added": 0, "stale": 0, "too_many_bids": 0, "filtered_out": 0}

    for query in FREELANCER_QUERIES:
        resp = await client.get(
            "https://www.freelancer.com/api/projects/0.1/projects/active/",
            params={
                "query": query,
                "limit": 15,
                "full_description": "true",
                "compact": "false",
            },
        )
        resp.raise_for_status()
        projects = resp.json().get("result", {}).get("projects", [])

        for proj in projects:
            stats["fetched"] += 1
            time_submitted = proj.get("time_submitted")
            published_at = (
                datetime.fromtimestamp(time_submitted, tz=timezone.utc)
                if time_submitted
                else None
            )
            bid_stats = proj.get("bid_stats") or {}
            budget_obj = proj.get("budget") or {}
            currency = (proj.get("currency") or {}).get("code", "USD")
            min_b = budget_obj.get("minimum")
            max_b = budget_obj.get("maximum")
            budget = f"{min_b}-{max_b} {currency}" if min_b and max_b else None

            seo_url = proj.get("seo_url") or ""
            url = f"https://www.freelancer.com/projects/{seo_url}" if seo_url else ""

            res = save_if_valid(
                db,
                seen_ids,
                external_id=f"fl_{proj.get('id')}",
                source="freelancer_com",
                title=clean_html(proj.get("title", "Без назви")),
                description=clean_html(
                    proj.get("description") or proj.get("preview_description") or ""
                ),
                url=url,
                published_at=published_at,
                bids_count=bid_stats.get("bid_count"),
                budget=budget,
            )
            if res in stats:
                stats[res] += 1

    return stats