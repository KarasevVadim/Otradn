# -*- coding: utf-8 -*-
"""Одноразовый скрипт: удалить пост 200 «Восточные павильоны в парке
«Отрадное»» (опубликован до чистки служебных подписей — в тексте осталась
строка «Предложка / Реклама») и снять отметку публикации, чтобы публикатор
выпустил пост заново уже без подписи.

Запуск пользователем:  ! .venv/Scripts/python _probe/reformat_pavilions2.py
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
    data={"chat_id": env["CHANNEL"], "message_id": 200},
    proxies=proxies,
    timeout=20,
)
print("deleteMessage 200:", r.status_code, r.json().get("ok"), r.json().get("description", ""))

marks_file = DIR / "_state" / "published.json"
marks = json.loads(marks_file.read_text(encoding="utf-8"))
url = "https://t.me/SVAO_info/14831"
if url in marks:
    del marks[url]
    marks_file.write_text(
        json.dumps(marks, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("отметка снята:", url)
else:
    print("отметки не было:", url)
