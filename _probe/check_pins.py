# -*- coding: utf-8 -*-
"""Разовая проверка (только чтение): какой message закреплён сейчас
в канале, в группе обсуждений и в чате «я ↔ бот»."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Консоль Windows по умолчанию в cp1251 — эмодзи в закрепах ломают print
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
chats = {
    "Канал": "@nash_otradnoe",
    "Обсуждения": env.get("DISCUSSION_CHAT_ID", ""),
    "Я<->бот": env.get("ADMIN_CHAT_ID", ""),
}

for name, chat_id in chats.items():
    if not chat_id:
        print(f"== {name}: нет chat_id в .env")
        continue
    r = requests.post(
        f"https://api.telegram.org/bot{env['BOT_TOKEN']}/getChat",
        data={"chat_id": chat_id},
        headers={"Connection": "close"}, proxies=proxies, timeout=60)
    data = r.json()
    if not data.get("ok"):
        print(f"== {name}: ОШИБКА {data.get('description')}")
        continue
    res = data["result"]
    title = res.get("title") or res.get("username") or chat_id
    print(f"== {name} ({title})")
    pin = res.get("pinned_message")
    if not pin:
        print("   закреплённого сообщения нет")
        continue
    frm = pin.get("from") or {}
    who = frm.get("username") or " ".join(
        x for x in (frm.get("first_name"), frm.get("last_name")) if x) or "?"
    text = (pin.get("text") or pin.get("caption") or "<без текста>")
    dt = datetime.fromtimestamp(pin.get("date", 0),
                                tz=timezone(timedelta(hours=3)))
    print(f"   message_id={pin.get('message_id')}  дата={dt:%Y-%m-%d %H:%M} МСК")
    print(f"   от: {who} (id={frm.get('id')}, is_bot={frm.get('is_bot')})")
    print("   текст:")
    for line in text.splitlines():
        print(f"     | {line}")
