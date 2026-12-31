"""Measures start, image switching, frame times and resource use of a Kova Image executable from the outside.

    python scripts/bench.py EXE WORKDIR [--runs N] [--view minimal|full] [--label NAME]

Uses generated pictures only. Version 0.3 works too, but without frame times (it has no --measure).
Run it alone: a second program that uses the processor or the graphics card spoils the numbers.
"""
import argparse
import ctypes
import json
import os
import statistics
import subprocess
import sys
import time
from ctypes import wintypes as w

import numpy as np
from PIL import Image

from ui import App

u, k, g, p = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.WinDLL('gdi32'), ctypes.windll.psapi
u.GetDC.restype = ctypes.c_void_p
g.GetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
k.OpenProcess.restype = k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
COLORS = [(200, 40, 40), (40, 200, 40), (40, 40, 200), (200, 200, 40), (200, 40, 200), (40, 200, 200), (230, 130, 30), (120, 60, 180)]


class Process(ctypes.Structure):
    _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t), ('mod', w.DWORD), ('threads', w.DWORD), ('ppid', w.DWORD), ('pri', w.LONG), ('flags', w.DWORD), ('name', ctypes.c_char * 260)]


class Memory(ctypes.Structure):
    _fields_ = [('cb', w.DWORD), ('faults', w.DWORD)] + [(n, ctypes.c_size_t) for n in ('peak_ws', 'ws', 'a', 'b', 'c', 'd', 'pagefile', 'peak_pagefile', 'private')]


def tree(pid):
    snap = ctypes.c_void_p(k.CreateToolhelp32Snapshot(2, 0))
    e = Process(size=ctypes.sizeof(Process))
    rows, ok = [], k.Process32First(snap, ctypes.byref(e))
    while ok:
        rows.append((e.pid, e.ppid, e.threads))
        ok = k.Process32Next(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    found = {pid}
    for _ in range(3):
        found |= {a for a, b, _ in rows if b in found}
    return [(a, t) for a, _, t in rows if a in found]


def usage(pid):
    """Sums of the program and its helper processes."""
    total = dict(processes=0, threads=0, handles=0, gdi=0, working_set=0, private=0, cpu_ms=0.0)
    for q, threads in tree(pid):
        h = ctypes.c_void_p(k.OpenProcess(0x1000 | 0x400, False, q))
        if not h.value:
            continue
        n = w.DWORD()
        k.GetProcessHandleCount(h, ctypes.byref(n))
        m = Memory(cb=ctypes.sizeof(Memory))
        p.GetProcessMemoryInfo(h, ctypes.byref(m), m.cb)
        t = [w.FILETIME() for _ in range(4)]
        k.GetProcessTimes(h, *[ctypes.byref(x) for x in t])
        total['processes'] += 1
        total['threads'] += threads
        total['handles'] += n.value
        total['gdi'] += u.GetGuiResources(h, 0)
        total['working_set'] += m.ws
        total['private'] += m.private
        total['cpu_ms'] += sum((x.dwHighDateTime << 32 | x.dwLowDateTime) for x in t[2:]) / 1e4
        k.CloseHandle(h)
    return total


def graphics(pid):
    """Dedicated and shared graphics memory in MB and the load of the busiest engine in percent, over one second."""
    ids = '|'.join(f'pid_{q}_' for q, _ in tree(pid))
    code = ("$s=(Get-Counter '\\GPU Process Memory(*)\\Dedicated Usage','\\GPU Process Memory(*)\\Shared Usage','\\GPU Engine(*)\\Utilization Percentage' -SampleInterval 1 -MaxSamples 1).CounterSamples"
            f" | ? InstanceName -match '{ids}';"
            "$f={param($n)($s | ? Path -like \"*$n\" | measure CookedValue -Sum).Sum};"
            "\"$([int]((& $f 'dedicated usage')/1MB)) $([int]((& $f 'shared usage')/1MB)) $([math]::Round(($s | ? Path -like '*percentage' | measure CookedValue -Maximum).Maximum,2).ToString([cultureinfo]::InvariantCulture))\"")
    out = subprocess.run(['powershell', '-NoProfile', '-Command', code.replace("'\\GPU", "'\\GPU")], capture_output=True, text=True).stdout.split()
    return dict(dedicated_mb=int(out[0]), shared_mb=int(out[1]), engine_percent=float(out[2])) if len(out) == 3 else None


def summary(v):
    v = sorted(x for x in v if x is not None)
    if not v:
        return None
    at = lambda q: round(v[min(len(v) - 1, int(len(v) * q))], 2)
    return dict(n=len(v), median=round(statistics.median(v), 2), p95=at(.95), p99=at(.99), max=round(v[-1], 2))


class Bench(App):
    """A window that stays on top of its screen, so that single screen pixels tell what is visible."""

    def __init__(self, *a, **o):
        super().__init__(*a, **o, settle=0)
        u.SetWindowPos(self.h, -1, *self.at, 0, 0, 0x11)
        r = w.RECT()
        u.GetWindowRect(self.h, ctypes.byref(r))
        self.spot = (r.left + r.right) // 2 - 260, (r.top + r.bottom) // 2 - 40
        self.dc = ctypes.c_void_p(u.GetDC(None))

    def wait(self, rgb, limit=2.0):
        t = time.perf_counter()
        while time.perf_counter() - t < limit:
            c = g.GetPixel(self.dc, *self.spot)
            if all(abs((c >> s & 255) - v) < 14 for s, v in zip((0, 8, 16), rgb)):
                return (time.perf_counter() - t) * 1000
        return None


def main():
    a = argparse.ArgumentParser()
    a.add_argument('exe')
    a.add_argument('work')
    a.add_argument('--runs', type=int, default=12)
    a.add_argument('--view', default='full')
    a.add_argument('--label', default='')
    o = a.parse_args()
    new = os.path.exists(f'{os.path.dirname(os.path.abspath(o.exe))}/codecs')
    folder, data = f'{o.work}/nav', f'{o.work}/data-{o.view}'
    os.makedirs(folder, exist_ok=True)
    os.makedirs(f'{data}/Kova Image', exist_ok=True)
    if new:
        with open(f'{data}/Kova Image/settings.conf', 'w') as f:
            f.write(f'start_view={"minimal" if o.view == "minimal" else "last"}\nstate.view=0,{int(o.view == "full")},0,{int(o.view == "full")}\nenlarge=true\n')
    names = []
    for i in range(24):
        names.append(f'{folder}/bild{i:02}.png')
        if not os.path.exists(names[-1]):
            Image.fromarray(np.full((1080, 1920, 3), COLORS[i % 8], np.uint8)).save(names[-1])
    open_ = lambda *args: Bench(o.exe, names[0], data=data, size=(1672, 941), dpi=96 if new else None, args=args)
    res = dict(label=o.label, view=o.view, exe_bytes=os.path.getsize(o.exe))
    shown, pixel = [], []
    for _ in range(o.runs + 1):
        b = open_()
        shown.append(b.window_ms)
        if b.wait(COLORS[0], 3) is not None:
            pixel.append((time.perf_counter() - b.started) * 1000)
        b.close()
    # The first start also pays for the virus scanner.
    res["window_visible_ms"], res["first_image_ms"] = summary(shown[1:]), summary(pixel[1:])

    log = os.path.abspath(f'{o.work}/log')
    b = open_(*([f'--measure={log}'] if new else []))
    b.wait(COLORS[0], 3)
    time.sleep(2)
    spans = {}

    def span(name, act, times=1, rest=.5):
        t = time.perf_counter()
        for i in range(times):
            act(i)
        spans[name] = (t, time.perf_counter())
        time.sleep(rest)

    res['after_start'] = usage(b.p.pid)
    before = usage(b.p.pid)['cpu_ms']
    time.sleep(4)
    res['idle_cpu_percent_one_core'] = round((usage(b.p.pid)['cpu_ms'] - before) / 40, 3)
    res['graphics_idle'] = graphics(b.p.pid)
    ahead, back = [], []

    def step(key, i, into):
        b.key(key, 0)
        into.append(b.wait(COLORS[i % 8]))
        time.sleep(.12)

    span('next', lambda i: step('right', i + 1, ahead), 23)
    span('previous', lambda i: step('left', 22 - i, back), 22)
    res['next_image_ms'], res['previous_image_ms'] = summary(ahead), summary(back)
    t = time.perf_counter()
    for _ in range(22):
        b.key('right', 0)
    b.wait(COLORS[23 % 8])
    res['burst_22_next_ms'] = round((time.perf_counter() - t) * 1000, 1)
    time.sleep(.5)
    if new:
        span('zoom', lambda i: b.wheel(500, 400, 120 if i % 40 < 20 else -120, .012), 120)
        span('pan', lambda i: b.drag(400, 400, 600 - i % 2 * 400, 500, 12), 6)
        if o.view == 'full':
            span('filmstrip', lambda i: b.wheel(600, 850, 120 if i % 40 < 20 else -120, .012), 120)
        span('sidebar', lambda i: b.key('i', .22), 8)
        span('open settings', lambda i: (b.click('Einstellungen', 'button', .25), b.key('esc', .2)), 5)
        rect = w.RECT()
        u.GetWindowRect(b.h, ctypes.byref(rect))
        cw, ch = rect.right - rect.left, rect.bottom - rect.top
        span('resize', lambda i: (u.SetWindowPos(b.h, 0, 0, 0, cw - abs(60 - i) * 8, ch - abs(60 - i) * 4, 0x16), time.sleep(.012)), 120)
    time.sleep(1)
    res['after_all'] = usage(b.p.pid)
    b.close()
    if new:
        with open(f'{log}/frames.tsv') as f:
            frames = [tuple(map(int, x.split())) for x in f]
        res['frames'] = {}
        for name, (t0, t1) in spans.items():
            v = [(s / 1e6, d / 1000) for s, d in frames if t0 <= s / 1e6 <= t1 + .3]
            gaps = [(y[0] - x[0]) * 1000 for x, y in zip(v, v[1:]) if y[0] - x[0] < .05]
            res['frames'][name] = dict(work_ms=summary([d for _, d in v]), gap_ms=summary(gaps))
    print(json.dumps(res, indent=1))


if __name__ == '__main__':
    main()
