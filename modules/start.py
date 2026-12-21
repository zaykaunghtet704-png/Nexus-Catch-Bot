"""
Nexus Start and interactive Help Center.
"""
from datetime import datetime, timezone
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes, CommandHandler, CallbackQueryHandler

from database import chats_col, users_col


HELP_CATEGORIES = {
    "basic": {
        "title": "🚀 အခြေခံအသုံးပြုမှု",
        "commands": ["start", "help", "profile", "balance"],
    },
    "cards": {
        "title": "🎴 Card ဖမ်းခြင်းနှင့် Collection",
        "commands": ["maybe", "w", "harem", "search", "check", "fav", "haremstyle", "exchange", "findowner"],
    },
    "economy": {
        "title": "🪙 Coins၊ Gems နှင့် ဆုလာဘ်",
        "commands": ["daily", "weekly", "streak", "gift", "giftcoin", "giftgem", "giftcard", "promo", "redeem", "quest"],
    },
    "shop": {
        "title": "🛍️ Shop၊ Market နှင့် Gacha",
        "commands": ["shop", "economy", "limitedshop", "buyitem", "cosmetics", "equipframe", "decorate", "market", "auction", "gacha", "coindraw", "gemdraw", "chest", "booster"],
    },
    "rank": {
        "title": "🏆 Ranking နှင့် Event",
        "commands": ["top", "ctop", "ranking", "weeklyranking", "topgroups", "event", "eventtop", "missions"],
    },
    "admin": {
        "title": "🛡️ Admin နှင့် Owner",
        "commands": ["adminhelp", "ownerhelp", "addjoin", "setdrop", "droprates", "createpromo", "dropcard"],
    },
}

HELP_DETAILS = {
    "start": ("Bot ကို စတင်အသုံးပြုရန်။", "/start", "Bot မိတ်ဆက်စာနှင့် Help/Shop ခလုတ်များကို ပြပေးသည်။"),
    "help": ("Nexus Bot ရဲ့ အသုံးပြုနည်းအားလုံးကို ကြည့်ရန်။", "/help", "အုပ်စုလိုက် Command များကို ရွေးပြီး တစ်ခုချင်းစီရဲ့ ရှင်းလင်းချက်ကို ဖတ်နိုင်သည်။"),
    "profile": ("မိမိ သို့မဟုတ် Reply လုပ်ထားသူရဲ့ Profile ကို ကြည့်ရန်။", "/profile\n/profile (သူ့စာကို Reply လုပ်ပြီး)", "Coins၊ Gems၊ XP၊ Level၊ Collection အရေအတွက်နဲ့ Ranking ကို ပြပေးသည်။"),
    "balance": ("လက်ကျန် Coins နဲ့ Gems ကို ကြည့်ရန်။", "/balance", "မိမိ Wallet လက်ကျန်ကို ပြပေးသည်။"),
    "maybe": ("Group ထဲမှာ လက်ရှိ Drop ဖြစ်နေတဲ့ Card ကို ဖမ်းရန်။", "/maybe Character Name", "Card ပုံမှာပါတဲ့ Character အမည်ကို မှန်ကန်စွာ ရိုက်ထည့်ပါ။ အချို့ Rarity မြင့် Card များတွင် Human Check ဖြေရနိုင်သည်။"),
    "w": ("Reply လုပ်ထားသော Card ပုံ၏ အမည်ကို ရှာရန်။", "Card ပုံကို Reply လုပ်ပြီး /w", "Nexus Bot ရဲ့ Drop ပုံ သို့မဟုတ် Database ထဲက Card ပုံကို စစ်ပြီး အမည်ဖော်ပေးရန် ရည်ရွယ်ထားသည်။"),
    "harem": ("မိမိစုဆောင်းထားသော Card များကို ကြည့်ရန်။", "/harem", "ကိုယ်ပိုင် Card Collection ကို စာမျက်နှာလိုက် ကြည့်နိုင်သည်။"),
    "search": ("Character/Card ကို ရှာဖွေရန်။", "/search Character Name", "ရရှိနိုင်သော Card စာရင်းထဲမှ အမည်ဖြင့် ရှာဖွေပါ။"),
    "check": ("Card ID ဖြင့် Card အချက်အလက်စစ်ရန်။", "/check CARD_ID", "Card အမည်၊ Anime၊ Rarity နဲ့ ဖမ်းယူထားမှုဆိုင်ရာ အချက်အလက်ကို ပြပေးသည်။"),
    "fav": ("အကြိုက်ဆုံး Card ကို ရွေးရန်။", "/fav CARD_ID", "ရွေးထားသော Card ကို Profile ရဲ့ Favorite Showcase မှာ ပြသနိုင်သည်။"),
    "haremstyle": ("Harem ပြသပုံစံကို ပြောင်းရန်။", "/haremstyle compact", "ရနိုင်သော Display Style ကို သတ်မှတ်ရန်။"),
    "exchange": ("ထပ်နေသော Card ကို လဲလှယ်ရန်။", "/exchange CARD_ID", "Duplicate Card Exchange စနစ်ကို အသုံးပြုရန်။ လဲလှယ်မှုတန်ဖိုးကို Bot က ပြသသည့်အတိုင်း လိုက်နာပါ။"),
    "findowner": ("Card တစ်ခုရဲ့ ပိုင်ရှင်ကို ရှာရန်။", "/findowner CARD_ID", "သတ်မှတ်ထားသော Card ID ကို လက်ရှိပိုင်ဆိုင်ထားသူကို ရှာပေးသည်။"),
    "daily": ("နေ့စဉ်ဆုလာဘ် ရယူရန်။", "/daily", "နေ့စဉ်အသုံးပြုသူဆုလာဘ်ကို ရယူနိုင်သည်။"),
    "weekly": ("အပတ်စဉ်ဆုလာဘ် ရယူရန်။", "/weekly", "Weekly Reward ကို ရယူရန်။ ရနိုင်သည့်အချိန်ကို Bot က စစ်ဆေးပေးသည်။"),
    "streak": ("နေ့စဉ်ဝင်ရောက်မှု Streak ကို ကြည့်ရန်။", "/streak", "Daily Streak အခြေအနေကို ပြပေးသည်။"),
    "gift": ("Gift ပေးနည်းကို ကြည့်ရန်။", "/gift", "Coins၊ Gems နဲ့ Card လက်ဆောင်ပေးသည့် Command များကို လမ်းညွှန်ပေးသည်။"),
    "giftcoin": ("အခြားသူကို Coins လက်ဆောင်ပေးရန်။", "လက်ခံမည့်သူ၏စာကို Reply လုပ်ပြီး /giftcoin AMOUNT", "Reply လုပ်ထားသော အသုံးပြုသူထံ Coins ပို့ပေးသည်။"),
    "giftgem": ("အခြားသူကို Gems လက်ဆောင်ပေးရန်။", "လက်ခံမည့်သူ၏စာကို Reply လုပ်ပြီး /giftgem AMOUNT", "Reply လုပ်ထားသော အသုံးပြုသူထံ Gems ပို့ပေးသည်။"),
    "giftcard": ("Card လက်ဆောင်ပေးရန်။", "လက်ခံမည့်သူ၏စာကို Reply လုပ်ပြီး /giftcard CARD_ID", "သတ်မှတ်ထားသော Card ကို လက်ဆောင်ပေးရန်။"),
    "promo": ("Promo Code အသုံးပြုရန်။", "/promo CODE", "ရရှိထားသော Promo Code ကို ထည့်သွင်းပြီး ဆုလာဘ်ရယူရန်။"),
    "redeem": ("Gift Code ထုတ်ယူရန်။", "/redeem CODE", "ရရှိထားသော Redeem Code ကို အသုံးပြုရန်။"),
    "quest": ("Daily Quest အခြေအနေနှင့် ဆုလာဘ်ကြည့်ရန်။", "/quest", "နေ့စဉ် Quest တိုးတက်မှုနှင့် ရယူနိုင်သော Reward ကို ကြည့်ရန်။"),
    "shop": ("ပုံမှန် Shop ကို ဖွင့်ရန်။", "/shop", "ရရှိနိုင်သော Item များကို ကြည့်ရှုပြီး ဝယ်ယူရန်။"),
    "economy": ("Economy Menu ကို ကြည့်ရန်။", "/economy", "Mission၊ Event နှင့် Economy ဆိုင်ရာ Menu များကို ကြည့်ရန်။"),
    "limitedshop": ("အချိန်ကန့်သတ်ထားသော Shop ကို ကြည့်ရန်။", "/limitedshop", "Limited-Time Item၊ ဈေးနှုန်းနှင့် Stock ကို ကြည့်ရန်။"),
    "buyitem": ("Limited Shop မှ Item ဝယ်ရန်။", "/buyitem ITEM_ID coins\nသို့မဟုတ် /buyitem ITEM_ID gems", "သတ်မှတ်ထားသော Currency ဖြင့် Item ဝယ်ယူရန်။"),
    "cosmetics": ("ကိုယ်ပိုင် Decoration Inventory ကို ကြည့်ရန်။", "/cosmetics", "ပိုင်ဆိုင်ထားသော Frame/Decoration များကို ပြပေးသည်။"),
    "equipframe": ("Profile Frame တပ်ရန်။", "/equipframe ITEM_ID", "Inventory ထဲရှိ Frame ကို Profile တွင် အသုံးပြုရန်။"),
    "decorate": ("ကိုယ်ပိုင် Card ကို Decoration တပ်ရန်။", "/decorate CARD_ID ITEM_ID", "ကိုယ်ပိုင် Inventory ထဲက Card တစ်ခုတွင် Decoration တပ်ရန်။"),
    "market": ("Card အရောင်းအဝယ် Market ကို ကြည့်ရန်။", "/market", "ရောင်းချရန်တင်ထားသော Card များကို ရှာဖွေကြည့်ရန်။ Filter များကို Market Menu ထဲတွင် စစ်ဆေးပါ။"),
    "auction": ("Card Auction စနစ်ကို အသုံးပြုရန်။", "/auction", "လေလံတင်ထားသော Card များကို ကြည့်ရန်နှင့် လေလံဆိုင်ရာ လုပ်ဆောင်ချက်များ အသုံးပြုရန်။"),
    "gacha": ("Gacha Draw အကြောင်း ကြည့်ရန်။", "/gacha", "Coin Draw နဲ့ Gem Draw အကြောင်း၊ Draw စည်းမျဉ်းများကို ကြည့်ရန်။"),
    "coindraw": ("Coins သုံးပြီး Card Draw လုပ်ရန်။", "/coindraw", "Draw တစ်ကြိမ်လျှင် 2,000 Coins အသုံးပြုသည်။"),
    "gemdraw": ("Gems သုံးပြီး Card Draw လုပ်ရန်။", "/gemdraw", "Draw တစ်ကြိမ်လျှင် 20 Gems အသုံးပြုသည်။"),
    "chest": ("Card Chest ဖွင့်ရန်။", "/chest", "ရရှိထားသော သို့မဟုတ် ဝယ်ယူနိုင်သော Chest ကို ဖွင့်ရန်။"),
    "booster": ("Lucky Booster ကြည့်ရန်/ဝယ်ရန်။", "/booster", "Booster အခြေအနေကို ကြည့်ပြီး ရရှိနိုင်ပါက ဝယ်ယူရန်။"),
    "top": ("ထိပ်တန်း Card Collector များကို ကြည့်ရန်။", "/top", "Collector Ranking ကို ကြည့်ရန်။"),
    "ctop": ("ထိပ်တန်း Character စာရင်းကို ကြည့်ရန်။", "/ctop", "Character ဆိုင်ရာ Ranking ကို ကြည့်ရန်။"),
    "ranking": ("Global Ranking ကို ကြည့်ရန်။", "/ranking", "Global အဆင့်သတ်မှတ်ချက်ကို ကြည့်ရန်။"),
    "weeklyranking": ("အပတ်စဉ် Catch Ranking ကို ကြည့်ရန်။", "/weeklyranking", "ဒီအပတ် Card ဖမ်းယူမှုအပေါ် အခြေခံသော Ranking ကို ကြည့်ရန်။"),
    "topgroups": ("ထိပ်တန်း Group များကို ကြည့်ရန်။", "/topgroups", "Nexus အသုံးပြုမှု/လုပ်ဆောင်မှုအလိုက် Group Ranking ကို ကြည့်ရန်။"),
    "event": ("လက်ရှိ Weekly Event ကို ကြည့်ရန်။", "/event", "လက်ရှိ Event အချက်အလက်နှင့် ပါဝင်နိုင်မှုကို ကြည့်ရန်။"),
    "eventtop": ("Event Leaderboard ကို ကြည့်ရန်။", "/eventtop", "Event အတွင်း အဆင့်သတ်မှတ်ချက်ကို ကြည့်ရန်။"),
    "missions": ("Daily Missions ကို ကြည့်ရန်။", "/missions", "နေ့စဉ် Mission များနှင့် တိုးတက်မှုကို ကြည့်ရန်။"),
    "adminhelp": ("Group Admin Command များကို ကြည့်ရန်။", "/adminhelp", "Admin အခွင့်အရေးလိုအပ်သော Command များအတွက် လမ်းညွှန်။"),
    "ownerhelp": ("Bot Owner Command များကို ကြည့်ရန်။", "/ownerhelp", "Bot Owner သာ အသုံးပြုနိုင်သော စီမံခန့်ခွဲမှု Command များအတွက် လမ်းညွှန်။"),
    "addjoin": ("Must-Join Channel/Group ထည့်ရန်။", "/addjoin CHANNEL_OR_GROUP", "Owner သာ Force Join စာရင်းထဲ ထည့်နိုင်သည်။"),
    "setdrop": ("Rarity အလိုက် Drop Rate ပြင်ရန်။", "/setdrop Legendary 5", "Bot Owner သာ အသုံးပြုနိုင်သည်။ Percent ကို 0 မှ 100 အတွင်း သတ်မှတ်ပါ။"),
    "droprates": ("လက်ရှိ Card Drop Rate များကို ကြည့်ရန်။", "/droprates", "Rarity တစ်ခုချင်းစီ၏ သတ်မှတ်ထားသော Rate နှင့် Effective Rate ကို ပြပေးသည်။"),
    "createpromo": ("Coins/Gems သာပေးမည့် Promo Code ဖန်တီးရန်။", "/createpromo CODE COINS GEMS MAX_USERS", "Owner သာဖန်တီးနိုင်သည်။ Card ဆုမပါဝင်ပါ။"),
    "dropcard": ("ရွေးချယ်ထားသော Card ကို သတ်မှတ် Group ထဲ ချပေးရန်။", "/dropcard CARD_ID GROUP_ID", "Promo Code နှင့် သီးခြားစနစ်ဖြစ်သည်။ Group Member များက /maybe ဖြင့် ဖမ်းနိုင်သည်။"),
}

def _home_keyboard():
    rows = []
    for key, item in HELP_CATEGORIES.items():
        rows.append([InlineKeyboardButton(item["title"], callback_data=f"help_cat:{key}")])
    rows.append([InlineKeyboardButton("⬅️ မူလစာမျက်နှာ", callback_data="back_start")])
    return InlineKeyboardMarkup(rows)


def _category_keyboard(category):
    commands = HELP_CATEGORIES[category]["commands"]
    rows = []
    for index in range(0, len(commands), 2):
        pair = commands[index:index + 2]
        rows.append([
            InlineKeyboardButton(f"/{name}", callback_data=f"help_cmd:{name}")
            for name in pair
        ])
    rows.append([InlineKeyboardButton("⬅️ Help Menu", callback_data="help_menu")])
    return InlineKeyboardMarkup(rows)


def _detail_text(command):
    description, usage, effect = HELP_DETAILS.get(
        command,
        ("ဒီ Command အတွက် ရှင်းလင်းချက် မထည့်ရသေးပါ။", f"/{command}", "Command ကို အသုံးပြုရန်။"),
    )
    return (
        f"📘 <b>/{escape(command)} အကြောင်း</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"📝 <b>ဘာလုပ်ပေးလဲ?</b>\n{escape(description)}\n\n"
        f"⌨️ <b>အသုံးပြုပုံ</b>\n<code>{escape(usage)}</code>\n\n"
        f"⚙️ <b>လုပ်ဆောင်ချက်</b>\n{escape(effect)}"
    )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not user:
        return

    users_col.update_one(
        {"user_id": user.id},
        {
            "$set": {"username": user.username or "", "first_name": user.first_name or "User"},
            "$setOnInsert": {
                "balance": 500, "gems": 10, "xp": 0,
                "is_vip": False, "is_gbanned": False,
                "joined_at": datetime.now(timezone.utc),
            },
        },
        upsert=True,
    )
    users_col.update_one(
        {"user_id": user.id, "balance": {"$exists": False}, "coins": {"$exists": False}},
        {"$set": {"balance": 500}},
    )
    users_col.update_one({"user_id": user.id, "gems": {"$exists": False}}, {"$set": {"gems": 10}})
    users_col.update_one({"user_id": user.id, "xp": {"$exists": False}}, {"$set": {"xp": 0}})
    users_col.update_one({"user_id": user.id, "is_vip": {"$exists": False}}, {"$set": {"is_vip": False}})
    users_col.update_one({"user_id": user.id, "is_gbanned": {"$exists": False}}, {"$set": {"is_gbanned": False}})

    if chat and chat.type == "private":
        bot_username = context.bot.username
        keyboard = [
            [InlineKeyboardButton("➕ ADD TO GROUP", url=f"https://t.me/{bot_username}?startgroup=true")],
            [InlineKeyboardButton("📚 HELP CENTER", callback_data="help_menu"),
             InlineKeyboardButton("🛍️ SHOP", callback_data="shop_menu")],
        ]
        text = (
            f"🌸 မင်္ဂလာပါ <b>{escape(user.first_name or 'Collector')}</b>!\n\n"
            "╭━━━━━━━━━━━━━━━━━━╮\n"
            "       🃏 <b>NEXUS CATCH</b>\n"
            "╰━━━━━━━━━━━━━━━━━━╯\n\n"
            "✨ Anime Character ကတ်များကို ဖမ်းယူ၊ စုဆောင်းပြီး\n"
            "🏆 အခြား Collector များနှင့် ယှဉ်ပြိုင်လိုက်ပါ!\n\n"
            "💫 <i>Your collection journey starts here.</i>"
        )
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.HTML)
    else:
        chats_col.update_one(
            {"chat_id": chat.id},
            {"$set": {"chat_title": chat.title or "Group Chat"}},
            upsert=True,
        )
        await update.message.reply_text(
            "╭━━━━━━━━━━━━━━━━━━╮\n   🃏 <b>NEXUS CATCH ACTIVE</b>\n╰━━━━━━━━━━━━━━━━━━╯\n\n"
            "✨ ကတ်များဖမ်းယူရန် အဆင်သင့်ဖြစ်ပါပြီ!\n🎯 <b>/maybe</b> ကို စမ်းသုံးကြည့်ပါ။",
            parse_mode=ParseMode.HTML,
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "╭━━━━━━━━━━━━━━━━━━╮\n"
        "       📚 <b>NEXUS HELP CENTER</b>\n"
        "╰━━━━━━━━━━━━━━━━━━╯\n\n"
        "မိမိသိလိုသော အကြောင်းအရာအုပ်စုကို ရွေးပါ။\n"
        "အုပ်စုထဲဝင်ပြီး Command တစ်ခုချင်းစီကို နှိပ်ပါက\n"
        "အသုံးပြုပုံနှင့် လုပ်ဆောင်ချက်ကို ဖတ်နိုင်ပါသည်။"
    )
    keyboard = _home_keyboard()
    if update.message:
        await update.message.reply_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    elif update.callback_query and update.callback_query.message:
        await update.callback_query.message.edit_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def start_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    await query.answer()
    data = query.data or ""

    if data == "help_menu":
        await help_command(update, context)
        return

    if data.startswith("help_cat:"):
        key = data.split(":", 1)[1]
        category = HELP_CATEGORIES.get(key)
        if not category:
            return
        text = (
            f"📚 <b>{escape(category['title'])}</b>\n\n"
            "အသေးစိတ်သိလိုသော Command ကို ရွေးချယ်ပါ။"
        )
        await query.edit_message_text(
            text, reply_markup=_category_keyboard(key), parse_mode=ParseMode.HTML
        )
        return

    if data.startswith("help_cmd:"):
        command = data.split(":", 1)[1]
        back_category = next(
            (key for key, item in HELP_CATEGORIES.items() if command in item["commands"]),
            None,
        )
        rows = []
        if back_category:
            rows.append([InlineKeyboardButton("⬅️ Command စာရင်း", callback_data=f"help_cat:{back_category}")])
        rows.append([InlineKeyboardButton("🏠 Help Menu", callback_data="help_menu")])
        await query.edit_message_text(
            _detail_text(command),
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "shop_menu":
        text = (
            "💎 <b>NEXUS SHOP</b>\n\n"
            "ဆိုင်အတွင်းရှိ Item များကို ကြည့်ရှုရန် <code>/shop</code> ကို အသုံးပြုပါ။"
        )
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ BACK", callback_data="back_start")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "back_start":
        user = update.effective_user
        bot_username = context.bot.username
        keyboard = [
            [InlineKeyboardButton("➕ ADD TO GROUP", url=f"https://t.me/{bot_username}?startgroup=true")],
            [InlineKeyboardButton("📚 HELP CENTER", callback_data="help_menu"),
             InlineKeyboardButton("🛍️ SHOP", callback_data="shop_menu")],
        ]
        text = (
            f"🌸 မင်္ဂလာပါ <b>{escape(user.first_name or 'Collector')}</b>!\n\n"
            "╭━━━━━━━━━━━━━━━━━━╮\n       🃏 <b>NEXUS CATCH</b>\n╰━━━━━━━━━━━━━━━━━━╯\n\n"
            "✨ Anime Character ကတ်များကို ဖမ်းယူ၊ စုဆောင်းပြီး\n"
            "🏆 အခြား Collector များနှင့် ယှဉ်ပြိုင်လိုက်ပါ!\n\n"
            "💫 <i>Your collection journey starts here.</i>"
        )
        await query.edit_message_text(
            text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.HTML
        )


def get_start_handlers():
    return [
        CommandHandler("start", start_command),
        CommandHandler("help", help_command),
        CallbackQueryHandler(
            start_callback_handler,
            pattern=r"^(help_menu|shop_menu|back_start|help_cat:|help_cmd:)",
        ),
    ]
