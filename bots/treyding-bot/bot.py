#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Трейдинг для начинающих — обучающий Telegram-бот (@treyding_dlya_novichkov_bot)."""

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

from content import (
    ABOUT_TEXT,
    CALC_BAD_NUMBER,
    CALC_BAD_TAKE,
    CALC_CANCELLED,
    CALC_ENTRY,
    CALC_INTRO,
    CALC_RISK_PCT,
    CALC_STOP,
    CALC_TAKE,
    GLOSSARY,
    GLOSSARY_MENU,
    HELP_TEXT,
    LESSONS,
    MENU_TEXT,
    START_TEXT,
)

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}/"
HEALTH_FILE = "/tmp/treyding_health"
BOT_USERNAME = os.environ.get("BOT_USERNAME", "treyding_dlya_novichkov_bot").lstrip("@")
ADMIN_IDS = {
    int(value)
    for value in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",")
    if value.isdigit()
}
DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
DB_PATH = os.path.join(DATA_DIR, "users.sqlite3")
MSK = timezone(timedelta(hours=3))

COMMANDS = [
    {"command": "start", "description": "Начать обучение"},
    {"command": "lessons", "description": "Шаги с нуля — 9 уроков"},
    {"command": "glossary", "description": "Словарь терминов"},
    {"command": "calc", "description": "Риск-калькулятор"},
    {"command": "help", "description": "Помощь"},
    {"command": "id", "description": "Узнать свой Telegram ID"},
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("treyding-bot")

# Риск-калькулятор: состояние диалога по user_id (в памяти)
CALC_STATE: dict[int, dict] = {}


def http_json(url: str, timeout: float = 15, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": "TreydingDlyaNachinayushchihBot/1.0 (Telegram bot)",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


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
            CREATE TABLE IF NOT EXISTS admins (
                user_id INTEGER PRIMARY KEY,
                added_at INTEGER NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def is_admin(user_id: int | None) -> bool:
    return bool(user_id) and int(user_id) in ADMIN_IDS


def load_admins() -> None:
    """Админы из БД — источник истины. При первом запуске сеем их из ADMIN_IDS."""
    conn = db_connect()
    try:
        rows = conn.execute("SELECT user_id FROM admins").fetchall()
        if rows:
            ADMIN_IDS.clear()
            for row in rows:
                ADMIN_IDS.add(int(row["user_id"]))
        else:
            now = int(time.time())
            for admin_id in sorted(ADMIN_IDS):
                conn.execute(
                    "INSERT OR IGNORE INTO admins (user_id, added_at) VALUES (?, ?)",
                    (admin_id, now),
                )
            conn.commit()
    finally:
        conn.close()


def add_admin(user_id: int) -> None:
    ADMIN_IDS.add(int(user_id))
    conn = db_connect()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO admins (user_id, added_at) VALUES (?, ?)",
            (int(user_id), int(time.time())),
        )
        conn.commit()
    finally:
        conn.close()


def remove_admin(user_id: int) -> None:
    ADMIN_IDS.discard(int(user_id))
    conn = db_connect()
    try:
        conn.execute("DELETE FROM admins WHERE user_id = ?", (int(user_id),))
        conn.commit()
    finally:
        conn.close()


def find_user_id_by_username(username: str) -> int | None:
    conn = db_connect()
    try:
        row = conn.execute(
            "SELECT user_id FROM users WHERE lower(username) = lower(?)", (username.lstrip("@"),)
        ).fetchone()
        return int(row["user_id"]) if row else None
    finally:
        conn.close()


def admin_list_text() -> str:
    conn = db_connect()
    try:
        rows = conn.execute(
            "SELECT a.user_id, u.username, u.first_name FROM admins a "
            "LEFT JOIN users u ON u.user_id = a.user_id ORDER BY a.added_at, a.user_id"
        ).fetchall()
    finally:
        conn.close()
    lines = ["👮 <b>Администраторы</b>", ""]
    for r in rows:
        un = f"@{escape(r['username'])}" if r["username"] else "—"
        nm = escape(r["first_name"] or "—")
        lines.append(f"• <code>{int(r['user_id'])}</code> — {nm} ({un})")
    if not rows:
        lines.append("(пока никого)")
    lines += [
        "",
        "Добавить: <code>/addadmin ID</code> или <code>/addadmin @username</code>",
        "Убрать: <code>/deladmin ID</code>",
    ]
    return "\n".join(lines)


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
                "UPDATE users SET username = ?, first_name = ?, last_name = ?, last_seen = ?, source = ? "
                "WHERE user_id = ?",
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
    markup = {
        "inline_keyboard": [
            [{"text": "👤 Открыть профиль", "url": f"tg://user?id={int(user['id'])}"}]
        ]
    }
    sent = 0
    for admin_id in sorted(ADMIN_IDS):
        if admin_id == int(user["id"]):
            continue
        res = tg(
            "sendMessage",
            chat_id=admin_id,
            text=text,
            parse_mode="HTML",
            reply_markup=markup,
        )
        if res.get("ok"):
            sent += 1
    log.info("new-user notification: sent %s admins", sent)


# --------------------------- КЛАВИАТУРЫ ---------------------------


def kb_menu() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "📚 Шаги с нуля — 9 уроков", "callback_data": "lesson:1"}],
            [{"text": "📖 Словарь терминов", "callback_data": "glossary"}],
            [{"text": "🧮 Риск-калькулятор", "callback_data": "calc:start"}],
            [{"text": "ℹ️ О боте", "callback_data": "about"}],
        ]
    }


def kb_back_menu() -> dict:
    return {"inline_keyboard": [[{"text": "🏠 В меню", "callback_data": "menu"}]]}


def kb_lesson(idx: int) -> dict:
    rows = []
    nav = []
    if idx > 1:
        nav.append({"text": "⬅️ Назад", "callback_data": f"lesson:{idx - 1}"})
    if idx < len(LESSONS):
        nav.append({"text": f"Дальше {idx + 1}/9 ➡️", "callback_data": f"lesson:{idx + 1}"})
    else:
        nav.append({"text": "🔄 Пройти заново", "callback_data": "lesson:1"})
    rows.append(nav)
    rows.append(
        [
            {"text": "📖 Словарь", "callback_data": "glossary"},
            {"text": "🧮 Калькулятор", "callback_data": "calc:start"},
        ]
    )
    rows.append([{"text": "🏠 В меню", "callback_data": "menu"}])
    return {"inline_keyboard": rows}


def kb_glossary() -> dict:
    rows = []
    for key, cat in GLOSSARY.items():
        rows.append([{"text": cat["title"], "callback_data": f"gloss:{key}"}])
    rows.append([{"text": "🏠 В меню", "callback_data": "menu"}])
    return {"inline_keyboard": rows}


def kb_glossary_back() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "⬅️ К разделам словаря", "callback_data": "glossary"}],
            [{"text": "🏠 В меню", "callback_data": "menu"}],
        ]
    }


def kb_calc_cancel() -> dict:
    return {"inline_keyboard": [[{"text": "❌ Отмена", "callback_data": "calc:cancel"}]]}


def kb_after_calc() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "🔁 Пересчитать", "callback_data": "calc:start"}],
            [{"text": "🏠 В меню", "callback_data": "menu"}],
        ]
    }


def glossary_text(key: str) -> str:
    cat = GLOSSARY[key]
    lines = [f"📖 <b>{cat['title']}</b>", ""]
    for term, definition in cat["items"]:
        lines.append(f"• <b>{escape(term)}</b> — {escape(definition)}")
    return "\n".join(lines)


# --------------------------- ОТПРАВКА ---------------------------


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


def send_lesson(chat_id: int, idx: int, message_id: int | None = None) -> None:
    if not (1 <= idx <= len(LESSONS)):
        idx = 1
    edit_or_send(chat_id, message_id, LESSONS[idx - 1]["text"], kb_lesson(idx))


# --------------------------- РИСК-КАЛЬКУЛЯТОР ---------------------------


def _parse_num(text: str) -> float | None:
    t = text.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    for token in ("$", "₽", "руб.", "руб", "rub", "usd", "€"):
        t = t.replace(token, "").replace(token.upper(), "")
    try:
        value = float(t)
    except ValueError:
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _fmt(x: float) -> str:
    ax = abs(x)
    if ax >= 1000:
        return f"{x:,.2f}".replace(",", " ")
    if ax >= 1:
        return f"{x:.4f}".rstrip("0").rstrip(".")
    if ax == 0:
        return "0"
    return f"{x:.8f}".rstrip("0").rstrip(".")


def show_calc_start(chat_id: int, user_id: int) -> None:
    CALC_STATE[user_id] = {"step": "deposit"}
    tg(
        "sendMessage",
        chat_id=chat_id,
        text=CALC_INTRO,
        parse_mode="HTML",
        reply_markup=kb_calc_cancel(),
    )


def calc_result_text(st: dict) -> str:
    deposit = st["deposit"]
    risk_pct = st["risk_pct"]
    entry = st["entry"]
    stop = st["stop"]
    tp = st.get("tp")

    risk_money = deposit * risk_pct / 100.0
    dist = abs(entry - stop)
    qty = risk_money / dist
    value = qty * entry
    is_long = stop < entry
    side = "ЛОНГ (покупка)" if is_long else "ШОРТ (продажа)"
    stop_pct = (stop - entry) / entry * 100.0

    lines = [
        "🧮 <b>Результат расчёта</b>",
        "",
        f"Депозит: <b>{_fmt(deposit)}</b>",
        f"Риск на сделку: <b>{_fmt(risk_pct)}% = {_fmt(risk_money)}</b>",
        f"Направление: <b>{side}</b>",
        "",
        f"Вход: <b>{_fmt(entry)}</b>",
        f"Стоп-лосс: <b>{_fmt(stop)}</b> ({stop_pct:+.2f}% от входа)",
    ]
    if tp:
        tp_pct = (tp - entry) / entry * 100.0
        lines.append(f"Тейк-профит: <b>{_fmt(tp)}</b> ({tp_pct:+.2f}% от входа)")
    lines += [
        "",
        f"📌 Размер позиции: <b>{_fmt(qty)} ед.</b>",
        f"💰 Объём позиции: <b>{_fmt(value)}</b>",
        f"📉 Максимальный убыток: <b>{_fmt(risk_money)}</b> ({_fmt(risk_pct)}% депозита)",
    ]
    if tp:
        profit = qty * abs(tp - entry)
        rr = abs(tp - entry) / dist
        lines.append(f"📈 Прибыль у тейк-профита: <b>{_fmt(profit)}</b>")
        lines.append(f"⚖️ R:R = <b>1 : {rr:.2f}</b>")
    lines.append("")

    leverage = value / deposit
    if leverage > 1.0001:
        lines.append(
            f"⚠️ Объём позиции больше депозита: понадобится плечо ≈ ×{leverage:.2f}. "
            "Новичку — без плеча; лучше уменьшить риск."
        )
    else:
        lines.append("✅ Плечо не требуется.")
    if risk_pct > 5:
        lines.append("⚠️ Риск выше 5% — это очень много. Обычно рекомендуют 1–2%.")
    lines += ["", "<i>Учебный расчёт, не инвестиционная рекомендация.</i>"]
    return "\n".join(lines)


def process_calc_input(chat_id: int, user_id: int, text: str) -> None:
    st = CALC_STATE.get(user_id)
    if not st:
        return
    value = _parse_num(text)
    step = st["step"]

    if step == "deposit":
        if value is None or value <= 0:
            tg("sendMessage", chat_id=chat_id, text=CALC_BAD_NUMBER, parse_mode="HTML")
            return
        st["deposit"] = value
        st["step"] = "risk_pct"
        tg("sendMessage", chat_id=chat_id, text=CALC_RISK_PCT, parse_mode="HTML")
    elif step == "risk_pct":
        if value is None or not (0 < value <= 100):
            tg("sendMessage", chat_id=chat_id, text="❌ Введи процент от 0 до 100 (обычно 1–2). Например: 1", parse_mode="HTML")
            return
        st["risk_pct"] = value
        st["step"] = "entry"
        tg("sendMessage", chat_id=chat_id, text=CALC_ENTRY, parse_mode="HTML")
    elif step == "entry":
        if value is None or value <= 0:
            tg("sendMessage", chat_id=chat_id, text="❌ Цена входа должна быть числом больше нуля. Например: 100", parse_mode="HTML")
            return
        st["entry"] = value
        st["step"] = "stop"
        tg("sendMessage", chat_id=chat_id, text=CALC_STOP, parse_mode="HTML")
    elif step == "stop":
        if value is None or value <= 0:
            tg("sendMessage", chat_id=chat_id, text="❌ Цена стоп-лосса должна быть числом больше нуля. Например: 95", parse_mode="HTML")
            return
        if abs(value - st["entry"]) < 1e-12:
            tg("sendMessage", chat_id=chat_id, text="❌ Стоп-лосс не может совпадать с ценой входа. Введи другую цену.", parse_mode="HTML")
            return
        st["stop"] = value
        st["step"] = "take"
        tg("sendMessage", chat_id=chat_id, text=CALC_TAKE, parse_mode="HTML")
    elif step == "take":
        if value is None:
            tg("sendMessage", chat_id=chat_id, text=CALC_BAD_NUMBER, parse_mode="HTML")
            return
        if value == 0:
            st["tp"] = None
        else:
            is_long = st["stop"] < st["entry"]
            valid = (value > st["entry"]) if is_long else (value < st["entry"])
            if not valid or value <= 0:
                tg("sendMessage", chat_id=chat_id, text=CALC_BAD_TAKE, parse_mode="HTML")
                return
            st["tp"] = value
        result = calc_result_text(st)
        CALC_STATE.pop(user_id, None)
        tg(
            "sendMessage",
            chat_id=chat_id,
            text=result,
            parse_mode="HTML",
            reply_markup=kb_after_calc(),
        )
    else:
        CALC_STATE.pop(user_id, None)


# --------------------------- АДМИНКА ---------------------------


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
    lines = [
        "🛠 <b>Админка</b>",
        "",
        f"👥 Всего пользователей: <b>{total}</b>",
        f"🆕 Сегодня: <b>{today}</b>",
        f"📈 За 7 дней: <b>{week}</b>",
    ]
    if sources:
        lines += ["", "🔗 <b>Источники:</b>"]
        for row in sources:
            lines.append(f"• <code>{escape(str(row['source'] or '—'))}</code> — {int(row['c'])}")
    return "\n".join(lines)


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

    if command == "/start":
        if user_id:
            CALC_STATE.pop(user_id, None)
        tg(
            "sendMessage",
            chat_id=chat_id,
            text=START_TEXT,
            parse_mode="HTML",
            reply_markup=kb_menu(),
            disable_web_page_preview=True,
        )
    elif command == "/lessons":
        send_lesson(chat_id, 1)
    elif command == "/glossary":
        tg("sendMessage", chat_id=chat_id, text=GLOSSARY_MENU, parse_mode="HTML", reply_markup=kb_glossary())
    elif command == "/calc":
        if user_id:
            show_calc_start(chat_id, user_id)
    elif command in ("/help", "/info"):
        tg("sendMessage", chat_id=chat_id, text=HELP_TEXT, parse_mode="HTML", reply_markup=kb_back_menu())
    elif command == "/admin":
        if is_admin(user_id):
            tg("sendMessage", chat_id=chat_id, text=admin_stats_text(), parse_mode="HTML")
        else:
            tg("sendMessage", chat_id=chat_id, text="⛔ Команда только для администратора.")
    elif command == "/id":
        tg(
            "sendMessage",
            chat_id=chat_id,
            text=f"🆔 Твой Telegram ID: <code>{user_id}</code>",
            parse_mode="HTML",
        )
    elif command == "/admins":
        if is_admin(user_id):
            tg("sendMessage", chat_id=chat_id, text=admin_list_text(), parse_mode="HTML")
        else:
            tg("sendMessage", chat_id=chat_id, text="⛔ Команда только для администратора.")
    elif command in ("/addadmin", "/deladmin"):
        if not is_admin(user_id):
            tg("sendMessage", chat_id=chat_id, text="⛔ Команда только для администратора.")
        else:
            parts = text.split(maxsplit=1)
            arg = parts[1].strip() if len(parts) > 1 else ""
            target = None
            if arg.startswith("@"):
                target = find_user_id_by_username(arg)
            elif arg.isdigit():
                target = int(arg)
            if not target:
                tg(
                    "sendMessage",
                    chat_id=chat_id,
                    text=(
                        "❓ Укажи ID или @username. Пример: "
                        "<code>/addadmin 123456789</code> или <code>/addadmin @username</code>\n"
                        "Если человек ещё не запускал бота — пусть сначала нажмёт /start."
                    ),
                    parse_mode="HTML",
                )
            elif command == "/addadmin":
                add_admin(target)
                tg(
                    "sendMessage",
                    chat_id=chat_id,
                    text=f"✅ <code>{target}</code> добавлен в админы. Теперь ему будут приходить уведомления.",
                    parse_mode="HTML",
                )
            elif target == user_id:
                tg("sendMessage", chat_id=chat_id, text="❌ Нельзя удалить самого себя.")
            elif target not in ADMIN_IDS:
                tg(
                    "sendMessage",
                    chat_id=chat_id,
                    text=f"❌ <code>{target}</code> не в списке админов.",
                    parse_mode="HTML",
                )
            else:
                remove_admin(target)
                tg(
                    "sendMessage",
                    chat_id=chat_id,
                    text=f"✅ <code>{target}</code> убран из админов.",
                    parse_mode="HTML",
                )
    elif command == "/cancel":
        if user_id:
            CALC_STATE.pop(user_id, None)
        tg("sendMessage", chat_id=chat_id, text=CALC_CANCELLED, parse_mode="HTML")
    elif user_id in CALC_STATE and not command:
        process_calc_input(chat_id, user_id, text)
    else:
        tg(
            "sendMessage",
            chat_id=chat_id,
            text="🤔 Не понял команду. Выбери раздел в меню:",
            parse_mode="HTML",
            reply_markup=kb_menu(),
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
        CALC_STATE.pop(user_id, None)
        edit_or_send(chat_id, message_id, MENU_TEXT, kb_menu())
    elif data.startswith("lesson:"):
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = 1
        send_lesson(chat_id, idx, message_id)
    elif data == "glossary":
        edit_or_send(chat_id, message_id, GLOSSARY_MENU, kb_glossary())
    elif data.startswith("gloss:"):
        key = data.split(":", 1)[1]
        if key in GLOSSARY:
            edit_or_send(chat_id, message_id, glossary_text(key), kb_glossary_back())
    elif data == "about":
        edit_or_send(chat_id, message_id, ABOUT_TEXT, kb_back_menu())
    elif data == "calc:start":
        if user_id in CALC_STATE:
            CALC_STATE.pop(user_id, None)
        show_calc_start(chat_id, user_id)
    elif data == "calc:cancel":
        CALC_STATE.pop(user_id, None)
        edit_or_send(chat_id, message_id, CALC_CANCELLED, kb_menu())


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
        result = me["result"]
        BOT_USERNAME = (result.get("username") or BOT_USERNAME).lstrip("@")
        log.info("started as @%s (%s)", result.get("username"), result.get("first_name"))
    init_db()
    load_admins()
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
