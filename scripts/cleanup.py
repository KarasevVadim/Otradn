# -*- coding: utf-8 -*-
"""
Очистка старых материалов дайджеста.

Удаляет БЕЗВОЗВРАТНО (мимо корзины) всё, что старше 7 дней:
  - digest_raw/<дата>.json  — сырые подборки;
  - digest/<дата>/          — папки дневных дайджестов целиком
    (articles_html, картинки, digest.md, sources.md).

Возраст определяется по дате ГГГГ-ММ-ДД в имени файла/папки.
Хранится ровно 7 дней: удаляется всё с датой <= (сегодня - 7).

Запускается из run_collect.bat после сбора, но фактически
выполняется не чаще одного раза в сутки (метка в _state/last_cleanup.json).

Запуск:
    .venv/Scripts/python cleanup.py
"""

import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
RAW_DIR = BASE_DIR / "digest_raw"
DIGEST_DIR = BASE_DIR / "digest"
LOG_FILE = BASE_DIR / "logs" / "cleanup.log"
STATE_FILE = BASE_DIR / "_state" / "last_cleanup.json"

# Часовой пояс Москвы (UTC+3)
MSK = timezone(timedelta(hours=3))

# Хранить ровно 7 дней: удалять даты <= сегодня - 7
KEEP_DAYS = 7

# Имя файла/папки должно быть ровно датой ГГГГ-ММ-ДД — всё остальное не трогаем
DATE_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Черновые картинки для согласования: живут не больше суток после создания
TMP_DIR = BASE_DIR / "tmp"
TMP_KEEP_HOURS = 24


def log(message: str) -> None:
    """Дописывает строку в лог с меткой времени."""
    LOG_FILE.parent.mkdir(exist_ok=True)
    stamp = datetime.now(MSK).strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {message}\n")


def already_done_today() -> bool:
    """Проверяет метку последней очистки."""
    if not STATE_FILE.exists():
        return False
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data.get("last_run") == datetime.now(MSK).strftime("%Y-%m-%d")
    except (json.JSONDecodeError, OSError):
        return False


def mark_done() -> None:
    """Сохраняет метку последней очистки."""
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(
        json.dumps({"last_run": datetime.now(MSK).strftime("%Y-%m-%d")}, ensure_ascii=False),
        encoding="utf-8",
    )


def cleanup() -> list[str]:
    """Удаляет старые файлы и папки; возвращает список удалённых путей."""
    cutoff = datetime.now(MSK).date() - timedelta(days=KEEP_DAYS)
    removed = []

    for path in sorted(RAW_DIR.glob("*")) + sorted(DIGEST_DIR.glob("*")):
        # У файла дата в имени без расширения («2026-11-01.json»), у папки — в самом имени
        date_name = path.stem if path.is_file() else path.name
        if not DATE_NAME_RE.match(date_name):
            continue
        try:
            file_date = datetime.strptime(date_name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if file_date > cutoff:
            continue
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(str(path.relative_to(BASE_DIR)))

    return removed


def cleanup_tmp() -> list[str]:
    """Удаляет из tmp/ черновики старше TMP_KEEP_HOURS часов (по mtime).

    Черновые картинки для согласования устаревают за сутки: либо ушли
    в пост, либо владелец по ним отказался. Возвращает список удалённых.
    """
    if not TMP_DIR.exists():
        return []
    cutoff = datetime.now(MSK) - timedelta(hours=TMP_KEEP_HOURS)
    removed = []
    for path in sorted(TMP_DIR.glob("*")):
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, MSK)
        except OSError:
            continue
        if mtime > cutoff:
            continue
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        removed.append(str(path.relative_to(BASE_DIR)))
    return removed


if __name__ == "__main__":
    if already_done_today():
        log("Очистка сегодня уже выполнялась — пропуск.")
    else:
        removed = cleanup()
        if removed:
            log(f"Удалено ({len(removed)}): " + ", ".join(removed))
        else:
            log("Старых материалов нет — удалять нечего.")
        removed_tmp = cleanup_tmp()
        if removed_tmp:
            log(f"Черновики tmp/ старше {TMP_KEEP_HOURS} ч удалены ({len(removed_tmp)}): "
                + ", ".join(removed_tmp))
        mark_done()
