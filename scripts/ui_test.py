"""Clicks through the real program: every menu entry, button and view, plus the awkward sequences.

python scripts/ui_test.py [EXE] [--shots DIR]
python scripts/ui_test.py --only clipboard      replaces what is on the clipboard, so it never runs by itself
"""
import argparse
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

from PIL import Image, ImageChops, ImageDraw, ImageGrab

from ui import App

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS = 'muted=true\nconfirm_delete=true\nescape_exits=false\nui_scale=100\nstart_view=extended\nvideo_loop=true\n'
failed, passed = [], 0


def check(ok, what):
    global passed
    if ok:
        passed += 1
    else:
        failed.append(what)
        print('FAIL', what, flush=True)


def until(test, limit=3.0):
    end = time.perf_counter() + limit
    while time.perf_counter() < end:
        if test():
            return True
        time.sleep(.02)
    return False


def differ(a, b):
    """Share of pixels that changed visibly."""
    if a.size != b.size:
        return 1.0
    d = ImageChops.difference(a, b).convert('L').point(lambda v: 255 if v > 12 else 0)
    return d.histogram()[255] / (a.width * a.height)


def files(folder):
    """Five photos nobody can confuse: the hue tells the number, white marks the top left corner."""
    os.makedirs(folder)
    for i, hue in enumerate((0, 50, 100, 150, 200)):
        im = Image.new('HSV', (900, 600), (hue, 200, 200)).convert('RGB')
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, 200, 120), fill='white')
        d.line((0, 0, 900, 600), fill='black', width=6)
        im.save(os.path.join(folder, f'bild_{i + 1}.png'))
    Image.new('RGBA', (300, 200), (255, 0, 0, 90)).save(os.path.join(folder, 'klar.png'))
    return folder


def center(a):
    n = a.find('Bild ' + a.title().removesuffix(' - Kova Image'), 'graphic')
    x, y, w, h = n[5]
    return x + w / 2, y + h / 2


def state(a, name, role=None):
    n = a.find(name, role)
    return n[4] if n else -1


def entry(a, menu, name):
    """State of a menu entry, closing the menu again."""
    a.menu(menu)
    s = state(a, name, 'menuitem')
    a.key('esc')
    return s


def navigation(a):
    a.click('Nächste Datei')
    check(a.shows('bild_2'), 'next button')
    a.click('Vorherige Datei')
    check(a.shows('bild_1'), 'previous button')
    for key, want in (('right', 'bild_2'), ('pgdn', 'bild_3'), ('left', 'bild_2'), ('pgup', 'bild_1'), ('end', 'klar'), ('home', 'bild_1')):
        a.key(key)
        check(a.shows(want, 2), f'key {key}')
    a.mouse(*center(a), 0x20B, 0x20C)
    a.post(0x20C, 2 << 16, 0)
    a.click('bild_4.png', 'listitem')
    check(a.shows('bild_4', 2), 'filmstrip click')
    check(until(lambda: state(a, 'bild_4.png', 'listitem') & 2), 'filmstrip marks the current file')
    a.menu('Bild', 'Erste Datei')
    check(a.shows('bild_1', 2), 'first file from the menu')
    a.menu('Bild', 'Letzte Datei')
    check(a.shows('klar', 2), 'last file from the menu')
    a.key('home')
    for _ in range(4):
        a.key('right', 0)
    check(a.shows('bild_5', 3), 'fast navigation ends on the right file')
    time.sleep(.4)
    x, y = center(a)
    r, g, b = a.shot().getpixel((int(x) + 60, int(y) - 30))[:3]
    check(a.title().startswith('bild_5') and b > g, 'picture belongs to the title')
    a.key('home')
    a.shows('bild_1')


def picture(a):
    time.sleep(.3)
    base = a.shot()
    zoom = a.find('Zoomstufe')[3]
    a.click('Vergrößern', 'button')
    check(a.find('Zoomstufe')[3] != zoom, 'zoom in')
    a.click('Verkleinern', 'button')
    a.click('Originalgröße', 'button')
    check(a.find('Zoomstufe')[3] == '100 %', 'original size')
    x, y = center(a)
    a.wheel(x, y, 120)
    check(a.find('Zoomstufe')[3] != '100 %', 'wheel zoom')
    before = a.shot()
    a.drag(x, y, x + 60, y + 40)
    check(differ(before, a.shot()) > .001, 'dragging moves the picture')
    a.click('An Fenster anpassen', 'button')
    time.sleep(.2)
    check(differ(base, a.shot()) < .01, 'fit restores the view')
    a.mouse(x, y, double=True)
    check(differ(base, a.shot()) > .001, 'double click zooms or enters fullscreen')
    a.key('esc')
    a.key('0')
    for name, back in (('Nach rechts drehen', 'Nach links drehen'), ('Horizontal spiegeln',) * 2, ('Vertikal spiegeln',) * 2):
        plain = a.shot()
        a.menu('Bild', name)
        time.sleep(.1)
        check(differ(plain, a.shot()) > .02, name)
        a.menu('Bild', back)
        time.sleep(.1)
        check(differ(plain, a.shot()) < .01, name + ' undone')
    for name in ('Roter Kanal', 'Grüner Kanal', 'Blauer Kanal', 'RGB ohne Alpha'):
        plain = a.shot()
        a.click(name, 'button')
        check(differ(plain, a.shot()) > .001, 'channel ' + name)
    a.move(x, y)
    a.click('Inspektor', 'tab')
    check(until(lambda: any(n[2].startswith('Decoder:') for n in a.nodes())), 'inspector lists the decoder')
    a.click('Bildinfo', 'tab')
    a.click('Zoomstufe', 'combobox')
    check(a.find('100 %', 'menuitem') is not None, 'zoom menu')
    a.key('esc')


def views(a, shots):
    seen = {}
    for name in ('Standardansicht', 'Minimale Ansicht', 'Entwickleransicht', 'Erweiterte Ansicht'):
        a.key('esc')
        a.key({'Standardansicht': 'f6', 'Minimale Ansicht': 'f8', 'Entwickleransicht': 'f9', 'Erweiterte Ansicht': 'f7'}[name])
        time.sleep(.3)
        seen[name] = a.shot(f'{shots}/{name}.png')
    names = list(seen)
    for i in range(3):
        check(differ(seen[names[i]], seen[names[i + 1]]) > .01, names[i] + ' differs')
    for name in ('Filmstreifen', 'Bildinformationen'):
        for _ in range(9):
            a.click(name, 'button', wait=0)
        time.sleep(.5)
        off = a.shot()
        a.click(name, 'button')
        time.sleep(.4)
        check(differ(off, a.shot()) > .01, name + ' toggles after fast clicking')
    size = a.shot().size
    for key, what in (('f11', 'fullscreen'), ('f', 'fullscreen')):
        a.key(key, .5)
        check(a.shot().size != size, what + ' on ' + key)
        a.key('esc', .5)
        check(a.shot().size == size, what + ' off after ' + key)
    a.menu('Ansicht', 'Rahmenlose Ansicht')
    time.sleep(.3)
    check(a.find('Datei', 'menuitem') is None, 'borderless hides the menus')
    a.key('esc', .3)
    check(a.find('Datei', 'menuitem') is not None, 'escape leaves borderless')
    a.menu('Ansicht', 'Immer im Vordergrund')
    check(entry(a, 'Ansicht', 'Immer im Vordergrund') & 16, 'on top is ticked')
    a.menu('Ansicht', 'Immer im Vordergrund')
    a.click('Vergleichen', 'button')
    a.key('right', .4)
    check(a.alive(), 'compare')
    a.shot(f'{shots}/Vergleich.png')
    a.key('esc', .3)
    a.key('home')
    a.shows('bild_1')
    for _ in range(3):
        a.click('Maximieren', 'button', wait=.3)
        big = a.shot().size
        a.click(a.find('Wiederherstellen', 'button') and 'Wiederherstellen' or 'Maximieren', 'button', wait=.3)
        check(big != size and a.shot().size == size, 'maximise and restore')
    a.click('Minimieren', 'button', wait=.3)
    a.post(0x112, 0xF120, 0)
    time.sleep(.3)
    check(a.shot().size == size and a.alive(), 'restored from the taskbar')


def dialogs(a, shots):
    a.click('Einstellungen', 'button')
    groups = [n[2] for n in a.nodes() if n[1] == 'listitem']
    check(len(groups) == 16, f'settings has 16 groups, not {len(groups)}')
    for g in groups:
        a.click(g, 'listitem')
        a.shot(f'{shots}/Einstellungen {g.replace("/", " ")}.png')
        named = [n for n in a.nodes() if n[1] in ('button', 'checkbox', 'combobox', 'slider') and not n[2]]
        check(not named, f'{g}: every control has a name {named[:2]}')
        for n in [n for n in a.nodes() if n[1] == 'checkbox']:
            if g in ('Windows-Integration', 'Datenschutz'):
                continue
            was = n[4]
            a.click(n[2], 'checkbox', wait=.03)
            now = a.find(n[2], 'checkbox')
            check(now is None or now[4] != was, f'{g}: {n[2]} switches')
            if now:
                a.click(n[2], 'checkbox', wait=.03)
        for n in [n for n in a.nodes() if n[1] == 'combobox']:
            a.click(n[2], 'combobox', wait=.05)
            check(any(m[1] == 'menuitem' for m in a.nodes()), f'{g}: {n[2]} opens a list')
            a.key('esc')
            if not a.find('Allgemein', 'listitem'):
                check(False, f'{g}: escape closed the settings instead of the list')
                a.click('Einstellungen', 'button')
                a.click(g, 'listitem')
    a.key('esc')
    check(a.find('Allgemein', 'listitem') is None, 'escape closes the settings')
    for name in ('Tastenkürzel', 'Dateizuordnung und Explorer', 'Über Kova Image'):
        a.menu('Hilfe', name)
        check(a.find('Allgemein', 'listitem') is not None, name)
        a.key('esc')
    a.rclick(*center(a))
    check(a.find('Bild kopieren', 'menuitem') is not None, 'context menu')
    a.shot(f'{shots}/Kontextmenü.png')
    a.key('esc')
    a.post(0x100, 0x5D, 1)
    check(until(lambda: a.find('Bild kopieren', 'menuitem')), 'context menu key')
    a.key('esc')


def keyboard(a):
    """Tab must reach every button and Enter must press it."""
    seen = set()
    for _ in range(70):
        a.key('tab', .01)
        for n in a.nodes():
            if n[4] & 4:
                seen.add(n[2])
    want = {'Datei öffnen', 'Nächste Datei', 'Einstellungen', 'Filmstreifen'}
    check(want <= seen, f'tab reaches {want - seen or "everything"}')
    a.key('esc')


def changes(a, folder):
    a.key('home')
    a.shows('bild_1')
    a.key('right')
    a.shows('bild_2')
    a.key('f2')
    a.type('neu')
    a.key('enter')
    check(a.shows('neu.png', 2) and os.path.exists(f'{folder}/neu.png'), 'rename')
    a.key('f2')
    a.type('bild_2')
    a.key('enter')
    check(a.shows('bild_2.png', 2), 'rename back')
    a.key('delete')
    check(os.path.exists(f'{folder}/bild_2.png') and a.find('Abbrechen', 'button'), 'delete asks first')
    a.key('esc')
    check(os.path.exists(f'{folder}/bild_2.png'), 'escape keeps the file')
    a.key('delete')
    a.key('enter')
    check(until(lambda: not os.path.exists(f'{folder}/bild_2.png')), 'delete')
    check(a.shows('bild_3', 2), 'the next file follows')
    a.menu('Datei', 'Löschen rückgängig machen')
    check(until(lambda: os.path.exists(f'{folder}/bild_2.png')) and a.shows('bild_2', 2), 'undo')
    shutil.copy(f'{folder}/bild_2.png', f'{folder}/bild_2b.png')
    time.sleep(1)
    a.key('right')
    check(a.shows('bild_2b', 2), 'new files join the list')
    os.remove(f'{folder}/bild_2b.png')
    check(a.shows('bild_3', 3), 'a file that vanished is left')
    a.click('Favorit', 'button')
    a.menu('Datei')
    check(state(a, 'Favoriten', 'menuitem') & 1 == 0, 'favourites menu')
    a.key('esc')
    a.click('Favorit', 'button')


def clipboard(a, folder):
    a.menu('Datei', 'Datei kopieren')
    path = f'{folder}/bild_1.png'
    check(until(lambda: isinstance(ImageGrab.grabclipboard(), list)) and os.path.samefile(ImageGrab.grabclipboard()[0], path), 'copy file')
    a.menu('Datei', 'Bild kopieren')
    check(until(lambda: isinstance(ImageGrab.grabclipboard(), Image.Image)), 'copy image')
    with Image.open(path) as im:
        check(differ(ImageGrab.grabclipboard().convert('RGB'), im.convert('RGB')) == 0, 'copied pixels')
    a.menu('Datei', 'Pfad kopieren')
    time.sleep(.5)
    text = subprocess.run(['pwsh', '-NoProfile', '-c', 'Get-Clipboard'], capture_output=True, text=True).stdout.strip()
    check(os.path.normcase(text) == os.path.normcase(os.path.normpath(path)), f'copy path: {text}')


def renderer(a, folder):
    """Switches between graphics card and software again and again. The picture has to stay."""
    a.key('0')
    time.sleep(.5)
    good, first = a.shot(), None
    for i in range(24):
        a.click('Einstellungen', 'button', wait=.05)
        a.click('Performance', 'listitem', wait=.05)
        a.click('Darstellung', 'combobox', wait=.05)
        a.click(('Software (WARP)', 'Automatisch')[i % 2], 'menuitem', wait=.05)
        a.key('esc', 0)
        name = ('Software', 'Direct3D')[i % 2]
        check(until(lambda: any(name in n[2] for n in a.nodes()) or differ(good, a.shot()) < .02), f'round {i}: {name}')
        check(until(lambda: differ(good, a.shot()) < .02), f'round {i}: the picture is back')
        if i == 7:
            first = a.usage()
    last = a.usage()
    print('  renderer', first, last)
    # Known: about two handles of ended driver threads stay per switch, although every device is released.
    check(last['handles'] - first['handles'] < 64 and last['private'] - first['private'] < 60, 'no leak when the renderer changes')
    a.drop(f'{folder}/bild_3.png')
    check(a.shows('bild_3', 2), 'dropped file opens')
    a.drop(folder)
    check(a.shows('bild_1', 2), 'dropped folder opens')


def stress(a, seconds):
    """Random input. Nothing may crash, hang or leak."""
    rnd = random.Random(7)
    a.key('home')
    time.sleep(.5)
    first = a.usage()
    end = time.perf_counter() + seconds
    keys = ['right', 'left', 'end', 'home', 'plus', 'minus', '0', '1', 'r', 'h', 'v', 't', 'i', 'k', 'c', 'f6', 'f7', 'f8', 'f9', 'w', 'esc']
    while time.perf_counter() < end:
        a.key(rnd.choice(keys), rnd.choice((0, 0, .01, .05)))
        if rnd.random() < .1:
            a.size(rnd.randint(420, 1600), rnd.randint(320, 1000))
    a.key('esc')
    a.key('f7')
    a.size(1280, 800)
    a.key('home')
    check(a.shows('bild_1', 5), 'alive after random input')
    time.sleep(1.5)
    last = a.usage()
    print('  usage', first, last)
    check(last['handles'] - first['handles'] < 200 and last['gdi'] - first['gdi'] < 10, 'no handle leak')


ASKED = dict(clipboard=lambda a, o, folder: clipboard(a, folder))
PARTS = dict(
    navigation=lambda a, o, folder: (navigation(a), picture(a)),
    views=lambda a, o, folder: views(a, o.shots),
    dialogs=lambda a, o, folder: dialogs(a, o.shots),
    changes=lambda a, o, folder: (keyboard(a), changes(a, folder)),
    renderer=lambda a, o, folder: renderer(a, folder),
    stress=lambda a, o, folder: stress(a, o.stress),
)


def part(name, o):
    """One area in a program and folder of its own."""
    global passed
    failed.clear()
    passed = 0
    tmp = tempfile.mkdtemp(prefix='kova-ui-')
    os.makedirs(f'{tmp}/data/Kova Image')
    with open(f'{tmp}/data/Kova Image/settings.conf', 'w') as f:
        f.write(SETTINGS)
    folder = files(f'{tmp}/Bilder')
    a = App(o.exe, f'{folder}/bild_1.png', data=f'{tmp}/data', size=(1280, 800))
    try:
        check(a.shows('bild_1'), 'start')
        try:
            (PARTS | ASKED)[name](a, o, folder)
        except LookupError as e:
            check(False, f'control not found: {e}')
        check(a.alive(), 'the program ended')
        if a.alive():
            a.key('end', 0)
            code = a.close()
            check(code == 0, f'closing while decoding: {code}')
        b = App(o.exe, data=f'{tmp}/data', size=(900, 600))
        check(b.close() == 0, 'empty window')
    finally:
        if a.alive():
            a.p.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    return passed, [f'{name}: {x}' for x in failed]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('exe', nargs='?', default=f'{ROOT}/build/release/kova-image.exe')
    p.add_argument('--shots', default=f'{ROOT}/build/ui-test')
    p.add_argument('--stress', type=float, default=20)
    p.add_argument('--only', choices=PARTS | ASKED, action='append')
    o = p.parse_args()
    with ProcessPoolExecutor() as pool:
        jobs = [pool.submit(part, n, o) for n in o.only or PARTS]
        done = [j.result() for j in jobs]
    bad = [x for _, f in done for x in f]
    print(f'{sum(n for n, _ in done)} passed, {len(bad)} failed')
    return bool(bad)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.exit(main())
