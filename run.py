import asyncio
import sys

from database import init_db, treasury_ensure


async def main():
    print("[START] Подготовка общей SQLite-базы...")
    init_db()
    treasury_ensure()
    print("[START] База готова. Запускаю Telegram-бота и API мини-приложения.")

    processes = []
    try:
        for script in ("air.py", "api.py"):
            process = await asyncio.create_subprocess_exec(sys.executable, script)
            processes.append(process)

        waiters = [asyncio.create_task(process.wait()) for process in processes]
        done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        exit_code = next(iter(done)).result()
        if exit_code:
            print(f"[START] Один из процессов завершился с кодом {exit_code}.")
        else:
            print("[START] Один из процессов остановился. Останавливаю второй.")
        return exit_code
    finally:
        for process in processes:
            if process.returncode is None:
                process.terminate()
        if processes:
            await asyncio.gather(
                *(process.wait() for process in processes),
                return_exceptions=True,
            )


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("[START] Остановка по запросу хостинга.")
