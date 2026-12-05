# -*- coding: utf-8 -*-
"""Одноразовый поиск геопривязанных фото района Отрадное на Викискладе.

Commons geosearch: все фото с координатами в радиусе от центра района,
нужны для отбора картинок погодных постов (местные фото по типам погоды).
"""
import sys

import requests

LAT, LON = 55.835, 37.605
RADIUS = 3000  # метры (максимум 10000)
UA = "OtradnoeDigest/1.0 (local news project; contact via repo)"
TIMEOUT = 30


def main() -> int:
    r = requests.get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query", "format": "json",
            "generator": "geosearch",
            "ggscoord": f"{LAT}|{LON}",
            "ggsradius": RADIUS,
            "ggslimit": 100,
            "ggsnamespace": 6,
            "prop": "imageinfo",
            "iiprop": "url|size|mime",
            "iiurlwidth": 1280,
        },
        headers={"User-Agent": UA},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages") or {}
    print(f"найдено геопривязанных файлов: {len(pages)}\n")
    for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
        info = (p.get("imageinfo") or [{}])[0]
        mime = info.get("mime", "?")
        w = info.get("width", 0)
        if mime not in ("image/jpeg", "image/png") or w < 800:
            continue
        print(f"- {p.get('title', '')[:90]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
