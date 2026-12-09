"""Additive Full Economy features for Nexus PostgreSQL document store.

All state is stored as new collections in the existing nexus_documents JSONB
table. This module never alters or deletes existing player/card collections.
"""
from datetime import datetime, timedelta, timezone
from html import escape
from uuid import uuid4

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import CommandHandler, ContextTypes

from database import (
    atomic, db, users_col, inventory_col, lock_query,
)

missions_col = db["daily_missions"]
mission_claims_col = db["mission_claims"]
events_col = db["weekly_events"]
event_scores_col = db["event_scores"]
limited_items_col = db["limited_shop_items"]
shop_purchases_col = db["shop_purchases"]
player_inventory_col = db["player_inventory"]
transactions_col = db["economy_transactions"]
settings_col = db["economy_settings"]
gacha_history_col = db["gacha_history"]
market_col = db["market"]

MYANMAR_TZ = timezone(timedelta(hours=6, minutes=30))
MISSION_REWARDS = {
    "daily": ("Daily Reward", "daily", 100, 0),
    "catch": ("Catch 1 Card", "catch", 300, 0),
    "gacha": ("Draw 1 Gacha", "gacha", 0, 1),
    "market": ("List 1 Card", "market", 200, 0),
}
EVENT_PRIZES = {
    1: (10000, 50), 2: (7000, 30), 3: (5000, 20),
    4: (1000, 5), 5: (1000, 5), 6: (1000, 5),
    7: (1000, 5), 8: (1000, 5), 9: (1000, 5), 10: (1000, 5),
}


def _now():
    return datetime.now(timezone.utc)


def _date_key(value=None):
    return (value or datetime.now(MYANMAR_TZ)).astimezone(MYANMAR_TZ).date().isoformat()


def _parse_dt(value):
    if value in (None, "", 0):
        return None
    try:
        if isinstance(value, (int, float)):
            result = datetime.fromtimestamp(value, timezone.utc)
        elif isinstance(value, str):
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        elif isinstance(value, datetime):
            result = value
        else:
            return None
        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)
        return result.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _in_period(value, start, end=None):
    stamp = _parse_dt(value)
    return bool(stamp and stamp >= start and (end is None or stamp <= end))


def _wallet_field(account):
    return "coins" if "coins" in account else "balance"


def _owner(update):
    try:
        from config import OWNER_ID
        return bool(update.effective_user and int(update.effective_user.id) == int(OWNER_ID))
    except Exception:
        return False


async def _owner_only(update):
    if not _owner(update):
        await update.effective_message.reply_text("⛔ ဒီ Economy Control ကို Owner တစ်ဦးတည်းသာ အသုံးပြုနိုင်ပါသည်။")
        return False
    return True


def _log_tx(user_id, kind, currency, amount, reason, reference=None):
    transactions_col.insert_one({
        "user_id": int(user_id), "type": kind, "currency": currency,
        "amount": int(amount), "reason": str(reason),
        "reference": str(reference) if reference is not None else None,
        "created_at": _now().isoformat(),
    })


def _mission_progress(user_id):
    today = _date_key()
    user = users_col.find_one({"user_id": int(user_id)}) or {}
    daily_done = _date_key(_parse_dt(user.get("last_daily"))) == today if _parse_dt(user.get("last_daily")) else False

    caught = 0
    non_catch_sources = {"market", "chest", "gift", "promo", "auction", "admin", "coin_gacha", "gem_gacha"}
    for card in inventory_col.find({"user_id": int(user_id)}):
        stamp = _parse_dt(card.get("obtained_at"))
        if card.get("source") not in non_catch_sources and stamp and _date_key(stamp) == today:
            caught += 1

    gacha_draws = 0
    for draw in gacha_history_col.find({"user_id": int(user_id)}):
        stamp = _parse_dt(draw.get("created_at"))
        if stamp and _date_key(stamp) == today:
            gacha_draws += 1

    market_listings = 0
    for listing in market_col.find():
        owner_id = listing.get("seller_id", listing.get("user_id"))
        stamp = _parse_dt(listing.get("created_at") or listing.get("listed_at"))
        if owner_id == int(user_id) and stamp and _date_key(stamp) == today:
            market_listings += 1

    return {
        "daily": int(daily_done),
        "catch": min(caught, 1),
        "gacha": min(gacha_draws, 1),
        "market": min(market_listings, 1),
    }


async def economy_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        "       💰 <b>NEXUS ECONOMY</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
        "🪙 Coins နှင့် 💎 Gems ကို သီးခြားအသုံးပြုနိုင်သည်။\n"
        "🔁 Coins → Gems လဲလှယ်ခြင်း မရှိပါ။\n\n"
        "📜 <code>/missions</code> — Daily Missions\n"
        "🏆 <code>/event</code> — Weekly Event\n"
        "🏅 <code>/eventtop</code> — Event Leaderboard\n"
        "🛍️ <code>/limitedshop</code> — Limited-Time Shop\n"
        "🎒 <code>/cosmetics</code> — Decoration Inventory\n"
        "🖼️ <code>/equipframe ID</code> — Profile Frame တပ်ရန်\n"
        "🎨 <code>/decorate CARD_ID ITEM_ID</code> — Card အလှဆင်ရန်",
        parse_mode=ParseMode.HTML,
    )


async def missions_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    today = _date_key()
    progress = _mission_progress(uid)
    claimed = {d.get("mission_id") for d in mission_claims_col.find({"user_id": uid, "date": today})}
    lines = []
    for key, (label, _, coins, gems) in MISSION_REWARDS.items():
        done = progress[key] >= 1
        was_claimed = key in claimed
        mark = "✅" if was_claimed else ("🟢" if done else "⬜")
        reward = (f"{coins:,} Coins" if coins else f"{gems} Gem")
        lines.append(f"{mark} <b>{label}</b> — {reward}")
        if done and not was_claimed:
            lines.append(f"   <code>/missionclaim {key}</code>")
    await update.effective_message.reply_text(
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        "       📜 <b>DAILY MISSIONS</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
        + "\n".join(lines)
        + "\n\n🕧 Reset: Myanmar Time 00:00",
        parse_mode=ParseMode.HTML,
    )


async def mission_claim_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not context.args or context.args[0].lower() not in MISSION_REWARDS:
        await update.effective_message.reply_text("အသုံးပြုပုံ: /missionclaim daily|catch|gacha|market")
        return
    key = context.args[0].lower()
    today = _date_key()
    progress = _mission_progress(uid)
    label, _, coins, gems = MISSION_REWARDS[key]
    if not progress.get(key):
        await update.effective_message.reply_text("❌ Mission မပြီးသေးပါ။ /missions ဖြင့် Progress ကြည့်ပါ။")
        return
    failure = None
    try:
        with atomic():
            lock_query("mission_claims", {"user_id": uid, "date": today, "mission_id": key})
            if mission_claims_col.find_one({"user_id": uid, "date": today, "mission_id": key}):
                failure = "⏳ ဒီ Mission Reward ကို ယနေ့ ရယူပြီးပါပြီ။"
            else:
                account = users_col.find_one({"user_id": uid}) or {}
                field = _wallet_field(account)
                users_col.update_one(
                    {"user_id": uid},
                    {"$inc": {field: coins, "gems": gems}, "$setOnInsert": {"user_id": uid}},
                    upsert=True,
                )
                mission_claims_col.insert_one({
                    "user_id": uid, "date": today, "mission_id": key,
                    "coins": coins, "gems": gems, "claimed_at": _now().isoformat(),
                })
                if coins:
                    _log_tx(uid, "credit", "coins", coins, f"Daily mission: {key}")
                if gems:
                    _log_tx(uid, "credit", "gems", gems, f"Daily mission: {key}")
    except Exception:
        failure = "❌ Reward ပေးရာတွင် Database Error ဖြစ်နေပါသည်။"
    if failure:
        await update.effective_message.reply_text(failure)
        return
    await update.effective_message.reply_text(
        f"🎉 <b>{escape(label)} COMPLETED!</b>\n"
        f"🪙 +{coins:,} Coins\n💎 +{gems} Gems",
        parse_mode=ParseMode.HTML,
    )


def _event_rows(event):
    start = _parse_dt(event.get("starts_at")) or _now()
    end = _parse_dt(event.get("ends_at"))
    kind = event.get("event_type", "collector")
    scores = {}
    if kind in {"collector", "challenge"}:
        for item in inventory_col.find():
            uid = item.get("user_id")
            if uid is not None and _in_period(item.get("obtained_at"), start, end):
                scores[uid] = scores.get(uid, 0) + 1
    if kind in {"gacha", "challenge"}:
        for item in gacha_history_col.find():
            uid = item.get("user_id")
            if uid is not None and _in_period(item.get("created_at"), start, end):
                scores[uid] = scores.get(uid, 0) + 1
    if kind == "market":
        for item in market_col.find():
            uid = item.get("seller_id", item.get("user_id"))
            if uid is not None and _in_period(item.get("created_at") or item.get("listed_at"), start, end):
                scores[uid] = scores.get(uid, 0) + 1
    rows = sorted(scores.items(), key=lambda pair: (-pair[1], int(pair[0])))
    return rows


def _event_text(event, rows=None):
    start = _parse_dt(event.get("starts_at"))
    end = _parse_dt(event.get("ends_at"))
    status = "LIVE" if event.get("active") else "ENDED"
    kind = escape(str(event.get("event_type", "collector")).upper())
    text = (
        "╭━━━━━━━━━━━━━━━━━━━━╮\n"
        "       🏆 <b>NEXUS WEEKLY EVENT</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
        f"🎯 <b>{escape(str(event.get('name', 'Weekly Event')))}</b>\n"
        f"📌 Type: <b>{kind}</b>\n"
        f"📍 Status: <b>{status}</b>\n"
        f"🗓️ Start: <code>{start.strftime('%Y-%m-%d %H:%M UTC') if start else '—'}</code>\n"
        f"⏳ End: <code>{end.strftime('%Y-%m-%d %H:%M UTC') if end else '—'}</code>\n\n"
        "🏅 Top 10 Rewards: Coins + Gems"
    )
    if rows is not None:
        text += "\n\n<b>LEADERBOARD</b>\n"
        if rows:
            text += "\n".join(
                f"{'🥇' if i == 1 else '🥈' if i == 2 else '🥉' if i == 3 else f'{i}.'} "
                f"<code>{uid}</code> — <b>{score}</b> pts"
                for i, (uid, score) in enumerate(rows[:10], 1)
            )
        else:
            text += "ရမှတ်မရှိသေးပါ။"
    return text


async def event_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    event = events_col.find_one({"active": True})
    if not event:
        await update.effective_message.reply_text("🏆 လက်ရှိ Weekly Event မရှိသေးပါ။")
        return
    end = _parse_dt(event.get("ends_at"))
    if end and _now() >= end:
        events_col.update_one({"_id": event["_id"]}, {"$set": {"active": False}})
        event["active"] = False
    await update.effective_message.reply_text(_event_text(event), parse_mode=ParseMode.HTML)


async def eventtop_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    event = events_col.find_one({"active": True}) or events_col.find_one({"status": "finished"})
    if not event:
        await update.effective_message.reply_text("🏆 Event မရှိသေးပါ။")
        return
    rows = _event_rows(event)
    await update.effective_message.reply_text(_event_text(event, rows), parse_mode=ParseMode.HTML)


async def eventcreate_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    raw = " ".join(context.args)
    parts = [part.strip() for part in raw.split("|")]
    if len(parts) != 3:
        await update.effective_message.reply_text(
            "အသုံးပြုပုံ:\n/eventcreate Event Name | collector/gacha/market/challenge | days"
        )
        return
    name, kind, days_raw = parts
    kind = kind.lower()
    try:
        days = int(days_raw)
        if not name or kind not in {"collector", "gacha", "market", "challenge"} or not 1 <= days <= 14:
            raise ValueError
    except ValueError:
        await update.effective_message.reply_text("❌ Event အမည်၊ Type သို့မဟုတ် Days မမှန်ပါ။ Days သည် 1–14 ဖြစ်ရမည်။")
        return
    if events_col.find_one({"active": True}):
        await update.effective_message.reply_text("⚠️ Active Event ရှိနေပါသေးသည်။ အရင် /eventfinish သို့မဟုတ် /eventcancel လုပ်ပါ။")
        return
    now = _now()
    result = events_col.insert_one({
        "name": name, "event_type": kind, "active": True, "status": "live",
        "starts_at": now.isoformat(), "ends_at": (now + timedelta(days=days)).isoformat(),
        "created_by": update.effective_user.id, "created_at": now.isoformat(),
        "rewarded": False,
    })
    await update.effective_message.reply_text(
        f"✅ Event စတင်ပါပြီ။\n🆔 <code>{result.inserted_id}</code>\n"
        f"🏆 {escape(name)}\n📌 {kind} · {days} days",
        parse_mode=ParseMode.HTML,
    )


async def eventfinish_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    event = events_col.find_one({"active": True})
    if not event:
        await update.effective_message.reply_text("❌ Active Event မရှိပါ။")
        return
    rows = _event_rows(event)[:10]
    failure = None
    paid = []
    try:
        with atomic():
            lock_query("weekly_events", {"_id": event["_id"]})
            fresh = events_col.find_one_for_update({"_id": event["_id"]})
            if not fresh or fresh.get("rewarded"):
                failure = "⏳ ဒီ Event Reward ကို ပေးပြီးဖြစ်ပါသည်။"
            else:
                for rank, (uid, score) in enumerate(rows, 1):
                    coins, gems = EVENT_PRIZES[rank]
                    account = users_col.find_one({"user_id": int(uid)}) or {}
                    field = _wallet_field(account)
                    users_col.update_one(
                        {"user_id": int(uid)},
                        {"$inc": {field: coins, "gems": gems}, "$setOnInsert": {"user_id": int(uid)}},
                        upsert=True,
                    )
                    event_scores_col.update_one(
                        {"event_id": event["_id"], "user_id": int(uid)},
                        {"$set": {"rank": rank, "score": score, "coins_reward": coins,
                                  "gems_reward": gems, "rewarded_at": _now().isoformat()}},
                        upsert=True,
                    )
                    _log_tx(uid, "credit", "coins", coins, "Weekly event reward", event["_id"])
                    _log_tx(uid, "credit", "gems", gems, "Weekly event reward", event["_id"])
                    paid.append((uid, rank, coins, gems))
                events_col.update_one(
                    {"_id": event["_id"], "rewarded": False},
                    {"$set": {"active": False, "status": "finished",
                              "rewarded": True, "finished_at": _now().isoformat()}},
                )
    except Exception:
        failure = "❌ Event Reward ပေးရာတွင် Error ဖြစ်နေပါသည်။ Transaction rollback လုပ်ထားပါသည်။"
    if failure:
        await update.effective_message.reply_text(failure)
        return
    lines = [f"{rank}. <code>{uid}</code> +{coins:,} Coins / +{gems} Gems" for uid, rank, coins, gems in paid]
    await update.effective_message.reply_text(
        "🏆 <b>EVENT FINISHED — REWARDS PAID</b>\n\n" + ("\n".join(lines) if lines else "ပါဝင်သူ မရှိသေးပါ။"),
        parse_mode=ParseMode.HTML,
    )


async def eventcancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    event = events_col.find_one({"active": True})
    if not event:
        await update.effective_message.reply_text("Active Event မရှိပါ။")
        return
    events_col.update_one({"_id": event["_id"]}, {"$set": {"active": False, "status": "cancelled", "cancelled_at": _now().isoformat()}})
    await update.effective_message.reply_text("🛑 Event ကို Reward မပေးဘဲ ပိတ်လိုက်ပါပြီ။")


async def limitedshop_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    settings = settings_col.find_one({"_id": "limited_shop"}) or {}
    ends = _parse_dt(settings.get("ends_at"))
    if not settings.get("is_open") or (ends and _now() >= ends):
        await update.effective_message.reply_text("🛍️ Limited-Time Shop လက်ရှိ ပိတ်ထားပါသည်။")
        return
    items = [item for item in limited_items_col.find({"active": True}) if int(item.get("stock_total", 0)) > int(item.get("stock_sold", 0))]
    if not items:
        await update.effective_message.reply_text("🛍️ Shop ဖွင့်ထားသော်လည်း ပစ္စည်းကုန်သွားပါပြီ။")
        return
    lines = []
    for item in items[:25]:
        coins = int(item.get("coins_price", 0) or 0)
        gems = int(item.get("gems_price", 0) or 0)
        price = []
        if coins:
            price.append(f"{coins:,} Coins")
        if gems:
            price.append(f"{gems:,} Gems")
        left = int(item.get("stock_total", 0)) - int(item.get("stock_sold", 0))
        lines.append(
            f"🎁 <b>{escape(str(item.get('name', item.get('item_id'))))}</b> "
            f"<code>{escape(str(item.get('item_id')))}</code>\n"
            f"   💰 {' / '.join(price)} · Stock {left}\n"
            f"   <code>/buyitem {escape(str(item.get('item_id')))} coins|gems</code>"
        )
    end_text = ends.astimezone(MYANMAR_TZ).strftime("%Y-%m-%d %H:%M") if ends else "မသတ်မှတ်ထား"
    await update.effective_message.reply_text(
        "╭━━━━━━━━━━━━━━━━━━━━╮\n       ⏳ <b>LIMITED-TIME SHOP</b>\n╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
        + "\n\n".join(lines) + f"\n\n⏰ ပိတ်မည့်အချိန် (MMT): <code>{end_text}</code>",
        parse_mode=ParseMode.HTML,
    )


async def buyitem_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if len(context.args) < 2 or context.args[1].lower() not in {"coins", "gems"}:
        await update.effective_message.reply_text("အသုံးပြုပုံ: /buyitem ITEM_ID coins|gems")
        return
    item_id, currency = context.args[0], context.args[1].lower()
    failure = None
    item = None
    price = 0
    try:
        with atomic():
            lock_query("limited_shop_items", {"item_id": item_id})
            item = limited_items_col.find_one_for_update({"item_id": item_id})
            settings = settings_col.find_one({"_id": "limited_shop"}) or {}
            ends = _parse_dt(settings.get("ends_at"))
            if not item or not item.get("active") or not settings.get("is_open") or (ends and _now() >= ends):
                failure = "❌ ဒီ Item ကို လက်ရှိ ဝယ်ယူ၍မရပါ။"
            else:
                price = int(item.get("coins_price" if currency == "coins" else "gems_price", 0) or 0)
                sold = int(item.get("stock_sold", 0) or 0)
                stock = int(item.get("stock_total", 0) or 0)
                if price <= 0:
                    failure = f"❌ ဒီ Item ကို {currency.upper()} နဲ့ ဝယ်ယူလို့မရပါ။"
                elif sold >= stock:
                    failure = "❌ ဒီ Item Stock ကုန်သွားပါပြီ။"
                else:
                    lock_query("shop_purchases", {"user_id": uid, "item_id": item_id})
                    bought = shop_purchases_col.count_documents({"user_id": uid, "item_id": item_id})
                    limit = int(item.get("per_user_limit", 1) or 1)
                    if bought >= limit:
                        failure = f"❌ တစ်ဦးလျှင် {limit} ကြိမ်သာ ဝယ်ယူနိုင်ပါသည်။"
                    else:
                        account = users_col.find_one({"user_id": uid}) or {}
                        field = _wallet_field(account) if currency == "coins" else "gems"
                        debit = users_col.update_one(
                            {"user_id": uid, field: {"$gte": price}},
                            {"$inc": {field: -price}},
                        )
                        if debit.modified_count != 1:
                            failure = f"❌ {currency.upper()} မလုံလောက်ပါ။"
                        else:
                            limited_items_col.update_one(
                                {"_id": item["_id"]}, {"$inc": {"stock_sold": 1}}
                            )
                            purchase_id = uuid4().hex
                            shop_purchases_col.insert_one({
                                "purchase_id": purchase_id, "user_id": uid,
                                "item_id": item_id, "currency": currency,
                                "amount": price, "purchased_at": _now().isoformat(),
                            })
                            player_inventory_col.insert_one({
                                "user_id": uid, "item_id": item_id,
                                "name": item.get("name"), "category": item.get("category", "decoration"),
                                "description": item.get("description", ""),
                                "purchased_at": _now().isoformat(),
                                "source": "limited_shop",
                            })
                            _log_tx(uid, "debit", currency, price, "Limited shop purchase", purchase_id)
    except Exception:
        failure = "❌ ဝယ်ယူမှု မအောင်မြင်ပါ။ Database Transaction ကို rollback လုပ်ထားပါသည်။"
    if failure:
        await update.effective_message.reply_text(failure)
        return
    await update.effective_message.reply_text(
        f"🎉 <b>PURCHASE SUCCESS</b>\n🎁 {escape(str(item.get('name', item_id)))}\n"
        f"💰 -{price:,} {currency.upper()}\n🎒 /cosmetics ဖြင့် Inventory ကြည့်ပါ။",
        parse_mode=ParseMode.HTML,
    )


async def cosmetics_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    items = list(player_inventory_col.find({"user_id": uid}).limit(50))
    if not items:
        await update.effective_message.reply_text("🎒 Decoration မရှိသေးပါ။ /limitedshop မှာ ကြည့်နိုင်ပါတယ်။")
        return
    lines = []
    for item in items:
        lines.append(
            f"• <b>{escape(str(item.get('name', item.get('item_id'))))}</b> "
            f"<code>{escape(str(item.get('item_id')))}</code> · {escape(str(item.get('category', 'decoration')))}"
        )
    await update.effective_message.reply_text("🎒 <b>MY DECORATION INVENTORY</b>\n\n" + "\n".join(lines), parse_mode=ParseMode.HTML)


async def equipframe_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not context.args:
        await update.effective_message.reply_text("အသုံးပြုပုံ: /equipframe ITEM_ID")
        return
    item_id = context.args[0]
    item = player_inventory_col.find_one({"user_id": uid, "item_id": item_id})
    if not item or item.get("category") != "frame":
        await update.effective_message.reply_text("❌ ဒီ Frame ကို သင့် Inventory ထဲမှာ မတွေ့ပါ။")
        return
    users_col.update_one({"user_id": uid}, {"$set": {"equipped_frame": item_id}})
    await update.effective_message.reply_text(f"🖼️ Frame <b>{escape(str(item.get('name', item_id)))}</b> ကို Profile မှာ ရွေးချယ်ပြီးပါပြီ။", parse_mode=ParseMode.HTML)


async def decorate_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if len(context.args) < 2:
        await update.effective_message.reply_text("အသုံးပြုပုံ: /decorate CARD_ID ITEM_ID")
        return
    card_id, item_id = context.args[0], context.args[1]
    item = player_inventory_col.find_one({"user_id": uid, "item_id": item_id})
    if not item or item.get("category") not in {"frame", "decoration"}:
        await update.effective_message.reply_text("❌ အဲဒီ Decoration ကို သင့် Inventory ထဲမှာ မတွေ့ပါ။")
        return
    card = inventory_col.find_one({
        "user_id": uid,
        "$or": [{"card_id": card_id}, {"id": card_id}],
    })
    if not card:
        await update.effective_message.reply_text("❌ ဒီ Card ကို သင်မပိုင်ဆိုင်ပါ။")
        return
    inventory_col.update_one(
        {"_id": card["_id"], "user_id": uid},
        {"$set": {"decoration_item_id": item_id, "decoration_name": item.get("name")}},
    )
    await update.effective_message.reply_text(
        f"🎨 <b>{escape(str(card.get('name', card_id)))}</b> အတွက် "
        f"<b>{escape(str(item.get('name', item_id)))}</b> Decoration ကို သိမ်းဆည်းပြီးပါပြီ။",
        parse_mode=ParseMode.HTML,
    )


async def lshopadd_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    parts = [part.strip() for part in " ".join(context.args).split("|")]
    if len(parts) != 8:
        await update.effective_message.reply_text(
            "အသုံးပြုပုံ:\n/lshopadd ID | Name | frame/theme/decoration/title | Coins | Gems | Stock | Limit | Description"
        )
        return
    item_id, name, category, coins_raw, gems_raw, stock_raw, limit_raw, description = parts
    try:
        coins, gems = int(coins_raw), int(gems_raw)
        stock, limit = int(stock_raw), int(limit_raw)
        if not item_id or not name or category not in {"frame", "theme", "decoration", "title"}:
            raise ValueError
        if coins < 0 or gems < 0 or (coins == 0 and gems == 0) or stock < 1 or limit < 1:
            raise ValueError
    except ValueError:
        await update.effective_message.reply_text("❌ ဈေးနှုန်း၊ Stock၊ Limit သို့မဟုတ် Category မမှန်ပါ။")
        return
    if limited_items_col.find_one({"item_id": item_id}):
        await update.effective_message.reply_text("⚠️ Item ID ရှိပြီးသားပါ။ ID အသစ်သုံးပါ။")
        return
    limited_items_col.insert_one({
        "item_id": item_id, "name": name, "category": category,
        "coins_price": coins, "gems_price": gems, "stock_total": stock,
        "stock_sold": 0, "per_user_limit": limit, "description": description,
        "active": True, "created_at": _now().isoformat(),
    })
    await update.effective_message.reply_text(f"✅ Limited Shop Item <b>{escape(name)}</b> ထည့်ပြီးပါပြီ။", parse_mode=ParseMode.HTML)


async def lshopopen_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    try:
        hours = int(context.args[0]) if context.args else 168
        if not 1 <= hours <= 720:
            raise ValueError
    except ValueError:
        await update.effective_message.reply_text("အသုံးပြုပုံ: /lshopopen [hours: 1-720]")
        return
    now = _now()
    settings_col.update_one(
        {"_id": "limited_shop"},
        {"$set": {"is_open": True, "starts_at": now.isoformat(),
                  "ends_at": (now + timedelta(hours=hours)).isoformat(),
                  "updated_by": update.effective_user.id}},
        upsert=True,
    )
    await update.effective_message.reply_text(f"✅ Limited-Time Shop ကို {hours} နာရီ ဖွင့်လိုက်ပါပြီ။")


async def lshopclose_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    settings_col.update_one({"_id": "limited_shop"}, {"$set": {"is_open": False, "closed_at": _now().isoformat()}}, upsert=True)
    await update.effective_message.reply_text("🔒 Limited-Time Shop ပိတ်ပြီးပါပြီ။")


async def lshopremove_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    if not context.args:
        await update.effective_message.reply_text("အသုံးပြုပုံ: /lshopremove ITEM_ID")
        return
    result = limited_items_col.update_one({"item_id": context.args[0]}, {"$set": {"active": False}})
    await update.effective_message.reply_text("🗑️ Item ပိတ်ပြီးပါပြီ။" if result.modified_count else "❌ Item မတွေ့ပါ။")


def get_full_economy_handlers():
    return [
        CommandHandler("economy", economy_command),
        CommandHandler("missions", missions_command),
        CommandHandler("missionclaim", mission_claim_command),
        CommandHandler("event", event_command),
        CommandHandler("eventtop", eventtop_command),
        CommandHandler("eventcreate", eventcreate_command),
        CommandHandler("eventfinish", eventfinish_command),
        CommandHandler("eventcancel", eventcancel_command),
        CommandHandler("limitedshop", limitedshop_command),
        CommandHandler("buyitem", buyitem_command),
        CommandHandler("cosmetics", cosmetics_command),
        CommandHandler("equipframe", equipframe_command),
        CommandHandler("decorate", decorate_command),
        CommandHandler("lshopadd", lshopadd_command),
        CommandHandler("lshopopen", lshopopen_command),
        CommandHandler("lshopclose", lshopclose_command),
        CommandHandler("lshopremove", lshopremove_command),
    ]
