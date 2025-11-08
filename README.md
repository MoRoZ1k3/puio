# Countdown Telegram Bot — Render Web Service (SAFE)

## Deploy
1) Put your bot token into `config.py` (replace PUT_YOUR_TELEGRAM_BOT_TOKEN_HERE).
2) Push files to a GitHub repo (files must be at repo root).
3) Render → New → Web Service → select repo.
4) Build: `pip install -r requirements.txt`
5) Start: `python bot.py`
6) Open logs: you should see `🌐 Keep-alive server` and `✅ Bot is running and alive`.

Daily notifications are sent at 00:00 user local time. Presets are added on /start.
Add events via:
`/add YYYY-MM-DD | Title | Text with {days} | repeat:on/off`
