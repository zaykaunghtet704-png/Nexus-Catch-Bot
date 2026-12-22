"""
modules/inline_search.py - Inline Query & Search Functionality
"""
from html import escape
import re
from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup,
                      InlineQueryResultPhoto, InlineQueryResultCachedVideo)
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, InlineQueryHandler, CallbackQueryHandler, ContextTypes
from database import cards_col, inventory_col, users_col, chats_col


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/search Command"""
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔎 SEARCH CHARACTERS", switch_inline_query_current_chat="")]
    ])
    await update.message.reply_text(
        "⚪️ <b>TO SEARCH CHARACTER CLICK ON BUTTON BELOW</b>",
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML
    )


async def inline_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Global character search and private user's own collection browser."""
    inline = update.inline_query
    query = inline.query.strip()
    is_collection = query.lower() == "collection" or query.lower().startswith("collection ")

    # Telegram inline mode returns at most 50 results per page. Use offset
    # pagination so the full database remains searchable as it grows.
    try:
        offset = max(0, int(inline.offset or "0"))
    except (TypeError, ValueError):
        offset = 0
    page_size = 50

    if is_collection:
        # Always use the Telegram sender's ID; never trust a user ID from query text.
        owner_id = inline.from_user.id
        search_term = query[len("collection"):].strip()
        owned_cards = list(inventory_col.find({"user_id": owner_id}))
        if search_term:
            needle = search_term.casefold()
            owned_cards = [
                card for card in owned_cards
                if needle in str(card.get("name", "")).casefold()
                or needle in str(card.get("anime", "")).casefold()
                or needle in str(card.get("card_id") or card.get("id") or "").casefold()
            ]
        owned_cards.sort(key=lambda card: str(card.get("created_at") or ""), reverse=True)
        has_more = len(owned_cards) > offset + page_size
        cards = owned_cards[offset:offset + page_size]
    else:
        if query:
            # Search character name, anime name, and both supported card ID fields.
            pattern = re.escape(query)
            search_filter = {"$or": [
                {"name": {"$regex": pattern, "$options": "i"}},
                {"anime": {"$regex": pattern, "$options": "i"}},
                {"card_id": {"$regex": pattern, "$options": "i"}},
                {"id": {"$regex": pattern, "$options": "i"}},
            ]}
        else:
            search_filter = {}
        all_cards = list(cards_col.find(search_filter).sort("created_at", -1))
        has_more = len(all_cards) > offset + page_size
        cards = all_cards[offset:offset + page_size]

    results = []
    for index, card in enumerate(cards):
        cid = str(card.get("card_id") or card.get("id") or card.get("_id") or "unknown")
        name = escape(str(card.get("name", "Unknown")))
        anime = escape(str(card.get("anime", "Unknown")))
        rarity = escape(str(card.get("rarity", "Common")))
        img_url = card.get("img_url") or card.get("image") or "https://via.placeholder.com/300"
        media_type = str(card.get("media_type") or "photo").lower()
        video_file_id = card.get("video_file_id") or (
            card.get("telegram_file_id") if media_type == "video" else None
        )

        if is_collection:
            caption = (
                f"<b>🎴 YOUR CARD COLLECTION</b>\n\n"
                f"<b>{anime}</b>\n"
                f"<b>{cid}: {name}</b>\n"
                f"(✨ <b>RARITY: {rarity}</b>)"
            )
            result_id = f"owned_{index}_{cid}"[:64]
        else:
            caption = (
                f"<b>OwO! Check out this character!</b>\n\n"
                f"<b>{anime}</b>\n"
                f"<b>{cid}: {name}</b>\n"
                f"(✨ <b>RARITY: {rarity}</b>)"
            )
            result_id = f"search_{index}_{cid}"[:64]

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🏠 GROUP CATCH", callback_data=f"search_gc_{cid}"),
                InlineKeyboardButton("🌍 GLOBAL CATCH", callback_data=f"search_glob_{cid}")
            ]
        ])

        if media_type == "video" and video_file_id:
            # Cached Telegram video file IDs are required for inline video results.
            results.append(
                InlineQueryResultCachedVideo(
                    id=result_id,
                    video_file_id=video_file_id,
                    title=f"{name} — {anime}",
                    description=f"Card ID: {cid} | Rarity: {rarity}",
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                )
            )
        else:
            results.append(
                InlineQueryResultPhoto(
                    id=result_id,
                    photo_url=img_url,
                    thumbnail_url=img_url,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard
                )
            )

    next_offset = str(offset + page_size) if has_more else ""
    await inline.answer(
        results,
        cache_time=1,
        is_personal=is_collection,
        next_offset=next_offset,
    )


async def search_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Inline Messages Callback Handler"""
    query = update.callback_query
    await query.answer()

    data = query.data
    chat_instance = query.chat_instance

    # Chat ID နှင့် Chat Instance တို့ကို Database တွင် ချိတ်ဆက်သိမ်းဆည်းခြင်း
    chat_id = update.effective_chat.id if update.effective_chat else None

    if chat_id and chat_instance:
        chats_col.update_one(
            {"chat_id": chat_id},
            {"$set": {"chat_instance": chat_instance}},
            upsert=True
        )
        chats_col.update_one(
            {"chat_instance": chat_instance},
            {"$set": {"chat_id": chat_id}},
            upsert=True
        )
    elif not chat_id and chat_instance:
        chat_doc = chats_col.find_one({"chat_instance": chat_instance})
        if chat_doc:
            chat_id = chat_doc.get("chat_id")

    if data.startswith("search_gc_"):
        cid = data.replace("search_gc_", "")
        card = cards_col.find_one({"$or": [{"card_id": cid}, {"id": cid}]}) or {}
        
        # Group အတွင်း ဖမ်းဆီးထားသော အရေအတွက်ကို စစ်ဆေးခြင်း
        if chat_id:
            chat_count = inventory_col.count_documents({
                "$and": [
                    {"$or": [{"card_id": cid}, {"id": cid}]},
                    {"$or": [{"chat_id": chat_id}, {"chat_instance": chat_instance}]},
                ]
            })
        elif chat_instance:
            chat_count = inventory_col.count_documents({
                "$or": [{"card_id": cid}, {"id": cid}],
                "chat_instance": chat_instance
            })
        else:
            chat_count = 0

        new_text = (
            f"<b>OwO! Check out this character!</b>\n\n"
            f"<b>{escape(card.get('anime', 'N/A'))}</b>\n"
            f"<b>{cid}: {escape(card.get('name', 'N/A'))}</b>\n"
            f"(✨ <b>RARITY: {card.get('rarity', 'Common')}</b>)\n\n"
            f"🏠 <b>CAUGHT IN THIS CHAT:</b> {chat_count} TIMES"
        )

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🏠 GROUP CATCH", callback_data=f"search_gc_{cid}"),
                InlineKeyboardButton("🌍 GLOBAL CATCH", callback_data=f"search_glob_{cid}")
            ]
        ])

        await query.edit_message_caption(
            caption=new_text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard
        )

    elif data.startswith("search_glob_"):
        cid = data.replace("search_glob_", "")
        card = cards_col.find_one({"$or": [{"card_id": cid}, {"id": cid}]}) or {}
        
        global_count = inventory_col.count_documents({"$or": [{"card_id": cid}, {"id": cid}]})

        # Top 10 Global Catchers စာရင်း
        pipeline = [
            {"$match": {"$or": [{"card_id": cid}, {"id": cid}]}},
            {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": 10}
        ]
        top_catchers_raw = list(inventory_col.aggregate(pipeline))

        top_lines = []
        for item in top_catchers_raw:
            uid = item["_id"]
            cnt = item["count"]
            u_doc = users_col.find_one({"user_id": uid}) or {}
            uname = escape(u_doc.get("first_name", f"User {uid}"))
            top_lines.append(f"⇒ {uname} (<code>{uid}</code>) x{cnt}")

        top_str = "\n".join(top_lines) if top_lines else "မရှိသေးပါ။"

        new_text = (
            f"<b>OwO! Check out this character!</b>\n\n"
            f"<b>{escape(card.get('anime', 'N/A'))}</b>\n"
            f"<b>{cid}: {escape(card.get('name', 'N/A'))}</b>\n"
            f"(✨ <b>RARITY: {card.get('rarity', 'Common')}</b>)\n\n"
            f"💰 <b>VALUE:</b> 280 ~ 500 Coins\n"
            f"🌍 <b>CAUGHT GLOBALLY:</b> {global_count} TIMES\n\n"
            f"🎖️ <b>TOP 10 GLOBAL CATCHERS OF THIS CHARACTER:</b>\n"
            f"{top_str}"
        )

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🏠 GROUP CATCH", callback_data=f"search_gc_{cid}"),
                InlineKeyboardButton("🌍 GLOBAL CATCH", callback_data=f"search_glob_{cid}")
            ]
        ])

        await query.edit_message_caption(
            caption=new_text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard
        )


def get_inline_search_handlers():
    return [
        CommandHandler("search", search_command),
        InlineQueryHandler(inline_query_handler),
        CallbackQueryHandler(search_callback_handler, pattern="^search_")
    ]
