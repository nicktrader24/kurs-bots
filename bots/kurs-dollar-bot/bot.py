#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Курс доллара — Telegram-бот @kurs_dollara_segodnya_bot."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html import escape

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}/"
HEALTH_FILE = "/tmp/kurs_dollara_health"
BOT_USERNAME = os.environ.get("BOT_USERNAME", "kurs_dollara_segodnya_bot").lstrip("@")
PARTNER_BOT = os.environ.get("PARTNER_BOT", "").lstrip("@")
ADMIN_IDS = {
    int(v) for v in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if v.isdigit()
}
DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
DB_PATH = os.path.join(DATA_DIR, "users.sqlite3")
MSK = timezone(timedelta(hours=3))
CBR_URL = "https://www.cbr-xml-daily.ru/daily_json.js"

COMMANDS = [
    {"command": "start", "description": "Курс доллара"},
    {"command": "price", "description": "Обновить курс"},
    {"command": "eur", "description": "Курс евро"},
    {"command": "cny", "description": "Курс юаня"},
    {"command": "convert", "description": "Конвертер валют"},
    {"command": "help", "description": "Справка"},
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("kurs-dollar-bot")

HELP_TEXT = (
    "ℹ️ <b>Курс доллара</b>\n\n"
    "Я показываю официальный курс доллара к рублю по ЦБ РФ, курс евро и юаня, "
    "динамику к вчерашнему дню и конвертер валют.\n\n"
    "Команды:\n"
    "/start — курс доллара\n"
    "/price — обновить курс\n"
    "/eur — курс евро\n"
    "/cny — курс юаня\n"
    "/convert — конвертер валют\n"
    "/help — эта справка"
)

CONVERT_STATE: set[int] = set()

POPULAR = ["USD", "EUR", "CNY", "GBP", "JPY", "KZT", "BYN", "UAH", "TRY", "CHF", "HKD", "AED", "PLN", "CZK"]


def http_json(url: str, timeout: float = 15, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": "KursDollaraBot/1.0 (Telegram bot)",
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


# --------------------------- КУРСЫ ЦБ ---------------------------

_cbr_cache = {"ts": 0.0, "data": None}


def fetch_cbr() -> dict:
    if time.time() - _cbr_cache["ts"] < 600 and _cbr_cache["data"]:
        return _cbr_cache["data"]
    data = http_json(CBR_URL, timeout=15)
    _cbr_cache["data"] = data
    _cbr_cache["ts"] = time.time()
    return data


def fmt_num(x: float, decimals: int = 4) -> str:
    s = f"{x:,.{decimals}f}"
    return s.replace(",", " ").replace(".", ",")


def cbr_date(data: dict) -> str:
    raw = str(data.get("Date", ""))
    try:
        d = datetime.fromisoformat(raw)
        return d.strftime("%d.%m.%Y")
    except Exception:  # noqa: BLE001
        return raw[:10]


def val(data: dict, code: str) -> dict | None:
    return (data.get("Valute") or {}).get(code)


def rate_line(data: dict, code: str) -> tuple[float, float]:
    v = val(data, code)
    if not v:
        raise KeyError(code)
    nominal = float(v.get("Nominal") or 1)
    return float(v["Value"]) / nominal, float(v["Previous"]) / nominal


def pct_change(value: float, previous: float) -> float:
    if not previous:
        return 0.0
    return (value - previous) / previous * 100.0


def arrow_for(pct: float) -> str:
    return "📈" if pct >= 0 else "📉"


def build_usd_text() -> str:
    data = fetch_cbr()
    usd, usd_prev = rate_line(data, "USD")
    pct = pct_change(usd, usd_prev)
    sign = "+" if pct >= 0 else ""
    d = cbr_date(data)
    lines = [
        "💵 <b>Курс доллара к рублю</b>",
        "",
        f"<b>1 USD = {fmt_num(usd, 4)} ₽</b>",
        f"Вчера: {fmt_num(usd_prev, 4)} ₽ · {arrow_for(pct)} {sign}{fmt_num(pct, 2)}%",
        "",
    ]
    for code, emoji, title in (("EUR", "🇪🇺", "Евро"), ("CNY", "🇨🇳", "Юань")):
        try:
            v, p = rate_line(data, code)
            pp = pct_change(v, p)
            lines.append(f"{emoji} {title} ({code}): <b>{fmt_num(v, 4)} ₽</b> · {arrow_for(pp)} {"+" if pp >= 0 else ""}{fmt_num(pp, 2)}%")
        except Exception:  # noqa: BLE001
            pass
    lines += ["", f"📅 Курс ЦБ РФ на {d}", f"🕐 Обновлено: {datetime.now(MSK).strftime('%H:%M')} МСК"]
    if PARTNER_BOT:
        lines.append(f"₿ Курс биткоина: @{PARTNER_BOT}")
    return "\n".join(lines)


def build_currency_text(code: str, title: str, emoji: str) -> str:
    data = fetch_cbr()
    v, p = rate_line(data, code)
    pct = pct_change(v, p)
    sign = "+" if pct >= 0 else ""
    return (
        f"{emoji} <b>Курс {title} ({code}) к рублю</b>\n\n"
        f"<b>1 {code} = {fmt_num(v, 4)} ₽</b>\n"
        f"Вчера: {fmt_num(p, 4)} ₽ · {arrow_for(pct)} {sign}{fmt_num(pct, 2)}%\n\n"
        f"📅 Курс ЦБ РФ на {cbr_date(data)}"
    )


def build_all_text() -> str:
    data = fetch_cbr()
    valute = data.get("Valute") or {}
    lines = [f"📋 <b>Курсы валют ЦБ РФ на {cbr_date(data)}</b>", ""]
    seen = set()
    for code in POPULAR:
        v = valute.get(code)
        if not v:
            continue
        seen.add(code)
        nominal = float(v.get("Nominal") or 1)
        value = float(v["Value"])
        prev = float(v.get("Previous") or value)
        pct = pct_change(value, prev)
        nm = f"{int(nominal)} " if nominal != 1 else ""
        lines.append(f"• {nm}{code} — {fmt_num(value, 4)} ₽ · {"+" if pct >= 0 else ""}{fmt_num(pct, 2)}%")
    rest = sorted(k for k in valute if k not in seen)
    if rest:
        lines += ["", "<b>Остальные валюты:</b>"]
        for code in rest:
            v = valute[code]
            nominal = float(v.get("Nominal") or 1)
            nm = f"{int(nominal)} " if nominal != 1 else ""
            lines.append(f"• {nm}{code} — {fmt_num(float(v['Value']), 4)} ₽")
    return "\n".join(lines)


# --------------------------- КЛАВИАТУРЫ ---------------------------


def kb_main() -> dict:
    rows = [
        [{"text": "🔄 Обновить курс", "callback_data": "menu"}],
        [{"text": "💶 Курс евро", "callback_data": "eur"}, {"text": "🇨🇳 Курс юаня", "callback_data": "cny"}],
        [{"text": "💱 Конвертер валют", "callback_data": "convert"}],
        [{"text": "📋 Все курсы валют", "callback_data": "all"}],
        [{"text": "ℹ️ Справка", "callback_data": "help"}],
    ]
    if PARTNER_BOT:
        rows.append([{"text": "₿ Курс биткоина", "url": f"https://t.me/{PARTNER_BOT}"}])
    return {"inline_keyboard": rows}


def kb_back() -> dict:
    return {"inline_keyboard": [[{"text": "⬅️ К курсу доллара", "callback_data": "menu"}]]}


def kb_convert_cancel() -> dict:
    return {"inline_keyboard": [[{"text": "❌ Отмена", "callback_data": "menu"}]]}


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


def send_main(chat_id: int, message_id: int | None = None) -> None:
    try:
        text = build_usd_text()
    except Exception as exc:  # noqa: BLE001
        log.error("cbr fetch failed: %s", exc)
        text = "⚠️ Не удалось получить курс. Попробуй ещё раз через минуту."
    edit_or_send(chat_id, message_id, text, kb_main())


def send_currency(chat_id: int, message_id: int | None, code: str, title: str, emoji: str) -> None:
    try:
        text = build_currency_text(code, title, emoji)
    except Exception as exc:  # noqa: BLE001
        log.error("currency fetch failed: %s", exc)
        text = "⚠️ Не удалось получить курс. Попробуй ещё раз через минуту."
    edit_or_send(chat_id, message_id, text, kb_back())


def send_all(chat_id: int, message_id: int | None = None) -> None:
    try:
        text = build_all_text()
    except Exception as exc:  # noqa: BLE001
        log.error("all fetch failed: %s", exc)
        text = "⚠️ Не удалось получить курсы. Попробуй ещё раз через минуту."
    edit_or_send(chat_id, message_id, text, kb_back())


def parse_amount(text: str) -> float | None:
    t = text.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    for token in ("$", "₽", "руб.", "руб", "rub", "usd", "eur", "cny"):
        t = t.replace(token, "").replace(token.upper(), "")
    try:
        v = float(t)
    except ValueError:
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return v


def start_convert(chat_id: int, user_id: int) -> None:
    CONVERT_STATE.add(user_id)
    tg(
        "sendMessage",
        chat_id=chat_id,
        text="💱 <b>Конвертер валют</b>\n\nВведи сумму в долларах — например: 100",
        parse_mode="HTML",
        reply_markup=kb_convert_cancel(),
    )


def do_convert(chat_id: int, user_id: int, text: str) -> None:
    amount = parse_amount(text)
    if amount is None or amount <= 0:
        tg("sendMessage", chat_id=chat_id, text="❌ Нужно число больше нуля. Например: 100", parse_mode="HTML")
        return
    try:
        data = fetch_cbr()
        usd, _ = rate_line(data, "USD")
    except Exception as exc:  # noqa: BLE001
        log.error("convert fetch failed: %s", exc)
        tg("sendMessage", chat_id=chat_id, text="⚠️ Не удалось получить курс. Попробуй ещё раз.")
        return
    CONVERT_STATE.discard(user_id)
    rub = amount * usd
    back = amount / usd if usd else 0
    tg(
        "sendMessage",
        chat_id=chat_id,
        text=(
            "💱 <b>Конвертер валют</b>\n\n"
            f"<b>{fmt_num(amount, 2)} $ = {fmt_num(rub, 2)} ₽</b>\n"
            f"{fmt_num(amount, 2)} ₽ = {fmt_num(back, 4)} $\n\n"
            f"По курсу ЦБ РФ: 1 $ = {fmt_num(usd, 4)} ₽"
        ),
        parse_mode="HTML",
        reply_markup=kb_main(),
    )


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
        CONVERT_STATE.discard(user_id) if user_id else None
        send_main(chat_id)
    elif command == "/eur":
        send_currency(chat_id, None, "EUR", "евро", "💶")
    elif command == "/cny":
        send_currency(chat_id, None, "CNY", "юаня", "🇨🇳")
    elif command == "/all":
        send_all(chat_id)
    elif command == "/convert":
        if user_id:
            start_convert(chat_id, user_id)
    elif command in ("/help", "/info"):
        tg("sendMessage", chat_id=chat_id, text=HELP_TEXT, parse_mode="HTML", reply_markup=kb_main())
    elif command == "/admin":
        if is_admin(user_id):
            tg("sendMessage", chat_id=chat_id, text=admin_stats_text(), parse_mode="HTML")
        else:
            tg("sendMessage", chat_id=chat_id, text="⛔ Команда только для администратора.")
    elif user_id in CONVERT_STATE and not command:
        do_convert(chat_id, user_id, text)
    else:
        tg(
            "sendMessage",
            chat_id=chat_id,
            text="🤔 Не понял команду. Напиши /price — покажу курс доллара.",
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

    if data == "menu":
        CONVERT_STATE.discard(user_id)
        send_main(chat_id, message_id)
    elif data == "eur":
        send_currency(chat_id, message_id, "EUR", "евро", "💶")
    elif data == "cny":
        send_currency(chat_id, message_id, "CNY", "юаня", "🇨🇳")
    elif data == "all":
        send_all(chat_id, message_id)
    elif data == "convert":
        start_convert(chat_id, user_id)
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
