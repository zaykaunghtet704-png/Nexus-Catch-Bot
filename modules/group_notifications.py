"""Post a notice when Nexus is added to a Telegram group."""
import os
from html import escape

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes, ChatMemberHandler

try:
    from config import CHARA_CHANNEL_ID
except (ImportError, AttributeError):
    CHARA_CHANNEL_ID = os.getenv("CHARA_CHANNEL_ID", "0") or "0"


def _channel_id():
    value = str(CHARA_CHANNEL_ID or os.getenv("CHARA_CHANNEL_ID", "0")).strip()
    return int(value) if value.lstrip("-").isdigit() else value


async def bot_group_status_notice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    change = update.my_chat_member
    if not change:
        return
    chat = change.chat
    old_status = change.old_chat_member.status
    new_status = change.new_chat_member.status
    active = {"member", "administrator"}
    if new_status not in active or old_status in active:
        return
    actor = change.from_user
    actor_name = escape(actor.full_name if actor else "Unknown")
    group_name = escape(chat.title or "Telegram Group")
    link = ""
    if chat.username:
        link = "https://t.me/" + chat.username
    else:
        try:
            member = await context.bot.get_chat_member(chat.id, context.bot.id)
            if member.status == "administrator" and getattr(member, "can_invite_users", False):
                invite = await context.bot.create_chat_invite_link(chat.id)
                link = invite.invite_link
        except Exception:
            link = ""
    link_line = f'🔗 <a href="{escape(link, quote=True)}">Open Group</a>' if link else "🔗 Group Link: မရရှိနိုင်ပါ (Private Group)"
    notice = (
        "🤖 <b>NEXUS BOT ADDED TO GROUP</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🏷️ <b>Group:</b> {group_name}\n"
        f"🆔 <b>Group ID:</b> <code>{chat.id}</code>\n"
        f"👤 <b>Added By:</b> {actor_name}\n"
        f"{link_line}\n"
        "✅ <b>Status:</b> Active"
    )
    try:
        await context.bot.send_message(
            chat_id=_channel_id(),
            text=notice,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Could not send group-added notice to configured card channel")


def get_group_notification_handlers():
    return [ChatMemberHandler(bot_group_status_notice, ChatMemberHandler.MY_CHAT_MEMBER)]
