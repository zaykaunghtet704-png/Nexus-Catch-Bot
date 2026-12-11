"""Owner-only AI card recognition for Nexus Catch Bot."""
import asyncio
import base64
import io
import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from html import escape

import aiohttp
from PIL import Image, ImageOps
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    ContextTypes, MessageHandler, CallbackQueryHandler, filters,
)

from database import db, cards_col, atomic, lock_query
from config import OWNER_ID, CHARA_CHANNEL_ID, RARITIES

logger = logging.getLogger(__name__)
pending_col = db["ai_card_pending"]
sequence_col = db["ai_card_sequences"]
MODEL = os.getenv("OPENROUTER_VISION_MODEL", "nvidia/nemotron-3.5-super-vl:free")
API_URL = "https://openrouter.ai/api/v1/chat/completions"
MAX_MEDIA_BYTES = 18 * 1024 * 1024


def _safe(value, default="Unknown"):
    value = str(value or default).strip()
    return value[:180] if value else default


def _photo_jpeg(image_bytes):
    with Image.open(io.BytesIO(image_bytes)) as source:
        source.seek(0)
        image = ImageOps.exif_transpose(source).convert("RGB")
        image.thumbnail((1280, 1280))
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=88, optimize=True)
        return output.getvalue()


def _gif_frames(data):
    frames = []
    with Image.open(io.BytesIO(data)) as source:
        total = max(1, getattr(source, "n_frames", 1))
        indexes = sorted(set([0, total // 2, total - 1]))
        for index in indexes:
            source.seek(index)
            frame = ImageOps.exif_transpose(source.copy()).convert("RGB")
            frame.thumbnail((960, 960))
            output = io.BytesIO()
            frame.save(output, format="JPEG", quality=82)
            frames.append(output.getvalue())
    return frames[:3]


async def _video_frames(data):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("VPS မှာ ffmpeg မရှိသေးပါ။")
    with tempfile.TemporaryDirectory(prefix="nexus_ai_") as folder:
        source = os.path.join(folder, "input.mp4")
        pattern = os.path.join(folder, "frame_%02d.jpg")
        with open(source, "wb") as handle:
            handle.write(data)
        process = await asyncio.create_subprocess_exec(
            ffmpeg, "-hide_banner", "-loglevel", "error", "-i", source,
            "-vf", "fps=1,scale=960:-1", "-frames:v", "3", "-q:v", "4",
            pattern, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await process.communicate()
        if process.returncode != 0:
            raise RuntimeError("Video frame များထုတ်ယူမရပါ။")
        frames = []
        for name in sorted(os.listdir(folder)):
            if name.startswith("frame_") and name.endswith(".jpg"):
                with open(os.path.join(folder, name), "rb") as handle:
                    frames.append(handle.read())
        if not frames:
            raise RuntimeError("Video ထဲမှ ပုံမရပါ။")
        return frames


async def _download_media(message, bot):
    media_type = None
    file_id = None
    if message.photo:
        media_type, file_id = "photo", message.photo[-1].file_id
    elif message.animation:
        media_type, file_id = "animation", message.animation.file_id
    elif message.video:
        media_type, file_id = "video", message.video.file_id
    elif message.document and (
        (message.document.mime_type or "").startswith("image/")
        or (message.document.mime_type or "").startswith("video/")
    ):
        media_type = "video" if (message.document.mime_type or "").startswith("video/") else "image"
        file_id = message.document.file_id
    if not file_id:
        raise ValueError("ပုံ၊ GIF သို့မဟုတ် Video ဖိုင်ကို ပို့ပေးပါ။")
    tg_file = await bot.get_file(file_id)
    data = bytes(await tg_file.download_as_bytearray())
    if not data or len(data) > MAX_MEDIA_BYTES:
        raise ValueError("ဖိုင်အရွယ်အစား 18 MB ထက် မကျော်ရပါ။")
    if media_type == "animation" or (message.document and "gif" in (message.document.mime_type or "")):
        frames = _gif_frames(data)
    elif media_type == "video":
        frames = await _video_frames(data)
    else:
        frames = [_photo_jpeg(data)]
    return frames, media_type


async def _recognize(frames, api_key):
    parts = [{
        "type": "text",
        "text": (
            "Identify the fictional anime/manga character shown in these image frames. "
            "Return ONLY valid JSON with keys character_name, anime_name, rarity, "
            "confidence, alternatives, notes. Make your best closest guess even if uncertain; "
            "do not return Unknown unless no meaningful visual clue exists. "
            "confidence must be an integer 0-100 describing your own identification confidence, "
            "not a verified probability. rarity must be one of: " + ", ".join(RARITIES) + ". "
            "Choose a conservative rarity guess. alternatives should be a short array of "
            "possible character names. notes should briefly state uncertainty if any. "
            "Do not infer that a character is an adult from appearance alone."
        ),
    }]
    for frame in frames:
        encoded = base64.b64encode(frame).decode("ascii")
        parts.append({
            "type": "image_url",
            "image_url": {"url": "data:image/jpeg;base64," + encoded},
        })

    # Try an independent vision provider before falling back to OpenRouter's
    # free router. The NVIDIA free endpoint can temporarily fail its safety service.
    models = []
    for candidate in (
        "meta/muse-ember-1.1:free",
        MODEL,
        "google/gemma-4-26b-a4b-it:free",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "google/gemma-4-31b-it:free",
        "openrouter/free",
    ):
        if candidate and candidate not in models:
            models.append(candidate)

    timeout = aiohttp.ClientTimeout(total=90)
    errors = []
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for model in models:
            payload = {
                "model": model,
                "temperature": 0.2,
                "max_tokens": 700,
                "messages": [{"role": "user", "content": parts}],
            }
            # Muse Ember always uses reasoning tokens; reserve enough output
            # budget for reasoning plus the final structured card JSON.
            if model == "meta/muse-ember-1.1:free":
                payload["max_tokens"] = 2500
                payload["reasoning"] = {"effort": "minimal"}
                payload["response_format"] = {"type": "json_object"}
            try:
                async with session.post(
                    API_URL,
                    headers={
                        "Authorization": "Bearer " + api_key,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                ) as response:
                    body = await response.text()
                    if response.status != 200:
                        # Do not log credentials; only provider response details.
                        logger.warning(
                            "OpenRouter model %s returned HTTP %s: %s",
                            model, response.status, body[:700],
                        )
                        errors.append("%s: HTTP %s" % (model, response.status))
                        continue
                    result = json.loads(body)
                    raw = result["choices"][0]["message"]["content"]
                    if isinstance(raw, list):
                        raw = "\n".join(
                            str(x.get("text", "")) for x in raw if isinstance(x, dict)
                        )
                    raw = str(raw).strip()
                    match = re.search(r"\{.*\}", raw, re.S)
                    if not match:
                        errors.append("%s: invalid JSON response" % model)
                        # Log only a short response excerpt for diagnosis; never log
                        # request headers, API keys, or image data.
                        logger.warning(
                            "OpenRouter model %s returned non-JSON text: %r",
                            model, raw[:350],
                        )
                        continue
                    try:
                        data = json.loads(match.group(0))
                    except json.JSONDecodeError:
                        errors.append("%s: malformed JSON response" % model)
                        continue
                    confidence = max(0, min(100, int(data.get("confidence", 0))))
                    rarity_input = _safe(data.get("rarity"), "Common")
                    rarity_map = {
                        re.sub(r"[^a-z0-9]", "", str(x).casefold()): str(x)
                        for x in RARITIES
                    }
                    rarity = rarity_map.get(
                        re.sub(r"[^a-z0-9]", "", rarity_input.casefold()), "Common"
                    )
                    return {
                        "name": _safe(data.get("character_name")),
                        "anime": _safe(data.get("anime_name")),
                        "rarity": rarity,
                        "confidence": confidence,
                        "alternatives": (
                            data.get("alternatives", [])[:3]
                            if isinstance(data.get("alternatives"), list) else []
                        ),
                        "notes": _safe(data.get("notes"), ""),
                        "_model": result.get("model") or model,
                    }
            except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError) as exc:
                logger.warning("OpenRouter model %s failed: %s", model, str(exc)[:300])
                errors.append("%s: %s" % (model, type(exc).__name__))

    raise RuntimeError(
        "Vision Model များအားလုံး ယာယီမရနိုင်ပါ။ " + "; ".join(errors[:3])
    )

async def _next_card_id():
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


async def _owner_only_private(update):
    user = update.effective_user
    chat = update.effective_chat
    return bool(user and chat and user.id == OWNER_ID and chat.type == "private")


async def ai_media_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if not message or not await _owner_only_private(update):
        return
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        await message.reply_text("❌ OPENROUTER_API_KEY မတွေ့ပါ။ VPS .env ကို စစ်ပါ။")
        return
    status = await message.reply_text("🔎 ပုံကို AI နဲ့ စစ်ဆေးနေပါတယ်။ ခဏစောင့်ပါ...")
    try:
        frames, media_type = await _download_media(message, context.bot)
        result = await _recognize(frames, api_key)
        token = uuid.uuid4().hex[:16]
        pending_col.insert_one({
            "token": token, "owner_id": OWNER_ID,
            "file_id": (
                message.photo[-1].file_id if message.photo else
                message.animation.file_id if message.animation else
                message.video.file_id if message.video else
                message.document.file_id if message.document else ""
            ),
            "media_type": media_type,
            "preview_jpeg": base64.b64encode(frames[0]).decode("ascii"),
            "result": result,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        alternatives = result["alternatives"]
        alt_text = ("\n🔍 အခြားဖြစ်နိုင်ခြေ: " + ", ".join(map(str, alternatives))) if alternatives else ""
        notes = ("\n📝 မှတ်ချက်: " + result["notes"]) if result["notes"] else ""
        text = (
            "✨ <b>NEXUS AI CARD RECOGNITION</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Character:</b> {result['name']}\n"
            f"📺 <b>Anime:</b> {escape(result['anime'])}\n"
            f"💎 <b>Rarity:</b> {result['rarity']}\n"
            f"🎯 <b>Confidence:</b> {result['confidence']}%"
            f"{alt_text}{notes}\n\n"
            "⚠️ Confidence သည် AI ၏ ခန့်မှန်းချက်သာ ဖြစ်ပါသည်။ "
            "အချက်အလက်မှန်ကန်ကြောင်း စစ်ပြီးမှ Add Card နှိပ်ပါ။"
        )
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ Add Card", callback_data="nexus_ai_add:" + token),
            InlineKeyboardButton("✖ Cancel", callback_data="nexus_ai_cancel:" + token),
        ]])
        await status.delete()
        await message.reply_photo(
            photo=io.BytesIO(frames[0]), caption=text,
            parse_mode=ParseMode.HTML, reply_markup=keyboard,
        )
    except Exception as exc:
        logger.exception("Nexus AI card recognition failed")
        await status.edit_text("❌ AI စစ်ဆေးမရပါ။ " + str(exc)[:350])


async def ai_card_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    if not await _owner_only_private(update):
        await query.answer("Owner သာ အသုံးပြုနိုင်ပါသည်။", show_alert=True)
        return
    await query.answer()
    action, token = query.data.split(":", 1)
    pending = pending_col.find_one({"token": token, "owner_id": OWNER_ID})
    if not pending:
        await query.edit_message_caption(caption="⌛ ဒီ AI Result သက်တမ်းကုန်သွားပါပြီ။ ပုံကို ပြန်ပို့ပါ။")
        return
    if action == "nexus_ai_cancel":
        pending_col.delete_one({"token": token})
        await query.edit_message_caption(caption="✖ AI Card ထည့်ခြင်းကို ပယ်ဖျက်ပြီးပါပြီ။")
        return
    result = pending["result"]
    channel_id = int(CHARA_CHANNEL_ID)
    if not channel_id:
        await query.edit_message_caption(caption="❌ CHARA_CHANNEL_ID မသတ်မှတ်ရသေးပါ။")
        return
    try:
        card_id = await _next_card_id()
        preview = base64.b64decode(pending["preview_jpeg"])
        channel_post = await context.bot.send_photo(
            chat_id=channel_id, photo=io.BytesIO(preview),
            caption=(
                "🎴 <b>NEXUS CARD DATABASE</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🆔 <b>ID:</b> <code>{card_id}</code>\n"
                f"🍀 <b>Name:</b> {escape(result['name'])}\n"
                f"📺 <b>Anime:</b> {result['anime']}\n"
                f"💎 <b>Rarity:</b> {escape(result['rarity'])}"
            ),
            parse_mode=ParseMode.HTML,
        )
        photo_id = channel_post.photo[-1].file_id if channel_post.photo else ""
        card_data = {
            "card_id": card_id, "id": card_id,
            "name": result["name"], "anime": result["anime"],
            "rarity": result["rarity"],
            "img_url": photo_id, "image_url": photo_id,
            "telegram_file_id": photo_id,
            "telegram_file_unique_id": channel_post.photo[-1].file_unique_id if channel_post.photo else "",
            "channel_message_id": channel_post.message_id,
            "message_id": channel_post.message_id,
            "ai_recognition": {
                "model": result.get("_model", MODEL), "confidence": result["confidence"],
                "alternatives": result["alternatives"],
            },
            "created_at": datetime.now(timezone.utc),
        }
        try:
            cards_col.insert_one(card_data)
        except Exception:
            try:
                await context.bot.delete_message(chat_id=channel_id, message_id=channel_post.message_id)
            except Exception:
                logger.exception("Could not roll back AI card channel post")
            raise
        pending_col.delete_one({"token": token})
        await query.edit_message_caption(
            caption=(
                "✅ <b>CARD ADDED SUCCESSFULLY</b>\n\n"
                f"🆔 ID: <code>{card_id}</code>\n"
                f"👤 Name: <b>{escape(result['name'])}</b>\n"
                f"📺 Anime: {escape(result['anime'])}\n"
                f"💎 Rarity: {escape(result['rarity'])}\n"
                f"🎯 AI Confidence: {result['confidence']}%\n\n"
                "📢 Character Channel နဲ့ Database ထဲ ထည့်ပြီးပါပြီ။"
            ),
            parse_mode=ParseMode.HTML, reply_markup=None,
        )
    except Exception:
        logger.exception("AI recognized card could not be added")
        await query.edit_message_caption(
            caption="❌ Card ထည့်မရပါ။ Channel permission, Channel ID နဲ့ Database ကို စစ်ပါ။ VPS log ကိုလည်း စစ်ဆေးပါ။"
        )


def get_ai_card_handlers():
    media_filter = (
        filters.PHOTO | filters.ANIMATION | filters.VIDEO
        | filters.Document.IMAGE | filters.Document.MimeType("video/mp4")
    )
    return [
        MessageHandler(filters.ChatType.PRIVATE & media_filter, ai_media_handler),
        CallbackQueryHandler(ai_card_callback, pattern=r"^nexus_ai_(?:add|cancel):"),
    ]
