# -*- coding: utf-8 -*-
"""Одноразовый скрипт: удалить обрезанный пост 185 из канала и снять
отметку публикации, чтобы публикатор переопубликовал новость полным текстом.

Запуск пользователем:  ! .venv/Scripts/python _probe/delete_post_185.py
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

# 1. удаление поста 185 из канала
r = requests.post(
    f"https://api.telegram.org/bot{env['BOT_TOKEN']}/deleteMessage",
    data={"chat_id": env["CHANNEL"], "message_id": 185},
    proxies=proxies,
    timeout=20,
)
print("deleteMessage:", r.status_code, r.json().get("ok"), r.json().get("description", ""))

# 2. снятие отметки публикации в _state/published.json
marks_file = DIR / "_state" / "published.json"
marks = json.loads(marks_file.read_text(encoding="utf-8"))
url = "https://zbulvar.ru/v-uvd-po-svao-proshyol-den-otkrytyh-dverej/"
if url in marks:
    del marks[url]
    marks_file.write_text(
        json.dumps(marks, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("отметка публикации снята")
else:
    print("отметки не было")
