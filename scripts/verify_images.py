# -*- coding: utf-8 -*-
"""Контроль качества картинок дайджеста (запускается ПОСЛЕ make_html.py).

Для каждой статьи digest/<дата>/articles_html:
  1) VLM-модель (glm-4.6v через LLM_BASE_URL) сравнивает картинку с
     заголовком и текстом новости: соответствует ли, нет ли чужих
     признаков (иностранная страна, другие люди/место и т.п.).
  2) Несоответствие → картинка «банируется» (URL/файл из <slug>.json),
     файл удаляется, подбор повторяется цепочкой make_html без неё,
     новая картинка снова проверяется (до MAX_RETRIES раз).
  3) SVG-заглушка → повторный подбор с вариантами запросов
     (build_search_query_variants), каждая найденная картинка проверяется.
Страницы перезаписываются с новыми картинками. В конце — отчёт.

Запуск:
    python verify_images.py                # самая свежая дата в digest/
    python verify_images.py --date 2026-11-14
"""
import argparse
import base64
import html
import json
import re
import sys
import time
from pathlib import Path

import requests

BASE = Path(__file__).parent.parent  # корень проекта (скрипты живут в scripts/)
sys.path.insert(0, str(BASE))
import make_html as m  # noqa: E402

CHECK_MODEL = "glm-4.6v"
CHECK_TIMEOUT = 120
MAX_RETRIES = 2          # сколько раз пытаться заменить несоответствующую
VLM_RETRY_WAIT = 60      # ожидание при 429


def vlm_check(env: dict, title: str, summary: str, img_path: Path,
              meta: dict | None = None) -> dict:
    """Проверка соответствия картинки новости.

    Для карт (meta kind=map) — свой набор критериев (маркер, подпись
    места). Для фотографий действует строгое правило: частичное
    совпадение темы считается НЕсоответствием.
    Возвращает {"match": True/False, "reason": ...} или
    {"match": None, ...} при технической ошибке проверки — такое
    «неизвестно» НЕ бракует картинку.
    """
    if img_path.suffix.lower() == ".svg":
        return {"match": False, "reason": "заглушка без фото"}
    data = base64.b64encode(img_path.read_bytes()).decode()
    if meta and meta.get("kind") == "map":
        prompt = (
            f"Новость: {title}\nОписание: {summary[:300]}\n\n"
            "Перед тобой фрагмент карты OpenStreetMap с красным маркером "
            "и подписью места.\n"
            "Проверь: 1) подпись на карте соответствует месту из новости "
            "(та же улица/район/дорога); 2) маркер стоит и карта читаемая "
            "(видны улицы и подписи).\n"
            'Ответь ТОЛЬКО JSON одной строкой, без пояснений: '
            '{"match": true/false, "reason": "кратко по-русски"}'
        )
    else:
        prompt = (
            f"Новость: {title}\nОписание: {summary[:300]}\n\n"
            "Это локальная новость района Отрадное в Москве, Россия.\n"
            "Посмотри на изображение и реши, годится ли оно как иллюстрация "
            "к этой новости. Проверь: 1) тема соответствует тексту; "
            "2) нет ли признаков чужой страны (иностранные машины, вывески "
            "латиницей, иная архитектура, форма другого государства); "
            "3) нет ли явных артефактов ИИ-генерации.\n"
            "Правило строгости: ЧАСТИЧНОЕ совпадение темы — например, "
            "просто дорога или подземный переход к новости о ДТП, логотип "
            "или случайное фото к новости о пропаже телефона — считай "
            "НЕсоответствием. Лучше забраковать, чем пропустить чужое фото.\n"
            'Ответь ТОЛЬКО JSON одной строкой, без пояснений: '
            '{"match": true/false, "reason": "кратко по-русски"}'
        )
    payload = {
        "model": CHECK_MODEL,
        "max_tokens": 1500,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image",
                 "source": {"type": "base64", "media_type": "image/jpeg",
                            "data": data}},
                {"type": "text", "text": prompt},
            ],
        }],
    }
    url = env.get("LLM_BASE_URL", "").rstrip("/") + "/v1/messages"
    for attempt in range(3):
        headers = {
            # ключ берётся на каждой попытке: после переключения нужен новый
            "x-api-key": m.llm_key(env),
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        try:
            r = requests.post(url, headers=headers, json=payload,
                              timeout=CHECK_TIMEOUT)
            if r.status_code == 200:
                blocks = r.json().get("content", [])
                text = " ".join(b.get("text", "") for b in blocks
                                if b.get("type") == "text")
                mm = re.search(r"\{[^{}]*\}", text, re.S)
                if mm:
                    try:
                        d = json.loads(mm.group(0))
                        if "match" in d:
                            return {"match": bool(d["match"]),
                                    "reason": str(d.get("reason", ""))[:200]}
                    except (json.JSONDecodeError, ValueError):
                        pass
                # запасной разбор без валидного JSON: ищем true/false рядом с match
                mm = re.search(r'"?match"?\s*[:=]?\s*(true|false)', text, re.I)
                if mm:
                    return {"match": mm.group(1).lower() == "true",
                            "reason": text.strip()[:200]}
                print(f"      VLM ответила неразборчиво: {text[:80]!r}")
                return {"match": None, "reason": "нет JSON в ответе VLM"}
            # лимит ключа исчерпан → пробуем запасной, с короткой паузой
            if m.llm_rotate_key(env, r.status_code, r.text):
                time.sleep(5)
                continue
            wait = VLM_RETRY_WAIT
            mm = re.search(r"[Rr]etry after (\d+)", r.text)
            if mm:
                wait = int(mm.group(1)) + 3
            print(f"      VLM ответила {r.status_code}, жду {wait} с…")
            time.sleep(wait)
        except Exception as e:
            print(f"      ошибка VLM ({e.__class__.__name__}: {e})")
            time.sleep(5)
    return {"match": None, "reason": "VLM недоступна"}


def parse_page(page_path: Path) -> dict:
    """Извлечь из готовой страницы статью и путь картинки."""
    t = page_path.read_text(encoding="utf-8")
    title = html.unescape(re.search(r"<h1>(.*?)</h1>", t, re.S).group(1).strip())
    source = html.unescape(re.search(r"Источник: (.*?) &middot;", t).group(1).strip())
    published = re.search(r"Опубликовано: (.*?)</div>", t, re.S).group(1).strip()
    summary = html.unescape(
        re.search(r'<div class="summary">(.*?)</div>', t, re.S).group(1).strip())
    url = re.search(r'href="(https?://[^"]+)"[^>]*>Читать полную версию', t).group(1)
    image = re.search(r'<img src="([^"]+)"', t).group(1)
    return {"slug": page_path.stem, "url": url, "title": title,
            "source": source, "published": published, "summary": summary,
            "image": image}


def rewrite_page(page_path: Path, item: dict, image: str) -> None:
    """Перезаписать страницу с новой картинкой."""
    page = m.TEMPLATE.format(
        title=html.escape(item["title"]),
        source=html.escape(item["source"]),
        published=html.escape(item["published"]),
        summary=html.escape(item["summary"]),
        image=html.escape(image or "", quote=True),
        url=html.escape(item["url"], quote=True),
        other_sources="—",
    )
    page_path.write_text(page, encoding="utf-8")


def refetch_banned(item: dict, images_dir: Path, env: dict,
                   banned_urls: set[str], banned_files: set[str]) -> str:
    """Подобрать новую картинку без забракованных URL/файлов."""
    slug = item["slug"]
    for old in images_dir.glob(slug + ".*"):
        if old.suffix.lower() != ".json":
            old.unlink()
    result = m.fetch_image(item, images_dir, env,
                           banned_urls=banned_urls, banned_files=banned_files)
    # если снова пришла заглушка — пробуем варианты запросов на Commons
    if result and result.endswith(".svg"):
        variants = m.build_search_query_variants(
            env, item["title"], item.get("summary", ""))
        variants[0] = ""  # первый совпадает с уже опробованным
        for q in variants:
            if not q:
                continue
            print(f"    вариант запроса: «{q}»")
            got = m.commons_topic_image(
                q, images_dir / slug, banned_files=banned_files)
            if got:
                result = got
                break
    return result


def ban_current(images_dir: Path, slug: str) -> tuple[set[str], set[str]]:
    """Забраковать текущую картинку: её URL и/или файл Commons.

    Для карт (kind=map) бракуется поисковый запрос места — он попадает
    в banned_urls и карта по нему больше не строится.
    """
    meta_file = images_dir / (slug + ".json")
    banned_urls, banned_files = set(), set()
    if meta_file.exists():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        if meta.get("url"):
            banned_urls.add(meta["url"])
        if meta.get("file"):
            banned_files.add(meta["file"])
        if meta.get("kind") == "map" and meta.get("query"):
            banned_urls.add(meta["query"])
    return banned_urls, banned_files


def load_meta(images_dir: Path, slug: str) -> dict | None:
    """Прочитать паспорт картинки (images/<slug>.json), если он есть."""
    meta_file = images_dir / (slug + ".json")
    if meta_file.exists():
        try:
            return json.loads(meta_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValueError):
            return None
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Контроль качества картинок дайджеста")
    ap.add_argument("--date", type=str, default=None,
                    help="дата дайджеста ГГГГ-ММ-ДД (по умолчанию самая свежая)")
    args = ap.parse_args()

    # консоль Windows часто в cp1251: не падать на «→» и прочих символах
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    digest_dir = BASE / "digest"
    if args.date:
        out_dir = digest_dir / args.date / "articles_html"
    else:
        dates = sorted(p.name for p in digest_dir.iterdir() if p.is_dir())
        if not dates:
            print("В digest/ нет папок")
            return 1
        out_dir = digest_dir / dates[-1] / "articles_html"
    images_dir = out_dir / "images"
    pages = sorted(out_dir.glob("*.html"))
    if not pages:
        print(f"Нет страниц в {out_dir}")
        return 1
    print(f"Контроль картинок: {out_dir} ({len(pages)} статей)\n")

    env = m.load_env()
    if not m.llm_keys(env)[0]:
        print("Ключ LLM_API_KEY не задан — контроль невозможен")
        return 1

    report = []
    for page_path in pages:
        item = parse_page(page_path)
        img_path = out_dir / item["image"]
        status = "ok"
        reason = ""

        # Уже заглушка или файл картинки отсутствует на диске (например,
        # после сбоя прошлой проверки) → заменить без проверки VLM
        is_stub = img_path.suffix.lower() == ".svg"
        if is_stub or not img_path.exists():
            print(f"{item['title'][:55]} — "
                  + ("заглушка" if is_stub else "файл картинки отсутствует")
                  + ", ищу замену…")
            banned_urls, banned_files = ban_current(images_dir, item["slug"])
            new = refetch_banned(item, images_dir, env, banned_urls, banned_files)
            if new and not new.endswith(".svg"):
                v = vlm_check(env, item["title"], item["summary"], out_dir / new,
                              load_meta(images_dir, item["slug"]))
                if v["match"]:
                    status = "replaced"
                    item["image"] = new
                    rewrite_page(page_path, item, new)
                    reason = ("была заглушка" if is_stub
                              else "файл картинки отсутствовал")
                else:
                    reason = f"замена не прошла проверку: {v['reason']}"
            else:
                reason = "замены не нашлось"
            report.append((status, item["title"][:50], reason))
            continue

        # Обычная картинка → проверка VLM (у карт — свои критерии)
        v = vlm_check(env, item["title"], item["summary"], img_path,
                      load_meta(images_dir, item["slug"]))
        if v["match"] is None:
            # технический сбой проверки: картинку не бракуем
            print(f"{item['title'][:55]} — не проверена ({v['reason']})")
            report.append(("ok", item["title"][:50], "не проверена: " + v["reason"]))
            continue
        if v["match"]:
            print(f"{item['title'][:55]} — ok")
            report.append(("ok", item["title"][:50], ""))
            continue

        print(f"{item['title'][:55]} — НЕ СООТВЕТСТВУЕТ ({v['reason']}), заменяю…")
        done = False
        for attempt in range(MAX_RETRIES):
            banned_urls, banned_files = ban_current(images_dir, item["slug"])
            new = refetch_banned(item, images_dir, env, banned_urls, banned_files)
            if not new or new.endswith(".svg"):
                reason = "замены не нашлось"
                break
            v2 = vlm_check(env, item["title"], item["summary"], out_dir / new,
                           load_meta(images_dir, item["slug"]))
            if v2["match"] is None:
                # проверка сломалась — оставляем новую картинку без вердикта
                item["image"] = new
                rewrite_page(page_path, item, new)
                status = "replaced"
                reason = f"было: {v['reason']}; новая не проверена ({v2['reason']})"
                done = True
                break
            if v2["match"]:
                item["image"] = new
                rewrite_page(page_path, item, new)
                status = "replaced"
                reason = f"было: {v['reason']} → стало: {Path(new).name[:40]}"
                done = True
                break
            reason = v2["reason"]
            print(f"    попытка {attempt + 1}: снова не соответствует ({v2['reason']})")
        if not done and status == "ok":
            status = "mismatch"
        report.append((status, item["title"][:50], reason))

    # Итог
    print("\n===== ОТЧЁТ =====")
    for st, title, note in report:
        mark = {"ok": "[OK]", "replaced": "[ЗАМЕНА]", "mismatch": "[ПРОБЛЕМА]"}[st]
        print(f"{mark} {title}")
        if note:
            print(f"      {note}")
    bad = sum(1 for r in report if r[0] == "mismatch")
    print(f"\nВсего: {len(report)}, заменено: "
          f"{sum(1 for r in report if r[0] == 'replaced')}, проблем: {bad}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
