"""Единая точка запуска: один Bot/Dispatcher + HTTP API Mini App."""
import asyncio
import os

from aiohttp import web

from database import init_db, treasury_ensure


async def main():
    print("[START] Подготовка общей SQLite-базы...")
    init_db()
    treasury_ensure()

    # Импорт air регистрирует игровые обработчики.
    # API создаёт счета, а единые обработчики платежей зарегистрированы в air.py.
    import air
    from air import bot, dp
    from api import app

    # run.py is the production entrypoint on Bothost. Load the Premium Emoji
    # catalog here (air.main() is not used by this unified API + polling runner).
    loaded_emoji_ids = await air.load_premium_emoji_catalog(bot)
    print(
        f"[EMOJI] Каталог Premium Emoji: "
        f"{air.premium_emoji_catalog_status()} "
        f"(получено при запуске: {loaded_emoji_ids})",
        flush=True,
    )

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(
        runner,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8080)),
    )
    await site.start()
    print("[START] Mini App API запущен.")
    asyncio.create_task(air._duel_watchdog())
    asyncio.create_task(air._db_backup_loop())
    print("[START] Watchdog дуэлей и авто-бэкап запущены.")
    print("[START] Запускаю единственный Telegram polling.")

    try:
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("[START] Остановка по запросу хостинга.")
