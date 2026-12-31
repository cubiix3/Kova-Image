"""Compares a screenshot with the design reference: colours, SSIM, geometry, difference image and overlay.

    python scripts/ui_compare.py REFERENCE SHOT OUT_DIR [--name NAME]

Masked are only places whose content is data: the picture, the histogram curve, the thumbnails' pixels and
the values that belong to another file (size, zoom, load time, renderer). Everything else counts.
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

# Regions of the 1672 x 941 reference: x0, y0, x1, y1.
AREAS = {'title': (0, 0, 1672, 38), 'toolbar': (0, 40, 1672, 91), 'canvas': (0, 93, 1284, 793), 'sidebar': (1287, 93, 1672, 900), 'filmstrip': (0, 796, 1284, 900), 'status': (0, 903, 1672, 941)}
MASK = {'picture': (33, 99, 1253, 787), 'histogram': (1300, 159, 1658, 295), 'zoom': (660, 52, 710, 80), 'file size': (1580, 438, 1656, 460), 'status size': (800, 908, 950, 934), 'renderer and time': (1480, 908, 1664, 934), 'thumbnails': (14, 804, 1284, 890), 'more facts': (1287, 804, 1672, 900)}
# Where to look for the outline of single elements.
PARTS = {
    'logo': (10, 4, 42, 34), 'app name': (46, 4, 142, 34), 'menu Datei': (168, 4, 218, 34), 'menu Ansicht': (234, 4, 300, 34), 'menu Bild': (316, 4, 356, 34), 'menu Werkzeuge': (372, 4, 468, 34), 'menu Hilfe': (486, 4, 532, 34), 'file name': (770, 4, 920, 34),
    'minimise': (1520, 6, 1546, 32), 'maximise': (1576, 6, 1602, 32), 'close': (1632, 6, 1658, 32),
    'open icon': (18, 50, 52, 80), 'open text': (56, 50, 120, 80), 'previous': (204, 50, 230, 80), 'counter': (256, 50, 336, 80), 'next': (360, 50, 386, 80), 'zoom out': (594, 48, 628, 82), 'zoom in': (758, 48, 792, 82), 'fit': (832, 48, 866, 82), 'actual size': (898, 48, 932, 82), 'rotate': (974, 48, 1008, 82), 'mirror': (1036, 48, 1072, 82), 'favourite': (1284, 48, 1318, 82), 'delete': (1346, 48, 1378, 82), 'filmstrip': (1418, 48, 1454, 82), 'info': (1484, 48, 1516, 82), 'fullscreen': (1556, 48, 1588, 82), 'settings': (1616, 48, 1650, 82),
    'tab Bildinfo': (1306, 104, 1390, 134), 'tab Inspektor': (1412, 104, 1500, 134), 'tab line': (1290, 136, 1410, 143), 'close panel': (1636, 108, 1660, 132),
    'head Datei': (1320, 318, 1400, 344), 'head Kamera': (1320, 534, 1420, 562), 'head Farbkanäle': (1320, 724, 1440, 752), 'label Name': (1306, 352, 1420, 376), 'label Auflösung': (1306, 408, 1420, 432), 'label Farbtiefe': (1306, 492, 1420, 516), 'label Modell': (1306, 568, 1420, 592), 'label ISO': (1306, 681, 1420, 704), 'value sRGB': (1560, 464, 1662, 488), 'value ISO': (1560, 681, 1662, 704),
    'channel RGB': (1302, 758, 1400, 804), 'thumbnail frame': (586, 798, 712, 896), 'folder': (12, 908, 44, 934), 'path 1': (54, 908, 106, 934), 'path 2': (132, 908, 214, 934), 'path 3': (246, 908, 310, 934), 'status dimensions': (656, 908, 776, 934),
}


def grey(im):
    return np.asarray(im.convert('L'), dtype=float)


def ssim(a, b):
    """Structural similarity per pixel, Gaussian window with sigma 1.5."""
    ma, mb = smooth(a), smooth(b)
    va, vb, ab = smooth(a * a) - ma * ma, smooth(b * b) - mb * mb, smooth(a * b) - ma * mb
    return (2 * ma * mb + 6.5025) * (2 * ab + 58.5225) / ((ma * ma + mb * mb + 6.5025) * (va + vb + 58.5225))


def smooth(x):
    k = np.exp(-np.arange(-5, 6) ** 2 / 4.5)
    k /= k.sum()
    p = np.pad(x, 5, mode='edge')
    p = sum(w * p[i:i + x.shape[0], :] for i, w in enumerate(k))
    return sum(w * p[:, i:i + x.shape[1]] for i, w in enumerate(k))


def outline(g, box):
    """Bounding box of what stands out from the most common brightness in `box`."""
    x0, y0, x1, y1 = box
    c = g[y0:y1, x0:x1]
    base = np.median(c)
    m = np.abs(c - base) > 45
    if not m.any():
        return None
    ys, xs = np.where(m.any(1))[0], np.where(m.any(0))[0]
    return int(x0 + xs[0]), int(y0 + ys[0]), int(x0 + xs[-1]), int(y0 + ys[-1])


def main():
    p = argparse.ArgumentParser()
    p.add_argument('reference')
    p.add_argument('shot')
    p.add_argument('out')
    p.add_argument('--name', default='main')
    o = p.parse_args()
    os.makedirs(o.out, exist_ok=True)
    ref, now = Image.open(o.reference).convert('RGB'), Image.open(o.shot).convert('RGB')
    assert ref.size == now.size, (ref.size, now.size)
    r, n = np.asarray(ref, dtype=float), np.asarray(now, dtype=float)
    keep = np.ones(r.shape[:2], bool)
    for x0, y0, x1, y1 in MASK.values():
        keep[y0:y1, x0:x1] = False
    diff = np.abs(r - n).max(2)
    similar = ssim(grey(ref), grey(now))
    report = {'areas': {}, 'parts': {}}
    print(f'{"area":10} {"SSIM":>6} {"mean diff":>9} {"> 32":>7}   background reference / now')
    for name, (x0, y0, x1, y1) in {**AREAS, 'all': (0, 0, 1672, 941)}.items():
        s = np.s_[y0:y1, x0:x1]
        k = keep[s]
        back = ['#' + ''.join(f'{int(np.median(v[s][k][:, c])):02x}' for c in range(3)) for v in (r, n)]
        report['areas'][name] = dict(ssim=round(float(similar[s][k].mean()), 4), mean=round(float(diff[s][k].mean()), 2), over32=round(float((diff[s][k] > 32).mean()) * 100, 2), background=back)
        a = report['areas'][name]
        print(f'{name:10} {a["ssim"]:6.3f} {a["mean"]:9.2f} {a["over32"]:6.2f}%   {back[0]} / {back[1]}')
    gr, gn = grey(ref), grey(now)
    over = []
    for name, box in PARTS.items():
        a, b = outline(gr, box), outline(gn, box)
        d = [y - x for x, y in zip(a, b)] if a and b else None
        report['parts'][name] = dict(reference=a, now=b, moved=d)
        if d is None or max(map(abs, d)) > 2:
            over.append(f'{name:18} {a} -> {b}   {d}')
    worst = [max(map(abs, v['moved'])) for v in report['parts'].values() if v['moved']]
    print(f'{len(PARTS)} outlines: {sum(x <= 1 for x in worst)} within 1 px, {sum(x <= 2 for x in worst)} within 2 px')
    for x in over:
        print('  ', x)
    with open(f'{o.out}/{o.name}-report.json', 'w', encoding='utf8') as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
    amp = Image.fromarray(np.clip(diff * 3, 0, 255).astype(np.uint8)).convert('RGB')
    draw = ImageDraw.Draw(amp)
    for b in MASK.values():
        draw.rectangle(b, outline=(60, 90, 160))
    amp.save(f'{o.out}/{o.name}-diff.png')
    # Reference in red, program in cyan: matching strokes turn grey.
    Image.merge('RGB', (ref.convert('L'), now.convert('L'), now.convert('L'))).save(f'{o.out}/{o.name}-overlay.png')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    main()
