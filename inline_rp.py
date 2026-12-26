"""Инлайн-РП для личных переписок Telegram."""
import asyncio
import html
from collections import OrderedDict

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InlineQuery, InlineQueryResultArticle, InputTextMessageContent,
    InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery,
)

# Команда, эмодзи, предложение, результат. {target} — имя собеседника.
ACTIONS = (
    ("погладить", "🐾", "хочет тебя погладить", "погладил(а) {target}"),
    ("обнять", "🫂", "хочет тебя обнять", "обнял(а) {target}"),
    ("поцеловать", "💋", "хочет тебя поцеловать", "поцеловал(а) {target}"),
    ("прижаться", "🤗", "хочет к тебе прижаться", "прижался(ась) к {target}"),
    ("пощекотать", "😄", "хочет тебя пощекотать", "пощекотал(а) {target}"),
    ("подмигнуть", "😉", "хочет тебе подмигнуть", "подмигнул(а) {target}"),
    ("пожать руку", "🤝", "хочет пожать тебе руку", "пожал(а) руку: {target}"),
    ("дать пять", "✋", "хочет дать тебе пять", "дал(а) пять: {target}"),
    ("потрепать", "🧸", "хочет потрепать тебя по голове", "потрепал(а) по голове: {target}"),
    ("покормить", "🍪", "хочет тебя покормить", "покормил(а) {target}"),
)


def install_inline_rp(dp, bot):
    names = OrderedDict()
    completed = OrderedDict()
    lock = asyncio.Lock()

    @dp.inline_query()
    async def inline_rp(query: InlineQuery):
        search = query.query.strip().lower().replace("ё", "е")
        sender = query.from_user.full_name
        uid = query.from_user.id
        names[uid] = sender
        names.move_to_end(uid)
        if len(names) > 10000:
            names.popitem(last=False)
        results = []
        for i, (command, emoji, proposal, _) in enumerate(ACTIONS):
            if search and not command.startswith(search):
                continue
            prefix = f"irp:{uid}:{i}"
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Принять", callback_data=prefix+":y", style="success"),
                InlineKeyboardButton(text="Отказаться", callback_data=prefix+":n", style="danger"),
            ]])
            results.append(InlineQueryResultArticle(
                id=f"rp_{i}_{uid}",
                title=f"{emoji} {command.capitalize()}",
                description=f"{sender} {proposal}",
                input_message_content=InputTextMessageContent(
                    message_text=f"{emoji} <b>{html.escape(sender)}</b> {proposal}",
                    parse_mode="HTML",
                ),
                reply_markup=keyboard,
            ))
        await query.answer(results, cache_time=0, is_personal=True)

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
        if call.from_user.id == sender_id:
            await call.answer("Ответить может только собеседник.", show_alert=True)
            return
        if not call.inline_message_id:
            await call.answer("Действие недоступно.", show_alert=True)
            return
        receiver = html.escape(call.from_user.full_name)
        emoji, result = ACTIONS[action_id][1], ACTIONS[action_id][3]
        if choice == "n":
            text = f"❌ <b>{receiver}</b> отказался(лась)"
        else:
            sender = names.get(sender_id)
            if not sender:
                try:
                    sender = (await bot.get_chat(sender_id)).full_name
                except TelegramBadRequest:
                    await call.answer("Предложение устарело, отправьте его заново.", show_alert=True)
                    return
            result = result.format(target=f"<b>{receiver}</b>")
            text = f"{emoji} <b>{html.escape(sender)}</b> {result}"
        async with lock:
            mid = call.inline_message_id
            if mid in completed:
                await call.answer("Действие уже завершено.", show_alert=True)
                return
            try:
                await bot.edit_message_text(inline_message_id=mid, text=text,
                                            parse_mode="HTML", reply_markup=None)
            except TelegramBadRequest:
                await call.answer("Действие уже завершено или недоступно.", show_alert=True)
                return
            completed[mid] = True
            if len(completed) > 10000:
                completed.popitem(last=False)
        await call.answer()
