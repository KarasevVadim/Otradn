# Одноразовая правка старых постов канала «Наш район ОТРАДНОЕ» (с первого
# поста 15.11.2026): полный текст источника заменяется на пересказ сути
# (LLM, как в новых постах), в конце — «Источник: <имя ресурса>».
#
# В канале встречаются три формата и лонгрид-пары «фото с заголовком +
# текст следом». Посты сопоставляются с отметками публикаций ПО ВРЕМЕНИ
# (±5 минут), формат определяется по тексту:
#   новый  — «Источник: <a href…>» (уже пересказ) — не трогаем;
#   старый — слово «Источник» ссылкой или строка «· Опубликовано:» — правим;
#   фото-половина пары — только жирный заголовок — правим (заодно чиним
#   заголовок, обрезанный старым багом на 120-м знаке).
#
# Запуск из корня проекта:
#   .venv/Scripts/python.exe _probe/edit_old_posts.py --plan   # только сверка
#   .venv/Scripts/python.exe _probe/edit_old_posts.py --apply  # правка постов

import html as htmllib
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

import requests  # noqa: E402

import post  # noqa: E402

CACHE = Path(__file__).parent / "old_paraphrases.json"
CHANNEL_WEB = "https://t.me/s/nash_otradnoe"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
PAUSE_EDIT = 1.5   # сек между правками постов (лимиты Telegram)
PAUSE_LLM = 1.0    # сек между запросами пересказа
MATCH_WINDOW = 5   # минут между отметкой публикации и временем поста

MSK = post.MSK

# Имена источников для двух ссылок, которых нет в digest_raw (первые посты)
FALLBACK_SOURCES = {
    "gazeta-otradnoe.ru": "Наше Отрадное",
    "otradnoe.mos.ru": "Управа района Отрадное (сайт)",
}


def proxies():
    return {"http": post.PROXY_URL_LOCAL, "https": post.PROXY_URL_LOCAL}


def fetch_channel_messages():
    """Все посты веб-версии канала (id ≥ первой публикации):
    {msg_id: {"text_html", "datetime"}}. Листает назад по ?before=."""
    msgs = {}
    before = None
    while True:
        url = CHANNEL_WEB + (f"?before={before}" if before else "")
        r = requests.get(url, proxies=proxies(), headers=UA, timeout=30)
        r.raise_for_status()
        new_ids = []
        for b in r.text.split("tgme_widget_message_wrap")[1:]:
            m = re.search(r'data-post="nash_otradnoe/(\d+)"', b)
            if not m or int(m.group(1)) in msgs:
                continue
            mid = int(m.group(1))
            dt = re.search(r'time datetime="([^"]+)"', b)
            text_m = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', b, re.S)
            # посты до 15.11.2026 — старые записи администратора, не новости
            if dt and dt.group(1)[:10] < "2026-11-15":
                continue
            msgs[mid] = {
                "text_html": text_m.group(1) if text_m else "",
                "datetime": dt.group(1) if dt else "",
            }
            new_ids.append(mid)
        if not new_ids:
            break
        before = min(new_ids)
        time.sleep(1)
    return msgs


def load_raw_items():
    """Все записи сырых сборов digest_raw по URL."""
    items = {}
    for f in sorted(BASE.glob("digest_raw/2026-11-*.json")):
        for it in json.loads(f.read_text(encoding="utf-8")):
            items[it["url"]] = it
    return items


def match_by_time(msgs, pub_times, raw_items):
    """Сопоставляет отметки публикаций с постами: сначала по ссылке в тексте
    поста, затем по времени (±40 мин) с проверкой заголовка.

    Возвращает {url: [msg_id, …]} (у лонгридов две половины) и список
    URLs без постов. Время поста на веб-странице — UTC, отметка — МСК.
    """
    pub_dt = {u: datetime.fromisoformat(t) for u, t in pub_times.items()}
    matched = {}
    used = set()

    def assign(url, mid):
        matched.setdefault(url, []).append(mid)
        used.add(mid)

    # 1) точное совпадение: ссылка на источник внутри текста поста
    for url in pub_times:
        for mid, m in msgs.items():
            if url in m["text_html"]:
                assign(url, mid)

    # 2) по времени + заголовку (для пар и постов без ссылки внутри)
    for url in pub_times:
        if url in matched:
            continue
        it = raw_items.get(url) or {}
        key = re.sub(r"\s+", " ", it.get("title", "")).strip().lower()[:40]
        t = pub_dt[url]
        cands = []
        for mid, m in msgs.items():
            if mid in used or not m["datetime"]:
                continue
            mt = datetime.fromisoformat(m["datetime"]).astimezone(MSK)
            if abs((mt - t).total_seconds()) > 40 * 60:
                continue
            plain = strip_tags(m["text_html"]).lower()
            if key and key in plain:
                cands.append((abs((mt - t).total_seconds()), mid))
        if cands:
            cands.sort()
            assign(url, cands[0][1])

    unmatched = [u for u in pub_times if u not in matched]
    return matched, unmatched


def full_title(it: dict, fallback: str) -> str:
    """Полный заголовок: если в архиве он обрезан старым багом (ровно 120
    знаков) — достаёт настоящий (og:title сайта или первая строка поста)."""
    t = (it.get("title") or fallback or "").strip()
    if len(t) != 120:
        return t
    url = it.get("url", "")
    s = (it.get("summary") or "").strip()
    if url.startswith("https://t.me/") and s.startswith(t[:60]):
        first = s.split("\n", 1)[0].strip()
        if len(first) > len(t):
            return first
    try:
        r = requests.get(url, headers=UA, timeout=30)
        soup_m = re.search(r'property="og:title" content="([^"]+)"', r.text)
        if soup_m:
            return htmllib.unescape(soup_m.group(1)).strip()
    except Exception:
        pass
    return t


def strip_tags(fragment: str) -> str:
    """Текст HTML-фрагмента без тегов и emoji-обёрток Telegram."""
    txt = re.sub(r"<i class=\"emoji\".*?</i>", "", fragment, flags=re.S)
    txt = re.sub(r"<[^>]+>", "", txt)
    return htmllib.unescape(re.sub(r"\s+", " ", txt)).strip()


def build_item(url: str, raw_items: dict, title_hint: str, body_hint: str) -> dict:
    """Собирает словарь записи для format_caption/prepare_paraphrase.
    title_hint — жирный текст старого поста, body_hint — текст старого
    поста (источник описания, если записи нет в архиве)."""
    it = dict(raw_items.get(url) or {})
    it["url"] = url
    if not it.get("source"):
        dom = re.sub(r"^www\.", "", url.split("/", 3)[2] if "://" in url else "")
        it["source"] = FALLBACK_SOURCES.get(dom, dom)
    it["title"] = full_title(it, title_hint)
    if not (it.get("summary") or "").strip():
        # записи нет в архиве: тело старого поста без строки «Источник: …»
        body = body_hint.split("Источник:", 1)[0]
        it["summary"] = strip_tags(body)
    return it


def paraphrase(it: dict, env: dict, cache: dict) -> bool:
    """Пересказ сути с кэшем в _probe/old_paraphrases.json."""
    key = it["url"]
    if key in cache:
        it["summary_short"] = cache[key]
        return True
    ok = post.prepare_paraphrase(it, env)
    if ok:
        cache[key] = it["summary_short"]
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        time.sleep(PAUSE_LLM)
    return ok


def is_new_format(text_html: str) -> bool:
    """Пост уже в новом формате: «Источник: имя» ссылкой, тело — короткий
    пересказ (у старых форматов тело длинное и/или есть «· Опубликовано:»)."""
    if "Источник: <a href" not in text_html:
        return False
    if "· Опубликовано:" in text_html:
        return False
    return len(strip_tags(text_html)) < 900


def edit_post(env, msg_id: int, text: str) -> str:
    """Правит пост: текстовые — editMessageText, с фото — editMessageCaption.

    Без сессии и с Connection: close: через прокси Psiphon повторное
    использование соединения падает с RecursionError в urllib3 (см. post.py).
    """
    common = {"chat_id": env["CHANNEL"], "parse_mode": "HTML",
              "disable_web_page_preview": True}
    headers = {"Connection": "close"}
    r = requests.post(
        f"https://api.telegram.org/bot{env['BOT_TOKEN']}/editMessageText",
        data={**common, "message_id": msg_id, "text": text},
        headers=headers, proxies=proxies(), timeout=60,
    ).json()
    if r.get("ok"):
        return "ok"
    if "no text in the message" in (r.get("description") or ""):
        r = requests.post(
            f"https://api.telegram.org/bot{env['BOT_TOKEN']}/editMessageCaption",
            data={**common, "message_id": msg_id, "caption": text},
            headers=headers, proxies=proxies(), timeout=60,
        ).json()
        if r.get("ok"):
            return "ok (caption)"
    return f"ОШИБКА: {r.get('description', r)}"


def main():
    plan_only = "--plan" in sys.argv
    apply_mode = "--apply" in sys.argv
    if not plan_only and not apply_mode:
        print("укажите --plan или --apply")
        return 1

    env = post.load_env()
    msgs = fetch_channel_messages()
    raw_items = load_raw_items()
    pub_times = json.loads((BASE / "_state" / "published.json").read_text(encoding="utf-8"))
    matched, unmatched = match_by_time(msgs, pub_times, raw_items)
    print(f"новостных постов в канале: {len(msgs)}; "
          f"публикаций сопоставлено: {len(matched)}/{len(pub_times)}; "
          f"без поста в канале: {len(unmatched)}")
    for u in unmatched:
        print(f"  НЕ НАЙДЕНО: {u[:90]}")

    if plan_only:
        for mid in sorted(m for ids in matched.values() for m in ids):
            m = msgs[mid]
            fmt = "новый" if is_new_format(m["text_html"]) else (
                "фото" if "Источник" not in m["text_html"] else "старый")
            print(f"  {mid} [{fmt}] {m['datetime'][11:16]} «{strip_tags(m['text_html'])[:55]}»")
        return 0

    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    done, skipped, failed, no_llm = 0, 0, [], []

    for url, ids in sorted(matched.items(), key=lambda kv: pub_times[kv[0]]):
        halves = [msgs[i] for i in sorted(ids)]
        title_hint = ""
        for h in halves:
            b = re.search(r"<b>(.*?)</b>", h["text_html"], re.S)
            if b:
                title_hint = strip_tags(b.group(1))
                break
        body_hint = next((h["text_html"] for h in halves
                          if "Источник" in h["text_html"]), "")
        it = build_item(url, raw_items, title_hint, body_hint)
        if not it.get("title"):
            failed.append((str(ids), url, "нет заголовка"))
            continue
        have = paraphrase(it, env, cache)
        if not have:
            no_llm.append(url)
        # одна половина — пост целиком; две — фото (заголовок) + текст
        if len(halves) == 1 and is_new_format(halves[0]["text_html"]):
            skipped += 1
            continue
        texts = []
        if len(halves) == 2:
            photo = [h for h in halves if "Источник" not in h["text_html"]]
            txt = [h for h in halves if "Источник" in h["text_html"]]
            if photo and not is_new_format(photo[0]["text_html"]):
                texts.append((ids[list(map(msgs.get, ids)).index(photo[0])],
                              f"<b>{post._esc(it['title'])}</b>"))
            if txt and not is_new_format(txt[0]["text_html"]):
                texts.append((ids[list(map(msgs.get, ids)).index(txt[0])],
                              post.format_caption(it, include_title=False)))
            elif not txt:
                texts.append((ids[0], post.format_caption(it)))
        else:
            texts.append((ids[0], post.format_caption(it)))
        for mid, text in texts:
            try:
                res = edit_post(env, mid, text)
            except Exception as exc:
                # сетевой сбой (например, RecursionError через прокси) —
                # не прерываем: пост останется старым, повторный запуск
                # скрипта попробует снова (пересказ уже в кэше)
                res = f"ОШИБКА: {type(exc).__name__}"
            if res.startswith("ok"):
                done += 1
                print(f"  {mid}: правлено ({url.split('//', 1)[1][:50]})"
                      f"{' без пересказа' if not have else ''}")
            else:
                failed.append((mid, url, res))
                print(f"  {mid}: {res}")
            time.sleep(PAUSE_EDIT)

    print(f"\nитог: правлено {done}, уже в новом формате {skipped}, "
          f"без пересказа (LLM) {len(no_llm)}, ошибок {len(failed)}")
    for mid, url, why in failed:
        print(f"  ОШИБКА {mid}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
