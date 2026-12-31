"""Pages through a corpus in the real window and compares what is on screen with the reference pixels.

python scripts/ui_corpus.py CORPUS [family ...] [--exe EXE] [--software]

CORPUS/shown.json then says for every file whether it appeared with the right pixels.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image

from ui import App

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Real pixels on a black canvas, nothing else in the window.
SETTINGS = 'natural_sort=false\nstart_view=minimal\nfit=actual\nalpha_back=black\ncanvas=black\nui_scale=100\nmuted=true\nautoplay=false\nprefetch=2\ncache_mb=256\nenlarge=false\ntexture_pixels=true\n'


def seen(a, ref):
    """Largest and mean difference between the middle of the window and `ref`, aligned to the pixel."""
    im = np.asarray(a.shot(), dtype=np.int16)
    top = 31
    h, w = min(ref.shape[0], im.shape[0] - top), min(ref.shape[1], im.shape[1])
    y0, x0 = (ref.shape[0] - h) // 2, (ref.shape[1] - w) // 2
    r = ref[y0:y0 + h, x0:x0 + w]
    best = (999.0, 999.0)
    y, x = top + (im.shape[0] - top - h) // 2, (im.shape[1] - w) // 2
    for dy in (0, 1, -1):
        for dx in (0, 1, -1):
            cut = im[max(y + dy, 0):, max(x + dx, 0):][:h, :w]
            if cut.shape == r.shape:
                d = np.abs(cut - r)
                # The tolerances count alpha as a fourth, equal channel.
                best = min(best, (float(d.mean()) * .75, float(np.percentile(d, 98.67))))
    return best


def walk(a, root, names, done, limit):
    """Pages forward until every file in `names` was seen or the folder ends."""
    bad, same = [], 0
    try:
        until = time.perf_counter() + 5
        while a.title() == "Kova Image" and time.perf_counter() < until:
            time.sleep(.005)
        while not set(names) <= done and a.alive() and time.perf_counter() < limit and same < 3:
            file = a.title().removesuffix(' - Kova Image')
            same = same + 1 if file in done else 0
            if file in names and file not in done:
                i = names[file]
                ref = np.asarray(Image.open(f'{root}/{i["reference"]}').convert('RGBA'), dtype=np.float64)
                ref = np.rint(ref[..., :3] * ref[..., 3:] / 255).astype(np.int16)
                start = time.perf_counter()
                while True:
                    mean, peak = seen(a, ref)
                    if mean <= i['tolerance'] + 1 and peak <= i['peak'] + 2:
                        break
                    if time.perf_counter() - start > 1.5:
                        bad.append(f'{i["file"]}: mean {mean:.1f}, p99 {peak:.0f}')
                        break
                    time.sleep(.01)
            done.add(file)
            a.key('right', 0)
            end = time.perf_counter() + 1
            while a.title().removesuffix(' - Kova Image') == file and time.perf_counter() < end:
                time.sleep(.002)
        if not a.alive():
            bad.append(f'the program ended at {file}')
    finally:
        a.close()
    return bad


def family(job):
    exe, root, name, items, args = job
    bad = []
    with tempfile.TemporaryDirectory() as t:
        os.makedirs(f'{t}/Kova Image')
        with open(f'{t}/Kova Image/settings.conf', 'w') as f:
            f.write(SETTINGS)
        names = {os.path.basename(i['file']): i for i in items}
        done = set()
        limit = time.perf_counter() + 50
        # Each round starts at the first file the previous one did not reach.
        for _ in range(6):
            left = [n for n in names if n not in done]
            if left and time.perf_counter() < limit:
                bad += walk(App(exe, f'{root}/{os.path.dirname(items[0]["file"])}/{left[0]}', data=t, size=(1000, 700), args=args), root, names, done, limit)
    bad += [f'{name}: never shown: {x}' for x in sorted(set(names) - done)]
    return name, len(names), len(names), bad


def main():
    p = argparse.ArgumentParser()
    p.add_argument('corpus')
    p.add_argument('family', nargs='*')
    p.add_argument('--exe', default=f'{ROOT}/build/release/kova-image.exe')
    p.add_argument('--software', action='store_true')
    o = p.parse_args()
    root = os.path.abspath(o.corpus)
    with open(f'{root}/manifest.json', encoding='utf8') as f:
        items = [i for i in json.load(f) if not any(i.get(k) for k in ('mip', 'face', 'page', 'side', 'develop', 'frame'))]
    groups = {}
    for i in items:
        if not o.family or i['family'] in o.family:
            groups.setdefault(os.path.dirname(i['file']), []).append(i)
    jobs = []
    for n, g in groups.items():
        g.sort(key=lambda i: i['file'].lower())
        jobs += [(o.exe, root, n, g[k:k + 80], ('--software',) if o.software else ()) for k in range(0, len(g), 80)]
    shown = total = failed = 0
    with ProcessPoolExecutor(6) as pool:
        sums = {}
        for name, n, todo, bad in pool.map(family, jobs):
            shown, total, failed = shown + n, total + todo, failed + len(bad)
            s = sums.setdefault(name, [0, 0, []])
            s[0], s[1], s[2] = s[0] + n, s[1] + todo, s[2] + bad
        for name, (n, todo, bad) in sums.items():
            print(f'{name:10} {n - len(bad):5} / {todo:5}')
            for b in bad[:12]:
                print('   ', b)
    wrong = {b.removeprefix(f'{n}: never shown: ').split(': ')[0] for n, s in sums.items() for b in s[2]}
    with open(f'{root}/shown.json', 'w', encoding='utf8') as f:
        json.dump({i['file']: i['file'] not in wrong and os.path.basename(i['file']) not in wrong for g in groups.values() for i in g}, f)
    print(f'{"total":10} {shown - failed:5} / {total:5} shown with the right pixels')
    return shown - failed != total


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.exit(main())
