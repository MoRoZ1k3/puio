import asyncio, logging, os, sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from dataclasses import dataclass

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.client.default import DefaultBotProperties

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from aiohttp import web

from config import TOKEN, DB_PATH, DEFAULT_TZ

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("countdown_webservice")

# ---------- DB ----------
def db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def setup_db():
    with db() as c:
        c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            tz TEXT NOT NULL DEFAULT ?,
            last_sent DATE,
            date_format TEXT NOT NULL DEFAULT 'YYYY-MM-DD'
        )
        """, (DEFAULT_TZ,))
        c.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            date TEXT NOT NULL,
            template TEXT NOT NULL,
            emoji TEXT DEFAULT '',
            preset_key TEXT,
            repeat_yearly INTEGER NOT NULL DEFAULT 1
        )
        """)
        c.commit()

# ---------- Presets ----------
@dataclass
class Preset:
    key: str
    title: str
    emoji: str
    month: int
    day: int
    template: str

PRESETS = [
    Preset("new_year", "До Нового года", "🎄", 1, 1, "До Нового года {days} дней"),
    Preset("summer", "До лета", "🌞", 6, 1, "До лета {days} дней"),
    Preset("end_summer", "До конца лета", "🍂", 9, 1, "До конца лета {days} дней"),
]

def next_date_for(month: int, day: int, today: date) -> date:
    cand = date(today.year, month, day)
    if cand < today:
        cand = date(today.year + 1, month, day)
    return cand

def ensure_presets(user_id: int, tz: str):
    today = datetime.now(ZoneInfo(tz)).date()
    with db() as c:
        rows = c.execute("SELECT preset_key FROM events WHERE user_id=? AND preset_key IS NOT NULL", (user_id,)).fetchall()
        existing = {r["preset_key"] for r in rows}
        for p in PRESETS:
            if p.key in existing:
                continue
            d = next_date_for(p.month, p.day, today)
            c.execute(
                "INSERT INTO events (user_id, title, date, template, emoji, preset_key, repeat_yearly) VALUES (?, ?, ?, ?, ?, ?, 1)",
                (user_id, p.title, d.isoformat(), p.template, p.emoji, p.key),
            )
        c.commit()

# ---------- Utils ----------
def parse_iso(s: str):
    try:
        y, m, d = map(int, s.split("-"))
        return date(y, m, d)
    except Exception:
        return None

# ---------- Bot ----------
bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
scheduler = AsyncIOScheduler(timezone="UTC")

def main_menu():
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🗓 Мои события"), KeyboardButton(text="🆘 Помощь")],
                  [KeyboardButton(text="🌍 Часовой пояс")]],
        resize_keyboard=True
    )

@dp.message(Command("start"))
async def start_cmd(m: Message):
    uid = m.from_user.id
    with db() as c:
        user = c.execute("SELECT user_id, tz FROM users WHERE user_id=?", (uid,)).fetchone()
        if user is None:
            c.execute("INSERT INTO users (user_id, tz) VALUES (?, ?)", (uid, DEFAULT_TZ)); c.commit()
    ensure_presets(uid, DEFAULT_TZ)
    await m.answer("✅ Бот запущен и готов к работе!\nПресеты добавлены автоматически.", reply_markup=main_menu())

@dp.message(F.text == "🆘 Помощь")
async def help_cmd(m: Message):
    await m.answer("/add YYYY-MM-DD | Название | Текст с {days} | repeat:on/off\n/tz Area/City (пример Europe/Moscow)")

@dp.message(F.text == "🗓 Мои события")
async def list_cmd(m: Message):
    uid = m.from_user.id
    with db() as c:
        row = c.execute("SELECT tz FROM users WHERE user_id=?", (uid,)).fetchone()
        tz = row["tz"] if row else DEFAULT_TZ
        today = datetime.now(ZoneInfo(tz)).date()
        events = c.execute("SELECT title, date, template, emoji FROM events WHERE user_id=? ORDER BY date ASC", (uid,)).fetchall()
    if not events:
        await m.answer("Событий пока нет. Добавь через /add ...", reply_markup=main_menu()); return
    lines = [f"<b>TZ:</b> {tz}\n"]
    for ev in events:
        d = parse_iso(ev["date"])
        if not d: continue
        left = (d - today).days
        text = (ev["emoji"] + " " if ev["emoji"] else "") + ev["template"].replace("{days}", str(max(0, left)))
        lines.append(f"• <b>{ev['title']}</b> — {d.isoformat()} • {text}")
    await m.answer("\n".join(lines), reply_markup=main_menu())

@dp.message(F.text == "🌍 Часовой пояс")
async def tz_hint(m: Message):
    await m.answer("Отправь: /tz Europe/Berlin\nПримеры: Europe/Moscow, Asia/Almaty, Pacific/Auckland")

@dp.message(Command("tz"))
async def tz_cmd(m: Message, command: CommandObject):
    uid = m.from_user.id
    if not command.args:
        await m.answer("Использование: /tz Europe/Berlin"); return
    tz = command.args.strip()
    try:
        ZoneInfo(tz)
    except Exception:
        await m.answer("Неверный TZ. Пример: Europe/Moscow"); return
    with db() as c:
        c.execute("UPDATE users SET tz=? WHERE user_id=?", (tz, uid)); c.commit()
    await m.answer(f"Часовой пояс обновлён: <b>{tz}</b>")

@dp.message(Command("add"))
async def add_cmd(m: Message, command: CommandObject):
    uid = m.from_user.id
    if not command.args or "|" not in command.args:
        await m.answer("Использование:\n/add YYYY-MM-DD | Название | Текст с {days} | repeat:on/off"); return
    try:
        parts = [p.strip() for p in command.args.split("|")]
        dt = parse_iso(parts[0]); title = parts[1]; template = parts[2]
        repeat = 1 if (len(parts) > 3 and parts[3].lower() in ("repeat:on","on","true","yes")) else 0
        if not dt: raise ValueError("bad date")
    except Exception:
        await m.answer("Неверные параметры. Пример:\n/add 2026-01-01 | Отпуск | До отпуска {days} дней | repeat:on"); return
    with db() as c:
        c.execute("INSERT INTO events (user_id,title,date,template,emoji,preset_key,repeat_yearly) VALUES (?,?,?,?, '', NULL, ?)",
                  (uid, title, dt.isoformat(), template, repeat)); c.commit()
    await m.answer(f"✅ Добавлено: <b>{title}</b> — {dt.isoformat()} (repeat:{'on' if repeat else 'off'})", reply_markup=main_menu())

# ---------- Scheduler ----------
async def send_daily():
    try:
        with db() as c:
            users = c.execute("SELECT user_id, tz, last_sent FROM users").fetchall()
        for u in users:
            tz = u["tz"] or DEFAULT_TZ
            now_local = datetime.now(ZoneInfo(tz))
            if not (now_local.hour == 0 and now_local.minute == 0):
                continue
            today = now_local.date(); today_str = today.isoformat()
            if u["last_sent"] == today_str:
                continue
            with db() as c:
                events = c.execute("SELECT id, title, date, template, emoji, preset_key, repeat_yearly FROM events WHERE user_id=? ORDER BY date ASC", (u["user_id"],)).fetchall()
            msgs, updates = [], []
            for ev in events:
                target = parse_iso(ev["date"])
                if not target: continue
                delta = (target - today).days
                if delta < 0:
                    msgs.append(f"{ev['emoji']} <b>{ev['title']}</b> — событие произошло! 🎉 Новый отсчёт начат.")
                    # Yearly repeat only
                    if ev["repeat_yearly"] == 1:
                        # shift to next year (same month/day; adjust for Feb 29)
                        nd = target.replace(year=today.year if date(today.year, target.month, target.day) >= today else today.year + 1)
                        while True:
                            try:
                                str_nd = nd.isoformat(); break
                            except Exception:
                                nd = nd - timedelta(days=1)
                        updates.append((ev["id"], str_nd))
                else:
                    txt = ev["template"].replace("{days}", str(max(0, delta)))
                    if ev["emoji"]: txt = f"{ev['emoji']} {txt}"
                    msgs.append(txt)
            with db() as c:
                for ev_id, nd in updates:
                    c.execute("UPDATE events SET date=? WHERE id=?", (nd, ev_id))
                c.execute("UPDATE users SET last_sent=? WHERE user_id=?", (today_str, u["user_id"])) 
                c.commit()
            if msgs:
                try:
                    await bot.send_message(u["user_id"], "\n".join(msgs))
                except Exception as e:
                    log.warning(f"Send failed to {u['user_id']}: {e}")
    except Exception as e:
        log.exception("Scheduler error: %s", e)

async def scheduler_loop():
    scheduler.add_job(send_daily, CronTrigger(minute="*"))
    scheduler.start()

# ---------- Keep-alive Web ----------
async def init_web():
    async def health(request): return web.Response(text="✅ Bot is running and alive")
    app = web.Application(); app.router.add_get("/", health)
    runner = web.AppRunner(app); await runner.setup()
    port = int(os.environ.get("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.info(f"🌐 Keep-alive server on port {port}")

# ---------- Main ----------
async def main():
    setup_db()
    await init_web()
    asyncio.create_task(scheduler_loop())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
