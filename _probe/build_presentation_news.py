# -*- coding: utf-8 -*-
"""Презентация дайджеста 2026-11-14: один слайд — одна новость.

Читает страницы articles_html, встраивает картинки в один HTML-файл
и пишет digest_2026-11-14_presentation.html в корне проекта.
"""
import base64
import html
import re
from pathlib import Path

BASE = Path(__file__).parent.parent
out_dir = BASE / "digest" / "2026-11-14" / "articles_html"

EXTS = (".jpg", ".jpeg", ".png", ".webp", ".svg")

slides = []
for f in sorted(out_dir.glob("*.html")):
    t = f.read_text(encoding="utf-8")
    title = re.search(r"<h1>(.*?)</h1>", t, re.S).group(1).strip()
    source = re.search(r"Источник: (.*?) &middot;", t).group(1).strip()
    published = re.search(r"Опубликовано: (.*?)</div>", t, re.S).group(1).strip()
    summary = re.search(r'<div class="summary">(.*?)</div>', t, re.S).group(1).strip()
    url = re.search(r'href="(https?://[^"]+)"[^>]*>Читать полную версию', t).group(1)
    img_tag = re.search(r'<img src="([^"]+)"', t).group(1)
    img_path = out_dir / img_tag

    img_html = ""
    kind = ""
    if img_path.exists():
        b64 = base64.b64encode(img_path.read_bytes()).decode()
        mime = "image/svg+xml" if img_path.suffix == ".svg" else "image/jpeg"
        img_html = f'<img src="data:{mime};base64,{b64}" alt="">'
        kind = 'заглушка' if img_path.suffix == '.svg' else ''
    slides.append(
        f'<section class="slide">'
        f'<div class="row">'
        f'<div class="txt"><h2>{title}</h2>'
        f'<p class="meta">{html.escape(source)} &middot; {html.escape(published)}'
        + (f' &middot; <span class="stub">{kind}</span>' if kind else '')
        + f'</p><p>{summary[:400]}…</p>'
        f'<p><a href="{url}">Источник →</a> &middot; '
        f'<a href="file:///{(out_dir / f.name).as_posix()}">Страница статьи →</a></p></div>'
        f'<div class="pic">{img_html}</div>'
        f'</div></section>'
    )

page = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>Дайджест Отрадное — 14 ноября 2026</title>
<style>
  body { font-family: 'Segoe UI', sans-serif; background:#111827; color:#e5e7eb;
         margin:0; overflow:hidden; }
  .slide { display:none; height:100vh; padding:5vh 6vw; box-sizing:border-box; }
  .slide.active { display:flex; flex-direction:column; justify-content:center; }
  .row { display:flex; gap:3vw; align-items:center; }
  .txt { flex:1; max-width:44vw; }
  .pic { flex:1; text-align:center; }
  .pic img { max-width:44vw; max-height:72vh; border-radius:8px;
             box-shadow:0 4px 24px rgba(0,0,0,.6); }
  h1 { font-size:2.6rem; color:#93c5fd; margin:0 0 1rem; }
  h2 { font-size:1.7rem; color:#93c5fd; margin:0 0 1rem; line-height:1.3; }
  p, li { font-size:1.15rem; line-height:1.5; }
  .meta { color:#fbbf24; font-size:1.05rem; }
  .stub { color:#f87171; }
  a { color:#93c5fd; text-decoration:none; }
  a:hover { text-decoration:underline; }
  .nav { position:fixed; bottom:14px; right:20px; color:#6b7280; font-size:1rem; }
  .toc-item { font-size:1.3rem; margin:.35em 0; }
</style>
</head>
<body>

<section class="slide active">
  <h1>Дайджест Отрадное — 14 ноября 2026</h1>
  <p>15 новостей &middot; картинки подобраны новой цепочкой: источник → дубли → Wikimedia Commons</p>
  <p class="toc-item">Листать: стрелки ← → , пробел или клик</p>
  <p style="color:#9ca3af">14 фото найдено, 1 заглушка (отмечена красным)</p>
</section>

__SLIDES__

<div class="nav" id="nav">1 / __TOTAL__</div>
<script>
  const s = document.querySelectorAll('.slide');
  let i = 0;
  function show(n) { i = Math.max(0, Math.min(s.length - 1, n));
    s.forEach((el, k) => el.classList.toggle('active', k === i));
    document.getElementById('nav').textContent = (i + 1) + ' / ' + s.length; }
  document.addEventListener('keydown', e => {
    if (e.key === 'ArrowRight' || e.key === ' ') show(i + 1);
    if (e.key === 'ArrowLeft') show(i - 1); });
  document.addEventListener('click', () => show(i + 1));
</script>
</body>
</html>
"""

page = page.replace("__SLIDES__", "\n".join(slides)).replace("__TOTAL__", str(len(slides) + 1))
out = BASE / "digest_2026-11-14_presentation.html"
out.write_text(page, encoding="utf-8")
print("готово:", out, "слайдов:", len(slides) + 1)
