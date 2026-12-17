"""Compare eoAPI tiles (origin/main catalog) with GFW COG tiler tiles (this branch).

Run from the repo root: python3 compare_tiles.py
"""

import io
import json
import math
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import yaml
from PIL import Image, ImageChops

EO = "https://eoapi-cache.globalnaturewatch.org"
CAT = "src/agent/datasets/catalog/"
OLD_REF = "origin/main"

# (file, context layer value or None, years to test)
LAYERS = [
    ("global_land_cover.yml", None, [2015, 2020, 2024]),
    ("global_natural_semi_natural_grassland_extent.yml", None, [2000, 2010, 2022]),
    ("sbtn_natural_lands_map.yml", None, [None]),
    ("integrated_alerts.yml", "natural_lands", [None]),
    ("tree_cover_loss.yml", "natural_forest", [None]),
]
PLACES = {
    "amazon": (-60.0, -5.0),
    "congo": (20.0, 0.5),
    "borneo": (114.0, 0.5),
    "kansas": (-99.0, 38.5),
    "mongolia": (105.0, 47.0),
    "germany": (10.0, 50.5),
    "cerrado": (-47.5, -15.5),
}
ZOOMS = [0, 2, 4, 6, 8, 10, 12, 14]


def tile_xy(lon, lat, z):
    n = 2**z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def tile_url(text, ctx):
    d = yaml.safe_load(text)
    if ctx is None:
        return d["tile_url"]
    return next(c["tile_url"] for c in d["context_layers"] if c["value"] == ctx)


def fill(u, year, z, x, y):
    if "{year}" in u:
        u = u.format(year=year)
    u = u.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
    return u.replace(" ", "%20").replace('"', "%22")


def fetch(u):
    for _ in range(3):
        try:
            r = urllib.request.urlopen(u, timeout=90)
            return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500:
                return e.code, b""
        except Exception:
            pass
    return "ERR", b""


def rgba(data):
    return Image.open(io.BytesIO(data)).convert("RGBA")


def compare(job):
    f, ctx, year, place, z, old_u, new_u = job
    x, y = tile_xy(*PLACES[place], z)
    a_url, b_url = EO + fill(old_u, year, z, x, y), fill(new_u, year, z, x, y)
    (sa, a), (sb, b) = fetch(a_url), fetch(b_url)
    row = dict(layer=f.replace(".yml", "") + (f":{ctx}" if ctx else ""), year=year,
               place=place, z=z, eo=sa, gfw=sb)
    if sa == 200 and sb == 200:
        ia, ib = rgba(a), rgba(b)
        if ia.size != ib.size:
            ib = ib.resize(ia.size, Image.NEAREST)
        pa, pb = list(ia.getdata()), list(ib.getdata())
        same = sum(p == q for p, q in zip(pa, pb)) / len(pa)
        opaque = sum(p[3] > 0 for p in pa) / len(pa)
        diff = ImageChops.difference(ia, ib).getbbox()
        row.update(same=same, data=opaque, diff_bbox=diff,
                   size=f"{ia.size[0]}/{rgba(b).size[0]}")
        if same < 1:
            ia.save(f"/tmp/claude-1000/s/751609819853/scratchpad/diff/{row['layer']}_{year}_{place}_z{z}_eo.png")
            rgba(b).save(f"/tmp/claude-1000/s/751609819853/scratchpad/diff/{row['layer']}_{year}_{place}_z{z}_gfw.png")
    return row


def main():
    jobs = []
    for f, ctx, years in LAYERS:
        old_text = subprocess.check_output(["git", "show", f"{OLD_REF}:{CAT}{f}"], text=True)
        new_text = open(CAT + f).read()
        old_u, new_u = tile_url(old_text, ctx), tile_url(new_text, ctx)
        assert old_u.startswith("/raster/") and "cog/basic" in new_u, f
        for year in years:
            for place in PLACES:
                for z in ZOOMS:
                    jobs.append((f, ctx, year, place, z, old_u, new_u))
    with ThreadPoolExecutor(12) as ex:
        rows = list(ex.map(compare, jobs))
    json.dump(rows, open("/tmp/claude-1000/s/751609819853/scratchpad/tile_compare.json", "w"), default=str, indent=1)
    print(len(rows), "tile pairs")


if __name__ == "__main__":
    sys.exit(main())
