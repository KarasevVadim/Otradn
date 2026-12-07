# -*- coding: utf-8 -*-
"""Погодные посты в Telegram-канал «Отрадное».

Два режима:
  (по умолчанию)  — утренний пост: погода сейчас + на сегодня;
  --evening       — вечерний пост: прогноз на завтра.

Данные: бесплатный API Open-Meteo по координатам центра района
Отрадное (без ключа; сайт открыт напрямую, прокси не нужен).
Публикация — Bot API через прокси Psiphon (Telegram без него
недоступен). К посту прикладывается своя иллюстрация по типу
погоды (weather_images/<категория>.jpg, рисуются скриптом
_probe/make_weather_art.py).

Защита от повторов: отметка в _state/weather_posted.json — один
утренний и один вечерний пост в сутки. Задачи Планировщика (7:00 и
18:00) повторяют попытку каждый час; окна поста: утро 04:00–10:00,
вечер 17:00–23:30 (если компьютер был выключен — задача догоняет
при включении, но только внутри окна). --force игнорирует отметку
и окно — только для ручного теста.

Запуск:
    .venv/Scripts/python weather_post.py [--evening] [--force]
"""

import argparse
import json
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
STATE_DIR = BASE_DIR / "_state"
STATE_FILE = STATE_DIR / "weather_posted.json"
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "weather.log"
IMAGES_DIR = BASE_DIR / "weather_images"

# Координаты района Отрадное (СВАО Москвы) — у метро «Отрадное».
# Проверено реверс-геокодингом: «район Отрадное, Москва».
# Не путать с городом Отрадное Дмитровского округа МО (56.34, 37.45)
LAT, LON = 55.8658, 37.6083
API_URL = "https://api.open-meteo.com/v1/forecast"

# Telegram только через Psiphon (см. CLAUDE.md)
PROXY_HOST, PROXY_PORT = "127.0.0.1", 8081
PROXY_URL_LOCAL = f"socks5h://{PROXY_HOST}:{PROXY_PORT}"

# Часовой пояс Москвы
MSK = timezone(timedelta(hours=3))

# Окно поста: если компьютер был выключен в момент планового запуска,
# задача догоняет при включении (StartWhenAvailable), но только внутри окна:
# утренний — с 04:00 до 10:00, вечерний — с 17:00 до 23:30.
# Нижняя граница отсекает «полуночные» догоняющие запуски (например, в 01:08
# ночи), которые раньше проходили проверку «позже 23:30?» и публиковались,
# закрывая отметкой весь следующий вечер.
POST_WINDOW = {
    "morning": ((4, 0), (10, 0)),
    "evening": ((17, 0), (23, 30)),
}

# Повторы запроса погоды: сразу после пробуждения/включения компьютера
# сеть ещё не поднялась (DNS не отвечает), поэтому при ошибке ждём и
# пробуем снова. Суммарно укладываемся в ~4,5 минуты, чтобы не попасть
# под лимит Планировщика «остановить задачу через 5 минут».
WEATHER_RETRIES = 6
WEATHER_RETRY_PAUSE = 30  # секунд между попытками

TG_CAPTION_LIMIT = 950  # лимит подписи к фото 1024, с запасом

SUBMIT_BUTTON_TEXT = "📨 Прислать новость или предложение"
SUBMIT_BUTTON_URL = "https://t.me/ya_22_bot"
SOURCE_HTML = 'Источник: <a href="https://open-meteo.com/">Open-Meteo</a>'

# Описание и эмодзи по кодам погоды WMO (словарь Open-Meteo)
WMO = {
    0: ("ясно", "☀️"), 1: ("преимущественно ясно", "🌤"),
    2: ("переменная облачность", "⛅️"), 3: ("пасмурно", "☁️"),
    45: ("туман", "🌫"), 48: ("туман с изморозью", "🌫"),
    51: ("лёгкая морось", "🌦"), 53: ("морось", "🌦"),
    55: ("сильная морось", "🌧"), 56: ("лёгкая ледяная морось", "🌧"),
    57: ("ледяная морось", "🌧"), 61: ("небольшой дождь", "🌦"),
    63: ("дождь", "🌧"), 65: ("сильный дождь", "🌧"),
    66: ("лёгкий ледяной дождь", "🌧"), 67: ("ледяной дождь", "🌧"),
    71: ("небольшой снег", "🌨"), 73: ("снег", "🌨"),
    75: ("сильный снег", "❄️"), 77: ("снежные зёрна", "🌨"),
    80: ("кратковременный дождь", "🌦"), 81: ("ливень", "🌧"),
    82: ("сильный ливень", "🌧"), 85: ("небольшой снегопад", "🌨"),
    86: ("снегопад", "🌨"), 95: ("гроза", "⛈"),
    96: ("гроза с градом", "⛈"), 99: ("сильная гроза с градом", "⛈"),
}

MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря")
WEEKDAYS = ("понедельник", "вторник", "среда", "четверг",
            "пятница", "суббота", "воскресенье")


def log(message: str) -> None:
    """Пишет строку в logs/weather.log с меткой времени."""
    LOG_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(MSK).strftime("%Y-%m-%d %H:%M:%S")
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(f"{stamp}  {message}\n")
    print(f"{stamp}  {message}")


def load_env() -> dict:
    """Читает .env (тот же формат, что в post.py)."""
    env = {}
    for line in (BASE_DIR / ".env").read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def already_posted(mode: str) -> bool:
    """Публиковался ли этот режим (morning/evening) уже сегодня."""
    if not STATE_FILE.exists():
        return False
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    return data.get(mode) == datetime.now(MSK).strftime("%Y-%m-%d")


def mark_posted(mode: str) -> None:
    """Записать отметку «этот режим сегодня уже публиковался»."""
    STATE_DIR.mkdir(exist_ok=True)
    data = {}
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    data[mode] = datetime.now(MSK).strftime("%Y-%m-%d")
    STATE_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def fetch_weather(evening: bool) -> dict:
    """Запрос к Open-Meteo. Утром — «сейчас» + сегодня; вечером — завтра."""
    params = {
        "latitude": LAT, "longitude": LON,
        "timezone": "Europe/Moscow",
        "wind_speed_unit": "ms",
        "daily": ("temperature_2m_max,temperature_2m_min,"
                  "precipitation_sum,precipitation_probability_max,"
                  "weather_code,wind_speed_10m_max,sunrise,sunset"),
        # завтра = 2 дня (индекс 1)
        "forecast_days": 2 if evening else 1,
        "hourly": "temperature_2m,precipitation_probability",
    }
    if not evening:
        params["current"] = ("temperature_2m,apparent_temperature,"
                             "weather_code,wind_speed_10m,"
                             "relative_humidity_2m,surface_pressure")
    # таймаут 15 с: при повторах нужно, чтобы все попытки
    # уложились в лимит задачи Планировщика (5 минут)
    r = requests.get(API_URL, params=params, timeout=15)
    r.raise_for_status()
    return r.json()


def wmo_text(code) -> str:
    """«пасмурно» по коду WMO; неизвестный код — без описания."""
    return WMO.get(int(code or 0), ("", ""))[0]


def wmo_emoji(code) -> str:
    return WMO.get(int(code or 0), ("", "🌡"))[1]


def wmo_image(code) -> Path | None:
    """Иллюстрация по категории погоды (weather_images/<категория>.jpg)."""
    c = int(code or 0)
    if c <= 1:
        cat = "sun"
    elif c == 2:
        cat = "partly"
    elif c == 3:
        cat = "overcast"
    elif c in (45, 48):
        cat = "fog"
    elif c >= 95:
        cat = "thunder"
    elif c in (71, 73, 75, 77, 85, 86):
        cat = "snow"
    else:
        cat = "rain"  # 51–57, 61–67, 80–82
    path = IMAGES_DIR / (cat + ".jpg")
    return path if path.exists() else None


def fmt_t(t) -> str:
    """Температура со знаком, без «+0°» (ноль без знака)."""
    return "0°" if -0.5 < t < 0.5 else f"{t:+.0f}°"


def hourly_at(w: dict, hh: int) -> float | None:
    """Температура по часовому прогнозу в HH:00 сегодня."""
    times = w.get("hourly", {}).get("time", [])
    temps = w.get("hourly", {}).get("temperature_2m", [])
    today = datetime.now(MSK).strftime("%Y-%m-%d")
    stamp = f"{today}T{hh:02d}:00"
    if stamp in times:
        return temps[times.index(stamp)]
    return None


def mmhg(hpa) -> int:
    """Давление из гПа в мм рт. ст."""
    return round(hpa * 0.750062)


def day_line(day: dict) -> str:
    """«от 0° до +4°, небольшой дождь» — суть погоды на день."""
    code = day["weather_code"][0]
    desc = wmo_text(code) or wmo_emoji(code)
    return (f"от {fmt_t(day['temperature_2m_min'][0])} "
            f"до {fmt_t(day['temperature_2m_max'][0])}, {desc}")


def footer() -> list[str]:
    """Источник и кнопка «Прислать новость» — конец любого поста."""
    return ["", SOURCE_HTML,
            f'<a href="{SUBMIT_BUTTON_URL}">{SUBMIT_BUTTON_TEXT}</a>']


def morning_text(w: dict) -> str:
    """Развёрнутый утренний пост: сейчас, разбивка дня, солнце."""
    cur = w["current"]
    t, feels = cur["temperature_2m"], cur["apparent_temperature"]
    code = cur["weather_code"]
    desc = wmo_text(code) or wmo_emoji(code)
    now = datetime.now(MSK)
    day = w["daily"]
    prob = day["precipitation_probability_max"][0]
    mm = day["precipitation_sum"][0] or 0

    lines = [
        f"{wmo_emoji(code)} Погода в Отрадном — "
        f"{WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]}",
        "",
        f"Сейчас: {fmt_t(t)}, ощущается как {fmt_t(feels)}, {desc}",
        f"Ветер: {cur['wind_speed_10m']:.0f} м/с · "
        f"влажность {cur['relative_humidity_2m']:.0f}% · "
        f"давление {mmhg(cur['surface_pressure'])} мм рт. ст.",
        "",
        f"Сегодня: {day_line(day)}"
        + (f", вероятность {prob}%" if prob else ""),
    ]

    # разбивка утра/дня/вечера по часовому прогнозу
    parts = []
    for hh, label in ((9, "утром"), (14, "днём"), (19, "вечером")):
        temp = hourly_at(w, hh)
        if temp is not None:
            parts.append(f"{label} {fmt_t(temp)}")
    if parts:
        lines.append(" · ".join(parts))

    sr = day["sunrise"][0][11:16]
    st = day["sunset"][0][11:16]
    lines.append(f"Солнце: восход {sr} · закат {st}")
    lines += footer()

    text = "\n".join(lines)
    if len(text) > TG_CAPTION_LIMIT:
        text = text[:TG_CAPTION_LIMIT - 1].rstrip() + "…"
    return text


def evening_text(w: dict) -> str:
    """Развёрнутый вечерний пост: прогноз на завтра (индекс 1)."""
    daily = w["daily"]
    day = {k: [v[1]] for k, v in daily.items()}
    tomorrow = datetime.now(MSK) + timedelta(days=1)
    code = day["weather_code"][0]
    prob = daily["precipitation_probability_max"][1]
    mm = daily["precipitation_sum"][1] or 0
    wind = daily["wind_speed_10m_max"][1]

    lines = [
        f"{wmo_emoji(code)} Погода в Отрадном на завтра — "
        f"{WEEKDAYS[tomorrow.weekday()]}, {tomorrow.day} "
        f"{MONTHS[tomorrow.month - 1]}",
        "",
        day_line(day),
    ]
    rain_bits = []
    if prob:
        rain_bits.append(f"вероятность {prob}%")
    if mm >= 1:
        rain_bits.append(f"до {mm:.0f} мм")
    if rain_bits:
        lines.append("Осадки: " + ", ".join(rain_bits))
    if wind:
        lines.append(f"Ветер: до {wind:.0f} м/с")
    sr = daily["sunrise"][1][11:16]
    st = daily["sunset"][1][11:16]
    lines.append(f"Солнце: восход {sr} · закат {st}")
    lines += footer()

    text = "\n".join(lines)
    if len(text) > TG_CAPTION_LIMIT:
        text = text[:TG_CAPTION_LIMIT - 1].rstrip() + "…"
    return text


def publish(env: dict, text: str, image: Path | None) -> None:
    """Отправить пост в канал: фото + подпись, без фото — текстом."""
    token = env.get("BOT_TOKEN", "")
    channel = env.get("CHANNEL", "")
    if not token or not channel:
        raise RuntimeError("в .env нет BOT_TOKEN или CHANNEL")
    proxies = {"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL}

    if image:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendPhoto",
            data={"chat_id": channel, "caption": text, "parse_mode": "HTML"},
            files={"photo": (image.name, image.read_bytes())},
            proxies=proxies,
            headers={"Connection": "close"},
            timeout=120,
        )
        if r.json().get("ok"):
            return
        log(f"  фото не принято ({r.json().get('description', '?')}), "
            "публикую текстом")

    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={"chat_id": channel, "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": True},
        proxies=proxies,
        headers={"Connection": "close"},
        timeout=60,
    )
    if not r.json().get("ok"):
        raise RuntimeError(f"Telegram API: {r.json().get('description', r.text[:200])}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Погодный пост в канал")
    parser.add_argument("--evening", action="store_true",
                        help="прогноз на завтра (вечерний пост)")
    parser.add_argument("--force", action="store_true",
                        help="ручной тест: игнорировать отметку и окно")
    args = parser.parse_args()
    mode = "evening" if args.evening else "morning"

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if not args.force and already_posted(mode):
        log(f"{mode}: сегодня уже публиковался — пропуск")
        return 0

    # Окно поста (см. POST_WINDOW): догоняющая задача после включения
    # компьютера публикует только внутри окна — ни раньше него (ночные
    # запуски после полуночи), ни позже (опоздавшие после верхней границы)
    if not args.force:
        now = datetime.now(MSK)
        (start_h, start_m), (limit_h, limit_m) = POST_WINDOW[mode]
        cur = (now.hour, now.minute)
        if cur < (start_h, start_m) or cur > (limit_h, limit_m):
            log(f"{mode}: вне окна поста (разрешено "
                f"{start_h:02d}:{start_m:02d}–{limit_h:02d}:{limit_m:02d}) — "
                "пропуск")
            return 0

    # Данные погоды — напрямую (Open-Meteo доступен без прокси).
    # При сетевой ошибке (сеть после включения ещё не поднялась) —
    # повторные попытки с паузой, см. WEATHER_RETRIES.
    w = None
    for attempt in range(1, WEATHER_RETRIES + 1):
        try:
            w = fetch_weather(args.evening)
            break
        except Exception as exc:
            log(f"{mode}: попытка {attempt}/{WEATHER_RETRIES} — погода не "
                f"получилась ({type(exc).__name__}: {exc})")
            if attempt < WEATHER_RETRIES:
                time.sleep(WEATHER_RETRY_PAUSE)
    if w is None:
        log(f"{mode}: сеть так и не поднялась — перенесено "
            "(задача повторит попытку через час)")
        return 1

    text = evening_text(w) if args.evening else morning_text(w)
    code = (w["daily"]["weather_code"][1] if args.evening
            else w["current"]["weather_code"])
    image = wmo_image(code)

    # Публикация — только через прокси Psiphon
    try:
        with socket.create_connection((PROXY_HOST, PROXY_PORT), timeout=5):
            pass
    except OSError:
        log(f"{mode}: прокси {PROXY_HOST}:{PROXY_PORT} недоступен — "
            "пост перенесён (задача повторит попытку через час)")
        return 1

    try:
        publish(load_env(), text, image)
    except Exception as exc:
        log(f"{mode}: ОШИБКА публикации ({type(exc).__name__}: {exc})")
        return 1

    mark_posted(mode)
    log(f"{mode}: пост опубликован"
        + (f" с иллюстрацией {image.name}" if image else " без иллюстрации"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
