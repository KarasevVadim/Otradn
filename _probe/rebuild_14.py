# -*- coding: utf-8 -*-
"""Пересборка картинок дайджеста 2026-11-14 по новой цепочке.

Исходные данные — готовые страницы articles_html (сырой файл за 14-е
утрачен): из них восстанавливаются заголовок, источник, текст, ссылка.
Старые картинки переносятся в images_old, новые подбираются цепочкой
make_html (источник → дубли → Commons), страницы перезаписываются.
"""
import html
import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
import make_html as m  # noqa: E402

out_dir = BASE / "digest" / "2026-11-14" / "articles_html"
images_dir = out_dir / "images"
env = m.load_env()

# 1. Восстановить новости из готовых страниц
items = []
for f in sorted(out_dir.glob("*.html")):
    t = f.read_text(encoding="utf-8")
    title = html.unescape(re.search(r"<h1>(.*?)</h1>", t, re.S).group(1).strip())
    source = html.unescape(re.search(r"Источник: (.*?) &middot;", t).group(1).strip())
    published = re.search(r"Опубликовано: (.*?)</div>", t, re.S).group(1).strip()
    summary = html.unescape(re.search(r'<div class="summary">(.*?)</div>', t, re.S).group(1).strip())
    url = re.search(r'href="(https?://[^"]+)"[^>]*>Читать полную версию', t).group(1)
    other = re.search(r"Другие источники: (.*?)</p>", t, re.S).group(1).strip()
    sources = [source]
    if other and other != "—":
        sources += [s.strip() for s in other.split(",")]
    items.append({
        "slug": f.stem, "url": url, "title": title, "source": source,
        "published": published, "summary": summary, "sources": sources,
    })
print(f"Восстановлено новостей: {len(items)}")

# 2. Отложить старые картинки
old_dir = out_dir / "images_old"
if images_dir.exists() and not old_dir.exists():
    images_dir.rename(old_dir)
    print("Старые картинки перенесены в images_old/")
images_dir.mkdir(exist_ok=True)

# 3. Новые картинки + перезапись страниц
for it in items:
    print(it["title"][:60])
    image = m.fetch_image(it, images_dir, env)
    page = m.TEMPLATE.format(
        title=html.escape(it["title"]),
        source=html.escape(it["source"]),
        published=html.escape(it["published"]),
        summary=html.escape(it["summary"]),
        image=html.escape(image or "", quote=True),
        url=html.escape(it["url"], quote=True),
        other_sources=", ".join(html.escape(s) for s in it["sources"] if s != it["source"]) or "—",
    )
    (out_dir / (it["slug"] + ".html")).write_text(page, encoding="utf-8")
    print(f"  OK  картинка: {image}")

print("\nГотово")
