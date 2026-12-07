# -*- coding: utf-8 -*-
"""Еженедельный промо-пост с партнёрской ссылкой в канал «Отрадное»
(задача Планировщика OtradnoeNewsReferral).

Правила (согласованы владельцем 2026-12-03, по образцу проекта «О_Кино»):
- плановая публикация — каждый понедельник в 21:00 (время компьютера,
  московское);
- если в понедельник компьютера не было (выключен/нет связи) — пост
  уходит при первом включении после этого момента (триггер «при входе»
  у задачи + StartWhenAvailable);
- догоняется максимум один пропуск: пост выходит не чаще одного раза
  в недельное окно;
- минимальный интервал между постами — 3 дня (72 часа от предыдущего);
  если прошло меньше — публикация откладывается до следующего понедельника.
  Это защищает от серии подряд-постов, когда компьютер не работал
  неделю и дольше.

Состояние: _state/referral_posted.json (last_sent, message_id).
--force — ручной тест: публикует без записи отметки (не сбивает цикл).

Ссылка в тексте «голая» — Telegram показывает предпросмотр сайта
(disable_web_page_preview не ставится). Кнопка «Прислать новость» —
inline-клавиатурой, чтобы предпросмотр был именно по ссылке сервиса.

Публикация — Bot API через прокси Psiphon (Telegram без него
недоступен, см. CLAUDE.md).

Запуск:
    .venv/Scripts/python referral_post.py [--force]
"""

import argparse
import json
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
STATE_DIR = BASE_DIR / "_state"
STATE_FILE = STATE_DIR / "referral_posted.json"
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "referral.log"

# Telegram только через Psiphon (см. CLAUDE.md)
PROXY_HOST, PROXY_PORT = "127.0.0.1", 8081
PROXY_URL_LOCAL = f"socks5h://{PROXY_HOST}:{PROXY_PORT}"

# Минимальный интервал между промо-постами (правило владельца 2026-12-03)
MIN_INTERVAL = timedelta(days=3)

# Час плановой публикации в понедельник
PUBLISH_HOUR = 21

TEXT = (
    "💳 Партнёрская рекомендация: зарубежные виртуальные карты "
    "«Плати по всему миру» — для оплаты зарубежных подписок и сервисов\n\n"
    "https://platipomiru.com/?code=ZGAZYMYC"
)

# Кнопка под постом — как у всех постов канала (inline-клавиатурой,
# чтобы она не мешала предпросмотру ссылки сервиса)
SUBMIT_BUTTON = {
    "inline_keyboard": [[
        {"text": "📨 Прислать новость или предложение",
         "url": "https://t.me/ya_22_bot"}
    ]]
}


def log(message: str) -> None:
    """Пишет строку в logs/referral.log с меткой времени."""
    LOG_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(f"{stamp}  {message}\n")
    print(f"{stamp}  {message}")


def load_env() -> dict:
    """Читает .env (тот же формат, что в post.py / weather_post.py)."""
    env = {}
    for line in (BASE_DIR / ".env").read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def load_state() -> dict:
    """Прочитать состояние промо-постов (или пустое)."""
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    """Сохранить состояние промо-постов."""
    STATE_DIR.mkdir(exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def last_monday_slot(now: datetime) -> datetime:
    """Ближайший прошедший слот «понедельник 21:00» от now (локальное время).

    Если сейчас понедельник до 21:00 — слот ещё предыдущий понедельник."""
    slot = now.replace(hour=PUBLISH_HOUR, minute=0, second=0, microsecond=0)
    days_back = (now.weekday() - 0) % 7  # понедельник = weekday() == 0
    slot -= timedelta(days=days_back)
    if slot > now:
        slot -= timedelta(days=7)
    return slot


def should_publish(now: datetime) -> tuple[bool, str]:
    """Решение о публикации. Возвращает (да/нет, причина для лога)."""
    state = load_state()
    last_raw = state.get("last_sent")
    if not last_raw:
        return True, "промо-постов ещё не было"
    last = datetime.fromisoformat(last_raw)
    if last.tzinfo is not None:
        # в состоянии храним UTC — приводим к наивному локальному времени
        last = last.astimezone().replace(tzinfo=None)
    slot = last_monday_slot(now)
    if last >= slot:
        return False, "пост текущего недельного окна уже отправлен"
    if now - last < MIN_INTERVAL:
        return False, "с прошлого поста прошло меньше 3 дней — ждём следующий понедельник"
    return True, "слот пропущен, интервал ≥3 дней — публикуем догон"


def publish(env: dict) -> int:
    """Отправить пост в канал. Возвращает message_id."""
    token = env.get("BOT_TOKEN", "")
    channel = env.get("CHANNEL", "")
    if not token or not channel:
        raise RuntimeError("в .env нет BOT_TOKEN или CHANNEL")
    payload = {
        "chat_id": channel,
        "text": TEXT,
        # предпросмотр не отключаем — по заданию он должен открываться
        "reply_markup": SUBMIT_BUTTON,
    }
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json=payload,
        proxies={"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL},
        headers={"Connection": "close"},
        timeout=60,
    )
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(
            f"Telegram API: {data.get('description', r.text[:200])}"
        )
    return data["result"]["message_id"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Еженедельный промо-пост")
    parser.add_argument("--force", action="store_true",
                        help="ручной тест: опубликовать сейчас, "
                             "отметку не записывать")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    now = datetime.now()
    if args.force:
        log("force: ручной тест — публикую без записи отметки")
    else:
        ok, reason = should_publish(now)
        log(f"{'публикуем' if ok else 'пропуск'}: {reason}")
        if not ok:
            return 0

    # Публикация — только через прокси Psiphon
    try:
        with socket.create_connection((PROXY_HOST, PROXY_PORT), timeout=5):
            pass
    except OSError:
        log(f"прокси {PROXY_HOST}:{PROXY_PORT} недоступен — перенесено "
            "(задача повторит при следующем входе/запуске)")
        return 1

    try:
        message_id = publish(load_env())
    except Exception as exc:
        log(f"ОШИБКА публикации ({type(exc).__name__}: {exc})")
        return 1

    if not args.force:
        save_state({
            "last_sent": datetime.now(timezone.utc).isoformat(),
            "message_id": message_id,
        })
    log(f"опубликовано #{message_id}"
        + (" (тест, без отметки)" if args.force else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
