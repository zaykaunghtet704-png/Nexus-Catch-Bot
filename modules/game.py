"""Nexus Catch group card spawning and verified catching."""
import random
import re
import asyncio
import io

import aiohttp
from PIL import Image, ImageOps
from datetime import datetime, timezone
from html import escape
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, CopyTextButton, InputFile
from telegram.constants import ParseMode
from telegram.ext import ContextTypes, CommandHandler, MessageHandler, CallbackQueryHandler, filters

from database import atomic, cards_col, inventory_col, users_col, chats_col, db
from modules.force_join import check_must_join, ADMIN_IDS

try:
    from config import OWNER_ID
except ImportError:
    OWNER_ID = 0

SPAWNED_CARDS = {}
weekly_catches_col = db["weekly_catches"]
group_stats_col = db["group_stats"]
card_drops_col = db["card_drops"]
DEFAULT_SPAWN_THRESHOLD = 100

# Rare, Epic, Legendary နှင့် Mythic ကို ပုံမှန်ဖမ်းယူနိုင်သည်။
# ထို့ထက်မြင့်သော Tier များကို Human Check ဖြင့် Auto-catch ကာကွယ်သည်။
HIGH_RARITIES = {
    "Ancient", "Divine", "Immortal", "Cosmic", "Primordial",
    "Omnipotent", "Transcendent", "Celestial", "Eternal",
    "Ultimate", "Supreme", "Premium Edition",
}

def _rarity_key(value):
    """Rarity label မှ emoji များဖယ်ပြီး အမည်ကို တစ်ပုံစံတည်း ပြောင်းသည်။"""
    return "".join(ch for ch in str(value or "").casefold() if ch.isalnum() or ch.isspace()).strip()

def _image_dhash(image_bytes):
    """Create a 64-bit perceptual hash that tolerates Telegram photo compression."""
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = ImageOps.exif_transpose(source).convert("L").resize((9, 8))
        pixels = list(image.getdata())
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | int(pixels[y * 9 + x] > pixels[y * 9 + x + 1])
    return f"{bits:016x}"


def _hash_distance(left, right):
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except (TypeError, ValueError):
        return 64


async def _photo_bytes(bot, file_or_url):
    """Download a Telegram file_id or a public image URL."""
    source = str(file_or_url or "").strip()
    if not source:
        return None
    try:
        if source.startswith(("http://", "https://")):
            timeout = aiohttp.ClientTimeout(total=18)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(source) as response:
                    if response.status != 200:
                        return None
                    data = await response.read()
        else:
            telegram_file = await bot.get_file(source)
            data = bytes(await telegram_file.download_as_bytearray())
        return data if data else None
    except Exception:
        return None


async def _match_card_by_image(bot, photo, card_documents):
    """Match a replied Telegram photo against every card image in the database."""
    target_bytes = await _photo_bytes(bot, photo.file_id)
    if not target_bytes:
        return None
    try:
        target_hash = _image_dhash(target_bytes)
    except Exception:
        return None

    semaphore = asyncio.Semaphore(8)

    async def check_card(card):
        saved_hash = card.get("image_dhash")
        if not saved_hash:
            image_source = (
                card.get("img_url") or card.get("image")
                or card.get("telegram_file_id") or card.get("file_id")
            )
            if not image_source:
                return None
            async with semaphore:
                image_bytes = await _photo_bytes(bot, image_source)
            if not image_bytes:
                return None
            try:
                saved_hash = _image_dhash(image_bytes)
                cards_col.update_one(
                    {"_id": card.get("_id")},
                    {"$set": {"image_dhash": saved_hash}},
                )
            except Exception:
                return None
        distance = _hash_distance(target_hash, saved_hash)
        return (distance, card) if distance <= 10 else None

    results = await asyncio.gather(
        *(check_card(card) for card in card_documents),
        return_exceptions=True,
    )
    matches = [
        result for result in results
        if isinstance(result, tuple) and result[0] <= 10
    ]
    if not matches:
        return None
    matches.sort(key=lambda item: item[0])
    if len(matches) > 1 and matches[1][0] - matches[0][0] <= 1:
        return None
    return matches[0][1]


def _utcnow():
    return datetime.now(timezone.utc)

def _parse_time(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None

async def set_spawn_threshold(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, user = update.effective_chat, update.effective_user
    if not chat or chat.type == "private":
        await update.effective_message.reply_text("❌ ဤ Command ကို Group ထဲတွင်သာ အသုံးပြုနိုင်ပါသည်။")
        return
    if user.id != OWNER_ID:
        try:
            member = await chat.get_member(user.id)
        except Exception:
            await update.effective_message.reply_text("❌ Admin ခွင့်ပြုချက် စစ်ဆေးမရပါ။")
            return
        if member.status not in ("creator", "administrator"):
            await update.effective_message.reply_text("❌ Group Admin များသာ အသုံးပြုနိုင်ပါသည်။")
            return
    if not context.args:
        await update.effective_message.reply_text("အသုံးပြုပုံ: /setspawn [number]")
        return
    try:
        threshold = int(context.args[0])
        if not 1 <= threshold <= 100000:
            raise ValueError
    except ValueError:
        await update.effective_message.reply_text("❌ 1 မှ 100000 အတွင်း ဂဏန်းထည့်ပါ။")
        return
    chats_col.update_one(
        {"chat_id": chat.id},
        {"$set": {"spawn_threshold": threshold, "chat_title": chat.title or "Group"}},
        upsert=True,
    )
    await update.effective_message.reply_text(f"✅ စာ {threshold} စောင်ပြည့်တိုင်း Card Drop ဖြစ်ပါမည်။")


async def message_counter(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    message = update.effective_message
    sender = update.effective_user
    # Count member messages of every supported type (text, photo/caption,
    # sticker, GIF, video, voice, audio, document), but never bot messages.
    if not chat or chat.type not in ("group", "supergroup") or not message:
        return
    if sender and sender.is_bot:
        return
    chat_id = chat.id
    spawned_card = None
    try:
        with atomic():
            chat_doc = chats_col.find_one_for_update({"chat_id": chat_id})
            if not chat_doc:
                chats_col.update_one(
                    {"chat_id": chat_id},
                    {"$setOnInsert": {
                        "chat_id": chat_id, "chat_title": chat.title or "Group Chat",
                        "spawn_threshold": DEFAULT_SPAWN_THRESHOLD, "message_count": 0,
                        "active_card": None,
                    }},
                    upsert=True,
                )
                chat_doc = chats_col.find_one_for_update({"chat_id": chat_id})
                if not chat_doc:
                    return
            if chat_doc.get("active_card"):
                active_at = _parse_time(chat_doc.get("spawned_at"))
                # မဖမ်းရသေးသော Card ကို 15 မိနစ်အကြာတွင် အလိုအလျောက်ရှင်းပြီး
                # Group Drop စနစ် အမြဲမပိတ်နေစေရန် ပြုလုပ်သည်။
                if active_at and (_utcnow() - active_at).total_seconds() < 900:
                    return
                chats_col.update_one(
                    {"_id": chat_doc["_id"]},
                    {"$set": {"active_card": None, "spawned_at": None, "message_count": 0, "active_drop_message_id": None}},
                )
                chat_doc["active_card"] = None
                chat_doc["spawned_at"] = None
                chat_doc["message_count"] = 0
            # Owner DM မှ သတ်မှတ်ထားသော Global Threshold ကို Group အားလုံးတွင် အသုံးပြုသည်။
            global_spawn_settings = db["spawn_settings"].find_one({"key": "global"}) or {}
            threshold = max(1, int(global_spawn_settings.get("message_threshold", DEFAULT_SPAWN_THRESHOLD) or DEFAULT_SPAWN_THRESHOLD))
            count = int(chat_doc.get("message_count", 0) or 0) + 1
            if count < threshold:
                chats_col.update_one(
                    {"_id": chat_doc["_id"]},
                    {"$set": {"message_count": count, "chat_title": chat.title or "Group"}},
                )
                return
            all_cards = list(cards_col.find())
            if not all_cards:
                chats_col.update_one({"_id": chat_doc["_id"]}, {"$set": {"message_count": 0}})
                return
            try:
                from modules.spawn_settings import choose_weighted_card
                spawned_card = choose_weighted_card(all_cards)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Weighted card selection failed")
                chats_col.update_one(
                    {"_id": chat_doc["_id"]},
                    {"$set": {"message_count": 0}},
                )
                return
            if not spawned_card:
                import logging
                logging.getLogger(__name__).error(
                    "No card matches enabled drop rates in chat %s; check card rarity labels and /droprates",
                    chat_id,
                )
                chats_col.update_one(
                    {"_id": chat_doc["_id"]},
                    {"$set": {"message_count": 0}},
                )
                return
            spawn_time = _utcnow().isoformat()
            chats_col.update_one(
                {"_id": chat_doc["_id"]},
                {"$set": {
                    "message_count": 0, "chat_title": chat.title or "Group",
                    "active_card": spawned_card, "spawned_at": spawn_time,
                }},
            )
            SPAWNED_CARDS[chat_id] = spawned_card
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Group message counter failed for %s", chat_id)
        return

    if not spawned_card:
        return
    rarity = str(spawned_card.get("rarity", "Common"))
    styles = {
        "Common": "🍃", "Uncommon": "🌿", "Rare": "💠", "Epic": "✨",
        "Legendary": "🏆", "Mythic": "🔥", "Divine": "⚜️",
        "Celestial": "🌌", "Eternal": "♾️", "Ultimate": "⚡",
        "Supreme": "👑", "Transcendent": "🌠", "Premium Edition": "💎",
    }
    emoji = styles.get(rarity, "🎴")
    caption = (
        "✦ <b>NEXUS DROP</b> ✦\n"
        f"<b>Anime:</b> {escape(str(spawned_card.get('anime', 'Unknown')))}\n"
        f"<b>Rarity:</b> {escape(rarity)}\n\n"
        "<b>WHO WILL CLAIM?</b>\n"
        "<code>/maybe Character Name</code>"
    )
    try:
        media_type = str(spawned_card.get("media_type") or "photo").lower()
        video_file_id = spawned_card.get("video_file_id")
        image_url = spawned_card.get("img_url") or spawned_card.get("image")
        if media_type == "video" and video_file_id:
            sent_message = await context.bot.send_video(
                chat_id=chat_id, video=video_file_id,
                caption=caption, parse_mode=ParseMode.HTML,
            )
        elif image_url:
            sent_message = await context.bot.send_photo(
                chat_id=chat_id, photo=image_url,
                caption=caption, parse_mode=ParseMode.HTML,
            )
        else:
            sent_message = await context.bot.send_message(
                chat_id=chat_id, text=caption, parse_mode=ParseMode.HTML,
            )
        chats_col.update_one(
            {"chat_id": chat_id},
            {"$set": {"active_drop_message_id": sent_message.message_id}},
        )
        card_drops_col.update_one(
            {"chat_id": chat_id, "message_id": sent_message.message_id},
            {"$set": {
                "chat_id": chat_id, "message_id": sent_message.message_id,
                "card_id": str(spawned_card.get("card_id") or spawned_card.get("id") or ""),
                "telegram_file_id": (
                    sent_message.photo[-1].file_id if sent_message.photo
                    else (sent_message.video.file_id if sent_message.video else "")
                ),
                "telegram_file_unique_id": (
                    sent_message.photo[-1].file_unique_id if sent_message.photo
                    else (sent_message.video.file_unique_id if sent_message.video else "")
                ),
                "media_type": media_type,
                "video_file_id": video_file_id or "",
                "card": spawned_card,
            }},
            upsert=True,
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Could not announce spawned card in %s", chat_id)
        # Telegram သို့ ပုံ/စာပို့မရပါက active_card ကို ရှင်းပေးပြီး
        # နောက်တစ်ကြိမ် Drop ကို ဆက်လက်လုပ်ဆောင်နိုင်စေသည်။
        try:
            chats_col.update_one(
                {"chat_id": chat_id},
                {"$set": {"active_card": None, "spawned_at": None, "message_count": 0}},
            )
            SPAWNED_CARDS.pop(chat_id, None)
        except Exception:
            logging.getLogger(__name__).exception("Could not clear failed drop state for %s", chat_id)


async def set_portal_image(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Save the owner's replied Magic Portal image for the /maybe reveal."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user:
        return
    if user.id != OWNER_ID:
        await message.reply_text("❌ Owner သာ Magic Portal ပုံ သတ်မှတ်နိုင်ပါသည်။")
        return
    if chat.type != "private":
        await message.reply_text("❌ Nexus Bot Private Chat ထဲမှာ ပုံကို Reply လုပ်ပြီး /setportal ရိုက်ပါ။")
        return
    replied = message.reply_to_message
    if not replied:
        await message.reply_text("အသုံးပြုပုံ: Magic Portal ပုံကို Bot ထံပို့ပါ။ ထို့နောက် ပုံကို Reply လုပ်ပြီး /setportal ရိုက်ပါ။")
        return
    animation = replied.animation
    gif_document = (
        replied.document
        if replied.document and str(replied.document.mime_type or "").lower() == "image/gif"
        else None
    )
    photo = replied.photo[-1] if replied.photo else None
    try:
        if animation or gif_document:
            animation_file_id = (animation or gif_document).file_id
            db["bot_settings"].update_one(
                {"key": "magic_portal_image"},
                {"$set": {
                    "key": "magic_portal_image",
                    "animation_file_id": animation_file_id,
                }, "$unset": {"file_id": ""}},
                upsert=True,
            )
            await message.reply_text("✅ Magic Portal GIF အရှင်ကို သိမ်းပြီးပါပြီ။ /maybe နဲ့ဖမ်းတဲ့အခါ Animation အဖြစ်ပြပါမယ်။")
        elif photo or (replied.document and str(replied.document.mime_type or "").startswith("image/")):
            file_id = photo.file_id if photo else replied.document.file_id
            db["bot_settings"].update_one(
                {"key": "magic_portal_image"},
                {"$set": {"key": "magic_portal_image", "file_id": file_id},
                 "$unset": {"animation_file_id": ""}},
                upsert=True,
            )
            await message.reply_text("✅ ပုံသိမ်းပြီးပါပြီ။ အရှင် Animation လိုပါက GIF ဖိုင်ကို Reply လုပ်ပြီး /setportal ပို့ပါ။")
        else:
            await message.reply_text("❌ GIF ဖိုင် သို့မဟုတ် ပုံကို Reply လုပ်ပြီး /setportal ရိုက်ပါ။")
            return
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Could not save Magic Portal image")
        await message.reply_text("❌ ပုံသိမ်းရာမှာ Error ဖြစ်နေပါတယ်။ Log ကို စစ်ဆေးပါ။")


async def card_name_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Identify the card image this command replies to, with copy and one-tap catch buttons."""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup") or not message:
        return

    replied = message.reply_to_message
    if not replied:
        return
    # ပထမဦးစွာ Drop message မှ သိမ်းထားသော Card ကိုရှာပါ။
    try:
        drop = card_drops_col.find_one({"chat_id": chat.id, "message_id": replied.message_id})
    except Exception:
        drop = None

    card = (drop or {}).get("card") or {}
    # Drop history မရှိသေးသော အဟောင်းပုံများအတွက် Telegram photo file ID /
    # file_unique_id ကို Card database ထဲက မှတ်တမ်းများနှင့် တိုက်စစ်ပါ။
    if not card:
        photo = replied.photo[-1] if replied.photo else None
        if not photo and replied.document and str(replied.document.mime_type or "").startswith("image/"):
            photo = replied.document
        if photo:
            photo_file_id = str(getattr(photo, "file_id", "") or "")
            photo_unique_id = str(getattr(photo, "file_unique_id", "") or "")
            try:
                for saved_card in cards_col.find():
                    saved_ids = {
                        str(saved_card.get("telegram_file_id") or ""),
                        str(saved_card.get("file_id") or ""),
                        str(saved_card.get("img_url") or ""),
                        str(saved_card.get("image") or ""),
                    }
                    saved_unique_ids = {
                        str(saved_card.get("telegram_file_unique_id") or ""),
                        str(saved_card.get("file_unique_id") or ""),
                    }
                    if (photo_file_id and photo_file_id in saved_ids) or (
                        photo_unique_id and photo_unique_id in saved_unique_ids
                    ):
                        card = saved_card
                        break
                if not card:
                    card = await _match_card_by_image(
                        context.bot, photo, list(cards_col.find())
                    )
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Could not match replied photo against card database")

    if not card:
        # /w ကို Nexus Card မဟုတ်သော ပုံများတွင် အသုံးပြုပါက တိတ်တဆိတ် ကျော်ပါ။
        return

    drop = drop or {}
    name = str(card.get("name") or "").strip()
    card_id = str(drop.get("card_id") or card.get("card_id") or card.get("id") or "").strip()
    if not name:
        return

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📋 Copy Name", copy_text=CopyTextButton(text=name)),
            InlineKeyboardButton("🎯 Copy /maybe", copy_text=CopyTextButton(text=f"/maybe {name}")),
        ],
        [InlineKeyboardButton("⚡ ဖမ်းမယ်", callback_data=f"ncatch:{card_id}")],
    ])
    name_message = await message.reply_text(
        f"🎴 <b>NEXUS CARD NAME</b>\n\n"
        f"<code>{escape(name)}</code>\n\n"
        f"ဖမ်းရန်: <code>/maybe {escape(name)}</code>",
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )
    # ဖမ်းယူပြီးချိန်တွင် /w command နှင့် ၎င်း၏အဖြေကို အလိုအလျောက်ဖျက်နိုင်ရန်
    # Drop message record နှင့် ဆက်စပ် ID များကို သိမ်းထားသည်။
    try:
        card_drops_col.update_one(
            {"chat_id": chat.id, "message_id": replied.message_id},
            {"$setOnInsert": {
                "chat_id": chat.id,
                "message_id": replied.message_id,
                "card_id": card_id,
                "card": card,
            }, "$addToSet": {
                "name_message_ids": name_message.message_id,
                "name_command_message_ids": message.message_id,
            }},
            upsert=True,
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Could not track /w messages for cleanup")


async def catch_button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Run the normal catch flow for the user who pressed the one-tap button."""
    query = update.callback_query
    if not query:
        return
    await query.answer()
    chat = query.message.chat if query.message else None
    if not chat or chat.type not in ("group", "supergroup"):
        return
    data = str(query.data or "")
    if not data.startswith("ncatch:"):
        return
    requested_id = data.split(":", 1)[1]
    try:
        chat_doc = chats_col.find_one({"chat_id": chat.id}) or {}
        active_card = chat_doc.get("active_card") or SPAWNED_CARDS.get(chat.id)
    except Exception:
        active_card = SPAWNED_CARDS.get(chat.id)
    active_id = str((active_card or {}).get("card_id") or (active_card or {}).get("id") or "")
    if not active_card or not requested_id or requested_id != active_id:
        await context.bot.send_message(chat_id=chat.id, text="❌ ဒီ Card ကို ဖမ်းယူလို့ မရတော့ပါ။ Card အသစ် Drop ဖြစ်နေပါက အဲဒီပုံကို Reply လုပ်ပြီး /w ပြန်ရိုက်ပါ။")
        return
    # Callback buttons bypass the /maybe message middleware, so enforce the
    # same Force Join rule before allowing a one-tap catch.
    if update.effective_user and update.effective_user.id not in ADMIN_IDS:
        if not await check_must_join(update, context):
            return
    await catch_command(update, context, forced_name=str(active_card.get("name") or ""))


async def _send_catch_message(update, context, text, **kwargs):
    """Send catch feedback without replying to a /w message that gets deleted."""
    if update.callback_query:
        await context.bot.send_message(
            chat_id=update.effective_chat.id, text=text, **kwargs
        )
    else:
        await update.effective_message.reply_text(text, **kwargs)


async def _animate_successful_catch(bot, chat_id) -> None:
    """Show only 🎐, shaking left and right for a few seconds."""
    frames = [
        "\u2003🎐",
        "🎐\u2003",
        "\u2003🎐",
        "🎐\u2003",
        "\u2003🎐",
        "🎐\u2003",
        "\u2003🎐",
        "🎐\u2003",
    ]
    animation = None
    try:
        animation = await bot.send_message(chat_id=chat_id, text=frames[0])
        for frame in frames[1:]:
            await asyncio.sleep(0.20)
            await animation.edit_text(frame)
        await asyncio.sleep(0.1)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Nexus catch emoji animation playback failed")
    finally:
        if animation is not None:
            try:
                await animation.delete()
            except Exception:
                import logging
                logging.getLogger(__name__).warning("Could not delete Nexus catch emoji message", exc_info=True)


async def catch_command(update: Update, context: ContextTypes.DEFAULT_TYPE, forced_name: str | None = None) -> None:
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if not chat or not user or not message:
        return
    if not context.args and not forced_name:
        await message.reply_text("❌ အသုံးပြုပုံ: /maybe [Character Name] [Verification Answer]")
        return

    # Last numeric argument is a human verification answer for high-rarity cards.
    answer = None
    name_parts = forced_name.split() if forced_name else list(context.args)
    if len(name_parts) >= 2 and name_parts[-1].isdigit():
        answer = int(name_parts.pop())
    guess_name = " ".join(name_parts).strip().casefold()
    actual_card = None
    drop_message_id = None
    error_message = None
    catch_bonus = 0
    challenge_question = None
    now = _utcnow()

    try:
        week_info = now.isocalendar()
        week_key = f"{week_info.year}-W{week_info.week:02d}"
        with atomic():
            chat_doc = chats_col.find_one_for_update({"chat_id": chat.id})
            actual_card = (chat_doc or {}).get("active_card") or SPAWNED_CARDS.get(chat.id)
            if not actual_card:
                error_message = "❌ ဖမ်းယူရန် Card မရှိသေးပါ။"
            elif guess_name != str(actual_card.get("name", "")).strip().casefold():
                error_message = "❌ Character အမည် မှားနေပါသည်။"
            else:
                rarity = str(actual_card.get("rarity", "Common"))
                protected_rarity = _rarity_key(rarity) in {_rarity_key(x) for x in HIGH_RARITIES}
                spawned_at = _parse_time((chat_doc or {}).get("spawned_at"))
                min_wait = 5 if protected_rarity else 2
                if spawned_at and (now - spawned_at).total_seconds() < min_wait:
                    remaining = max(1, int(min_wait - (now - spawned_at).total_seconds()))
                    error_message = f"⏳ Card ကို သေချာကြည့်ပြီး {remaining} စက္ကန့်နောက်မှ ပြန်ဖမ်းပါ။"

                if not error_message and protected_rarity:
                    account = users_col.find_one({"user_id": user.id}) or {}
                    pending = account.get("catch_verification") or {}
                    valid_pending = (
                        pending.get("chat_id") == chat.id
                        and str(pending.get("card_name", "")).casefold() == guess_name
                        and pending.get("expires_at", 0) >= int(now.timestamp())
                    )
                    if not valid_pending:
                        a, b = random.randint(2, 9), random.randint(2, 9)
                        challenge_question = (a, b)
                        users_col.update_one(
                            {"user_id": user.id},
                            {"$set": {"catch_verification": {
                                "chat_id": chat.id, "card_name": guess_name,
                                "answer": a + b, "expires_at": int(now.timestamp()) + 90,
                            }}},
                            upsert=True,
                        )
                        error_message = f"🛡️ <b>HUMAN CHECK</b>\nAuto-catch ကာကွယ်ရန် <b>{a} + {b} = ?</b> ကို ဖြေပါ။\nပြီးလျှင် <code>/maybe {escape(str(actual_card.get('name', '')))} [အဖြေ]</code> ရိုက်ပါ။"
                    elif answer is None:
                        error_message = "🛡️ အတည်ပြုရန် သင်္ချာမေးခွန်းအဖြေကို Command နောက်ဆုံးတွင် ထည့်ပါ။"
                    elif answer != int(pending.get("answer", -1)):
                        error_message = "❌ အဖြေမှားနေပါသည်။ /maybe ဖြင့် ပြန်စမ်းပါ။"
                    else:
                        users_col.update_one({"user_id": user.id}, {"$unset": {"catch_verification": ""}})

                if not error_message:
                    # Persist the card in inventory BEFORE clearing the active drop.
                    # Both operations remain inside atomic(), so a failed insert leaves
                    # the active card available for another attempt.
                    card_id = actual_card.get("card_id") or actual_card.get("id")
                    inventory_col.insert_one({
                        "user_id": user.id, "card_id": card_id, "name": actual_card.get("name"),
                        "anime": actual_card.get("anime"), "rarity": actual_card.get("rarity"),
                        "edition": actual_card.get("edition", "Normal"),
                        "img_url": actual_card.get("img_url") or actual_card.get("image"),
                        "media_type": str(actual_card.get("media_type") or "photo").lower(),
                        "video_file_id": actual_card.get("video_file_id") or "",
                        "chat_id": chat.id if chat.type != "private" else None,
                        "obtained_at": now.isoformat(), "source": "catch",
                    })
                    if chat_doc:
                        drop_message_id = chat_doc.get("active_drop_message_id")
                        chats_col.update_one(
                            {"_id": chat_doc["_id"]},
                            {"$set": {
                                "active_card": None,
                                "active_drop_message_id": None,
                                "last_caught_by": user.id,
                                "last_caught_at": now.isoformat(),
                            }},
                        )
                    account = users_col.find_one({"user_id": user.id}) or {}
                    wallet_field = "coins" if "coins" in account else "balance"
                    booster_until = _parse_time(account.get("booster_until"))
                    booster_uses = int(account.get("booster_uses", 0) or 0)
                    if booster_until and booster_until > now and booster_uses > 0:
                        catch_bonus = 50
                    increments = {wallet_field: 100 + catch_bonus, "xp": 10}
                    if catch_bonus:
                        increments["booster_uses"] = -1
                    users_col.update_one(
                        {"user_id": user.id},
                        {"$inc": increments, "$set": {
                            "first_name": user.first_name or "Collector",
                            "username": user.username or "",
                        }},
                        upsert=True,
                    )
                    weekly_catches_col.insert_one({
                        "user_id": user.id, "chat_id": chat.id if chat.type != "private" else None,
                        "week": week_key, "caught_at": now.isoformat(),
                    })
                    if chat.type != "private":
                        group_stats_col.update_one(
                            {"chat_id": chat.id, "week": week_key},
                            {"$set": {"title": chat.title or "Group"}, "$inc": {"weekly_catches": 1}},
                            upsert=True,
                        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Card catch transaction failed")
        await _send_catch_message(update, context, "❌ Catch သိမ်းဆည်းရာတွင် Error ဖြစ်နေပါသည်။ Database အပြောင်းအလဲ မပြီးမြောက်ပါ။")
        return

    if error_message:
        await _send_catch_message(update, context, error_message, parse_mode=ParseMode.HTML)
        return
    SPAWNED_CARDS.pop(chat.id, None)
    if drop_message_id:
        # ဖမ်းမိသော Drop ပုံ/video၊ /w နာမည်ဖော်စာနှင့် /w command များကို ဖျက်ပါ။
        drop_record = card_drops_col.find_one(
            {"chat_id": chat.id, "message_id": int(drop_message_id)}
        ) or {}
        cleanup_ids = [drop_message_id]
        cleanup_ids.extend(drop_record.get("name_message_ids") or [])
        cleanup_ids.extend(drop_record.get("name_command_message_ids") or [])
        for cleanup_id in dict.fromkeys(cleanup_ids):
            try:
                await context.bot.delete_message(
                    chat_id=chat.id, message_id=int(cleanup_id)
                )
            except Exception:
                import logging
                logging.getLogger(__name__).warning(
                    "Could not delete caught-card message %s in chat %s",
                    cleanup_id, chat.id, exc_info=True,
                )
    await _animate_successful_catch(context.bot, chat.id)
    rarity = str(actual_card.get("rarity", "Common"))
    card_id_text = escape(str(actual_card.get("card_id") or actual_card.get("id") or "Unknown"))
    rarity_icons = {
        "Common": "🍃", "Uncommon": "🌿", "Rare": "💠", "Epic": "✨",
        "Legendary": "🏆", "Mythic": "🔥", "Divine": "⚜️",
        "Celestial": "🌌", "Eternal": "♾️", "Ultimate": "⚡",
        "Supreme": "👑", "Transcendent": "🌠", "Premium Edition": "💎",
    }
    rarity_icon = rarity_icons.get(rarity, "🎴")
    anime = escape(str(actual_card.get("anime", "Unknown")))
    await _send_catch_message(
        update, context,
        "╭━━━ ✦ <b>NEXUS</b> ✦ ━━━╮\n"
        "      🎉 <b>CARD CAPTURED</b>\n"
        "╰━━━━━━━━━━━━━━━━━━╯\n\n"
        f"🌸 <b>{escape(str(actual_card.get('name', 'Unknown')))}</b>\n"
        f"🆔 <b>Card ID:</b> <code>{card_id_text}</code>\n"
        f"📺 <i>{anime}</i>\n"
        f"{rarity_icon} <b>{escape(rarity.upper())}</b>\n"
        f"👤 <b>Collector:</b> <a href=\"tg://user?id={user.id}\">{escape(user.first_name or 'Collector')}</a>\n\n"
        "╭───── ✧ REWARDS ✧ ─────╮\n"
        f"   🪙 <b>+{100 + catch_bonus} Coins</b>\n"
        "   ⚡ <b>+10 XP</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━━━╯",
        parse_mode=ParseMode.HTML,
    )


async def collection_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    count = inventory_col.count_documents({"user_id": update.effective_user.id})
    await update.effective_message.reply_text(f"🎴 သင့်တွင် Card {count} ကတ် ရှိပါသည်။")

async def leaderboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        rows = list(inventory_col.aggregate([
            {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}}, {"$limit": 10},
        ]))
    except Exception:
        rows = []
    body = "\n".join(f"{i}. <code>{r['_id']}</code> — {r['count']} Cards" for i, r in enumerate(rows, 1))
    await update.effective_message.reply_text("🏆 <b>TOP 10 CARD COLLECTORS</b>\n" + (body or "မရှိသေးပါ။"), parse_mode=ParseMode.HTML)

async def dot_w_alias(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.text:
        return
    # Strip invisible formatting characters/spaces some Telegram clients may add.
    command_text = message.text.replace("\u200b", "").replace("\ufeff", "").strip()
    if re.fullmatch(r"(?i)\.w(?:@\w+)?", command_text):
        await card_name_command(update, context)


def get_game_handlers():
    return [
        CommandHandler(["maybe", "roll"], catch_command, block=False),
        CommandHandler("setportal", set_portal_image, block=False),
        CommandHandler("w", card_name_command, block=False),
        CallbackQueryHandler(catch_button_callback, pattern=r"^ncatch:", block=False),
        CommandHandler("collection", collection_command, block=False),
        CommandHandler("leaderboard", leaderboard_command, block=False),
        MessageHandler(filters.ChatType.GROUPS & (~filters.COMMAND) & (~filters.StatusUpdate.ALL), message_counter, block=False),
    ]
