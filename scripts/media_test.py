"""Plays short clips of every container and codec in the real window: right colours, right order, right length.

python scripts/media_test.py WORKDIR [--exe EXE]      needs an ffmpeg with encoders on PATH
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image

from ui import App

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS = 'start_view=extended\nui_scale=100\nmuted=true\nvideo_loop=true\ncanvas=black\nvideo_hardware={}\n'
# These cannot say which matrix they use, so players take BT.601 for small pictures.
UNTAGGED = ('vp8', 'mpeg1', 'mpeg4', 'wmv2')
COLORS = [(200, 40, 40), (40, 180, 40), (40, 40, 200), (200, 200, 60)]
X264, SOFT = ['-c:v', 'libx264', '-pix_fmt'], ['-crf', '12']
VIDEOS = {
    'h264_aac.mp4': [*X264, 'yuv420p', '-c:a', 'aac'],
    'h264_high10.mkv': [*X264, 'yuv420p10le', '-c:a', 'flac'],
    'h264_444.mp4': [*X264, 'yuv444p', '-c:a', 'aac'],
    'h264_turned.mov': [*X264, 'yuv420p', '-c:a', 'alac'],
    'h264_mp3.avi': [*X264, 'yuv420p', '-c:a', 'libmp3lame'],
    'hevc_ac3.mp4': ['-c:v', 'libx265', '-pix_fmt', 'yuv420p', '-tag:v', 'hvc1', '-c:a', 'ac3'],
    'hevc_main10_eac3.mkv': ['-c:v', 'libx265', '-pix_fmt', 'yuv420p10le', '-c:a', 'eac3'],
    'av1_opus.webm': ['-c:v', 'libsvtav1', '-c:a', 'libopus'],
    'av1_10bit.mp4': ['-c:v', 'libsvtav1', '-pix_fmt', 'yuv420p10le', '-c:a', 'aac'],
    'vp8_vorbis.webm': ['-c:v', 'libvpx', '-b:v', '4M', '-c:a', 'libvorbis'],
    'vp9_opus.webm': ['-c:v', 'libvpx-vp9', '-b:v', '4M', '-c:a', 'libopus'],
    'vp9_10bit.mkv': ['-c:v', 'libvpx-vp9', '-b:v', '4M', '-pix_fmt', 'yuv420p10le', '-c:a', 'libopus'],
    'mpeg1.mpg': ['-c:v', 'mpeg1video', '-q:v', '2', '-c:a', 'mp2'],
    'mpeg2.mpeg': ['-c:v', 'mpeg2video', '-q:v', '2', '-c:a', 'mp2', '-f', 'mpeg'],
    'mpeg4.avi': ['-c:v', 'mpeg4', '-q:v', '2', '-c:a', 'libmp3lame'],
    'wmv2.wmv': ['-c:v', 'wmv2', '-q:v', '2', '-c:a', 'wmav2'],
    'prores.mov': ['-c:v', 'prores_ks', '-c:a', 'pcm_s16le'],
    'silent.m4v': [*X264, 'yuv420p', '-an'],
}
AUDIOS = {
    'mp3.mp3': ['libmp3lame'], 'aac.m4a': ['aac'], 'alac.m4a': ['alac'], 'aac.aac': ['aac'], 'pcm16.wav': ['pcm_s16le'], 'float.wav': ['pcm_f32le'],
    'flac.flac': ['flac'], 'wma.wma': ['wmav2'], 'vorbis.ogg': ['libvorbis'], 'opus.opus': ['libopus'], 'book.m4b': ['aac', '-f', 'mp4'],
}


def make(job):
    d, name, args = job
    out = f'{d}/{name}'
    if os.path.exists(out):
        return
    ff = ['ffmpeg', '-y', '-loglevel', 'error']
    tone = ['-f', 'lavfi', '-i', 'sine=440:d=4:r=48000']
    if name in AUDIOS:
        run = [*ff, *tone, '-ac', '2', '-c:a', args[0], *args[1:], '-metadata', 'title=Testton', '-metadata', 'artist=Kova', out]
    else:
        turned = 'turned' in name
        crf = SOFT if args[1] in ('libx264', 'libx265', 'libsvtav1') else []
        raw = out + '.tmp.mov' if turned else out
        matrix = 'smpte170m' if name.startswith(UNTAGGED) else 'bt709'
        run = [*ff, '-framerate', '1/2', '-i', f'{d}/p%d.png', *tone, '-r', '30', '-vf', f'scale=out_color_matrix={matrix}:out_range=tv,format=yuv444p', *args, *crf, '-colorspace', matrix, '-color_primaries', 'bt709', '-color_trc', 'bt709', '-t', '4', raw]
    p = subprocess.run(run, capture_output=True, text=True)
    assert p.returncode == 0, name + p.stderr
    if name not in AUDIOS and 'turned' in name:
        subprocess.run([*ff, '-display_rotation:v:0', '90', '-i', raw, '-c', 'copy', out], check=True)
        os.remove(raw)


def corners(a):
    """The four colours around the middle of the canvas."""
    canvas = max((n for n in a.nodes() if n[1] == 'graphic'), key=lambda n: n[5][2] * n[5][3])[5]
    x, y = canvas[0] + canvas[2] / 2, canvas[1] + canvas[3] / 2
    im = np.asarray(a.shot(), dtype=float)
    return [im[int(y + dy) - 4:int(y + dy) + 4, int(x + dx) - 4:int(x + dx) + 4].mean((0, 1)) for dy in (-60, 60) for dx in (-60, 60)]


def off(got, want):
    return max(np.abs(np.subtract(g, w)).max() for g, w in zip(got, want))


def play(job):
    exe, path, hardware = job
    name = os.path.basename(path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        os.makedirs(f'{t}/Kova Image')
        with open(f'{t}/Kova Image/settings.conf', 'w') as f:
            f.write(SETTINGS.format(str(hardware).lower()))
        a = App(exe, path, data=t, size=(1000, 700))
        try:
            a.shows(name.split('.')[0], 5)
            first = [COLORS[i] for i in ((1, 3, 0, 2) if 'turned' in name else (0, 1, 2, 3))]
            second = first[::-1]
            best, end = [999.0, 999.0], time.perf_counter() + 7
            length = False
            while time.perf_counter() < end:
                length = length or any(n[2] == 'Position' and n[3].endswith(('von 0:04', 'von 0:03')) for n in a.nodes())
                if name in VIDEOS:
                    c = corners(a)
                    best = [min(best[0], off(c, first)), min(best[1], off(c, second))]
                    if length and max(best) < 12:
                        break
                elif length:
                    title = any(n[3] == 'Testton, Kova' for n in a.nodes())
                    if title or name.endswith(('.aac', '.wav')):
                        break
                time.sleep(.05)
            else:
                return f'{name} hardware={hardware}: length {length}, colours off by {best}, {[n[3] for n in a.nodes() if n[2] == "Position" or n[1] == "graphic"]}'
        finally:
            a.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('work')
    p.add_argument('--exe', default=f'{ROOT}/build/release/kova-image.exe')
    o = p.parse_args()
    d = os.path.abspath(o.work)
    os.makedirs(d, exist_ok=True)
    for k in range(2):
        im = np.zeros((240, 320, 3), np.uint8)
        c = COLORS[::-1] if k else COLORS
        im[:120, :160], im[:120, 160:], im[120:, :160], im[120:, 160:] = c
        Image.fromarray(im).save(f'{d}/p{k}.png')
    with ProcessPoolExecutor(6) as pool:
        list(pool.map(make, [(d, n, a) for n, a in (VIDEOS | AUDIOS).items()]))
        jobs = [(o.exe, f'{d}/{n}', h) for n in VIDEOS for h in (True, False)] + [(o.exe, f'{d}/{n}', False) for n in AUDIOS]
        bad = [b for b in pool.map(play, jobs) if b]
    print(*bad, sep='\n')
    print(f'{len(jobs) - len(bad)} / {len(jobs)} clips played right')
    return bool(bad)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.exit(main())
