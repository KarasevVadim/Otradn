# -*- coding: utf-8 -*-
"""
Сборка дайджеста (Шаг 4) — по шаблону, без языковой модели и без API-ключа.

Берёт отобранные новости из digest_selected.json (результат Шага 3) и
складывает их в готовый текст: заголовок, описание (если собрано сборщиком),
ссылка на источник. Новости группируются по уровням: район → округ → город.

Результат:
    digest/<дата>/digest.md   — дайджест
    digest/<дата>/sources.md  — сводный список источников и ссылок

Запуск:
    .venv/Scripts/python build_digest.py [--selected digest_selected.json]
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
MSK = timezone(timedelta(hours=3))

# Заголовки разделов по уровням приоритета (см. sources.json)
LEVEL_TITLES = {
    1: "Район Отрадное",
    2: "Округ СВАО",
    3: "Москва",
}


def shorten(text: str, limit: int = 300) -> str:
    """Обрезает длинный текст по границе слова и ставит многоточие."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:—-") + "…"


def build_digest_md(items: list[dict], date_str: str) -> str:
    """Собирает текст дайджеста в Markdown по шаблону."""
    lines = [f"# Дайджест района Отрадное — {date_str}", ""]

    current_level = None
    for it in items:
        level = it["level"]
        if level != current_level:
            current_level = level
            lines.append(f"## {LEVEL_TITLES.get(level, 'Прочее')}")
            lines.append("")

        lines.append(f"**{it['title']}**")
        summary = shorten(it.get("summary", ""))
        if summary:
            lines.append("")
            lines.append(summary)
        # Каждая новость обязательно завершается ссылкой на источник
        lines.append("")
        lines.append(f"Источник: {it['url']}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_sources_md(items: list[dict], date_str: str) -> str:
    """Сводный список источников и ссылок."""
    lines = [f"# Источники дайджеста за {date_str}", ""]
    for it in items:
        lines.append(f"- **{it['title']}**")
        for s in it.get("sources", [it["source"]]):
            lines.append(f"  - {s}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Сборка дайджеста по шаблону")
    parser.add_argument("--selected", type=str, default="digest_selected.json")
    args = parser.parse_args()

    selected_file = BASE_DIR / args.selected
    if not selected_file.exists():
        print(f"Ошибка: не найден {selected_file}. Сначала запустите select.py")
        return 1

    data = json.loads(selected_file.read_text(encoding="utf-8"))
    items = data["items"]
    if not items:
        print("Отобранных новостей нет — дайджест не собирается.")
        return 1

    date_str = data.get("generated", datetime.now(MSK).isoformat())[:10]
    print(f"Новостей на входе: {len(items)} | дата: {date_str}")

    out_dir = BASE_DIR / "digest" / date_str
    out_dir.mkdir(parents=True, exist_ok=True)

    digest_file = out_dir / "digest.md"
    digest_file.write_text(build_digest_md(items, date_str), encoding="utf-8")

    sources_file = out_dir / "sources.md"
    sources_file.write_text(build_sources_md(items, date_str), encoding="utf-8")

    print(f"\nГотово:\n  {digest_file}\n  {sources_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
