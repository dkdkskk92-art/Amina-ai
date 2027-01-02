import asyncio
import html
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlparse

import aiohttp
from aiogram import Bot, Router
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, ChatMemberUpdated, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.dispatcher.middlewares.base import BaseMiddleware

from database import get_conn, release_conn

OWNER_ID = 7564741700
MODERATION_CHAT_ID = -1004470245410
TZ = ZoneInfo("Asia/Krasnoyarsk")
router = Router(name="group_features")
URL_RE = re.compile(r"(?i)(?:https?://|www\.)[^\s<>]+|(?:t\.me|telegram\.me)/[^\s<>]+|@[A-Za-z0-9_]{5,32}")
USERNAME_RE = re.compile(r"^@?([A-Za-z0-9_]{5,32})$")
PROFANITY_ROOTS = ("блять", "бляд", "сук", "хуй", "пизд", "еба", "ебу", "еби", "ебл", "ебн", "мудил", "мудоз", "муден", "гандон", "шлюх", "залуп", "манда", "говн", "дерьм")
CUSTOM_PROFANITY_WORDS = set()
LATIN_LOOKALIKES = str.maketrans({
    "a": "а", "c": "с", "e": "е", "k": "к", "m": "м",
    "o": "о", "p": "р", "t": "т", "x": "х", "y": "у",
    "b": "в", "h": "н",
})
TG_DOMAINS = {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}

def _now():
    return datetime.now(TZ)

def init_group_storage():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS tracked_groups (
            group_id BIGINT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            username TEXT,
            member_count BIGINT NOT NULL DEFAULT 0,
            discovered_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS group_message_events (
            id BIGSERIAL PRIMARY KEY,
            group_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            full_name TEXT NOT NULL DEFAULT '',
            username TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(group_id, message_id)
        )""")
        cur.execute("""CREATE INDEX IF NOT EXISTS idx_group_events_period
            ON group_message_events(group_id, created_at)""")
        cur.execute("""CREATE INDEX IF NOT EXISTS idx_group_events_user
            ON group_message_events(group_id, user_id, created_at)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS profanity_marks (
            user_id BIGINT PRIMARY KEY,
            group_id BIGINT NOT NULL,
            marked_at TEXT NOT NULL
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS profanity_words (
            word TEXT PRIMARY KEY,
            created_at TEXT NOT NULL
        )""")
        cur.execute("""CREATE TABLE IF NOT EXISTS group_member_activity (
            group_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            full_name TEXT NOT NULL DEFAULT '',
            username TEXT,
            message_count BIGINT NOT NULL DEFAULT 0,
            last_message_at TEXT NOT NULL,
            PRIMARY KEY(group_id, user_id)
        )""")
        conn.commit()
    finally:
        release_conn(conn)

def add_profanity_mark(user_id: int, group_id: int) -> bool:
    """Ставит постоянную пометку один раз на пользователя."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO profanity_marks (user_id, group_id, marked_at) VALUES (%s, %s, %s) ON CONFLICT (user_id) DO NOTHING",
            (int(user_id), int(group_id), _now().isoformat()),
        )
        created = cur.rowcount > 0
        conn.commit()
        return created
    finally:
        release_conn(conn)


def has_profanity_mark(user_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM profanity_marks WHERE user_id=%s LIMIT 1", (int(user_id),))
        return cur.fetchone() is not None
    finally:
        release_conn(conn)


def _normalize_profanity_word(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").strip().casefold().replace("ё", "е")


def _load_custom_profanity_words():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT word FROM profanity_words")
        return {_normalize_profanity_word(row[0]) for row in cur.fetchall()}
    finally:
        release_conn(conn)


def _add_custom_profanity_word(word: str) -> bool:
    normalized = _normalize_profanity_word(word)
    if not normalized:
        return False
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO profanity_words (word, created_at) VALUES (%s, %s) ON CONFLICT (word) DO NOTHING",
            (normalized, _now().isoformat()),
        )
        created = cur.rowcount > 0
        conn.commit()
        return created
    finally:
        release_conn(conn)


def _remove_custom_profanity_word(word: str) -> bool:
    normalized = _normalize_profanity_word(word)
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM profanity_words WHERE word=%s", (normalized,))
        removed = cur.rowcount > 0
        conn.commit()
        return removed
    finally:
        release_conn(conn)


def _contains_profanity(value: str) -> bool:
    normalized = unicodedata.normalize("NFKC", value or "").casefold().replace("ё", "е")
    normalized = normalized.translate(LATIN_LOOKALIKES)
    normalized = re.sub(r"[^а-яa-z\\s]", "", normalized)
    words = re.findall(r"[а-яa-z]+", normalized)
    roots = tuple(root.replace("ё", "е") for root in PROFANITY_ROOTS)
    if any(root in candidate for word in words for candidate in (word, word[::-1]) for root in roots):
        return True
    return any(custom in normalized for custom in CUSTOM_PROFANITY_WORDS)

def _upsert_group(chat, member_count=None):
    now = _now().isoformat()
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("""INSERT INTO tracked_groups
            (group_id,title,username,member_count,discovered_at,updated_at)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT(group_id) DO UPDATE SET
            title=excluded.title, username=excluded.username,
            member_count=CASE WHEN excluded.member_count > 0 THEN excluded.member_count ELSE tracked_groups.member_count END,
            updated_at=excluded.updated_at""",
            (chat.id, chat.title or str(chat.id), chat.username,
             int(member_count or 0), now, now))
        conn.commit()
    finally:
        release_conn(conn)

def _record_message(message):
    if message.chat.type not in ("group", "supergroup") or not message.from_user or message.from_user.is_bot:
        return
    service_fields = (
        "new_chat_members", "left_chat_member", "new_chat_title",
        "new_chat_photo", "delete_chat_photo", "group_chat_created",
        "supergroup_chat_created", "migrate_to_chat_id", "migrate_from_chat_id",
        "pinned_message", "video_chat_started", "video_chat_ended",
        "video_chat_scheduled", "forum_topic_created", "forum_topic_closed",
        "forum_topic_reopened", "forum_topic_edited", "general_forum_topic_hidden",
        "general_forum_topic_unhidden", "boost_added", "giveaway_created",
        "giveaway_winners", "giveaway_completed",
    )
    if any(getattr(message, field, None) for field in service_fields):
        return
    created = message.date.astimezone(TZ).isoformat() if message.date else _now().isoformat()
    user = message.from_user
    full_name = " ".join(x for x in (user.first_name, user.last_name) if x).strip()
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("""INSERT INTO group_message_events
            (group_id,message_id,user_id,full_name,username,created_at)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (group_id, message_id) DO NOTHING""",
            (message.chat.id, message.message_id, user.id, full_name, user.username, created))
        if cur.rowcount:
            cur.execute("""INSERT INTO group_member_activity
                (group_id,user_id,full_name,username,message_count,last_message_at)
                VALUES (%s,%s,%s,%s,1,%s)
                ON CONFLICT(group_id,user_id) DO UPDATE SET
                full_name=excluded.full_name, username=excluded.username,
                message_count=group_member_activity.message_count+1,
                last_message_at=excluded.last_message_at""",
                (message.chat.id, user.id, full_name, user.username, created))
        conn.commit()
    finally:
        release_conn(conn)

def _period_bounds(period):
    now = _now()
    if period == "day":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == "week":
        start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        return None, None
    return start.isoformat(), now.isoformat()

def _period_count(group_id, period):
    start, end = _period_bounds(period)
    conn = get_conn()
    try:
        cur = conn.cursor()
        if start is None:
            cur.execute("SELECT COUNT(*) FROM group_message_events WHERE group_id=%s", (group_id,))
        else:
            cur.execute("SELECT COUNT(*) FROM group_message_events WHERE group_id=%s AND created_at >= %s AND created_at <= %s",
                        (group_id, start, end))
        return int(cur.fetchone()[0] or 0)
    finally:
        release_conn(conn)

def _top_members(group_id, period, limit=20):
    start, end = _period_bounds(period)
    conn = get_conn()
    try:
        cur = conn.cursor()
        if start is None:
            cur.execute("""SELECT user_id,full_name,username,COUNT(*) AS n
                FROM group_message_events WHERE group_id=%s
                GROUP BY user_id ORDER BY n DESC,user_id ASC LIMIT %s""", (group_id, limit))
        else:
            cur.execute("""SELECT user_id,full_name,username,COUNT(*) AS n
                FROM group_message_events WHERE group_id=%s AND created_at >= %s AND created_at <= %s
                GROUP BY user_id ORDER BY n DESC,user_id ASC LIMIT %s""",
                (group_id, start, end, limit))
        return cur.fetchall()
    finally:
        release_conn(conn)

def _tracked_groups():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT group_id,title,member_count FROM tracked_groups ORDER BY title COLLATE NOCASE")
        return cur.fetchall()
    finally:
        release_conn(conn)

def _get_group(group_id):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT group_id,title,member_count FROM tracked_groups WHERE group_id=%s", (group_id,))
        return cur.fetchone()
    finally:
        release_conn(conn)

def _period_label(period):
    return {"day":"сегодня","week":"за неделю","month":"за месяц","all":"за всё время"}[period]

def _stats_keyboard(group_id):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="День", callback_data=f"sg:{group_id}:day"),
        InlineKeyboardButton(text="Неделя", callback_data=f"sg:{group_id}:week"),
        InlineKeyboardButton(text="Месяц", callback_data=f"sg:{group_id}:month"),
        InlineKeyboardButton(text="Всё время", callback_data=f"sg:{group_id}:all"),
    ]])

def _format_top(rows):
    if not rows:
        return "Пока нет сообщений за этот период."
    lines = []
    for i, (uid, full_name, username, count) in enumerate(rows, 1):
        name = "@" + username if username else (full_name or f"ID {uid}")
        lines.append(f"{i}. {html.escape(name[:48])} — <b>{count}</b>")
    return "\n".join(lines)

@router.message(Command("statgroup"))
async def cmd_statgroup(message: Message):
    if message.chat.type not in ("group", "supergroup"):
        await message.answer("Эта команда работает только в группах.")
        return
    try:
        await asyncio.to_thread(_upsert_group, message.chat)
        await message.answer("📊 Выбери период статистики:", reply_markup=_stats_keyboard(message.chat.id))
    except Exception as e:
        print(f"[GROUP-STATS] Не удалось открыть статистику для {message.chat.id}: {e}")
        await message.answer("Не удалось загрузить статистику группы. Попробуй ещё раз позже.")

@router.callback_query(lambda c: bool(c.data and c.data.startswith("sg:")))
async def cb_statgroup(callback: CallbackQuery):
    try:
        _, raw_id, period = callback.data.split(":")
        group_id = int(raw_id)
        if period not in ("day","week","month","all"):
            raise ValueError
    except Exception:
        await callback.answer("Некорректный запрос", show_alert=True)
        return
    if callback.message.chat.id != group_id:
        await callback.answer("Эта статистика относится к другой группе.", show_alert=True)
        return
    await callback.answer()
    rows = await asyncio.to_thread(_top_members, group_id, period, 20)
    text = f"📊 <b>Топ участников — {_period_label(period)}</b>\n\n{_format_top(rows)}"
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=_stats_keyboard(group_id))

def _groups_keyboard(page, groups):
    per_page = 4
    pages = max(1, (len(groups) + per_page - 1) // per_page)
    page = max(0, min(page, pages - 1))
    chunk = groups[page * per_page:(page + 1) * per_page]
    rows = []
    for i in range(0, len(chunk), 2):
        pair = chunk[i:i+2]
        rows.append([InlineKeyboardButton(text=(g[1] or "Группа")[:24], callback_data=f"groups_open:{g[0]}") for g in pair])
    rows.append([
        InlineKeyboardButton(text="◀️ Назад", callback_data=f"groups_page:{max(0,page-1)}"),
        InlineKeyboardButton(text=f"{page+1}/{pages}", callback_data="groups_noop"),
        InlineKeyboardButton(text="Вперёд ▶️", callback_data=f"groups_page:{min(pages-1,page+1)}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.message(Command("groups"))
async def cmd_groups(message: Message):
    if not message.from_user or message.from_user.id != OWNER_ID:
        await message.answer("⛔ Команда доступна только владельцу.")
        return
    groups = await asyncio.to_thread(_tracked_groups)
    await message.answer(f"👥 <b>Группы бота</b> · {len(groups)}",
                         parse_mode="HTML", reply_markup=_groups_keyboard(0, groups))

@router.callback_query(lambda c: bool(c.data and c.data.startswith("groups_")))
async def cb_groups(callback: CallbackQuery, bot: Bot):
    if not callback.from_user or callback.from_user.id != OWNER_ID:
        await callback.answer("Только владелец бота.", show_alert=True)
        return
    data = callback.data or ""
    if data == "groups_noop":
        await callback.answer()
        return
    if data.startswith("groups_page:"):
        try:
            page = int(data.split(":",1)[1])
        except ValueError:
            await callback.answer("Ошибка страницы", show_alert=True)
            return
        groups = await asyncio.to_thread(_tracked_groups)
        await callback.message.edit_text(
            f"👥 <b>Группы бота</b> · {len(groups)}",
            parse_mode="HTML",
            reply_markup=_groups_keyboard(page, groups),
        )
        await callback.answer()
        return
    if data.startswith("groups_open:"):
        try:
            group_id = int(data.split(":",1)[1])
        except ValueError:
            await callback.answer("Некорректная группа", show_alert=True)
            return
        row = await asyncio.to_thread(_get_group, group_id)
        if not row:
            await callback.answer("Группа не найдена", show_alert=True)
            return
        try:
            members = await bot.get_chat_member_count(group_id)
            chat = await bot.get_chat(group_id)
            await asyncio.to_thread(_upsert_group, chat, members)
            row = await asyncio.to_thread(_get_group, group_id)
        except Exception as e:
            print(f"[GROUPS] Не удалось обновить сведения {group_id}: {e}")
        _, title, members = row
        counts = await asyncio.gather(*(
            asyncio.to_thread(_period_count, group_id, period)
            for period in ("day", "week", "month", "all")
        ))
        body = (f"👥 <b>{html.escape(title)}</b>\n"
                f"ID: <code>{group_id}</code>\n"
                f"Участников: <b>{members}</b>\n\n"
                f"Сообщений:\n"
                f"• День: <b>{counts[0]}</b>\n"
                f"• Неделя: <b>{counts[1]}</b>\n"
                f"• Месяц: <b>{counts[2]}</b>\n"
                f"• Всё время: <b>{counts[3]}</b>")
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="↩️ Вернуться к группам", callback_data="groups_page:0")]])
        await callback.message.edit_text(body, parse_mode="HTML", reply_markup=kb)
        await callback.answer()

@router.message(Command("topgroups"))
async def cmd_topgroups(message: Message, bot: Bot):
    try:
        if message.chat.type in ("group", "supergroup"):
            await asyncio.to_thread(_upsert_group, message.chat)
        groups = await asyncio.to_thread(_tracked_groups)
    except Exception as e:
        print(f"[GROUP-STATS] Не удалось получить список групп: {e}")
        await message.answer("Не удалось загрузить рейтинг групп. Попробуй ещё раз позже.")
        return
    if not groups:
        await message.answer("Пока нет зарегистрированных групп.")
        return
    refreshed = []
    for group_id, title, old_count in groups:
        count = old_count
        try:
            count = await bot.get_chat_member_count(group_id)
            chat = await bot.get_chat(group_id)
            await asyncio.to_thread(_upsert_group, chat, count)
            title = chat.title or title
        except Exception:
            pass
        refreshed.append((group_id, title, count))
    def _load_message_top():
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT g.group_id,g.title,COUNT(e.id) AS n
                FROM tracked_groups g LEFT JOIN group_message_events e ON e.group_id=g.group_id
                GROUP BY g.group_id ORDER BY n DESC,g.title COLLATE NOCASE LIMIT 10""")
            return cur.fetchall()
        finally:
            release_conn(conn)
    msg_top = await asyncio.to_thread(_load_message_top)
    members_top = sorted(refreshed, key=lambda x: (-x[2], x[1].casefold()))[:10]
    lines = ["🏆 <b>Топ групп по сообщениям · всё время</b>"]
    lines += [f"{i}. {html.escape(title[:45])} — <b>{n}</b>" for i, (_,title,n) in enumerate(msg_top,1)]
    lines += ["", "👥 <b>Топ групп по участникам · сейчас</b>"]
    lines += [f"{i}. {html.escape(title[:45])} — <b>{count}</b>" for i,(_,title,count) in enumerate(members_top,1)]
    await message.answer("\n".join(lines), parse_mode="HTML")

async def _resolve_link_to_user(bot: Bot, raw: str) -> bool:
    value = raw.strip().rstrip(".,!?:;)]}")
    if value.startswith("@"):
        username = value[1:]
        path = ""
    else:
        if "://" not in value:
            value = "https://" + value
        parsed = urlparse(value)
        if parsed.hostname not in TG_DOMAINS:
            return False
        parts = [p for p in parsed.path.split("/") if p]
        if not parts or parts[0].startswith("+") or parts[0] == "joinchat" or parts[0] == "c":
            return False
        username = parts[0]
        path = parts[1:]
    if not USERNAME_RE.fullmatch(username):
        return False
    if path:
        return False
    try:
        chat = await bot.get_chat("@" + username)
        if chat.type == "private":
            return True
        return False
    except Exception:
        pass
    url = "https://t.me/" + username
    try:
        timeout = aiohttp.ClientTimeout(total=5)
        async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent":"Mozilla/5.0"}) as session:
            async with session.get(url, allow_redirects=True) as response:
                if response.status != 200:
                    return False
                page = await response.text(errors="ignore")
        extra = re.search(r'<div class="tgme_page_extra">(.*?)</div>', page, re.S | re.I)
        extra_text = re.sub(r"<[^>]+>", " ", html.unescape(extra.group(1))).strip().lower() if extra else ""
        if re.search(r"\b(bot|members?|subscribers?|views?)\b", extra_text):
            return False
        if re.search(r"\b(online|last seen|был|была|в сети)\b", extra_text):
            return True
    except Exception as e:
        print(f"[ANTI-LINK] Ошибка проверки @{username}: {e}")
    return False

async def _message_links(message: Message):
    found = []
    text = message.text or message.caption or ""
    for match in URL_RE.finditer(text):
        found.append(match.group(0))
    entities = list(message.entities or []) + list(message.caption_entities or [])
    source = message.text or message.caption or ""
    for entity in entities:
        if entity.type == "text_mention":
            continue
        if entity.type == "text_link" and entity.url:
            found.append(entity.url)
        elif entity.type in ("url", "mention"):
            # Telegram offsets are UTF-16 code units, not Python character indexes.
            encoded = source.encode("utf-16-le")
            piece = encoded[entity.offset * 2:(entity.offset + entity.length) * 2]
            try:
                found.append(piece.decode("utf-16-le"))
            except UnicodeDecodeError:
                continue
    return list(dict.fromkeys(found))

class GroupMessageMiddleware(BaseMiddleware):
    """Собирает статистику сообщений в группах без автоматической модерации ссылок."""
    def __init__(self, bot: Bot):
        self.bot = bot

    async def __call__(self, handler, event, data):
        if not isinstance(event, Message) or event.chat.type not in ("group", "supergroup"):
            return await handler(event, data)

        # Антимат работает исключительно в указанной группе.
        if event.chat.id == MODERATION_CHAT_ID and event.from_user and not event.from_user.is_bot:
            message_text = event.text or event.caption or ""
            if _contains_profanity(message_text):
                try:
                    await asyncio.to_thread(add_profanity_mark, event.from_user.id, event.chat.id)
                except Exception as e:
                    print(f"[ANTIMAT] Ошибка сохранения пометки: {e}")
                try:
                    await event.delete()
                except Exception as e:
                    print(f"[ANTIMAT] Не удалось удалить сообщение: {e}")
                return

        try:
            await asyncio.to_thread(_upsert_group, event.chat)
            await asyncio.to_thread(_record_message, event)
        except Exception as e:
            print(f"[GROUP-STATS] Ошибка записи сообщения: {e}")
        return await handler(event, data)


async def _on_my_chat_member(event: ChatMemberUpdated, bot: Bot):
    chat = event.chat
    if chat.type not in ("group", "supergroup"):
        return
    if event.new_chat_member.status in ("member", "administrator"):
        try:
            count = await bot.get_chat_member_count(chat.id)
        except Exception:
            count = 0
        await asyncio.to_thread(_upsert_group, chat, count)
    elif event.new_chat_member.status in ("left", "kicked"):
        def _mark_left():
            conn = get_conn()
            try:
                cur = conn.cursor()
                cur.execute("UPDATE tracked_groups SET updated_at=%s WHERE group_id=%s", (_now().isoformat(), chat.id))
                conn.commit()
            finally:
                release_conn(conn)
        await asyncio.to_thread(_mark_left)


@router.message(Command("everyone"))
async def everyone_command(message: Message, bot: Bot):
    if (message.chat.id != MODERATION_CHAT_ID or not message.from_user
            or message.from_user.id != OWNER_ID):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /everyone текст")
        return
    body = parts[1].strip()
    if len(body) > 2000:
        await message.answer("Сообщение должно быть не длиннее 2000 символов.")
        return
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id, full_name FROM group_member_activity WHERE group_id=%s", (message.chat.id,))
        members = cur.fetchall()
    finally:
        release_conn(conn)
    author = html.escape(message.from_user.full_name)
    header = f"{author} созывает всех участников группы\nСообщение:\n{html.escape(body)}"
    await message.answer(header, parse_mode="HTML")
    # Telegram does not expose a complete member list. Mention known members
    # who are still in the group, in separate messages within Telegram limits.
    batch = []
    for uid, name in members:
        if uid == message.from_user.id:
            continue
        try:
            member = await bot.get_chat_member(message.chat.id, uid)
            if member.user.is_bot or member.status in ("left", "kicked"):
                continue
            if member.status == "restricted" and not member.is_member:
                continue
            label = html.escape((member.user.full_name or name or str(uid))[:64])
            batch.append(f'<a href="tg://user?id={uid}">{label}</a>')
        except Exception as e:
            print(f"[EVERYONE] Не удалось проверить участника: {e}")
            continue
        if len(batch) >= 20:
            await message.answer(" ".join(batch), parse_mode="HTML")
            batch = []
            await asyncio.sleep(1)
    if batch:
        await message.answer(" ".join(batch), parse_mode="HTML")

@router.message(Command("addmate"))
async def cmd_addmate(message: Message):
    if not message.from_user or message.from_user.id != OWNER_ID:
        await message.answer("⛔ Команда доступна только владельцу.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /addmate слово")
        return
    word = _normalize_profanity_word(parts[1])
    try:
        created = await asyncio.to_thread(_add_custom_profanity_word, word)
        if created:
            CUSTOM_PROFANITY_WORDS.add(word)
            await message.answer(f"✅ Слово «{html.escape(word)}» добавлено в фильтр.")
        else:
            await message.answer(f"ℹ️ Слово «{html.escape(word)}» уже есть в фильтре.")
    except Exception as e:
        print(f"[ANTIMAT] Ошибка добавления слова: {e}")
        await message.answer("Не удалось добавить слово. Попробуй позже.")


@router.message(Command("remmate"))
async def cmd_remmate(message: Message):
    if not message.from_user or message.from_user.id != OWNER_ID:
        await message.answer("⛔ Команда доступна только владельцу.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /remmate слово")
        return
    word = _normalize_profanity_word(parts[1])
    try:
        removed = await asyncio.to_thread(_remove_custom_profanity_word, word)
        if removed:
            CUSTOM_PROFANITY_WORDS.discard(word)
            await message.answer(f"✅ Слово «{html.escape(word)}» удалено из фильтра.")
        else:
            await message.answer(f"ℹ️ Слова «{html.escape(word)}» нет в фильтре.")
    except Exception as e:
        print(f"[ANTIMAT] Ошибка удаления слова: {e}")
        await message.answer("Не удалось удалить слово. Попробуй позже.")


def install_group_features(dp, bot):
    init_group_storage()
    try:
        CUSTOM_PROFANITY_WORDS.clear()
        CUSTOM_PROFANITY_WORDS.update(_load_custom_profanity_words())
    except Exception as e:
        print(f"[ANTIMAT] Не удалось загрузить пользовательский словарь: {e}")
    dp.include_router(router)
    dp.message.outer_middleware(GroupMessageMiddleware(bot))
    dp.my_chat_member.register(_on_my_chat_member)
    print("[STARTUP] Статистика групп подключена")
