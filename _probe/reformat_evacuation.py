# -*- coding: utf-8 -*-
"""Одноразовый скрипт (вариант А): удалить три поста о эвакуации БРТС
(190 — фото+заголовок, 191 — текст, 193 — дубль) и снять отметки публикации,
чтобы публикатор переопубликовал новость заново: фото с заголовком и полный
текст следом (текст 1094 знака не влезает в подпись к фото — лимит 1024).

Запуск пользователем:  ! .venv/Scripts/python _probe/reformat_evacuation.py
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

# 1. удаление постов 190, 191, 193
for mid in (190, 191, 193):
    r = requests.post(
        f"https://api.telegram.org/bot{env['BOT_TOKEN']}/deleteMessage",
        data={"chat_id": env["CHANNEL"], "message_id": mid},
        proxies=proxies,
        timeout=20,
    )
    print(f"deleteMessage {mid}:", r.status_code, r.json().get("ok"), r.json().get("description", ""))

# 2. снятие отметок публикации этой новости (обе записи)
marks_file = DIR / "_state" / "published.json"
marks = json.loads(marks_file.read_text(encoding="utf-8"))
for url in (
    "https://otradnoe.mos.ru/presscenter/news/detail/13983908.html",
    "https://t.me/uprava_otradnoe/10794",
):
    if url in marks:
        del marks[url]
        print("отметка снята:", url[:60])
    else:
        print("отметки не было:", url[:60])
marks_file.write_text(
    json.dumps(marks, ensure_ascii=False, indent=2), encoding="utf-8"
)
print("Готово. Публикатор выпустит новость заново в течение ~2 минут.")
