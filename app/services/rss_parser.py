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

RSS_SOURCES: list[dict[str, str]] = [
    {
        "name": "weworkremotely_prog",
        "url": "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    },
]

EXCLUDE_TITLE_KEYWORDS = (
    "[for hire]",
    "for hire",
    "wordpress",
    "tilda",
    "1c",
    "1с",
    "smm",
    "таргет",
    "копирайт",
    "копірайт",
    "переводчик",
    "перекладач",
    "видеомонтаж",
    "відеомонтаж",
    "линкбилд",
    "лінкбілд",
    "дизайн лого",
    "баннер",
    "реклам", "tiktok", "instagram", "facebook ads",
    "монетизац", "просуван", "продвижен", "трафік", "трафик",
    "маркетинг", "маркетолог", "таргетолог", "seo", "контекст",
)

INCLUDE_KEYWORDS = (
    # Твій основний стек
    "python", "fastapi", "django", "aiogram", "telegram", "телеграм",
    "discord", "бот", "bot", "парсер", "парсинг", "parser", "scraping",
    "scraper", "скрипт", "script", "автоматизац", "automation",
    "backend", "бекенд", "api", "postgres", "ai ", "llm", "gemini", "openai",
    # Деплой, сервери та фікс багів
    "docker", "deploy", "деплой", "розгорнут", "развернут",
    "vps", "vds", "сервер", "server", "хостинг", "hosting",
    "railway", "heroku", "nginx", "systemd", "linux", "ubuntu",
    "баг", "bug", "fix", "пофіксити", "пофиксить", "виправити", "исправить",
    "допрацювати", "доработать", "помилк", "ошибк", "troubleshoot", "debug",
    # Вайбкодинг і доведення ШІ-коду до продакшену
    "vibe coding", "vibecoding", "вайбкод",
    "cursor", "lovable", "bolt.new", "replit", "windsurf", "v0",
    "chatgpt", "claude", "ai-generated", "нейромереж", "нейросет",
    "довести до", "запустити на сервері", "не працює код", "не работает код",

    "telegram-бот", "telegram бот", "telegram bot",
    "телеграм-бот", "телеграм бот", "tg-бот", "tg бот",
    "discord-бот", "discord бот", "discord bot", "дискорд бот",
    "telethon", "pyrogram", "telebot", "discord.py",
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
    title_low = title.lower()
    full_text = f"{title_low} {description.lower()}"

    if any(word in title_low for word in EXCLUDE_TITLE_KEYWORDS):
        return False

    return any(word in full_text for word in INCLUDE_KEYWORDS)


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


async def fetch_remotive(
    client: httpx.AsyncClient, db: AsyncSession, seen_ids: set[str]
) -> dict:
    stats = {"fetched": 0, "added": 0, "stale": 0, "too_many_bids": 0, "filtered_out": 0}
    resp = await client.get(
        "https://remotive.com/api/remote-jobs",
        params={"category": "software-dev", "limit": 25},
    )
    resp.raise_for_status()

    for job in resp.json().get("jobs", []):
        stats["fetched"] += 1
        res = save_if_valid(
            db,
            seen_ids,
            external_id=f"remotive_{job.get('id')}",
            source="remotive",
            title=clean_html(job.get("title", "Без назви")),
            description=clean_html(job.get("description", "")),
            url=job.get("url", ""),
            published_at=parse_iso_date(job.get("publication_date")),
            budget=job.get("salary") or None,
            max_age_hours=48,
        )
        if res in stats:
            stats[res] += 1
    return stats


async def fetch_jobicy(
    client: httpx.AsyncClient, db: AsyncSession, seen_ids: set[str]
) -> dict:
    stats = {"fetched": 0, "added": 0, "stale": 0, "too_many_bids": 0, "filtered_out": 0}
    resp = await client.get(
        "https://jobicy.com/api/v2/remote-jobs",
        params={"count": 25, "tag": "python"},
    )
    resp.raise_for_status()

    for job in resp.json().get("jobs", []):
        stats["fetched"] += 1
        sal_min = job.get("salaryMin")
        sal_max = job.get("salaryMax")
        currency = job.get("salaryCurrency") or ""
        budget = f"{sal_min}-{sal_max} {currency}".strip() if sal_min and sal_max else None

        res = save_if_valid(
            db,
            seen_ids,
            external_id=f"jobicy_{job.get('id')}",
            source="jobicy",
            title=clean_html(job.get("jobTitle", "Без назви")),
            description=clean_html(job.get("jobDescription") or job.get("jobExcerpt") or ""),
            url=job.get("url", ""),
            published_at=parse_iso_date(job.get("pubDate")),
            budget=budget,
            max_age_hours=48,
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
        # 1. Freelancehunt (фільтр свіжості з .env — 6 годин)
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

        # 2. Remotive API (міжнародні remote-замовлення/вакансії, вікно 48 год)
        try:
            report["remotive"] = await fetch_remotive(client, db, seen_ids)
            total_added += report["remotive"]["added"]
        except Exception as e:
            report["remotive"] = {"error": str(e)}

        # 3. Jobicy API (Python remote, вікно 48 год)
        try:
            report["jobicy"] = await fetch_jobicy(client, db, seen_ids)
            total_added += report["jobicy"]["added"]
        except Exception as e:
            report["jobicy"] = {"error": str(e)}

        # 4. Інші RSS-джерела (We Work Remotely, вікно 48 год)
        for src in RSS_SOURCES:
            try:
                report[src["name"]] = await fetch_rss_source(
                    client, src["name"], src["url"], db, seen_ids, max_age_hours=48
                )
                total_added += report[src["name"]]["added"]
            except Exception as e:
                report[src["name"]] = {"error": str(e)}

    await db.commit()
    return {"total_added": total_added, "sources": report}