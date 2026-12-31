"""Единая точка запуска: один Bot/Dispatcher + HTTP API Mini App."""
import asyncio
import os

from aiohttp import web

from database import init_db, treasury_ensure
from postgres_migration import migrate_sqlite_to_postgres, preflight_postgres_migration


async def main():
    print("[START] Проверка PostgreSQL перед запуском...")
    preflight_postgres_migration()
    print("[START] Подготовка базы данных...")
    init_db()

    # Импорт регистрирует все дополнительные таблицы (группы, inline-РП, идеи).
    import air
    from air import bot, dp
    from api import app

    # Перенос выполняется до создания казны и до запуска обработчиков.
    migration = migrate_sqlite_to_postgres()
    if not migration.get("skipped"):
        print(f"[START] PostgreSQL migration complete: {migration['tables']} tables, {migration['rows']} rows.")
    treasury_ensure()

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
