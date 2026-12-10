"""Generates the extension's icon set from one drawn master.

    python make_icons.py

Writes icon16 / icon32 / icon48 / icon128 / icon512 beside this file. Drawn
rather than sourced so the mark stays crisp at 16px, matches the brand blue the
panels already use (#004e92 -> #003666), and can be re-cut at any size without a
design tool. A rounded-square badge with a check: permission granted, ticked.
"""
from PIL import Image, ImageDraw

BRAND_TOP = (12, 92, 168)
BRAND_BOTTOM = (0, 52, 100)
WHITE = (255, 255, 255, 255)
MASTER = 1024


def rounded_mask(size, radius):
    mask = Image.new('L', (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def master():
    size = MASTER

    # Vertical gradient, pasted through a rounded-rectangle mask.
    gradient = Image.new('RGBA', (size, size))
    painter = ImageDraw.Draw(gradient)
    for y in range(size):
        t = y / (size - 1)
        colour = tuple(
            int(BRAND_TOP[i] + (BRAND_BOTTOM[i] - BRAND_TOP[i]) * t)
            for i in range(3))
        painter.line((0, y, size, y), fill=colour + (255,))

    canvas = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    canvas.paste(gradient, (0, 0), rounded_mask(size, int(size * 0.22)))

    # The check. A thick polyline with a rounded joint, and a disc at each end
    # so the caps are round too -- PIL's line has no cap style of its own.
    painter = ImageDraw.Draw(canvas)
    width = int(size * 0.118)
    points = [(int(size * 0.285), int(size * 0.535)),
              (int(size * 0.445), int(size * 0.700)),
              (int(size * 0.740), int(size * 0.340))]
    painter.line(points, fill=WHITE, width=width, joint='curve')
    for x, y in (points[0], points[2]):
        r = width // 2
        painter.ellipse((x - r, y - r, x + r, y + r), fill=WHITE)

    return canvas


def main():
    src = master()
    for size in (16, 32, 48, 128, 512):
        src.resize((size, size), Image.LANCZOS).save('icon%d.png' % size)
        print('wrote icon%d.png' % size)


if __name__ == '__main__':
    main()
