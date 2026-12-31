"""Median time to decode one 12 megapixel picture per format, including colours and halved levels.

    python scripts/decode_times.py WORKDIR [--exe EXE] [--runs N]
"""
import argparse
import io
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

import corpus as C
from heif_writer import box, heif, hevc_picture, ispe, nclx
from ui_matrix import dng

ROOT = Path(__file__).parent.parent
W, H = 4000, 3000


def photo():
    """Smooth shapes with fine grain, about as hard to compress as a photo."""
    rng = np.random.default_rng(7)
    a = np.zeros((H, W, 3), np.float32)
    for n, weight in ((6, .5), (24, .3), (190, .2)):
        small = Image.fromarray(rng.integers(0, 256, (max(n * 3 // 4, 2), n, 3), np.uint8))
        a += np.asarray(small.resize((W, H), Image.Resampling.BICUBIC), np.float32) * weight
    a += rng.normal(0, 3, (H, W, 1)).astype(np.float32)
    return a.clip(0, 255).astype(np.uint8)


def make(work):
    a = photo()
    im = Image.fromarray(a)
    im.save(work / 'src.png', compress_level=1)
    lin = C.linear(a).astype('<f4')
    jobs = {
        'photo.jpg': lambda: C.pil(im.copy(), 'JPEG', quality=92),
        'progressive.jpg': lambda: C.pil(im.copy(), 'JPEG', quality=92, progressive=True),
        'photo.png': lambda: C.pil(im.copy(), 'PNG', compress_level=6),
        'photo.webp': lambda: C.pil(im.copy(), 'WEBP', quality=88, method=2),
        'photo.avif': lambda: C.pil(im.copy(), 'AVIF', quality=80, speed=9),
        'photo.jxl': lambda: C.ff_encode(a, 'rgb24', ['-c:v', 'libjxl', '-distance', '1', '-effort', '3'], 'jxl'),
        'photo.jp2': lambda: C.pil(im.copy(), 'JPEG2000', quality_mode='rates', quality_layers=[10]),
        'lzw.tif': lambda: C.pil(im.copy(), 'TIFF', compression='tiff_lzw'),
        'rle.tga': lambda: C.pil(im.copy(), 'TGA', compression='tga_rle'),
        'photo.bmp': lambda: C.pil(im.copy(), 'BMP'),
        'photo.gif': lambda: C.pil(im.copy(), 'GIF'),
        'bc1.dds': lambda: C.dds_head(W, H, dxgi=71) + np.random.default_rng(1).bytes(W * H // 2),
        'bc3.dds': lambda: C.dds_head(W, H, dxgi=77) + np.random.default_rng(1).bytes(W * H),
        'bc7.dds': lambda: C.dds_head(W, H, dxgi=98) + np.random.default_rng(1).bytes(W * H),
        'float.pfm': lambda: b'PF\n%d %d\n-1.0\n' % (W, H) + lin[::-1].tobytes(),
        'photo.psd': lambda: C.psd_file(W, H, 8, 3, [[row.tobytes() for row in a[..., i]] for i in range(3)]),
    }

    def heic():
        cfg, data = hevc_picture(C.FFMPEG, work / 'src.png', 'yuv420p', 'crf=18:range=full:preset=ultrafast', 'scale=out_color_matrix=bt709:out_range=pc')
        return heif([(1, b'hvc1', data, [1, 2, 3])], 1, [box(b'hvcC', cfg), ispe(W, H), nclx(1, 1)])
    jobs['photo.heic'] = heic
    jobs['camera.dng'] = lambda: dng(work / 'camera.dng', im)

    def run(item):
        name, act = item
        if not (work / name).exists():
            data = act()
            if data:
                (work / name).write_bytes(data)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(run, jobs.items()))
    return list(jobs)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('work', type=Path)
    p.add_argument('--exe', default=str(ROOT / 'build/release/kova-image.exe'))
    p.add_argument('--runs', type=int, default=7)
    o = p.parse_args()
    o.work.mkdir(parents=True, exist_ok=True)
    names = make(o.work)
    rows = [f'{o.work / n}{x}' for n in names for x in (('\tdevelop=1', '') if n == 'camera.dng' else ('',))]
    lst, out = o.work / 'list.txt', o.work / 'out.jsonl'
    lst.write_text(''.join(f'{r}\n' for r in rows for _ in range(o.runs)), encoding='utf8')
    out.unlink(missing_ok=True)
    subprocess.run([os.path.abspath(o.exe), '--probe', str(lst), str(out)], check=True)
    res = [json.loads(x) for x in out.read_text('utf8').splitlines()]
    for i, r in enumerate(rows):
        part = res[i * o.runs:(i + 1) * o.runs]
        ms = sorted(x['ms'] for x in part[1:])
        print(f'{r.split(os.sep)[-1]:28} {part[0]["w"]}x{part[0]["h"]:<6} {ms[len(ms) // 2]:7.1f} ms   {ms[-1]:7.1f} max   {part[0]["decoder"]} {part[0]["error"]}')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    main()
