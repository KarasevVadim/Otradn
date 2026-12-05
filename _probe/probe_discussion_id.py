# -*- coding: utf-8 -*-
"""Одноразовый скрипт: ловит id группы обсуждений.

Читает pending-обновления бота начиная с текущего offset из
_state/inbox_state.json и печатает chat_id всех сообщений из групп.
Offset НЕ сдвигает — разбор продолжит сама задача OtradnoeNewsInbox.
Запуск сразу после тестового комментария (задача Планировщика забирает
обновления каждые 2 минуты и может «съесть» его раньше).

    .venv/Scripts/python _probe/probe_discussion_id.py
"""
import json
import sys
from pathlib import Path

import requests

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
from inbox import api, load_env, load_offset, PROXY_URL_LOCAL  # noqa: E402


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    env = load_env()
    token = env.get("BOT_TOKEN", "")
    session = requests.Session()
    session.proxies = {"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL}
    data = api(session, token, "getUpdates", offset=load_offset(), timeout=0)
    if not data.get("ok"):
        print("ОШИБКА getUpdates:", data.get("description"))
        return 1
    found = 0
    for upd in data.get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") in ("group", "supergroup"):
            found += 1
            frm = msg.get("from") or {}
            sender_chat = msg.get("sender_chat") or {}
            print(f"--- групповое сообщение в «{chat.get('title', '?')}» "
                  f"(id={chat['id']})")
            print(f"    from: id={frm.get('id')} bot={frm.get('is_bot')} "
                  f"username={frm.get('username')} "
                  f"name={frm.get('first_name')} "
                  f"({frm.get('username', '-')})")
            print(f"    sender_chat: id={sender_chat.get('id')} "
                  f"title={sender_chat.get('title')} "
                  f"username={sender_chat.get('username')}")
            print(f"    text: {msg.get('text', '')[:80]!r}")
            print(f"    keys: {sorted(msg.keys())}")
    if not found:
        print("Групповых сообщений в очереди нет — напишите тестовый "
              "комментарий и запустите снова сразу же.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
