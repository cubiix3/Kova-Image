"""Takes the 30 reference states of the interface from the real program.

python scripts/ui_matrix.py PHOTOS OUT [--reference PNG] [--only 01 15 ...]

PHOTOS is a folder of ordinary pictures; everything else (textures, RAW, video, sound) is made here.
"""
import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from ui import App

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = 'remember_window=true\nmuted=true\nui_scale=125\ncanvas=dark\n'
SIZE = (1672, 941)


def crate(n):
    """A wooden crate with an alpha hole, the kind of picture a game texture is."""
    y, x = np.mgrid[0:n, 0:n] / n
    grain = np.sin(y * 90 + np.sin(x * 9) * 2) * 9 + np.sin(y * 260 + x * 7) * 5
    im = np.dstack([150 + grain, 104 + grain * .8, 58 + grain * .5]).clip(0, 255).astype(np.uint8)
    p = Image.fromarray(im).convert('RGBA')
    d = ImageDraw.Draw(p)
    b = n // 9
    for box in ((0, 0, n, b), (0, n - b, n, n), (0, 0, b, n), (n - b, 0, n, n)):
        d.rectangle(box, fill=(98, 66, 36, 255), outline=(52, 34, 18, 255), width=max(n // 128, 1))
    d.line((b, b, n - b, n - b), fill=(98, 66, 36, 255), width=b)
    for cx in (b // 2, n - b // 2):
        for cy in (b // 2, n - b // 2):
            r = b // 5
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(205, 205, 210, 255))
    hole = Image.new('L', (n, n), 255)
    ImageDraw.Draw(hole).ellipse((n * .56, n * .2, n * .8, n * .44), fill=0)
    p.putalpha(hole.filter(ImageFilter.GaussianBlur(n / 100)))
    return p


def dds(path, im):
    levels, n = [], im.width
    while n >= 4:
        t = tempfile.TemporaryFile()
        im.resize((n, n), Image.Resampling.BOX).save(t, 'DDS', pixel_format='DXT5')
        t.seek(128)
        levels.append(t.read())
        n //= 2
    head = struct.pack('<4s7I44x', b'DDS ', 124, 0xA1007, im.height, im.width, len(levels[0]), 0, len(levels)) + struct.pack('<2I4s5I', 32, 4, b'DXT5', 0, 0, 0, 0, 0) + struct.pack('<5I', 0x401008, 0, 0, 0, 0)
    with open(path, 'wb') as f:
        f.write(head + b''.join(levels))


def dng(path, im):
    """Bayer data of a photo with camera facts, uncompressed 16 bit."""
    im = im.convert('RGB')
    im = im.crop((0, 0, im.width // 2 * 2, im.height // 2 * 2))
    v = (np.asarray(im) / 255.0) ** 2.2
    h, w = v.shape[:2]
    y, x = np.mgrid[0:h, 0:w]
    pick = np.array([[0, 1], [1, 2]])[y % 2, x % 2]
    data = np.rint(np.take_along_axis(v, pick[..., None], 2)[..., 0] * 64000 + 1024).astype('<u2').tobytes()
    text = lambda s: (2, s.encode() + b'\0')
    ratio = [round(r * 10000) & 0xFFFFFFFF for r in (3.2406, -1.5372, -.4986, -.9689, 1.8758, .0415, .0557, -.2040, 1.0570)]
    tags = {254: (4, [0]), 256: (4, [w]), 257: (4, [h]), 258: (3, [16]), 259: (3, [1]), 262: (3, [32803]), 271: text('Kova'), 272: text('Testkamera'), 273: (4, [0]), 274: (3, [1]), 277: (3, [1]), 278: (4, [h]), 279: (4, [len(data)]),
            306: text('2026:10:01 12:00:00'), 33421: (3, [2, 2]), 33422: (1, bytes([0, 1, 1, 2])), 33434: (5, [1, 250]), 33437: (5, [8, 1]), 34855: (3, [100]), 37386: (5, [35, 1]), 50706: (1, bytes([1, 4, 0, 0])), 50708: text('Kova Testkamera'),
            50714: (3, [1024]), 50717: (3, [65024]), 50721: (10, [z for r in ratio for z in (r, 10000)]), 50728: (5, [1, 1, 1, 1, 1, 1]), 50778: (3, [21])}
    size, fmt = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8}, {3: 'H', 4: 'I', 5: 'I', 10: 'I'}
    at, extra, rows = 8 + 2 + 12 * len(tags) + 4, b'', []
    for k, (t, z) in sorted(tags.items()):
        raw = z if isinstance(z, bytes) else struct.pack(f'<{len(z)}{fmt[t]}', *z)
        rows.append([k, t, len(raw) // size[t], raw])
    for r in rows:
        if len(r[3]) > 4:
            r[3], extra = struct.pack('<I', at + len(extra)), extra + r[3] + b'\0' * (len(r[3]) % 2)
    for r in rows:
        if r[0] == 273:
            r[3] = struct.pack('<I', at + len(extra))
    with open(path, 'wb') as f:
        f.write(struct.pack('<2sHIH', b'II', 42, 8, len(rows)) + b''.join(struct.pack('<HHI4s', *r) for r in rows) + b'\0\0\0\0' + extra + data)


def assets(photos, d):
    os.makedirs(d)
    names = sorted(os.listdir(photos))
    photo = Image.open(f'{photos}/{names[len(names) // 4]}').convert('RGB')
    box = crate(512)
    box.save(f'{d}/logo_transparent.png')
    dds(f'{d}/kiste_dxt5.dds', box)
    box.save(f'{d}/kiste.tga')
    px = Image.new('RGBA', (24, 24), (0, 0, 0, 0))
    art = ['  0000000000  ', ' 011111111110 ', '01122111122110', '01123111123110', '01111111111110', '01411111111410', '01144444444110', ' 011111111110 ', '  0000000000  ']
    for y, row in enumerate(art):
        for x, c in enumerate(row):
            if c != ' ':
                px.putpixel((x + 5, y + 7), {'0': (40, 24, 60, 255), '1': (255, 205, 70, 255), '2': (255, 255, 255, 255), '3': (30, 30, 40, 255), '4': (190, 60, 60, 255)}[c])
    px.save(f'{d}/pixel_art.png')
    dng(f'{d}/aufnahme.dng', photo)
    frames = []
    for i in range(24):
        f = Image.new('RGB', (480, 270), (18, 24, 34))
        g = ImageDraw.Draw(f)
        for k in range(8):
            a = 2 * np.pi * (k / 8 + i / 24)
            x, y, r = 240 + 85 * np.cos(a), 135 + 85 * np.sin(a), 8 + 2.2 * k
            g.ellipse((x - r, y - r, x + r, y + r), fill=(28 + 20 * k, 90 + 18 * k, 247 - 12 * k))
        frames.append(f)
    frames[0].save(f'{d}/animation.gif', save_all=True, append_images=frames[1:], duration=60, loop=0)
    ff = ['ffmpeg', '-y', '-loglevel', 'error']
    photo.save(f'{d}/cover.jpg')
    subprocess.run([*ff, '-loop', '1', '-i', f'{d}/cover.jpg', '-vf', 'scale=2560:-2,zoompan=z=1.0+on/900:d=1:s=1280x720:fps=30', '-t', '12', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset', 'veryfast', f'{d}/video.mp4'], check=True)
    subprocess.run([*ff, '-f', 'lavfi', '-i', 'sine=330:d=30', '-i', f'{d}/cover.jpg', '-map', '0', '-map', '1', '-c:v', 'copy', '-disposition:v', 'attached_pic', '-metadata', 'title=Nordlicht', '-metadata', 'artist=Kova', '-metadata', 'album=Testklänge', f'{d}/musik.mp3'], check=True)
    os.remove(f'{d}/cover.jpg')
    with open(f'{d}/beschaedigt.png', 'wb') as f:
        f.write(open(f'{d}/logo_transparent.png', 'rb').read()[:20] + bytes(500))


def over(a):
    """Rests the mouse on the picture, so the inspector shows a pixel."""
    time.sleep(.2)
    x, y, w, h = next(n[5] for n in a.nodes() if n[1] == 'graphic' and n[2].startswith('Bild '))
    a.move(x + w * .52, y + h * .47)


def zoom(a, n):
    over(a)
    x, y, w, h = next(n[5] for n in a.nodes() if n[1] == 'graphic' and n[2].startswith('Bild '))
    for _ in range(n):
        a.wheel(x + w / 2, y + h / 2, 120)


def group(name):
    return lambda a: (a.click('Einstellungen', 'button'), a.click(name, 'listitem'))


# name: (file, settings, size, dpi, steps)
STATES = {
    '01-hauptfenster': ('photo', 'start_view=extended', SIZE, 96, None),
    '02-standardansicht': ('photo', 'start_view=standard', SIZE, 96, None),
    '03-bildinfo': ('photo', 'start_view=standard', SIZE, 96, lambda a: a.key('i', .4)),
    '04-inspektor': ('photo', 'start_view=extended', SIZE, 96, lambda a: (a.click('Inspektor', 'tab'), over(a))),
    '05-filmstreifen': ('photo', 'start_view=standard', SIZE, 96, lambda a: (a.key('t', .4), a.move(700, 850, .8))),
    '06-minimalansicht': ('photo', 'start_view=minimal', SIZE, 96, None),
    '07-vollbild': ('photo', 'start_view=standard', SIZE, 96, lambda a: a.key('f11', 1.6)),
    '08-einstellungen-allgemein': ('photo', 'start_view=extended', SIZE, 96, group('Allgemein')),
    '09-einstellungen-darstellung': ('photo', 'start_view=extended', SIZE, 96, group('Darstellung')),
    '10-einstellungen-performance': ('photo', 'start_view=extended', SIZE, 96, group('Performance')),
    '11-tastenkuerzel': ('photo', 'start_view=extended', SIZE, 96, group('Tastenkürzel')),
    '12-kontextmenue': ('photo', 'start_view=extended', SIZE, 96, lambda a: (over(a), a.rclick(620, 180), a.move(700, 330, .3))),
    '13-hauptmenue': ('photo', 'start_view=extended', SIZE, 96, lambda a: (a.menu('Ansicht'), a.menu('Transparenz'), time.sleep(.2))),
    '14-transparente-png': ('logo_transparent.png', 'start_view=extended', SIZE, 96, None),
    '15-dds-textur': ('kiste_dxt5.dds', 'start_view=extended', SIZE, 96, lambda a: (a.key('f9'), over(a))),
    '16-dds-alpha': ('kiste_dxt5.dds', 'start_view=extended', SIZE, 96, lambda a: (a.key('f9'), a.click('Alphakanal', 'button'), over(a))),
    '17-dds-mips': ('kiste_dxt5.dds', 'start_view=extended', SIZE, 96, lambda a: (a.key('f9'), a.key('dot', .3), a.key('dot', .3), over(a))),
    '18-tga': ('kiste.tga', 'start_view=extended', SIZE, 96, None),
    '19-pixel-art': ('pixel_art.png', 'start_view=extended', SIZE, 96, lambda a: zoom(a, 14)),
    '20-raw': ('aufnahme.dng', 'start_view=extended', SIZE, 96, None),
    '21-gif': ('animation.gif', 'start_view=extended', SIZE, 96, lambda a: time.sleep(.8)),
    '22-video': ('video.mp4', 'start_view=extended', SIZE, 96, lambda a: time.sleep(2)),
    '23-audio': ('musik.mp3', 'start_view=extended', SIZE, 96, lambda a: time.sleep(2)),
    '24-vergleich': ('photo', 'start_view=standard', SIZE, 96, lambda a: (a.click('Vergleichen', 'button'), a.key('right', .5))),
    '25-fehler': ('beschaedigt.png', 'start_view=extended', SIZE, 96, None),
    '26-leer': (None, 'start_view=standard', SIZE, 96, None),
    '27-klein': ('photo', 'start_view=extended\nui_scale=100', (800, 600), 96, None),
    '28-maximiert': ('photo', 'start_view=extended\nui_scale=100', SIZE, 0, lambda a: a.click('Maximieren', 'button', .8)),
    '29-hohe-dpi': ('photo', 'start_view=extended\nui_scale=100', (2160, 1350), 192, None),
    '30-hell': ('photo', 'start_view=extended\ntheme=light\ncanvas=auto', SIZE, 96, None),
}


def take(job):
    name, exe, photos, made, out = job
    file, extra, size, dpi, steps = STATES[name]
    with tempfile.TemporaryDirectory() as t:
        os.makedirs(f'{t}/Kova Image')
        with open(f'{t}/Kova Image/settings.conf', 'w') as f:
            f.write(BASE + extra + '\n')
        names = sorted(os.listdir(photos))
        path = [] if file is None else [f'{photos}/{names[len(names) * 2 // 9]}'] if file == 'photo' else [f'{made}/{file}']
        a = App(exe, *path, data=t, size=size, dpi=dpi)
        try:
            a.size(*size)
            if path:
                a.shows(os.path.basename(path[0]))
            time.sleep(1.2)
            if steps:
                steps(a)
                time.sleep(.3)
            a.shot(f'{out}/{name}.png')
        finally:
            code = a.close()
    return name, code


def main():
    p = argparse.ArgumentParser()
    p.add_argument('photos')
    p.add_argument('out')
    p.add_argument('--exe', default=f'{ROOT}/build/release/kova-image.exe')
    p.add_argument('--only', nargs='*')
    o = p.parse_args()
    made = os.path.join(tempfile.gettempdir(), 'kova-matrix', 'Beispiele')
    shutil.rmtree(made, ignore_errors=True)
    assets(o.photos, made)
    jobs = [(n, o.exe, os.path.abspath(o.photos), made, o.out) for n in STATES if not o.only or n[:2] in o.only]
    with ProcessPoolExecutor(6) as pool:
        for name, code in pool.map(take, jobs):
            print(name, '' if code == 0 else f'exit {code}')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    main()
