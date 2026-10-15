"""
Рисует иконки DGX Chat: значок приложения, заставку, значок уведомления.
Цвета — из тёмной темы ai-balances. Запуск:  python tools/make_icons.py
Результат: resources/icons/*.png и DgxChat.ico
"""
import math
import os
from PIL import Image, ImageChops, ImageDraw, ImageFilter

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'resources', 'icons')
os.makedirs(OUT, exist_ok=True)

BG_TOP = (18, 44, 38)        # светлее у верхнего-левого угла
BG_BOTTOM = (7, 16, 14)      # #07100E
ACCENT = (70, 207, 184)      # #46CFB8
ACCENT2 = (143, 232, 216)    # #8FE8D8
INK = (7, 16, 14)

S = 2048  # рабочий размер (потом уменьшаем — это даёт гладкие края)


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def diagonal_gradient(size, c1, c2):
    """Диагональный градиент c1 (верх-лево) -> c2 (низ-право)."""
    w, h = size
    small = Image.new('RGB', (256, 256))
    px = small.load()
    for y in range(256):
        for x in range(256):
            px[x, y] = lerp(c1, c2, (x + y) / 510)
    return small.resize((w, h), Image.BICUBIC)


def star_points(cx, cy, r, p=3.1, n=480):
    """Четырёхлучевая искра: астроида с мягкой вогнутостью."""
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        c, s = math.cos(t), math.sin(t)
        x = math.copysign(abs(c) ** p, c)
        y = math.copysign(abs(s) ** p, s)
        pts.append((cx + r * x, cy + r * y))
    return pts


def bubble_mask(scale=1.0, offset=(0, 0)):
    """Маска речевого пузыря с хвостиком слева снизу (в рабочих координатах S x S)."""
    k = S / 1024
    m = Image.new('L', (S, S), 0)
    d = ImageDraw.Draw(m)
    ox, oy = offset
    # пузырь
    x0, y0, x1, y1 = 190, 230, 834, 690
    cx, cy = 512, 512
    def tr(x, y):
        return ((cx + (x - cx) * scale + ox) * k, (cy + (y - cy) * scale + oy) * k)
    (ax, ay), (bx, by) = tr(x0, y0), tr(x1, y1)
    d.rounded_rectangle([ax, ay, bx, by], radius=150 * k * scale, fill=255)
    # хвостик
    tail = [tr(250, 600), tr(250, 830), tr(480, 670)]
    d.polygon(tail, fill=255)
    return m


def star_mask(cx, cy, r):
    k = S / 1024
    m = Image.new('L', (S, S), 0)
    ImageDraw.Draw(m).polygon([(x * k, y * k) for x, y in star_points(cx, cy, r)], fill=255)
    return m


def logo_layer():
    """Пузырь с искрой на прозрачном фоне (RGBA, S x S)."""
    layer = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    grad = diagonal_gradient((S, S), ACCENT2, ACCENT).convert('RGBA')
    layer.paste(grad, (0, 0), bubble_mask())
    # искра внутри пузыря — «вырезана» цветом фона
    star = Image.new('RGBA', (S, S), INK + (255,))
    layer.paste(star, (0, 0), star_mask(512, 430, 190))
    # малая искра вверху справа
    small = Image.new('RGBA', (S, S), ACCENT2 + (255,))
    layer.paste(small, (0, 0), star_mask(842, 214, 92))
    return layer


def fit(layer, zoom=1.14, dx=-52, dy=34):
    """Увеличивает логотип и центрирует его по видимой массе (dx, dy — в единицах 1024)."""
    k = S / 1024
    z = int(S * zoom)
    scaled = layer.resize((z, z), Image.LANCZOS)
    out = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    out.alpha_composite(scaled, ((S - z) // 2 + int(dx * k * zoom), (S - z) // 2 + int(dy * k * zoom)))
    return out


def background(size_wh):
    w, h = size_wh
    bg = diagonal_gradient((w, h), BG_TOP, BG_BOTTOM).convert('RGBA')
    return bg


def glow(layer, radius=60, strength=0.55):
    """Мягкое свечение вокруг логотипа."""
    a = layer.split()[3].filter(ImageFilter.GaussianBlur(radius))
    a = a.point(lambda v: int(v * strength))
    g = Image.new('RGBA', layer.size, ACCENT + (0,))
    g.putalpha(a)
    return g


def make_launcher(px):
    bg = background((S, S))
    lg = fit(logo_layer())
    comp = Image.alpha_composite(bg, glow(lg))
    comp = Image.alpha_composite(comp, lg)
    return comp.resize((px, px), Image.LANCZOS)


def make_splash(w, h):
    base = Image.new('RGBA', (w, h), BG_BOTTOM + (255,))
    lg = fit(logo_layer(), zoom=1.0, dx=-52, dy=34)
    comp = Image.alpha_composite(Image.new('RGBA', (S, S), (0, 0, 0, 0)), glow(lg, 80, 0.5))
    comp = Image.alpha_composite(comp, lg)
    side = int(h * 0.62)
    comp = comp.resize((side, side), Image.LANCZOS)
    base.alpha_composite(comp, ((w - side) // 2, (h - side) // 2))
    return base


def make_notification(px):
    """Одноцветный значок для строки состояния: белый пузырь, искра прозрачная."""
    mask = bubble_mask(scale=1.25, offset=(0, -40))
    k = S / 1024
    hole = Image.new('L', (S, S), 0)
    ImageDraw.Draw(hole).polygon(
        [(x * k, y * k) for x, y in star_points(512, 418, 225)], fill=255)
    mask = ImageChops.subtract(mask, hole)
    img = Image.new('RGBA', (S, S), (255, 255, 255, 0))
    img.putalpha(mask)
    # кадрируем по содержимому с небольшим полем и приводим к квадрату
    box = img.getbbox()
    img = img.crop(box)
    side = max(img.size)
    sq = Image.new('RGBA', (side, side), (255, 255, 255, 0))
    sq.alpha_composite(img, ((side - img.width) // 2, (side - img.height) // 2))
    pad = int(side * 0.08)
    out = Image.new('RGBA', (side + 2 * pad, side + 2 * pad), (255, 255, 255, 0))
    out.alpha_composite(sq, (pad, pad))
    return out.resize((px, px), Image.LANCZOS)


for px in (36, 48, 72, 96, 144, 192):
    make_launcher(px).save(os.path.join(OUT, f'ic_launcher_{px}.png'))
make_launcher(512).save(os.path.join(OUT, 'playstore_512.png'))

for w, h in ((426, 320), (470, 320), (640, 480), (960, 720)):
    make_splash(w, h).save(os.path.join(OUT, f'splash_{w}x{h}.png'))

for px in (24, 36, 48, 72, 96):
    make_notification(px).save(os.path.join(OUT, f'notification_{px}.png'))

ico = make_launcher(256)
ico.save(os.path.join(OUT, 'DgxChat.ico'), sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])

# превью для глаз
preview = Image.new('RGBA', (1000, 360), (30, 30, 30, 255))
x = 20
for px in (192, 144, 96, 72, 48):
    im = Image.open(os.path.join(OUT, f'ic_launcher_{px}.png'))
    preview.alpha_composite(im, (x, 20))
    x += px + 20
x = 20
for px in (96, 72, 48, 36, 24):
    im = Image.open(os.path.join(OUT, f'notification_{px}.png'))
    preview.alpha_composite(im, (x, 240))
    x += px + 30
preview.save(os.path.join(OUT, '_preview.png'))
print('готово:', sorted(os.listdir(OUT)))
