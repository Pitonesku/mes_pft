"""Generate the Android launcher and web icons from the branding source image.

Usage (from the repo root):  python scripts/make_app_icons.py
Source: frontend/assets/branding/app_icon_source.jpg (2048x2048, the card sits
inside a dark margin). Needs Pillow.
"""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1] / 'frontend'
SRC = ROOT / 'assets' / 'branding' / 'app_icon_source.jpg'
CARD_BOX = (240, 240, 1810, 1810)      # the rounded card inside the source
BG = (28, 19, 64)                      # #1C1340, matches the card's dark purple
RES = ROOT / 'android' / 'app' / 'src' / 'main' / 'res'
DENSITIES = {'mdpi': 1, 'hdpi': 1.5, 'xhdpi': 2, 'xxhdpi': 3, 'xxxhdpi': 4}


def rounded(img, radius_frac=0.22):
    mask = Image.new('L', img.size, 0)
    r = int(img.size[0] * radius_frac)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.size[0] - 1, img.size[1] - 1), r, fill=255)
    out = img.convert('RGBA')
    out.putalpha(mask)
    return out


def on_canvas(card, size, frac, bg=None):
    canvas = Image.new('RGBA', (size, size), bg + (255,) if bg else (0, 0, 0, 0))
    s = round(size * frac)
    c = card.resize((s, s), Image.LANCZOS)
    canvas.alpha_composite(c.convert('RGBA'), ((size - s) // 2, (size - s) // 2))
    return canvas


def main():
    card = Image.open(SRC).convert('RGB').crop(CARD_BOX)
    (ROOT / 'assets' / 'branding' / 'app_icon.png').parent.mkdir(parents=True, exist_ok=True)
    rounded(card.resize((512, 512), Image.LANCZOS)).save(ROOT / 'assets' / 'branding' / 'app_icon.png')
    for d, k in DENSITIES.items():
        folder = RES / f'mipmap-{d}'
        folder.mkdir(exist_ok=True)
        # legacy icon (Android < 8): rounded card, 48dp
        rounded(card.resize((round(48 * k),) * 2, Image.LANCZOS)).save(folder / 'ic_launcher.png')
        # adaptive foreground: 108dp layer, card scaled past the 72dp viewport so
        # its glowing frame is cut off and the content fills the mask
        on_canvas(card, round(108 * k), 74 / 108).save(folder / 'ic_launcher_foreground.png')
    anydpi = RES / 'mipmap-anydpi-v26'
    anydpi.mkdir(exist_ok=True)
    (anydpi / 'ic_launcher.xml').write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <background android:drawable="@color/ic_launcher_background"/>\n'
        '    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>\n'
        '</adaptive-icon>\n', encoding='utf-8')
    (RES / 'values' / 'ic_launcher_background.xml').write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        '    <color name="ic_launcher_background">#%02X%02X%02X</color>\n</resources>\n' % BG,
        encoding='utf-8')
    web = ROOT / 'web'
    for s in (192, 512):
        rounded(card.resize((s, s), Image.LANCZOS)).save(web / 'icons' / f'Icon-{s}.png')
        on_canvas(card, s, 0.86, BG).convert('RGB').save(web / 'icons' / f'Icon-maskable-{s}.png')
    rounded(card.resize((32, 32), Image.LANCZOS)).save(web / 'favicon.png')
    print('icons written')


if __name__ == '__main__':
    main()
