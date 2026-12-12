"""Owner-only anime character discovery using the public Jikan API.

This module only stages search results. A card is added to the existing
PostgreSQL-backed cards collection after the owner presses Add Card.
"""
import asyncio
import io
import logging
import re
import uuid
from datetime import datetime, timezone
from html import escape

import aiohttp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

from config import OWNER_ID, CHARA_CHANNEL_ID, RARITIES
from database import db, cards_col, atomic, lock_query

logger = logging.getLogger(__name__)

pending_col = db["ai_card_finder_pending"]
sequence_col = db["ai_card_sequences"]
JIKAN_BASE = "https://api.jikan.moe/v4"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=25)
MAX_CANDIDATES = 25
PAGE_SIZE = 5


def _owner_private(update: Update) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    return bool(user and chat and user.id == OWNER_ID and chat and chat.type == "private")


def _normal(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _image_url(character: dict) -> str:
    images = character.get("images") or {}
    for source in ("jpg", "webp"):
        entry = images.get(source) or {}
        url = entry.get("image_url") or entry.get("large_image_url")
        if url and str(url).startswith("https://"):
            return str(url)
    return ""


async def _jikan_get(session: aiohttp.ClientSession, path: str, params=None):
    url = JIKAN_BASE + path
    for attempt in range(3):
        async with session.get(url, params=params) as response:
            if response.status == 429:
                retry = response.headers.get("Retry-After", "3")
                try:
                    delay = min(10, max(2, float(retry)))
                except ValueError:
                    delay = 3
                if attempt < 2:
                    await asyncio.sleep(delay)
                    continue
                raise RuntimeError("Jikan API rate limit ဖြစ်နေပါတယ်။ ခဏနားပြီး ပြန်ရှာပါ။")
            if response.status >= 500 and attempt < 2:
                await asyncio.sleep(2 + attempt)
                continue
            if response.status != 200:
                body = (await response.text())[:200]
                raise RuntimeError("Jikan API error %s: %s" % (response.status, body))
            payload = await response.json(content_type=None)
            return payload.get("data") or []
    return []


async def _next_card_id() -> str:
    with atomic():
        lock_query("ai_card_sequences", {"key": "cards"})
        sequence = sequence_col.find_one({"key": "cards"})
        if not sequence:
            highest = 0
            for card in cards_col.find({}):
                for candidate in (card.get("card_id"), card.get("id")):
                    match = re.search(r"(\d+)", str(candidate or ""))
                    if match:
                        highest = max(highest, int(match.group(1)))
            next_value = highest + 1
            sequence_col.insert_one({"key": "cards", "value": next_value})
        else:
            next_value = int(sequence.get("value", 0)) + 1
            sequence_col.update_one({"key": "cards"}, {"$set": {"value": next_value}})
    return str(next_value).zfill(3)


def _duplicate(name: str, anime: str) -> bool:
    target_name, target_anime = _normal(name), _normal(anime)
    for card in cards_col.find({}):
        if _normal(card.get("name")) == target_name and _normal(card.get("anime")) == target_anime:
            return True
    return False


def _candidate_text(candidate: dict, index: int, total: int) -> str:
    name = escape(str(candidate.get("name") or "Unknown"))
    role = escape(str(candidate.get("role") or "Unknown"))
    anime = escape(str(candidate.get("anime") or "Unknown"))
    status = "⚠️ Database ထဲတွင် ရှိပြီးသား" if candidate.get("duplicate") else "🆕 အသစ်ဖြစ်နိုင်"
    return (
        "✨ <b>NEXUS AI CARD FINDER</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🎴 <b>Character:</b> {name}\n"
        f"📺 <b>Anime:</b> {anime}\n"
        f"🎭 <b>Role:</b> {role}\n"
        f"🔎 <b>Database:</b> {status}\n"
        f"📑 <b>Result:</b> {index + 1}/{total}\n\n"
        "ℹ️ အမည်နှင့်ပုံကို Owner ကိုယ်တိုင်စစ်ဆေးပြီးမှ Add Card နှိပ်ပါ။"
    )


async def _edit_result_message(query, text: str, keyboard=None):
    """Edit either a photo caption or a plain text fallback message."""
    message = query.message
    if message and (message.photo or message.animation or message.video or message.document):
        return await query.edit_message_caption(
            caption=text, parse_mode=ParseMode.HTML, reply_markup=keyboard
        )
    return await query.edit_message_text(
        text=text, parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


def _candidate_keyboard(token: str, index: int, total: int, duplicate: bool):
    row = []
    if index > 0:
        row.append(InlineKeyboardButton("⬅️ Previous", callback_data=f"ncf:prev:{token}:{index}"))
    if index + 1 < total:
        row.append(InlineKeyboardButton("Next ➡️", callback_data=f"ncf:next:{token}:{index}"))
    rows = [row] if row else []
    action = [
        InlineKeyboardButton("⏭ Skip", callback_data=f"ncf:skip:{token}:{index}"),
        InlineKeyboardButton("✖ Close", callback_data=f"ncf:close:{token}"),
    ]
    if not duplicate:
        action.insert(0, InlineKeyboardButton("➕ Add Card", callback_data=f"ncf:add:{token}:{index}"))
    rows.append(action)
    return InlineKeyboardMarkup(rows)


async def findcards_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if not message:
        return
    if not _owner_private(update):
        await message.reply_text("⛔ ဒီ Command ကို Owner က Private Chat မှာသာ အသုံးပြုနိုင်ပါတယ်။")
        return
    anime_query = " ".join(context.args or []).strip()
    if not anime_query:
        await message.reply_text(
            "အသုံးပြုပုံ: <code>/findcards Anime Name</code>\n"
            "ဥပမာ: <code>/findcards Naruto</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    status = await message.reply_text("🔎 Anime နဲ့ Character အသစ်တွေ ရှာနေပါတယ်...")
    try:
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
            anime_results = await _jikan_get(
                session, "/anime", {"q": anime_query, "limit": 5, "sfw": "true"}
            )
        if not anime_results:
            await status.edit_text("❌ Anime မတွေ့ပါ။ အမည်ကို ပြန်စစ်ပြီး ရှာပါ။")
            return
        buttons = []
        for item in anime_results:
            title = item.get("title") or item.get("title_english") or "Unknown"
            anime_id = item.get("mal_id")
            if anime_id:
                short_title = str(title)[:45]
                buttons.append([InlineKeyboardButton(
                    short_title, callback_data=f"ncf:anime:{anime_id}"
                )])
        if not buttons:
            await status.edit_text("❌ ရွေးချယ်နိုင်တဲ့ Anime မတွေ့ပါ။")
            return
        token = uuid.uuid4().hex[:12]
        pending_col.insert_one({
            "token": token, "owner_id": OWNER_ID, "kind": "anime_choices",
            "anime_choices": [
                {
                    "mal_id": item.get("mal_id"),
                    "title": item.get("title") or item.get("title_english") or "Unknown",
                }
                for item in anime_results if item.get("mal_id")
            ],
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        # Anime choice callback uses a stable token plus the selected MAL id.
        buttons = [
            [InlineKeyboardButton(
                str(item.get("title") or item.get("title_english") or "Unknown")[:45],
                callback_data=f"ncf:choose:{token}:{item.get('mal_id')}",
            )]
            for item in anime_results if item.get("mal_id")
        ]
        await status.edit_text(
            "📺 <b>Anime ရွေးချယ်ပါ</b>\nရှာဖွေမှု: " + escape(anime_query),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )
    except Exception as exc:
        logger.exception("AI Card Finder anime search failed")
        await status.edit_text("❌ ရှာမရပါ။ " + str(exc)[:250])


async def _show_candidate(query, pending: dict, index: int):
    candidates = pending.get("candidates") or []
    if not candidates:
        await query.edit_message_text("❌ Character အသစ် မတွေ့ပါ။")
        return
    index = max(0, min(index, len(candidates) - 1))
    candidate = candidates[index]
    text = _candidate_text(candidate, index, len(candidates))
    keyboard = _candidate_keyboard(
        pending["token"], index, len(candidates), bool(candidate.get("duplicate"))
    )
    image_url = candidate.get("image_url")
    if image_url:
        try:
            async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
                async with session.get(image_url) as response:
                    if response.status == 200:
                        data = await response.read()
                        if data and len(data) <= 8 * 1024 * 1024:
                            await query.message.reply_photo(
                                photo=io.BytesIO(data), caption=text,
                                parse_mode=ParseMode.HTML, reply_markup=keyboard,
                            )
                            await query.message.delete()
                            return
        except Exception:
            logger.exception("Could not download Jikan character image")
    await _edit_result_message(query, text, keyboard)


async def card_finder_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    if not _owner_private(update):
        await query.answer("Owner သာ အသုံးပြုနိုင်ပါသည်။", show_alert=True)
        return
    await query.answer()
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "choose" and len(parts) == 4:
        token, anime_id = parts[2], parts[3]
        pending = pending_col.find_one({"token": token, "owner_id": OWNER_ID})
        if not pending or pending.get("kind") != "anime_choices":
            await query.edit_message_text("⌛ ရှာဖွေမှု သက်တမ်းကုန်သွားပါပြီ။ ပြန်ရှာပါ။")
            return
        try:
            async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
                anime_list = pending.get("anime_choices") or []
                chosen = next((x for x in anime_list if str(x.get("mal_id")) == anime_id), None)
                if not chosen:
                    await query.edit_message_text("❌ Anime ရွေးချယ်မှု မမှန်ပါ။")
                    return
                anime_title = chosen.get("title") or "Unknown"
                await query.edit_message_text("🔎 " + escape(anime_title) + " ထဲက Character များ ရှာနေပါတယ်...")
                raw = await _jikan_get(session, f"/anime/{anime_id}/characters")
            candidates = []
            for item in raw:
                character = item.get("character") or {}
                name = character.get("name")
                image_url = _image_url(character)
                if not name or not image_url:
                    continue
                candidates.append({
                    "name": str(name)[:180],
                    "anime": anime_title,
                    "role": str(item.get("role") or "Unknown")[:40],
                    "image_url": image_url,
                    "mal_id": character.get("mal_id"),
                })
                if len(candidates) >= MAX_CANDIDATES:
                    break
            for candidate in candidates:
                candidate["duplicate"] = _duplicate(candidate["name"], anime_title)
            candidates = [x for x in candidates if not x["duplicate"]]
            if not candidates:
                await query.edit_message_text(
                    "ℹ️ ပုံပါ Character အသစ် မတွေ့ပါ။ ရှာတွေ့ထားတာတွေက Database ထဲမှာ ရှိပြီးသားဖြစ်နိုင်ပါတယ်။"
                )
                return
            new_token = uuid.uuid4().hex[:12]
            staged = {
                "token": new_token, "owner_id": OWNER_ID, "kind": "candidates",
                "anime": anime_title, "candidates": candidates,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            pending_col.insert_one(staged)
            await query.edit_message_text(
                f"✅ <b>{escape(anime_title)}</b> မှ Character အသစ် {len(candidates)} ယောက် တွေ့ပါတယ်။",
                parse_mode=ParseMode.HTML,
            )
            await query.message.reply_text("ပထမဆုံး Character ကို စစ်ဆေးပါ။")
            # Re-use the callback message as the first candidate card.
            await _show_candidate(query, staged, 0)
        except Exception as exc:
            logger.exception("AI Card Finder character search failed")
            try:
                await query.message.reply_text("❌ Character ရှာမရပါ။ " + str(exc)[:250])
            except Exception:
                pass
        return

    if action in ("next", "prev", "skip", "add") and len(parts) == 4:
        token, raw_index = parts[2], parts[3]
        try:
            index = int(raw_index)
        except ValueError:
            await query.edit_message_text("❌ Result index မမှန်ပါ။")
            return
        pending = pending_col.find_one({"token": token, "owner_id": OWNER_ID, "kind": "candidates"})
        if not pending:
            await query.edit_message_text("⌛ ဒီရှာဖွေမှု သက်တမ်းကုန်သွားပါပြီ။")
            return
        candidates = pending.get("candidates") or []
        if index < 0 or index >= len(candidates):
            await query.edit_message_text("❌ Result မတွေ့ပါ။")
            return
        if action in ("next", "prev", "skip"):
            next_index = index + 1 if action in ("next", "skip") else index - 1
            await _show_candidate(query, pending, next_index)
            return

        candidate = candidates[index]
        if _duplicate(candidate["name"], candidate["anime"]):
            await _edit_result_message(query, "⚠️ ဒီ Card က Database ထဲမှာ ရှိပြီးသားပါ။")
            return
        try:
            channel_id = int(CHARA_CHANNEL_ID or 0)
        except (TypeError, ValueError):
            channel_id = 0
        if not channel_id:
            await _edit_result_message(query, "❌ CHARA_CHANNEL_ID မသတ်မှတ်ရသေးပါ။")
            return
        try:
            async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
                async with session.get(candidate["image_url"]) as response:
                    if response.status != 200:
                        raise RuntimeError("Character ပုံကို Download မရပါ။")
                    image_data = await response.read()
            if not image_data or len(image_data) > 8 * 1024 * 1024:
                raise RuntimeError("Character ပုံဖိုင် အရွယ်အစား မမှန်ပါ။")
            card_id = await _next_card_id()
            channel_post = await context.bot.send_photo(
                chat_id=channel_id, photo=io.BytesIO(image_data),
                caption=(
                    "🎴 <b>NEXUS CARD DATABASE</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    f"🆔 <b>ID:</b> <code>{card_id}</code>\n"
                    f"🍀 <b>Name:</b> {escape(candidate['name'])}\n"
                    f"📺 <b>Anime:</b> {escape(candidate['anime'])}\n"
                    f"💎 <b>Rarity:</b> {escape(RARITIES[0] if RARITIES else 'Common')}\n"
                    "🔎 <i>Source: MyAnimeList / Jikan API</i>"
                ),
                parse_mode=ParseMode.HTML,
            )
            photo = channel_post.photo[-1] if channel_post.photo else None
            card_data = {
                "card_id": card_id, "id": card_id,
                "name": candidate["name"], "anime": candidate["anime"],
                "rarity": RARITIES[0] if RARITIES else "Common",
                "img_url": photo.file_id if photo else "",
                "image_url": photo.file_id if photo else "",
                "telegram_file_id": photo.file_id if photo else "",
                "telegram_file_unique_id": photo.file_unique_id if photo else "",
                "channel_message_id": channel_post.message_id,
                "message_id": channel_post.message_id,
                "source": "jikan",
                "source_url": candidate["image_url"],
                "created_at": datetime.now(timezone.utc),
            }
            try:
                cards_col.insert_one(card_data)
            except Exception:
                try:
                    await context.bot.delete_message(chat_id=channel_id, message_id=channel_post.message_id)
                except Exception:
                    logger.exception("Card Finder could not roll back channel post")
                raise
            candidates[index]["added"] = True
            pending_col.update_one({"token": token}, {"$set": {"candidates": candidates}})
            await _edit_result_message(
                query,
                (
                    "✅ <b>CARD ADDED SUCCESSFULLY</b>\n\n"
                    f"🆔 ID: <code>{card_id}</code>\n"
                    f"👤 Name: <b>{escape(candidate['name'])}</b>\n"
                    f"📺 Anime: {escape(candidate['anime'])}\n"
                    f"💎 Rarity: {escape(card_data['rarity'])}\n\n"
                    "📢 Channel နဲ့ Database ထဲ ထည့်ပြီးပါပြီ။"
                ),
                keyboard=None,
            )
        except Exception:
            logger.exception("AI Card Finder could not add card")
            await query.message.reply_text("❌ Card ထည့်မရပါ။ Channel permission နဲ့ VPS log ကို စစ်ပါ။")
        return

    if action == "close" and len(parts) == 3:
        token = parts[2]
        pending_col.delete_one({"token": token, "owner_id": OWNER_ID})
        try:
            await _edit_result_message(query, "✖ Card Finder ရှာဖွေမှု ပိတ်လိုက်ပါပြီ။")
        except Exception:
            await query.edit_message_text("✖ Card Finder ရှာဖွေမှု ပိတ်လိုက်ပါပြီ။", reply_markup=None)


def get_ai_card_finder_handlers():
    return [
        CommandHandler("findcards", findcards_command),
        CallbackQueryHandler(card_finder_callback, pattern=r"^ncf:"),
    ]
