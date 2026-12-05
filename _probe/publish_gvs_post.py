# -*- coding: utf-8 -*-
"""Разовый пост-обращение о ГВС (Высоковольтный проезд, 1к6).

Публикует фото из tmp/gvs_map.png с подписью через тот же механизм,
что и post.py (Psiphon socks5h, sendPhoto, parse_mode=HTML).
После успешной публикации сам скрипт и картинка-черновик удаляются.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
import requests
from post import load_env, proxy_alive, log, PROXY_URL_LOCAL, SUBMIT_BUTTON_TEXT, SUBMIT_BUTTON_URL

IMAGE = Path("tmp/gvs_map.png")
CAPTION = (
    "<b>Высоковольтный проезд, 1к6: перебои с горячей водой по утрам?</b>\n\n"
    "Жители дома сообщают: в первом подъезде горячую воду регулярно отключают, "
    "а по утрам из горячего крана течёт холодная или едва тёплая. Похоже на "
    "нарушение циркуляции ГВС — обычно это лечится регулировкой стояка, то есть "
    "это задача для ГБУ «Жилищник района Отрадное».\n\n"
    "Если проблема у вас тоже — напишите нам через ссылку ниже: соберём картину "
    "по дому, и чем больше зафиксированных обращений, тем весомее повод для "
    "проверки. Диспетчерская «Жилищника»: (495) 708-44-69, замер температуры — "
    "через Мосжилинспекцию или портал «Наш город».\n\n"
    f'<a href="{SUBMIT_BUTTON_URL}">{SUBMIT_BUTTON_TEXT}</a>'
)

env = load_env()
token, channel = env.get("BOT_TOKEN", ""), env.get("CHANNEL", "")
if not (token and channel):
    sys.exit("нет BOT_TOKEN или CHANNEL в .env")
if not proxy_alive():
    sys.exit("прокси Psiphon не отвечает — публикация отменена")

proxies = {"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL}
s = requests.Session()
s.proxies = proxies
resp = s.post(
    f"https://api.telegram.org/bot{token}/sendPhoto",
    data={"chat_id": channel, "caption": CAPTION, "parse_mode": "HTML"},
    files={"photo": (IMAGE.name, IMAGE.read_bytes())},
    headers={"Connection": "close"},
    timeout=60,
)
r = resp.json()
if r.get("ok"):
    log("GVS-пост опубликован: Высоковольтный проезд, 1к6")
else:
    sys.exit(f"Telegram API: {r.get('description', resp.text[:200])}")
