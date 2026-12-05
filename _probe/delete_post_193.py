# -*- coding: utf-8 -*-
"""Одноразовый скрипт: удалить пост 193 из канала (дубль новости
«Внимание автовладельцы» — та же новость уже опубликована лонгридом
постами 190+191). Отметку публикации НЕ трогаем — новость уже вышла.

Запуск пользователем:  ! .venv/Scripts/python _probe/delete_post_193.py
"""
import json
from pathlib import Path

import requests

DIR = Path(__file__).parent.parent
env = {}
for line in (DIR / ".env").read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()

proxies = {"http": "socks5h://127.0.0.1:8081", "https": "socks5h://127.0.0.1:8081"}

r = requests.post(
    f"https://api.telegram.org/bot{env['BOT_TOKEN']}/deleteMessage",
    data={"chat_id": env["CHANNEL"], "message_id": 193},
    proxies=proxies,
    timeout=20,
)
print("deleteMessage:", r.status_code, r.json().get("ok"), r.json().get("description", ""))

# контроль: отметка публикации остаётся на месте (новость уже вышла лонгридом)
marks = json.loads((DIR / "_state" / "published.json").read_text(encoding="utf-8"))
url = "https://t.me/uprava_otradnoe/10794"
print("отметка 10794 на месте:", url in marks)
