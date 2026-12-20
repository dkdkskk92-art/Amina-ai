"""Общий каталог Telegram Premium Emoji из набора Telegram Android Icons.

Каталог загружается через Telegram Bot API, поэтому в исходниках не требуется
дублировать сотни custom_emoji_id. Дубликаты обычных символов сохраняются:
одному символу может соответствовать несколько вариантов оформления.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

EMOJI_SET_NAME = "TgAndroidIcons"
_catalog_by_emoji: dict[str, list[str]] = defaultdict(list)
_catalog_by_id: dict[str, str] = {}
_catalog_loaded = False
_catalog_error: str | None = None

# Verified statistics icon from Telegram Android Icons.
_PREFERRED_EMOJI_IDS = {"📊": "5913702317667913862"}


async def load_premium_emoji_catalog(bot: Any) -> int:
    """Загружает все custom_emoji_id набора в память процесса."""
    global _catalog_loaded, _catalog_error
    try:
        sticker_set = await bot.get_sticker_set(name=EMOJI_SET_NAME)
        by_emoji: dict[str, list[str]] = defaultdict(list)
        by_id: dict[str, str] = {}
        for sticker in sticker_set.stickers:
            emoji_id = getattr(sticker, "custom_emoji_id", None)
            emoji = getattr(sticker, "emoji", None)
            if emoji_id:
                key = str(emoji_id)
                by_id[key] = emoji or "▫️"
                if emoji:
                    by_emoji[emoji].append(key)
        _catalog_by_emoji.clear()
        _catalog_by_emoji.update(by_emoji)
        _catalog_by_id.clear()
        _catalog_by_id.update(by_id)
        # Rebuild the matcher after the catalog becomes available; otherwise an
        # early pre-load request could cache an empty pattern permanently.
        global _emoji_pattern
        _emoji_pattern = None
        _catalog_loaded = True
        _catalog_error = None
        return len(_catalog_by_id)
    except Exception as exc:
        _catalog_error = str(exc)
        print(f"[EMOJI] Не удалось загрузить набор {EMOJI_SET_NAME}: {exc}")
        return 0


def premium_emoji_id(emoji: str, index: int = 0) -> str | None:
    """Возвращает ID варианта emoji; index позволяет выбрать другой дизайн."""
    variants = _catalog_by_emoji.get(emoji, ())
    if not variants:
        normalized = _normalize_emoji(emoji)
        variants = next(
            (ids for key, ids in _catalog_by_emoji.items()
             if _normalize_emoji(key) == normalized),
            (),
        )
    if not variants:
        return None
    preferred = _PREFERRED_EMOJI_IDS.get(emoji)
    if index == 0 and preferred in _catalog_by_id:
        return preferred
    try:
        return variants[index]
    except IndexError:
        return None


def premium_emoji(emoji: str, fallback: str | None = None, index: int = 0) -> str:
    """Возвращает HTML-тег Telegram Premium Emoji или обычный emoji."""
    emoji_id = premium_emoji_id(emoji, index)
    if not emoji_id:
        return fallback if fallback is not None else emoji
    safe_fallback = fallback if fallback is not None else emoji
    return f'<tg-emoji emoji-id="{emoji_id}">{safe_fallback}</tg-emoji>'


def get_premium_emoji_ids(emoji: str | None = None) -> list[str]:
    """Список всех ID или всех вариантов указанного символа."""
    if emoji is not None:
        return list(_catalog_by_emoji.get(emoji, ()))
    return list(_catalog_by_id)


def get_premium_emoji_catalog() -> dict[str, list[str]]:
    """Копия каталога: символ -> список custom_emoji_id."""
    return {emoji: list(ids) for emoji, ids in _catalog_by_emoji.items()}


def premium_emoji_catalog_status() -> str:
    if _catalog_loaded:
        return f"загружено {len(_catalog_by_id)} ID из @{EMOJI_SET_NAME}"
    if _catalog_error:
        return f"недоступен: {_catalog_error}"
    return "ещё не загружен"



def _normalize_emoji(value: str) -> str:
    """Normalize optional Unicode presentation selectors for emoji matching."""
    return value.replace("\\ufe0f", "").replace("\\ufe0e", "")


def _build_emoji_pattern():
    import re
    # Match both the exact sticker emoji and text variants without VS16/VS15.
    keys = set(_catalog_by_emoji)
    keys.update(_normalize_emoji(key) for key in _catalog_by_emoji)
    ordered = sorted((key for key in keys if key), key=len, reverse=True)
    return re.compile("|".join(re.escape(key) for key in ordered)) if ordered else None


_emoji_pattern = None


def _replace_html_text(text: str) -> str:
    """Replace emoji in HTML text nodes, leaving tags and existing tg-emoji intact."""
    global _emoji_pattern
    if _emoji_pattern is None:
        _emoji_pattern = _build_emoji_pattern()
    if _emoji_pattern is None:
        return text
    import re
    pieces = re.split(r"(<[^>]*>)", text)
    inside_custom = False
    for index, piece in enumerate(pieces):
        if piece.startswith("<"):
            tag = piece.lower()
            if tag.startswith("<tg-emoji"):
                inside_custom = True
            elif tag.startswith("</tg-emoji"):
                inside_custom = False
            continue
        if not inside_custom:
            pieces[index] = _emoji_pattern.sub(
                lambda match: f'<tg-emoji emoji-id="{premium_emoji_id(match.group(0))}">{match.group(0)}</tg-emoji>',
                piece,
            )
    return "".join(pieces)


def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _replace_plain_text(text: str):
    """Return original text plus Telegram custom_emoji entities."""
    global _emoji_pattern
    if _emoji_pattern is None:
        _emoji_pattern = _build_emoji_pattern()
    if _emoji_pattern is None:
        return text, []
    from aiogram.types import MessageEntity
    entities = []
    for match in _emoji_pattern.finditer(text):
        emoji = match.group(0)
        entities.append(MessageEntity(
            type="custom_emoji",
            offset=_utf16_length(text[:match.start()]),
            length=_utf16_length(emoji),
            custom_emoji_id=premium_emoji_id(emoji),
        ))
    return text, entities


def install_premium_emoji_middleware(bot: Any, vip_checker=None) -> None:
    """Use Premium Emoji only in private chats of users with active VIP."""
    from aiogram.client.session.middlewares.base import BaseRequestMiddleware
    import re

    def _is_vip_private_chat(method) -> bool:
        chat_id = getattr(method, "chat_id", None)
        # Numeric strings are accepted by Bot API too; group/channel IDs are negative.
        try:
            chat_id = int(chat_id)
        except (TypeError, ValueError):
            return False
        if chat_id <= 0 or vip_checker is None:
            return False
        try:
            return bool(vip_checker(chat_id))
        except Exception as exc:
            print(f"[EMOJI] VIP check failed for {chat_id}: {exc}")
            return False

    def _strip_custom_tags(value: str) -> str:
        return re.sub(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji\s*>", r"\1", value, flags=re.IGNORECASE | re.DOTALL)

    class PremiumEmojiRequestMiddleware(BaseRequestMiddleware):
        async def __call__(self, make_request, bot, method):
            vip = _is_vip_private_chat(method)

            for field, entities_field in (("text", "entities"), ("caption", "caption_entities")):
                value = getattr(method, field, None)
                if not isinstance(value, str) or not value:
                    continue

                parse_mode = getattr(method, "parse_mode", None)
                # aiogram uses Default("parse_mode") when no explicit parse mode was set.
                is_default = parse_mode is None or parse_mode.__class__.__name__ == "Default"
                parse_mode_value = str(parse_mode).lower() if not is_default else ""

                if parse_mode_value in ("html", "parsemode.html"):
                    setattr(method, field, _replace_html_text(value) if vip and _catalog_loaded else _strip_custom_tags(value))
                elif is_default:
                    current = list(getattr(method, entities_field, None) or [])
                    if vip and _catalog_loaded:
                        _, custom_entities = _replace_plain_text(value)
                        current.extend(custom_entities)
                    else:
                        current = [entity for entity in current if getattr(entity, "type", None) != "custom_emoji"]
                    if current or getattr(method, entities_field, None):
                        setattr(method, entities_field, current)

            return await make_request(bot, method)

    bot.session.middleware.register(PremiumEmojiRequestMiddleware())
