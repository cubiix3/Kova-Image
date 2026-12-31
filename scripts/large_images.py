"""Opens very large generated pictures in the real window and reports time and memory.

    python scripts/large_images.py WORKDIR [--exe EXE] [--keep]

100, 250 and 500 megapixels as JPEG and PNG, uncompressed TIFF, and a tiled TIFF with one gigapixel.
The pictures show a colour ramp, so every shown pixel can be checked against its position.
"""
import argparse
import ctypes
import os
import struct
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image

from ui import App

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
Image.MAX_IMAGE_PIXELS = None
CASES = [('jpg', 11520, 8680), ('jpg', 19200, 13020), ('jpg', 26000, 19230), ('png', 11520, 8680), ('png', 19200, 13020), ('png', 26000, 19230), ('tif', 11520, 8680), ('tiled.tif', 40000, 25000), ('jpg', 32000, 4000), ('png', 60000, 300)]


def available():
    """Free physical memory. Pictures live in shared sections, which no per-process counter shows."""
    m = (ctypes.c_ulonglong * 8)(64)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(m)
    return m[2]


def ramp(w, h, y0, y1):
    """Red grows to the right, green downwards, blue is a coarse checkerboard with a one pixel line every 64."""
    a = np.empty((y1 - y0, w, 3), np.uint8)
    x, y = np.arange(w), np.arange(y0, y1)
    a[..., 0] = x * 255 // (w - 1)
    a[..., 1] = (y * 255 // (h - 1))[:, None]
    a[..., 2] = ((x // 512)[None] + (y // 512)[:, None]) % 2 * 120 + 60
    a[:, ::64, 2] = 255
    return a


def make(job):
    path, kind, w, h = job
    if os.path.exists(path):
        return
    part = path + '.part'
    if kind == 'jpg':
        Image.fromarray(ramp(w, h, 0, h)).save(part, 'JPEG', quality=92, subsampling=0)
    elif kind == 'png':
        with open(part, 'wb') as f:
            def chunk(t, d):
                f.write(struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d)))
            f.write(b'\x89PNG\r\n\x1a\n')
            chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            z = zlib.compressobj(1)
            for y in range(0, h, 256):
                a = ramp(w, h, y, min(y + 256, h))
                up = np.zeros((len(a), 1 + w * 3), np.uint8)
                up[:, 0] = 1
                flat = a.reshape(len(a), -1)
                up[:, 1:4] = flat[:, :3]
                up[:, 4:] = flat[:, 3:] - flat[:, :-3]
                d = z.compress(up.tobytes())
                if d:
                    chunk(b'IDAT', d)
            chunk(b'IDAT', z.flush())
            chunk(b'IEND', b'')
    else:
        tile = 512 if kind == 'tiled.tif' else 0
        with open(part, 'wb') as f:
            f.write(b'II*\0' + bytes(4))
            off, size = [], []
            for y in range(0, h, tile or 64):
                a = ramp(w, h, y, min(y + (tile or 64), h))
                if not tile:
                    off.append(f.tell())
                    size.append(a.nbytes)
                    f.write(a.tobytes())
                    continue
                a = np.pad(a, ((0, tile - len(a)), (0, -w % tile), (0, 0)))
                for x in range(0, a.shape[1], tile):
                    d = zlib.compress(a[:, x:x + tile].tobytes(), 1)
                    off.append(f.tell())
                    size.append(len(d))
                    f.write(d)
            at = {}
            for name, v in (('off', off), ('size', size)):
                at[name] = f.tell()
                f.write(struct.pack(f'<{len(v)}I', *v))
            bits = f.tell()
            f.write(struct.pack('<3H', 8, 8, 8))
            tags = [(256, 4, 1, w), (257, 4, 1, h), (258, 3, 3, bits), (259, 3, 1, 8 if tile else 1), (262, 3, 1, 2), (277, 3, 1, 3)]
            tags += [(322, 3, 1, tile), (323, 3, 1, tile), (324, 4, len(off), at['off']), (325, 4, len(off), at['size'])] if tile else [(273, 4, len(off), at['off']), (278, 4, 1, 64), (279, 4, len(off), at['size'])]
            tags.sort()
            ifd = f.tell() + f.tell() % 2
            f.seek(ifd)
            f.write(struct.pack('<H', len(tags)) + b''.join(struct.pack('<HHII', *t) for t in tags) + bytes(4))
            f.seek(4)
            f.write(struct.pack('<I', ifd))
    os.replace(part, path)


def look(im, w, h):
    """Compares the shown picture with the ramp at 25 places. Returns the largest error of red and green."""
    a = np.asarray(im).astype(int)[40:-8]
    back = np.abs(a - a[2, 2]).sum(2) > 40
    ys, xs = np.where(back.sum(1) > 40)[0], np.where(back.sum(0) > 2)[0]
    if len(xs) < 50 or len(ys) < 2:
        return None
    x0, x1, y0, y1 = xs[0], xs[-1], ys[0], ys[-1]
    worst = 0
    for i in range(1, 6):
        for j in range(1, 6):
            x, y = x0 + (x1 - x0) * i // 6, y0 + (y1 - y0) * j // 6
            r, g, _ = a[y, x]
            worst = max(worst, abs(r - 255 * i / 6), abs(g - 255 * j / 6) if y1 - y0 > 40 else 0)
    return worst


def lines(im):
    """True when the one pixel lines stand 64 pixels apart, which only the full resolution shows."""
    b = np.asarray(im).astype(int)[300:500, 40:-40, 2]
    at = np.where((b[:, 1:-1] - np.maximum(b[:, :-2], b[:, 2:])).min(0) > 25)[0]
    return len(at) > 10 and set(np.diff(at)) == {64}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('work')
    p.add_argument('--exe', default=f'{ROOT}/build/release/kova-image.exe')
    p.add_argument('--keep', action='store_true')
    o = p.parse_args()
    os.makedirs(o.work, exist_ok=True)
    jobs = [(f'{o.work}/{w}x{h}.{k}', k, w, h) for k, w, h in CASES]
    with ProcessPoolExecutor(3) as pool:
        list(pool.map(make, jobs))
    os.makedirs(f'{o.work}/data/Kova Image', exist_ok=True)
    with open(f'{o.work}/data/Kova Image/settings.conf', 'w') as f:
        f.write('start_view=minimal\nprefetch=0\nremember_window=true\n')
    failed = 0
    print(f'{"file":22} {"MP":>6} {"file MB":>8} {"first ms":>9} {"1:1 ms":>9} {"used MB":>10}  error')
    for path, _, w, h in jobs:
        a = App(o.exe, path, data=f'{o.work}/data', size=(1280, 820))
        first = sharp = err = None
        top, free = 0, available()
        try:
            while time.perf_counter() - a.started < 25:
                e = look(a.shot(), w, h)
                top = max(top, free - available())
                if e is not None and first is None:
                    first = (time.perf_counter() - a.started) * 1000
                if e is not None and e < 12:
                    err = e
                    break
                err = e
                time.sleep(.02)
            a.key('1', 0)
            while time.perf_counter() - a.started < 25 and not sharp:
                top = max(top, free - available())
                if lines(a.shot()):
                    sharp = (time.perf_counter() - a.started) * 1000
        finally:
            a.close()
        failed += sharp is None or err is None or err >= 12
        print(f'{os.path.basename(path):22} {w * h / 1e6:6.0f} {os.path.getsize(path) / 1048576:8.1f} {first or -1:9.0f} {sharp or -1:9.0f} {top / 1048576:10.0f}  {"-" if err is None else round(err, 1)}', flush=True)
        if not o.keep:
            os.remove(path)
    print(f'{len(jobs) - failed} / {len(jobs)} shown correctly')
    return int(failed != 0)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.exit(main())
