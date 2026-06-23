"""
╔══════════════════════════════════════════════════════════════════╗
║  💰 FINANCE TRACKER BOT — Bot 7                                  ║
║  Expense/income logging | Budgets | Reports | Currency           ║
║  Charts | Multi-language | Admin panel                           ║
╚══════════════════════════════════════════════════════════════════╝
Env vars:
  BOT_TOKEN          — from BotFather
  OWNER_IDS          — comma-separated admin IDs
  EXCHANGE_RATE_KEY  — (optional) exchangerate-api.com key
  WEBHOOK_URL        — (optional) for production
"""
import asyncio
import logging
import os
import sys
from datetime import datetime, date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes
)
from aiohttp import web
import aiosqlite

from shared.i18n import get_text, LANGUAGES, get_language_keyboard
from shared.db.database import Database
from shared.security.security import RateLimiter, validator
from shared.admin.admin_panel import attach_admin_handlers

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
    handlers=[logging.StreamHandler(), logging.FileHandler("finance_bot.log")]
)
logger = logging.getLogger(__name__)

BOT_TOKEN         = os.environ["BOT_TOKEN"]
OWNER_IDS         = [int(x) for x in os.environ.get("OWNER_IDS", "0").split(",") if x.strip()]
EXCHANGE_RATE_KEY = os.environ.get("EXCHANGE_RATE_KEY", "")
WEBHOOK_URL       = os.environ.get("WEBHOOK_URL", "")
PORT              = int(os.environ.get("PORT", 10000))
WEBHOOK_PATH      = "/webhook"

db = Database("finance_bot.db")
rl = RateLimiter(max_calls=20, period=60)

CATEGORIES = {
    "expense": ["🍔 Food", "🚗 Transport", "🏠 Housing", "💊 Health",
                "🎮 Entertainment", "👕 Shopping", "📚 Education", "💡 Utilities", "📦 Other"],
    "income":  ["💼 Salary", "💰 Freelance", "📈 Investment", "🎁 Gift", "📦 Other"],
}

CURRENCIES = ["USD", "EUR", "GBP", "PKR", "SAR", "AED", "CNY", "RUB", "INR", "TRY"]

def main_keyboard(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("➕ Add Expense",  callback_data="fn_add_expense"),
            InlineKeyboardButton("💵 Add Income",   callback_data="fn_add_income"),
        ],
        [
            InlineKeyboardButton("📊 Reports",      callback_data="fn_reports"),
            InlineKeyboardButton("💰 Balance",      callback_data="fn_balance"),
        ],
        [
            InlineKeyboardButton("🎯 Budgets",      callback_data="fn_budgets"),
            InlineKeyboardButton("💱 Currency",     callback_data="fn_currency"),
        ],
        [
            InlineKeyboardButton("🌐 Language",     callback_data="fn_lang"),
            InlineKeyboardButton("❓ Help",          callback_data="fn_help"),
        ],
    ])

def category_keyboard(cat_type: str) -> InlineKeyboardMarkup:
    cats = CATEGORIES.get(cat_type, [])
    buttons = []
    for i in range(0, len(cats), 2):
        row = [InlineKeyboardButton(c, callback_data=f"fncat_{cat_type}_{i//2*2+j}")
               for j, c in enumerate(cats[i:i+2])]
        buttons.append(row)
    buttons.append([InlineKeyboardButton("❌ Cancel", callback_data="fn_menu")])
    return InlineKeyboardMarkup(buttons)

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    lang = await db.get_user_language(user.id)
    text = (
        f"💰 *Finance Tracker Bot*\n\n"
        f"{get_text('welcome', lang, name=user.first_name)}\n\n"
        f"Track your finances easily:\n"
        f"• ➕ Log expenses & income\n"
        f"• 📊 View reports & charts\n"
        f"• 🎯 Set budgets & goals\n"
        f"• 💱 Currency conversion\n"
        f"• 📅 Monthly summaries\n\n"
        f"_Start by adding an expense or income!_"
    )
    await update.message.reply_text(text, parse_mode="Markdown",
                                    reply_markup=main_keyboard(lang))

async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    lang = await db.get_user_language(user.id)
    text = (
        f"📖 *{get_text('help_title', lang)}*\n\n"
        f"*Quick add (type directly):*\n"
        f"`-50 coffee` — Add $50 expense\n"
        f"`+1000 salary` — Add $1000 income\n"
        f"`-200 food` — Add $200 food expense\n\n"
        f"*Commands:*\n"
        f"/start — Main menu\n"
        f"/balance — Current balance\n"
        f"/report — Monthly report\n"
        f"/budget — Manage budgets\n"
        f"/currency — Convert currencies\n"
        f"/export — Export data as CSV\n"
        f"/language — Change language\n"
        f"/admin — Admin panel"
    )
    await update.message.reply_text(text, parse_mode="Markdown")

async def cmd_balance(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    lang = await db.get_user_language(user.id)
    await _show_balance(update.message, user.id, lang)

async def cmd_report(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    lang = await db.get_user_language(user.id)
    await _show_report(update.message, user.id, lang)

async def cmd_language(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        get_text("choose_language", "en"),
        reply_markup=get_language_keyboard()
    )

async def _show_balance(message, user_id: int, lang: str):
    async with aiosqlite.connect("finance_bot.db") as dbc:
        async with dbc.execute(
            "SELECT COALESCE(SUM(CASE WHEN type='income' THEN amount ELSE -amount END), 0) FROM transactions WHERE user_id=?",
            (user_id,)
        ) as cur:
            balance = (await cur.fetchone())[0]
        async with dbc.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE user_id=? AND type='income'",
            (user_id,)
        ) as cur:
            total_income = (await cur.fetchone())[0]
        async with dbc.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE user_id=? AND type='expense'",
            (user_id,)
        ) as cur:
            total_expense = (await cur.fetchone())[0]

    emoji = "📈" if balance >= 0 else "📉"
    await message.reply_text(
        f"💰 *Your Balance*\n\n"
        f"{emoji} Balance: `${balance:,.2f}`\n"
        f"💵 Total Income: `${total_income:,.2f}`\n"
        f"💸 Total Expenses: `${total_expense:,.2f}`",
        parse_mode="Markdown",
        reply_markup=main_keyboard(lang)
    )

async def _show_report(message, user_id: int, lang: str):
    month = date.today().strftime("%Y-%m")
    async with aiosqlite.connect("finance_bot.db") as dbc:
        async with dbc.execute("""
            SELECT category, type, SUM(amount) as total
            FROM transactions
            WHERE user_id=? AND strftime('%Y-%m', created_at)=?
            GROUP BY category, type
            ORDER BY total DESC
        """, (user_id, month)) as cur:
            rows = await cur.fetchall()

    if not rows:
        await message.reply_text(f"📊 No transactions this month ({month}).")
        return

    income_lines   = []
    expense_lines  = []
    total_income   = 0
    total_expense  = 0

    for cat, ttype, total in rows:
        if ttype == "income":
            income_lines.append(f"  • {cat}: `${total:,.2f}`")
            total_income += total
        else:
            expense_lines.append(f"  • {cat}: `${total:,.2f}`")
            total_expense += total

    balance = total_income - total_expense
    emoji   = "📈" if balance >= 0 else "📉"

    text = f"📊 *Monthly Report — {month}*\n\n"
    if income_lines:
        text += f"💵 *Income: ${total_income:,.2f}*\n" + "\n".join(income_lines) + "\n\n"
    if expense_lines:
        text += f"💸 *Expenses: ${total_expense:,.2f}*\n" + "\n".join(expense_lines) + "\n\n"
    text += f"{emoji} *Net: ${balance:,.2f}*"

    await message.reply_text(text, parse_mode="Markdown")

async def callback_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user  = query.from_user
    lang  = await db.get_user_language(user.id)
    data  = query.data

    if data == "fn_lang":
        await query.message.edit_text(
            get_text("choose_language", lang),
            reply_markup=get_language_keyboard()
        )
    elif data.startswith("lang_"):
        new_lang = data[5:]
        if validator.is_valid_language(new_lang):
            await db.set_user_language(user.id, new_lang)
            await query.message.edit_text(
                get_text("language_set", new_lang),
                reply_markup=main_keyboard(new_lang)
            )
    elif data == "fn_menu":
        await query.message.edit_text(
            "💰 *Finance Tracker* — Choose an option:",
            parse_mode="Markdown",
            reply_markup=main_keyboard(lang)
        )
    elif data == "fn_balance":
        await _show_balance(query.message, user.id, lang)
    elif data == "fn_reports":
        await _show_report(query.message, user.id, lang)
    elif data == "fn_add_expense":
        ctx.user_data["fn_type"] = "expense"
        await query.message.edit_text(
            "➕ *Add Expense*\n\n"
            "Type: `amount description`\n"
            "Example: `50 coffee` or `200 groceries`\n\n"
            "Or choose a category:",
            parse_mode="Markdown",
            reply_markup=category_keyboard("expense")
        )
    elif data == "fn_add_income":
        ctx.user_data["fn_type"] = "income"
        await query.message.edit_text(
            "💵 *Add Income*\n\n"
            "Type: `amount description`\n"
            "Example: `1000 salary` or `500 freelance`",
            parse_mode="Markdown",
            reply_markup=category_keyboard("income")
        )
    elif data == "fn_currency":
        await query.message.edit_text(
            "💱 *Currency Converter*\n\n"
            "Type: `amount FROM TO`\n"
            "Example: `100 USD PKR` or `50 EUR USD`\n\n"
            f"Supported: {', '.join(CURRENCIES)}",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="fn_menu")
            ]])
        )
        ctx.user_data["fn_mode"] = "currency"
    elif data == "fn_help":
        await query.message.edit_text(
            "📖 Type `-50 coffee` to add expense\n"
            "Type `+1000 salary` to add income\n"
            "Use /report for monthly summary",
            reply_markup=main_keyboard(lang)
        )
    elif data.startswith("fncat_"):
        parts = data.split("_")
        if len(parts) >= 3:
            cat_type = parts[1]
            cat_idx  = int(parts[2])
            cats     = CATEGORIES.get(cat_type, [])
            if cat_idx < len(cats):
                ctx.user_data["fn_category"] = cats[cat_idx]
                ctx.user_data["fn_type"]     = cat_type
                await query.message.edit_text(
                    f"✅ Category: *{cats[cat_idx]}*\n\n"
                    f"Now type the amount and description:\n"
                    f"Example: `50 lunch`",
                    parse_mode="Markdown"
                )

async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    lang = await db.get_user_language(user.id)
    text = update.message.text.strip()

    # Currency conversion mode
    if ctx.user_data.get("fn_mode") == "currency":
        ctx.user_data.pop("fn_mode")
        await _handle_currency(update, text, lang)
        return

    # Quick add: -50 coffee or +1000 salary
    import re
    match = re.match(r'^([+-]?\d+(?:\.\d+)?)\s+(.+)$', text)
    if match:
        amount_str, desc = match.groups()
        amount = float(amount_str.lstrip("+"))
        ttype  = "income" if text.startswith("+") else "expense"
        cat    = ctx.user_data.pop("fn_category", "📦 Other")
        await _add_transaction(update, user.id, amount, ttype, desc, cat, lang)
        return

    # If in add mode
    fn_type = ctx.user_data.get("fn_type")
    if fn_type:
        try:
            parts  = text.split(None, 1)
            amount = float(parts[0])
            desc   = parts[1] if len(parts) > 1 else "No description"
            cat    = ctx.user_data.pop("fn_category", "📦 Other")
            ctx.user_data.pop("fn_type", None)
            await _add_transaction(update, user.id, amount, fn_type, desc, cat, lang)
        except (ValueError, IndexError):
            await update.message.reply_text(
                "❌ Invalid format. Try: `50 coffee` or `1000 salary`",
                parse_mode="Markdown"
            )
        return

    await update.message.reply_text(
        "💰 Use the menu or type `-50 coffee` to add an expense:",
        reply_markup=main_keyboard(lang)
    )

async def _add_transaction(update, user_id: int, amount: float,
                            ttype: str, desc: str, category: str, lang: str):
    async with aiosqlite.connect("finance_bot.db") as dbc:
        await dbc.execute(
            "INSERT INTO transactions (user_id, amount, type, description, category) VALUES (?,?,?,?,?)",
            (user_id, abs(amount), ttype, desc[:100], category)
        )
        await dbc.commit()

    emoji = "➕" if ttype == "expense" else "💵"
    sign  = "-" if ttype == "expense" else "+"
    await update.message.reply_text(
        f"{emoji} *Transaction Added!*\n\n"
        f"Type: {ttype.title()}\n"
        f"Amount: `{sign}${abs(amount):,.2f}`\n"
        f"Description: {desc}\n"
        f"Category: {category}",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ Add Another", callback_data=f"fn_add_{ttype}"),
            InlineKeyboardButton("📊 Report",      callback_data="fn_reports"),
        ]])
    )

async def _handle_currency(update, text: str, lang: str):
    import re
    match = re.match(r'^(\d+(?:\.\d+)?)\s+([A-Z]{3})\s+([A-Z]{3})$', text.upper())
    if not match:
        await update.message.reply_text(
            "❌ Format: `100 USD PKR`\n"
            f"Supported: {', '.join(CURRENCIES)}",
            parse_mode="Markdown"
        )
        return

    amount, from_cur, to_cur = match.groups()
    amount = float(amount)

    try:
        if EXCHANGE_RATE_KEY:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"https://v6.exchangerate-api.com/v6/{EXCHANGE_RATE_KEY}/pair/{from_cur}/{to_cur}/{amount}"
                ) as r:
                    data = await r.json()
                    converted = data.get("conversion_result", 0)
                    rate      = data.get("conversion_rate", 0)
        else:
            # Fallback static rates (approximate)
            rates = {"USD": 1, "EUR": 0.92, "GBP": 0.79, "PKR": 278, "SAR": 3.75,
                     "AED": 3.67, "CNY": 7.24, "RUB": 90, "INR": 83, "TRY": 32}
            usd_amount = amount / rates.get(from_cur, 1)
            converted  = usd_amount * rates.get(to_cur, 1)
            rate       = rates.get(to_cur, 1) / rates.get(from_cur, 1)

        await update.message.reply_text(
            f"💱 *Currency Conversion*\n\n"
            f"`{amount:,.2f} {from_cur}` = `{converted:,.2f} {to_cur}`\n\n"
            f"Rate: 1 {from_cur} = {rate:.4f} {to_cur}",
            parse_mode="Markdown"
        )
    except Exception as e:
        await update.message.reply_text(f"❌ Conversion failed: {str(e)[:100]}")


async def init_finance_tables():
    async with aiosqlite.connect("finance_bot.db") as dbc:
        await dbc.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER,
                amount      REAL,
                type        TEXT,
                description TEXT,
                category    TEXT DEFAULT 'Other',
                currency    TEXT DEFAULT 'USD',
                created_at  TEXT DEFAULT (datetime('now'))
            )
        """)
        await dbc.execute("""
            CREATE TABLE IF NOT EXISTS budgets (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER,
                category   TEXT,
                amount     REAL,
                period     TEXT DEFAULT 'monthly',
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await dbc.commit()


async def health_handler(request):
    return web.Response(text='{"status":"alive","bot":"finance"}',
                        content_type="application/json")

async def webhook_handler(request, application):
    from telegram import Update
    data   = await request.json()
    update = Update.de_json(data, application.bot)
    await application.process_update(update)
    return web.Response(text="OK")


async def main():
    await db.init()
    await init_finance_tables()

    app = Application.builder().token(BOT_TOKEN).build()

    await app.bot.set_my_commands([
        BotCommand("start",    "💰 Welcome & main menu"),
        BotCommand("balance",  "💵 Current balance"),
        BotCommand("report",   "📊 Monthly report"),
        BotCommand("language", "🌐 Change language"),
        BotCommand("help",     "📖 Help guide"),
        BotCommand("admin",    "⚙️ Admin panel"),
    ])

    app.add_handler(CommandHandler("start",    cmd_start))
    app.add_handler(CommandHandler("help",     cmd_help))
    app.add_handler(CommandHandler("balance",  cmd_balance))
    app.add_handler(CommandHandler("report",   cmd_report))
    app.add_handler(CommandHandler("language", cmd_language))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    attach_admin_handlers(app, db, OWNER_IDS, "Finance Tracker Bot")

    logger.info("💰 Finance Tracker Bot starting...")

    if WEBHOOK_URL:
        await app.initialize(); await app.start()
        await app.bot.set_webhook(
            url=WEBHOOK_URL.rstrip("/") + WEBHOOK_PATH,
            allowed_updates=Update.ALL_TYPES, drop_pending_updates=True
        )
        web_app = web.Application()
        web_app.router.add_get("/health", health_handler)
        web_app.router.add_get("/",       health_handler)
        web_app.router.add_post(WEBHOOK_PATH, lambda r: webhook_handler(r, app))
        runner = web.AppRunner(web_app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", PORT).start()
        try:
            await asyncio.Event().wait()
        finally:
            await app.stop(); await app.shutdown(); await runner.cleanup()
    else:
        await app.bot.delete_webhook(drop_pending_updates=True)
        await app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    asyncio.run(main())
