import asyncio

from app.core.config import settings
from app.db.session import async_session_maker
from app.services.ai_analyzer import analyze_new_orders
from app.services.rss_parser import sync_all_orders
from app.services.telegram_notifier import notify_top_orders
from app.services.auto_bidder import auto_bid_super_orders


async def run_radar_cycle() -> None:
    async with async_session_maker() as db:
        sync_res = await sync_all_orders(db)
        analyze_res = await analyze_new_orders(db, limit=settings.analyze_batch_limit)
        bid_res = await auto_bid_super_orders(db, limit=3)
        notify_res = await notify_top_orders(db, limit=10)

    print(
        f"[Radar] sync: +{sync_res['total_added']} | "
        f"analyze: {analyze_res['analyzed']}/{analyze_res['processed']} "
        f"(fail: {analyze_res['failed']}) | "
        f"auto_bid: {bid_res['sent']}/{bid_res['eligible']} | "
        f"notify: {notify_res['sent']}/{notify_res['found']}"
    )


async def scheduler_loop() -> None:
    print(
        f"[Radar] Планувальник запущено (інтервал: {settings.sync_interval_minutes} хв)"
    )
    while True:
        try:
            await run_radar_cycle()
        except asyncio.CancelledError:
            print("[Radar] Планувальник зупинено")
            raise
        except Exception as e:
            print(f"[Radar] Помилка у фоновому циклі: {e}")

        await asyncio.sleep(settings.sync_interval_minutes * 60)