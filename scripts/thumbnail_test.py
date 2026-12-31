"""Uses the built thumbnail provider the way Explorer does and compares each preview with the corpus.

    python scripts/thumbnail_test.py CORPUS [--dll build/release/kova_thumbnails.dll] [--side 96]

One file per format variant goes through COM: class object, stream, bitmap. Then 300 more calls watch for leaks.
"""
import argparse
import ctypes as C
import json
import os
import statistics
import sys
import time
from ctypes import wintypes as W
from uuid import UUID

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLSID, UNKNOWN, FACTORY, PROVIDER, WITH_STREAM = (UUID(x).bytes_le for x in (
    '7c1d3a52-9e84-4b6f-8a07-52f0d9c3b1e6', '00000000-0000-0000-c000-000000000046', '00000001-0000-0000-c000-000000000046',
    'e357fccd-a995-4576-b01f-234630154e96', 'b824b49d-22ac-4161-ac8a-9916e8fa3f7f'))
ole, shl, gdi, k32, user = C.OleDLL('ole32'), C.WinDLL('shlwapi'), C.WinDLL('gdi32'), C.WinDLL('kernel32'), C.WinDLL('user32')
shl.SHCreateMemStream.restype = C.c_void_p
shl.SHCreateMemStream.argtypes = [C.c_char_p, C.c_uint]
shl.SHCreateStreamOnFileEx.argtypes = [C.c_wchar_p, C.c_uint, C.c_uint, C.c_int, C.c_void_p, C.c_void_p]
gdi.GetObjectW.argtypes = [C.c_void_p, C.c_int, C.c_void_p]
gdi.DeleteObject.argtypes = [C.c_void_p]
k32.GetCurrentProcess.restype = C.c_void_p
k32.GetProcessHandleCount.argtypes = [C.c_void_p, C.c_void_p]
user.GetGuiResources.argtypes = [C.c_void_p, C.c_uint]

# With a file name these go to the provider of Windows, without one to our decoders.
WINDOWS = ('png', 'jpeg', 'gif', 'bmp', 'tiff', 'ico')


class Bitmap(C.Structure):
    _fields_ = [('type', C.c_long), ('w', C.c_long), ('h', C.c_long), ('row', C.c_long), ('planes', W.WORD), ('bpp', W.WORD), ('bits', C.c_void_p)]


def call(obj, slot, *args, types=()):
    table = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p)))[0]
    return C.WINFUNCTYPE(C.c_long, C.c_void_p, *types)(table[slot])(obj, *args)


def query(obj, iid):
    out = C.c_void_p()
    hr = call(obj, 0, iid, C.byref(out), types=(C.c_char_p, C.c_void_p))
    if hr:
        raise OSError(f'QueryInterface {hr & 0xffffffff:08x}')
    return out


def preview(factory, path, side):
    """The preview as premultiplied BGRA."""
    o, stream, bmp, alpha = C.c_void_p(), C.c_void_p(), C.c_void_p(), C.c_uint()
    if path.split('/')[-2] in WINDOWS:
        with open(path, 'rb') as f:
            data = f.read()
        stream = C.c_void_p(shl.SHCreateMemStream(data, len(data)))
    else:
        shl.SHCreateStreamOnFileEx(os.path.abspath(path), 0x20, 0, 0, None, C.byref(stream))
    held = [stream]
    try:
        hr = call(factory, 3, None, WITH_STREAM, C.byref(o), types=(C.c_void_p, C.c_char_p, C.c_void_p))
        if hr:
            raise OSError(f'CreateInstance {hr & 0xffffffff:08x}')
        held.append(o)
        hr = call(o, 3, stream, 0, types=(C.c_void_p, C.c_uint))
        if hr:
            raise OSError(f'Initialize {hr & 0xffffffff:08x}')
        p = query(o, PROVIDER)
        held.append(p)
        hr = call(p, 3, side, C.byref(bmp), C.byref(alpha), types=(C.c_uint, C.c_void_p, C.c_void_p))
        if hr:
            raise OSError(f'GetThumbnail {hr & 0xffffffff:08x}')
        b = Bitmap()
        gdi.GetObjectW(bmp, C.sizeof(b), C.byref(b))
        return np.ctypeslib.as_array(C.cast(b.bits, C.POINTER(C.c_ubyte)), (b.h, b.w, 4)).copy()
    finally:
        if bmp:
            gdi.DeleteObject(bmp)
        for h in held:
            call(h, 2)


def handles():
    n = W.DWORD()
    k32.GetProcessHandleCount(k32.GetCurrentProcess(), C.byref(n))
    return n.value, user.GetGuiResources(k32.GetCurrentProcess(), 0)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('corpus')
    p.add_argument('--dll', default=f'{ROOT}/build/release/kova_thumbnails.dll')
    p.add_argument('--side', type=int, default=96)
    o = p.parse_args()
    ole.CoInitializeEx(None, 0)
    t = time.perf_counter()
    dll = C.WinDLL(os.path.abspath(o.dll))
    factory = C.c_void_p()
    hr = dll.DllGetClassObject(CLSID, FACTORY, C.byref(factory))
    assert hr == 0, hr
    print(f'provider loaded in {(time.perf_counter() - t) * 1000:.0f} ms')
    with open(f'{o.corpus}/manifest.json', encoding='utf8') as f:
        items = [i for i in json.load(f) if not any(i.get(k) for k in ('mip', 'face', 'page', 'side', 'develop', 'frame'))]
    groups = {}
    for i in items:
        groups.setdefault(i['family'], []).append(i)
    failed = total = 0
    first = True
    for name, g in groups.items():
        g = g[::max(len(g) // 40, 1)]
        times, bad = [], []
        for i in g:
            t = time.perf_counter()
            try:
                im = preview(factory, f'{o.corpus}/{i["file"]}', o.side).astype(float)
            except OSError as e:
                # A picture without a single visible pixel keeps the normal icon.
                if not np.asarray(Image.open(f'{o.corpus}/{i["reference"]}').convert('RGBA'))[..., 3].any():
                    continue
                bad.append(f'{i["file"]}: {e}')
                continue
            finally:
                ms = (time.perf_counter() - t) * 1000
                if first:
                    print(f'first preview {ms:.0f} ms')
                    first = False
                else:
                    times.append(ms)
            ref = Image.open(f'{o.corpus}/{i["reference"]}').convert('RGBA')
            if (ref.width > ref.height) != (im.shape[1] > im.shape[0]) and max(ref.size) > 2 * min(ref.size):
                bad.append(f'{i["file"]}: wrong shape {im.shape[1]}x{im.shape[0]}')
                continue
            r = np.asarray(ref, dtype=float)
            r = r[..., :3] * r[..., 3:] / 255
            # Scaling differs, the average colour does not.
            d = np.abs(im[..., 2::-1].mean((0, 1)) - r.mean((0, 1))).max()
            if d > 6 and max(ref.size) < 20 * min(ref.size):
                bad.append(f'{i["file"]}: average colour off by {d:.0f}')
        total, failed = total + len(g), failed + len(bad)
        print(f'{name:8} {len(g) - len(bad):4} / {len(g):4}   median {statistics.median(times):6.1f} ms   max {max(times):6.1f} ms')
        for b in bad[:6]:
            print('   ', b)
    some = [f'{o.corpus}/{i["file"]}' for i in items[::max(len(items) // 50, 1)]]
    before = handles()
    for n in range(300):
        try:
            preview(factory, some[n % len(some)], o.side)
        except OSError:
            pass
    print(f'{total - failed} / {total} previews right; handles and GDI objects {before} -> {handles()} after 300 more')
    call(factory, 2)
    return failed != 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    code = main()
    sys.stdout.flush()
    os._exit(code)
