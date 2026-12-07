# -*- coding: utf-8 -*-
"""Напоминание о кандидатах в источники (задача OtradnoeSourcesReminder).

Читает source_candidates.json: если список кандидатов непуст — показывает
окно с перечнем. Пустой список — ничего не показывает и молча завершается.
Согласованные кандидаты удаляются из файла вручную (добавление в
sources.json — тоже вручную, по «да» пользователя).
"""
import json
import sys
from pathlib import Path

DIR = Path(__file__).parent.parent
CANDIDATES_FILE = DIR / "config" / "source_candidates.json"


def main() -> int:
    try:
        data = json.loads(CANDIDATES_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return 0
    cands = data.get("candidates", [])
    if not cands:
        return 0

    lines = ["Есть несогласованные кандидаты в источники:\n"]
    for c in cands:
        lines.append(
            f"• {c['domain']} — упоминаний {c.get('count', 1)} "
            f"(первое: {c.get('first_seen', '?')}, канал: {c.get('first_channel', '?')})"
        )
    lines.append(
        "\nПросмотреть ссылки — файл source_candidates.json.\n"
        "Согласовать — в Claude Code («добавить» / «не добавлять»)."
    )
    text = "\n".join(lines)

    # MessageBoxW: не требует tkinter и работает из pythonw без консоли
    import ctypes

    ctypes.windll.user32.MessageBoxW(
        None, text, "Кандидаты в источники — Отрадное", 0x40  # MB_ICONINFORMATION
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
