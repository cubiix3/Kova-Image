"""Drives a running Kova Image window through window messages and IAccessible, without moving the real mouse."""
import ctypes as c
import os
import struct
import subprocess
import time
import uuid
from ctypes import wintypes as w

from PIL import Image

user = c.WinDLL('user32', use_last_error=True)
gdi = c.windll.gdi32
user.SetProcessDpiAwarenessContext(c.c_void_p(-4))
user.SendMessageW.argtypes = user.PostMessageW.argtypes = [w.HWND, w.UINT, c.c_size_t, c.c_ssize_t]
IID = (c.c_byte * 16).from_buffer_copy(uuid.UUID('618736e0-3c3d-11cf-810c-00aa00389b71').bytes_le)
KEYS = dict(left=0x25, up=0x26, right=0x27, down=0x28, home=0x24, end=0x23, esc=27, enter=13, tab=9, space=32, delete=0x2E, back=8, pgup=0x21, pgdn=0x22, comma=0xBC, dot=0xBE, plus=0xBB, minus=0xBD, **{f'f{i}': 0x6F + i for i in range(1, 13)})
ROLES = {10: 'client', 12: 'menuitem', 34: 'listitem', 37: 'tab', 40: 'graphic', 41: 'text', 42: 'edit', 43: 'button', 44: 'checkbox', 46: 'combobox', 51: 'slider'}


class Variant(c.Structure):
    _fields_ = [('vt', c.c_ulonglong), ('v', c.c_longlong), ('x', c.c_longlong)]


class Memory(c.Structure):
    _fields_ = [('cb', w.DWORD), ('faults', w.DWORD)] + [(n, c.c_size_t) for n in ('peak', 'ws', 'a', 'b', 'c', 'd', 'e', 'f', 'private')]


def grab(h):
    """The window's own pixels, even when other windows cover it."""
    r, f, o = w.RECT(), w.RECT(), w.POINT(0, 0)
    user.GetClientRect(h, c.byref(r))
    user.GetWindowRect(h, c.byref(f))
    user.ClientToScreen(h, c.byref(o))
    fw, fh = f.right - f.left, f.bottom - f.top
    dc = user.GetDC(0)
    mem = gdi.CreateCompatibleDC(dc)
    bmp = gdi.CreateCompatibleBitmap(dc, fw, fh)
    gdi.SelectObject(mem, bmp)
    user.PrintWindow(h, mem, 2)
    head = (w.DWORD * 10)(40, fw, (-fh) & 0xFFFFFFFF, 1 | 32 << 16)
    buf = c.create_string_buffer(fw * fh * 4)
    gdi.GetDIBits(mem, bmp, 0, fh, buf, head, 0)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(mem)
    user.ReleaseDC(0, dc)
    im = Image.frombuffer('RGB', (fw, fh), buf.raw, 'raw', 'BGRX', 0, 1)
    x, y = o.x - f.left, o.y - f.top
    return im.crop((x, y, x + r.right, y + r.bottom))


def corner():
    """Top left of a screen that is not the main one, so tests stay out of the way. The main one if it is alone."""
    found = [(0, 0)]

    @c.WINFUNCTYPE(c.c_int, w.HMONITOR, w.HDC, c.POINTER(w.RECT), w.LPARAM)
    def each(_h, _dc, r, _l):
        if (r[0].left, r[0].top) != (0, 0):
            found.append((r[0].left, r[0].top))
        return 1
    user.EnumDisplayMonitors(None, None, each, 0)
    return found[-1]


class App:
    def __init__(self, exe, *files, data, args=(), size=None, dpi=96, settle=.15):
        """`data` replaces LOCALAPPDATA, so tests never touch the user's settings."""
        env = dict(os.environ, LOCALAPPDATA=os.path.abspath(data))
        self.at = corner()
        conf = f'{data}/Kova Image/settings.conf'
        os.makedirs(os.path.dirname(conf), exist_ok=True)
        old = open(conf, encoding='utf8').read().splitlines() if os.path.exists(conf) else []
        cw, ch = size or (1280, 820)
        with open(conf, 'w', encoding='utf8') as f:
            f.write('\n'.join([x for x in old if not x.startswith(('state.window', 'remember_window'))] + ['remember_window=true', f'state.window={self.at[0]},{self.at[1]},{cw + 16},{ch + 39},0', '']))
        self.started = time.perf_counter()
        self.p = subprocess.Popen([os.path.abspath(exe), *([f'--dpi={dpi}'] if dpi else []), *args, *map(os.path.abspath, files)], env=env, startupinfo=subprocess.STARTUPINFO(dwFlags=1, wShowWindow=4))
        self.h = self._find()
        self.window_ms = (time.perf_counter() - self.started) * 1000
        self.acc = None
        if size:
            self.size(*size, settle)
        self.keys = 0

    def _find(self):
        found = []

        @c.WINFUNCTYPE(c.c_bool, w.HWND, w.LPARAM)
        def each(h, _):
            pid = w.DWORD()
            user.GetWindowThreadProcessId(h, c.byref(pid))
            r = w.RECT()
            user.GetWindowRect(h, c.byref(r))
            # Helper windows are small.
            if pid.value == self.p.pid and user.IsWindowVisible(h) and r.right - r.left > 300:
                found.append(h)
            return True
        while time.perf_counter() - self.started < 8:
            user.EnumWindows(each, 0)
            if found:
                return found[0]
            if self.p.poll() is not None:
                raise RuntimeError(f'exited with {self.p.returncode}')
            time.sleep(.003)
        self.p.kill()
        raise RuntimeError('no window')

    # Window

    def size(self, cw, ch, settle=.15):
        r, f = w.RECT(), w.RECT()
        user.GetClientRect(self.h, c.byref(r))
        user.GetWindowRect(self.h, c.byref(f))
        user.SetWindowPos(self.h, 0, *self.at, cw + f.right - f.left - r.right, ch + f.bottom - f.top - r.bottom, 0x14)
        time.sleep(settle)

    def title(self):
        b = c.create_unicode_buffer(600)
        user.GetWindowTextW(self.h, b, 600)
        return b.value

    def shows(self, name, limit=10.0):
        end = time.perf_counter() + limit
        while time.perf_counter() < end:
            if self.title().startswith(name):
                return True
            time.sleep(.004)
        return False

    def shot(self, path=None):
        im = grab(self.h)
        if path:
            os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
            im.save(path)
        return im

    def alive(self):
        return self.p.poll() is None

    def close(self, limit=5):
        user.PostMessageW(self.h, 0x10, 0, 0)
        try:
            return self.p.wait(limit)
        except subprocess.TimeoutExpired:
            self.p.kill()
            return 'hang'

    def usage(self):
        m = Memory()
        c.windll.psapi.GetProcessMemoryInfo(int(self.p._handle), c.byref(m), c.sizeof(m))
        n = w.DWORD()
        c.windll.kernel32.GetProcessHandleCount(int(self.p._handle), c.byref(n))
        return dict(private=m.private / 1048576, ws=m.ws / 1048576, handles=n.value, gdi=user.GetGuiResources(int(self.p._handle), 0))

    # Input

    def post(self, m, a, b):
        user.PostMessageW(self.h, m, a, b)

    def key(self, name, wait=.06):
        k = KEYS.get(name) or ord(name.upper())
        scan = 1 | user.MapVirtualKeyW(k, 0) << 16
        self.post(0x100, k, scan)
        self.post(0x101, k, scan)
        time.sleep(wait)

    def type(self, text):
        for ch in text:
            self.post(0x102, ord(ch), 1)
        time.sleep(.06)

    def mouse(self, x, y, down=0x201, up=0x202, double=False, wait=.08):
        at = int(y) << 16 | int(x) & 0xFFFF
        self.post(0x200, 0, at)
        if down:
            self.post(down, 1, at)
            self.post(up, 0, at)
        if double:
            self.post(0x203, 1, at)
            self.post(up, 0, at)
        time.sleep(wait)

    def move(self, x, y, wait=.05):
        self.mouse(x, y, 0, 0, wait=wait)

    def rclick(self, x, y):
        self.mouse(x, y, 0x204, 0x205)

    def drag(self, x, y, x2, y2, steps=6):
        self.post(0x200, 0, int(y) << 16 | int(x))
        self.post(0x201, 1, int(y) << 16 | int(x))
        for i in range(1, steps + 1):
            self.post(0x200, 1, int(y + (y2 - y) * i / steps) << 16 | int(x + (x2 - x) * i / steps) & 0xFFFF)
            time.sleep(.01)
        self.post(0x202, 0, int(y2) << 16 | int(x2) & 0xFFFF)
        time.sleep(.08)

    def wheel(self, x, y, d, wait=.05):
        o = w.POINT(int(x), int(y))
        user.ClientToScreen(self.h, c.byref(o))
        self.post(0x20A, (d & 0xFFFF) << 16, (o.y << 16) | (o.x & 0xFFFF))
        time.sleep(wait)

    # Accessibility tree

    def _call(self, i, *args):
        if not self.acc:
            c.windll.ole32.CoInitialize(None)
            p = c.c_void_p()
            if c.windll.oleacc.AccessibleObjectFromWindow(c.c_void_p(self.h), 0xFFFFFFFC, IID, c.byref(p)):
                raise RuntimeError('no accessible object')
            self.acc = p
        table = c.cast(c.cast(self.acc, c.POINTER(c.c_void_p))[0], c.POINTER(c.c_void_p))
        return c.WINFUNCTYPE(c.c_long, c.c_void_p, *[c.c_void_p] * len(args))(table[i])(self.acc, *args)

    def nodes(self):
        """Every control: (id, role, name, value, state, (x, y, w, h)) with client coordinates."""
        n = c.c_long()
        self._call(8, c.byref(n))
        o = w.POINT(0, 0)
        user.ClientToScreen(self.h, c.byref(o))
        out = []
        for i in range(1, n.value + 1):
            v = Variant(3, i)
            name, value, role, state = c.c_wchar_p(), c.c_wchar_p(), Variant(), Variant()
            self._call(10, c.byref(v), c.byref(name))
            self._call(11, c.byref(v), c.byref(value))
            self._call(13, c.byref(v), c.byref(role))
            self._call(14, c.byref(v), c.byref(state))
            b = [c.c_long() for _ in range(4)]
            self._call(22, *[c.byref(z) for z in b], c.byref(v))
            out.append((i, ROLES.get(role.v, role.v), name.value or '', value.value or '', state.v, (b[0].value - o.x, b[1].value - o.y, b[2].value, b[3].value)))
        return out

    def find(self, name, role=None):
        for n in self.nodes():
            if n[2] == name and (role is None or n[1] == role):
                return n
        return None

    def click(self, name, role=None, wait=.12):
        end = time.perf_counter() + 1
        while not (n := self.find(name, role)):
            if time.perf_counter() > end:
                raise LookupError(name)
            time.sleep(.02)
        x, y, cw, ch = n[5]
        self.mouse(x + cw / 2, y + ch / 2, wait=wait)
        return n

    def drop(self, *paths):
        """Files dropped from the Explorer. Windows carries this message to the other process."""
        k = c.windll.kernel32
        k.GlobalAlloc.restype = k.GlobalLock.restype = c.c_void_p
        k.GlobalAlloc.argtypes = [w.UINT, c.c_size_t]
        k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = [c.c_void_p]
        data = struct.pack('<5I', 20, 0, 0, 0, 1) + ('\0'.join(map(os.path.abspath, paths)) + '\0\0').encode('utf-16le')
        m = k.GlobalAlloc(0x42, len(data))
        c.memmove(k.GlobalLock(m), data, len(data))
        k.GlobalUnlock(m)
        self.post(0x233, m, 0)

    def menu(self, *path):
        for name in path:
            self.click(name, 'menuitem')
