import os
import re
import sqlite3
from datetime import datetime, timezone
from urllib.parse import urlparse

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, CommandHandler, ApplicationHandlerStop
from database import atomic, db

force_joins_col = db["force_joins"]
DB_FILE = "bot_database.db"


def clean_value(value):
    value = str(value or "").strip()
    if len(value) >= 2 and value.startswith("[") and value.endswith("]"):
        value = value[1:-1].strip()
    return value


def valid_url(value):
    value = clean_value(value)
    parsed = urlparse(value)
    return value if parsed.scheme in ("https", "http") and parsed.netloc else None


def init_db():
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS force_joins (
                chat_id TEXT PRIMARY KEY,
                title TEXT,
                link TEXT
            )
        """)
        conn.commit()
        cursor.execute("SELECT chat_id, title, link FROM force_joins")
        legacy_rows = cursor.fetchall()
        conn.close()
        if legacy_rows:
            with atomic():
                for chat_id, title, link in legacy_rows:
                    chat_id = clean_value(chat_id)
                    force_joins_col.update_one(
                        {"chat_id": str(chat_id)},
                        {"$set": {
                            "chat_id": str(chat_id),
                            "title": clean_value(title),
                            "link": clean_value(link)
                        }},
                        upsert=True
                    )
        print("✅ Force Join settings are available in PostgreSQL.")
    except Exception as exc:
        print(f"❌ Force Join initialization error: {exc}")


init_db()

env_admins = os.getenv("ADMIN_IDS", "")
ADMIN_IDS = [int(x.strip()) for x in env_admins.split(",") if x.strip().isdigit()]
env_owner = os.getenv("OWNER_ID", "")
if env_owner.strip().isdigit():
    ADMIN_IDS.append(int(env_owner.strip()))

HARDCODED_OWNER_ID = 7974865879
if HARDCODED_OWNER_ID not in ADMIN_IDS:
    ADMIN_IDS.append(HARDCODED_OWNER_ID)


async def check_must_join(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    try:
        rows = list(force_joins_col.find({}))
    except Exception as exc:
        print(f"❌ Force Join database check failed: {type(exc).__name__}: {exc}")
        if message:
            await message.reply_text(
                "⚠️ Force Join စစ်ဆေးမှု ယာယီမအောင်မြင်ပါ။ ခဏနေ ပြန်ကြိုးစားပါ။"
            )
        return False

    if not rows:
        return True

    user_id = update.effective_user.id
    bot = context.bot
    buttons = []

    for item in rows:
        chat_id = clean_value(item.get("chat_id"))
        title = clean_value(item.get("title")) or "Join Channel"
        link = valid_url(item.get("link"))

        if not chat_id or not link:
            print(f"❌ Invalid Force Join setting: {chat_id!r} | {title!r}")
            if message:
                await message.reply_text(
                    "⚠️ Force Join လင့်ခ် သတ်မှတ်ချက် မှားယွင်းနေပါသည်။ "
                    "Owner/Admin ကို /addjoin ပြန်သတ်မှတ်ခိုင်းပါ။"
                )
            return False

        try:
            target = int(chat_id) if chat_id.startswith("-") or chat_id.isdigit() else chat_id
            member = await bot.get_chat_member(target, user_id)
            if member.status in ("banned", "kicked"):
                if message:
                    await message.reply_text(
                        "❌ သင်သည် လိုအပ်သော Channel မှ Ban ခံထားရသဖြင့် Bot သုံးခွင့်မရှိပါ။"
                    )
                return False

            is_member = (
                member.status in ("creator", "administrator", "member")
                or (member.status == "restricted" and bool(getattr(member, "is_member", False)))
            )
            if not is_member:
                buttons.append([InlineKeyboardButton(title, url=link)])
        except Exception as exc:
            print(f"❌ Membership check failed for {chat_id!r}: {type(exc).__name__}: {exc}")
            buttons.append([InlineKeyboardButton(title, url=link)])

    if buttons:
        bot_username = (await bot.get_me()).username
        buttons.append([
            InlineKeyboardButton(
                "✅ Join ပြီးပါပြီ (ပြန်လည်စစ်ဆေးမည်)",
                url=f"https://t.me/{bot_username}?start=start"
            )
        ])
        if message:
            await message.reply_text(
                "⚠️ Bot အသုံးပြုရန် အောက်ပါ Group/Channel များအားလုံးကို Join ပေးပါ။",
                reply_markup=InlineKeyboardMarkup(buttons)
            )
        return False

    return True


async def add_must_join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("❌ Owner/Admin များသာ အသုံးပြုနိုင်ပါသည်။")
        return

    try:
        parts = [clean_value(x) for x in " ".join(context.args).split("|")]
        if len(parts) < 3:
            raise ValueError("Missing fields")

        chat_id, title, link = parts[0], parts[1], valid_url(parts[2])
        if not chat_id or not title or not link:
            raise ValueError("Invalid fields")

        with atomic():
            force_joins_col.update_one(
                {"chat_id": str(chat_id)},
                {"$set": {
                    "chat_id": str(chat_id),
                    "title": title,
                    "link": link,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )

        await update.effective_message.reply_text(
            "✅ Must Join သိမ်းဆည်းပြီးပါပြီ။\n\n"
            f"Chat ID: {chat_id}\nTitle: {title}\nLink: {link}"
        )
    except Exception as exc:
        print(f"❌ /addjoin failed: {type(exc).__name__}: {exc}")
        await update.effective_message.reply_text(
            "⚠️ Format မှားနေပါသည်။\n\n"
            "/addjoin @Username | Channel Name | https://t.me/Username"
        )


async def force_join_middleware(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.effective_message:
        return

    message_text = (update.effective_message.text or "").strip()

    # Force Join applies ONLY when the user runs Nexus /maybe.
    # All other commands (/harem, /collection, /profile, /start, etc.)
    # and ordinary group messages must pass through without a membership prompt.
    command_match = re.match(r"^/([a-z0-9_]+)(?:@\\w+)?(?:\\s|$)", message_text, re.IGNORECASE)
    if not command_match or command_match.group(1).lower() != "maybe":
        return

    if update.effective_user.id in ADMIN_IDS:
        return

    try:
        joined = await check_must_join(update, context)
    except Exception as exc:
        print(f"❌ Force Join middleware error: {type(exc).__name__}: {exc}")
        await update.effective_message.reply_text(
            "⚠️ Force Join စစ်ဆေးမှု မအောင်မြင်ပါ။ ခဏနေ ပြန်ကြိုးစားပါ။"
        )
        joined = False

    if not joined:
        raise ApplicationHandlerStop()


def get_force_join_handlers():
    return [CommandHandler("addjoin", add_must_join)]
