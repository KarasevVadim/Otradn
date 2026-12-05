# -*- coding: utf-8 -*-
"""Одноразовая чистка закрепов в группе обсуждений (по разрешению владельца):
1) снять ВСЕ закрепы (Telegram сам закрепляет копию каждого поста канала,
и они накапливаются — настройки «выключить автозакреп» нет);
2) заново отправить инструкцию «как пожаловаться/предложить» и закрепить её.
Старое сообщение с инструкцией останется в чате (без закрепа) — дубликат.
"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import requests

BASE = Path(__file__).parent.parent
env = {}
for line in (BASE / ".env").read_text(encoding="utf-8-sig").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()

proxies = {"http": "socks5h://127.0.0.1:8081", "https": "socks5h://127.0.0.1:8081"}
chat_id = env["DISCUSSION_CHAT_ID"]

PIN_TEXT = (
    "🚩 Заметили нарушение в комментариях? Перешлите этот комментарий боту "
    "@ya_22_bot — владелец канала увидит жалобу.\n\n"
    "📨 Новости, предложения и вопросы по району — тоже пишите боту @ya_22_bot."
)


def api(method, **params):
    r = requests.post(
        f"https://api.telegram.org/bot{env['BOT_TOKEN']}/{method}",
        data=params, headers={"Connection": "close"},
        proxies=proxies, timeout=60)
    return r.json()


# 1. Снять все закрепы
res = api("unpinAllChatMessages", chat_id=chat_id)
print("unpinAll:", "ok" if res.get("ok") else res.get("description"))

# 2. Отправить инструкцию без уведомления и закрепить (без звука)
sent = api("sendMessage", chat_id=chat_id, text=PIN_TEXT,
           disable_notification=True)
if not sent.get("ok"):
    print("sendMessage:", sent.get("description"))
    sys.exit(1)
mid = sent["result"]["message_id"]
print("инструкция отправлена, message_id =", mid)

res = api("pinChatMessage", chat_id=chat_id, message_id=mid,
          disable_notification=True)
print("pin:", "ok" if res.get("ok") else res.get("description"))

# 3. Контроль: что закреплено сейчас
res = api("getChat", chat_id=chat_id)
pin = res.get("result", {}).get("pinned_message") or {}
print("теперь закреплено message_id =", pin.get("message_id"),
      "|", (pin.get("text") or "")[:60])
