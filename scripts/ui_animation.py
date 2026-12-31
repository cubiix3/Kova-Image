"""Steps through every frame of the generated animations in the real window and compares the pixels.

    python scripts/ui_animation.py CORPUS [--exe EXE]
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
from ui_corpus import ROOT, SETTINGS, seen


def job(j):
    exe, root, file, frames = j
    with tempfile.TemporaryDirectory() as t:
        os.makedirs(f'{t}/Kova Image')
        with open(f'{t}/Kova Image/settings.conf', 'w') as f:
            f.write(SETTINGS + 'key.step_on=N\n')
        a = App(exe, f'{root}/{file}', data=t, size=(700, 500))
        try:
            for n, i in enumerate(frames):
                ref = np.asarray(Image.open(f'{root}/{i["reference"]}').convert('RGBA'), dtype=np.float64)
                ref = np.rint(ref[..., :3] * ref[..., 3:] / 255).astype(np.int16)
                end = time.perf_counter() + 2
                while True:
                    mean, peak = seen(a, ref)
                    if mean <= i['tolerance'] + 1 and peak <= i['peak'] + 2:
                        break
                    if time.perf_counter() > end:
                        return f'{file}: frame {n + 1}: mean {mean:.1f}, p99 {peak:.0f}'
                    time.sleep(.01)
                if n == 0:
                    time.sleep(.3)
                a.key('n', .02)
            return None if a.alive() else f'{file}: the program ended'
        finally:
            a.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('corpus')
    p.add_argument('--exe', default=f'{ROOT}/build/release/kova-image.exe')
    o = p.parse_args()
    files = {}
    with open(f'{o.corpus}/manifest.json', encoding='utf8') as f:
        for i in json.load(f):
            if i['family'] == 'play':
                files.setdefault(i['file'], []).append(i)
    with ProcessPoolExecutor(6) as pool:
        bad = [x for x in pool.map(job, [(o.exe, os.path.abspath(o.corpus), f, sorted(v, key=lambda i: i['frame'])) for f, v in files.items()]) if x]
    for x in bad:
        print('  ', x)
    print(f'{len(files) - len(bad)} / {len(files)} animations right in every frame')
    return len(bad) != 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.exit(main())
