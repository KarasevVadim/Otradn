# -*- coding: utf-8 -*-
"""Генератор плоских иллюстраций для погодных постов.

Рисует 7 картинок 1280x720 (сглаживание через отрисовку 2x и усадку)
в weather_images/<категория>.jpg. Стиль единый: градиентное небо,
плоские облака, минимальный набор форм. Свои рисунки — лицензионных
и географических сюрпризов нет.

Запуск:
    .venv/Scripts/python _probe/make_weather_art.py
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).parent.parent / "weather_images"
OUT.mkdir(exist_ok=True)

W, H = 2560, 1440  # рисуем 2x, усаживаем до 1280x720


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def sky(draw, top, bottom):
    """Вертикальный градиент неба."""
    for y in range(H):
        draw.line([(0, y), (W, y)], fill=lerp(top, bottom, y / H))


def cloud(draw, cx, cy, s, color):
    """Плоское облако: круги + прямоугольное основание."""
    bumps = [(-0.85, 0.10, 0.42), (-0.40, -0.25, 0.55),
             (0.10, -0.35, 0.62), (0.60, -0.12, 0.50), (1.00, 0.14, 0.38)]
    for dx, dy, r in bumps:
        draw.ellipse([cx + dx * s - r * s, cy + dy * s - r * s,
                      cx + dx * s + r * s, cy + dy * s + r * s], fill=color)
    draw.rectangle([cx - 1.05 * s, cy - 0.05 * s, cx + 1.05 * s, cy + 0.45 * s],
                   fill=color)


def sun(draw, cx, cy, r, core="#ffd94d", glow="#ffe98a"):
    """Солнце: нимб-свечение и диск."""
    draw.ellipse([cx - r * 1.35, cy - r * 1.35, cx + r * 1.35, cy + r * 1.35],
                 fill=glow)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=core)


def raindrops(draw, x0, y0, n, color="#dfe9f5"):
    """Струйки дождя под облаком (лёгкий наклон)."""
    for i in range(n):
        x = x0 + (i % 7) * 110 + (i // 7) * 55
        y = y0 + (i // 7) * 90
        draw.line([(x, y), (x - 26, y + 64)], fill=color, width=9)


def snowflakes(draw, x0, y0, n, color="#ffffff"):
    """Снежинки: точки и маленькие крестики."""
    for i in range(n):
        x = x0 + ((i * 137) % 1560)
        y = y0 + ((i * 233) % 560)
        r = 7 + (i % 3) * 3
        draw.ellipse([x - r, y - r, x + r, y + r], fill=color)
        if i % 3 == 0:
            draw.line([(x - r * 2, y), (x + r * 2, y)], fill=color, width=5)
            draw.line([(x, y - r * 2), (x, y + r * 2)], fill=color, width=5)


def save(img, name):
    """Усадка 2x → 1x (сглаживание) и сохранение jpg."""
    small = img.resize((W // 2, H // 2), Image.LANCZOS)
    small.save(OUT / name, quality=88)
    print(name, "готово")


def main() -> int:
    # --- ясно -------------------------------------------------------------
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    sky(d, (109, 179, 242), (191, 224, 255))
    sun(d, 1720, 480, 220)
    save(img, "sun.jpg")

    # --- переменная облачность --------------------------------------------
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    sky(d, (122, 184, 245), (214, 236, 255))
    sun(d, 1620, 430, 200)
    cloud(d, 1280, 900, 420, "#ffffff")
    cloud(d, 620, 1050, 300, "#f2f7fd")
    save(img, "partly.jpg")

    # --- пасмурно ----------------------------------------------------------
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    sky(d, (138, 148, 163), (196, 204, 214))
    cloud(d, 560, 560, 380, "#eef1f5")
    cloud(d, 1750, 760, 470, "#d9dde3")
    cloud(d, 1080, 1020, 420, "#c6ccd6")
    save(img, "overcast.jpg")

    # --- туман -------------------------------------------------------------
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    sky(d, (159, 176, 189), (221, 229, 234))
    cloud(d, 800, 520, 340, "#e8eef2")
    cloud(d, 1850, 660, 400, "#dfe7ec")
    # полосы тумана: полупрозрачные белые ленты на растянутой копии
    fog = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fog)
    for y, h, a in ((980, 120, 150), (1150, 90, 110), (1290, 70, 80)):
        fd.rounded_rectangle([100, y, W - 100, y + h], radius=h // 2,
                             fill=(255, 255, 255, a))
    fog = fog.filter(ImageFilter.GaussianBlur(30))
    img = Image.alpha_composite(img.convert("RGBA"), fog).convert("RGB")
    d = ImageDraw.Draw(img)
    save(img, "fog.jpg")

    # --- дождь -------------------------------------------------------------
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    sky(d, (85, 98, 122), (147, 161, 184))
    cloud(d, 1280, 520, 430, "#c8cfd9")
    raindrops(d, 760, 800, 21)
    save(img, "rain.jpg")

    # --- снег --------------------------------------------------------------
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    sky(d, (168, 190, 212), (232, 241, 248))
    cloud(d, 1280, 480, 400, "#f7f9fb")
    snowflakes(d, 300, 760, 30)
    save(img, "snow.jpg")

    # --- гроза -------------------------------------------------------------
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    sky(d, (58, 66, 84), (106, 117, 144))
    cloud(d, 1280, 480, 420, "#4d5666")
    # молния: зигзаг-полигон
    pts = [(1330, 760), (1200, 980), (1330, 950), (1150, 1240),
           (1240, 990), (1130, 1010), (1330, 760)]
    d.polygon(pts, fill="#ffd94d")
    save(img, "thunder.jpg")

    return 0


if __name__ == "__main__":
    sys.exit(main())
