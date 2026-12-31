"""Checks the layout in every window size and display scale: nothing outside, nothing on top of each other.

    python scripts/ui_sizes.py IMAGE OUT [--exe EXE]
"""
import argparse
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from ui import App

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZES = [(800, 600), (1024, 768), (1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440), (3440, 1440), (3840, 2160)]
SCALES = [100, 125, 150, 175, 200]


def check(a):
    bad = []
    # A window never gets smaller than its minimum, which grows with the scale.
    im = np.asarray(a.shot())
    h, w = im.shape[:2]
    real = [n for n in a.nodes() if n[1] in ('button', 'menuitem', 'tab', 'combobox')]
    names = {n[2] for n in real}
    for want in ('Schließen', 'Minimieren', 'Einstellungen'):
        if not any(want in n for n in names):
            bad.append(f'missing: {want}')
    for _, role, name, _, _, (x, y, cw, ch) in real:
        if x < 0 or y < 0 or x + cw > w or y + ch > h:
            bad.append(f'outside: {role} {name} {x},{y} {cw}x{ch}')
    for i, p in enumerate(real):
        for q in real[i + 1:]:
            (x, y, cw, ch), (x2, y2, w2, h2) = p[5], q[5]
            ox, oy = min(x + cw, x2 + w2) - max(x, x2), min(y + ch, y2 + h2) - max(y, y2)
            if ox > 2 and oy > 2:
                bad.append(f'overlap: {p[2]} / {q[2]}')
    mid = im[h // 3:h // 2, w // 4:w // 2]
    if mid.std() < 3:
        bad.append('no picture')
    return bad


def job(j):
    exe, image, out, scale = j
    lines = []
    with tempfile.TemporaryDirectory() as t:
        a = App(exe, image, data=t, size=SIZES[0], dpi=96 * scale // 100)
        try:
            a.shows(os.path.basename(image))
            for w, h in SIZES:
                a.size(w, h)
                a.shot(f'{out}/{w}x{h}-{scale}.png')
                lines.append((f'{w}x{h} at {scale} %', check(a)))
        finally:
            a.close()
    return lines


def main():
    p = argparse.ArgumentParser()
    p.add_argument('image')
    p.add_argument('out')
    p.add_argument('--exe', default=f'{ROOT}/build/release/kova-image.exe')
    o = p.parse_args()
    failed = total = 0
    with ProcessPoolExecutor(len(SCALES)) as pool:
        for lines in pool.map(job, [(o.exe, o.image, o.out, s) for s in SCALES]):
            for name, bad in lines:
                total += 1
                failed += bool(bad)
                if bad:
                    print(name)
                    for b in bad[:6]:
                        print('   ', b)
    print(f'{total - failed} / {total} layouts right')
    return failed != 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.exit(main())
