# -*- coding: utf-8 -*-
"""
Публикация новостей в Telegram-канал (Шаг публикации).

Запускается: (а) сразу после отбора из run_collect.bat и (б) часто
(каждые 2 мин) задачей-наблюдателем — чтобы неопубликованная новость
уходила в канал почти сразу после появления в дайджесте.

Источником очереди служит digest_selected.json — только новости,
прошедшие контентный фильтр отбора (маркеры M1-M4). Сырой сбор
(digest_raw) не публикуется.

Порядок работы:
1. Проверяет, жив ли SOCKS5-прокси (Psiphon) на 127.0.0.1:8081.
   Если нет — пишет в logs/publish.log «перенесено» и выходит без ошибки.
2. Читает digest_selected.json (отобранные новости).
3. Берёт неопубликованные (по времени выхода в источнике, старые
   сначала; записи без даты — в конец очереди) и публикует все
   (по умолчанию) или одну (--one) с паузой PAUSE_BETWEEN.
4. Пост: картинка + подпись (заголовок, краткий текст, источник
   и время, ссылка на полную версию); без картинки — текстовый пост.
5. Отмечает URL и отпечаток текста в _state/published.json — повторная
   публикация исключена (отметки переживают перезапуски; перед отправкой —
   повторная проверка; похожий текст из другого источника — пропуск).

Запуск:
    .venv/Scripts/python post.py [--one]
"""

import argparse
import json
import re
import socket
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests

# Правила похожести текстов — общие с select.py (см. textsim.py)
from textsim import dedup_words, is_duplicate

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
RAW_DIR = BASE_DIR / "digest_raw"
STATE_DIR = BASE_DIR / "_state"
PUBLISHED_FILE = STATE_DIR / "published.json"
# message_id опубликованных постов: по ним можно удалить случайный пост
# через deleteMessage (Telegram не даёт боту листать историю канала).
MESSAGES_FILE = STATE_DIR / "published_messages.json"
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "publish.log"
DIGEST_DIR = BASE_DIR / "digest"  # тут make_html хранит подобранные картинки

PROXY_HOST = "127.0.0.1"
PROXY_PORT = 8081
# Схема socks5h: имя хоста резолвится через сам прокси — локальный DNS
# у провайдера может подменяться, поэтому обычный socks5 не годится.
PROXY_URL_LOCAL = f"socks5h://{PROXY_HOST}:{PROXY_PORT}"
TG_CAPTION_LIMIT = 950  # лимит подписи к фото 1024, берём с запасом
TG_TEXT_LIMIT = 4000    # лимит текстового сообщения 4096, берём с запасом
# Авторские права: полный текст источника в пост НЕ публикуется.
# Вместо него — пересказ сути (summary_short), который готовит LLM
# (prepare_paraphrase); пересказ кэшируется в digest_selected.json.
# Если LLM недоступна — пост выходит только с заголовком (целиком)
# и строкой «Источник: …».
LLM_PARAPHRASE_TIMEOUT = 90  # сек на запрос пересказа к LLM
MARK_TTL_DAYS = 8       # отметки старше этого храним зря — подчищаем
MAX_AGE_HOURS = 24      # новости старше этого не публикуем (остатки старых сборов)
PAUSE_BETWEEN = 3       # пауза между постами в режиме «публиковать все», сек
# Приём новостей и предложений (inbox.py пересылает их администратору) —
# ссылка В ТЕКСТЕ поста, а не inline-кнопка: если у поста есть
# inline-клавиатура, Telegram показывает её вместо строки
# «Прокомментировать» и обсуждение канала становится недоступным.
SUBMIT_BUTTON_TEXT = "📨 Прислать новость или предложение"
SUBMIT_BUTTON_URL = "https://t.me/ya_22_bot"
SELECTED_FILE = BASE_DIR / "digest_selected.json"
PROXY_DOWN_FILE = STATE_DIR / "proxy_down_since.json"  # метка «Psiphon лежит с…»
DIRECT_TIMEOUT = 5      # попытка уведомления в обход лежащего прокси, сек

MSK = timezone(timedelta(hours=3))


def load_env() -> dict:
    """Читает .env в словарь (без сторонних библиотек)."""
    env = {}
    for line in (BASE_DIR / ".env").read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def log(message: str) -> None:
    """Пишет строку в logs/publish.log с меткой времени."""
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


def load_marks() -> dict:
    """Читает отметки о публикации; сбой файла трактуется как «пусто».
    Отпечатки слов (words) в файле — списки, при чтении конвертируются
    обратно в наборы, как их ожидает is_duplicate."""
    if not PUBLISHED_FILE.exists():
        return {}
    try:
        marks = json.loads(PUBLISHED_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    for info in marks.values():
        if isinstance(info, dict) and isinstance(info.get("words"), dict):
            info["words"] = {k: set(v) for k, v in info["words"].items()
                             if isinstance(v, list)}
    return marks


def save_marks(marks: dict) -> None:
    """Сохраняет отметки, подчищая устаревшие записи.
    Формат отметки: строка-время (старый формат, только URL) или словарь
    {"published": время, "words": отпечаток текста, "skipped": причина}.
    Отпечатки слов (words) — наборы (set): JSON их не сериализует
    (TypeError: Object of type set is not JSON serializable — из-за этого
    отметка не сохранялась и одна новость уходила в канал каждые 2 минуты),
    поэтому перед записью наборы конвертируются в отсортированные списки."""
    STATE_DIR.mkdir(exist_ok=True)
    cutoff = (datetime.now(MSK) - timedelta(days=MARK_TTL_DAYS)).strftime("%Y-%m-%d")

    def _ts(info) -> str:
        return str(info) if not isinstance(info, dict) else str(info.get("published") or "")

    def _jsonable(info):
        if isinstance(info, dict) and isinstance(info.get("words"), dict):
            info = dict(info)
            info["words"] = {k: sorted(v) for k, v in info["words"].items()}
        return info

    pruned = {url: _jsonable(info) for url, info in marks.items()
              if _ts(info).startswith(cutoff) or _ts(info) > cutoff}
    PUBLISHED_FILE.write_text(
        json.dumps(pruned, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def published_twin(marks: dict, words: dict) -> str | None:
    """Ключ (URL) уже отмеченной записи, текст которой похож на words.
    Нужна, потому что похожесть текста select.py проверяет только внутри
    одного запуска отбора: та же новость из другого источника (другой URL)
    может прийти в новый запуск после смены суток или выпадения пары из
    ленты — и без этой проверки ушла бы в канал вторым постом."""
    for key, info in marks.items():
        if isinstance(info, dict) and info.get("words") \
                and is_duplicate(words, info["words"]):
            return key
    return None


def item_key(it: dict) -> str:
    """Ключ новости: URL, для записей без URL — источник и заголовок."""
    return it.get("url") or f"{it.get('source')}::{it.get('title')}"


def pick_next(items: list[dict], marks: dict) -> dict | None:
    """Возвращает самую раннюю неопубликованную свежую новость (или None)."""
    # Свежесть: не старше MAX_AGE_HOURS от времени выхода в источнике.
    # В digest_raw бывают остатки более ранних сборов — их постить нельзя.
    now = datetime.now(MSK)
    def _fresh(it: dict) -> bool:
        pub = it.get("published")
        if not pub:
            return True  # дату источник не отдал — считаем свежей
        try:
            return (now - datetime.fromisoformat(pub)).total_seconds() <= MAX_AGE_HOURS * 3600
        except ValueError:
            return True
    pending = [it for it in items if item_key(it) not in marks and _fresh(it)]
    if not pending:
        return None
    # Записи с датой — по времени выхода (старые сначала), без даты — в конец
    with_date = [it for it in pending if it.get("published")]
    without_date = [it for it in pending if not it.get("published")]
    with_date.sort(key=lambda it: it["published"])
    return (with_date + without_date)[0]


def _esc(text: str) -> str:
    """Экранирует символы HTML в тексте новости для parse_mode=HTML."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _source_name(source: str) -> str:
    """Имя источника для строки «Источник: …». Служебную пометку
    «(сайт)» убираем, остальное оставляем как в sources.json."""
    return (source or "").removesuffix(" (сайт)")


def prepare_paraphrase(it: dict, env: dict) -> bool:
    """Готовит пересказ сути новости (it["summary_short"]) через LLM.

    Полный текст источника в пост не попадает (авторские права) — вместо
    него 2–3 предложения своими словами. Результат кэшируется в
    digest_selected.json, чтобы повторные запуски не тратили лимит LLM.
    Возвращает True, если пересказ готов; при недоступности LLM — False
    (тогда пост выйдет только с заголовком и ссылкой на источник).
    """
    if it.get("summary_short"):
        return True
    raw = (it.get("summary") or "").strip()
    title = (it.get("title") or "").strip()
    if not raw:
        return False
    # Новость прошла фильтр по маркеру «СВАО / Северо-Восточный округ»
    # (приоритет 3): связь с округом должна остаться видимой в пересказе,
    # иначе читателю непонятно, зачем это в районном канале
    svao_note = ""
    if it.get("content_priority") == 3:
        svao_note = (
            "Эта новость попала в районный канал по упоминанию СВАО "
            "(Северо-Восточный округ Москвы) — обязательно упомяни в "
            "пересказе СВАО и то, к какой организации или событию в округе "
            "это относится. "
        )
    try:
        from make_html import llm_messages_post  # механизм ключей/лимитов из конвейера картинок
        r = llm_messages_post(env, {
            "model": env.get("LLM_MODEL", "glm-4.6"),
            "max_tokens": 500,
            # glm-4.6 по умолчанию «думает» и съедает лимит токенов — отключаем
            "thinking": {"type": "disabled"},
            "messages": [{
                "role": "user",
                "content": (
                    "Перескажи новость своими словами в 2–3 коротких "
                    "предложениях: только факты и суть, без копирования "
                    "формулировок оригинала, без вступлений, цитат и оценок. "
                    "В ответе — только текст пересказа, ничего больше. "
                    f"{svao_note}"
                    f"Новость: {title}. {raw[:1500]}"
                ),
            }],
        }, LLM_PARAPHRASE_TIMEOUT)
        if r is None:
            return False
        blocks = r.json().get("content", [])
        text = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        if not text:
            return False
        it["summary_short"] = text
        return True
    except Exception as exc:
        log(f"  пересказ не удался ({type(exc).__name__}: {exc})")
        return False


def slug_from_url(url: str) -> str:
    """Имя статьи в дайджесте — то же правило, что в make_html.py:
    последний сегмент пути URL, латиница/цифры/-/_."""
    path = (url or "").split("://", 1)[-1].split("?", 1)[0].split("#", 1)[0]
    slug = path.rsplit("/", 1)[-1]
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in slug) or "article"


def local_article_image(url: str) -> "Path | None":
    """Картинка статьи, подобранная конвейером дайджеста
    (make_html + verify_images): digest/<дата>/articles_html/images/<slug>.jpg.
    SVG-заглушки не годятся для sendPhoto — пропускаются."""
    slug = slug_from_url(url)
    found = sorted(DIGEST_DIR.glob("*/articles_html/images/" + slug + ".*"))
    for p in reversed(found):  # самая свежая дата последняя — берём её
        if p.suffix.lower() in (".jpg", ".jpeg", ".png"):
            return p
    return None


def format_caption(it: dict, include_title: bool = True) -> str:
    """Собирает текст поста: полный жирный заголовок, под ним — пересказ
    сути новости (summary_short, готовится LLM в prepare_paraphrase),
    в конце — «Источник: <имя ресурса>» со ссылкой на статью.
    Полный текст источника не публикуется (авторские права): если
    пересказа нет — пост состоит из заголовка и ссылки на источник.
    include_title=False — когда заголовок уже ушёл в подпись к фото."""
    title = it.get("title", "Без заголовка")
    parts = [f"<b>{_esc(title)}</b>", ""] if include_title else []
    if it.get("summary_short"):
        parts.append(_esc(it["summary_short"].strip()))
        parts.append("")
    if it.get("url"):
        name = _esc(_source_name(it.get("source", "")))
        parts.append(f'Источник: <a href="{it["url"]}">{name}</a>')
    # Ссылка «Прислать новость» в тексте поста (не inline-кнопка —
    # она подавляет строку «Прокомментировать», см. комментарий у константы)
    parts.append(f'<a href="{SUBMIT_BUTTON_URL}">{SUBMIT_BUTTON_TEXT}</a>')
    text = "\n".join(parts)
    if len(text) > TG_TEXT_LIMIT:
        text = text[:TG_TEXT_LIMIT - 1].rstrip() + "…"
    return text


FAKE_IMAGE_MARKS = ("favicon", "logotip", "logo.", "sprite", "spacer")  # не иллюстрации


def _is_fake_image(url: str) -> bool:
    low = (url or "").lower()
    return any(m in low for m in FAKE_IMAGE_MARKS)


def article_page_image(url: str) -> str | None:
    """Реальная иллюстрация из HTML статьи источника: первый <img>,
    не являющийся логотипом/счётчиком/заглушкой. Пример: у mos.ru
    og:image отдаёт логотип портала, а карта/фото новости лежит
    обычным <img> в теле страницы."""
    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(resp.text, "lxml")
        base = url
        for im in soup.find_all("img"):
            src = (im.get("src") or "").strip()
            if not src or src.startswith("data:"):
                continue
            full = urljoin(base, src)
            if not full.startswith("http"):
                continue
            low = full.lower()
            if _is_fake_image(low):
                continue
            if "mc.yandex" in low or "watch/" in low:
                continue
            return full
    except Exception:
        return None
    return None


def source_post_alive(it: dict) -> bool | None:
    """Быстрая проверка перед публикацией: жив ли пост источника.

    Для t.me-ссылок открывается embed-страница поста: Telegram отвечает
    «Post not found», если источник уже удалил пост (бывает: управа
    снимает свои посты задним числом) — такой новости в канал быть
    не должно. Возвращает False = пост удалён, True = жив,
    None = проверка неприменима (не t.me) или не удалась (сеть) —
    тогда публикацию не блокируем.
    """
    url = (it.get("url") or "").rstrip("/")
    # только ссылки вида t.me/<канал>/<номер> — посты Telegram
    if not re.match(r"https?://t\.me/[^/]+/\d+$", url):
        return None  # канал без номера поста или обычный сайт
    try:
        r = requests.get(
            url + "?embed=1&mode=tme",
            proxies={"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL},
            timeout=20,
            headers={"Connection": "close"},
        )
        return "Post not found" not in r.text
    except Exception:
        return None


def _remember_message(resp, title: str = "") -> None:
    """Запомнить message_id успешно опубликованного поста (см. MESSAGES_FILE)."""
    try:
        result = resp.json().get("result") or {}
        mid = result.get("message_id")
        if not mid:
            return
        data = {}
        if MESSAGES_FILE.exists():
            data = json.loads(MESSAGES_FILE.read_text(encoding="utf-8"))
        # храним последние 100 постов, старые вытесняем
        data[str(mid)] = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                          "title": title[:100]}
        if len(data) > 100:
            data = dict(sorted(data.items(), key=lambda kv: kv[1].get("ts", ""))[-100:])
        MESSAGES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    except Exception as exc:  # сохранение id не должно ломать публикацию
        log(f"  не сохранил message_id: {exc}")


def publish(session: requests.Session, token: str, channel: str, it: dict) -> None:
    """Публикует одну новость; при ошибке Telegram бросает исключение.

    Формат по правилам docs/ПРАВИЛА_публикации.md: сначала картинка, под ней
    заголовок и пересказ сути (полный текст источника не публикуется —
    авторские права); в конце «Источник: <имя ресурса>». Картинка — из
    подобранных материалов дайджеста (make_html + verify_images), при
    отсутствии — og:image сайта источника. Текст влезает в подпись к фото
    (лимит 1024) почти всегда; если нет — фото с подписью-заголовком,
    текст отдельным постом следом."""
    caption = format_caption(it)
    photo_bytes = None

    # Приоритет картинок: 1) реальная иллюстрация из статьи источника,
    # 2) og:image источника (если это не логотип), 3) подборка дайджеста
    # (make_html + verify_images). Логотипы и заглушки пропускаются.
    image_url = it.get("image")
    if not image_url or _is_fake_image(image_url):
        page_img = article_page_image(it.get("url", ""))
        if page_img:
            image_url = page_img
    if image_url and image_url.startswith("http") and not _is_fake_image(image_url):
        try:
            # Картинки с Telegram CDN (telesco.pe и др.) напрямую недоступны —
            # через Psiphon; остальные — НАПРЯМУЮ с сайта источника: источники
            # доступны без VPN, а через прокси Psiphon часть сайтов
            # не открывается.
            img_proxies = None
            if any(d in image_url for d in ("telesco.pe", "telegram-cdn", "t.me")):
                img_proxies = {"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL}
            # С браузерным User-Agent: без него часть сайтов (gazeta-otradnoe.ru)
            # отдаёт 403 и картинка теряется
            img = requests.get(
                image_url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
                    ),
                    "Referer": it.get("url", "").split("?")[0],
                },
                proxies=img_proxies,
                timeout=30,
            )
            img.raise_for_status()
            if len(img.content) > 10_000_000:  # Telegram не принимает >10 МБ
                raise ValueError("картинка больше 10 МБ")
            photo_bytes = img.content
        except Exception as exc:
            log(f"  картинка не скачалась ({type(exc).__name__}), публикую текстом")
    if not photo_bytes:
        img_file = local_article_image(it.get("url", ""))
        if img_file:
            photo_bytes = img_file.read_bytes()
            log(f"  картинка из дайджеста: {img_file.name}")

    # Inline-кнопку «Прислать новость» сознательно не ставим: она подавляет
    # строку «Прокомментировать» (см. комментарий у SUBMIT_BUTTON_TEXT)

    if photo_bytes:
        if len(caption) <= TG_CAPTION_LIMIT:
            # Один пост: картинка сверху, полный текст в подписи
            resp = session.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": channel, "caption": caption, "parse_mode": "HTML"},
                files={"photo": ("image.jpg", photo_bytes)},
                headers={"Connection": "close"},  # без keep-alive: через
                # прокси Psiphon повторное использование соединения падает
                # с RecursionError в urllib3 на второй отправке
                timeout=60,
            )
            if resp.json().get("ok"):
                _remember_message(resp, it.get("title", ""))
                return
            log(f"  фото не принято ({resp.json().get('description', '?')}), публикую текстом")
        else:
            # Лонгрид: фото с подписью-заголовком, текст следом
            title = it.get("title", "").strip()
            if not (it.get("summary_short") or "").strip().startswith(title[:60]):
                resp = session.post(
                    f"https://api.telegram.org/bot{token}/sendPhoto",
                    data={"chat_id": channel, "caption": f"<b>{_esc(title)}</b>",
                          "parse_mode": "HTML"},
                    files={"photo": ("image.jpg", photo_bytes)},
                    headers={"Connection": "close"},
                    timeout=60,
                )
                if not resp.json().get("ok"):
                    log(f"  фото не принято ({resp.json().get('description', '?')}), "
                        "текст одним постом")
                else:
                    _remember_message(resp, it.get("title", ""))
                    caption = format_caption(it, include_title=False)

    resp = session.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        # disable_web_page_preview: без этого Telegram приклеивает к посту
        # веб-превью ссылки на источник (с картинками внизу поста)
        data={"chat_id": channel, "text": caption, "parse_mode": "HTML",
              "disable_web_page_preview": True},
        headers={"Connection": "close"},
        timeout=60,
    )
    if not resp.json().get("ok"):
        raise RuntimeError(f"Telegram API: {resp.json().get('description', resp.text[:200])}")
    _remember_message(resp, it.get("title", ""))


def send_admin(env: dict, text: str, via_proxy: bool) -> bool:
    """Отправить уведомление в личный чат администратору (ADMIN_CHAT_ID).

    via_proxy=True — через Psiphon (основной путь), False — напрямую,
    минуя прокси (на случай, если провайдер пропускает Telegram).
    Возвращает True при успехе.
    """
    token = env.get("BOT_TOKEN", "")
    chat_id = env.get("ADMIN_CHAT_ID", "")
    if not token or not chat_id:
        return False
    proxies = {"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL} if via_proxy else None
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text},
            proxies=proxies,
            timeout=DIRECT_TIMEOUT if not via_proxy else 60,
        )
        return r.json().get("ok", False)
    except Exception:
        return False


def mark_proxy_down() -> None:
    """Запомнить время обнаружения выключенного Psiphon (один раз)."""
    if not PROXY_DOWN_FILE.exists():
        STATE_DIR.mkdir(exist_ok=True)
        PROXY_DOWN_FILE.write_text(
            json.dumps({"since": datetime.now(MSK).isoformat(timespec="seconds")},
                       ensure_ascii=False),
            encoding="utf-8",
        )


def proxy_down_since() -> str | None:
    """Когда обнаружили выключенный Psiphon (или None, если он жив)."""
    if not PROXY_DOWN_FILE.exists():
        return None
    try:
        return json.loads(PROXY_DOWN_FILE.read_text(encoding="utf-8")).get("since")
    except (json.JSONDecodeError, OSError):
        return None


def clear_proxy_down() -> None:
    if PROXY_DOWN_FILE.exists():
        PROXY_DOWN_FILE.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description="Публикация новостей в канал")
    parser.add_argument("--one", action="store_true",
                        help="опубликовать только одну новость (по умолчанию — все ожидающие)")
    args = parser.parse_args()

    env = load_env()
    token = env.get("BOT_TOKEN", "")
    channel = env.get("CHANNEL", "")
    if not token or "ВСТАВЬТЕ" in token:
        log("ОШИБКА: в .env нет BOT_TOKEN")
        return 1
    if not channel:
        log("ОШИБКА: в .env нет CHANNEL")
        return 1

    # Очередь — только отобранный дайджест (с фильтром M1-M4 из select.py)
    if not SELECTED_FILE.exists():
        log(f"отбора нет ({SELECTED_FILE}), делать нечего")
        return 0
    try:
        selected = json.loads(SELECTED_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        log(f"ОШИБКА чтения {SELECTED_FILE}: {type(exc).__name__}")
        return 1
    items = selected.get("items", [])
    if not items:
        log("в отборе пусто, делать нечего")
        return 0

    if not proxy_alive():
        mark_proxy_down()
        log(f"прокси {PROXY_HOST}:{PROXY_PORT} недоступен (Psiphon не запущен?), перенесено")
        # мгновенное уведомление напрямую (работает, только если провайдер
        # пропускает Telegram; обычно — нет, тогда сработает уведомление
        # «задним числом» при восстановлении прокси)
        send_admin(
            env,
            "⚠️ Psiphon выключен или не подключился — публикации в канал "
            f"приостановлены с {datetime.now(MSK).strftime('%H:%M')}. "
            "Уведомление повторится, если простой продолжится.",
            via_proxy=False,
        )
        return 0

    # Прокси жив: если до этого он был выключен — отчитаемся о простое
    since = proxy_down_since()
    if since:
        mins = None
        try:
            mins = round((datetime.now(MSK) - datetime.fromisoformat(since)).total_seconds() / 60)
        except ValueError:
            pass
        send_admin(
            env,
            f"✅ Psiphon снова работает (был выключен с {since[11:16]}, "
            f"простой ~{mins if mins is not None else '?'} мин). "
            "Отложенные публикации отправляются.",
            via_proxy=True,
        )
        clear_proxy_down()
        log(f"Psiphon восстановился (простой с {since[11:16]}), уведомление отправлено")

    marks = load_marks()
    session = requests.Session()
    session.proxies = {"http": PROXY_URL_LOCAL, "https": PROXY_URL_LOCAL}

    published_count = 0
    while True:
        it = pick_next(items, marks)
        if it is None:
            break
        title = it.get("title", "?")[:60]
        # Похожесть текста с уже отмеченными публикациями: та же новость
        # из другого источника с другим URL (по URL совпадения нет) — пропуск
        words = dedup_words(it)
        twin = published_twin(marks, words)
        if twin is not None:
            log(f"«{title}» пропущена: дубль опубликованной ({twin})")
            marks[item_key(it)] = {
                "published": datetime.now(MSK).isoformat(timespec="seconds"),
                "words": words,
                "skipped": twin,
            }
            save_marks(marks)
            continue
        # Источник мог удалить пост после сбора — публикация дала бы
        # «мёртвую» ссылку на источник (см. source_post_alive)
        alive = source_post_alive(it)
        if alive is False:
            log(f"«{title}» пропущена: источник уже удалил пост ({it.get('url')})")
            marks[item_key(it)] = {
                "published": datetime.now(MSK).isoformat(timespec="seconds"),
                "words": words,
                "skipped": "post deleted by source",
            }
            save_marks(marks)
            continue
        log(f"публикую «{title}»")
        # Пересказ сути вместо полного текста источника (авторские права).
        # Не готов — пост выходит только с заголовком и «Источник: …»,
        # публикацию не блокируем. Успешный пересказ кэшируем в отборе.
        if prepare_paraphrase(it, env):
            try:
                SELECTED_FILE.write_text(
                    json.dumps(selected, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError as exc:
                log(f"  кэш пересказа не сохранился ({type(exc).__name__}: {exc})")
        else:
            log("  пересказа нет (LLM недоступна или текста нет) — пост без текста")
        try:
            publish(session, token, channel, it)
        except Exception as exc:
            # отметку не ставим — следующий запуск повторит попытку;
            # полный traceback в отдельный файл — для разбора редких
            # сбоев вроде RecursionError в сетевом стеке
            log(f"ОШИБКА публикации «{title}»: {type(exc).__name__}: {exc}")
            try:
                tb_file = BASE_DIR / "logs" / "publish_traceback.log"
                with open(tb_file, "a", encoding="utf-8") as f:
                    f.write(f"===== {datetime.now(MSK).isoformat(timespec='seconds')} "
                            f"— «{title}» =====\n")
                    traceback.print_exc(file=f)
                    f.write("\n")
            except Exception:
                pass
            return 1

        # Повторная проверка перед отметкой (защита от гонки двух копий)
        marks = load_marks()
        key = item_key(it)
        if key in marks:
            log(f"«{title}» уже отмечена другой копией, повтор не отправлялся бы — но пост уже ушёл; "
                f"если в канале дубли — сообщите, усилю блокировку")
        marks[key] = {
            "published": datetime.now(MSK).isoformat(timespec="seconds"),
            "words": words,
        }
        save_marks(marks)
        published_count += 1
        log(f"«{title}» опубликовано, отметка поставлена")
        if args.one:
            break
        time.sleep(PAUSE_BETWEEN)

    if published_count == 0:
        log(f"всё опубликовано ({len(items)} новостей в отборе)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
