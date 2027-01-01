import asyncio
# api.py — HTTP API мини-приложения; Telegram polling общий с air.py
import os
import json
import hashlib
import hmac
import urllib.parse
import asyncio
import random
from aiohttp import web
import aiohttp_cors
from datetime import datetime, timedelta
import time
from contextlib import contextmanager

from aiogram.types import LabeledPrice

from database import (
    get_user, get_balance, get_user_level, claim_daily, claim_daily_if_available, get_last_daily, set_daily_streak, claim_daily_wheel, is_account_deleted,
    add_balance, try_spend_balance, is_vip_active, init_db, treasury_ensure, get_user_rank,
    get_spouse, get_reputation, get_daily_streak, get_top, give_vip_days,
    buy_vip, log_transaction, is_lucky_active, increment_stat, BOT_TREASURY_ID,
    get_case_cooldown, set_case_cooldown, claim_case_purchase, get_couple_info, wedding_case_get_cooldown,
    wedding_case_set_cooldown, wedding_case_claim_if_available, bank_get, is_hide_balance_active, get_nick,
    get_conn, release_conn, new_year_sale_active, discounted_price,
)

# =====================================
#  ПОДКЛЮЧЕНИЕ К ОБЩЕЙ SQLITE-БАЗЕ
# =====================================

@contextmanager
def pg():
    """Контекстное соединение с той же SQLite-базой, что использует основной бот."""
    conn = get_conn()
    if hasattr(conn, "isolation_level"):
        conn.isolation_level = None
    try:
        yield conn
    finally:
        release_conn(conn)

# =====================================
#  ОБЩИЙ БОТ И DISPATCHER ИЗ air.py
# =====================================
# Игровые команды и обработчики Mini App/Stars регистрируются
# на одном Dispatcher и используют один экземпляр Bot.
from air import bot, TOKEN as BOT_TOKEN, DAILY_STREAK_RESET

MINI_APP_URL = os.getenv("MINI_APP_URL", "https://bot-1797485751-7971-ayzen.bothost.tech").strip().rstrip("/")

# =====================================
#  ИГРОВАЯ ЛОГИКА (точная копия из air.py)
# =====================================

CASES = {
    "case": {
        "name": "🎁 Обычный кейс",
        "price": 950,
        "cooldown_normal": 10 * 60,
        "cooldown_vip": 5 * 60,
        "frame_delay": 0.55,
        "msg_range": (800, 1600),
        "tiers": [
            (700, 900, 57.0),
            (900, 1150, 28.0),
            (1150, 1600, 10.0),
        ],
        "vip_chance": 5.0,
        "vip_days": 3,
    },
    "rarecase": {
        "name": "💎 Редкий кейс",
        "price": 4500,
        "cooldown_normal": 30 * 60,
        "cooldown_vip": 15 * 60,
        "frame_delay": 0.55,
        "msg_range": (4300, 8000),
        "tiers": [
            (4300, 5000, 54.0),
            (5000, 6000, 27.0),
            (6000, 8000, 9.0),
        ],
        "vip_chance": 10.0,
        "vip_days": 7,
    },
    "lcase": {
        "name": "👑 Легендарный кейс",
        "price": 0,
        "stars_price": 25,
        "cooldown_normal": 60 * 60,
        "cooldown_vip": 30 * 60,
        "frame_delay": 0.6,
        "msg_range": (24000, 31000),
        "tiers": [
            (24000, 25000, 51.0),
            (25000, 27500, 25.5),
            (27500, 31000, 8.5),
        ],
        "vip_chance": 15.0,
        "vip_days": 30,
    },
    "petcase": {
        "name": "🐾 Обычный кейс питомца",
        "price": 5000,
        "cooldown_normal": 0,
        "cooldown_vip": 0,
        "frame_delay": 0.6,
        "msg_range": (0, 0),
        "tiers": [],
        "vip_chance": 0,
        "vip_days": 0,
        "is_pet_case": True,
        "pet_pool": "common",
    },
    "petrarecase": {
        "name": "🐾 Редкий кейс питомца",
        "price": 15000,
        "cooldown_normal": 0,
        "cooldown_vip": 0,
        "frame_delay": 0.6,
        "msg_range": (0, 0),
        "tiers": [],
        "vip_chance": 0,
        "vip_days": 0,
        "is_pet_case": True,
        "pet_pool": "rare",
    },
    "weddingcase": {
        "name": "💍 Свадебный кейс",
        "price": 0,
        "cooldown_normal": 0,
        "cooldown_vip": 0,
        "frame_delay": 0.6,
        "msg_range": (0, 0),
        "tiers": [],
        "vip_chance": 0,
        "vip_days": 0,
        "is_wedding_case": True,
    },
}

def _roll_case_item(case_data: dict) -> tuple:
    """Возвращает (kind, msg_amount, vip_days)."""
    roll = random.random() * 100

    if roll < case_data["vip_chance"]:
        return ("vip", 0, case_data["vip_days"])

    tier_roll = random.random() * 100
    acc = 0.0
    chosen = case_data["tiers"][0]

    for tier in case_data["tiers"]:
        acc += tier[2]
        if tier_roll < acc:
            chosen = tier
            break

    min_msg, max_msg, _chance = chosen
    msg_amount = random.randint(min_msg, max_msg)

    return ("msg", msg_amount, 0)

def _roll_wedding_prize() -> dict:
    """
    Возвращает приз: {"kind": "msg"|"vip", "amount": int, "vip_days": int, "phrase": str}
    Шансы: 40% msg 1000-5000, 20% msg 10000-20000, 10% msg 20000-50000,
           20% VIP 14 дней, 10% VIP 28 дней.
    """
    roll = random.random() * 100

    if roll < 40:
        amount = random.randint(1000, 5000)
        return {
            "kind": "msg",
            "amount": amount,
            "vip_days": 0,
            "phrase": random.choice([
                "💕 Нежный подарок для пары!",
                "💐 Немного романтики!",
                "🌹 Приятный сюрприз!",
            ]),
        }
    elif roll < 60:
        amount = random.randint(10_000, 20_000)
        return {
            "kind": "msg",
            "amount": amount,
            "vip_days": 0,
            "phrase": random.choice([
                "💰 Щедрый подарок!",
                "✨ Отличный улов!",
                "💎 Блестяще!",
            ]),
        }
    elif roll < 70:
        amount = random.randint(20_000, 50_000)
        return {
            "kind": "msg",
            "amount": amount,
            "vip_days": 0,
            "phrase": random.choice([
                "🎉 ДЖЕКПОТ! Огромный подарок!",
                "🔥 Вот это удача!",
                "💎 Бриллиантовая свадьба!",
            ]),
        }
    elif roll < 90:
        return {
            "kind": "vip",
            "amount": 0,
            "vip_days": 14,
            "phrase": "👑 VIP на 14 дней каждому!",
        }
    else:
        return {
            "kind": "vip",
            "amount": 0,
            "vip_days": 28,
            "phrase": "👑 VIP на 28 дней каждому!",
        }

BUY_PACKAGES = [
    (1_000,      1,    0),
    (5_000,      5,    0),
    (10_000,     10,   0),
    (52_500,     50,   5),
    (110_000,    100,  10),
    (230_000,    200,  15),
    (600_000,    500,  20),
    (1_000_000,  1000, 0),
]

def get_package_by_stars(stars: int):
    """Возвращает (msg_amount, bonus) для пакета или None."""
    for msg, s, bonus in BUY_PACKAGES:
        if s == stars:
            return msg, bonus
    return None

# Для эндпоинтов магазина (совместимость со старым именем)
LOCAL_CASES = {
    k: {
        "name": v["name"],
        "price": v["price"],
        **({"stars_price": v["stars_price"]} if v.get("stars_price") else {}),
    }
    for k, v in CASES.items()
}

def validate_init_data(init_data: str) -> dict:
    try:
        parsed_data = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        hash_str = parsed_data.pop('hash', None)
        if not hash_str:
            return None
        auth_date = int(parsed_data.get('auth_date', '0'))
        now_ts = int(time.time())
        # Не принимаем подписи старше суток и данные из будущего.
        if auth_date <= 0 or auth_date > now_ts + 60 or now_ts - auth_date > 86400:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed_data.items()))
        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(calculated_hash, hash_str):
            user = json.loads(parsed_data.get('user', '{}'))
            return user if isinstance(user, dict) and user.get('id') else None
        return None
    except Exception as e:
        print(f"[API] Ошибка валидации: {e}")
        return None

_avatar_cache = {}
FALLBACK_PHOTO_ID = "AgACAgIAAxkBAAOFayUqsMi5VxpeFSOp862hc45PiE8AAnoiaxuQ4ilJ9gH8ZlU33bEBAAMCAAN4AAM9BA"

async def get_avatar_url(user_id):
    """Возвращает внутренний URL прокси, не раскрывая токен Telegram."""
    now = time.time()
    cached = _avatar_cache.get(user_id)
    if cached and now - cached[1] < 3600:
        return f"/api/avatar/{int(user_id)}"
    try:
        photos = await bot.get_user_profile_photos(user_id, limit=1)
        if photos.total_count > 0:
            _avatar_cache[user_id] = (photos.photos[0][-1].file_id, now)
            return f"/api/avatar/{int(user_id)}"
    except Exception as e:
        print(f"[AVATAR] Ошибка загрузки для {user_id}: {e}")
    return "/api/fallback_avatar"


async def handle_fallback_avatar(request):
    """Отдаёт резервную аватарку, не раскрывая токен Telegram."""
    try:
        file_info = await bot.get_file(FALLBACK_PHOTO_ID)
        file_bytes = await bot.download_file(file_info.file_path)
        return web.Response(
            body=file_bytes.read(),
            content_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    except Exception as e:
        print(f"[AVATAR] Ошибка загрузки резервной аватарки: {e}")
        return web.Response(text="Fallback avatar unavailable", status=502)


async def handle_get_avatar(request):
    """Отдаёт фото через серверный прокси; BOT_TOKEN остаётся на сервере."""
    try:
        user_id = int(request.match_info["user_id"])
        now = time.time()
        cached = _avatar_cache.get(user_id)
        file_id = cached[0] if cached and now - cached[1] < 3600 else None
        if not file_id:
            photos = await bot.get_user_profile_photos(user_id, limit=1)
            if not photos.total_count:
                return await handle_fallback_avatar(request)
            file_id = photos.photos[0][-1].file_id
            _avatar_cache[user_id] = (file_id, now)
        file_info = await bot.get_file(file_id)
        file_bytes = await bot.download_file(file_info.file_path)
        return web.Response(
            body=file_bytes.read(),
            content_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    except (TypeError, ValueError):
        return web.Response(text="Not found", status=404)
    except Exception as e:
        print(f"[AVATAR] Ошибка прокси: {e}")
        return web.Response(text="Avatar unavailable", status=502)

BG_FILE_IDS = {
    "dark": "AgACAgIAAxkBAAIUwWrutMARochEk1v3LVefICAcn3JWAAK8HGsbRSh5S2CNt_PnNevyAQADAgADeAADPQQ",
    "light": "AgACAgIAAxkBAAIUwGrutL08nNtSXJmtqjquXrqLfh2VAAK7HGsbRSh5S1mpQT5uWs01AQADAgADeAADPQQ"
}
NEWYEAR_BG_ID = "AgACAgIAAxkBAAIV-Gr0tenb4xiZnyKsC8T6xoR6c83iAALSGmsbAAF5qEuJ8z488RisfgEAAwIAA3kAAz0E"

async def handle_get_bg(request):
    theme = request.query.get("theme", "dark")
    file_id = BG_FILE_IDS.get(theme, BG_FILE_IDS["dark"])
    try:
        file_info = await bot.get_file(file_id)
        file_bytes = await bot.download_file(file_info.file_path)
        return web.Response(body=file_bytes.read(), content_type="image/jpeg")
    except Exception as e:
        return web.Response(text="Error loading bg", status=500)

async def handle_get_newyear_bg(request):
    try:
        file_info = await bot.get_file(NEWYEAR_BG_ID)
        file_bytes = await bot.download_file(file_info.file_path)
        return web.Response(body=file_bytes.read(), content_type="image/jpeg")
    except Exception as e:
        return web.Response(text="Error loading bg", status=500)

async def handle_get_shop_items(request):
    try:
        vip_packages = [
            {"id": 1, "weeks": 1, "price": 4000, "title": "1 неделя", "desc": "4 000 msg"},
            {"id": 2, "weeks": 2, "price": 8000, "title": "2 недели", "desc": "8 000 msg"},
            {"id": 3, "weeks": 3, "price": 12000, "title": "3 недели", "desc": "12 000 msg"},
        ]

        cases_list = []
        for key, data in LOCAL_CASES.items():
            if key == "weddingcase":
                continue
            case_item = {
                "id": key,
                "name": data["name"],
                "price": data["price"],
            }
            if data.get("stars_price"):
                case_item["stars_price"] = data["stars_price"]
            cases_list.append(case_item)

        return web.json_response({"vip": vip_packages, "cases": cases_list})
    except Exception as e:
        print(f"[API] КРИТИЧЕСКАЯ ОШИБКА shop_items: {e}")
        return web.json_response({"error": "Internal error"}, status=500)

async def handle_get_profile(request):
    init_data = request.headers.get('X-Telegram-Init-Data')
    if not init_data: return web.json_response({"error": "No init data"}, status=401)
    user_data = validate_init_data(init_data)
    if not user_data: return web.json_response({"error": "Invalid signature"}, status=403)
    user_id = user_data['id']
    (user_row, balance, lvl, vip, rank, rep, streak, bank, spouse_id, last_daily) = await asyncio.gather(
        asyncio.to_thread(get_user, user_id),
        asyncio.to_thread(get_balance, user_id),
        asyncio.to_thread(get_user_level, user_id),
        asyncio.to_thread(is_vip_active, user_id),
        asyncio.to_thread(get_user_rank, user_id),
        asyncio.to_thread(get_reputation, user_id),
        asyncio.to_thread(get_daily_streak, user_id),
        asyncio.to_thread(bank_get, user_id),
        asyncio.to_thread(get_spouse, user_id),
        asyncio.to_thread(get_last_daily, user_id),
    )
    if not user_row: return web.json_response({"error": "User not found"}, status=404)
    bank_balance = bank['balance']
    vip_days = None
    if user_row[4]:
        try:
            until = datetime.fromisoformat(user_row[4])
            if until > datetime.now(): vip_days = max(1, (int((until - datetime.now()).total_seconds()) + 86399) // 86400)
        except ValueError: pass
    spouse_name = None
    if spouse_id:
        spouse_data = await asyncio.to_thread(get_user, spouse_id)
        if spouse_data: spouse_name = spouse_data[2] or f"@{spouse_data[1]}"
    daily_available = True
    hours_left = 0
    if last_daily:
        try:
            last_dt = datetime.fromisoformat(last_daily)
            elapsed = datetime.now() - last_dt
            if elapsed < timedelta(hours=24):
                daily_available = False
                hours_left = 24 - int(elapsed.total_seconds() // 3600)
        except ValueError: pass
    return web.json_response({
        "user_id": user_id, "custom_id": user_row[6] or 0, "registered_at": user_row[7] or "",
        "name": user_data.get('first_name', 'Игрок'), "avatar_url": await get_avatar_url(user_id),
        "balance": balance, "bank_balance": bank_balance, "level": lvl['level'], "level_title": lvl['title'],
        "vip": vip, "vip_days": vip_days, "rank": rank, "rep": rep, "streak": streak,
        "spouse": spouse_name, "daily_available": daily_available, "daily_hours_left": hours_left
    })

async def handle_spin_wheel(request):
    init_data = request.headers.get('X-Telegram-Init-Data')
    user_data = validate_init_data(init_data) if init_data else None
    if not user_data:
        return web.json_response({"error": "Auth error"}, status=403)
    user_id = user_data['id']

    last_daily, current_streak = await asyncio.gather(
        asyncio.to_thread(get_last_daily, user_id),
        asyncio.to_thread(get_daily_streak, user_id),
    )
    if last_daily:
        try:
            last_dt = datetime.fromisoformat(last_daily)
            elapsed = datetime.now() - last_dt
            if elapsed < timedelta(hours=24):
                return web.json_response({"error": "Колесо уже крутили сегодня"}, status=400)
            if elapsed > DAILY_STREAK_RESET:
                current_streak = 0
        except ValueError:
            current_streak = 0

    new_streak = current_streak + 1
    vip = await asyncio.to_thread(is_vip_active, user_id)
    is_bonus_day = new_streak >= 7

    if is_bonus_day:
        bonus_amount = 5000 if vip else 2500
        chosen = {
            "type": "msg",
            "value": bonus_amount,
            "chance": 100,
            "label": "Бонус за 7 дней подряд",
            "emoji": "🔥",
        }
        new_streak = 0
    else:
        prizes = [
            {"type": "msg", "value": 500, "chance": 30, "label": "500 msg", "emoji": "💰"},
            {"type": "msg", "value": 1000, "chance": 25, "label": "1000 msg", "emoji": "💰"},
            {"type": "msg", "value": 2500, "chance": 15, "label": "2500 msg", "emoji": "💰"},
            {"type": "msg", "value": 5000, "chance": 5, "label": "5000 msg", "emoji": "💰"},
            {"type": "vip", "value": 1, "chance": 15, "label": "VIP 1 день", "emoji": "👑"},
            {"type": "vip", "value": 3, "chance": 5, "label": "VIP 3 дня", "emoji": "👑"},
            {"type": "empty", "value": 0, "chance": 5, "label": "Пусто", "emoji": "💨"}
        ]
        roll = random.uniform(0, 100)
        acc = 0
        chosen = prizes[-1]
        for prize in prizes:
            acc += prize["chance"]
            if roll <= acc:
                chosen = prize
                break

    # Кулдаун, серия и выдача приза фиксируются одной транзакцией.
    if not claim_daily_wheel(user_id, chosen["type"], chosen["value"], new_streak, cooldown_hours=24):
        return web.json_response({"error": "Ежедневная награда уже получена"}, status=400)

    if chosen["type"] == "msg":
        msg = f"💰 Выигрыш: +{chosen['value']:,} msg"
        if is_bonus_day:
            msg = f"🔥 Бонус за 7 дней подряд: +{chosen['value']:,} msg"
    elif chosen["type"] == "vip":
        msg = f"👑 Выигрыш: VIP на {chosen['value']} дн."
    else:
        msg = "💨 Увы, сегодня пусто."

    return web.json_response({
        "success": True,
        "prize": chosen,
        "msg": msg,
        "new_balance": await asyncio.to_thread(get_balance, user_id),
        "streak": 7 if is_bonus_day else new_streak,
    })

async def handle_get_top(request):
    try:
        init_data = request.headers.get('X-Telegram-Init-Data')
        if not validate_init_data(init_data): return web.json_response({"error": "Auth error"}, status=403)
        def _load_top_raw():
            with pg() as conn:
                cur = conn.cursor()
                cur.execute("SELECT user1_id, user2_id, balance FROM marriages")
                marriages = cur.fetchall()
                cur.execute("""
                    SELECT user_id, msg_count FROM users
                    WHERE user_id NOT IN (SELECT user1_id FROM marriages UNION SELECT user2_id FROM marriages) AND user_id != %s
                """, (BOT_TREASURY_ID,))
                singles = cur.fetchall()
                return marriages, singles

        marriages, singles = await asyncio.to_thread(_load_top_raw)
        married_users = set()
        marriage_by_user = {}
        for u1, u2, balance in marriages:
            married_users.add(u1); married_users.add(u2)
            marriage_by_user[u1] = (u2, balance, u1, u2)
            marriage_by_user[u2] = (u1, balance, u1, u2)
        items = []
        seen_pairs = set()
        def fmt_name(d):
            if not d: return "Игрок", 0
            custom_id = d[6] if len(d) > 6 else d[0]
            try: nick, _ = get_nick(d[0])
            except: nick = None
            name = nick or "Игрок"
            return name, custom_id
        for uid in married_users:
            try:
                spouse_id, balance, u1, u2 = marriage_by_user[uid]
                pair_key = tuple(sorted([u1, u2]))
                if pair_key in seen_pairs: continue
                seen_pairs.add(pair_key)
                if BOT_TREASURY_ID in (u1, u2): continue
                data1, data2 = await asyncio.gather(asyncio.to_thread(get_user, u1), asyncio.to_thread(get_user, u2))
                if not data1 or not data2: continue
                (name1, cid1), (name2, _) = await asyncio.gather(
                    asyncio.to_thread(fmt_name, data1),
                    asyncio.to_thread(fmt_name, data2),
                )
                display = f"{name1} 💍 {name2}"
                hide1, hide2 = await asyncio.gather(
                    asyncio.to_thread(is_hide_balance_active, u1),
                    asyncio.to_thread(is_hide_balance_active, u2),
                )
                balance_text = f"{balance:,}" if not (hide1 or hide2) else "▒▒▒▒▒"
                vip1, vip2 = await asyncio.gather(
                    asyncio.to_thread(is_vip_active, u1),
                    asyncio.to_thread(is_vip_active, u2),
                )
                items.append({"balance": balance, "display": display, "display_balance": balance_text, "uid_for_avatar": u1, "custom_id": cid1, "user_id": u1, "vip": vip1 or vip2})
            except: continue
        for uid, balance in singles:
            try:
                data = await asyncio.to_thread(get_user, uid)
                if not data: continue
                name, cid = await asyncio.to_thread(fmt_name, data)
                hide = await asyncio.to_thread(is_hide_balance_active, uid)
                balance_text = f"{balance:,}" if not hide else "▒▒▒▒▒"
                items.append({"balance": balance, "display": name, "display_balance": balance_text, "uid_for_avatar": uid, "custom_id": cid, "user_id": uid, "vip": await asyncio.to_thread(is_vip_active, uid)})
            except: continue
        items.sort(key=lambda x: x["balance"], reverse=True)
        top = items[:10]
        result = []
        for i, item in enumerate(top, 1):
            try: av_url = await get_avatar_url(item["uid_for_avatar"])
            except: av_url = None
            hidden_balance = item["display_balance"] == "▒▒▒▒▒"
            result.append({
                "place": i,
                "name": item["display"],
                "balance": None if hidden_balance else int(item["balance"]),
                "display_balance": item["display_balance"],
                "avatar": av_url or "",
                "custom_id": item["custom_id"],
                "user_id": item["user_id"],
                "vip": item["vip"],
            })
        return web.json_response(result)
    except Exception as e:
        import traceback
        print(f"[TOP] КРИТИЧЕСКАЯ ОШИБКА: {e}\n{traceback.format_exc()}")
        return web.json_response([])

async def handle_open_case(request):
    init_data = request.headers.get('X-Telegram-Init-Data')
    user_data = validate_init_data(init_data) if init_data else None
    if not user_data: return web.json_response({"error": "Auth error"}, status=403)
    user_id = user_data['id']
    try:
        data = await request.json()
        case_key = data.get('case_key')
    except: return web.json_response({"error": "Invalid data"}, status=400)

    if case_key not in CASES: return web.json_response({"error": "Кейс не найден"}, status=404)
    case_data = CASES[case_key]
    price = discounted_price(case_data["price"]) if new_year_sale_active() else case_data["price"]
    is_wedding_case = case_data.get("is_wedding_case", False)
    is_vip = await asyncio.to_thread(is_vip_active, user_id)

    if case_key == "lcase":
        last_open = await asyncio.to_thread(get_case_cooldown, user_id, case_key)
        if last_open:
            try:
                last_dt = datetime.fromisoformat(last_open)
                cd_sec = case_data["cooldown_vip"] if is_vip else case_data["cooldown_normal"]
                remaining = timedelta(seconds=cd_sec) - (datetime.now() - last_dt)
                if remaining.total_seconds() > 0:
                    minutes = int(remaining.total_seconds() // 60)
                    return web.json_response({"error": f"⏳ Легендарный кейс будет доступен через {minutes} мин."}, status=400)
            except ValueError:
                pass
        try:
            sale_active = new_year_sale_active()
            stars_price = discounted_price(25, minimum=1) if sale_active else 25
            invoice_link = await bot.create_invoice_link(
                title="👑 Легендарный кейс",
                description=f"Открытие легендарного кейса за {stars_price} Telegram Stars" + (" (скидка 30%)" if sale_active else ""),
                payload=f"lcase_{user_id}_25_ny" if sale_active else f"lcase_{user_id}_25",
                provider_token="",
                currency="XTR",
                prices=[LabeledPrice(label="Легендарный кейс", amount=stars_price)],
            )
            return web.json_response({
                "success": True,
                "payment_required": True,
                "invoice_link": invoice_link,
            })
        except Exception as e:
            print(f"[API] Не удалось создать счёт легендарного кейса: {e}")
            return web.json_response({"error": "Не удалось создать счёт Stars"}, status=500)
    if case_data.get("vip_only") and not is_vip: return web.json_response({"error": "👑 Только для VIP!"}, status=403)
    if case_data.get("is_pet_case"):
        from air import PET_COMMON_CASE, PET_RARE_CASE
        if await asyncio.to_thread(pet_count, user_id) >= 1:
            return web.json_response({"error": "У тебя уже есть питомец"}, status=400)
        pool = PET_COMMON_CASE if case_data["pet_pool"] == "common" else PET_RARE_CASE
        kind = random.choices(list(pool), weights=list(pool.values()), k=1)[0]
        spent, balance = await asyncio.to_thread(try_spend_balance, user_id, price)
        if not spent:
            return web.json_response({"error": "Недостаточно msg"}, status=400)
        temp_name = f"__pending_{user_id}_{int(datetime.now().timestamp())}"
        try:
            pet_id = await asyncio.to_thread(pet_add, user_id, kind, temp_name)
        except Exception:
            pet_id = 0
        if not pet_id:
            await asyncio.to_thread(add_balance, user_id, price)
            await asyncio.to_thread(log_transaction, user_id, user_id, price, "pet_case_refund")
            return web.json_response({"error": "Не удалось создать питомца. Msg возвращены."}, status=400)
        await asyncio.to_thread(log_transaction, user_id, user_id, -price, "pet_case")
        emoji, name, _ = PET_TYPES[kind]
        return web.json_response({"success": True, "result_text": f"🐾 Твой питомец: {emoji} {name}. Назови его командой /petname в боте.", "new_balance": await asyncio.to_thread(get_balance, user_id)})
    if is_wedding_case:
        couple_info = await asyncio.to_thread(get_couple_info, user_id)
        if not couple_info.get("ok"): return web.json_response({"error": "❌ Только для пар!"}, status=403)
        if not await asyncio.to_thread(wedding_case_claim_if_available, user_id, cooldown_hours=24):
            return web.json_response({"error": "⏳ Свадебный кейс уже открыт или на перезарядке"}, status=400)
        prize = _roll_wedding_prize()
        if prize["kind"] == "msg":
            await asyncio.to_thread(add_balance, couple_info["user1_id"], prize["amount"])
            await asyncio.to_thread(log_transaction, BOT_TREASURY_ID, couple_info["user1_id"], prize["amount"], "wedding_case_msg")
            res_text = f"💰 Пара получила: +{prize['amount']:,} msg"
        else:
            await asyncio.gather(
                asyncio.to_thread(give_vip_days, couple_info["user1_id"], prize["vip_days"]),
                asyncio.to_thread(give_vip_days, couple_info["user2_id"], prize["vip_days"]),
            )
            res_text = f"👑 VIP на {prize['vip_days']} дней каждому!"
        return web.json_response({"success": True, "result_text": f"{prize['phrase']}\n{res_text}", "new_balance": await asyncio.to_thread(get_balance, user_id)})
    cooldown_seconds = case_data["cooldown_vip"] if is_vip else case_data["cooldown_normal"]
    purchased, reason, current_balance, remaining_seconds = await asyncio.to_thread(
        claim_case_purchase, user_id, case_key, price, cooldown_seconds
    )
    if not purchased:
        if reason == "cooldown":
            return web.json_response({"error": "⏳ Кейс на перезарядке"}, status=400)
        return web.json_response({"error": f"😢 Недостаточно msg! Нужно: {price}, доступно: {current_balance}"}, status=400)
    await asyncio.to_thread(log_transaction, user_id, user_id, -price, "case")
    kind, msg_amount, vip_days = _roll_case_item(case_data)
    if kind == "vip":
        await asyncio.to_thread(give_vip_days, user_id, vip_days)
        result_text = f"👑 Выигрыш: VIP на {vip_days} дней"
    else:
        await asyncio.to_thread(add_balance, user_id, msg_amount)
        profit = msg_amount - price
        result_text = f"💰 Выигрыш: +{msg_amount:,} msg\n└─ Профит: {profit:+,} msg"
    return web.json_response({"success": True, "result_text": result_text, "new_balance": await asyncio.to_thread(get_balance, user_id)})

async def handle_casino(request):
    init_data = request.headers.get('X-Telegram-Init-Data')
    user_data = validate_init_data(init_data) if init_data else None
    if not user_data: return web.json_response({"error": "Auth error"}, status=403)
    user_id = user_data['id']
    try:
        data = await request.json()
        bet = int(data.get('bet', 1000))
    except: return web.json_response({"error": "Invalid data"}, status=400)
    if bet < 1000: return web.json_response({"error": "Минимальная ставка 1000 msg"}, status=400)
    balance = await asyncio.to_thread(get_balance, user_id)
    if balance < bet: return web.json_response({"error": "😢 Недостаточно msg!"}, status=400)
    spent, balance_after_spend = await asyncio.to_thread(try_spend_balance, user_id, bet)
    if not spent:
        return web.json_response({"error": f"😢 Баланс изменился. Доступно: {balance_after_spend} msg"}, status=400)
    lucky = await asyncio.to_thread(is_lucky_active, user_id)
    win_chance = 0.59 if lucky else 0.44
    roll = random.random()
    CASINO_SLOTS = ["🍒", "🍋", "🍊", "⭐", "💎", "7️⃣"]
    if roll < 0.03:
        symbol = random.choice(CASINO_SLOTS); result = [symbol, symbol, symbol]
    elif roll < win_chance:
        symbol = random.choice(CASINO_SLOTS); other = random.choice([s for s in CASINO_SLOTS if s != symbol]); positions = random.sample([0, 1, 2], 2); result = [other, other, other]; result[positions[0]] = symbol; result[positions[1]] = symbol
    else: result = random.sample(CASINO_SLOTS, 3)
    a, b, c = result
    mult = 0; kind = "casino_lose"
    if a == b == c:
        multipliers = {"🍒": 4, "🍋": 5, "🍊": 6, "⭐": 8, "💎": 12, "7️⃣": 25}
        mult = multipliers[a]; kind = "casino_jackpot" if a == "7️⃣" else "casino_win"
    elif a == b or b == c or a == c:
        mult = 1.5; kind = "casino_win"
    win_amount = int(bet * mult) if mult > 0 else 0
    if win_amount > 0: await asyncio.to_thread(add_balance, user_id, win_amount)
    await asyncio.gather(
        asyncio.to_thread(log_transaction, user_id, user_id, win_amount - bet, kind),
        asyncio.to_thread(increment_stat, user_id, "total_casino_games", 1),
        *([asyncio.to_thread(increment_stat, user_id, "total_casino_losses", bet)] if win_amount == 0 else []),
    )
    return web.json_response({"success": True, "result": result, "win_amount": win_amount, "mult": mult, "new_balance": await asyncio.to_thread(get_balance, user_id), "is_jackpot": a == b == c and a == "7️⃣"})

async def handle_buy_vip(request):
    init_data = request.headers.get('X-Telegram-Init-Data')
    user_data = validate_init_data(init_data) if init_data else None
    if not user_data: return web.json_response({"error": "Auth error"}, status=403)
    user_id = user_data['id']
    try:
        data = await request.json()
        weeks = int(data.get('weeks', 0))
    except: return web.json_response({"error": "Invalid data"}, status=400)
    if weeks not in (1, 2, 3): return web.json_response({"error": "Доступны пакеты VIP на 1, 2 или 3 недели"}, status=400)
    sale_active = new_year_sale_active()
    ok, info = await asyncio.to_thread(buy_vip, user_id, weeks, discount_percent=30 if sale_active else 0)
    if not ok: return web.json_response({"error": info}, status=400)
    return web.json_response({"success": True, "new_balance": await asyncio.to_thread(get_balance, user_id)})

async def handle_buy_vip_stars(request):
    init_data = request.headers.get('X-Telegram-Init-Data')
    user_data = validate_init_data(init_data) if init_data else None
    if not user_data: return web.json_response({"error": "Auth error"}, status=403)
    user_id = user_data['id']
    try:
        sale_active = new_year_sale_active()
        stars_price = discounted_price(10, minimum=1) if sale_active else 10
        invoice_link = await bot.create_invoice_link(
            title="VIP на 7 дней",
            description=f"Покупка VIP-статуса на 7 дней за {stars_price} ⭐" + (" (скидка 30%)" if sale_active else ""),
            payload=f"buyvip_{user_id}_7_ny" if sale_active else f"buyvip_{user_id}_7",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label="VIP", amount=stars_price)]
        )
        return web.json_response({"success": True, "link": invoice_link})
    except Exception as e:
        return web.json_response({"error": "Ошибка создания счета"}, status=500)

async def handle_buy_stars_link(request):
    init_data = request.headers.get('X-Telegram-Init-Data')
    user_data = validate_init_data(init_data) if init_data else None
    if not user_data: return web.json_response({"error": "Auth error"}, status=403)
    user_id = user_data['id']
    try:
        data = await request.json()
        stars = int(data.get('stars'))
    except: return web.json_response({"error": "Invalid data"}, status=400)

    package = get_package_by_stars(stars)
    if not package: return web.json_response({"error": "Пакет не найден"}, status=404)
    msg_amount = package[0]
    try:
        sale_active = new_year_sale_active()
        stars_price = discounted_price(stars, minimum=1) if sale_active else stars
        invoice_link = await bot.create_invoice_link(
            title=f"{msg_amount:,} msg",
            description=f"Покупка {msg_amount:,} msg за {stars_price} ⭐" + (" (скидка 30%)" if sale_active else ""),
            payload=f"buymsg_{user_id}_{stars}_ny" if sale_active else f"buymsg_{user_id}_{stars}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label="msg", amount=stars_price)]
        )
        return web.json_response({"success": True, "link": invoice_link})
    except Exception as e:
        return web.json_response({"error": "Ошибка создания счета"}, status=500)

# =====================================
#  ПЛАТЕЖИ (TELEGRAM STARS) — свой токен, свои обработчики
# =====================================

async def index_handler(request):
    file_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')
    if not os.path.exists(file_path): return web.Response(text=f"Файл не найден по пути: {file_path}", status=404)
    return web.FileResponse(file_path)

async def on_startup(app):
    # Telegram polling запускается только в run.py через общий Dispatcher.
    print("[API] Mini App API запущен; Telegram polling обслуживается единым процессом.")

_api_user_locks: dict[int, asyncio.Lock] = {}

@web.middleware
async def serialize_user_requests(request, handler):
    """Сериализует Mini App API-запросы одного пользователя для защиты баланса и кулдаунов."""
    init_data = request.headers.get("X-Telegram-Init-Data")
    user_data = validate_init_data(init_data) if init_data else None
    if not user_data:
        return await handler(request)
    user_id = user_data["id"]
    if is_account_deleted(user_id):
        return web.json_response({"error": "Аккаунт удалён без возможности восстановления"}, status=410)
    lock = _api_user_locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        return await handler(request)

from database import (
    PET_TYPES, PET_FEED_PRICE, PET_MOOD_MAX, PET_ACTION_COOLDOWN,
    pet_get_active, pet_get_status, pet_feed, pet_update_mood,
    pet_count, pet_get_by_user, pet_add, pet_rename, pet_is_name_taken, PET_NAME_MAX_LEN, PET_RENAME_PRICE,
    pet_action_get_cooldown, pet_action_set_cooldown, pet_xp_get, pet_xp_add,
)


async def handle_pet(request):
    user = validate_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    if not user or not await asyncio.to_thread(get_user, user["id"]):
        return web.json_response({"error": "Нет доступа"}, status=403)
    uid = user["id"]
    pet = await asyncio.to_thread(pet_get_active, uid)
    if not pet:
        pets = await asyncio.to_thread(__import__("database").pet_get_by_user, uid)
        pet = pets[0] if pets else None
    if not pet:
        return web.json_response({"pet": None})
    pid, _, kind, name, mood, *_ = pet
    if request.method == "POST":
        try:
            action = (await request.json()).get("action")
        except (ValueError, AttributeError):
            return web.json_response({"error": "Неверный запрос"}, status=400)
        if action == "rename":
            name = (await request.json()).get("name", "")
            if not isinstance(name, str):
                return web.json_response({"error": "Неверное имя"}, status=400)
            name = name.strip()
            if not 1 <= len(name) <= PET_NAME_MAX_LEN or any(c in name for c in "<>&@\n\r\t"):
                return web.json_response({"error": "Недопустимое имя"}, status=400)
            if await asyncio.to_thread(pet_is_name_taken, name):
                return web.json_response({"error": "Имя уже занято"}, status=400)
            first = pet[3].startswith("__pending_")
            if not first:
                rename_price = discounted_price(PET_RENAME_PRICE) if new_year_sale_active() else PET_RENAME_PRICE
                spent, _ = await asyncio.to_thread(try_spend_balance, uid, rename_price)
                if not spent:
                    return web.json_response({"error": "Недостаточно msg"}, status=400)
            if not await asyncio.to_thread(pet_rename, pid, name):
                if not first:
                    await asyncio.to_thread(add_balance, uid, rename_price)
                return web.json_response({"error": "Не удалось изменить имя"}, status=400)
            if not first:
                await asyncio.to_thread(log_transaction, uid, uid, -rename_price, "pet_rename")
            pet = await asyncio.to_thread(pet_get_active, uid) or pet
        elif action == "feed":
            status = await asyncio.to_thread(pet_get_status, pid)
            if not status or not status["is_hungry"]:
                return web.json_response({"error": "Питомец ещё сыт"}, status=400)
            feed_price = discounted_price(PET_FEED_PRICE) if new_year_sale_active() else PET_FEED_PRICE
            spent, _ = await asyncio.to_thread(try_spend_balance, uid, feed_price)
            if not spent:
                return web.json_response({"error": "Недостаточно msg"}, status=400)
            await asyncio.to_thread(log_transaction, uid, uid, -feed_price, "pet_feed")
            await asyncio.to_thread(pet_feed, pid)
        elif action in ("pet", "wash", "play"):
            last = await asyncio.to_thread(pet_action_get_cooldown, pid, action)
            if last:
                try:
                    if datetime.now() - datetime.fromisoformat(last) < PET_ACTION_COOLDOWN:
                        return web.json_response({"error": "Действие на перезарядке"}, status=400)
                except ValueError:
                    pass
            await asyncio.to_thread(pet_action_set_cooldown, pid, action)
            await asyncio.to_thread(pet_update_mood, pid, min(PET_MOOD_MAX, mood + 10))
        else:
            return web.json_response({"error": "Неизвестное действие"}, status=400)
        await asyncio.to_thread(pet_xp_add, pid)
        pet = await asyncio.to_thread(pet_get_active, uid) or pet
        mood = pet[4]
    pid, _, kind, name, mood, *_ = pet
    xp = await asyncio.to_thread(pet_xp_get, pid)
    status = await asyncio.to_thread(pet_get_status, pid) or {}
    return web.json_response({"pet": {
        "type": kind, "name": name, "mood": mood,
        "needs_name": name.startswith("__pending_"), "rename_price": discounted_price(PET_RENAME_PRICE) if new_year_sale_active() else PET_RENAME_PRICE,
        "level": xp // 100 + 1, "xp": xp % 100,
        "hungry": status.get("is_hungry", True),
        "feed_price": discounted_price(PET_FEED_PRICE) if new_year_sale_active() else PET_FEED_PRICE,
        "model": "/pet-models/animal_" + kind + ".glb" if kind in PET_TYPES else None,
    }, "balance": await asyncio.to_thread(get_balance, uid)})


app = web.Application(middlewares=[serialize_user_requests])
app.on_startup.append(on_startup)

app.router.add_get('/api/pet', handle_pet)
app.router.add_post('/api/pet', handle_pet)
async def pet_model_file(request):
    filename = request.match_info["filename"]
    allowed = {"animal_" + kind + ".glb" for kind in PET_TYPES}
    if filename not in allowed:
        raise web.HTTPNotFound()
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "miniapp", "assets", "pets", "models", filename)
    if not os.path.isfile(path):
        raise web.HTTPNotFound()
    return web.FileResponse(path)

app.router.add_get('/pet-models/{filename}', pet_model_file)
app.router.add_get('/', index_handler)
app.router.add_get('/api/bg', handle_get_bg)
app.router.add_get('/api/newyear_bg', handle_get_newyear_bg)
app.router.add_get('/api/profile', handle_get_profile)
app.router.add_post('/api/spin_wheel', handle_spin_wheel)
app.router.add_get('/api/top', handle_get_top)
app.router.add_post('/api/open_case', handle_open_case)
app.router.add_post('/api/casino', handle_casino)
app.router.add_post('/api/buy_vip', handle_buy_vip)
app.router.add_post('/api/buy_vip_stars', handle_buy_vip_stars)
app.router.add_post('/api/buy_stars', handle_buy_stars_link)
app.router.add_get('/api/shop_items', handle_get_shop_items)
app.router.add_get('/api/fallback_avatar', handle_fallback_avatar)
app.router.add_get('/api/avatar/{user_id}', handle_get_avatar)

cors = aiohttp_cors.setup(app, defaults={"*": aiohttp_cors.ResourceOptions(allow_credentials=True, expose_headers="*", allow_headers="*")})
for route in list(app.router.routes()): cors.add(route)

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 8080))
    web.run_app(app, host='0.0.0.0', port=port)
