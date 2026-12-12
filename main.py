import os
import sys
import logging
import time  # 👈 Connection ဟောင်းများ ရှင်းလင်းရန် အချိန်ဆိုင်းရန် ထည့်သွင်းသည်

from telegram import BotCommand
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ==========================================
# PYTHON PATH
# ==========================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

MODULES_DIR = os.path.join(BASE_DIR, "modules")

if MODULES_DIR not in sys.path:
    sys.path.insert(0, MODULES_DIR)


# ==========================================
# IMPORT MODULES
# ==========================================

try:
    from modules.group_notifications import get_group_notification_handlers
except ImportError:
    from group_notifications import get_group_notification_handlers

try:
    from modules.start import get_start_handlers
except ImportError:
    from start import get_start_handlers

try:
    from modules.game import get_game_handlers
except ImportError:
    from game import get_game_handlers

try:
    from modules.harem import get_harem_handlers
except ImportError:
    from harem import get_harem_handlers

try:
    from modules.shop_trade import daily_command, shop_command
except ImportError:
    from shop_trade import daily_command, shop_command

try:
    from modules.upload import get_upload_handlers
except ImportError:
    from upload import get_upload_handlers

try:
    from modules.trade_market import get_trade_market_handlers
except ImportError:
    from trade_market import get_trade_market_handlers

try:
    from modules.quests_redeem import get_quests_redeem_handlers
except ImportError:
    from quests_redeem import get_quests_redeem_handlers

try:
    from modules.spawn_settings import get_spawn_settings_handlers
except ImportError:
    from spawn_settings import get_spawn_settings_handlers

try:
    from modules.gacha import get_gacha_handlers
except ImportError:
    from gacha import get_gacha_handlers

# Force Join (Must Join) Handler & Middleware Import
try:
    from modules.force_join import get_force_join_handlers, force_join_middleware
except ImportError:
    try:
        from force_join import get_force_join_handlers, force_join_middleware
    except ImportError:
        def get_force_join_handlers():
            return []
        async def force_join_middleware(update, context):
            pass

try:
    from modules.admin import (
        admin_panel_command,
        gban_command,
        admin_callback_handler,
    )
except ImportError:
    from admin import (
        admin_panel_command,
        gban_command,
        admin_callback_handler,
    )

try:
    from modules.handlers import get_user_handlers
except ImportError:
    from handlers import get_user_handlers

try:
    from modules.ai_card_recognition import get_ai_card_handlers
except ImportError:
    from ai_card_recognition import get_ai_card_handlers

try:
    from modules.ai_card_finder import get_ai_card_finder_handlers
except ImportError:
    from ai_card_finder import get_ai_card_finder_handlers

try:
    from modules.owner_god_master import get_master_owner_handlers
except ImportError:
    try:
        from owner_god_master import get_master_owner_handlers
    except ImportError:
        def get_master_owner_handlers():
            return []

try:
    from modules.extra_commands import get_extra_handlers
except ImportError:
    try:
        from extra_handlers import get_extra_handlers
    except ImportError:
        def get_extra_handlers():
            return []

try:
    from modules.collection_upgrade import get_collection_upgrade_handlers
except ImportError:
    from collection_upgrade import get_collection_upgrade_handlers

try:
    from modules.inline_search import get_inline_search_handlers
except ImportError:
    try:
        from inline_search import get_inline_search_handlers
    except ImportError:
        def get_inline_search_handlers():
            return []

try:
    from modules.full_economy import get_full_economy_handlers
except ImportError:
    from full_economy import get_full_economy_handlers


# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")


# ==========================================
# ERROR HANDLER
# ==========================================

async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    logger.error(
        "Exception while handling an update:",
        exc_info=context.error,
    )


# ==========================================
# BOT COMMAND MENU
# ==========================================

async def post_init(application: Application) -> None:
    commands = [
        BotCommand("start", "Bot ကို စတင်ရန်"),
        BotCommand("help", "အကူအညီနှင့် Command များကြည့်ရန်"),
        BotCommand("harem", "မိမိ၏ Character ကတ်များကြည့်ရန်"),
        BotCommand("profile", "မိမိ Profile နှင့် Stats ကြည့်ရန်"),
        BotCommand("maybe", "ကတ်ဖမ်းရန်"),
        BotCommand("w", "လက်ရှိကျနေသော ကတ်အမည်ကြည့်ရန်"),
        BotCommand("daily", "နေ့စဉ် ဆုလာဘ်ယူရန်"),
        BotCommand("balance", "လက်ကျန် Coins/Gems ကြည့်ရန်"),
        BotCommand("gacha", "Gacha အချက်အလက်နှင့် Draw Commands"),
        BotCommand("coindraw", "2,000 Coins ဖြင့် Card Draw"),
        BotCommand("gemdraw", "20 Gems ဖြင့် Card Draw"),
        BotCommand("shop", "Item ဆိုင်ကြည့်ရန်"),
        BotCommand("economy", "Full Economy Menu"),
        BotCommand("missions", "Daily Missions"),
        BotCommand("event", "Weekly Event"),
        BotCommand("eventtop", "Event Leaderboard"),
        BotCommand("limitedshop", "Limited-Time Shop"),
        BotCommand("cosmetics", "Decoration Inventory"),
        BotCommand("market", "ကတ် အရောင်းအဝယ်ဈေးကွက်"),
        BotCommand("top", "Top Collectors စာရင်း"),
        BotCommand("ctop", "Top Characters စာရင်း"),
        BotCommand("ranking", "Global Ranking ကြည့်ရန်"),
        BotCommand("search", "Character ရှာဖွေရန်"),
        BotCommand("findcards", "Anime ထဲမှ Card အသစ်များ ရှာရန် (Owner)"),
        BotCommand("gift", "Gift Commands အကူအညီ"),
        BotCommand("giftcoin", "Coins လက်ဆောင်ပေးရန် (Reply)"),
        BotCommand("giftgem", "Gems လက်ဆောင်ပေးရန် (Reply)"),
        BotCommand("giftcard", "Card လက်ဆောင်ပေးရန် (Reply)"),
        BotCommand("fav", "အကြိုက်ဆုံး Card ရွေးရန်"),
        BotCommand("check", "Character အချက်အလက် စစ်ရန်"),
        BotCommand("redeem", "Gift Code ထုတ်ယူရန်"),
        BotCommand("promo", "Promo Code ထုတ်ယူရန်"),
        BotCommand("exchange", "Duplicate Card လဲလှယ်ရန်"),
        BotCommand("haremstyle", "Harem Display ပုံစံပြောင်းရန်"),
        BotCommand("weekly", "အပတ်စဉ်ဆုယူရန်"),
        BotCommand("quest", "Daily Quest Progress / Reward"),
        BotCommand("streak", "Daily Streak ကြည့်ရန်"),
        BotCommand("chest", "Card Chest ဖွင့်ရန်"),
        BotCommand("booster", "Lucky Booster ဝယ်ရန်/ကြည့်ရန်"),
        BotCommand("findowner", "Card ပိုင်ရှင်ရှာရန်"),
        BotCommand("auction", "Card Auction စနစ်"),
        BotCommand("weeklyranking", "Weekly Catch Ranking"),
        BotCommand("topgroups", "Top Groups စာရင်း"),
        BotCommand("addjoin", "Must Join လင့်ခ်အသစ်ထည့်ရန်"),
        BotCommand("setdrop", "ကတ်ကျနှုန်း ရာခိုင်နှုန်းပြင်ရန်"),
        BotCommand("droprates", "ကတ်ကျနှုန်းများကြည့်ရန်"),
        BotCommand("ownerhelp", "Owner အကူအညီ Menu"),
        BotCommand("createpromo", "Coins/Gems Promo Code ဖန်တီးရန်"),
        BotCommand("dropcard", "သတ်မှတ် Group ထဲ Card ချပေးရန်"),
        BotCommand("adminhelp", "Admin အကူအညီ Menu"),
    ]

    await application.bot.set_my_commands(commands)
    logger.info("Bot Menu Commands set successfully!")


# ==========================================
# MAIN
# ==========================================

def main() -> None:
    print("Bot is starting, waiting 5 seconds for old connections to clear...")
    time.sleep(5)  # 👈 Conflict Error မဖြစ်စေရန် ၅ စက္ကန့် စောင့်ပေးမည်

    if not BOT_TOKEN:
        logger.error(
            "BOT_TOKEN environment variable မတွေ့ရှိပါ။"
        )
        return

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    # Apply one consistent Unicode font style to outgoing messages and buttons.
    try:
        from font_style import install_font_style
        install_font_style(app.bot)
        logger.info("Nexus Unicode font style enabled")
    except Exception:
        logger.exception("Could not enable Nexus Unicode font style")

    app.add_error_handler(error_handler)

    # Notify the configured card channel when the bot is added to a group.
    for handler in get_group_notification_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # FORCE JOIN MIDDLEWARE (ပထမဆုံး အမြဲစစ်ဆေးမည်)
    # --------------------------------------
    app.add_handler(
        MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, force_join_middleware),
        group=-1
    )

    # --------------------------------------
    # START / HELP HANDLERS (With Callbacks)
    # --------------------------------------

    for handler in get_start_handlers():
        app.add_handler(handler)

    # Basic extra commands (Daily, Shop direct commands)
    app.add_handler(CommandHandler("daily", daily_command))
    app.add_handler(CommandHandler("shop", shop_command))

    # --------------------------------------
    # FULL ECONOMY (new additive collections)
    # --------------------------------------
    for handler in get_full_economy_handlers():
        app.add_handler(handler, group=2)


    # --------------------------------------
    # USER COMMANDS
    # --------------------------------------

    for handler in get_user_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # GAME
    # --------------------------------------

    for handler in get_game_handlers():
        # Keep the message counter in its own group. Other game handlers
        # remain in the default group and retain their normal registration.
        if getattr(handler, "callback", None).__name__ == "message_counter":
            app.add_handler(handler, group=10)
        else:
            app.add_handler(handler)

    # .w / .W plain-text alias: dedicated group prevents other
    # generic message handlers from consuming the update first.
    try:
        from modules.game import dot_w_alias
        app.add_handler(
            MessageHandler(
                filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND,
                dot_w_alias,
                block=False,
            ),
            group=11,
        )
    except ImportError:
        logger.exception("Could not register .w alias handler")

    # --------------------------------------
    # HAREM
    # --------------------------------------

    for handler in get_harem_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # UPLOAD
    # --------------------------------------

    for handler in get_upload_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # TRADE / MARKET
    # --------------------------------------

    for handler in get_trade_market_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # QUESTS / REDEEM
    # --------------------------------------

    for handler in get_quests_redeem_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # GACHA (Separate Coin / Gem pools)
    # --------------------------------------
    for handler in get_gacha_handlers():
        app.add_handler(handler, group=1)

    # --------------------------------------
    # SPAWN SETTINGS (/setdrop, /droprates)
    # --------------------------------------

    for handler in get_spawn_settings_handlers():
        # Keep these commands in a dedicated group so another module's
        # same-command handler cannot silently shadow them in group 0.
        app.add_handler(handler, group=1)

    # --------------------------------------
    # FORCE JOIN (/addjoin)
    # --------------------------------------

    for handler in get_force_join_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # EXTRA COMMANDS
    # --------------------------------------

    for handler in get_extra_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # COLLECTION / WEEKLY / AUCTION UPGRADES
    # --------------------------------------
    for handler in get_collection_upgrade_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # INLINE SEARCH
    # --------------------------------------

    for handler in get_inline_search_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # ADMIN
    # --------------------------------------

    app.add_handler(
        CommandHandler("admin", admin_panel_command)
    )

    app.add_handler(
        CommandHandler("gban", gban_command)
    )

    app.add_handler(
        CallbackQueryHandler(
            admin_callback_handler,
            pattern="^admin_",
        )
    )

    # --------------------------------------
    # OWNER MASTER
    # --------------------------------------

    for handler in get_master_owner_handlers():
        app.add_handler(handler)

    # OWNER-ONLY AI CARD RECOGNITION (private chat media + Add Card button)
    for handler in get_ai_card_handlers():
        app.add_handler(handler)

    # OWNER-ONLY AI CARD FINDER (search anime characters from Jikan)
    for handler in get_ai_card_finder_handlers():
        app.add_handler(handler)

    # --------------------------------------
    # GENERAL CALLBACK HANDLER (အခြား Button များကို ဖမ်းယူရန်)
    # --------------------------------------
    # မော်ဂျူးများမှ Callback Query များကို လက်ခံရန် (Admin မှလွဲ၍ ကျန်သည့်ဟာများ)
    try:
        from modules.game import game_callback_handler
        app.add_handler(CallbackQueryHandler(game_callback_handler))
    except ImportError:
        pass

    logger.info("NEXUS CATCH BOT started successfully!")

    app.run_polling(
        drop_pending_updates=True,
        allowed_updates=[
            "message",
            "callback_query",
            "inline_query",
            "my_chat_member",
        ],
    )


if __name__ == "__main__":
    main()
