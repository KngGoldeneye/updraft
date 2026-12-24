"""Draws the icon: the red ribbon, lifted, on a clear sky."""
import math
import sys

from PIL import Image, ImageDraw

N = 1024
sky = Image.new("RGB", (1, N))
for y in range(N):
    k = y / N
    sky.putpixel((0, y), tuple(round(a + (b - a) * k) for a, b in zip((0x4A, 0x9B, 0xD2), (0xC9, 0xE5, 0xF5))))
sky = sky.resize((N, N))
mask = Image.new("L", (N, N))
ImageDraw.Draw(mask).rounded_rectangle((24, 24, N - 24, N - 24), 230, 255)
im = Image.new("RGBA", (N, N))
im.paste(sky, mask=mask)
d = ImageDraw.Draw(im)
for extra, color in ((40, "#fbfdff"), (0, "#d7263d")):
    for i in range(700):
        t = i / 699
        x = 215 + 640 * t
        y = 640 - 330 * t - 175 * math.sin(t * 6.6 - 0.5) * t ** 0.7
        r = (150 * (1 - t) ** 0.75 + 14 + extra) / 2
        d.ellipse((x - r, y - r, x + r, y + r), fill=color)
d.rounded_rectangle((140, 520, 250, 770), 26, fill="#12305a")
im.resize((256, 256), Image.LANCZOS).save(sys.argv[1], sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
if len(sys.argv) > 2:
    im.resize((256, 256), Image.LANCZOS).save(sys.argv[2])
