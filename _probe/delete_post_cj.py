# -*- coding: utf-8 -*-
"""Одноразовый скрипт: удалить пост 202 «Си-Джей посетил Москву…» —
городская новость (Китай-город), попавшая в канал из-за подписи
«СВАО сейчас | Прислать новост…» в заголовке, давшей ложный маркер СВАО.
Отметку публикации НЕ трогаем: новость больше не проходит маркеры и не
вернётся в отбор, повторная публикация невозможна.

Запуск пользователем:  ! .venv/Scripts/python _probe/delete_post_cj.py
"""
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
    data={"chat_id": env["CHANNEL"], "message_id": 202},
    proxies=proxies,
    timeout=20,
)
print("deleteMessage 202:", r.status_code, r.json().get("ok"), r.json().get("description", ""))
