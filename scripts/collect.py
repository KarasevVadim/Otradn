# -*- coding: utf-8 -*-
"""
Сборщик новостей для дайджеста района Отрадное (Шаг 2).

Обходит источники из sources.json, забирает материалы за последние N часов,
вытаскивает заголовок, ссылку, дату и краткий текст.

Результат: digest_raw/<дата>.json — «сырой» список новостей для следующих
шагов конвейера (отбор, статья, картинки).

Запуск:
    .venv/Scripts/python collect.py [--hours 24]
"""

import argparse
import json
import re
import socket
import sys
from html import unescape as html_unescape
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
SOURCES_FILE = BASE_DIR / "config" / "sources.json"
RAW_DIR = BASE_DIR / "digest_raw"

# Часовой пояс Москвы (UTC+3)
MSK = timezone(timedelta(hours=3))

# Общие заголовки для HTTP-запросов: без них некоторые сайты отказывают
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9",
}
REQUEST_TIMEOUT = 20  # секунд

# Файл накопления доменов-кандидатов в источники (наполняется из Telegram-постов,
# просматривается и согласовывается вручную; напоминание — задача
# OtradnoeSourcesReminder в Планировщике)
CANDIDATES_FILE = BASE_DIR / "config" / "source_candidates.json"

# Домены, которые не считаются первоисточником новости: мессенджеры, соцсети,
# видеохостинги, донаты, сокращатели ссылок и служебные страницы Telegram
NON_SOURCE_DOMAINS = {
    "t.me", "telegram.me", "telegram.org", "tgstat.ru", "tgstat.com",
    "telemetr.me", "max.ru", "wa.me", "whatsapp.com",
    "vk.com", "vk.ru", "ok.ru", "facebook.com", "instagram.com",
    "x.com", "twitter.com", "youtube.com", "youtu.be", "rutube.ru",
    "boosty.to", "patreon.com", "donationalerts.com",
    "tinyurl.com", "clck.ru", "bit.ly", "is.gd", "goo.gl",
}

# Маркеры рекламного поста в тексте: по закону реклама маркируется
# («Реклама», erid); посевы дополнительно метятся utm_source=tg_posev*
# Ссылку из рекламного поста первоисточником не считаем
AD_TEXT_MARKERS = ("erid", "реклам", "промокод", "медиакит", "купон")

# Прокси Psiphon: через него ходим только в Telegram (t.me напрямую заблокирован).
# Включается полем "proxy": "psiphon" у источника в sources.json.
TELEGRAM_PROXY = "socks5h://127.0.0.1:8081"


def _psiphon_alive() -> bool:
    """Psiphon считается работающим, если его локальный SOCKS-порт открыт."""
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=2):
            return True
    except OSError:
        return False


def _cut_by_word(text: str, limit: int = 1500) -> str:
    """Обрезает текст до limit знаков, не оставляя оборванного слова
    в конце: отступает до последнего пробела и чистит висячую пунктуацию."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sp = cut.rfind(" ")
    if sp > limit * 0.6:  # отступаем, только если не теряем полтекста
        cut = cut[:sp]
    return cut.rstrip(" ,;:–—-.")


def clean_text(text: str) -> str:
    """Убирает лишние пробелы и переносы строк из текста."""
    return " ".join((text or "").split())


def make_title(text: str, limit: int = 120) -> str:
    """Заголовок поста — первый абзац текста (у телеграмных каналов это
    обычно и есть заголовок, часто с эмодзи). Если абзац длиннее лимита —
    обрезается на первом знаке конца фразы (. ! ? : ;), знак сохраняется.
    Если в пределах лимита такого знака нет — поиск продолжается дальше,
    заголовок удлиняется до первого найденного знака. Не считаются концом
    фразы: многоточие («…», «...», «..») и точка внутри числа («5.5»).
    Если знака конца фразы нет во всём абзаце — заголовок остаётся
    целиком, каким бы длинным он ни был. Обрез посреди слова («ступенча»)
    и посреди перечисления («…депутат Егор») не допускается."""
    first = next((ln.strip() for ln in (text or "").split("\n") if ln.strip()), "")
    if len(first) <= limit:
        return first
    for i, ch in enumerate(first):
        if ch == "…":
            continue  # многоточие — продолжение фразы
        if ch in ".!?:;":
            if ch == "." and ("." in (first[i - 1 : i], first[i + 1 : i + 2])):
                continue  # многоточие («..», «...») — продолжение фразы
            if (ch == "." and i > 0 and first[i - 1].isdigit()
                    and i + 1 < len(first) and first[i + 1].isdigit()):
                continue  # десятичное число «5.5» — не конец фразы
            return first[: i + 1].strip()
    return first  # знака конца фразы нет — заголовок целиком


BLOCK_TAGS = ["p", "li", "div", "tr", "blockquote", "h1", "h2", "h3", "h4"]


def rich_text(el) -> str:
    """Текст HTML-элемента с сохранением структуры: <br> и блочные теги
    дают перенос строки, абзацы и пункты списков остаются на своих строках
    (иначе пост склеивается в одну строку и плохо читается)."""
    for tag in el.find_all(["script", "style"]):
        tag.decompose()
    for br in el.find_all("br"):
        br.replace_with("\n")
    for tag in el.find_all(BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    lines = [" ".join(line.split()) for line in el.get_text().split("\n")]
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def fetch_rss(source: dict, since: datetime) -> list[dict]:
    """Читает RSS/Atom-ленту и возвращает свежие записи."""
    parsed = feedparser.parse(source["url"])
    items = []
    for entry in parsed.entries:
        # Дата публикации: пробуем несколько стандартных полей
        published = None
        for attr in ("published_parsed", "updated_parsed"):
            tp = getattr(entry, attr, None)
            if tp:
                # feedparser отдаёт struct_time в UTC
                published = datetime(*tp[:6], tzinfo=timezone.utc)
                break
        if published and published < since:
            continue
        # В RSS-описаниях бывает HTML (например, <img>) — оставляем только текст
        raw_summary = getattr(entry, "summary", "")
        summary = rich_text(BeautifulSoup(raw_summary, "lxml"))
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": clean_text(getattr(entry, "title", "")),
                "url": getattr(entry, "link", ""),
                "published": published.astimezone(MSK).isoformat() if published else None,
                "summary": summary,
            }
        )
    return items


# --- Ссылки-первоисточники в Telegram-постах ----------------------------------
# Если пост содержит внешнюю ссылку, запись переключается на неё: заголовок
# и картинка берутся с og-мета страницы, url в посте будет на сайт, не на канал.
# Домены, которых нет в sources.json, копятся в source_candidates.json
# как кандидаты в источники (только накопление, автодобавления нет).


def _clean_domain(url: str) -> str:
    """Домен ссылки без «www.» (строчными)."""
    return urlparse(url).netloc.lower().removeprefix("www.")


def _is_source_link(url: str) -> bool:
    """Внешняя ссылка, похожая на первоисточник новости."""
    if not url.startswith(("http://", "https://")):
        return False
    dom = _clean_domain(url)
    if not dom or dom in NON_SOURCE_DOMAINS:
        return False
    # поддомены исключённых доменов (например, m.vk.com) тоже не первоисточник
    return not any(dom.endswith("." + d) for d in NON_SOURCE_DOMAINS)


# Маркеры коммерческих сайтов-услуг (стоматологии, салоны и т.п.): по домену
# или по заголовку/описанию страницы. Такой сайт в кандидаты не попадает.
AD_DOMAIN_MARKERS = (
    "dent", "stomat", "clinic", "beauty", "nails", "medcentr", "doctor",
)
AD_SITE_MARKERS = (
    "стоматолог", "клиника", "медиц", "косметолог", "маникюр", "педикюр",
    "барбершоп", "стоматология", "зубной", "салон", "мебель", "автосервис",
    "автоцентр", "ремонт квартир", "доставка еды", "пицц", "суши",
    "студия дизайна", "услуги", "запишитесь на", "цены на услуги",
)


def _looks_like_ad_site(url: str) -> bool:
    """Похоже ли на сайт коммерческих услуг (рекламу, а не источник новостей).
    Проверяет маркеры в домене, затем заголовок и описание страницы.
    Недоступная страница — не бракуем (пусть кандидат попадёт в список)."""
    dom = _clean_domain(url)
    if any(m in dom for m in AD_DOMAIN_MARKERS):
        return True
    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except Exception:
        return False
    soup = BeautifulSoup(resp.text, "lxml")
    texts = []
    title = soup.find("title")
    if title:
        texts.append(title.get_text(" "))
    for attr in ("name", "property"):
        for meta in soup.find_all("meta", attrs={attr: ("description", "og:title", "og:description")}):
            if meta.get("content"):
                texts.append(meta["content"])
    page = " ".join(texts).lower()
    return any(m in page for m in AD_SITE_MARKERS)


def _known_domains() -> set[str]:
    """Домены всех источников из sources.json (без «www.»)."""
    config = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    return {_clean_domain(s["url"]) for s in config["sources"] if s.get("url")}


def _register_candidate(url: str, channel: str, known: set[str]) -> None:
    """Записывает домен-кандидат в source_candidates.json (или увеличивает счётчик).
    Не регистрируются: домены из sources.json, отклонённые при согласовании
    (ключ rejected) и сайты коммерческих услуг (реклама)."""
    dom = _clean_domain(url)
    if dom in known:
        return
    try:
        data = json.loads(CANDIDATES_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        data = {}
    rejected = set(data.get("rejected", []))
    if dom in rejected:
        return
    # зачистка: кандидат, отклонённый после того, как уже попал в список,
    # не должен там оставаться (иначе rejected и candidates дублируют друг друга)
    data["candidates"] = [
        c for c in data.get("candidates", []) if c["domain"] not in rejected
    ]
    for c in data.get("candidates", []):
        if c["domain"] == dom:
            # домен уже в списке: только счётчик, повторную проверку не делаем
            c["count"] += 1
            c["last_url"] = url
            c["last_channel"] = channel
            break
    else:
        if _looks_like_ad_site(url):
            return
        data.setdefault("candidates", []).append(
            {
                "domain": dom,
                "first_url": url,
                "first_channel": channel,
                "count": 1,
                "first_seen": datetime.now(MSK).date().isoformat(),
            }
        )
    data.setdefault(
        "_описание",
        "Кандидаты в источники: домены из ссылок Telegram-постов, которых нет "
        "в sources.json. Отклонённые при согласовании домены не возвращаются "
        "(ключ rejected); добавление в sources.json — вручную по «да».",
    )
    CANDIDATES_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _fetch_og(url: str) -> dict:
    """Забирает og:title и og:image со страницы-первоисточника.
    Недоступная страница — пустой словарь (запись останется телеграмной)."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        out = {}
        title = soup.find("meta", attrs={"property": "og:title"})
        if title and title.get("content"):
            out["title"] = clean_text(title["content"])
        image = soup.find("meta", attrs={"property": "og:image"})
        if image and image.get("content"):
            out["image"] = urljoin(url, image["content"])
        return out
    except Exception:
        return {}


# Служебные подписи Telegram-каналов в тексте поста («Предложка / Реклама»,
# «Прислать новость» и т.п.): вырезаются целиком построчно
TG_SIGNATURE_MARKS = (
    "предложка / реклама", "прислать новость", "предложить новость",
    "реклама:", "медиакит:", "подписаться",
)


def _strip_signatures(text: str) -> str:
    """Убирает служебные подписи канала из текста поста (построчно)."""
    lines = []
    for line in text.splitlines():
        low = line.strip().lower()
        if low and any(m in low for m in TG_SIGNATURE_MARKS):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def fetch_telegram(source: dict, since: datetime) -> list[dict]:
    """Читает веб-превью публичного Telegram-канала (t.me/s/<канал>)."""
    if source.get("proxy") == "psiphon" and not _psiphon_alive():
        # Psiphon не запущен — тихо пропускаем источник, остальной сбор не страдает
        raise RuntimeError("Psiphon не запущен — Telegram-источник пропущен")
    proxies = (
        {"http": TELEGRAM_PROXY, "https": TELEGRAM_PROXY}
        if source.get("proxy") == "psiphon"
        else None
    )
    resp = requests.get(
        source["url"], headers=HEADERS, timeout=REQUEST_TIMEOUT, proxies=proxies
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")
    known = _known_domains()
    items = []
    for msg in soup.select(".tgme_widget_message_wrap"):
        text_el = msg.select_one(".tgme_widget_message_text")
        time_el = msg.select_one("time[datetime]")
        link_el = msg.select_one(".tgme_widget_message_date")
        if not text_el or not time_el:
            continue
        published = datetime.fromisoformat(time_el["datetime"])
        if published < since:
            continue
        link = ""
        if link_el and link_el.has_attr("href"):
            link = urljoin("https://t.me/", link_el["href"])
        # Ссылка-первоисточник: первая внешняя ссылка в тексте поста.
        # Страница открылась — запись переключается на сайт (url, заголовок,
        # картинка из og-мета) и домен копится в кандидаты; не открылась —
        # запись остаётся телеграмной.
        image = None
        # подписи вырезаются ДО формирования заголовка, иначе хвост
        # «СВАО сейчас | Прислать новост…» попадает в title и даёт
        # ложный маркер СВАО (как с постом про Китай-город)
        post_text = _strip_signatures(text_el.get_text("\n"))
        title = clean_text(post_text)
        title_raw = post_text  # источник для заголовка записи (см. make_title)
        ext_links = []
        if not any(m in post_text.lower() for m in AD_TEXT_MARKERS):
            ext_links = [
                html_unescape(a["href"])
                for a in msg.select("a[href]")
                if _is_source_link(a["href"])
                and "utm_source=tg_posev" not in a["href"].lower()
            ]
        if ext_links:
            src_url = urljoin(link or source["url"], ext_links[0])
            if _clean_domain(src_url) in known:
                # Источник у нас: забираем og-мета и переключаем запись на
                # сайт — ссылка в посте будет на сайт, не на канал
                og = _fetch_og(src_url)
                if og:
                    link = src_url
                    image = og.get("image")
                    title = og.get("title") or clean_text(post_text)
                    title_raw = title  # у сайта заголовок настоящий, не первый абзац
            else:
                # Источник не наш: запись остаётся телеграмной, домен
                # копится в кандидаты (напоминание — задача в Планировщике)
                _register_candidate(src_url, source["name"], known)
        # Фото самого поста (альбом — первое фото) из веб-превью: у записей
        # из Telegram og-мета нет, картинка нужна посту и дайджесту
        if not image:
            photo_el = msg.select_one(".tgme_widget_message_photo_wrap")
            if photo_el:
                m = re.search(r"background-image:url\('([^']+)'", photo_el.get("style", ""))
                if m:
                    image = urljoin(source["url"], html_unescape(m.group(1)))
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": make_title(title_raw),
                "url": link,
                "published": published.astimezone(MSK).isoformat(),
                "summary": _strip_signatures(rich_text(text_el)),
                "image": image,
            }
        )
    return items


def _apply_keywords(items: list[dict], keywords: list[str]) -> list[dict]:
    """Оставляет только записи, где в заголовке или тексте есть одно из ключевых слов."""
    if not keywords:
        return items
    result = []
    for it in items:
        text = f"{it['title']} {it['summary']}".lower()
        if any(kw.lower() in text for kw in keywords):
            result.append(it)
    return result


# --- Парсер otradnoe.mos.ru -------------------------------------------------
# У сайта нет RSS, а даты новостей рендерятся JavaScript'ом. Поэтому так:
# запоминаем все виденные ссылки на новости; «новая ссылка» = «новая новость».
STATE_DIR = BASE_DIR / "_state"
SEEN_FILE = STATE_DIR / "seen_urls.json"

# Русские названия месяцев для разбора дат в заголовках новостей
_RU_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}
_TITLE_DATE_RE = re.compile(r"^(\d{1,2})\s+([а-яё]+)\s+(\d{4})\s+")


def _extract_date_from_title(title: str) -> tuple[datetime | None, str]:
    """
    Выделяет дату из начала заголовка («11 ноября 2026 Внимание...»).
    Возвращает (дата или None, заголовок без даты).
    """
    m = _TITLE_DATE_RE.match(title)
    if not m:
        return None, title
    day, month_name, year = m.groups()
    month = _RU_MONTHS.get(month_name.lower())
    if not month:
        return None, title
    try:
        dt = datetime(int(year), month, int(day), tzinfo=MSK)
    except ValueError:
        return None, title
    return dt, title[m.end():]


def _load_seen() -> set[str]:
    if SEEN_FILE.exists():
        return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    return set()


def _save_seen(seen: set[str]) -> None:
    STATE_DIR.mkdir(exist_ok=True)
    SEEN_FILE.write_text(json.dumps(sorted(seen), ensure_ascii=False), encoding="utf-8")


def _parse_otradnoe_mos(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    """
    С главной страницы управы берёт ссылки на новости /presscenter/*/detail/*.
    Даты сайт отдаёт только текстом в начале заголовка («11 ноября 2026 ...»),
    поэтому разбираем их оттуда; без даты — считаем свежей.
    """
    seen = _load_seen()
    items = []
    for a in soup.select("a[href*='/presscenter/'][href*='detail/']"):
        url = urljoin(source["url"], a["href"])
        title = clean_text(a.get_text(" "))
        if not title or url in seen:
            continue
        published, title = _extract_date_from_title(title)
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                # заголовок не режем: обрез по счёту знаков попадал в середину
                # адреса («…ул. Отрадная, д», хвост «. 2» уезжал в описание)
                "title": title,
                "url": url,
                "published": published.isoformat() if published else None,
                "summary": "",
                "image": None,
            }
        )
        seen.add(url)
    _save_seen(seen)
    return items


# --- Парсер svao.mos.ru (префектура СВАО, раздел /presscenter/news/) ----------
# На странице два вида карточек:
#   1) a.news-card — дата с годом («19 ноября 2026») в .news-card__date;
#   2) div.news-item — дата без года («28 октября») в .news-item__date,
#      год берём текущий, а месяц «впереди» текущего относим к прошлому году.
# Заголовок и ссылка — в h2.news-item__title > a, картинка — img внутри блока.
# Карточка без даты пропускается.
def _parse_svao_mos(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    seen = _load_seen()
    now = datetime.now(MSK)
    items = []

    def _date_with_year(text: str) -> datetime | None:
        m = re.match(r"^(\d{1,2})\s+([а-яё]+)\s+(\d{4})\s*$", text)
        if not m:
            return None
        month = _RU_MONTHS.get(m.group(2).lower())
        if not month:
            return None
        try:
            return datetime(int(m.group(3)), month, int(m.group(1)), tzinfo=MSK)
        except ValueError:
            return None

    def _date_without_year(text: str) -> datetime | None:
        m = re.match(r"^(\d{1,2})\s+([а-яё]+)\s*$", text)
        if not m:
            return None
        month = _RU_MONTHS.get(m.group(2).lower())
        if not month:
            return None
        # «28 октября» в ноябре — этот год; «28 декабря» в ноябре — прошлый
        year = now.year if month <= now.month else now.year - 1
        try:
            return datetime(year, month, int(m.group(1)), tzinfo=MSK)
        except ValueError:
            return None

    def _add(url: str, title: str, published: datetime | None, img) -> None:
        if not title or url in seen or published is None:
            return
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": title,
                "url": url,
                "published": published.isoformat(),
                "summary": "",
                "image": urljoin("https://svao.mos.ru/", img["src"]) if img else None,
            }
        )
        seen.add(url)

    for card in soup.select("a.news-card[href*='/presscenter/news/detail/']"):
        title_el = card.select_one(".news-card__title")
        date_el = card.select_one(".news-card__date")
        _add(
            urljoin(source["url"], card["href"]),
            clean_text(title_el.get_text(" ")) if title_el else "",
            _date_with_year(clean_text(date_el.get_text(" "))) if date_el else None,
            card.select_one("img[src]"),
        )

    for block in soup.select("div.news-item"):
        a = block.select_one("h2.news-item__title a[href*='/presscenter/news/detail/']")
        if not a:
            continue
        date_el = block.select_one(".news-item__date")
        _add(
            urljoin(source["url"], a["href"]),
            clean_text(a.get_text(" ")),
            _date_without_year(clean_text(date_el.get_text(" "))) if date_el else None,
            block.select_one("img[src]"),
        )

    _save_seen(seen)
    return items


# --- Парсер svao-online.ru (раздел /news.html) -------------------------------
# У новостей нет дат в списке: заголовок лежит в alt картинки-иллюстрации,
# там же берётся адрес изображения. Свежесть определяем через «увиденные» ссылки.
def _parse_svao_online(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    seen = _load_seen()
    items = []
    for a in soup.select("a[href^='/news/']"):
        url = urljoin("https://www.svao-online.ru/", a["href"])
        # Пропускаем теги и служебные страницы /news/tags/...
        if "/news/tags/" in a["href"]:
            continue
        img = a.select_one("img")
        title = clean_text(img["alt"]) if img and img.has_attr("alt") else ""
        if not title or url in seen:
            continue
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": title,
                "url": url,
                "published": None,
                "summary": "",
                "image": urljoin("https://www.svao-online.ru/", img["src"]) if img and img.has_attr("src") else None,
            }
        )
        seen.add(url)
    _save_seen(seen)
    return items


# --- Парсер okcsvao.ru (ГБУ «ОКЦ СВАО», раздел /news_svao) --------------------
# Страница новостей — Tilda Feed: список постов подгружается из JSON-фида
# feeds.tildacdn.com по feeduid/recid (задаются в sources.json). Даты постов —
# московское время без зоны, картинки — полные ссылки на CDN Tilda.
def _parse_tilda_feed(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    params = {
        "feeduid": source["feeduid"],
        "recid": source["recid"],
        "c": int(datetime.now(MSK).timestamp() * 1000),
        "size": 40,
        "slice": 1,
        "sort[date]": "false",
        "filters[date]": "",
    }
    resp = requests.get(
        "https://feeds.tildacdn.com/api/getfeed/",
        params=params,
        headers=HEADERS,
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    items = []
    for post in data.get("posts", []):
        title = clean_text(post.get("title", ""))
        url = post.get("url", "")
        if not title or not url:
            continue
        published = None
        pub = post.get("published") or post.get("date") or ""
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                published = datetime.strptime(pub[:19], fmt).replace(tzinfo=MSK)
                break
            except ValueError:
                continue
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": title,
                "url": url,
                "published": published.isoformat() if published else None,
                "summary": clean_text(post.get("descr", "")),
                "image": post.get("image") or None,
            }
        )
    return items


# --- Парсер govoritmoskva.ru («Говорит Москва», раздел /news/) ---------------
# RSS у сайта нет. Список на странице — только за сегодня: у каждой записи
# <span class="time">ЧЧ:ММ</span> «сегодня» (московское время), заголовок —
# в следующем абзаце <p><a href="/news/<id>/">Заголовок</a></p>.
def _parse_govoritmoskva(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    items = []
    for info in soup.select("p.noteInformation"):
        t = info.select_one("span.time")
        link_p = info.find_next_sibling("p")
        a = (link_p.find("a", href=re.compile(r"^/news/\d+/?$"))
             if link_p else None)
        if not t or not a:
            continue
        published = None
        mm_time = re.match(r"(\d{1,2}):(\d{2})", t.get_text(strip=True))
        if mm_time:
            published = (datetime.now(MSK)
                         .replace(hour=int(mm_time.group(1)),
                                  minute=int(mm_time.group(2)),
                                  second=0, microsecond=0))
        title = clean_text(a.get_text())
        if not title:
            continue
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": title,
                "url": urljoin("https://govoritmoskva.ru/", a["href"]),
                "published": published.isoformat() if published else None,
                "summary": "",
                "image": None,
            }
        )
    return items


# --- Парсер mash.ru (лента новостей сайта, раздел /news/) --------------------
# RSS у сайта нет. Каждая новость — <article id="post-<число>"> со ссылкой
# /news/<число>/ или /longread/<число>/, заголовком в <h1..h4>, датой
# в <time datetime="ISO"> (московское время) и картинкой static.mash.ru.
# Дубли одной и той же записи (со слэшем и без) схлопываются.
def _parse_mash(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    items = []
    seen: set[str] = set()
    for art in soup.find_all("article"):
        a = art.find("a", href=re.compile(r"^/(news|longread)/\d+/?$"))
        t = art.find("time")
        if not a or not t:
            continue
        url = urljoin("https://mash.ru/", a["href"])
        if url.rstrip("/") in seen:
            continue
        seen.add(url.rstrip("/"))
        published = None
        try:
            published = datetime.fromisoformat(t["datetime"]).astimezone(MSK)
        except (KeyError, ValueError):
            pass
        h = art.find(["h1", "h2", "h3", "h4"])
        title = clean_text(h.get_text()) if h else clean_text(a.get_text())
        if not title:
            continue
        img = art.find("img")
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": title,
                "url": url,
                "published": published.isoformat() if published else None,
                "summary": "",
                "image": (img.get("src") or None) if img else None,
            }
        )
    return items


# --- Парсер rbc.ru (лента на главной, раздела новостей отдельного нет) ------
# RSS недоступен (эндпоинты отдают 404/не отвечают). Каждая новость —
# <article> со ссылкой a.info-block-title на /rbcfreenews/<id> или
# /<рубрика>/<дд/мм/гггг>/<slug>, заголовком в тексте ссылки и временем
# HH:MM (Москва) в .meta-info-row-date. Время есть только у свежих записей
# первой страницы; у записей без времени дата не извлекается.
def _parse_rbc(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    items = []
    seen: set[str] = set()
    for art in soup.find_all("article"):
        a = art.find("a", class_="info-block-title")
        if not a:
            continue
        url = urljoin("https://www.rbc.ru/", a.get("href", "").split("?")[0])
        if not re.search(r"/(rbcfreenews|news)/[\w.]+/?$", url):
            continue
        if url.rstrip("/") in seen:
            continue
        seen.add(url.rstrip("/"))
        published = None
        d = art.select_one(".meta-info-row-date")
        hm = re.match(r"(\d{1,2}):(\d{2})", d.get_text(strip=True)) if d else None
        if hm:
            published = (datetime.now(MSK)
                         .replace(hour=int(hm.group(1)), minute=int(hm.group(2)),
                                  second=0, microsecond=0))
        title = clean_text(a.get_text())
        if not title:
            continue
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": title,
                "url": url,
                "published": published.isoformat() if published else None,
                "summary": "",
                "image": None,
            }
        )
    return items


# --- Парсер expert.ru (страница /news) ---------------------------------------
# RSS нет. Каждая новость — блок .card-news со ссылкой a.card-news__link
# на /<рубрика>/<slug>, заголовком h3.card-news__title, лидом p.card-news__
# preview и датой «27 ноя 2026» в .card-news__meta (без времени — дата
# не извлекается, запись проходит без неё).
_EXPERT_MONTHS = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "июн": 6,
    "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
}


def _parse_expert(source: dict, soup: BeautifulSoup, since: datetime) -> list[dict]:
    items = []
    seen: set[str] = set()
    for card in soup.select(".card-news"):
        a = card.select_one("a.card-news__link")
        if not a:
            continue
        url = urljoin("https://expert.ru/", a.get("href", ""))
        if url.rstrip("/") in seen:
            continue
        seen.add(url.rstrip("/"))
        h3 = card.select_one(".card-news__title") or a.find(["h1", "h2", "h3"])
        title = clean_text(h3.get_text()) if h3 else ""
        if not title:
            continue
        published = None
        tag = card.select_one(".card-news__meta .tag")
        m = re.match(r"(\d{1,2})\s+([а-я]{3})\s+(\d{4})", tag.get_text(strip=True)) if tag else None
        if m and m.group(2) in _EXPERT_MONTHS:
            published = datetime(int(m.group(3)), _EXPERT_MONTHS[m.group(2)],
                                 int(m.group(1)), tzinfo=MSK)
        preview = card.select_one(".card-news__preview")
        img = card.find("img")
        items.append(
            {
                "source": source["name"],
                "level": source["level"],
                "title": title,
                "url": url,
                "published": published.isoformat() if published else None,
                "summary": clean_text(preview.get_text()) if preview else "",
                "image": (img.get("src") or None) if img else None,
            }
        )
    return items


HTML_PARSERS = {
    "mash": _parse_mash,
    "rbc": _parse_rbc,
    "expert": _parse_expert,
    "otradnoe_mos": _parse_otradnoe_mos,
    "svao_mos": _parse_svao_mos,
    "svao_online": _parse_svao_online,
    "tilda_feed": _parse_tilda_feed,
    "govoritmoskva": _parse_govoritmoskva,
}


def fetch_html(source: dict, since: datetime) -> list[dict]:
    """Разбор HTML-страниц выбранным парсером (см. parser в sources.json)."""
    parser = HTML_PARSERS.get(source.get("parser", ""))
    if parser is None:
        raise ValueError(f"не задан парсер для {source['name']}")
    resp = requests.get(source["url"], headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")
    items = parser(source, soup, since)
    # Записи с известной датой фильтруем по окну времени; без даты — отдаём как есть
    return [it for it in items if it["published"] is None or datetime.fromisoformat(it["published"]) >= since]


FETCHERS = {
    "rss": fetch_rss,
    "telegram": fetch_telegram,
    "html": fetch_html,
}


def enrich_items(items: list[dict]) -> None:
    """
    Дозаполняет записи прямо со страниц статей (без языковой модели):
    - если описания нет — берёт og:description или первый содержательный <p>;
    - если картинки нет — берёт og:image (пригодится для Шага 5).
    Недоступная страница — не ошибка: запись просто остаётся без описания.
    """
    for it in items:
        if not it.get("url") or not it["url"].startswith("http"):
            continue
        # Обрезанный лид в конце (источник отдал усечённый текст): «…]»
        # (юникодное многоточие) или ASCII-варианты «[...]» и «...»
        summary_tail = (it.get("summary") or "").rstrip(". ").endswith(
            ("…]", "[...]", "...]")
        )
        need_summary = not it.get("summary") or summary_tail
        need_image = not it.get("image")
        if not need_summary and not need_image:
            continue
        try:
            # Страницы t.me напрямую недоступны — идём через Psiphon
            proxies = (
                {"http": TELEGRAM_PROXY, "https": TELEGRAM_PROXY}
                if it["url"].startswith("https://t.me/")
                else None
            )
            resp = requests.get(
                it["url"], headers=HEADERS, timeout=REQUEST_TIMEOUT, proxies=proxies
            )
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            if need_summary:
                # Собираем кандидатов текста новости и берём самый полный:
                # мета-описание часто обрезано самим сайтом (лид с «[…]»),
                # поэтому полный текст SPA-страницы при наличии — приоритетен.
                meta_txt = ""
                for attrs in ({"property": "og:description"}, {"name": "description"}):
                    tag = soup.find("meta", attrs=attrs)
                    txt = clean_text(tag.get("content", "")) if tag else ""
                    if len(txt) >= 60 and not txt.rstrip(".").endswith(
                        ("…]", "[...]", "...]")
                    ):
                        meta_txt = txt
                        break
                p_txt = ""
                for p in soup.find_all("p"):
                    txt = clean_text(p.get_text(" "))
                    if len(txt) >= 80:
                        p_txt = txt
                        break
                # 3) текстовые данные SPA-страницы (mos.ru, gazeta-otradnoe.ru
                #    рендерят контент JS'ом, <p> нет вовсе): заголовок
                #    повторяется в данных страницы рядом с текстом новости.
                #    Берём ПОСЛЕДНЕЕ вхождение заголовка в глубине текста —
                #    именно после него идёт тело статьи (ранние вхождения —
                #    шапка и дубли). Границы фрагмента не должны резать слова.
                spa_txt = ""
                plain = rich_text(soup)
                title_full = (it.get("title") or "").strip()
                # сначала ищем полный заголовок, при неудаче — первые 40 знаков
                for key in filter(None, [title_full, title_full[:40]]):
                    pos = 0
                    last_frag = ""
                    while True:
                        pos = plain.find(key, pos)
                        if pos < 0:
                            break
                        frag_raw = plain[pos + len(key):]
                        frag = frag_raw.strip()
                        if pos >= 500 and len(frag) >= 60:
                            last_frag = frag
                            last_raw_start = frag_raw[:1]
                        pos += len(key)
                    if last_frag:
                        frag = last_frag
                        # не начинаем с середины слова: обрывок слова режем
                        # только если текст после ключа начинается с буквы
                        # (ключ оборван внутри слова, «объявля|ет»); если же
                        # там перенос/пробел — начало уже на границе слова
                        if key[-1].isalnum() and last_raw_start.isalnum():
                            frag = frag.split(" ", 1)[1].strip() if " " in frag else ""
                        # шапка и дубли заголовка перед телом статьи —
                        # отрезаем, пока фрагмент начинается с них
                        while title_full and title_full in frag[:len(title_full) + 60]:
                            frag = frag[frag.find(title_full) + len(title_full):].strip()
                        # служебные блоки после текста статьи («Скопировать
                        # ссылку», «Поделиться новостью», «Версия для
                        # печати»…) — обрезаем фрагмент по ближайшему маркеру
                        cuts = [mpos for mpos in (frag.find(m) for m in (
                            "Скопировать ссылку", "Поделиться новостью",
                            "Версия для печати", "Код для блога",
                            "Если вы нашли ошибку", "Автор фото:",
                            "\nСсылка\n", "\nФото:", "\nБлагоустройство\n",
                            "\nГород\n", "\nСобянин\n", "\nКультура\n",
                        )) if mpos > 0]
                        if cuts:
                            frag = frag[:min(cuts)].strip()
                        if frag:
                            spa_txt = _cut_by_word(frag)
                        break
                # Выбор: полный текст SPA приоритетнее обрезанного мета-лида
                best = max(
                    (meta_txt, p_txt, spa_txt),
                    key=len,
                    default="",
                )
                if best:
                    it["summary"] = _cut_by_word(best)

            if need_image:
                tag = soup.find("meta", attrs={"property": "og:image"})
                if tag and tag.get("content"):
                    it["image"] = urljoin(it["url"], tag["content"])
        except Exception as exc:
            print(f"[ПРОПУСК] нет доступа к статье {it['url']}: {type(exc).__name__}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Сбор свежих новостей из источников")
    parser.add_argument("--hours", type=int, default=24, help="сколько часов назад искать")
    args = parser.parse_args()

    config = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    now = datetime.now(MSK)
    since = now - timedelta(hours=args.hours)

    all_items: list[dict] = []
    report: list[str] = []

    for source in config["sources"]:
        if not source.get("enabled", True):
            continue
        fetcher = FETCHERS.get(source["type"])
        if fetcher is None:
            report.append(f"[ПРОПУЩЕНО] {source['name']}: неизвестный тип {source['type']}")
            continue
        try:
            items = fetcher(source, since)
            items = _apply_keywords(items, source.get("keywords", []))
            all_items.extend(items)
            report.append(f"[ОК]        {source['name']}: {len(items)} свежих записей")
        except Exception as exc:  # источник недоступен — не падаем, идём дальше
            report.append(f"[ОШИБКА]    {source['name']}: {type(exc).__name__}: {exc}")

    # Сортировка: приоритет уровня, затем время (свежие сверху)
    all_items.sort(key=lambda it: (it["level"], it["published"] or ""), reverse=False)
    all_items.sort(key=lambda it: it["level"])

    # Дозаполняем описания и картинки со страниц статей
    print(f"\nДозаполнение описаний: {len(all_items)} записей...")
    enrich_items(all_items)

    # Сохраняем сырой результат.
    # Важно: не перезаписываем, а объединяем с уже собранным за эти же сутки.
    # Иначе «пустой» прогон (ноутбук спал, источник недоступен) стирает утреннюю
    # подборку — так 15.11.2026 был потерян сбор за 14.11.
    RAW_DIR.mkdir(exist_ok=True)
    out_file = RAW_DIR / f"{now:%Y-%m-%d}.json"

    def _item_key(it: dict) -> tuple:
        # Ключ дедупликации: URL; для записей без URL — источник + заголовок
        return (it.get("url") or f"{it.get('source')}::{it.get('title')}")

    if out_file.exists():
        try:
            old_items = json.loads(out_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            print("[ВНИМАНИЕ] не удалось прочитать старый файл — перезаписываю")
            old_items = []
        old_keys = {_item_key(it) for it in old_items}
        new_only = [it for it in all_items if _item_key(it) not in old_keys]
        if new_only:
            print(f"Объединение: было {len(old_items)}, новых {len(new_only)}")
            all_items = old_items + new_only
        else:
            all_items = old_items

    # После объединения сортируем заново: приоритет уровня, затем время
    all_items.sort(key=lambda it: (it["level"], it["published"] or ""), reverse=False)
    all_items.sort(key=lambda it: it["level"])

    # Дозаполняем описания и у записей из прошлых прогонов: после объединения
    # среди них бывают пустые (сайт управы отдаёт только заголовки, а enrich
    # при исходном сборе мог не сработать) — иначе посты уходят без текста.
    still_empty = [it for it in all_items if not it.get("summary")]
    if still_empty:
        print(f"Дозаполнение описаний после объединения: {len(still_empty)} записей...")
        enrich_items(still_empty)

    out_file.write_text(
        json.dumps(all_items, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("\n".join(report))
    print(f"\nИтого собрано: {len(all_items)} записей за {args.hours} ч.")
    print(f"Сохранено в: {out_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
