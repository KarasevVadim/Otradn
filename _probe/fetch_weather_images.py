# -*- coding: utf-8 -*-
"""Одноразовый сборщик картинок для погодных постов.

Ищет на Wikimedia Commons по 3 кандидата на категорию погоды и
скачивает во временную папку (не в проект!) для ручного просмотра
и отбора: выбранные копируются в weather_images/<категория>.jpg.

Запуск:
    .venv/Scripts/python _probe/fetch_weather_images.py
"""
import json
import sys
from pathlib import Path

import requests

OUT = Path(r"C:/Users/73B5~1/AppData/Local/Temp/weather_candidates")
OUT.mkdir(exist_ok=True)

UA = ("OtradnoeDigest/1.0 (local news project; contact via repo) "
      "requests/python")
TIMEOUT = 30

# категория → поисковый запрос (Викисклад, пространство файлов)
QUERIES = {
    "sun": "sun rays blue sky sunshine",
    "partly": "fair weather cumulus clouds blue sky",
    "overcast": "nimbostratus grey cloudy sky",
    "fog": "fog park trees morning mist",
    "rain": "rain street umbrella weather",
    "snow": "snowfall city street winter",
    "thunder": "lightning thunderstorm night sky",
}


def candidates(query: str, limit: int = 3) -> list[dict]:
    """Кандидаты по запросу: url, title, mime/size (jpeg/png ≥ 800px)."""
    r = requests.get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query", "format": "json",
            "generator": "search",
            "gsrsearch": query, "gsrnamespace": 6, "gsrlimit": 10,
            "prop": "imageinfo", "iiprop": "url|size|mime",
            "iiurlwidth": 1280,
        },
        headers={"User-Agent": UA},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages") or {}
    found = []
    for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
        info = (p.get("imageinfo") or [{}])[0]
        if info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        if info.get("width", 0) < 800:
            continue
        found.append({
            "title": p.get("title", ""),
            "url": info.get("thumburl") or info.get("url"),
            "page": "https://commons.wikimedia.org/wiki/"
                    + p.get("title", "").replace(" ", "_"),
        })
        if len(found) >= limit:
            break
    return found


def main() -> int:
    for cat, query in QUERIES.items():
        print(f"== {cat}: {query}")
        try:
            found = candidates(query)
        except Exception as e:
            print(f"   поиск не удался ({e.__class__.__name__}: {e})")
            continue
        for i, cand in enumerate(found, 1):
            dest = OUT / f"{cat}_{i}.jpg"
            try:
                img = requests.get(cand["url"], headers={"User-Agent": UA},
                                   timeout=TIMEOUT)
                img.raise_for_status()
                dest.write_bytes(img.content)
                (OUT / f"{cat}_{i}.json").write_text(
                    json.dumps(cand, ensure_ascii=False, indent=1),
                    encoding="utf-8")
                print(f"   {dest.name}: {len(img.content) // 1024} КБ — "
                      f"{cand['title'][:70]}")
            except Exception as e:
                print(f"   {dest.name}: не скачалось ({e.__class__.__name__})")
    print("\nГотово, папка:", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
