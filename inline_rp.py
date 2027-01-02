"""Инлайн-РП и скрытые сообщения Telegram."""
import asyncio
import html
import secrets

from aiogram import F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InlineQuery, InlineQueryResultArticle, InputTextMessageContent,
    InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery,
)
from database import get_conn, release_conn

# Первые десять индексов сохранены для старых кнопок.
ACTIONS = (
    ("погладить", "🐾", "хочет тебя погладить", "погладил {target}"),
    ("обнять", "🫂", "хочет тебя обнять", "обнял {target}"),
    ("поцеловать", "💋", "хочет тебя поцеловать", "поцеловал {target}"),
    ("прижаться", "🤗", "хочет к тебе прижаться", "прижался к {target}"),
    ("пощекотать", "😄", "хочет тебя пощекотать", "пощекотал {target}"),
    ("подмигнуть", "😉", "хочет тебе подмигнуть", "подмигнул {target}"),
    ("пожать руку", "🤝", "хочет пожать тебе руку", "пожал руку {target}"),
    ("дать пять", "✋", "хочет дать тебе пять", "дал пять {target}"),
    ("потрепать", "🧸", "хочет потрепать тебя по голове", "потрепал {target} по голове"),
    ("покормить", "🍪", "хочет тебя покормить", "покормил {target}"),
    ("укусить", "🦷", "хочет тебя укусить", "укусил {target}"),
    ("пожалеть", "🥹", "хочет тебя пожалеть", "пожалел {target}"),
    ("ударить", "👊", "хочет тебя ударить", "ударил {target}"),
    ("пнуть", "🦵", "хочет тебя пнуть", "пнул {target}"),
    ("укусить за ухо", "🐱", "хочет укусить тебя за ушко", "укусил {target} за ушко"),
    ("подарить цветы", "💐", "хочет подарить тебе цветы", "подарил цветы {target}"),
    ("подарить сердце", "❤️", "хочет подарить тебе сердце", "подарил сердце {target}"),
    ("взять за руку", "🤝", "хочет взять тебя за руку", "взял за руку {target}"),
    ("поклониться", "🙇", "хочет тебе поклониться", "поклонился {target}"),
    ("помахать", "👋", "хочет тебе помахать", "помахал {target}"),
    ("погладить по щеке", "🫶", "хочет погладить тебя по щеке", "погладил {target} по щеке"),
    ("ущипнуть", "🤏", "хочет тебя ущипнуть", "ущипнул {target}"),
    ("подарить плюшку", "🧸", "хочет подарить тебе плюшевого медведя", "подарил плюшевого медведя {target}"),
    ("сделать массаж", "💆", "хочет сделать тебе массаж", "сделал массаж {target}"),
    ("покружить", "💫", "хочет тебя покружить", "покружил {target}"),
    ("положить голову", "😴", "хочет положить голову тебе на плечо", "положил голову на плечо {target}"),
    ("показать язык", "😛", "хочет показать тебе язык", "показал язык {target}"),
    ("дать конфету", "🍬", "хочет угостить тебя конфетой", "угостил конфетой {target}"),
    ("погрозить", "😠", "хочет погрозить тебе пальцем", "погрозил пальцем {target}"),
    ("подарить поцелуй", "😘", "хочет послать тебе воздушный поцелуй", "послал воздушный поцелуй {target}"),
)


def _init():
    conn = get_conn()
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS inline_messages (
            token TEXT PRIMARY KEY, kind TEXT NOT NULL, sender_id BIGINT NOT NULL,
            sender_name TEXT NOT NULL, recipient_id BIGINT, body TEXT NOT NULL,
            action_id INTEGER, completed INTEGER NOT NULL DEFAULT 0
        )""")
        conn.commit()
    finally:
        release_conn(conn)


def _save(kind, sender, recipient_id, body, action_id=None):
    token = secrets.token_urlsafe(16)
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO inline_messages (token,kind,sender_id,sender_name,recipient_id,body,action_id) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (token, kind, sender.id, sender.full_name, recipient_id, body, action_id),
        )
        conn.commit()
    finally:
        release_conn(conn)
    return token


def _load(token):
    conn = get_conn()
    try:
        return conn.execute(
            "SELECT kind,sender_id,sender_name,recipient_id,body,action_id,completed FROM inline_messages WHERE token=%s",
            (token,),
        ).fetchone()
    finally:
        release_conn(conn)


def _finish(token):
    conn = get_conn()
    try:
        conn.execute("UPDATE inline_messages SET completed=1 WHERE token=%s", (token,))
        conn.commit()
    finally:
        release_conn(conn)


def _mention(uid, name, username=None):
    # Показываем имя Telegram-профиля, не @username.
    label = html.escape(name or ("@" + username if username else str(uid)))
    return f'<a href="tg://user?id={int(uid)}">{label}</a>'


def _recipient(spec):
    """@username или числовой Telegram ID среди зарегистрированных игроков."""
    spec = spec.strip()
    if spec.startswith("@"):
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT user_id,full_name,username FROM users WHERE lower(username)=lower(%s)",
                (spec[1:],),
            ).fetchone()
        finally:
            release_conn(conn)
        return row if row else None
    if spec.isascii() and spec.isdigit():
        value = spec
        if not value.isascii() or not value.isdigit() or len(value) > 16:
            return None
        conn = get_conn()
        try:
            return conn.execute(
                "SELECT user_id,full_name,username FROM users WHERE user_id=%s", (int(value),)
            ).fetchone()
        finally:
            release_conn(conn)
    return None



def _article(id_, title, description, text, keyboard=None):
    return InlineQueryResultArticle(
        id=id_, title=title, description=description,
        input_message_content=InputTextMessageContent(message_text=text, parse_mode="HTML"),
        reply_markup=keyboard,
    )


def install_inline_rp(dp, bot):
    import asyncio
    lock = asyncio.Lock()
    _init()

    @dp.inline_query()
    async def inline_rp(query: InlineQuery):
        raw = query.query.strip()
        sender = query.from_user
        lower = raw.lower().replace("ё", "е")
        rp_recipient = None


        # Новый формат: свободный текст + получатель последним аргументом.
        # Примеры: "Привет! @username" или "Привет! 123456789".
        suffix = raw.rsplit(maxsplit=1)
        if len(suffix) == 2 and (suffix[-1].startswith("@") or (suffix[-1].isascii() and suffix[-1].isdigit())):
            candidate = suffix[-1]
            body = suffix[0].strip()
            # Если текст перед @username/ID начинается с РП-команды,
            # это адресат РП-действия, а не получатель скрытого сообщения.
            rp_names = {a[0].replace("ё", "е") for a in ACTIONS}
            body_lower = body.lower().replace("ё", "е")
            is_rp_action = any(
                body_lower == name
                or body_lower.startswith(name + " ")
                or body_lower.startswith(name + "|")
                for name in rp_names
            )
            if body and is_rp_action:
                rp_recipient = await asyncio.to_thread(_recipient, candidate)
                if not rp_recipient:
                    await query.answer([_article("rp_recipient_not_found", "⚠️ Получатель не найден",
                        "Укажите зарегистрированный @username или Telegram ID",
                        "⚠️ Не удалось найти получателя РП-действия.")],
                        cache_time=0, is_personal=True)
                    return
            if body and not is_rp_action:
                recipient = await asyncio.to_thread(_recipient, candidate)
                if not recipient:
                    await query.answer([_article("secret_not_found", "⚠️ Получатель не найден",
                        "Проверьте @username или Telegram ID", "⚠️ Получатель не найден. Проверьте @username или Telegram ID.")],
                        cache_time=0, is_personal=True)
                    return
                if len(body) > 180:
                    await query.answer([_article("secret_too_long", "⚠️ Слишком длинное сообщение",
                        "Максимум 180 символов", "⚠️ Скрытое сообщение должно содержать не более 180 символов.")],
                        cache_time=0, is_personal=True)
                    return
                uid, name, username = recipient
                token = await asyncio.to_thread(_save, "secret", sender, uid, body)
                keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="💌 Посмотреть сообщение", callback_data="irpsec:" + token)
                ]])
                text = (f"💌 <b>Скрытое сообщение</b>\n\nОт: {_mention(sender.id, sender.full_name, sender.username)}"
                        f"\nКому: {_mention(uid, name or str(uid), username)}")
                await query.answer([_article(token, "💌 Отправить скрытое сообщение",
                    "Текст увидят только вы и получатель", text, keyboard)], cache_time=0, is_personal=True)
                return
        if lower == "секрет" or lower.startswith("секрет "):
            # Формат: секрет @username | текст
            parts = raw.split(maxsplit=1)
            rest = parts[1] if len(parts) == 2 else ""
            if "|" not in rest:
                await query.answer([_article("secret_help", "💌 Скрытое сообщение",
                    "секрет @ник | текст или секрет 123456789 | текст", "💌 Укажите получателя и текст: секрет @ник | текст")],
                    cache_time=0, is_personal=True)
                return
            spec, body = (s.strip() for s in rest.split("|", 1))
            recipient = await asyncio.to_thread(_recipient, spec)
            if not recipient or not body or len(body) > 180:
                reason = "Получатель не найден по @username" if not recipient else "Текст должен содержать 1–180 символов"
                await query.answer([_article("secret_error", "⚠️ " + reason,
                    "Проверьте ник или ID и текст", "⚠️ " + reason)], cache_time=0, is_personal=True)
                return
            uid, name, username = recipient
            token = await asyncio.to_thread(_save, "secret", sender, uid, body)
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="💌 Посмотреть сообщение", callback_data="irpsec:" + token)
            ]])
            text = (f"💌 <b>Скрытое сообщение</b>\n\nОт: {_mention(sender.id, sender.full_name, sender.username)}"
                    f"\nКому: {_mention(uid, name or str(uid), username)}")
            await query.answer([_article(token, "💌 Отправить скрытое сообщение",
                "Текст увидят только вы и получатель", text, keyboard)], cache_time=0, is_personal=True)
            return

        # Дополнительный текст можно указать на следующей строке после команды.
        # Для совместимости также поддерживается старый формат: команда текст / команда | текст.
        rp_lines = raw.splitlines()
        if not rp_lines:
            await query.answer([], cache_time=0, is_personal=True)
            return
        rp_command = rp_lines[0].strip()
        rp_lower = rp_command.lower().replace("ё", "е")
        next_text = "\n".join(line.strip() for line in rp_lines[1:] if line.strip()).strip()
        exact = sorted(enumerate(ACTIONS), key=lambda x: len(x[1][0]), reverse=True)
        chosen = None
        custom = ""
        for i, action in exact:
            cmd = action[0].replace("ё", "е")
            if rp_lower == cmd:
                chosen = i
                custom = next_text
                break
            if rp_lower.startswith(cmd + " ") or rp_lower.startswith(cmd + "|"):
                chosen = i
                inline_text = rp_command[len(action[0]):].lstrip(" |").strip()
                custom = "\n".join(part for part in (inline_text, next_text) if part)
                break
        # Адресат, указанный последним аргументом, не является дополнительным текстом.
        if rp_recipient and custom:
            suffix_arg = raw.rsplit(maxsplit=1)[-1]
            if custom == suffix_arg:
                custom = ""

        if chosen is not None and len(custom) > 20:
            await query.answer([], cache_time=0, is_personal=True,
                               switch_pm_text="Текст: максимум 20 символов", switch_pm_parameter="rp")
            return
        # Без выбранного действия показываем каталог РП-команд.
        # Выбор элемента каталога отправляет только инструкцию, а не действие с заглушкой.
        if chosen is None:
            matches = [
                (i, action) for i, action in enumerate(ACTIONS)
                if not lower or action[0].replace("ё", "е").startswith(lower)
            ]
            results = []
            for i, (command, emoji, proposal, _) in matches:
                usage = f"@AminaGame {command} @username"
                results.append(_article(
                    f"rp_help_{i}", f"{emoji} {command.capitalize()}",
                    f"Формат: {usage}",
                    f"ℹ️ <b>РП-команда: {html.escape(command)}</b>\n\n"
                    f"Чтобы выполнить действие, напишите:\n<code>{html.escape(usage)}</code>\n"
                    "Вместо @username укажите Telegram username или числовой ID."
                ))
            await query.answer(results, cache_time=0, is_personal=True)
            return

        if rp_recipient is None:
            command, emoji, _, _ = ACTIONS[chosen]
            usage = f"@AminaGame {command} @username"
            await query.answer([_article(
                f"rp_need_recipient_{chosen}", f"{emoji} {command.capitalize()} — укажите адресата",
                f"Формат: {usage}",
                f"⚠️ Для выполнения команды <b>{html.escape(command)}</b> укажите получателя:\n"
                f"<code>{html.escape(usage)}</code>\n"
                "Вместо @username можно указать числовой Telegram ID."
            )], cache_time=0, is_personal=True)
            return

        results = []
        i = chosen
        command, emoji, proposal, result = ACTIONS[i]
        target_id, target_name, target_username = rp_recipient
        target_text = _mention(target_id, target_name or str(target_id), target_username)
        action_text = result.format(target=target_text)
        message_text = f"{emoji} <b>{html.escape(sender.full_name)}</b> {action_text}"
        if custom:
            message_text += "\n\n💬 " + html.escape(custom)
        results.append(_article(
            f"rp_{i}_{sender.id}_{target_id}", f"{emoji} {command.capitalize()}",
            f"{sender.full_name} {action_text}",
            message_text,
        ))
        await query.answer(results, cache_time=0, is_personal=True)


    @dp.callback_query(F.data.startswith("irpsec:"))
    async def secret_view(call: CallbackQuery):
        token = call.data.split(":", 1)[1]
        row = await asyncio.to_thread(_load, token)
        if not row or row[0] != "secret":
            await call.answer("Сообщение недоступно.", show_alert=True)
        elif call.from_user.id not in (row[1], row[3]):
            await call.answer("Это скрытое сообщение не для вас.", show_alert=True)
        else:
            await call.answer(row[4], show_alert=True)

    # Фильтр пропускает в RP-обработчик только настоящие RP-действия.
    # Иначе общий F.reply_to_message, F.text перехватывал ВСЕ ответы на сообщения
    # раньше команд /start, /addmsg и остальных обработчиков.
    def is_reply_rp_action(message):
        raw = (message.text or "").strip().lower().replace("ё", "е")
        return any(
            raw == action[0].replace("ё", "е")
            or raw.startswith(action[0].replace("ё", "е") + " ")
            or raw.startswith(action[0].replace("ё", "е") + "|")
            for action in ACTIONS
        )

    # РП-команды, отправленные обычным сообщением в ответ на сообщение.
    # Получатель фиксируется по автору reply, а не определяется по тому, кто нажал кнопку.
    @dp.message(F.reply_to_message, F.text, is_reply_rp_action)
    async def reply_rp(message):
        raw = (message.text or "").strip()
        if not message.from_user or not message.reply_to_message or not message.reply_to_message.from_user:
            return
        normalized = raw.lower().replace("ё", "е")
        chosen = None
        custom = ""
        for i, action in sorted(enumerate(ACTIONS), key=lambda x: len(x[1][0]), reverse=True):
            command = action[0].replace("ё", "е")
            if normalized == command:
                chosen = i
                break
            if normalized.startswith(command + " ") or normalized.startswith(command + "|"):
                chosen = i
                custom = raw[len(action[0]):].lstrip(" |").strip()
                break
        if chosen is None:
            return
        if len(custom) > 20:
            await message.answer("⚠️ Дополнительный текст к РП-команде: максимум 20 символов.")
            return
        sender = message.from_user
        recipient = message.reply_to_message.from_user
        if recipient.is_bot or recipient.id == sender.id:
            await message.answer("⚠️ Нельзя отправить РП-действие самому себе или боту.")
            return
        emoji, _, _, result = ACTIONS[chosen]
        sender_link = _mention(sender.id, sender.full_name, sender.username)
        recipient_link = _mention(recipient.id, recipient.full_name, recipient.username)
        action_text = result.format(target=recipient_link)
        text = f"{emoji} <b>{sender_link}</b> {action_text}"
        if custom:
            text += "\n\n💬 " + html.escape(custom)
        # Не отвечаем через reply: иначе Telegram повторно показывает исходную РП-команду «пнуть» в цитате.
        await message.answer(text, parse_mode="HTML")

    @dp.callback_query(F.data.startswith("irp2:"))
    async def custom_rp(call: CallbackQuery):
        try:
            _, token, choice = call.data.split(":")
        except ValueError:
            await call.answer("Некорректное действие.", show_alert=True)
            return
        async with lock:
            row = await asyncio.to_thread(_load, token)
            if not row or row[0] != "rp" or row[6] or choice not in ("y", "n"):
                await call.answer("Действие уже завершено или недоступно.", show_alert=True)
                return
            _, sender_id, sender_name, recipient_id, body, action_id, _ = row
            if recipient_id is not None and call.from_user.id != recipient_id:
                await call.answer("Это действие адресовано другому пользователю.", show_alert=True)
                return
            if call.from_user.id == sender_id or (not call.inline_message_id and not call.message):
                await call.answer("Ответить может только собеседник.", show_alert=True)
                return
            receiver = html.escape(call.from_user.full_name)
            if choice == "n":
                text = f"❌ <b>{receiver}</b> отказался(лась)"
            else:
                _, emoji, _, result = ACTIONS[action_id]
                text = f"{emoji} <b>{html.escape(sender_name)}</b> " + result.format(target=f"<b>{receiver}</b>")
                text += "\n\n💬 " + html.escape(body)
            try:
                if call.inline_message_id:
                    await bot.edit_message_text(inline_message_id=call.inline_message_id,
                                                text=text, parse_mode="HTML", reply_markup=None)
                else:
                    await call.message.edit_text(text=text, parse_mode="HTML", reply_markup=None)
            except TelegramBadRequest:
                await call.answer("Действие уже завершено или недоступно.", show_alert=True)
                return
            await asyncio.to_thread(_finish, token)
            await call.answer()

    # Совместимость с ранее отправленными РП-кнопками.
    @dp.callback_query(F.data.startswith("irp:"))
    async def inline_rp_answer(call: CallbackQuery):
        try:
            _, sender_id, action_id, choice = call.data.split(":")
            sender_id, action_id = int(sender_id), int(action_id)
            if not (0 <= action_id < len(ACTIONS)) or choice not in ("y", "n"):
                raise ValueError
        except (ValueError, AttributeError):
            await call.answer("Некорректное действие", show_alert=True)
            return
        if call.from_user.id == sender_id or not call.inline_message_id:
            await call.answer("Ответить может только собеседник.", show_alert=True)
            return
        receiver = html.escape(call.from_user.full_name)
        emoji, result = ACTIONS[action_id][1], ACTIONS[action_id][3]
        if choice == "n":
            text = f"❌ <b>{receiver}</b> отказался(лась)"
        else:
            try:
                sender = (await bot.get_chat(sender_id)).full_name
            except TelegramBadRequest:
                await call.answer("Предложение устарело, отправьте его заново.", show_alert=True)
                return
            text = f"{emoji} <b>{html.escape(sender)}</b> " + result.format(target=f"<b>{receiver}</b>")
        async with lock:
            try:
                await bot.edit_message_text(inline_message_id=call.inline_message_id,
                                            text=text, parse_mode="HTML", reply_markup=None)
            except TelegramBadRequest:
                await call.answer("Действие уже завершено или недоступно.", show_alert=True)
                return
        await call.answer()
