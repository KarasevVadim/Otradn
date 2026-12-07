# -*- coding: utf-8 -*-
"""
Отбор новостей для дайджеста (Шаг 3).

Берёт «сырой» список из digest_raw/<дата>.json и:
1) выкидывает мусор (служебные ссылки, давно прошедшие анонсы);
2) убирает повторы — похожие заголовки из разных источников схлопываются
   в одну новость, а источники-дубли перечисляются в поле "sources";
3) фильтрует по содержанию: в заголовке или тексте новости обязан быть
   маркер района (в порядке важности: Высоковольтный проезд → Отрадное →
   СВАО → Бибирево); номер маркера = приоритет новости.
   Исключение — городские категории (только новости текущего дня):
   коммунальные платежи (5), платная парковка (6), платные дороги (7),
   оплата общественного транспорта (8) — и домены
   NO_CONTENT_FILTER_DOMAINS (приоритет 9).
   Источник в фильтре не участвует;
4) сортирует: важность маркера → уровень источника → свежесть;
5) оставляет топ N (по умолчанию 10) из записей не старше 24 часов.

Результат: digest_selected.json — готовый список для шага «Статья».

Запуск:
    .venv/Scripts/python select.py [--top 10] [--raw digest_raw/2026-11-12.json]
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
RAW_DIR = BASE_DIR / "digest_raw"
OUT_FILE = BASE_DIR / "digest_selected.json"

# Часовой пояс Москвы (UTC+3)
MSK = timezone(timedelta(hours=3))

# Служебные заголовки, которые не являются новостями
JUNK_PATTERNS = [
    r"^новости гарант",
    r"^подписаться",
    r"^реклама",
    r"^читать полностью",
    r"^новости районов",
    r"^новости префектуры",
]

# Пороги схлопывания повторов и правила сравнения текстов (normalize_text,
# similarity, is_duplicate, dedup_words) — в общем модуле textsim.py: те же
# правила использует постфактум-проверка на дубли в post.py.
from textsim import dedup_words, is_duplicate  # noqa: E402

# Свежесть отбора: те же 24 ч, что и у публикатора (MAX_AGE_HOURS в post.py).
# Без этого фильтра топ-N заполняется вчерашними записями, которые post.py
# всё равно не публикует, — и новые новости не пробиваются в отбор (застой).
MAX_AGE_HOURS = 24


def is_fresh(item: dict, now: datetime | None = None) -> bool:
    """Свежа ли запись: не старше MAX_AGE_HOURS; без даты — считаем свежей
    (та же логика свежести, что и у публикатора в post.py)."""
    pub = item.get("published")
    if not pub:
        return True
    try:
        dt = datetime.fromisoformat(pub)
    except ValueError:
        return True
    now = now or datetime.now(MSK)
    return (now - dt).total_seconds() <= MAX_AGE_HOURS * 3600


def is_junk(title: str) -> bool:
    low = title.strip().lower()
    return any(re.search(p, low) for p in JUNK_PATTERNS)


# Рекламные посты: признаки коммерческого контента в заголовке или тексте.
# Список узкий, чтобы не задеть легитимные афиши концертов и анонсы управы;
# каждый признак проверен на всём сырье digest_raw (ложных срабатываний нет).
AD_PATTERNS = [
    re.compile(r"erid=", re.I),                      # метка рекламной сети
    re.compile(r"#реклама|\(реклама\)|реклама:", re.I),
    re.compile(r"реклама\.", re.I),                  # обязательная маркировка «Реклама. ООО … ИНН …»
    re.compile(r"инн\s*\d{9,12}", re.I),             # ИНН рекламодателя в тексте
    re.compile(r"промокод", re.I),
    re.compile(r"скидк", re.I),                      # скидка/скидки/скидку
    re.compile(r"\d[\d\s]{0,10}₽"),                  # цены в рублях («от 3 400 ₽»)
    re.compile(r"почему выбирают нас|выбирайте нас", re.I),
    re.compile(r"официальный договор", re.I),
    re.compile(r"наш\w*\s+telegram[-\s]?канал", re.I),   # приглашение в чужой канал
    re.compile(r"пиши(те)? по личным вопросам", re.I),
    re.compile(r"заглядывай(те)? в наш", re.I),
]


def is_ad(item: dict) -> bool:
    """Рекламный пост? Проверяется заголовок + текст (summary)."""
    text = f"{item.get('title', '')} {item.get('summary', '')}"
    return any(p.search(text) for p in AD_PATTERNS)


def is_telegram(item: dict) -> bool:
    """Запись из Telegram-канала: ссылка на пост t.me (см. collect.py)."""
    return bool(item.get("url", "").startswith("https://t.me/"))


# Пункт 3 правил отбора — контентные маркеры в порядке важности.
# Новость попадает в дайджест, только если хотя бы один маркер встречается
# в её заголовке или тексте. Номер первого совпавшего маркера становится
# приоритетом новости (меньше = важнее) и определяет порядок в дайджесте.
# Источник в фильтре не участвует — подходят любые согласованные источники.
CONTENT_MARKERS = [
    # Высоковольтный проезд — с любым падежом «проезда» и сокращениями
    # («Высоковольтным проездом», «1-го Высоковольтного», «пр-д»), либо
    # одиночное прилагательное ед.ч. м.р. («на Высоковольтном») — окончания
    # мн. числа (-ых/-ые/-ыми) и ж.р. (-ая/-ой, «высоковольтная линия»)
    # и ср.р. (-ое) не ловим. Вторая альтернатива дополнительно запрещает
    # рядом «провод/кабель» («высоковольтного кабеля» — не наш маркер):
    # так отсекаются новости про ЛЭП (Крым-2026: «авария на высоковольтных
    # линиях» прошла как «наша»).
    (1, re.compile(
        r"высоковольтн\w*\s+(?:проезд\w*|пр-?д)\b|"
        r"высоковольтн(?:ый|ого|ому|ом)\b(?!\s+провод\w*)"
        r"(?!\s+кабел\w*)",
        re.I,
    )),
    # «отрадненск» исключён: иначе маркер ловит Отрадненский район
    # Краснодарского края и другие однофамильные топонимы
    (2, re.compile(r"отрадн(?!енск)", re.I)),      # Отрадное (район)
    (2, re.compile(
        # Улицы и проезды района Отрадное
        r"декабристов|санников|хачатурян|бестужевых|"
        r"якушкина|пестеля|дежн[её]ва|юрловск|северный бульвар",
        re.I,
    )),
    # «северо-восточный» в отрыве от Москвы — это ветер или чужая география
    # («северо-восточного ветра 20 м/с» про Херсонскую область проходило
    # как «наше»). Ловим только явные формулировки округа: СВАО,
    # «Северо-Восточный округ / административный…», «северо-востоке Москвы»
    (3, re.compile(
        r"свао|"
        r"северо-восточн\w*\s+(округ|административн)|"
        r"северо-востоке\s+москв",
        re.I,
    )),  # СВАО / Северо-Восточный округ
    (4, re.compile(r"бибирев", re.I)),             # Бибирево (район)
]

# Чужие однофамильцы: если в тексте рядом с «Отрадное» встречается один из
# этих топонимов, маркер «отрадн» не засчитывается. Одноимённые места:
# посёлок Отрадное Новоусманского района Воронежской области, город
# Отрадный Самарской области, посёлок Отрадное Кирово-Чепецкого района
# Кировской области (пример протечки 2026-11-28: пожар в Новоусманском
# районе — ТАСС, прошла в дайджест).
ALIEN_OTRADNOE_RE = re.compile(
    r"воронеж|новоусманск|самарск|кирово-чепецк",
    re.I,
)

# Московский якорь: для источников уровня 3 (федеральные и городские ленты —
# ТАСС, МК, РИА, Известия, URA.RU и т.д.) маркер «отрадн» засчитывается,
# только если в тексте есть явное указание на Москву. У локальных источников
# (уровни 1–2) такой проверки нет — у них «В Отрадном открыли…» и так наше.
# «москв[аеыу]\b» отсекает «Московской области» и «Подмосковье» (после корня
# идёт согласная или «ь»), но пропускает «Москва/в Москве/Москвы».
MOSCOW_ANCHOR_RE = re.compile(
    r"москв[аеыу]\b|столиц|свао|"
    r"северо-восточн\w*\s+(округ|административн)|"
    r"северо-востоке\s+москв|управа|префектур",
    re.I,
)

# Служебные подписи источников, которые каналы дописывают в конец поста.
# Вырезаются перед проверкой маркеров, чтобы фильтр не реагировал на имя
# канала в подписи (например, «СВАО сейчас» в хвосте каждой новости).
SOURCE_SIGNATURES = [
    # подпись «СВАО сейчас | Прислать новость» может быть обрезана по
    # лимиту заголовка (до «Прислать новост») — режем от имени канала до конца
    re.compile(r"СВАО сейчас\s*\|.*$", re.I),
    re.compile(r"Прислать новост", re.I),
    re.compile(r"Предложка\s*/\s*Реклама", re.I),
    # Ведомственные подписи-шаблоны на сайтах и в постах управ: «СВАО» здесь —
    # часть названия ведомства, а не содержание новости (ПСА МЧС/ГОЧСиПБ,
    # горячие линии Роспотребнадзора, разъяснения про «Честный знак»).
    # Режем от названия ведомства до конца предложения — иначе фильтр
    # проходит городские заметки, привязанные к району только подписью
    # (примеры — посты про электроприборы, «осторожно зимой», линию по ВИЧ
    # 25–26.11.2026 и «Честный знак» 27.11.2026, где упоминание СВАО
    # встречалось дважды, второй раз в склонённой форме
    # «в территориальном отделе Роспотребнадзора по СВАО»).
    # \w* — на падежи («управлению», «территориальном отделе»).
    re.compile(r"Управлени\w+ по СВАО[^.]*\.?", re.I),
    re.compile(r"территориальн\w* отдел\w*[^.]*Роспотребнадзора[^.]*\.?", re.I),
    re.compile(r"Роспотребнадзор\w* по СВАО[^.]*\.?", re.I),
]


# Хэштеги вырезаются перед проверкой маркеров: каналы (особенно управа)
# вешают #Отрадное #СВАО на всё подряд, в т.ч. на федеральные новости
# («Здоровье спортсмена…», ФМБА) — фильтр реагировал на пустое совпадение
# в хэштеге и пропускал в дайджест нерайонный контент.
HASHTAG_RE = re.compile(r"#\S+")

# Городская категория «изменение тарифов и условий коммунальных платежей
# для физических лиц» (согласовано владельцем 2026-11-29). Проходит БЕЗ
# районного маркера, но только из новостей текущего календарного дня
# по Москве (is_current_day); приоритет 5 — после районных маркеров 1–4.
MOSCOW_RE = re.compile(r"москв|столичн|мэри[ия]|мосжилинспекц", re.I)
# Тема: коммунальные ресурсы и платежи
UTILITY_TOPIC_RE = re.compile(
    # «коммуналь» — корень: ловит и «коммунальный», и «коммунальщики»
    r"тариф|платёж|платеж|коммуналь|жкх|капремонт|взнос|счётчик|счетчик",
    re.I,
)
# Изменение условий: рост, индексация, новые правила и т.п. («повыш» и
# «измен» — на все формы: «повысили», «изменились», «повышение»)
UTILITY_CHANGE_RE = re.compile(
    r"повыш|повыс|индексац|измен|пересмотр|перерасч[её]т|"
    r"нов\w+\s+правил|платёжк|платежк",
    re.I,
)
UTILITY_PRIORITY = 5

# Городская категория «платная парковка» (согласовано владельцем 2026-11-29):
# изменение стоимости парковки, новые платные зоны, условия для резидентов.
# «штраф» сознательно не включён: без привязки к тарифам ловит разовые
# бытовые посты («выписали штраф москвичу за парковку на тротуаре»).
PARKING_THEME_RE = re.compile(r"парков|паркинг|парковочн", re.I)
PARKING_CHANGE_RE = re.compile(
    r"платн|резидент|тариф|стоимост|абонемент|повыш|подорожа|подешев|снижен|цен\w",
    re.I,
)
PARKING_PRIORITY = 6

# Городская категория «платные участки дорог» (согласовано 2026-11-29):
# введение платных участков, изменение тарифов. Москва = слово «Москва/
# столица» ИЛИ московская трасса (ЦКАД/М-11/М-12); «Автодор повысил тарифы»
# без уточнения трассы не берём — платные трассы есть по всей России.
ROADS_THEME_RE = re.compile(r"платн|ЦКАД|М-11|М-12", re.I)
ROADS_ROAD_RE = re.compile(r"дорог|трасс|участк|магистрал|автодор|ЦКАД|М-11|М-12", re.I)
ROADS_CITY_RE = re.compile(r"ЦКАД|М-11|М-12", re.I)
ROADS_CHANGE_RE = re.compile(
    r"введени|нов\w+|тариф|стоимост|цен\w|измен|запуск|открыт|продлен|"
    r"расширен|пополн|повыш|индексац|подорожа|снижен|льгот|бесплатн",
    re.I,
)
ROADS_PRIORITY = 7

# Городская категория «оплата общественного пассажирского транспорта»
# (согласовано 2026-11-29): стоимость проезда, билеты, абонементы, «Тройка».
# Требуются все три блока: оплатное слово + транспортное слово + изменение
# (без этого «новая станция метро» и «Минтранс назвал…» проходили фильтр).
TRANSPORT_PAY_RE = re.compile(
    r"проезд|билет|тариф|абонемент|кошел[её]к|оплата|перевозк", re.I,
)
TRANSPORT_MOVE_RE = re.compile(
    r"общественн\w*\s+транспорт|городск\w*\s+транспорт|наземн\w*\s+транспорт|"
    r"мосгортранс|метро|мцд|мцк|автобус|трамва|троллейбус|электричк|"
    r"маршрутк|тройк|биометри|едины[йм]",
    re.I,
)
TRANSPORT_CHANGE_RE = re.compile(
    r"повыш|подорожа|подешев|индексац|измен|тариф|стоимост|"
    r"нов\w+\s+(тариф|билет|абонемент|цен)|отмен|снижен|замороз|введени",
    re.I,
)
TRANSPORT_PRIORITY = 8


def _parse_published(pub: str) -> datetime | None:
    """Дата из поля published; наивная дата считается московской.
    None — если даты нет или она не разбирается."""
    if not pub:
        return None
    try:
        dt = datetime.fromisoformat(pub)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=MSK)
    return dt


def is_current_day(item: dict, now: datetime | None = None) -> bool:
    """Дата публикации — сегодняшний календарный день по Москве
    (строго от 00:00, не «за 24 часа»). Записи без даты считаются
    не «сегодняшними» — в городскую категорию они не попадают."""
    dt = _parse_published(item.get("published") or "")
    if dt is None:
        return False
    now = now or datetime.now(MSK)
    return dt.astimezone(MSK).date() == now.date()


# Домены, новости с которых публикуются без фильтра содержания
# (согласовано владельцем 2026-11-25; проверить актуальность правила до 2026-12-25).
NO_CONTENT_FILTER_DOMAINS = ("yauza-epc.ru",)


def _domain_of(url: str) -> str:
    """Домен из URL (без www, в нижнем регистре); пустая строка, если нет URL."""
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host.lower()


def content_priority(item: dict) -> int | None:
    """Приоритет новости по содержанию (номер маркера) или None,
    если ни один маркер не найден в заголовке и тексте.
    Служебные подписи источников и хэштеги предварительно вырезаются,
    чтобы фильтр не реагировал на имя канала в хвосте поста и на
    хэштеги-ярлыки вместо содержательных упоминаний района.
    Исключение — домены из NO_CONTENT_FILTER_DOMAINS: они проходят
    фильтр всегда (приоритет 9 — в конце дайджеста).
    Второе исключение — городские категории (только новости текущего
    календарного дня, см. is_current_day): коммунальные платежи
    (UTILITY_PRIORITY = 5), платная парковка (6), платные дороги (7),
    оплата общественного транспорта (8). У каждой — свои тематические
    регэкспы (блоки констант выше с пояснениями)."""
    if _domain_of(item.get("url", "")) in NO_CONTENT_FILTER_DOMAINS:
        return 9
    text = f"{item.get('title', '')} {item.get('summary', '')}"
    for pattern in SOURCE_SIGNATURES:
        text = pattern.sub(" ", text)
    text = HASHTAG_RE.sub(" ", text)
    for num, pattern in CONTENT_MARKERS:
        if pattern.search(text):
            # Маркер «отрадн» требует уточнений (см. ALIEN_OTRADNOE_RE и
            # MOSCOW_ANCHOR_RE выше): чужие однофамильцы отсекаются у всех
            # источников, московский якорь обязателен для уровня 3.
            if pattern.pattern.startswith(r"отрадн"):
                if ALIEN_OTRADNOE_RE.search(text):
                    continue
                if item.get("level") == 3 and not MOSCOW_ANCHOR_RE.search(text):
                    continue
            return num
    # Городские категории (согласованы владельцем 2026-11-29), только из
    # новостей текущего дня. Проверяются ДО коммунальной: тарифная новость
    # о парковке/проезде получает точную категорию (6–8), а не общую
    # «тарифную» (5). Районный маркер здесь уже не сработал.
    if (PARKING_THEME_RE.search(text) and PARKING_CHANGE_RE.search(text)
            and MOSCOW_RE.search(text) and is_current_day(item)):
        return PARKING_PRIORITY
    if (ROADS_THEME_RE.search(text) and ROADS_ROAD_RE.search(text)
            and ROADS_CHANGE_RE.search(text)
            and (MOSCOW_RE.search(text) or ROADS_CITY_RE.search(text))
            and is_current_day(item)):
        return ROADS_PRIORITY
    if (TRANSPORT_PAY_RE.search(text) and TRANSPORT_MOVE_RE.search(text)
            and TRANSPORT_CHANGE_RE.search(text)
            and MOSCOW_RE.search(text) and is_current_day(item)):
        return TRANSPORT_PRIORITY
    # Городская категория: Москва + коммунальная тема + признак изменения
    # условий, только из новостей текущего дня (см. комментарий у блоков).
    if (MOSCOW_RE.search(text)
            and UTILITY_TOPIC_RE.search(text)
            and UTILITY_CHANGE_RE.search(text)
            and is_current_day(item)):
        return UTILITY_PRIORITY
    return None


def sort_key(item: dict):
    """Порядок: важность маркера в содержании (меньше = важнее),
    затем уровень источника, затем свежесть; без даты — в конец."""
    published = item.get("published")
    ts = published if published else ""
    return (item.get("content_priority", 9), item["level"], 0 if ts else 1, ts)


def main() -> int:
    parser = argparse.ArgumentParser(description="Отбор новостей для дайджеста")
    parser.add_argument("--top", type=int, default=10, help="сколько новостей оставить")
    parser.add_argument(
        "--raw", type=str, default=None,
        help="путь к сырому файлу (по умолчанию — самый свежий в digest_raw/)",
    )
    args = parser.parse_args()

    # Определяем входной файл
    if args.raw:
        raw_file = Path(args.raw)
    else:
        files = sorted(RAW_DIR.glob("*.json"))
        if not files:
            print("Ошибка: в digest_raw/ нет файлов. Сначала запустите collect.py")
            return 1
        raw_file = files[-1]

    items = json.loads(raw_file.read_text(encoding="utf-8"))
    print(f"Вход: {raw_file} ({len(items)} записей)")

    # 1. Мусор
    items = [it for it in items if not is_junk(it["title"])]
    print(f"После отсева мусора: {len(items)}")

    # 1б. Реклама (цены, промокоды, коммерческие призывы — см. AD_PATTERNS)
    before = len(items)
    items = [it for it in items if not is_ad(it)]
    print(f"Отсеяно рекламы: {before - len(items)}")

    # 1а. Содержание: маркер района (Высоковольтный проезд / Отрадное /
    #     СВАО / Бибирево) в заголовке или тексте; номер маркера = приоритет
    before = len(items)
    ranked = []
    for it in items:
        prio = content_priority(it)
        if prio is not None:
            it["content_priority"] = prio
            ranked.append(it)
    items = ranked
    counts = {}
    for it in items:
        counts[it["content_priority"]] = counts.get(it["content_priority"], 0) + 1
    stat = ", ".join(f"маркер {k}: {v}" for k, v in sorted(counts.items())) or "нет"
    print(f"После фильтра по содержанию: {len(items)} (убрано {before - len(items)}; {stat})")

    # 2. Схлопывание повторов: идём по отсортированному списку и сравниваем
    #    каждый заголовок с уже отобранными
    items.sort(key=sort_key)
    kept: list[dict] = []
    kept_words: list[dict] = []
    dropped_dupes = 0
    for it in items:
        words = dedup_words(it)
        duplicate_of = None
        for idx, kw in enumerate(kept_words):
            if is_duplicate(words, kw):
                duplicate_of = idx
                break
        if duplicate_of is not None:
            main = kept[duplicate_of]
            # Правило приоритета источника: если одна и та же новость есть и в
            # Telegram-канале, и на сайте — ссылка ведёт на сайт, не на канал.
            # Если главной записью стал Telegram-пост, меняем её местами
            # с сайтом-дублем: канал остаётся в списке источников и дублей.
            if is_telegram(main) and not is_telegram(it):
                for field in (
                    "source", "level", "title", "url", "published",
                    "summary", "image",
                ):
                    main[field], it[field] = it[field], main[field]
            # Добавляем источник-дубль в список источников главной записи
            if it["source"] not in main["sources"]:
                main["sources"].append(it["source"])
            # основной источник — первым в списке
            main["sources"] = [main["source"]] + [
                s for s in main["sources"] if s != main["source"]
            ]
            # ссылка дубля сохраняется: пригодится для подбора фото в make_html
            main.setdefault("dup_urls", []).append(it["url"])
            dropped_dupes += 1
            continue
        it["sources"] = [it["source"]]
        kept.append(it)
        kept_words.append(words)

    print(f"Убрано повторов: {dropped_dupes}, осталось: {len(kept)}")

    # 2а. Свежесть: записи старше MAX_AGE_HOURS публикатор не берёт —
    # выбрасываем их здесь, чтобы топ-N не застаивался на вчерашних новостях
    before = len(kept)
    kept = [it for it in kept if is_fresh(it)]
    if before != len(kept):
        print(f"Отброшено устаревших (> {MAX_AGE_HOURS} ч): {before - len(kept)}")

    # 3. Топ N
    selected = kept[: args.top]

    out = {
        "generated": datetime.now(MSK).isoformat(),
        "input_file": str(raw_file),
        "count": len(selected),
        "items": selected,
    }
    OUT_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\nОтобрано {len(selected)} новостей (приоритет: маркер содержания -> уровень источника -> свежесть):")
    for i, it in enumerate(selected, 1):
        src = ", ".join(it["sources"])
        print(f"  {i:2d}. [M{it.get('content_priority', '?')}/L{it['level']}] {it['title'][:70]}  ({src})")
    print(f"\nСохранено в: {OUT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
