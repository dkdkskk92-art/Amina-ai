#!/usr/bin/env python3
"""Print every custom_emoji_id from a Telegram custom emoji pack.

Usage:
    python scripts/export_custom_emoji_ids.py

Set BOT_TOKEN in the environment, or enter it when prompted.
The script prints one ID per line. Optionally save the same text:
    python scripts/export_custom_emoji_ids.py --output custom_emoji_ids.txt
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

STICKER_SET_NAME = "TgAndroidIcons"
API_BASE = "https://api.telegram.org"


def get_sticker_set(token: str, set_name: str) -> dict:
    url = f"{API_BASE}/bot{token}/getStickerSet"
    body = urllib.parse.urlencode({"name": set_name}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram API вернул HTTP {exc.code}: {details}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Не удалось подключиться к Telegram API: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("Telegram API вернул некорректный JSON.") from exc

    if not payload.get("ok"):
        description = payload.get("description", "неизвестная ошибка")
        raise RuntimeError(f"Telegram API: {description}")

    return payload["result"]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Получить все custom_emoji_id из набора Telegram."
    )
    parser.add_argument(
        "--set",
        default=STICKER_SET_NAME,
        help=f"Короткое имя набора (по умолчанию: {STICKER_SET_NAME})",
    )
    parser.add_argument(
        "--output",
        help="Необязательный файл, куда сохранить ID (по одному на строку).",
    )
    args = parser.parse_args()

    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        token = getpass.getpass("Токен бота (ввод скрыт): ").strip()
    if not token:
        print("Ошибка: токен бота не указан.", file=sys.stderr)
        return 1

    try:
        sticker_set = get_sticker_set(token, args.set)
    except RuntimeError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1

    if sticker_set.get("sticker_type") != "custom_emoji":
        actual_type = sticker_set.get("sticker_type", "неизвестен")
        print(
            f"Ошибка: набор имеет тип {actual_type!r}, ожидался 'custom_emoji'.",
            file=sys.stderr,
        )
        return 1

    ids = [
        str(sticker["custom_emoji_id"])
        for sticker in sticker_set.get("stickers", [])
        if sticker.get("custom_emoji_id")
    ]

    if not ids:
        print("В наборе не найдено ни одного custom_emoji_id.", file=sys.stderr)
        return 1

    result_text = "\n".join(ids) + "\n"

    # stdout contains only IDs, one per line, so it can be redirected or copied.
    sys.stdout.write(result_text)

    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8", newline="\n") as file:
                file.write(result_text)
        except OSError as exc:
            print(f"Не удалось сохранить файл: {exc}", file=sys.stderr)
            return 1
        print(f"Сохранено ID: {len(ids)} -> {args.output}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
