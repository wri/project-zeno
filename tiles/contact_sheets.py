"""One image per layer: rows are zoom levels, columns are eoAPI | GFW | diff.

Run from the repo root. Writes PNGs to the folder given as argv[1].
"""

import io
import sys
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageChops, ImageDraw, ImageFont

sys.path.insert(0, "/tmp/claude-1000/s/751609819853/scratchpad")
from compare_tiles import CAT, EO, OLD_REF, fetch, fill, tile_url, tile_xy  # noqa: E402
import subprocess  # noqa: E402

OUT = sys.argv[1]
ZOOMS = [2, 4, 6, 8, 10, 12, 14]
SHEETS = [
    ("global_land_cover", "global_land_cover.yml", None, 2024, (-47.5, -15.5)),
    ("grasslands", "global_natural_semi_natural_grassland_extent.yml", None, 2022, (105.0, 47.0)),
    ("sbtn_natural_lands", "sbtn_natural_lands_map.yml", None, None, (114.0, 0.5)),
    ("integrated_alerts_natural_lands", "integrated_alerts.yml", "natural_lands", None, (-60.0, -5.0)),
    ("tree_cover_loss_natural_forest", "tree_cover_loss.yml", "natural_forest", None, (114.0, 0.5)),
]
T = 256
HEAD = 28
LABEL_W = 70
FONT = ImageFont.load_default()


def img(data):
    if not data:
        return Image.new("RGBA", (T, T), (255, 0, 0, 255))
    return Image.open(io.BytesIO(data)).convert("RGBA").resize((T, T), Image.NEAREST)


def on_checker(im):
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    d = ImageDraw.Draw(bg)
    for i in range(0, T, 16):
        for j in range(0, T, 16):
            if (i // 16 + j // 16) % 2:
                d.rectangle([i, j, i + 15, j + 15], fill=(230, 230, 230, 255))
    return Image.alpha_composite(bg, im)


def build(sheet):
    name, f, ctx, year, (lon, lat) = sheet
    old_u = tile_url(subprocess.check_output(["git", "show", f"{OLD_REF}:{CAT}{f}"], text=True), ctx)
    new_u = tile_url(open(CAT + f).read(), ctx)
    W = LABEL_W + 3 * (T + 6)
    H = HEAD + len(ZOOMS) * (T + 6)
    canvas = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    d = ImageDraw.Draw(canvas)
    for i, t in enumerate(["eoAPI (before)", "GFW COG tiler (after)", "differing pixels (red)"]):
        d.text((LABEL_W + i * (T + 6) + 6, 8), t, fill="black", font=FONT)
    for r, z in enumerate(ZOOMS):
        x, y = tile_xy(lon, lat, z)
        a = img(fetch(EO + fill(old_u, year, z, x, y))[1])
        b = img(fetch(fill(new_u, year, z, x, y))[1])
        mask = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v else 0)
        diff = Image.new("RGBA", (T, T), (255, 255, 255, 255))
        diff.paste((220, 0, 0, 255), mask=mask)
        same = 1 - sum(1 for v in mask.getdata() if v) / (T * T)
        top = HEAD + r * (T + 6)
        d.text((6, top + T // 2 - 12), f"z{z}", fill="black", font=FONT)
        d.text((6, top + T // 2 + 2), f"{same:.2%}", fill="black", font=FONT)
        for c, im in enumerate([on_checker(a), on_checker(b), diff]):
            canvas.paste(im, (LABEL_W + c * (T + 6), top))
    canvas.convert("RGB").save(f"{OUT}/{name}.png", optimize=True)
    return name


with ThreadPoolExecutor(5) as ex:
    for n in ex.map(build, SHEETS):
        print("wrote", n)
