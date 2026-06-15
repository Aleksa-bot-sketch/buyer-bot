import os
import re
import json
import logging

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ===================== НАСТРОЙКИ =====================
# Все эти значения задаются через переменные окружения на Render.com

BOT_TOKEN = os.environ["BOT_TOKEN"]
BOT_USERNAME = os.environ["BOT_USERNAME"]            # без @, например propokupki_calc_bot
OWNER_CHAT_ID = int(os.environ["OWNER_CHAT_ID"])     # ваш личный chat_id
GROUP_CHAT_ID = int(os.environ["GROUP_CHAT_ID"])     # chat_id группы (отрицательное число)
GROUP_THREAD_ID = os.environ.get("GROUP_THREAD_ID")  # id топика (необязательно)
if GROUP_THREAD_ID:
    GROUP_THREAD_ID = int(GROUP_THREAD_ID)

WEBHOOK_URL = os.environ["WEBHOOK_URL"]              # например https://buyer-bot.onrender.com
PORT = int(os.environ.get("PORT", "10000"))

DATA_FILE = "data.json"

DEFAULT_SETTINGS = {
    "rate": 90,              # курс рубля за $1
    "commission_pct": 15,    # комиссия байера в %
    "min_commission": 10,    # минимальная комиссия в $
    "shipping_per_kg": 2700, # стоимость доставки за 1кг, в рублях
}


# ===================== ХРАНИЛИЩЕ =====================

def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "items": {},
        "next_id": 1,
        "settings": dict(DEFAULT_SETTINGS),
    }


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


data = load_data()

# Временное хранилище состояния оформления заказа (в памяти)
ORDER_STATES = {}


# ===================== ВСПОМОГАТЕЛЬНЫЕ =====================

PRICE_USD_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*\$")
PRICE_RUB_RE = re.compile(r"(\d[\d\s]*)\s*[₽рР]")


def extract_price_usd(text: str, settings: dict):
    """Пытается найти цену в долларах или рублях в тексте поста."""
    if not text:
        return None

    m = PRICE_USD_RE.search(text)
    if m:
        return float(m.group(1).replace(",", "."))

    m = PRICE_RUB_RE.search(text)
    if m:
        rub = float(m.group(1).replace(" ", ""))
        rate = settings.get("rate", DEFAULT_SETTINGS["rate"])
        if rate > 0:
            return round(rub / rate, 2)

    return None


def calc_total_rub(price_usd: float, settings: dict, weight_kg: float = 1.0):
    """Считает итоговую сумму в рублях для одного товара."""
    rate = settings["rate"]
    commission_pct = settings["commission_pct"]
    min_commission = settings["min_commission"]
    shipping_per_kg = settings["shipping_per_kg"]

    commission_usd = max(price_usd * commission_pct / 100, min_commission)
    shipping_rub = weight_kg * shipping_per_kg

    total_rub = round(price_usd * rate + commission_usd * rate + shipping_rub)
    return total_rub, commission_usd, shipping_rub


# ===================== КОМАНДЫ ДЛЯ ВЛАДЕЛЬЦА =====================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    args = context.args

    if args and args[0].startswith("order_"):
        await start_order(update, context, args[0])
        return

    if chat_id == OWNER_CHAT_ID:
        await update.message.reply_text(
            "👋 Привет! Я бот для публикации товаров.\n\n"
            "Просто отправь мне фото с описанием и ценой (в $ или ₽) — "
            "я опубликую пост в группу с кнопкой «🛒 Заказать».\n\n"
            "Команды:\n"
            "/setrate 95 — задать курс ₽ за $1\n"
            "/setcommission 15 — задать комиссию в %\n"
            "/setshipping 2700 — задать стоимость доставки за 1кг (₽)\n"
            "/settings — посмотреть текущие настройки"
        )
    else:
        await update.message.reply_text(
            "Привет! Чтобы заказать товар, нажмите кнопку «🛒 Заказать» "
            "под нужным постом в группе."
        )


async def cmd_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != OWNER_CHAT_ID:
        return
    s = data["settings"]
    await update.message.reply_text(
        "⚙️ Текущие настройки:\n"
        f"Курс: {s['rate']} ₽ за $1\n"
        f"Комиссия: {s['commission_pct']}%\n"
        f"Минимальная комиссия: ${s['min_commission']}\n"
        f"Доставка: {s['shipping_per_kg']} ₽/кг"
    )


async def cmd_setrate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != OWNER_CHAT_ID:
        return
    try:
        value = float(context.args[0])
    except (IndexError, ValueError):
        await update.message.reply_text("Используйте: /setrate 95")
        return
    data["settings"]["rate"] = value
    save_data(data)
    await update.message.reply_text(f"✅ Курс обновлён: {value} ₽ за $1")


async def cmd_setcommission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != OWNER_CHAT_ID:
        return
    try:
        value = float(context.args[0])
    except (IndexError, ValueError):
        await update.message.reply_text("Используйте: /setcommission 15")
        return
    data["settings"]["commission_pct"] = value
    save_data(data)
    await update.message.reply_text(f"✅ Комиссия обновлена: {value}%")


async def cmd_setshipping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != OWNER_CHAT_ID:
        return
    try:
        value = float(context.args[0])
    except (IndexError, ValueError):
        await update.message.reply_text("Используйте: /setshipping 2700")
        return
    data["settings"]["shipping_per_kg"] = value
    save_data(data)
    await update.message.reply_text(f"✅ Доставка обновлена: {value} ₽/кг")


# ===================== ПУБЛИКАЦИЯ ТОВАРА =====================

async def handle_owner_post(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.chat_id != OWNER_CHAT_ID:
        return

    caption = msg.caption or msg.text or ""
    price_usd = extract_price_usd(caption, data["settings"])

    item_id = data["next_id"]
    data["next_id"] += 1

    item = {"caption": caption, "price_usd": price_usd}

    if msg.photo:
        item["photo_id"] = msg.photo[-1].file_id

    data["items"][str(item_id)] = item
    save_data(data)

    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("🛒 Заказать", url=f"https://t.me/{BOT_USERNAME}?start=order_{item_id}")]]
    )

    send_kwargs = {}
    if GROUP_THREAD_ID:
        send_kwargs["message_thread_id"] = GROUP_THREAD_ID

    if msg.photo:
        await context.bot.send_photo(
            GROUP_CHAT_ID,
            photo=item["photo_id"],
            caption=caption,
            reply_markup=keyboard,
            **send_kwargs,
        )
    else:
        await context.bot.send_message(
            GROUP_CHAT_ID,
            caption,
            reply_markup=keyboard,
            **send_kwargs,
        )

    price_note = f", цена ${price_usd}" if price_usd else " (цена не распознана — укажите $ или ₽ в тексте)"
    await msg.reply_text(f"✅ Опубликовано в группу. ID товара: {item_id}{price_note}")


# ===================== ОФОРМЛЕНИЕ ЗАКАЗА =====================

async def start_order(update: Update, context: ContextTypes.DEFAULT_TYPE, start_arg: str):
    chat_id = update.effective_chat.id
    item_id = start_arg.split("_", 1)[1]
    item = data["items"].get(item_id)

    if not item:
        await update.message.reply_text("К сожалению, этот товар больше не доступен 😔")
        return

    ORDER_STATES[chat_id] = {"step": "size", "item_id": item_id}

    text = item["caption"] or "Товар"
    if item.get("price_usd"):
        text += f"\n\n💵 Цена: ${item['price_usd']}"

    if item.get("photo_id"):
        await context.bot.send_photo(chat_id, photo=item["photo_id"], caption=text)
    else:
        await update.message.reply_text(text)

    await context.bot.send_message(
        chat_id,
        "Напишите нужный размер / цвет (если не требуется — напишите «-»):",
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    state = ORDER_STATES.get(chat_id)
    if not state:
        return

    text = update.message.text.strip()

    if state["step"] == "size":
        state["size"] = text
        state["step"] = "city"
        await update.message.reply_text("Укажите город и адрес доставки:")
        return

    if state["step"] == "city":
        state["city"] = text
        item = data["items"][state["item_id"]]
        settings = data["settings"]

        price_usd = item.get("price_usd")

        if price_usd:
            total_rub, commission_usd, shipping_rub = calc_total_rub(price_usd, settings)
            price_block = (
                f"Цена товара: ${price_usd:.2f}\n"
                f"Комиссия: ${commission_usd:.2f}\n"
                f"Доставка: {shipping_rub:.0f} ₽\n"
                f"Итого: ~{total_rub:,} ₽".replace(",", " ")
            )
        else:
            price_block = "Цена товара не указана — рассчитайте вручную."

        user = update.effective_user
        username = f"@{user.username}" if user.username else user.first_name

        summary = (
            f"📦 Новый заказ (товар #{state['item_id']})\n\n"
            f"{item['caption']}\n\n"
            f"Размер/цвет: {state['size']}\n"
            f"Город/адрес: {state['city']}\n\n"
            f"{price_block}\n\n"
            f"Клиент: {username} (id {chat_id})"
        )

        await context.bot.send_message(OWNER_CHAT_ID, summary)
        await update.message.reply_text(
            "✅ Спасибо! Ваша заявка отправлена байеру — он свяжется с вами в ближайшее время."
        )
        del ORDER_STATES[chat_id]


# ===================== ЗАПУСК =====================

def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("settings", cmd_settings))
    app.add_handler(CommandHandler("setrate", cmd_setrate))
    app.add_handler(CommandHandler("setcommission", cmd_setcommission))
    app.add_handler(CommandHandler("setshipping", cmd_setshipping))

    # Сообщения от владельца (фото или текст без команд) — публикация товара
    app.add_handler(
        MessageHandler(
            filters.Chat(OWNER_CHAT_ID) & (filters.PHOTO | filters.TEXT) & ~filters.COMMAND,
            handle_owner_post,
        )
    )

    # Текстовые сообщения от клиентов — шаги оформления заказа
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    app.run_webhook(
        listen="0.0.0.0",
        port=PORT,
        url_path=BOT_TOKEN,
        webhook_url=f"{WEBHOOK_URL}/{BOT_TOKEN}",
    )


if __name__ == "__main__":
    main()
