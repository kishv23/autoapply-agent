"""Phone alerts through a Telegram bot (optional). Falls back to printing."""
import requests

from .settings import env


def send(text: str):
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    print(f"[alert] {text}")
    if not (token and chat):
        return
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}, timeout=15)
    except Exception as e:
        print(f"  ! telegram: {e}")
