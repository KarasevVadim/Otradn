# -*- coding: utf-8 -*-
"""
Приём сообщений от читателей канала (Шаг приёма).

Люди пишут боту через кнопку «📨 Прислать новость или предложение» под
постами (или просто в личку боту). Скрипт забирает эти сообщения через
getUpdates, пересылает администратору (ADMIN_CHAT_ID из .env — копия
появится в чате «я ↔ бот» с пометкой «Переслано от: …») и отвечает
автору коротким «спасибо».

Логика как в post.py: если прокси Psiphon лежит — тихо выходим, работа
продолжится при следующем запуске. Позиция прочитанного хранится в
_state/inbox_state.json (offset для getUpdates) — дубли исключены.

Режимы:
    python inbox.py           — один проход: обработать всё новое и выйти
                                (для задачи Планировщика раз в 2 минуты)
    python inbox.py --loop    — работать постоянно, опрос каждые 15 сек
                                (для ручной проверки)

Служебные обновления отсекаются: channel_post (свои посты канала — бот
админ и видит каждый), edited_message и прочее не пересылаются.

Модерация комментариев: если в .env задан DISCUSSION_CHAT_ID (группа
обсуждений канала), каждое сообщение из неё проверяется на вопрос
(знак «?», вопросительные слова) и нецензурную лексику (корни из
profanity.txt). Совпадения пересылаются админу с пометкой; ничего
не удаляется и не блокируется. Бот должен быть админом группы
с правом «Доступ к сообщениям».

Авто-откреп: Telegram сам закрепляет копию каждого поста канала в
группе обсуждений (поведение по умолчанию, настройки «выключить» нет),
и закрепы накапливаются. Служебное событие о закреплении несёт поле
pinned_message; если закреплена автокопия поста канала (признак
is_automatic_forward) — бот сразу её открепляет. Ручные закрепы
(например, инструкция «куда пожаловаться») не трогаются.
"""

import argparse
import json
import re
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
STATE_DIR = BASE_DIR / "_state"
STATE_FILE = STATE_DIR / "inbox_state.json"   # offset прочитанных обновлений
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "inbox.log"

PROXY_HOST = "127.0.0.1"
PROXY_PORT = 8081
# Схема socks5h: имя хоста резолвится через сам прокси (как в post.py)
PROXY_URL_LOCAL = f"socks5h://{PROXY_HOST}:{PROXY_PORT}"

POLL_INTERVAL = 15   # пауза между опросами в режиме --loop, сек
THANK_YOU = "Спасибо! Сообщение принято."

MSK = timezone(timedelta(hours=3))

# --- Модерация комментариев (только оповещения, без удаления/бана) ---
# Группа обсуждений канала: её id берётся из .env (DISCUSSION_CHAT_ID).
# Если не задан — сообщения групп пропускаются, как раньше.
PROFANITY_FILE = BASE_DIR / "config" / "profanity.txt"

# Латинские буквы-двойники → русские («xyй», «пиздeц» с латинской «e»)
LATIN_LOOKALIKE = str.maketrans({
    "a": "а", "b": "в", "c": "с", "e": "е", "h": "н", "k": "к",
    "m": "м", "o": "о", "p": "р", "t": "т", "x": "х", "y": "у",
})

# Вопрос: знак «?» или вопросительное слово в начале/после пробела.
# Ложные срабатывания не страшны — они лишь дают лишнее оповещение.
QUESTION_RE = re.compile(
    r"\?|(^|\s)(как|когда|почему|зачем|где|куда|сколько|кто|что|"
    r"можно ли|будет ли|а если|скажите|подскажите|планируется)(\s|\b)",
    re.I,
)


def load_profanity() -> list[str]:
    """Корни мата из profanity.txt (строки без # и пустые); латинские
    двойники сразу приводятся к русским."""
    if not PROFANITY_FILE.exists():
        return []
    stems = []
    for line in PROFANITY_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip().lower()
        if line and not line.startswith("#"):
            stems.append(line.translate(LATIN_LOOKALIKE))
    return stems


def normalize_for_moderation(text: str) -> str:
    """Нижний регистр, латинские двойники → русские, знаки-подмены
    (*, @, #, $ и прочая пунктуация) выкидываются — «х*й» склеивается
    в «хй» и ловится по корню из profanity.txt."""
    t = text.lower().translate(LATIN_LOOKALIKE)
    return "".join(ch for ch in t if ch.isalpha() or ch.isspace())


def has_profanity(text: str, stems: list[str]) -> bool:
    return any(s in normalize_for_moderation(text) for s in stems)


def is_question(text: str) -> bool:
    return bool(QUESTION_RE.search(text))


def load_env() -> dict:
    """Читает .env в словарь (как в post.py)."""
    env = {}
    for line in (BASE_DIR / ".env").read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def log(message: str) -> None:
    """Пишет строку в logs/inbox.log с меткой времени."""
    LOG_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(MSK).strftime("%Y-%m-%d %H:%M:%S")
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(f"{stamp}  {message}\n")
    print(f"{stamp}  {message}")


def proxy_alive(timeout: float = 5.0) -> bool:
    """Проверяет, принимает ли порт прокси TCP-соединения."""
    try:
        with socket.create_connection((PROXY_HOST, PROXY_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def load_offset() -> int:
    """Читает offset из состояния; сбой файла трактуется как «с начала»."""
    if not STATE_FILE.exists():
        return 0
    try:
        return int(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("offset", 0))
    except (json.JSONDecodeError, OSError, ValueError):
        return 0


def save_offset(offset: int) -> None:
    STATE_DIR.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps({"offset": offset}, ensure_ascii=False),
                          encoding="utf-8")


# Ветки комментариев, куда инструкция «как пожаловаться» уже отправлена
# (_state/inbox_threads.json): один раз на пост, без повторов.
THREADS_FILE = STATE_DIR / "inbox_threads.json"

REPORT_HINT = ("🚩 Заметили нарушение? Перешлите этот комментарий боту "
               "@ya_22_bot — владелец канала увидит жалобу.")


def load_threads() -> set:
    if not THREADS_FILE.exists():
        return set()
    try:
        return set(json.loads(THREADS_FILE.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, OSError):
        return set()


def remember_thread(thread_id: int) -> None:
    threads = load_threads()
    threads.add(str(thread_id))
    STATE_DIR.mkdir(exist_ok=True)
    # хвост из 2000 записей — старые посты не актуальны
    THREADS_FILE.write_text(
        json.dumps(sorted(threads)[-2000:], ensure_ascii=False),
        encoding="utf-8")


# Сопоставление «оповещение в чате с ботом → комментарий в обсуждениях»:
# ответ владельца (reply) на оповещение публикуется ботом как ответ
# на исходный комментарий. Хранится в _state/comment_alerts.json,
# хвост из 500 записей (старые затираются).
ALERT_MAP_FILE = STATE_DIR / "comment_alerts.json"


def load_alert_map() -> dict:
    if not ALERT_MAP_FILE.exists():
        return {}
    try:
        return json.loads(ALERT_MAP_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_alert_map(mapping: dict) -> None:
    STATE_DIR.mkdir(exist_ok=True)
    items = list(mapping.items())[-500:]
    ALERT_MAP_FILE.write_text(json.dumps(dict(items), ensure_ascii=False),
                              encoding="utf-8")


def remember_alert(message_id: int, discussion_id: int, comment_id: int) -> None:
    """Запомнить, какой комментарий соответствует оповещению/пересылке."""
    mapping = load_alert_map()
    target = {"chat": discussion_id, "comment": comment_id}
    mapping[str(message_id)] = target
    save_alert_map(mapping)


def api(session: requests.Session, token: str, method: str, net_timeout: int = 60,
        **params) -> dict:
    """Один вызов Bot API; Connection: close — как в post.py (прокси
    Psiphon падает с RecursionError на повторном использовании соединения).
    net_timeout — сетевой таймаут запроса; прочие параметры уходят в API
    (например timeout=0 — короткий опрос getUpdates)."""
    resp = session.post(
        f"https://api.telegram.org/bot{token}/{method}",
        data=params,
        headers={"Connection": "close"},
        timeout=net_timeout,
    )
    return resp.json()


# message_id инструкции «куда пожаловаться» в закрепе группы обсуждений
# (_state/pinned_instruction.json): после открепа автокопии поста канала
# бот закрепляет её заново, чтобы вверху чата всегда была видна она.
INSTRUCTION_PIN_FILE = STATE_DIR / "pinned_instruction.json"


def load_instruction_pin() -> int | None:
    if not INSTRUCTION_PIN_FILE.exists():
        return None
    try:
        return int(json.loads(
            INSTRUCTION_PIN_FILE.read_text(encoding="utf-8")).get("message_id"))
    except (json.JSONDecodeError, OSError, ValueError):
        return None


def unpin_channel_copy(session: requests.Session, token: str,
                       discussion_id: int | None) -> None:
    """Открепить автокопию поста канала, если она закреплена в группе.

    Telegram сам закрепляет копию каждого поста канала в группе обсуждений
    (настройки «выключить» нет), причём отдельного события о закреплении
    в getUpdates не приходит — поэтому просто раз в проход смотрим, что
    закреплено (getChat), и если там автокопия (from = Telegram, id 777000)
    — открепляем. Ручные закрепы (инструкция «куда пожаловаться») не трогаем.
    После открепа заново закрепляем инструкцию, чтобы видимый вверху
    закреп снова стал нашим, а не автокопией.
    """
    if discussion_id is None:
        return
    res = api(session, token, "getChat", chat_id=discussion_id)
    pin = (res.get("result") or {}).get("pinned_message") or {}
    if not pin:
        return
    if not (pin.get("is_automatic_forward")
            or (pin.get("from") or {}).get("id") == 777000):
        return
    unpin = api(session, token, "unpinChatMessage", chat_id=discussion_id,
                message_id=pin.get("message_id"))
    if not unpin.get("ok"):
        log(f"не удалось открепить автокопию: {unpin.get('description', '?')}")
        return
    log(f"автозакреп поста канала откреплён (message {pin.get('message_id')})")
    # Вернуть наверх инструкцию «куда пожаловаться»
    mid = load_instruction_pin()
    if mid:
        repin = api(session, token, "pinChatMessage", chat_id=discussion_id,
                    message_id=mid, disable_notification=True)
        if repin.get("ok"):
            log(f"инструкция снова закреплена (message {mid})")
        else:
            log(f"не удалось закрепить инструкцию: {repin.get('description', '?')}")


def handle_update(session: requests.Session, token: str, admin_id: str,
                  upd: dict, discussion_id: int | None,
                  stems: list[str]) -> bool:
    """Разбирает одно обновление: личное сообщение пересылает админу,
    комментарий из группы обсуждений проверяет на вопрос и мат.

    Возвращает True, если обновление обработано (можно двигать offset),
    False — если пересылка не удалась (offset не двигаем, повторится
    при следующем запуске)."""
    msg = upd.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private":
        # Комментарий в группе обсуждений: проверяем текст на вопрос и мат,
        # при совпадении пересылаем админу с пометкой. Ничего не удаляем.
        if (discussion_id is not None and chat.get("id") == discussion_id
                and chat.get("type") in ("group", "supergroup")):
            # Автокопии постов канала (from = Telegram, id 777000) — не
            # комментарии: не проверяем, не пересылаем, инструкцию не шлём
            if ((msg.get("from") or {}).get("id") == 777000
                    or msg.get("is_automatic_forward")):
                return True
            # Инструкция «как пожаловаться» — один раз в каждую ветку
            # комментариев (закреп видно только при входе в саму группу)
            thread = msg.get("message_thread_id")
            if thread and not (msg.get("from") or {}).get("is_bot"):
                if str(thread) not in load_threads():
                    hint = api(session, token, "sendMessage",
                               chat_id=chat["id"], text=REPORT_HINT,
                               reply_to_message_id=thread,
                               disable_notification=True)
                    if hint.get("ok"):
                        remember_thread(thread)
                        log(f"инструкция о жалобах отправлена в ветку {thread}")
            text = msg.get("text") or msg.get("caption") or ""
            if text and not (msg.get("from") or {}).get("is_bot"):
                tags = []
                if stems and has_profanity(text, stems):
                    tags.append("🤬 нецензурная лексика")
                if is_question(text):
                    tags.append("❓ вопрос")
                if tags:
                    frm = msg.get("from") or {}
                    name = " ".join(x for x in
                                    (frm.get("first_name"),
                                     frm.get("last_name")) if x)
                    fwd = api(session, token, "forwardMessage",
                              chat_id=admin_id, from_chat_id=chat["id"],
                              message_id=msg.get("message_id"))
                    if fwd.get("ok"):
                        # Ссылка на комментарий: группа приватная, поэтому
                        # формат t.me/c/<id без -100>/<сообщение> — открывается
                        # у участников группы прямо в приложении
                        link = ("https://t.me/c/"
                                + str(chat["id"]).removeprefix("-100")
                                + "/" + str(msg.get("message_id")))
                        note = (f"⚠️ Комментарий в обсуждениях — "
                                f"{' + '.join(tags)}\nАвтор: {name} "
                                f"(@{frm.get('username', '-')})\n"
                                f"Перейти к комментарию: {link}")
                        sent = api(session, token, "sendMessage",
                                   chat_id=admin_id, text=note,
                                   disable_web_page_preview=True)
                        if sent.get("ok"):
                            # reply на оповещение или пересылку → ответ
                            # бота на этот комментарий
                            remember_alert(sent["result"]["message_id"],
                                           chat["id"], msg.get("message_id"))
                            remember_alert(fwd["result"]["message_id"],
                                           chat["id"], msg.get("message_id"))
                    log(f"комментарий в обсуждениях ({'; '.join(tags)}) "
                        f"от {name} (@{frm.get('username', '-')})")
        # channel_post (свои посты канала), edited_message, прочие группы — мимо
        return True
    frm = msg.get("from") or {}
    if frm.get("is_bot"):
        return True
    # Свои сообщения владельца: reply на оповещение → ответ ботом на
    # комментарий в обсуждениях; остальное — не пересылать обратно
    if frm.get("id") is not None and str(frm["id"]) == str(admin_id):
        ref = msg.get("reply_to_message") or {}
        target = load_alert_map().get(str(ref.get("message_id")))
        if target is None:
            log("своё сообщение пропущено (не ответ на оповещение)")
            return True
        text = msg.get("text") or msg.get("caption") or ""
        if not text:
            log("ответ пустой (без текста) — пропущен")
            return True
        sent = api(session, token, "sendMessage", chat_id=target["chat"],
                   text=text, reply_to_message_id=target["comment"])
        if not sent.get("ok"):
            log(f"ОШИБКА ответа в обсуждениях: {sent.get('description', '?')}")
            return False  # offset не двигаем — повторится при следующем запуске
        log(f"ответ опубликован в обсуждениях "
            f"(комментарий {target['comment']})")
        return True
    name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x)
    fwd = api(session, token, "forwardMessage",
              chat_id=admin_id, from_chat_id=chat["id"],
              message_id=msg.get("message_id"))
    if not fwd.get("ok"):
        log(f"ОШИБКА пересылки (update {upd.get('update_id')}): "
            f"{fwd.get('description', '?')}")
        return False
    log(f"переслал сообщение от {name} (@{frm.get('username', '-')})")
    # Жалоба: человек переслал комментарий из группы обсуждений —
    # шлём отдельную пометку со ссылкой на исходный комментарий
    origin = msg.get("forward_origin") or {}
    if (discussion_id is not None and origin.get("type") == "chat"
            and (origin.get("chat") or {}).get("id") == discussion_id):
        link = ("https://t.me/c/" + str(discussion_id).removeprefix("-100")
                + "/" + str(origin.get("message_id")))
        api(session, token, "sendMessage", chat_id=admin_id,
            text=f"🚩 Жалоба на комментарий\nПерейти к комментарию: {link}",
            disable_web_page_preview=True)
        # reply на жалобу или на пересланный комментарий → ответ бота
        remember_alert(fwd["result"]["message_id"], discussion_id,
                       origin.get("message_id"))
        log(f"жалоба на комментарий ({link}) от {name} "
            f"(@{frm.get('username', '-')})")
    rep = api(session, token, "sendMessage", chat_id=chat["id"], text=THANK_YOU)
    if not rep.get("ok"):
        log(f"авто-ответ автору не ушёл ({rep.get('description', '?')}) — не критично")
    return True


def run_pass(session: requests.Session, token: str, admin_id: str,
             discussion_id: int | None, stems: list[str]) -> int:
    """Один проход: забрать новые обновления, обработать, сдвинуть offset.
    Возвращает число пересланных сообщений."""
    # Сначала авто-откреп: Telegram мог закрепить копию нового поста канала
    unpin_channel_copy(session, token, discussion_id)
    offset = load_offset()
    # timeout=0 — короткий опрос: API отвечает сразу, без ожидания новых
    # сообщений (долгий опрос не нужен — задача Планировщика приходит
    # каждые 2 минуты)
    data = api(session, token, "getUpdates", net_timeout=60, offset=offset,
               timeout=0)
    if not data.get("ok"):
        log(f"ОШИБКА getUpdates: {data.get('description', '?')}")
        return 0
    forwarded = 0
    for upd in data.get("result", []):
        if handle_update(session, token, admin_id, upd, discussion_id, stems):
            save_offset(upd["update_id"] + 1)  # двигаем после каждого успеха
            if (upd.get("message") or {}).get("chat", {}).get("type") == "private":
                forwarded += 1
    return forwarded


def main() -> int:
    parser = argparse.ArgumentParser(description="Приём сообщений читателей канала")
    parser.add_argument("--loop", action="store_true",
                        help="работать постоянно (опрос каждые 15 сек)")
    args = parser.parse_args()

    env = load_env()
    token = env.get("BOT_TOKEN", "")
    admin_id = env.get("ADMIN_CHAT_ID", "")
    if not token or "ВСТАВЬТЕ" in token:
        log("ОШИБКА: в .env нет BOT_TOKEN")
        return 1
    if not admin_id:
        log("ОШИБКА: в .env нет ADMIN_CHAT_ID — куда пересылать сообщения?")
        return 1

    # Группа обсуждений для модерации комментариев (необязательно)
    discussion_raw = env.get("DISCUSSION_CHAT_ID", "").strip()
    discussion_id = None
    if discussion_raw.lstrip("-").isdigit():
        discussion_id = int(discussion_raw)
    stems = load_profanity()

    session = requests.Session()
    session.proxies = {"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL}

    if args.loop:
        log("режим --loop: опрос каждые 15 сек, остановка Ctrl+C")
        while True:
            if proxy_alive():
                run_pass(session, token, admin_id, discussion_id, stems)
            else:
                log(f"прокси {PROXY_HOST}:{PROXY_PORT} недоступен (Psiphon не запущен?)")
            time.sleep(POLL_INTERVAL)
    else:
        # Один проход — для задачи Планировщика: лежащий прокси не ошибка,
        # работа продолжится при следующем запуске
        if not proxy_alive():
            log(f"прокси {PROXY_HOST}:{PROXY_PORT} недоступен (Psiphon не запущен?), "
                "перенесено")
            return 0
        n = run_pass(session, token, admin_id, discussion_id, stems)
        if n:
            log(f"обработано новых сообщений: {n}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
