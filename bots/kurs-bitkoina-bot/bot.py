#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Курс биткоина — Telegram-бот @kurs_bitkoina_bot."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html import escape

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}/"
HEALTH_FILE = "/tmp/btc_kurs_health"
BOT_USERNAME = os.environ.get("BOT_USERNAME", "kurs_bitkoina_bot").lstrip("@")
PARTNER_BOT = os.environ.get("PARTNER_BOT", "").lstrip("@")
ADMIN_IDS = {
    int(v) for v in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if v.isdigit()
}
DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
DB_PATH = os.path.join(DATA_DIR, "users.sqlite3")
MSK = timezone(timedelta(hours=3))

BINANCE_TICKER = "https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT"
BINANCE_MANY = "https://api.binance.com/api/v3/ticker/24hr?symbols="
CBR_URL = "https://www.cbr-xml-daily.ru/daily_json.js"

TOP = [
    ("BTC", "Bitcoin", "BTCUSDT"),
    ("ETH", "Ethereum", "ETHUSDT"),
    ("TON", "Toncoin", "TONUSDT"),
    ("SOL", "Solana", "SOLUSDT"),
    ("BNB", "BNB", "BNBUSDT"),
    ("XRP", "XRP", "XRPUSDT"),
    ("DOGE", "Dogecoin", "DOGEUSDT"),
]

COMMANDS = [
    {"command": "start", "description": "Курс биткоина"},
    {"command": "price", "description": "Обновить курс"},
    {"command": "top", "description": "Топ криптовалют"},
    {"command": "help", "description": "Справка"},
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("kurs-bitkoina-bot")

HELP_TEXT = (
    "ℹ️ <b>Курс биткоина</b>\n\n"
    "Я показываю курс биткоина в долларах (Binance) и в рублях по курсу ЦБ РФ, "
    "изменение за 24 часа, максимум и минимум.\n\n"
    "Команды:\n"
    "/start — курс биткоина\n"
    "/price — обновить курс\n"
    "/top — топ криптовалют\n"
    "/help — эта справка"
)


def http_json(url: str, timeout: float = 15, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": "KursBitkoinaBot/1.0 (Telegram bot)",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def tg(method: str, *, http_timeout: float = 30, **params):
    try:
        result = http_json(API + method, timeout=http_timeout, payload=params)
        if not result.get("ok"):
            log.error("Telegram %s: %s", method, result)
        return result
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        log.error("Telegram %s failed: HTTP %s %s", method, exc.code, body)
        return {"ok": False, "error": str(exc), "description": body}
    except Exception as exc:  # noqa: BLE001
        log.error("Telegram %s failed: %s", method, type(exc).__name__)
        return {"ok": False, "error": str(exc)}


def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = db_connect()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                source TEXT,
                first_seen INTEGER NOT NULL,
                last_seen INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_users_seen ON users(last_seen);
            """
        )
        conn.commit()
    finally:
        conn.close()


def is_admin(user_id: int | None) -> bool:
    return bool(user_id) and int(user_id) in ADMIN_IDS


def resolve_source(payload: str | None) -> str | None:
    payload = (payload or "").strip()
    if not payload:
        return None
    if payload.startswith("ref_"):
        return "referral"
    if payload.startswith("s_"):
        tag = payload[2:].strip()[:24]
        return f"s_{tag}" if tag else f"organic@{BOT_USERNAME}"
    return f"organic@{BOT_USERNAME}"


def register_user(user: dict, source_hint: str | None = None):
    user_id = int(user["id"])
    now = int(time.time())
    username = (user.get("username") or "").strip() or None
    first_name = (user.get("first_name") or "").strip() or None
    last_name = (user.get("last_name") or "").strip() or None
    conn = db_connect()
    try:
        row = conn.execute("SELECT source FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            source = source_hint or f"organic@{BOT_USERNAME}"
            conn.execute(
                "INSERT INTO users (user_id, username, first_name, last_name, source, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, username, first_name, last_name, source, now, now),
            )
            is_new = True
        else:
            source = source_hint or row["source"] or f"organic@{BOT_USERNAME}"
            conn.execute(
                "UPDATE users SET username=?, first_name=?, last_name=?, last_seen=?, source=? WHERE user_id=?",
                (username, first_name, last_name, now, source, user_id),
            )
            is_new = False
        total = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        conn.commit()
        return is_new, total, source
    finally:
        conn.close()


def announce_new_user(user: dict, source: str, total: int) -> None:
    if not ADMIN_IDS:
        return
    name = escape(str(user.get("first_name") or "—"))
    username = user.get("username")
    username_part = f" (@{escape(str(username))})" if username else ""
    text = (
        "🆕 <b>Новый подписчик</b>\n\n"
        f"👤 {name}{username_part}\n"
        f"🆔 <code>{int(user['id'])}</code>\n"
        f"🔗 Источник: <code>{escape(str(source))}</code>\n"
        f"👥 Всего пользователей: <b>{total}</b>"
    )
    for admin_id in sorted(ADMIN_IDS):
        if admin_id == int(user["id"]):
            continue
        tg("sendMessage", chat_id=admin_id, text=text, parse_mode="HTML")


def admin_stats_text() -> str:
    now = int(time.time())
    day_start = int(datetime.now(MSK).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    conn = db_connect()
    try:
        total = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        today = int(conn.execute("SELECT COUNT(*) FROM users WHERE first_seen >= ?", (day_start,)).fetchone()[0])
        week = int(conn.execute("SELECT COUNT(*) FROM users WHERE first_seen >= ?", (now - 7 * 86400,)).fetchone()[0])
        sources = conn.execute(
            "SELECT source, COUNT(*) AS c FROM users GROUP BY source ORDER BY c DESC LIMIT 15"
        ).fetchall()
    finally:
        conn.close()
    lines = ["🛠 <b>Админка</b>", "", f"👥 Всего: <b>{total}</b>", f"🆕 Сегодня: <b>{today}</b>", f"📈 За 7 дней: <b>{week}</b>"]
    if sources:
        lines += ["", "🔗 <b>Источники:</b>"]
        for row in sources:
            lines.append(f"• <code>{escape(str(row['source'] or '—'))}</code> — {int(row['c'])}")
    return "\n".join(lines)


# --------------------------- КУРС ---------------------------

_cache: dict = {"btc_ts": 0.0, "btc": None, "cbr_ts": 0.0, "cbr": None}


def fetch_btc() -> dict:
    if time.time() - _cache["btc_ts"] < 20 and _cache["btc"]:
        return _cache["btc"]
    data = http_json(BINANCE_TICKER, timeout=15)
    _cache["btc"] = data
    _cache["btc_ts"] = time.time()
    return data


def fetch_usd_rub() -> float:
    if time.time() - _cache["cbr_ts"] < 3600 and _cache["cbr"]:
        return _cache["cbr"]
    data = http_json(CBR_URL, timeout=15)
    value = float(data["Valute"]["USD"]["Value"]) / float(data["Valute"]["USD"].get("Nominal", 1) or 1)
    _cache["cbr"] = value
    _cache["cbr_ts"] = time.time()
    return value


def fmt_num(x: float, decimals: int = 2) -> str:
    s = f"{x:,.{decimals}f}"
    return s.replace(",", " ").replace(".", ",")


def fmt_price(x: float) -> str:
    if x >= 1000:
        return fmt_num(x, 2)
    if x >= 1:
        return fmt_num(x, 4).rstrip("0").rstrip(",")
    return fmt_num(x, 8).rstrip("0").rstrip(",")


def build_price_text() -> str:
    btc = fetch_btc()
    usd_rub = fetch_usd_rub()
    last = float(btc["lastPrice"])
    pct = float(btc["priceChangePercent"])
    high = float(btc["highPrice"])
    low = float(btc["lowPrice"])
    rub = last * usd_rub
    arrow = "📈" if pct >= 0 else "📉"
    sign = "+" if pct >= 0 else ""
    now = datetime.now(MSK).strftime("%d.%m.%Y %H:%M")
    lines = [
        "₿ <b>Курс биткоина</b>",
        "",
        f"💰 <b>{fmt_num(last, 2)} $</b> · BTC/USD",
        f"🇷🇺 <b>{fmt_num(rub, 0)} ₽</b> · BTC/RUB",
        f"{arrow} За 24 часа: <b>{sign}{fmt_num(pct, 2)}%</b>",
        f"📊 Диапазон 24ч: {fmt_price(low)} — {fmt_price(high)} $",
        f"💱 USD/RUB ЦБ: {fmt_num(usd_rub, 4)} ₽",
        "",
        f"🕐 {now} МСК · источник: Binance, ЦБ РФ",
    ]
    if PARTNER_BOT:
        lines.append(f"💵 Курс доллара: @{PARTNER_BOT}")
    return "\n".join(lines)


def build_top_text() -> str:
    symbols = json.dumps([t[2] for t in TOP], separators=(",", ":"))
    url = BINANCE_MANY + urllib.parse.quote(symbols)
    data = http_json(url, timeout=20)
    by_sym = {d.get("symbol"): d for d in data} if isinstance(data, list) else {}
    lines = ["🪙 <b>Топ криптовалют</b>", ""]
    for i, (sym, name, pair) in enumerate(TOP, 1):
        d = by_sym.get(pair)
        if not d:
            continue
        last = float(d["lastPrice"])
        pct = float(d["priceChangePercent"])
        sign = "+" if pct >= 0 else ""
        lines.append(f"{i}. <b>{name} ({sym})</b> — {fmt_price(last)} $ · {sign}{fmt_num(pct, 2)}%")
    lines += ["", "🕐 Обновлено: " + datetime.now(MSK).strftime("%H:%M") + " МСК", "Источник: Binance"]
    return "\n".join(lines)


# --------------------------- КЛАВИАТУРЫ ---------------------------


def kb_main() -> dict:
    rows = [
        [{"text": "🔄 Обновить курс", "callback_data": "price:refresh"}],
        [{"text": "🪙 Топ криптовалют", "callback_data": "top"}],
        [{"text": "ℹ️ Справка", "callback_data": "help"}],
    ]
    if PARTNER_BOT:
        rows.append([{"text": "💵 Курс доллара", "url": f"https://t.me/{PARTNER_BOT}"}])
    return {"inline_keyboard": rows}


def kb_back() -> dict:
    return {"inline_keyboard": [[{"text": "⬅️ К курсу биткоина", "callback_data": "menu"}]]}


def edit_or_send(chat_id: int, message_id: int | None, text: str, reply_markup: dict | None = None) -> None:
    if message_id:
        res = tg(
            "editMessageText",
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
        if res.get("ok"):
            return
        if "message is not modified" in str(res.get("description", "")).lower():
            return
    tg(
        "sendMessage",
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        reply_markup=reply_markup,
        disable_web_page_preview=True,
    )


def send_price(chat_id: int, message_id: int | None = None) -> None:
    try:
        text = build_price_text()
    except Exception as exc:  # noqa: BLE001
        log.error("price fetch failed: %s", exc)
        text = "⚠️ Не удалось получить курс. Попробуй ещё раз через минуту."
    edit_or_send(chat_id, message_id, text, kb_main())


def send_top(chat_id: int, message_id: int | None = None) -> None:
    try:
        text = build_top_text()
    except Exception as exc:  # noqa: BLE001
        log.error("top fetch failed: %s", exc)
        text = "⚠️ Не удалось получить список монет. Попробуй ещё раз через минуту."
    edit_or_send(chat_id, message_id, text, kb_back())


# --------------------------- ОБРАБОТКА ---------------------------


def handle_message(message: dict) -> None:
    chat_id = message.get("chat", {}).get("id")
    if chat_id is None:
        return
    user = message.get("from") or {}
    user_id = user.get("id")
    text = (message.get("text") or "").strip()
    if not text:
        return
    command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""

    payload = ""
    if command == "/start" and len(text.split(maxsplit=1)) > 1:
        payload = text.split(maxsplit=1)[1].strip()
    source_hint = resolve_source(payload) if payload else None

    if user_id:
        is_new, total, source = register_user(user, source_hint)
        if is_new and command == "/start":
            announce_new_user(user, source, total)

    if command in ("/start", "/price", "/kurs"):
        send_price(chat_id)
    elif command == "/top":
        send_top(chat_id)
    elif command in ("/help", "/info"):
        tg("sendMessage", chat_id=chat_id, text=HELP_TEXT, parse_mode="HTML", reply_markup=kb_main())
    elif command == "/admin":
        if is_admin(user_id):
            tg("sendMessage", chat_id=chat_id, text=admin_stats_text(), parse_mode="HTML")
        else:
            tg("sendMessage", chat_id=chat_id, text="⛔ Команда только для администратора.")
    else:
        tg(
            "sendMessage",
            chat_id=chat_id,
            text="🤔 Не понял команду. Напиши /price — покажу курс биткоина.",
            parse_mode="HTML",
            reply_markup=kb_main(),
        )


def handle_callback(callback: dict) -> None:
    cb_id = callback.get("id")
    msg = callback.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    message_id = msg.get("message_id")
    user = callback.get("from") or {}
    user_id = user.get("id")
    data = callback.get("data") or ""

    if cb_id:
        tg("answerCallbackQuery", callback_query_id=cb_id)
    if chat_id is None or user_id is None:
        return
    register_user(user)

    if data in ("price:refresh", "menu"):
        send_price(chat_id, message_id)
    elif data == "top":
        send_top(chat_id, message_id)
    elif data == "help":
        edit_or_send(chat_id, message_id, HELP_TEXT, kb_back())


def handle_update(update: dict) -> None:
    if "message" in update:
        handle_message(update["message"])
    elif "callback_query" in update:
        handle_callback(update["callback_query"])


def touch_health() -> None:
    try:
        with open(HEALTH_FILE, "w", encoding="utf-8") as fh:
            fh.write(str(int(time.time())))
    except OSError:
        pass


def configure_commands() -> None:
    tg("setMyCommands", commands=COMMANDS)


def main() -> None:
    global BOT_USERNAME
    if not TOKEN:
        raise SystemExit("BOT_TOKEN is not set")
    me = tg("getMe", http_timeout=20)
    if me.get("ok"):
        r = me["result"]
        BOT_USERNAME = (r.get("username") or BOT_USERNAME).lstrip("@")
        log.info("started as @%s (%s)", r.get("username"), r.get("first_name"))
    init_db()
    configure_commands()
    tg("deleteWebhook", drop_pending_updates=False)
    offset = 0
    while True:
        touch_health()
        try:
            response = tg(
                "getUpdates",
                http_timeout=40,
                offset=offset,
                timeout=25,
                allowed_updates=["message", "callback_query"],
            )
            if not response.get("ok"):
                time.sleep(3)
                continue
            for update in response.get("result", []):
                offset = max(offset, int(update.get("update_id", 0)) + 1)
                try:
                    handle_update(update)
                except Exception:  # noqa: BLE001
                    log.exception("Failed to handle update")
        except KeyboardInterrupt:
            break
        except Exception:  # noqa: BLE001
            log.exception("Polling failed")
            time.sleep(3)


if __name__ == "__main__":
    main()
