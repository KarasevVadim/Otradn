# -*- coding: utf-8 -*-
"""Генерация HTML-файлов: по одному на статью из digest_selected.json.

Для каждой статьи:
  1) Загружается страница источника, извлекается картинка новости
     (og:image или первая контентная картинка из wp-content/uploads).
  2) Если картинки нет — фото из статей-дублей (та же новость в других
     источниках, ссылки сохраняет select.py в поле dup_urls).
  3) Если и там нет — карта места из новости (OpenStreetMap: LLM решает,
     привязана ли новость к месту, Nominatim находит координаты, карта
     собирается из тайлов с маркером и подписью).
  4) Если места нет или карта не удалась — тематическое фото по теме
     статьи из Wikimedia Commons (бесплатный API, запрос готовит LLM,
     только по названному в новости конкретному объекту).
  5) Если ничего не нашлось — SVG-заглушка с заголовком статьи.
  ИИ-генерация (Pollinations / Z.ai CogView) пока отключена — функции
  generate_* оставлены в коде без вызовов.
Результат: digest/<дата>/articles_html/<slug>.html
"""
import html
import io
import json
import math
import re
import textwrap
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
SELECTED = BASE / "digest_selected.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
TIMEOUT = 25
IMG_TIMEOUT = 120  # генерация картинки занимает заметно дольше загрузки страницы

# Картинки-заглушки, которые не являются иллюстрацией новости
FAKE_IMAGES = ("favicon.svg", "/2020/03/7.png", "logotip", "logo.")

# Цвета заглушек по источникам
SOURCE_COLORS = {
    "Наше Отрадное": ("#1e3a5f", "#4a7ba6"),
    "Северный вестник": ("#3a5f1e", "#7ba64a"),
    "Звёздный Бульвар": ("#5f1e3a", "#a64a7b"),
}
DEFAULT_COLORS = ("#333333", "#777777")


def load_env() -> dict:
    """Прочитать .env проекта в словарь (без внешних зависимостей)."""
    env = {}
    env_file = BASE / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip()
    return env


# ── Переключение LLM-ключей ─────────────────────────────────────────────
# Ключи берутся из .env: LLM_API_KEY (основной), LLM_API_KEY2 (запасной).
# При исчерпании лимита (429, код 1310) рабочий ключ переключается на
# следующий и до конца запуска используется он.
_key_state = {"idx": 0}


def llm_keys(env: dict) -> list[str]:
    """Список заданных ключей: LLM_API_KEY, затем LLM_API_KEY2."""
    keys = [k for k in (env.get("LLM_API_KEY", ""),
                        env.get("LLM_API_KEY2", "")) if k]
    return keys or [""]


def llm_key(env: dict) -> str:
    """Текущий рабочий ключ (с учётом переключений)."""
    keys = llm_keys(env)
    return keys[_key_state["idx"] % len(keys)]


def llm_rotate_key(env: dict, status_code: int, body: str) -> bool:
    """Исчерпан ли лимит ключа и есть ли куда переключиться.

    Возвращает True, если переключились на запасной ключ.
    """
    if status_code == 429 and "1310" in body and len(llm_keys(env)) > 1:
        _key_state["idx"] += 1
        print("    лимит ключа LLM исчерпан — переключаюсь на запасной")
        return True
    return False


def llm_messages_post(env: dict, payload: dict, timeout: float):
    """POST к <LLM_BASE_URL>/v1/messages с переключением ключей.

    При исчерпании лимита (429, код 1310) повторяет запрос со следующим
    ключом. Возвращает Response при HTTP 200, иначе None.
    """
    url = env.get("LLM_BASE_URL", "").rstrip("/") + "/v1/messages"
    for _ in range(len(llm_keys(env))):
        try:
            r = requests.post(
                url,
                headers={
                    "x-api-key": llm_key(env),
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json=payload,
                timeout=timeout,
            )
        except Exception as e:
            print(f"    ошибка LLM ({e.__class__.__name__}: {e})")
            return None
        if r.status_code == 200:
            return r
        if not llm_rotate_key(env, r.status_code, r.text):
            print(f"    LLM ответила {r.status_code}: {r.text[:120]}")
            return None
    return None


def build_image_prompt(env: dict, title: str, summary: str) -> str:
    """Готовый промпт для генерации: LLM переводит новость в английскую
    описательную сцену; при недоступности LLM — сырой заголовок."""
    llm_base = env.get("LLM_BASE_URL", "").rstrip("/")
    llm_model = env.get("LLM_MODEL", "glm-4.6")
    if llm_base:
        try:
            r = llm_messages_post(env, {
                "model": llm_model,
                "max_tokens": 1024,
                # glm-4.6 по умолчанию «думает» и съедает лимит токенов — отключаем
                "thinking": {"type": "disabled"},
                "messages": [{
                    "role": "user",
                    "content": (
                        "Составь короткий промпт на английском (одно "
                        "предложение, до 40 слов) для генерации реалистичной "
                        "фотографии-иллюстрации к новости. Только сцена, "
                        "без текста на изображении и без надписей. "
                        f"Новость: {title}. {summary[:300]}"
                    ),
                }],
            }, TIMEOUT)
            if r is None:
                raise RuntimeError("LLM недоступна")
            blocks = r.json().get("content", [])
            prompt = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
            if prompt:
                return prompt
        except Exception as e:
            print(f"    промпт через LLM не удался ({e.__class__.__name__}: {e})")
    return f"Realistic photo illustration for a local news article: {title}"


def generate_ai_image(env: dict, prompt: str, dest_base: Path) -> str | None:
    """Сгенерировать картинку через Z.ai CogView, скачать и сохранить.

    Возвращает относительный путь (images/<имя>) или None.
    """
    img_base = env.get("IMG_BASE_URL", "https://api.z.ai/api/paas/v4").rstrip("/")
    model = env.get("IMG_MODEL", "cogview-4")
    size = env.get("IMG_SIZE", "1280x720")
    # генерация идёт тем же ключом, что и текстовые запросы: при исчерпании
    # лимита пробуем запасной ключ, при полной неудаче — None
    for _ in range(len(llm_keys(env))):
        try:
            r = requests.post(
                f"{img_base}/images/generations",
                headers={
                    "Authorization": f"Bearer {llm_key(env)}",
                    "Content-Type": "application/json",
                },
                json={"model": model, "prompt": prompt, "size": size},
                timeout=IMG_TIMEOUT,
            )
            if r.status_code != 200 and llm_rotate_key(env, r.status_code, r.text):
                continue  # лимит ключа исчерпан — пробуем запасной
            r.raise_for_status()
        except Exception as e:
            print(f"    ИИ-генерация не удалась ({e.__class__.__name__}: {e})")
            return None
        try:
            url = (r.json().get("data") or [{}])[0].get("url")
            if not url:
                print("    в ответе CogView нет ссылки на картинку")
                return None
            img = requests.get(url, timeout=TIMEOUT)
            img.raise_for_status()
            name = dest_base.name + ".jpg"
            (dest_base.parent / name).write_bytes(img.content)
            print(f"    сгенерировано ({model}): {prompt[:60]}…")
            return "images/" + name
        except Exception as e:
            print(f"    ИИ-генерация не удалась ({e.__class__.__name__}: {e})")
            return None
    return None


def generate_pollinations_image(prompt: str, dest_base: Path, size: str = "1280x720") -> str | None:
    """Сгенерировать картинку через бесплатный Pollinations.ai (без ключа).

    Лимит бесплатного тарифа — 1 картинка в 45 секунд с IP: при ответе
    402 FREE_LIMIT ждём указанное число секунд и повторяем (до 3 попыток).
    Возвращает относительный путь (images/<имя>) или None.
    """
    try:
        w, _, h = size.lower().partition("x")
        params = {"width": int(w or 1280), "height": int(h or 720), "nologo": "true"}
        for attempt in range(3):
            r = requests.get(
                "https://image.pollinations.ai/prompt/" + requests.utils.quote(prompt),
                params=params,
                timeout=IMG_TIMEOUT,
            )
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                name = dest_base.name + ".jpg"
                (dest_base.parent / name).write_bytes(r.content)
                print(f"    сгенерировано (Pollinations): {prompt[:60]}…")
                return "images/" + name
            # Бесплатный лимит: в теле ответа «Retry after N[s]» — ждём и пробуем снова
            wait = 50
            if r.status_code == 402:
                m = re.search(r"[Rr]etry after (\d+)", r.text)
                if m:
                    wait = int(m.group(1)) + 3
                print(f"    лимит Pollinations, жду {wait} с (попытка {attempt + 1}/3)…")
                time.sleep(wait)
            else:
                print(f"    Pollinations ответил {r.status_code}: {r.text[:120]}")
                return None
        print("    Pollinations: лимит не снялся после 3 попыток")
        return None
    except Exception as e:
        print(f"    ИИ-генерация Pollinations не удалась ({e.__class__.__name__}: {e})")
        return None


# ── Карта места из новости (OpenStreetMap, шаг 3 цепочки) ────────────────
# OSM требует вежливого User-Agent с названием приложения для тайлов
# и Nominatim; без него сервер отвечает 403.
OSM_UA = {"User-Agent": "OtradnoeDigest/1.0 (local news digest)"}
MAP_W, MAP_H = 1280, 720   # размер карты-иллюстрации


def extract_map_place(env: dict, title: str, summary: str) -> dict | None:
    """LLM решает, привязана ли новость к конкретному месту в Москве.

    Возвращает {"query": адрес для геокодера, "label": подпись на карте,
    "zoom": 14-17} или None, если места в новости нет.
    """
    llm_base = env.get("LLM_BASE_URL", "").rstrip("/")
    llm_model = env.get("LLM_MODEL", "glm-4.6")
    if not llm_base:
        return None
    try:
        r = llm_messages_post(env, {
            "model": llm_model,
            "max_tokens": 500,
            "thinking": {"type": "disabled"},
            "messages": [{
                "role": "user",
                "content": (
                    f"Новость: {title}. {summary[:300]}\n\n"
                    "Это локальная новость района Отрадное в Москве.\n"
                    "Определи, привязана ли новость к конкретному месту "
                    "(улица, адрес, участок дороги, парк, станция метро). "
                    "Новость интересует читателей района Отрадное: если "
                    "место — протяжённая дорога или хорда, в query уточни "
                    "участок рядом с районом Отрадное (например: "
                    "Северо-Восточная хорда, Отрадное, Москва).\n"
                    "Если да — верни JSON одной строкой:\n"
                    '{"map": true, "query": "адрес для поиска на карте '
                    'по-русски, например: улица Бестужевых, Москва", '
                    '"label": "подпись для карты — полное название места '
                    'без сокращений, например: ул. Бестужевых или '
                    'Северо-Восточная хорда", "zoom": число 14-17 (16 — '
                    'отдельная улица или двор, 14 — крупная дорога или '
                    'район)}\n'
                    'Если новости не привязана к месту — верни {"map": false}. '
                    "Только JSON, без пояснений."
                ),
            }],
        }, TIMEOUT)
        if r is None:
            raise RuntimeError("LLM недоступна")
        blocks = r.json().get("content", [])
        text = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        mm = re.search(r"\{.*\}", text, re.S)
        if not mm:
            return None
        d = json.loads(mm.group(0))
        if not d.get("map") or not d.get("query"):
            return None
        return {
            "query": str(d["query"])[:120],
            "label": str(d.get("label") or d["query"])[:60],
            "zoom": min(17, max(13, int(d.get("zoom") or 15))),
        }
    except Exception as e:
        print(f"    место из новости не выделено ({e.__class__.__name__}: {e})")
        return None


def geocode_place(query: str) -> dict | None:
    """Найти место через Nominatim (OpenStreetMap, бесплатно, без ключа).

    Возвращает {"lat": ..., "lon": ..., "name": ...} или None.
    """
    try:
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "limit": 1,
                    "accept-language": "ru"},
            headers=OSM_UA, timeout=TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
        if not data:
            return None
        return {"lat": float(data[0]["lat"]), "lon": float(data[0]["lon"]),
                "name": data[0].get("display_name", "")}
    except Exception as e:
        print(f"    геокодирование не удалось ({e.__class__.__name__}: {e})")
        return None


def _map_font(size: int):
    """Шрифт с кириллицей для подписей на карте (системный Windows)."""
    for name in ("segoeuib.ttf", "arialbd.ttf", "arial.ttf"):
        p = Path("C:/Windows/Fonts") / name
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_osm_map(lat: float, lon: float, zoom: int, label: str,
                   dest_base: Path) -> str | None:
    """Собрать фрагмент карты OSM с маркером и подписью места.

    Тайлы скачиваются с tile.openstreetmap.org и склеиваются с помощью
    PIL; вверху плашка с подписью места, внизу — обязательная атрибуция
    «© OpenStreetMap contributors» (требование лицензии ODbL).
    Возвращает images/<имя> или None.
    """
    ts = 256  # размер тайла OSM
    n = 2 ** zoom
    # мировые пиксельные координаты центра (проекция Меркатора)
    px = (lon + 180.0) / 360.0 * ts * n
    lat_rad = math.radians(lat)
    py = (1.0 - math.log(math.tan(lat_rad) + 1 / math.cos(lat_rad)) / math.pi) / 2.0 * ts * n
    # диапазон тайлов, покрывающий картинку
    x0 = int((px - MAP_W / 2) // ts)
    x1 = int((px + MAP_W / 2) // ts)
    y0 = int((py - MAP_H / 2) // ts)
    y1 = int((py + MAP_H / 2) // ts)
    canvas = Image.new("RGB", ((x1 - x0 + 1) * ts, (y1 - y0 + 1) * ts), "#dde8e8")
    try:
        for tx in range(x0, x1 + 1):
            for ty in range(y0, y1 + 1):
                if ty < 0 or ty >= n:
                    continue  # за пределами карты (полюса)
                r = requests.get(
                    f"https://tile.openstreetmap.org/{zoom}/{tx % n}/{ty}.png",
                    headers=OSM_UA, timeout=TIMEOUT,
                )
                if r.status_code == 200:
                    tile = Image.open(io.BytesIO(r.content)).convert("RGB")
                    canvas.paste(tile, ((tx - x0) * ts, (ty - y0) * ts))
                time.sleep(0.12)  # вежливая пауза между запросами тайлов
    except Exception as e:
        print(f"    тайлы OSM не скачались ({e.__class__.__name__}: {e})")
        return None
    # кадрируем до MAP_W×MAP_H с центром в точке (px, py)
    cx = int(px - x0 * ts)
    cy = int(py - y0 * ts)
    left = min(max(cx - MAP_W // 2, 0), canvas.width - MAP_W)
    top = min(max(cy - MAP_H // 2, 0), canvas.height - MAP_H)
    img = canvas.crop((left, top, left + MAP_W, top + MAP_H))
    draw = ImageDraw.Draw(img, "RGBA")
    # маркер места — красная точка с белым контуром в центре
    mx, my = cx - left, cy - top
    draw.ellipse([mx - 14, my - 14, mx + 14, my + 14],
                 fill=(214, 40, 40, 255), outline=(255, 255, 255, 255), width=4)
    # плашка с подписью места вверху слева
    font = _map_font(44)
    tb = draw.textbbox((0, 0), label, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    draw.rounded_rectangle([16, 16, 16 + tw + 28, 16 + th + 24], radius=10,
                           fill=(255, 255, 255, 235), outline=(0, 0, 0, 90), width=2)
    draw.text((30, 26), label, font=font, fill=(25, 25, 25))
    # атрибуция внизу справа (обязательна по лицензии OSM)
    small = _map_font(22)
    attr = "© OpenStreetMap contributors"
    ab = draw.textbbox((0, 0), attr, font=small)
    draw.rounded_rectangle([MAP_W - ab[2] - 30, MAP_H - ab[3] - 26, MAP_W - 12, MAP_H - 12],
                           radius=6, fill=(255, 255, 255, 210))
    draw.text((MAP_W - ab[2] - 20, MAP_H - ab[3] - 20), attr, font=small,
              fill=(60, 60, 60, 230))
    name = dest_base.name + ".png"
    img.save(dest_base.parent / name)
    return "images/" + name


def place_map_image(env: dict, title: str, summary: str, dest_base: Path,
                    banned_queries: set[str] | None = None) -> str | None:
    """Шаг 3 цепочки: карта места из новости (OpenStreetMap).

    banned_queries — запросы, карты по которым уже браковались контролем
    качества: они не повторяются. Возвращает images/<имя> или None.
    """
    banned_queries = banned_queries or set()
    place = extract_map_place(env, title, summary)
    if not place:
        print("    привязки к месту в новости нет — карту не строим")
        return None
    if place["query"] in banned_queries:
        print("    карта по этому месту уже браковалась — не повторяю")
        return None
    print(f"    новость привязана к месту: «{place['label']}» (zoom {place['zoom']})")
    geo = geocode_place(place["query"])
    if not geo:
        print("    место не найдено на карте")
        return None
    img = render_osm_map(geo["lat"], geo["lon"], place["zoom"], place["label"],
                         dest_base)
    if not img:
        return None
    save_meta(dest_base.parent, dest_base.name, {
        "step": 3, "kind": "map", "query": place["query"],
        "label": place["label"], "zoom": place["zoom"],
        "lat": geo["lat"], "lon": geo["lon"],
    })
    print(f"    карта OSM готова: {geo['name'][:80]}")
    return img


def slug_from_url(url: str) -> str:
    """Имя файла — последний сегмент пути URL."""
    path = urlparse(url).path.rstrip("/")
    slug = path.rsplit("/", 1)[-1]
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in slug) or "article"


def find_article_image(page_html: str, page_url: str) -> str | None:
    """Найти URL настоящей картинки новости на странице."""
    src_lower = lambda s: s.lower()
    # 1) первая контентная картинка из wp-content/uploads (реальные фото)
    body = re.findall(
        r"<img[^>]+(?:src|data-src)=[\"'](.*?)[\"']", page_html, re.I
    )
    for src in body:
        src = urljoin(page_url, src.strip())
        if "/wp-content/uploads/" in src_lower(src) and not any(
            f in src_lower(src) for f in FAKE_IMAGES
        ):
            return src
    # 2) og:image, если это не favicon/логотип темы
    og = re.search(
        r"property=[\"']og:image[\"'][^>]*content=[\"'](.*?)[\"']",
        page_html, re.I,
    ) or re.search(
        r"content=[\"'](.*?)[\"'][^>]*property=[\"']og:image[\"']",
        page_html, re.I,
    )
    if og:
        src = urljoin(page_url, og.group(1).strip())
        if not any(f in src_lower(src) for f in FAKE_IMAGES):
            return src
    return None


def download_image(img_url: str, dest_base: Path) -> str | None:
    """Скачать картинку, вернуть имя файла или None."""
    try:
        r = requests.get(img_url, headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        ctype = r.headers.get("Content-Type", "")
        # расширение по URL, иначе по Content-Type
        ext = Path(urlparse(img_url).path).suffix.lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            ext = {  # noqa: объявление соответствия
                "image/jpeg": ".jpg", "image/png": ".png",
                "image/webp": ".webp", "image/gif": ".gif",
            }.get(ctype, ".jpg")
        name = dest_base.name + ext
        (dest_base.parent / name).write_bytes(r.content)
        # возвращаем путь относительно папки articles_html
        return "images/" + name
    except Exception as e:
        print(f"    не скачалась ({e.__class__.__name__}: {e})")
        return None


def svg_placeholder(title: str, source: str, out_path: Path) -> None:
    """Сгенерировать SVG-заглушку с заголовком статьи."""
    c1, c2 = SOURCE_COLORS.get(source, DEFAULT_COLORS)
    # перенос заголовка по словам, максимум 4 строки
    lines = []
    for raw_line in textwrap.wrap(title, width=38, max_lines=4,
                                  placeholder="…", break_long_words=False):
        lines.append(html.escape(raw_line))
    tspans = "\n".join(
        f'    <tspan x="40" dy="{1.35 if i else 0}em">{line}</tspan>'
        for i, line in enumerate(lines)
    )
    label = html.escape(source)
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{c1}"/>
      <stop offset="1" stop-color="{c2}"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg)"/>
  <rect x="40" y="440" width="120" height="6" fill="#ffffff" opacity="0.6"/>
  <text x="40" y="120" font-family="Georgia, serif" font-size="44" fill="#ffffff">
{tspans}
  </text>
  <text x="40" y="560" font-family="Arial, sans-serif" font-size="26" fill="#ffffff" opacity="0.8">Иллюстрация сгенерирована &#183; источник: {label}</text>
</svg>
'''
    out_path.write_text(svg, encoding="utf-8")


def save_meta(images_dir: Path, slug: str, meta: dict) -> None:
    """Сохранить происхождение картинки (шаг цепочки, URL/запрос).

    Файл <slug>.json используется контролем качества (verify_images.py),
    чтобы знать, что именно забраковать при несоответствии.
    """
    (images_dir / (slug + ".json")).write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8"
    )


def fetch_image(item: dict, images_dir: Path, env: dict | None = None,
                banned_urls: set[str] | None = None,
                banned_files: set[str] | None = None) -> str | None:
    """Получить файл картинки для статьи.

    Цепочка: фото из статьи → фото из статьи-дубля → карта места
    (OpenStreetMap) → тематическое фото из интернета (Wikimedia Commons)
    → SVG-заглушка.
    banned_urls / banned_files — забракованные контролем качества URL
    картинок и файлы Commons: не используются повторно. В banned_urls
    также попадают запросы карт, забракованных контролем.
    Возвращает относительный путь (images/<имя>) или None.
    """
    slug = slug_from_url(item["url"])
    banned_urls = banned_urls or set()
    banned_files = banned_files or set()
    # кэш: если файл уже есть для этого slug — не перекачиваем
    existing = sorted(images_dir.glob(slug + ".*"))
    existing = [f for f in existing if f.suffix.lower() != ".json"]
    if existing:
        return "images/" + existing[0].name

    # Шаг 1: родное фото из самой статьи
    img_file = None
    try:
        r = requests.get(item["url"], headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        img_url = find_article_image(r.text, item["url"])
        if img_url and img_url in banned_urls:
            print("    картинка источника забракована контролем, пропускаю")
            img_url = None
        if img_url:
            print(f"    найдена картинка: {img_url}")
            img_file = download_image(img_url, images_dir / slug)
            if img_file:
                save_meta(images_dir, slug, {"step": 1, "url": img_url})
        elif not img_url:
            print("    картинки на странице нет")
    except Exception as e:
        print(f"    страница не открылась ({e.__class__.__name__}: {e})")

    # Шаг 2: фото из статей-дублей (та же новость у других источников)
    if img_file is None and item.get("dup_urls"):
        print(f"    ищу фото в дублях ({len(item['dup_urls'])} шт)…")
        img_file = dup_article_image(item, images_dir, banned_urls=banned_urls)

    # Шаг 3: карта места из новости (OpenStreetMap) — если новость
    # привязана к конкретному месту (улица, адрес, участок дороги)
    if img_file is None:
        env = env if env is not None else load_env()
        img_file = place_map_image(env, item["title"], item.get("summary", ""),
                                   images_dir / slug, banned_urls)

    # Шаг 4: тематическое фото из интернета (Wikimedia Commons) — только
    # по точному запросу (конкретный объект назван в новости)
    if img_file is None:
        query = build_search_query(env, item["title"], item.get("summary", ""))
        if query:
            print(f"    поиск фото на Commons по запросу «{query}»…")
            img_file = commons_topic_image(query, images_dir / slug,
                                           banned_files=banned_files)
        else:
            print("    конкретного объекта в новости нет — Commons не ищем")

    # Шаг 5: SVG-заглушка
    if img_file is None:
        stub = images_dir / (slug + ".svg")
        svg_placeholder(item["title"], item["source"], stub)
        img_file = "images/" + stub.name
    return img_file


def dup_article_image(item: dict, images_dir: Path,
                      banned_urls: set[str] | None = None) -> str | None:
    """Фото из статей-дублей: та же новость в других источниках.

    Перебирает dup_urls, у первого же открывшегося дубля ищет картинку
    тем же способом, что и в основной статье. Скачивает под slug основной
    статьи (общий кэш).
    """
    slug = slug_from_url(item["url"])
    banned_urls = banned_urls or set()
    for url in item.get("dup_urls", []):
        try:
            r = requests.get(url, headers=UA, timeout=TIMEOUT)
            r.raise_for_status()
            img_url = find_article_image(r.text, url)
            if not img_url:
                print(f"    в дубле картинки нет: {url}")
                continue
            if img_url in banned_urls:
                print("    картинка дубля забракована контролем, пропускаю")
                continue
            print(f"    найдена картинка в дубле: {img_url}")
            got = download_image(img_url, images_dir / slug)
            if got:
                save_meta(images_dir, slug, {"step": 2, "article": url, "url": img_url})
                return got
        except Exception as e:
            print(f"    дуль не открылся ({e.__class__.__name__}: {e}): {url}")
    return None


def build_search_query(env: dict, title: str, summary: str) -> str:
    """Поисковый запрос для Wikimedia Commons.

    Ужесточённое правило: Commons-фото берём только когда в новости
    назван конкретный объект с фотографируемым образом (здание, улица,
    парк, станция метро, персона, учреждение). LLM возвращает запрос
    на английском (2-5 слов) или NONE, если конкретного объекта нет.
    Общие запросы («район Отрадное», слова заголовка) дают нерелевантные
    фото — они запрещены; без точного запроса — сразу SVG-заглушка.
    """
    llm_base = env.get("LLM_BASE_URL", "").rstrip("/")
    llm_model = env.get("LLM_MODEL", "glm-4.6")
    if llm_base:
        try:
            r = llm_messages_post(env, {
                "model": llm_model,
                "max_tokens": 500,  # glm-4.6 сначала думает (thinking-блок),
                # малый лимит съедается рассуждениями и текст не успевает
                "messages": [{
                    "role": "user",
                    "content": (
                        "Из новости выдели главный конкретный объект для "
                        "иллюстрации и составь короткий поисковый запрос "
                        "на английском (2-5 слов): здание, улица, парк, "
                        "станция метро, персона, учреждение и т.п. Объект "
                        "должен быть НАЗВАН в самой новости — не подбирай "
                        "«близкие по смыслу» места и темы. Происшествия "
                        "без узнаваемого объекта (ДТП, пожар в квартире, "
                        "пропажа телефона или вещей, обыск) — возвращай "
                        "ровно NONE: случайное «тематическое» фото "
                        "недопустимо. Если конкретного объекта в новости "
                        "нет, верни ровно NONE. "
                        "Только сам запрос или NONE, без пояснений. "
                        f"Новость: {title}. {summary[:200]}"
                    ),
                }],
            }, TIMEOUT)
            if r is None:
                raise RuntimeError("LLM недоступна")
            blocks = r.json().get("content", [])
            q = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip().strip('"')
            if q and "none" not in q.lower()[:10]:
                return q
            return ""  # конкретного объекта нет — Commons не ищем
        except Exception as e:
            print(f"    запрос через LLM не удался ({e.__class__.__name__}: {e})")
    return ""  # без LLM точный запрос не получить — сразу заглушка


def build_search_query_variants(env: dict, title: str, summary: str,
                                n: int = 3) -> list[str]:
    """Варианты поисковых запросов для повторных попыток подбора.

    Используется контролем качества: если картинка не прошла проверку,
    пробуем другие запросы (другой угол темы, имя персоны, обобщение).
    """
    llm_base = env.get("LLM_BASE_URL", "").rstrip("/")
    llm_model = env.get("LLM_MODEL", "glm-4.6")
    if llm_base:
        try:
            r = llm_messages_post(env, {
                "model": llm_model,
                "max_tokens": 800,
                "messages": [{
                    "role": "user",
                    "content": (
                        f"Новость: {title}. {summary[:200]}\n"
                        "Предложи 3 РАЗНЫХ коротких поисковых запроса на "
                        "английском (каждый 2-5 слов, с новой строки, без "
                        "нумерации) для поиска фотографии на Wikimedia "
                        "Commons: разные углы темы — конкретный объект, "
                        "участвующая персона, обобщение темы. Только запросы."
                    ),
                }],
            }, TIMEOUT)
            if r is None:
                raise RuntimeError("LLM недоступна")
            blocks = r.json().get("content", [])
            text = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
            variants = [v.strip().strip('"') for v in text.splitlines() if v.strip()]
            if variants:
                return variants[:n]
        except Exception as e:
            print(f"    варианты запросов через LLM не удались ({e.__class__.__name__}: {e})")
    return [build_search_query(env, title, summary)]


WIKI_UA = {"User-Agent": "OtradnoeDigest/1.0 (local news digest script)"}


def commons_topic_image(query: str, dest_base: Path,
                        banned_files: set[str] | None = None) -> str | None:
    """Найти тематическое фото на Wikimedia Commons (бесплатный API,
    без ключа) и скачать. Берёт первый по релевантности результат
    jpeg/png шириной от 800px. banned_files — забракованные контролем
    качества файлы Commons (заголовки вида «File:….jpg»): пропускаются.
    Возвращает images/<имя> или None.
    """
    if not query:
        return None
    banned_files = banned_files or set()
    try:
        r = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": query,
                "gsrnamespace": 6,
                "gsrlimit": 8,
                "prop": "imageinfo",
                "iiprop": "url|size|mime",
                "iiurlwidth": 1280,
            },
            headers=WIKI_UA,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        pages = (r.json().get("query") or {}).get("pages") or {}
        for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
            title = p.get("title", "")
            if title in banned_files:
                print(f"    пропущен забракованный файл: {title[:60]}")
                continue
            info = (p.get("imageinfo") or [{}])[0]
            if info.get("mime") not in ("image/jpeg", "image/png"):
                continue
            if info.get("width", 0) < 800:
                continue
            url = info.get("thumburl") or info.get("url")
            img = requests.get(url, headers=WIKI_UA, timeout=TIMEOUT)
            img.raise_for_status()
            name = dest_base.name + ".jpg"
            (dest_base.parent / name).write_bytes(img.content)
            save_meta(dest_base.parent, dest_base.name,
                      {"step": 4, "query": query, "file": title})
            print(f"    скачано с Commons: {title[:80]}")
            return "images/" + name
        print("    на Commons подходящих фото нет")
        return None
    except Exception as e:
        print(f"    поиск на Commons не удался ({e.__class__.__name__}: {e})")
        return None


TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ font-family: Georgia, 'Times New Roman', serif; max-width: 720px;
         margin: 2rem auto; padding: 0 1rem; line-height: 1.6; color: #1a1a1a; }}
  header {{ border-bottom: 2px solid #ccc; padding-bottom: .75rem; margin-bottom: 1.25rem; }}
  .meta {{ color: #666; font-size: .9rem; margin-top: .5rem; }}
  h1 {{ font-size: 1.6rem; line-height: 1.3; margin: 0; }}
  .image img {{ width: 100%; height: auto; display: block; margin: 0 0 1.25rem;
                border-radius: 4px; }}
  .summary {{ font-size: 1.05rem; }}
  footer {{ margin-top: 2rem; border-top: 1px solid #ddd; padding-top: .75rem;
            font-size: .9rem; color: #444; }}
  a {{ color: #0b5394; }}
</style>
</head>
<body>
<article>
  <div class="image"><img src="{image}" alt="{title}"></div>
  <header>
    <h1>{title}</h1>
    <div class="meta">
      Источник: {source} &middot; Опубликовано: {published}
    </div>
  </header>
  <div class="summary">{summary}</div>
  <footer>
    <p><a href="{url}">Читать полную версию на сайте источника &rarr;</a>{other_sources}</p>
  </footer>
</article>
</body>
</html>
"""


def main():
    data = json.loads(SELECTED.read_text(encoding="utf-8"))
    items = data["items"]
    date = data["generated"][:10]
    out_dir = BASE / "digest" / date / "articles_html"
    images_dir = out_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    env = load_env()

    for item in items:
        print(item["title"][:60])
        image = fetch_image(item, images_dir, env)

        title = html.escape(item["title"])
        summary = html.escape(item["summary"].strip())
        # обрезаем служебный хвост «[…]», который даёт RSS
        if summary.endswith("[&hellip;]") or summary.endswith("[…]"):
            summary = summary.rsplit("[", 1)[0].strip() + "…"
        sources = item.get("sources", [item["source"]])
        # другие источники — той же строкой после ссылки; пусто, если их нет
        others = ", ".join(html.escape(s) for s in sources if s != item["source"])
        other = f" &middot; Другие источники: {others}" if others else ""
        page = TEMPLATE.format(
            title=title,
            source=html.escape(item["source"]),
            published=html.escape((item.get("published") or "—")[:10]),
            summary=summary,
            image=html.escape(image or "", quote=True),
            url=html.escape(item["url"], quote=True),
            other_sources=other,
        )
        out_path = out_dir / (slug_from_url(item["url"]) + ".html")
        out_path.write_text(page, encoding="utf-8")
        print(f"  OK  {out_path.name}  (картинка: {image})")

    print(f"\nВсего файлов: {len(items)}, папка: {out_dir}")


if __name__ == "__main__":
    main()
