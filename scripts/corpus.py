"""Writes a corpus of small valid image files with independent reference pixels.

    python scripts/corpus.py OUT [family ...]

Every entry of OUT/manifest.json names the file, the request (mip, face, page, side), the expected
size, a reference PNG and a tolerance. References come from the generator's own pixels or from Pillow,
never from Kova's decoders.
"""
import ctypes, io, json, math, os, shutil, struct, subprocess, sys, tempfile, zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
from PIL import Image, ImageCms

sys.path.insert(0, str(Path(__file__).parent))
RNG = np.random.default_rng(20261231)
FAMILIES = {}
TEMP = tempfile.mkdtemp(prefix="corpus") if __name__ != "__main__" else ""
ICC_SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def family(f):
    FAMILIES[f.__name__[2:]] = f
    return f


class Corpus:
    def __init__(self, out):
        self.out = Path(out)
        self.items = []
        self.seen = set()
        self.skipped = []
        (self.out / "ref").mkdir(parents=True, exist_ok=True)

    def add(self, fam, name, data, ref, tol=1.0, peak=None, source="generator", **want):
        """`ref` is RGBA, RGB or grey, 8 bit. `tol` is the mean error, `peak` the 99th percentile."""
        ref = rgba(ref)
        d = self.out / fam
        d.mkdir(exist_ok=True)
        path = d / name
        if isinstance(data, (bytes, bytearray)):
            path.write_bytes(data)
        key = (fam, name, json.dumps(want, sort_keys=True))
        assert key not in self.seen, key
        self.seen.add(key)
        i = len(self.items)
        rp = f"ref/{fam}_{i}.png"
        Image.fromarray(ref, "RGBA").save(self.out / rp, compress_level=1)
        self.items.append(dict(file=f"{fam}/{name}", family=fam, variant=path.stem, width=ref.shape[1], height=ref.shape[0],
                               reference=rp, tolerance=tol, peak=peak if peak is not None else max(3 * tol, 2), source=source, **want))


def rgba(a):
    a = np.asarray(a)
    if a.dtype != np.uint8:
        a = np.clip(np.rint(a), 0, 255).astype(np.uint8)
    if a.ndim == 2:
        a = np.dstack([a, a, a])
    if a.shape[2] == 1:
        a = np.dstack([a[..., 0]] * 3)
    if a.shape[2] == 2:
        a = np.dstack([a[..., 0], a[..., 0], a[..., 0], a[..., 1]])
    if a.shape[2] == 3:
        a = np.dstack([a, np.full(a.shape[:2], 255, np.uint8)])
    return a


def picture(w, h, seed=0, alpha=False):
    """Smooth ramps, one hard edged box and a disc: enough to expose swaps, flips and wrong strides."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    u, v = x / max(w - 1, 1), y / max(h - 1, 1)
    p = seed * 0.7
    r = 0.5 + 0.5 * np.sin(p + 2.6 * u)
    g = 0.5 + 0.5 * np.sin(p * 1.7 + 2.9 * v + 1)
    b = 0.5 + 0.5 * np.cos(p * 0.6 + 2.2 * (u + v))
    box = (u > 0.12) & (u < 0.4) & (v > 0.15) & (v < 0.45)
    disc = (u - 0.72) ** 2 + (v - 0.65) ** 2 < 0.04
    r = np.where(box, 0.95, np.where(disc, 0.1, r))
    g = np.where(box, 0.15, np.where(disc, 0.75, g))
    b = np.where(box, 0.1, np.where(disc, 0.9, b))
    out = [r, g, b]
    if alpha:
        out.append(np.clip(0.15 + 1.1 * u * (0.4 + 0.6 * v), 0, 1))
    return np.rint(np.dstack(out) * 255).astype(np.uint8)


def grey(a):
    a = a.astype(np.float64)
    return np.rint(a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114).astype(np.uint8)


def quant(a, bits):
    """8 bit values to `bits` and what a decoder has to show for them."""
    top = (1 << bits) - 1
    q = np.rint(np.asarray(a, np.float64) * top / 255).astype(np.uint32)
    return q, np.rint(q * 255.0 / top).astype(np.uint8)


def srgb(x):
    x = np.clip(x, 0, None)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(np.maximum(x, 1e-9), 1 / 2.4) - 0.055)


def tone(x, knee=0.85):
    """The viewer's presentation of linear light: a soft roll-off above the knee when
    anything is brighter than white, then sRGB."""
    x = np.nan_to_num(np.clip(np.asarray(x, np.float64), 0, 1e30))
    if knee == 0.85 and x.max(initial=0) <= 1.002:
        return np.rint(srgb(x) * 255).clip(0, 255)
    room = 1 - knee
    y = np.where(x <= knee, x, knee + room * (x - knee) / np.maximum((x - knee) + room, 1e-9))
    return np.rint(srgb(y) * 255).clip(0, 255)


def linear(a):
    a = np.asarray(a, np.float64) / 255
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


# ---------------------------------------------------------------- DDS

def dds_head(w, h, mips=1, pf=None, dxgi=None, caps2=0, depth=0, layers=1, misc=0, dim=3, flags=None, pitch=0, alpha=0):
    pf = pf or struct.pack("<II4sIIIII", 32, 4, b"DX10", 0, 0, 0, 0, 0)
    f = flags if flags is not None else 0x1007 | (0x20000 if mips > 1 else 0) | (0x800000 if depth else 0)
    s = b"DDS " + struct.pack("<7I", 124, f, h, w, pitch, depth, mips) + bytes(44) + pf + struct.pack("<5I", 0x1000 | (0x400008 if mips > 1 else 0), caps2, 0, 0, 0)
    if dxgi is not None:
        s += struct.pack("<5I", dxgi, dim, misc, layers, alpha)
    return s


def fourcc(c):
    return struct.pack("<II4sIIIII", 32, 4, c if isinstance(c, bytes) else struct.pack("<I", c), 0, 0, 0, 0, 0)


def maskpf(flags, bits, r, g, b, a):
    return struct.pack("<IIIIIIII", 32, flags, 0, bits, r, g, b, a)


def pil_dds(data):
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))


def block_bytes(n, w, h, size):
    """Random blocks: every bit pattern is legal in BC1 to BC5 and hits all their modes."""
    c = ((w + 3) // 4) * ((h + 3) // 4)
    return RNG.integers(0, 256, c * size, dtype=np.uint8).tobytes()


def bc7_blocks(w, h, mode=None):
    c = ((w + 3) // 4) * ((h + 3) // 4)
    a = RNG.integers(0, 256, (c, 16), dtype=np.uint8)
    for i in range(c):
        m = i % 8 if mode is None else mode
        a[i, 0] = (int(a[i, 0]) & ~((2 << m) - 1) & 255) | (1 << m)
    return a.tobytes()


def bc4_decode(raw, w, h, signed, step=8, off=0):
    """Reference decoder for one BC4 channel from the format description."""
    bw, bh = (w + 3) // 4, (h + 3) // 4
    out = np.zeros((bh * 4, bw * 4))
    for i in range(bw * bh):
        b = raw[i * step + off:i * step + off + 8]
        e0, e1 = b[0], b[1]
        if signed:
            e0, e1 = [max(-127, x - 256 if x > 127 else x) for x in (e0, e1)]
        p = [e0, e1]
        if e0 > e1:
            p += [((7 - k) * e0 + k * e1) / 7 for k in range(1, 7)]
        else:
            p += [((5 - k) * e0 + k * e1) / 5 for k in range(1, 5)] + ([-127, 127] if signed else [0, 255])
        bits = int.from_bytes(b[2:], "little")
        for k in range(16):
            out[i // bw * 4 + k // 4, i % bw * 4 + k % 4] = p[(bits >> (3 * k)) & 7]
    out = out[:h, :w]
    return out * 127.5 / 127 + 127.5 if signed else out


@family
def g_dds(c):
    sizes = [(64, 48), (61, 37), (4, 4), (1, 1), (3, 130), (257, 9)]
    # Block formats with the reference from Pillow's own decoders.
    for w, h in sizes:
        for name, size, dx, cc in [("bc1", 8, 71, b"DXT1"), ("bc2", 16, 74, b"DXT3"), ("bc3", 16, 77, b"DXT5")]:
            body = block_bytes(0, w, h, size)
            old = dds_head(w, h, pf=fourcc(cc)) + body
            c.add("dds", f"{name}_{w}x{h}_fourcc.dds", old, pil_dds(old), 1.0, 3, "Pillow")
            new = dds_head(w, h, dxgi=dx) + body
            c.add("dds", f"{name}_{w}x{h}_dx10.dds", new, pil_dds(old), 1.0, 3, "Pillow")
        body = bc7_blocks(w, h)
        f = dds_head(w, h, dxgi=98) + body
        c.add("dds", f"bc7_{w}x{h}.dds", f, pil_dds(f), 1.0, 2, "Pillow")
        for signed, dx, cc in [(False, 80, b"ATI1"), (True, 81, b"BC4S")]:
            body = block_bytes(0, w, h, 8)
            ref = bc4_decode(body, w, h, signed)
            c.add("dds", f"bc4{'s' if signed else 'u'}_{w}x{h}.dds", dds_head(w, h, dxgi=dx) + body, ref, 1.0, 2, "format description")
            c.add("dds", f"bc4{'s' if signed else 'u'}_{w}x{h}_fourcc.dds", dds_head(w, h, pf=fourcc(cc)) + body, ref, 1.0, 2, "format description")
        for signed, dx, cc in [(False, 83, b"ATI2"), (True, 84, b"BC5S")]:
            body = block_bytes(0, w, h, 16)
            ref = np.dstack([bc4_decode(body, w, h, signed, 16, 0), bc4_decode(body, w, h, signed, 16, 8), np.zeros((h, w))])
            c.add("dds", f"bc5{'s' if signed else 'u'}_{w}x{h}.dds", dds_head(w, h, dxgi=dx) + body, ref, 1.0, 2, "format description")
            c.add("dds", f"bc5{'s' if signed else 'u'}_{w}x{h}_fourcc.dds", dds_head(w, h, pf=fourcc(cc)) + body, ref, 1.0, 2, "format description")
    for m in range(8):
        f = dds_head(32, 32, dxgi=99) + bc7_blocks(32, 32, m)
        c.add("dds", f"bc7_mode{m}_srgb.dds", f, pil_dds(f), 1.0, 2, "Pillow")
    # BC6H: a single colour per block in mode 11 (10 bit end points without deltas) has a known value.
    for signed, dx in [(False, 95), (True, 96)]:
        w, h = 32, 16
        body, ref = b"", np.zeros((4, 8, 3))
        for i in range(32):
            q = RNG.integers(1, 500 if signed else 600, 3)
            v = 3
            for k in range(3):
                v |= int(q[k]) << (5 + 10 * k)
                v |= int(q[k]) << (35 + 10 * k)
            body += v.to_bytes(16, "little")
            for k in range(3):
                if signed:
                    unq = ((int(q[k]) << 15) + 0x4000) >> 9
                    half = (unq * 31) >> 5
                else:
                    unq = ((int(q[k]) << 16) + 0x8000) >> 10
                    half = (unq * 31) >> 6
                ref[i // 8, i % 8, k] = np.array([half], np.uint16).view(np.float16)[0]
        ref = np.kron(tone(ref), np.ones((4, 4, 1)))
        c.add("dds", f"bc6h_{'sf16' if signed else 'uf16'}.dds", dds_head(w, h, dxgi=dx) + body, ref, 1.0, 3)
    # Plain layouts, quantised here.
    dds_plain(c)
    dds_legacy(c)
    dds_structure(c)


def pack_fields(a, bits, shifts, dtype):
    """Quantises channels to `bits` and packs them at `shifts`. Returns bytes and the shown value."""
    v = np.zeros(a.shape[:2], np.uint64)
    shown = np.zeros((*a.shape[:2], 4), np.uint8)
    shown[..., 3] = 255
    for i, (b, s) in enumerate(zip(bits, shifts)):
        if b:
            q, back = quant(a[..., i], b)
            v |= q.astype(np.uint64) << np.uint64(s)
            shown[..., i] = back
    return v.astype(dtype).tobytes(), shown


def dds_plain(c):
    for w, h in [(61, 37), (64, 32)]:
        a = picture(w, h, 1, True)
        f = a / 255.0
        g = grey(a)
        tag = f"{w}x{h}"
        zero = np.zeros((h, w))
        full = np.full((h, w), 255)

        def put(name, dx, body, ref, tol=1.0, peak=2):
            c.add("dds", f"dxgi{dx:03d}_{name}_{tag}.dds", dds_head(w, h, dxgi=dx) + body, ref, tol, peak)

        hdr = np.dstack([linear(a[..., :3]) * 1.6, f[..., 3]])
        shown = np.dstack([tone(hdr[..., :3]), a[..., 3]])
        rg0 = np.dstack([shown[..., 0], shown[..., 1], zero, full])
        put("rgba32f", 2, hdr.astype("<f4").tobytes(), shown, 1, 3)
        put("rgb32f", 6, hdr[..., :3].astype("<f4").tobytes(), shown[..., :3], 1, 3)
        put("rgba16f", 10, hdr.astype("<f2").tobytes(), shown, 1, 3)
        put("rg32f", 16, hdr[..., :2].astype("<f4").tobytes(), rg0, 1, 3)
        put("rg16f", 34, hdr[..., :2].astype("<f2").tobytes(), rg0, 1, 3)
        put("r32f", 41, hdr[..., 0].astype("<f4").tobytes(), shown[..., 0], 1, 3)
        put("d32f", 40, hdr[..., 0].astype("<f4").tobytes(), shown[..., 0], 1, 3)
        put("r16f", 54, hdr[..., 0].astype("<f2").tobytes(), shown[..., 0], 1, 3)
        rg = np.dstack([a[..., 0], a[..., 1], zero])
        for name, dx, n, top, dt in [("rgba16", 11, 4, 65535, "<u2"), ("rgba16ui", 12, 4, 65535, "<u2"), ("rg16", 35, 2, 65535, "<u2"), ("rg16ui", 36, 2, 65535, "<u2"),
                                     ("r16", 56, 1, 65535, "<u2"), ("r16ui", 57, 1, 65535, "<u2"), ("d16", 55, 1, 65535, "<u2"), ("rgba32ui", 3, 4, 2**32 - 1, "<u4"),
                                     ("rgb32ui", 7, 3, 2**32 - 1, "<u4"), ("rg32ui", 17, 2, 2**32 - 1, "<u4"), ("r32ui", 42, 1, 2**32 - 1, "<u4"), ("rgba8", 28, 4, 255, "u1"),
                                     ("rgba8srgb", 29, 4, 255, "u1"), ("rgba8ui", 30, 4, 255, "u1"), ("rg8", 49, 2, 255, "u1"), ("rg8ui", 50, 2, 255, "u1"), ("r8", 61, 1, 255, "u1"), ("r8ui", 62, 1, 255, "u1")]:
            body = np.rint(f[..., :n] * top).astype(dt).tobytes()
            put(name, dx, body, {1: a[..., 0], 2: rg, 3: a[..., :3], 4: a}[n])
        for name, dx, n, top, dt in [("rgba16s", 13, 4, 32767, "<i2"), ("rgba16si", 14, 4, 32767, "<i2"), ("rg16s", 37, 2, 32767, "<i2"), ("rg16si", 38, 2, 32767, "<i2"), ("r16s", 58, 1, 32767, "<i2"),
                                     ("r16si", 59, 1, 32767, "<i2"), ("rgba8s", 31, 4, 127, "i1"), ("rgba8si", 32, 4, 127, "i1"), ("rg8s", 51, 2, 127, "i1"), ("rg8si", 52, 2, 127, "i1"),
                                     ("r8s", 63, 1, 127, "i1"), ("r8si", 64, 1, 127, "i1"), ("rgba32si", 4, 4, 2**31 - 1, "<i4"), ("rgb32si", 8, 3, 2**31 - 1, "<i4"), ("rg32si", 18, 2, 2**31 - 1, "<i4"), ("r32si", 43, 1, 2**31 - 1, "<i4")]:
            s = f[..., :n] * 2 - 1
            if n == 4:
                s[..., 3] = f[..., 3]
            q = np.rint(s * top)
            show = (q / top + 1) * 127.5
            if n == 4:
                show[..., 3] = q[..., 3] / top * 255
            put(name, dx, q.astype(dt).tobytes(), show[..., 0] if n == 1 else np.dstack([show[..., 0], show[..., 1], zero]) if n == 2 else show)
        for name, dx, bits, shifts, dt in [("rgb10a2", 24, (10, 10, 10, 2), (0, 10, 20, 30), "<u4"), ("rgb10a2ui", 25, (10, 10, 10, 2), (0, 10, 20, 30), "<u4"), ("b5g6r5", 85, (5, 6, 5, 0), (11, 5, 0, 0), "<u2"),
                                           ("bgr5a1", 86, (5, 5, 5, 1), (10, 5, 0, 15), "<u2"), ("bgra4", 115, (4, 4, 4, 4), (8, 4, 0, 12), "<u2"), ("abgr4", 191, (4, 4, 4, 4), (12, 8, 4, 0), "<u2"),
                                           ("bgra8", 87, (8, 8, 8, 8), (16, 8, 0, 24), "<u4"), ("bgrx8", 88, (8, 8, 8, 0), (16, 8, 0, 0), "<u4"), ("bgra8srgb", 91, (8, 8, 8, 8), (16, 8, 0, 24), "<u4"), ("bgrx8srgb", 93, (8, 8, 8, 0), (16, 8, 0, 0), "<u4")]:
            body, show = pack_fields(a, bits, shifts, dt)
            put(name, dx, body, show)
        put("a8", 65, a[..., 3].tobytes(), np.dstack([zero, zero, zero, a[..., 3]]))
        put("d24s8", 45, np.rint(f[..., 0] * 0xFFFFFF).astype("<u4").tobytes(), a[..., 0])
        lit = (np.arange(w)[None, :] // 3 + np.arange(h)[:, None] // 2) % 2
        put("r1", 66, np.packbits(lit.astype(np.uint8), axis=1).tobytes(), lit * 255)
        # Small floats: encode through half floats, which share the exponent.
        hf = hdr[..., :3].astype("<f2")
        u = hf.view("<u2").astype(np.uint32)
        r11, g11, b10 = u[..., 0] >> 4, u[..., 1] >> 4, u[..., 2] >> 5
        back = np.dstack([(r11 << 4).astype("<u2").view("<f2"), (g11 << 4).astype("<u2").view("<f2"), (b10 << 5).astype("<u2").view("<f2")])
        put("r11g11b10f", 26, (r11 | g11 << 11 | b10 << 22).astype("<u4").tobytes(), tone(back), 1, 3)
        m = np.maximum(hdr[..., :3].max(axis=2), 1e-6)
        e = np.maximum(-16, np.floor(np.log2(m))) + 16
        e = np.where(np.rint(m / 2.0 ** (e - 24)) > 511, e + 1, e)
        q = np.rint(hdr[..., :3] / 2.0 ** (e - 24)[..., None])
        put("rgb9e5", 67, (q[..., 0].astype(np.uint32) | q[..., 1].astype(np.uint32) << 9 | q[..., 2].astype(np.uint32) << 18 | e.astype(np.uint32) << 27).astype("<u4").tobytes(), tone(q * 2.0 ** (e - 24)[..., None]), 1, 3)
        if w % 2 == 0:
            flat = np.repeat(a[:, ::2, :3], 2, axis=1)
            y = np.stack([a[:, ::2, 1], a[:, 1::2, 1]], -1)
            r, b = a[:, ::2, 0], a[:, ::2, 2]
            ref = np.dstack([flat[..., 0], a[..., 1], flat[..., 2]])
            put("rgbg", 68, np.stack([r, y[..., 0], b, y[..., 1]], -1).tobytes(), ref)
            put("grgb", 69, np.stack([y[..., 0], r, y[..., 1], b], -1).tobytes(), ref)
            x = flat.astype(np.float64)
            yy = 16 + (65.738 * x[..., 0] + 129.057 * x[..., 1] + 25.064 * x[..., 2]) / 256
            cb = 128 + (-37.945 * x[..., 0] - 74.494 * x[..., 1] + 112.439 * x[..., 2]) / 256
            cr = 128 + (112.439 * x[..., 0] - 94.154 * x[..., 1] - 18.285 * x[..., 2]) / 256
            yy, cb, cr = [np.rint(k).astype(np.uint8) for k in (yy, cb, cr)]
            put("yuy2", 107, np.stack([yy[:, ::2], cb[:, ::2], yy[:, 1::2], cr[:, ::2]], -1).tobytes(), flat, 1.5, 4)
            c.add("dds", f"uyvy_{tag}.dds", dds_head(w, h, pf=fourcc(b"UYVY")) + np.stack([cb[:, ::2], yy[:, ::2], cr[:, ::2], yy[:, 1::2]], -1).tobytes(), flat, 1.5, 4)


LEGACY = {
    "a8r8g8b8": (0x41, 32, (8, 8, 8, 8), (16, 8, 0, 24)), "x8r8g8b8": (0x40, 32, (8, 8, 8, 0), (16, 8, 0, 0)), "a8b8g8r8": (0x41, 32, (8, 8, 8, 8), (0, 8, 16, 24)),
    "x8b8g8r8": (0x40, 32, (8, 8, 8, 0), (0, 8, 16, 0)), "r8g8b8a8": (0x41, 32, (8, 8, 8, 8), (24, 16, 8, 0)), "b8g8r8a8": (0x41, 32, (8, 8, 8, 8), (8, 16, 24, 0)),
    "r5g6b5": (0x40, 16, (5, 6, 5, 0), (11, 5, 0, 0)), "b5g6r5": (0x40, 16, (5, 6, 5, 0), (0, 5, 11, 0)), "a1r5g5b5": (0x41, 16, (5, 5, 5, 1), (10, 5, 0, 15)),
    "x1r5g5b5": (0x40, 16, (5, 5, 5, 0), (10, 5, 0, 0)), "a4r4g4b4": (0x41, 16, (4, 4, 4, 4), (8, 4, 0, 12)), "x4r4g4b4": (0x40, 16, (4, 4, 4, 0), (8, 4, 0, 0)),
    "a4b4g4r4": (0x41, 16, (4, 4, 4, 4), (0, 4, 8, 12)), "r5g5b5a1": (0x41, 16, (5, 5, 5, 1), (11, 6, 1, 0)), "a2r10g10b10": (0x41, 32, (10, 10, 10, 2), (20, 10, 0, 30)),
    "a2b10g10r10": (0x41, 32, (10, 10, 10, 2), (0, 10, 20, 30)), "r3g3b2": (0x40, 8, (3, 3, 2, 0), (5, 2, 0, 0)), "a8r3g3b2": (0x41, 16, (3, 3, 2, 8), (5, 2, 0, 8)),
    "r8g8b8": (0x40, 24, (8, 8, 8, 0), (16, 8, 0, 0)), "b8g8r8": (0x40, 24, (8, 8, 8, 0), (0, 8, 16, 0)), "a8": (2, 8, (0, 0, 0, 8), (0, 0, 0, 0)),
}


def mask_of(bits, shift):
    return ((1 << bits) - 1) << shift


def dds_legacy(c):
    for w, h in [(61, 37), (32, 32)]:
        a = picture(w, h, 2, True)
        for name, (flags, bpp, bits, shifts) in LEGACY.items():
            body, show = pack_fields(a, bits, shifts, "<u4")
            raw = np.frombuffer(body, np.uint8).reshape(h, w, 4)[..., :bpp // 8].tobytes()
            if name == "a8":
                show[..., :3] = 0
            c.add("dds", f"legacy_{name}_{w}x{h}.dds", dds_head(w, h, pf=maskpf(flags, bpp, *[mask_of(b, s) for b, s in zip(bits, shifts)])) + raw, show)
        g = grey(a)
        c.add("dds", f"legacy_l8_{w}x{h}.dds", dds_head(w, h, pf=maskpf(0x20000, 8, 255, 0, 0, 0)) + g.tobytes(), g)
        c.add("dds", f"legacy_l8_rgbmasks_{w}x{h}.dds", dds_head(w, h, pf=maskpf(0x20000, 8, 255, 255, 255, 0)) + g.tobytes(), g)
        c.add("dds", f"legacy_l16_{w}x{h}.dds", dds_head(w, h, pf=maskpf(0x20000, 16, 65535, 0, 0, 0)) + (g.astype("<u2") * 257).tobytes(), g)
        c.add("dds", f"legacy_a8l8_{w}x{h}.dds", dds_head(w, h, pf=maskpf(0x20001, 16, 255, 0, 0, 0xFF00)) + np.dstack([g, a[..., 3]]).tobytes(), np.dstack([g, a[..., 3]]))
        q, back = quant(np.dstack([g, a[..., 3]]), 4)
        c.add("dds", f"legacy_a4l4_{w}x{h}.dds", dds_head(w, h, pf=maskpf(0x20001, 8, 15, 0, 0, 0xF0)) + (q[..., 0] | q[..., 1] << 4).astype(np.uint8).tobytes(), back)
        s = np.rint((a[..., :2] / 255.0 * 2 - 1) * 127)
        c.add("dds", f"legacy_v8u8_{w}x{h}.dds", dds_head(w, h, pf=maskpf(0x80000, 16, 255, 0xFF00, 0, 0)) + s.astype("i1").tobytes(), np.dstack([(s / 127 + 1) * 127.5, np.zeros((h, w))]))
        pal = RNG.integers(0, 256, (256, 4), dtype=np.uint8)
        idx = (np.add.outer(np.arange(h) * 3, np.arange(w) * 5) % 256).astype(np.uint8)
        c.add("dds", f"legacy_p8_{w}x{h}.dds", dds_head(w, h, pf=maskpf(0x20, 8, 0, 0, 0, 0)) + pal.tobytes() + idx.tobytes(), pal[idx])
        for num, dt, scale in [(36, "<u2", 65535), (113, "<f2", None), (116, "<f4", None)]:
            lin = np.dstack([linear(a[..., :3]), a[..., 3] / 255.0])
            if scale:
                c.add("dds", f"d3dfmt{num}_{w}x{h}.dds", dds_head(w, h, pf=fourcc(num)) + (a.astype(dt) * 257).tobytes(), a)
            else:
                c.add("dds", f"d3dfmt{num}_{w}x{h}.dds", dds_head(w, h, pf=fourcc(num)) + lin.astype(dt).tobytes(), np.dstack([tone(lin[..., :3]), a[..., 3]]), 1, 3)
        # Rows padded to 4 bytes, with and without a pitch in the header.
        rgb = a[..., 2::-1]
        row = (w * 3 + 3) // 4 * 4
        pad = b"".join(rgb[y].tobytes() + bytes(row - w * 3) for y in range(h))
        pf = maskpf(0x40, 24, 0xFF0000, 0xFF00, 0xFF, 0)
        c.add("dds", f"pitch_dword_{w}x{h}.dds", dds_head(w, h, pf=pf) + pad, a[..., :3])
        wide = b"".join(rgb[y].tobytes() + bytes(256 - w * 3) for y in range(h))
        c.add("dds", f"pitch_named_{w}x{h}.dds", dds_head(w, h, pf=pf, flags=0x100F, pitch=256) + wide, a[..., :3])
        c.add("dds", f"pitch_wrong_{w}x{h}.dds", dds_head(w, h, pf=pf, flags=0x100F, pitch=7) + rgb.tobytes(), a[..., :3])


def dds_structure(c):
    pf = maskpf(0x41, 32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000)
    w, h = 64, 40
    levels = [picture(max(w >> m, 1), max(h >> m, 1), m, True) for m in range(7)]
    body = b"".join(a[..., [2, 1, 0, 3]].tobytes() for a in levels)
    f = dds_head(w, h, 7, pf) + body
    for m in range(7):
        c.add("dds", "mips.dds", f, levels[m], mip=m)
    c.add("dds", "mips_side.dds", f, levels[1], side=32)
    c.add("dds", "mips_flag_missing.dds", dds_head(w, h, 7, pf, flags=0x1007) + body, levels[2], mip=2)
    c.add("dds", "mips_too_many.dds", dds_head(w, h, 99, pf) + body, levels[6], mip=20)
    cut = len(levels[0].tobytes()) + len(levels[1].tobytes()) + 30
    c.add("dds", "mips_tail_cut.dds", dds_head(w, h, 7, pf) + body[:cut], levels[1], mip=1)
    c.add("dds", "mips_zero.dds", dds_head(w, h, 0, pf) + levels[0][..., [2, 1, 0, 3]].tobytes(), levels[0])
    half = levels[0].copy()
    half[20:] = 0
    c.add("dds", "body_cut.dds", dds_head(w, h, 1, pf) + levels[0][..., [2, 1, 0, 3]].tobytes()[:w * 4 * 20], half)
    faces = [picture(32, 32, 10 + i, True) for i in range(6)]
    cube = b"".join(a[..., [2, 1, 0, 3]].tobytes() for a in faces)
    for i in range(6):
        c.add("dds", "cube_legacy.dds", dds_head(32, 32, 1, pf, caps2=0xFE00) + cube, faces[i], face=i)
        c.add("dds", "cube_dx10.dds", dds_head(32, 32, dxgi=28, misc=4) + b"".join(a.tobytes() for a in faces), faces[i], face=i)
    c.add("dds", "cube_two_faces.dds", dds_head(32, 32, 1, pf, caps2=0x200 | 0x400 | 0x1000) + cube[:2 * 4096], faces[1], face=1)
    # Cube with levels: every face carries its own chain.
    chains = [[picture(16 >> m, 16 >> m, 20 + i * 3 + m, True) for m in range(5)] for i in range(6)]
    f = dds_head(16, 16, 5, dxgi=28, misc=4) + b"".join(a.tobytes() for ch in chains for a in ch)
    for i, m in [(0, 0), (3, 1), (5, 4), (2, 2)]:
        c.add("dds", "cube_mips.dds", f, chains[i][m], face=i, mip=m)
    layers = [picture(30, 20, 40 + i, True) for i in range(5)]
    for i in range(5):
        c.add("dds", "array.dds", dds_head(30, 20, dxgi=28, layers=5) + b"".join(a.tobytes() for a in layers), layers[i], page=i)
    vol = [picture(16, 16, 50 + i, True) for i in range(8)]
    small = [picture(8, 8, 60 + i, True) for i in range(4)]
    body = b"".join(a[..., [2, 1, 0, 3]].tobytes() for a in vol + small)
    f = dds_head(16, 16, 2, pf, caps2=0x200000, depth=8) + body
    for i in (0, 3, 7):
        c.add("dds", "volume.dds", f, vol[i], page=i)
    c.add("dds", "volume.dds", f, small[2], page=2, mip=1)
    c.add("dds", "volume_dx10.dds", dds_head(16, 16, dxgi=28, depth=8, dim=4) + b"".join(a.tobytes() for a in vol), vol[5], page=5)
    a = picture(40, 24, 3, True)
    pre = np.rint(a[..., :3] * (a[..., 3:] / 255.0)).astype(np.uint8)
    c.add("dds", "alpha_premultiplied.dds", dds_head(40, 24, dxgi=28, alpha=2) + np.dstack([pre, a[..., 3]]).tobytes(), a, 1.5, 4)
    c.add("dds", "alpha_opaque.dds", dds_head(40, 24, dxgi=28, alpha=3) + a.tobytes(), a[..., :3])
    # Real encoders.
    for size in [(64, 64), (50, 30), (128, 16)]:
        for fmt in ["DXT1", "DXT3", "DXT5", "BC2", "BC3", "BC5"]:
            a = picture(*size, 5, fmt != "BC5")
            b = io.BytesIO()
            Image.fromarray(a).save(b, "DDS", pixel_format=fmt)
            c.add("dds", f"pillow_{fmt}_{size[0]}x{size[1]}.dds", b.getvalue(), pil_dds(b.getvalue()), 1, 3, "Pillow")


# ---------------------------------------------------------------- TGA

def tga_head(kind, w, h, bits, desc, cmap=(0, 0, 0), idlen=0, cmtype=None):
    return struct.pack("<BBBHHBHHHHBB", idlen, (1 if cmap[1] else 0) if cmtype is None else cmtype, kind, *cmap, 0, 0, w, h, bits, desc)


def tga_rle(rows):
    out = bytearray()
    for r in rows:
        i, n = 0, len(r)
        while i < n:
            k = i + 1
            while k < n and k - i < 128 and r[k] == r[i]:
                k += 1
            if k - i > 1:
                out += bytes([127 + k - i]) + r[i]
            else:
                while k < n and k - i < 128 and (k + 1 >= n or r[k] != r[k + 1]):
                    k += 1
                out += bytes([k - i - 1]) + b"".join(r[i:k])
            i = k
    return bytes(out)


@family
def g_tga(c):
    for w, h in [(61, 37), (64, 32), (1, 1), (300, 5)]:
        a = picture(w, h, 3, True)
        for origin in range(4):
            top, right = origin & 1, origin >> 1
            view = a if top else a[::-1]
            view = view[:, ::-1] if right else view
            desc = (0x20 if top else 0) | (0x10 if right else 0)
            for rle in (0, 8):
                def put(name, kind, bits, body, ref, extra=0, cmap=(0, 0, 0), pal=b"", **kw):
                    raw = np.frombuffer(body, np.uint8).reshape(h, w, bits // 8 if bits != 15 else 2)
                    data = tga_rle([[raw[y, x].tobytes() for x in range(w)] for y in range(h)]) if rle else body
                    c.add("tga", f"{name}_{w}x{h}_o{origin}{'_rle' if rle else ''}.tga", tga_head(kind | rle, w, h, bits, desc | extra, cmap) + pal + data, ref, **kw)
                put("rgb24", 2, 24, view[..., 2::-1].tobytes(), a[..., :3])
                put("rgba32", 2, 32, view[..., [2, 1, 0, 3]].tobytes(), a, 8)
                b5, s5 = pack_fields(view, (5, 5, 5, 1), (10, 5, 0, 15), "<u2")
                show = s5[:, ::-1] if right else s5
                show = show if top else show[::-1]
                put("rgb16", 2, 16, b5, show[..., :3])
                put("rgba16", 2, 16, b5, show, 1)
                put("rgb15", 2, 15, b5, show[..., :3])
                g = grey(view)
                gs = grey(a)
                put("grey8", 3, 8, g.tobytes(), gs)
                put("greya16", 3, 16, np.dstack([g, view[..., 3]]).tobytes(), np.dstack([gs, a[..., 3]]), 8)
                pal = RNG.integers(0, 256, (200, 4), dtype=np.uint8)
                idx = (np.add.outer(np.arange(h) * 7, np.arange(w)) % 200)
                iv = idx if top else idx[::-1]
                iv = iv[:, ::-1] if right else iv
                put("pal24", 1, 8, iv.astype(np.uint8).tobytes(), pal[idx][..., 2::-1], 0, (0, 200, 24), pal[:, :3].tobytes())
                put("pal32", 1, 8, iv.astype(np.uint8).tobytes(), pal[idx][..., [2, 1, 0, 3]], 8, (0, 200, 32), pal.tobytes())
                put("pal24_first20", 1, 8, (iv + 20).astype(np.uint8).tobytes(), pal[idx][..., 2::-1], 0, (20, 200, 24), pal[:, :3].tobytes())
                p16, ps = pack_fields(pal[None], (5, 5, 5, 0), (10, 5, 0, 0), "<u2")
                put("pal16", 1, 8, iv.astype(np.uint8).tobytes(), ps[0][idx][..., :3], 0, (0, 200, 16), p16)
    a = picture(40, 30, 4, True)
    bgra = a[::-1][..., [2, 1, 0, 3]].copy()
    c.add("tga", "id_field.tga", tga_head(2, 40, 30, 32, 8, idlen=11) + b"hello world" + bgra.tobytes(), a)
    zero = bgra.copy()
    zero[..., 3] = 0
    c.add("tga", "alpha_zero_unused.tga", tga_head(2, 40, 30, 32, 0) + zero.tobytes(), a[..., :3])
    c.add("tga", "alpha_unmarked.tga", tga_head(2, 40, 30, 32, 0) + bgra.tobytes(), a)
    foot = struct.pack("<II", 0, 0) + b"TRUEVISION-XFILE.\0"
    c.add("tga", "footer.tga", tga_head(2, 40, 30, 32, 8) + bgra.tobytes() + foot, a)
    c.add("tga", "footer_broken.tga", tga_head(2, 40, 30, 32, 8) + bgra.tobytes() + struct.pack("<II", 0xFFFFFFF0, 0x7FFFFFFF) + b"TRUEVISION-XFILE.\0", a)
    pre = np.dstack([np.rint(bgra[..., :3] * (bgra[..., 3:] / 255.0)), bgra[..., 3]]).astype(np.uint8)
    body = tga_head(2, 40, 30, 32, 8) + pre.tobytes()
    ext = struct.pack("<H", 495) + bytes(492) + b"\4"
    c.add("tga", "extension_premultiplied.tga", body + ext + struct.pack("<II", len(body), 0) + b"TRUEVISION-XFILE.\0", a, 1.5, 4)
    cut = a[..., :3].copy()
    cut[:15] = 0
    c.add("tga", "truncated.tga", tga_head(2, 40, 30, 24, 0) + a[::-1][..., 2::-1].tobytes()[:40 * 3 * 15], cut)
    c.add("tga", "named_png.png", tga_head(2, 40, 30, 24, 0) + a[::-1][..., 2::-1].tobytes(), a[..., :3])
    c.add("tga", "named_nothing", tga_head(10, 40, 30, 24, 0x20) + tga_rle([[p.tobytes() for p in r] for r in a[..., 2::-1]]), a[..., :3])
    c.add("tga", "garbage_cmap_fields.tga", tga_head(2, 40, 30, 24, 0x20, (77, 0, 32), cmtype=0) + a[..., 2::-1].tobytes(), a[..., :3])
    for i, (w, h) in enumerate([(20, 20), (77, 13), (128, 128)]):
        for mode in ["RGB", "RGBA", "L", "LA", "P"]:
            for comp in [None, "tga_rle"]:
                im = Image.fromarray(picture(w, h, 30 + i, True)).convert(mode)
                b = io.BytesIO()
                im.save(b, "TGA", compression=comp)
                c.add("tga", f"pillow_{mode}_{w}x{h}{'_rle' if comp else ''}.tga", b.getvalue(), np.asarray(im.convert("RGBA")), 1, 2, "Pillow")


# ---------------------------------------------------------------- FFmpeg and Pillow as writers

FFMPEG = shutil.which("ffmpeg")


def ff_encode(arr, pix, args, ext):
    """Encodes raw pixels with the FFmpeg command line. None when this build cannot."""
    h, w = arr.shape[:2]
    out = Path(TEMP) / f"x{os.getpid()}.{ext}"
    out.unlink(missing_ok=True)
    r = subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", pix, "-s", f"{w}x{h}", "-i", "-", *args, str(out)],
                       input=arr.tobytes(), capture_output=True)
    return out.read_bytes() if r.returncode == 0 and out.exists() and out.stat().st_size else None


def pil(im, fmt, **kw):
    b = io.BytesIO()
    im.save(b, fmt, **kw)
    return b.getvalue()


def shown(data, frame=0):
    im = Image.open(io.BytesIO(data))
    im.seek(frame)
    return np.asarray(im.convert("RGBA"))


# ---------------------------------------------------------------- BMP

def bits_rows(idx, bits, align=4):
    h, w = idx.shape
    rows = []
    for r in idx:
        b = np.unpackbits(r.astype(np.uint8)[:, None], axis=1)[:, 8 - bits:].reshape(-1)
        raw = np.packbits(b).tobytes()
        rows.append(raw + bytes(-len(raw) % align))
    return rows


def bmp_file(head, extra, body, off=None):
    o = 14 + len(head) + len(extra) if off is None else off
    return b"BM" + struct.pack("<IHHI", 14 + len(head) + len(extra) + len(body), 0, 0, o) + head + extra + body


def info(w, h, bits, comp=0, size=40, colours=0, tail=b""):
    return struct.pack("<IiiHHIIiiII", size, w, h, 1, bits, comp, 0, 2835, 2835, colours, 0) + tail.ljust(size - 40, b"\0")


def palette(n, seed=0):
    r = np.random.default_rng(seed)
    p = r.integers(0, 256, (n, 3), dtype=np.uint8)
    p[0] = 0
    p[-1] = 255
    return p


def indexes(w, h, n):
    y, x = np.mgrid[0:h, 0:w]
    return ((x * n // max(w, 1) + y // 3) % n).astype(np.uint8)


def rle8(rows):
    o = bytearray()
    for r in rows:
        i = 0
        while i < len(r):
            j = i
            while j < len(r) and r[j] == r[i] and j - i < 255:
                j += 1
            if j - i > 1 or len(r) - i < 3:
                o += bytes([j - i, r[i]])
                i = j
            else:
                k = min(len(r) - i, 9)
                o += bytes([0, k]) + bytes(r[i:i + k]) + bytes(k % 2)
                i += k
        o += b"\0\0"
    return bytes(o + b"\0\1")


def rle4(rows):
    o = bytearray()
    for r in rows:
        i = 0
        while i < len(r):
            k = min(len(r) - i, 7)
            if k >= 3 and i % 2 == 0:
                v = list(r[i:i + k]) + [0]
                b = bytes(v[q] << 4 | v[q + 1] for q in range(0, k, 2))
                o += bytes([0, k]) + b + bytes(len(b) % 2)
            else:
                k = min(k, 2)
                o += bytes([k, r[i] << 4 | r[min(i + 1, len(r) - 1)]])
            i += k
        o += b"\0\0"
    return bytes(o + b"\0\1")


@family
def g_bmp(c):
    for w, h in [(33, 20), (64, 41), (7, 5)]:
        for bits in [1, 2, 4, 8]:
            n = 1 << bits
            pal = palette(n, bits)
            idx = indexes(w, h, n)
            rows = bits_rows(idx, bits)
            table = np.dstack([pal[None, :, ::-1], np.zeros((1, n, 1), np.uint8)]).tobytes()
            body = b"".join(rows[::-1])
            c.add("bmp", f"p{bits}_{w}x{h}.bmp", bmp_file(info(w, h, bits), table, body), pal[idx], 0, 0)
            c.add("bmp", f"p{bits}_{w}x{h}_topdown.bmp", bmp_file(info(w, -h, bits), table, b"".join(rows)), pal[idx], 0, 0)
            old = struct.pack("<IHHHH", 12, w, h, 1, bits)
            c.add("bmp", f"p{bits}_{w}x{h}_os2v1.bmp", bmp_file(old, pal[:, ::-1].tobytes(), body), pal[idx], 0, 0)
            c.add("bmp", f"p{bits}_{w}x{h}_dib.dib", info(w, h, bits) + table + body, pal[idx], 0, 0)
        pal, idx = palette(256, 3), indexes(w, h, 200)
        table = np.dstack([pal[None, :, ::-1], np.zeros((1, 256, 1), np.uint8)]).tobytes()
        c.add("bmp", f"rle8_{w}x{h}.bmp", bmp_file(info(w, h, 8, 1), table, rle8(idx[::-1].tolist())), pal[idx], 0, 0)
        pal, idx = palette(16, 4), indexes(w, h, 16)
        table = np.dstack([pal[None, :, ::-1], np.zeros((1, 16, 1), np.uint8)]).tobytes()
        c.add("bmp", f"rle4_{w}x{h}.bmp", bmp_file(info(w, h, 4, 2), table, rle4(idx[::-1].tolist())), pal[idx], 0, 0)
        a = picture(w, h, w, True)
        rows24 = b"".join(r.tobytes() + bytes(-len(r.tobytes()) % 4) for r in a[::-1][..., 2::-1])
        for size in [40, 52, 56, 64, 108, 124]:
            c.add("bmp", f"rgb24_head{size}_{w}x{h}.bmp", bmp_file(info(w, h, 24, size=size), b"", rows24), a[..., :3], 0, 0)
        c.add("bmp", f"rgb24_os2v1_{w}x{h}.bmp", bmp_file(struct.pack("<IHHHH", 12, w, h, 1, 24), b"", rows24), a[..., :3], 0, 0)
        c.add("bmp", f"rgb32_{w}x{h}.bmp", bmp_file(info(w, h, 32), b"", np.dstack([a[..., 2::-1], a[..., 3:] * 0]).astype(np.uint8)[::-1].tobytes()), a[..., :3], 0, 0)
        b32 = np.dstack([a[..., 2::-1], a[..., 3:]])[::-1].tobytes()
        m = struct.pack("<IIII", 0xFF0000, 0xFF00, 0xFF, 0xFF000000)
        for size in [56, 108, 124]:
            c.add("bmp", f"argb32_head{size}_{w}x{h}.bmp", bmp_file(info(w, h, 32, 3, size, tail=m), b"", b32), a, 0, 0)
        c.add("bmp", f"argb32_alphabitfields_{w}x{h}.bmp", bmp_file(info(w, h, 32, 6), m, b32), a, 0, 0)
        for name, (r, g, b, al) in {"565": (5, 6, 5, 0), "555": (5, 5, 5, 0), "444": (4, 4, 4, 0), "4444": (4, 4, 4, 4), "1555": (5, 5, 5, 1), "332": (3, 3, 2, 0)}.items():
            sh = {"b": 0, "g": b, "r": b + g, "a": b + g + r}
            q = {}
            ref = np.zeros_like(a)
            v = np.zeros(a.shape[:2], np.uint16)
            mask = []
            for i, (k, n) in enumerate(zip("rgba", (r, g, b, al))):
                if n:
                    q, ref[..., i] = quant(a[..., i], n)
                    v |= (q << sh[k]).astype(np.uint16)
                mask.append(((1 << n) - 1) << sh[k] if n else 0)
            if not al:
                ref[..., 3] = 255
            body = b"".join(x.tobytes() + bytes(-len(x.tobytes()) % 4) for x in v[::-1])
            if al:
                c.add("bmp", f"mask{name}_{w}x{h}.bmp", bmp_file(info(w, h, 16, 3, 56, tail=struct.pack("<4I", *mask)), b"", body), ref, 0.6, 1)
            else:
                c.add("bmp", f"mask{name}_{w}x{h}.bmp", bmp_file(info(w, h, 16, 3), struct.pack("<3I", *mask[:3]), body), ref, 0.6, 1)
            if name == "555":
                c.add("bmp", f"rgb16_{w}x{h}.bmp", bmp_file(info(w, h, 16), b"", body), ref, 0.6, 1)
        q30 = [quant(a[..., i], 10) for i in range(3)]
        v = q30[0][0] << 20 | q30[1][0] << 10 | q30[2][0]
        c.add("bmp", f"mask101010_{w}x{h}.bmp", bmp_file(info(w, h, 32, 3), struct.pack("<3I", 0x3FF00000, 0xFFC00, 0x3FF), v[::-1].astype("<u4").tobytes()), a[..., :3], 0.6, 1)
        jpg = pil(Image.fromarray(a[..., :3]), "JPEG", quality=95)
        c.add("bmp", f"jpeg_{w}x{h}.bmp", bmp_file(info(w, h, 0, 4), b"", jpg), shown(jpg), 1.5, 8, "Pillow")
        c.add("bmp", f"png_{w}x{h}.bmp", bmp_file(info(w, h, 0, 5), b"", pil(Image.fromarray(a[..., :3]), "PNG")), a[..., :3], 0, 0)
    a = picture(30, 24, 5, True)
    for mode in ["1", "L", "P", "RGB", "RGBA"]:
        im = Image.fromarray(a).convert(mode)
        c.add("bmp", f"pillow_{mode}.bmp", pil(im, "BMP"), np.asarray(im.convert("RGB")), 0, 0, "Pillow")
    rows24 = a[::-1][..., 2::-1].tobytes()
    rows24 = b"".join(r.tobytes() + bytes(-90 % 4) for r in a[::-1][..., 2::-1])
    c.add("bmp", "offset_zero.bmp", bmp_file(info(30, 24, 24), b"", rows24, 0), a[..., :3], 0, 0)
    c.add("bmp", "offset_gap.bmp", bmp_file(info(30, 24, 24), bytes(40), rows24), a[..., :3], 0, 0)
    arr = struct.pack("<2sIIHH", b"BA", 40, 0, 1024, 768) + bmp_file(info(30, 24, 24), b"", rows24, 14 + 54)
    c.add("bmp", "os2_array.bmp", arr, a[..., :3], 0, 0)
    cut = a[..., :3].copy()
    cut[:12] = 0
    ref = rgba(cut).copy()
    ref[:12] = 0
    c.add("bmp", "truncated.bmp", bmp_file(info(30, 24, 24), b"", rows24[:92 * 12]), cut, 90, 255)


# ---------------------------------------------------------------- ICO, CUR, ANI, ICNS

def icon_dib(a, bits, pal=None, idx=None, mask=None):
    h, w = a.shape[:2]
    if bits == 32:
        body = np.dstack([a[..., 2::-1], a[..., 3:]])[::-1].tobytes()
    elif bits == 24:
        body = b"".join(r.tobytes() + bytes(-len(r.tobytes()) % 4) for r in a[::-1][..., 2::-1])
    else:
        body = b"".join(bits_rows(idx, bits)[::-1])
    table = np.dstack([pal[None, :, ::-1], np.zeros((1, len(pal), 1), np.uint8)]).tobytes() if pal is not None else b""
    m = np.zeros((h, w), np.uint8) if mask is None else mask
    return info(w, h * 2, bits) + table + body + b"".join(bits_rows(m, 1)[::-1])


def ico_file(images, kind=1):
    head, off, body = struct.pack("<HHH", 0, kind, len(images)), 6 + 16 * len(images), b""
    for w, h, bits, data in images:
        head += struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 3 if kind == 2 else 1, 5 if kind == 2 else bits, len(data), off + len(body))
        body += data
    return head + body


@family
def g_ico(c):
    for s in [16, 24, 32, 48, 256]:
        a = picture(s, s, s, True)
        y, x = np.mgrid[0:s, 0:s]
        mask = ((x - s / 2) ** 2 + (y - s / 2) ** 2 > (s * 0.45) ** 2).astype(np.uint8)
        ref = a.copy()
        ref[..., 3] = 255
        ref[mask == 1] = 0
        c.add("ico", f"argb{s}.ico", ico_file([(s, s, 32, icon_dib(a, 32))]), a, 0, 0)
        c.add("ico", f"png{s}.ico", ico_file([(s, s, 32, pil(Image.fromarray(a), "PNG"))]), a, 0, 0)
        c.add("ico", f"rgb24_{s}.ico", ico_file([(s, s, 24, icon_dib(a, 24, mask=mask))]), ref, 0, 0)
        c.add("ico", f"cursor{s}.cur", ico_file([(s, s, 32, icon_dib(a, 32))], 2), a, 0, 0)
        b = a.copy()
        b[..., 3] = 0
        c.add("ico", f"rgb32_noalpha{s}.ico", ico_file([(s, s, 32, icon_dib(b, 32, mask=mask))]), ref, 0, 0)
        for bits in [1, 4, 8]:
            pal, idx = palette(1 << bits, s + bits), indexes(s, s, 1 << bits)
            r = rgba(pal[idx]).copy()
            r[mask == 1] = 0
            c.add("ico", f"p{bits}_{s}.ico", ico_file([(s, s, bits, icon_dib(a, bits, pal, idx, mask))]), r, 0, 0)
    pics = [(s, s, 32, icon_dib(picture(s, s, s, True), 32)) for s in (16, 48, 32)]
    for page, s in enumerate((48, 32, 16)):
        c.add("ico", "multi.ico" if page == 0 else f"multi{page}.ico", ico_file(pics), picture(s, s, s, True), 0, 0, page=page)
    im = Image.fromarray(picture(128, 128, 9, True))
    c.add("ico", "pillow.ico", pil(im, "ICO", sizes=[(128, 128), (32, 32)]), picture(128, 128, 9, True), 0, 0, "Pillow")
    c.add("ico", "pillow_bmp.ico", pil(im, "ICO", sizes=[(128, 128)], bitmap_format="bmp"), picture(128, 128, 9, True), 0, 0, "Pillow")
    icon = ico_file([(32, 32, 32, icon_dib(picture(32, 32, 32, True), 32))], 2)
    body = b"ACON" + b"anih" + struct.pack("<I9I", 36, 36, 1, 1, 0, 0, 0, 0, 10, 1)
    lst = b"fram" + b"icon" + struct.pack("<I", len(icon)) + icon
    body += b"LIST" + struct.pack("<I", len(lst)) + lst
    c.add("ico", "animated.ani", b"RIFF" + struct.pack("<I", len(body)) + body, picture(32, 32, 32, True), 0, 0)


def icns_pack(plane):
    o, i = bytearray(), 0
    p = bytes(plane)
    while i < len(p):
        j = i
        while j < len(p) and p[j] == p[i] and j - i < 130:
            j += 1
        if j - i >= 3:
            o += bytes([j - i + 125, p[i]])
            i = j
        else:
            k = i
            while k < len(p) and k - i < 128 and not (k + 2 < len(p) and p[k] == p[k + 1] == p[k + 2]):
                k += 1
            o += bytes([k - i - 1]) + p[i:k]
            i = k
    return bytes(o)


@family
def g_icns(c):
    def wrap(*parts):
        b = b"".join(t + struct.pack(">I", len(d) + 8) + d for t, d in parts)
        return b"icns" + struct.pack(">I", len(b) + 8) + b
    for t, s in [(b"icp4", 16), (b"icp5", 32), (b"icp6", 64), (b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic11", 32), (b"ic12", 64), (b"ic13", 256), (b"ic14", 512)]:
        a = picture(s, s, s, True)
        c.add("icns", f"{t.decode()}_png.icns", wrap((t, pil(Image.fromarray(a), "PNG"))), a, 0, 0)
        j = pil(Image.fromarray(a), "JPEG2000", irreversible=False)
        c.add("icns", f"{t.decode()}_jp2.icns", wrap((t, j)), a, 0, 0)
    for t, m, s in [(b"is32", b"s8mk", 16), (b"il32", b"l8mk", 32), (b"ih32", b"h8mk", 48), (b"it32", b"t8mk", 128)]:
        a = picture(s, s, s, True)
        body = b"".join(icns_pack(a[..., i].tobytes()) for i in range(3))
        c.add("icns", f"{t.decode()}_rle.icns", wrap((t, (bytes(4) if t == b"it32" else b"") + body), (m, a[..., 3].tobytes())), a, 0, 0)
        c.add("icns", f"{t.decode()}_nomask.icns", wrap((t, (bytes(4) if t == b"it32" else b"") + body)), a[..., :3], 0, 0)
    for t, s in [(b"ic04", 16), (b"ic05", 32)]:
        a = picture(s, s, s, True)
        c.add("icns", f"{t.decode()}_argb.icns", wrap((t, b"ARGB" + b"".join(icns_pack(a[..., i].tobytes()) for i in (3, 0, 1, 2)))), a, 0, 0)
    for t, s in [(b"ICN#", 32), (b"ics#", 16), (b"ich#", 48)]:
        bit = indexes(s, s, 2)
        ref = np.repeat(((1 - bit) * 255)[..., None], 3, 2)
        c.add("icns", f"{t.decode()[:3]}_1bit.icns", wrap((t, b"".join(bits_rows(bit, 1, 1)) + bytes([255]) * (s * s // 8))), ref, 0, 0)
    c.add("icns", "pillow.icns", pil(Image.fromarray(picture(256, 256, 4, True)), "ICNS"), np.asarray(Image.fromarray(picture(256, 256, 4, True)).resize((1024, 1024), Image.LANCZOS)), 60, 255, "Pillow")


# ---------------------------------------------------------------- GIF

@family
def g_gif(c):
    for i, (w, h) in enumerate([(1, 1), (17, 9), (64, 48), (200, 130), (640, 3)]):
        for n in [2, 4, 16, 64, 256]:
            im = Image.fromarray(picture(w, h, i)).quantize(n)
            for lace in (0, 1):
                data = pil(im, "GIF", interlace=lace)
                c.add("gif", f"p{n}_{w}x{h}{'_lace' if lace else ''}.gif", data, shown(data), 0, 0, "Pillow")
    a = picture(60, 40, 3, True)
    im = Image.fromarray(np.where(a[..., 3:] > 128, a, 0).astype(np.uint8), "RGBA")
    data = pil(im, "GIF")
    c.add("gif", "transparent.gif", data, shown(data), 0, 0, "Pillow")
    for disp in (0, 1, 2, 3):
        frames = [Image.fromarray(picture(50, 30, k, True)) for k in range(4)]
        data = pil(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=[0, 50, 100, 200], loop=3, disposal=disp)
        c.add("gif", f"animated_disposal{disp}.gif", data, shown(data), 0, 0, "Pillow")
    noise = Image.fromarray(RNG.integers(0, 256, (90, 110), dtype=np.uint8))
    data = pil(noise, "GIF")
    c.add("gif", "noise.gif", data, shown(data), 0, 0, "Pillow")
    c.add("gif", "no_trailer.gif", data[:-1], shown(data), 0, 0, "Pillow")


# ---------------------------------------------------------------- WebP

@family
def g_webp(c):
    for i, (w, h) in enumerate([(1, 1), (16, 16), (33, 65), (200, 113)]):
        a = picture(w, h, i, True)
        for alpha in (False, True):
            im = Image.fromarray(a if alpha else a[..., :3])
            for kw in [dict(lossless=True), dict(lossless=True, quality=100, method=6), dict(quality=90), dict(quality=30), dict(quality=75, method=0), dict(lossless=True, exact=True)]:
                name = "_".join(f"{k}{v}" for k, v in kw.items())
                data = pil(im, "WEBP", **kw)
                c.add("webp", f"{'a' if alpha else 'n'}_{name}_{w}x{h}.webp", data, shown(data), 0 if "lossless" in kw else 1, 1, "Pillow/libwebp")
    frames = [Image.fromarray(picture(50, 30, k, True)) for k in range(5)]
    for kw in [dict(lossless=True), dict(quality=80), dict(lossless=True, minimize_size=True)]:
        data = pil(frames[0], "WEBP", save_all=True, append_images=frames[1:], duration=80, **kw)
        c.add("webp", f"animated_{'_'.join(kw)}.webp", data, shown(data), 1, 2, "Pillow/libwebp")
    exif = Image.Exif()
    exif[274] = 6
    exif[271] = "Kova"
    data = pil(Image.fromarray(picture(40, 30, 1)), "WEBP", lossless=True, exif=exif, icc_profile=ICC_SRGB)
    c.add("webp", "exif_icc.webp", data, np.rot90(picture(40, 30, 1), -1), 1, 2, "Pillow/libwebp")
    big = picture(1200, 800, 2)
    data = pil(Image.fromarray(big), "WEBP", quality=95)
    c.add("webp", "scaled.webp", data, np.asarray(Image.fromarray(big).resize((300, 200), Image.BOX)), 3, 24, "Pillow/libwebp", side=300)


# ---------------------------------------------------------------- TIFF

def tiff_file(w, h, tags, strips, big=False, wide=False, pages=1):
    """One directory per page. `strips` is a list of byte strings, `tags` maps tag to (type, values)."""
    e = ">" if big else "<"
    size = {1: "B", 2: "B", 3: "H", 4: "I", 5: "I", 7: "B", 11: "f", 12: "d", 16: "Q"}
    out = bytearray((b"MM" if big else b"II") + (struct.pack(e + "HHHQ", 43, 8, 0, 0) if wide else struct.pack(e + "HI", 42, 0)))
    at = 8 if wide else 4
    for page in range(pages):
        t = dict(tags(page) if callable(tags) else tags)
        s = strips(page) if callable(strips) else strips
        offs = []
        for b in s:
            offs.append(len(out))
            out += b + bytes(len(b) % 2)
        tiled = 322 in t
        t[256], t[257] = (4, [w]), (4, [h])
        t[324 if tiled else 273] = (16 if wide else 4, offs)
        t[325 if tiled else 279] = (4, [len(b) for b in s])
        body = []
        for tag in sorted(t):
            kind, v = t[tag]
            raw = bytes(v) if isinstance(v, (bytes, bytearray)) else struct.pack(e + str(len(v)) + size[kind], *v)
            n = len(v) // 2 if kind == 5 else len(v)
            slot = 8 if wide else 4
            if len(raw) > slot:
                off = len(out)
                out += raw + bytes(len(raw) % 2)
                raw = struct.pack(e + ("Q" if wide else "I"), off)
            body.append(struct.pack(e + "HH" + ("Q" if wide else "I"), tag, kind, n) + raw.ljust(slot, b"\0"))
        here = len(out)
        struct.pack_into(e + ("Q" if wide else "I"), out, at, here)
        out += struct.pack(e + ("Q" if wide else "H"), len(body)) + b"".join(body)
        at = len(out)
        out += bytes(8 if wide else 4)
    return bytes(out)


def tiff_tags(bits, n, photo, comp=1, planar=1, form=None, extra=None, rows=None, tile=None, **more):
    t = {258: (3, [bits] * n), 259: (3, [comp]), 262: (3, [photo]), 277: (3, [n]), 284: (3, [planar])}
    if form:
        t[339] = (3, [form] * n)
    if extra is not None:
        t[338] = (3, extra)
    if tile:
        t[322], t[323] = (3, [tile[0]]), (3, [tile[1]])
    else:
        t[278] = (4, [rows])
    for k, v in more.items():
        t[int(k[1:])] = v
    return t


def pack_msb(v, bits):
    """Rows of `bits` wide samples, first sample in the high bits, rows padded to bytes."""
    rows = []
    for r in v.reshape(v.shape[0], -1).astype(np.uint64):
        b = ((r[:, None] >> np.arange(bits - 1, -1, -1, dtype=np.uint64)) & np.uint64(1)).astype(np.uint8).reshape(-1)
        rows.append(np.packbits(b).tobytes())
    return rows


def packbits(row):
    o, i = bytearray(), 0
    while i < len(row):
        j = i
        while j < len(row) and row[j] == row[i] and j - i < 128:
            j += 1
        if j - i > 1:
            o += bytes([257 - (j - i), row[i]])
            i = j
        else:
            o += bytes([0, row[i]])
            i += 1
    return bytes(o)


def lab_of(a):
    """8 bit sRGB to CIE L*a*b* with D50 white."""
    m = np.array([[0.4360747, 0.3850649, 0.1430804], [0.2225045, 0.7168786, 0.0606169], [0.0139322, 0.0971045, 0.7141733]])
    t = linear(a[..., :3]) @ m.T / np.array([0.96422, 1.0, 0.82521])
    f = np.where(t > 216 / 24389, np.cbrt(t), (24389 / 27 * t + 16) / 116)
    return np.dstack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])])


@family
def g_tiff(c):
    w, h = 45, 37
    a = picture(w, h, 7, True)
    g = grey(a)
    for big in (False, True):
        o = ">" if big else "<"
        be = "_mm" if big else ""
        # Integers of every width.
        for bits in [1, 2, 4, 6, 8, 10, 12, 14, 16, 24, 32]:
            for n, src, photo, name in [(1, g[..., None], 1, "grey"), (1, 255 - g[..., None], 0, "inverted"), (3, a[..., :3], 2, "rgb"), (4, a, 2, "rgba"), (2, np.dstack([g, a[..., 3]]), 1, "greya")]:
                q, shown8 = quant(src, bits) if bits <= 16 else (np.rint(src.astype(np.float64) / 255 * ((1 << bits) - 1)).astype(np.uint64), src)
                shown8 = 255 - shown8 if photo == 0 else shown8
                if n == 2:
                    shown8 = np.dstack([shown8[..., 0]] * 3 + [shown8[..., 1]])
                if bits in (8, 16, 32):
                    rows = [r.tobytes() for r in q.astype(f"{o}u{bits // 8}")]
                elif bits == 24:
                    b4 = q.astype(o + "u4").view(np.uint8).reshape(h, w, n, 4)
                    rows = [r.tobytes() for r in (b4[..., 1:] if big else b4[..., :3])]
                else:
                    rows = pack_msb(q, bits)
                strips = [b"".join(rows[y:y + 10]) for y in range(0, h, 10)]
                tol = 0 if bits in (1, 2, 4, 8) else 0.6
                c.add("tiff", f"{name}{bits}{be}.tif", tiff_file(w, h, tiff_tags(bits, n, photo, rows=10, extra=[2] if n in (2, 4) else None), strips, big), shown8, tol, 1)
        lin = linear(a[..., :3])
        for bits, t in [(16, "f2"), (32, "f4"), (64, "f8")]:
            v = (lin * 1.7).astype(o + t)
            c.add("tiff", f"rgb_float{bits}{be}.tif", tiff_file(w, h, tiff_tags(bits, 3, 2, form=3, rows=h), [v.tobytes()], big), tone(v), 0.8, 2)
            c.add("tiff", f"grey_float{bits}{be}.tif", tiff_file(w, h, tiff_tags(bits, 1, 1, form=3, rows=h), [v[..., 1].tobytes()], big), tone(v[..., 1]), 0.8, 2)
        s = (g.astype(np.float64) / 255 * 65535 - 32768).astype(o + "i2")
        c.add("tiff", f"grey_signed16{be}.tif", tiff_file(w, h, tiff_tags(16, 1, 1, form=2, rows=h), [s.tobytes()], big), g, 0.8, 1)
        s = (g.astype(np.float64) - 128).astype("i1")
        c.add("tiff", f"grey_signed8{be}.tif", tiff_file(w, h, tiff_tags(8, 1, 1, form=2, rows=h), [s.tobytes()], big), g, 0.8, 1)
        c.add("tiff", f"bigtiff{be}.tif", tiff_file(w, h, tiff_tags(8, 3, 2, rows=9), [a[y:y + 9, :, :3].tobytes() for y in range(0, h, 9)], big, True), a[..., :3], 0, 0)
    e = (g.astype(np.float32) * 9 - 700)
    c.add("tiff", "elevation_float32.tif", tiff_file(w, h, tiff_tags(32, 1, 1, form=3, rows=h), [e.astype("<f4").tobytes()]), srgb((e - e.min()) / (e.max() - e.min())) * 255, 12, 20)
    small = g.astype("<u4") * 257
    c.add("tiff", "labels_u32.tif", tiff_file(w, h, tiff_tags(32, 1, 1, rows=h), [small.tobytes()]), g, 0.6, 1)
    # Layouts and compressions of the same picture.
    comps = {"none": (1, lambda b, r: b), "deflate": (8, lambda b, r: zlib.compress(b)), "deflate_old": (32946, lambda b, r: zlib.compress(b)), "packbits": (32773, lambda b, r: b"".join(packbits(b[i:i + r]) for i in range(0, len(b), r)))}
    for name, (code, f) in comps.items():
        for n in (1, 3, 4):
            src = g[..., None] if n == 1 else a[..., :n]
            photo = 1 if n == 1 else 2
            ex = [2] if n == 4 else None
            strips = [f(src[y:y + 16].tobytes(), w * n) for y in range(0, h, 16)]
            c.add("tiff", f"strips_{name}_{n}.tif", tiff_file(w, h, tiff_tags(8, n, photo, code, rows=16, extra=ex), strips), src if n > 1 else g, 0, 0)
            if n > 1:
                strips = [f(src[y:y + 16, :, k].tobytes(), w) for k in range(n) for y in range(0, h, 16)]
                c.add("tiff", f"planar_{name}_{n}.tif", tiff_file(w, h, tiff_tags(8, n, photo, code, 2, rows=16, extra=ex), strips), src, 0, 0)
            pad = np.pad(src, ((0, -h % 16), (0, -w % 32), (0, 0)))
            tiles = [f(pad[y:y + 16, x:x + 32].tobytes(), 32 * n) for y in range(0, pad.shape[0], 16) for x in range(0, pad.shape[1], 32)]
            c.add("tiff", f"tiles_{name}_{n}.tif", tiff_file(w, h, tiff_tags(8, n, photo, code, tile=(32, 16), extra=ex), tiles), src if n > 1 else g, 0, 0)
            if n > 1:
                tiles = [f(pad[y:y + 16, x:x + 32, k].tobytes(), 32) for k in range(n) for y in range(0, pad.shape[0], 16) for x in range(0, pad.shape[1], 32)]
                c.add("tiff", f"tiles_planar_{name}_{n}.tif", tiff_file(w, h, tiff_tags(8, n, photo, code, 2, tile=(32, 16), extra=ex), tiles), src, 0, 0)
    d = a[..., :3].astype(np.int16)
    d[:, 1:] -= a[:, :-1, :3].astype(np.int16)
    c.add("tiff", "predictor2.tif", tiff_file(w, h, tiff_tags(8, 3, 2, 8, rows=h, t317=(3, [2])), [zlib.compress(d.astype(np.uint8).tobytes())]), a[..., :3], 0, 0)
    f4 = linear(a[..., :3]).astype(">f4")
    b = f4.view(np.uint8).reshape(h, w * 3, 4).transpose(0, 2, 1).reshape(h, -1).astype(np.int16)
    dd = b.copy()
    dd[:, 3:] -= b[:, :-3]
    c.add("tiff", "predictor3_float.tif", tiff_file(w, h, tiff_tags(32, 3, 2, 8, form=3, rows=h, t317=(3, [3])), [zlib.compress(dd.astype(np.uint8).tobytes())]), tone(f4), 0.8, 2)
    pre = np.dstack([np.rint(a[..., :3] * (a[..., 3:] / 255.0)), a[..., 3]]).astype(np.uint8)
    c.add("tiff", "alpha_associated.tif", tiff_file(w, h, tiff_tags(8, 4, 2, rows=h, extra=[1]), [pre.tobytes()]), a, 1.5, 6)
    c.add("tiff", "alpha_unspecified.tif", tiff_file(w, h, tiff_tags(8, 4, 2, rows=h, extra=[0]), [a.tobytes()]), a, 0, 0)
    five = np.dstack([a, g])
    c.add("tiff", "five_channels.tif", tiff_file(w, h, tiff_tags(8, 5, 2, rows=h, extra=[2, 0]), [five.tobytes()]), a, 0, 0)
    for bits in (1, 2, 4, 8):
        n = 1 << bits
        pal = palette(n, bits)
        idx = indexes(w, h, n)
        rows = b"".join(pack_msb(idx, bits))
        c.add("tiff", f"palette{bits}.tif", tiff_file(w, h, tiff_tags(bits, 1, 3, rows=h, t320=(3, (pal.T.astype(int) * 257).reshape(-1).tolist())), [rows]), pal[idx], 0, 0)
        c.add("tiff", f"palette{bits}_8bit_table.tif", tiff_file(w, h, tiff_tags(bits, 1, 3, rows=h, t320=(3, pal.T.reshape(-1).tolist())), [rows]), pal[idx], 0, 0)
    ink = 255 - np.dstack([a[..., :3], np.full((h, w), 255, np.uint8)])
    c.add("tiff", "cmyk8.tif", tiff_file(w, h, tiff_tags(8, 4, 5, rows=h), [ink.tobytes()]), a[..., :3], 1, 2)
    c.add("tiff", "cmyk16.tif", tiff_file(w, h, tiff_tags(16, 4, 5, rows=h), [(ink.astype("<u2") * 257).tobytes()]), a[..., :3], 1, 2)
    c.add("tiff", "cmyk8_planar.tif", tiff_file(w, h, tiff_tags(8, 4, 5, planar=2, rows=h), [ink[..., k].tobytes() for k in range(4)]), a[..., :3], 1, 2)
    lab = lab_of(a)
    l8 = np.dstack([np.rint(lab[..., 0] * 2.55), np.rint(lab[..., 1]), np.rint(lab[..., 2])]).astype(int)
    c.add("tiff", "cielab8.tif", tiff_file(w, h, tiff_tags(8, 3, 8, rows=h), [(l8 & 255).astype(np.uint8).tobytes()]), a[..., :3], 2, 8)
    l8[..., 1:] += 128
    c.add("tiff", "icclab8.tif", tiff_file(w, h, tiff_tags(8, 3, 9, rows=h), [l8.astype(np.uint8).tobytes()]), a[..., :3], 2, 8)
    l16 = np.dstack([lab[..., 0] * 655.35, lab[..., 1] * 256, lab[..., 2] * 256])
    c.add("tiff", "cielab16.tif", tiff_file(w, h, tiff_tags(16, 3, 8, rows=h), [np.rint(l16).astype("<i4").astype("<u2").tobytes()]), a[..., :3], 0.8, 2)
    l16 = np.dstack([lab[..., 0] * 652.8, lab[..., 1] * 256 + 32768, lab[..., 2] * 256 + 32768])
    c.add("tiff", "icclab16.tif", tiff_file(w, h, tiff_tags(16, 3, 9, rows=h), [np.rint(l16).astype("<u2").tobytes()]), a[..., :3], 0.8, 2)
    for o in range(1, 9):
        base = a[..., :3]
        ref = {1: base, 2: base[:, ::-1], 3: base[::-1, ::-1], 4: base[::-1], 5: base.transpose(1, 0, 2), 6: base.transpose(1, 0, 2)[:, ::-1], 7: base[::-1, ::-1].transpose(1, 0, 2), 8: base.transpose(1, 0, 2)[::-1]}[o]
        c.add("tiff", f"orientation{o}.tif", tiff_file(w, h, tiff_tags(8, 3, 2, rows=h, t274=(3, [o])), [base.tobytes()]), ref, 0, 0)
    pages = [picture(w, h, k) for k in range(4)]
    data = tiff_file(w, h, tiff_tags(8, 3, 2, rows=h), lambda k: [pages[k].tobytes()], pages=4)
    for k in range(4):
        c.add("tiff", f"pages{k}.tif", data, pages[k], 0, 0, page=k)
    ycc = np.asarray(Image.fromarray(a[..., :3]).convert("YCbCr"))
    c.add("tiff", "ycbcr444.tif", tiff_file(w, h, tiff_tags(8, 3, 6, rows=h, t530=(3, [1, 1])), [ycc.tobytes()]), a[..., :3], 1.5, 4)
    ev = picture(48, 32, 7)
    y = np.asarray(Image.fromarray(ev).convert("YCbCr")).astype(np.float64)
    for sx, sy in [(2, 1), (2, 2), (4, 2), (1, 2)]:
        cc = y[..., 1:].reshape(32 // sy, sy, 48 // sx, sx, 2).mean((1, 3))
        yy = y[..., 0].reshape(32 // sy, sy, 48 // sx, sx).transpose(0, 2, 1, 3).reshape(32 // sy, 48 // sx, sx * sy)
        up = np.rint(np.dstack([y[..., 0], np.kron(cc[..., 0], np.ones((sy, sx))), np.kron(cc[..., 1], np.ones((sy, sx)))])).astype(np.uint8)
        near = np.asarray(Image.fromarray(up, "YCbCr").convert("RGB"))
        c.add("tiff", f"ycbcr{sx}{sy}.tif", tiff_file(48, 32, tiff_tags(8, 3, 6, rows=32, t530=(3, [sx, sy])), [np.rint(np.dstack([yy, cc])).astype(np.uint8).tobytes()]), near, 1, 3)
    # Pillow writes through libtiff itself.
    for comp in ["tiff_lzw", "tiff_adobe_deflate", "packbits", "jpeg", "zstd", "lzma", "webp", "group3", "group4", "tiff_ccitt", "tiff_raw_16", "tiff_sgilog", "tiff_thunderscan"]:
        for mode in ["1", "L", "P", "RGB", "RGBA", "CMYK", "LA", "I;16", "F"]:
            im = Image.fromarray(a)
            im = Image.fromarray(g.astype(np.uint16) * 257) if mode == "I;16" else Image.fromarray(linear(g).astype(np.float32)) if mode == "F" else im.convert(mode)
            for tw in (None, 32):
                try:
                    data = pil(im, "TIFF", compression=comp, **({"tiffinfo": {322: tw, 323: 32}} if tw else {}))
                    ref = tone(np.asarray(im)) if mode == "F" else g if mode == "I;16" else np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))
                except Exception as e:
                    if tw is None:
                        c.skipped.append(f"tiff {comp} {mode}: {e}")
                    continue
                if mode == "CMYK":
                    if comp in ("jpeg", "webp"):
                        continue
                    ref = 255 - np.asarray(im).astype(int)
                    ref = ref[..., :3] * ref[..., 3:] / 255.0
                c.add("tiff", f"pillow_{comp}_{mode.replace(';', '')}{'_tiles' if tw else ''}.tif", data, ref, 1.2 if comp in ("jpeg", "webp") or mode in "CMYK F" else 0.6, 6 if comp in ("jpeg", "webp") else 2, "Pillow/libtiff")
    ex = Image.Exif()
    ex[271], ex[272] = "Kova", "Kova One"
    im = Image.fromarray(a[..., :3])
    c.add("tiff", "exif_icc.tif", pil(im, "TIFF", exif=ex, icc_profile=ICC_SRGB), a[..., :3], 1, 2, "Pillow")
    for args in (["-compression_algo", "lzw"], ["-compression_algo", "deflate"], ["-compression_algo", "packbits"], ["-compression_algo", "raw"]):
        for pix, arr in [("rgb24", a[..., :3].copy()), ("rgba", a), ("gray", g), ("rgb48le", a[..., :3].astype("<u2") * 257), ("gray16le", g.astype("<u2") * 257)]:
            data = ff_encode(arr, pix, args, "tif")
            if data:
                c.add("tiff", f"ffmpeg_{args[1]}_{pix}.tif", data, a[..., :3] if pix == "rgb48le" else g if pix == "gray16le" else arr, 0.6, 1, "FFmpeg")


# ---------------------------------------------------------------- JPEG 2000

@family
def g_jp2(c):
    for i, (w, h) in enumerate([(16, 16), (61, 45), (160, 120)]):
        a = picture(w, h, i, True)
        for mode in ["L", "LA", "RGB", "RGBA"]:
            im = Image.fromarray(a).convert(mode)
            ref = np.asarray(im.convert("RGBA"))
            for ext in ["jp2", "j2k"]:
                for name, kw in {"lossless": dict(irreversible=False), "lossy": dict(irreversible=True, quality_mode="dB", quality_layers=[50]), "tiles": dict(irreversible=False, tile_size=(32, 32)), "rlcp": dict(irreversible=False, progression="RLCP", num_resolutions=3)}.items():
                    data = pil(im, "JPEG2000", no_jp2=ext == "j2k", **kw)
                    c.add("jp2", f"{mode}_{name}_{w}x{h}.{ext}", data, ref, 1.5 if name == "lossy" else 0, 5 if name == "lossy" else 0, "Pillow/OpenJPEG")
        g16 = Image.fromarray(grey(a).astype(np.uint16) * 257)
        c.add("jp2", f"grey16_{w}x{h}.jp2", pil(g16, "JPEG2000", irreversible=False), grey(a), 0.6, 1, "Pillow/OpenJPEG")
    a = picture(64, 48, 3)
    for pix, arr, ref in [("rgb24", a, a), ("gray", grey(a), grey(a)), ("rgb48le", a.astype("<u2") * 257, a), ("gray16le", grey(a).astype("<u2") * 257, grey(a))]:
        for ext in ("jp2", "j2k"):
            for pred in ("dwt97int", "dwt53"):
                data = ff_encode(arr, pix, ["-c:v", "jpeg2000", "-pred", pred, "-q:v", "1"], ext)
                if data:
                    c.add("jp2", f"ffmpeg_{pix}_{pred}.{ext}", data, ref, 2, 8, "FFmpeg")
    for sub in ("yuv420p", "yuv422p", "yuv444p"):
        data = ff_encode(a, "rgb24", ["-vf", f"scale=out_range=full:flags=accurate_rnd,format={sub}", "-c:v", "jpeg2000", "-q:v", "1"], "jp2")
        if data:
            c.add("jp2", f"ffmpeg_{sub}.jp2", data, shown(data), 3, 70, "FFmpeg, reference by Pillow")
    big = picture(1024, 700, 2)
    data = pil(Image.fromarray(big), "JPEG2000", irreversible=False)
    c.add("jp2", "reduced.jp2", data, np.asarray(Image.fromarray(big).resize((512, 350), Image.BOX)), 2, 20, "Pillow/OpenJPEG", side=400)


# ---------------------------------------------------------------- AVIF, HEIF, JPEG XL

M2020 = np.array([[1.660491, -0.587641, -0.072850], [-0.124550, 1.132900, -0.008349], [-0.018151, -0.100579, 1.118730]])
MP3 = np.array([[1.224940, -0.224940, 0], [-0.042057, 1.042057, 0], [-0.019638, -0.078636, 1.098274]])


def pq(nits):
    y = np.power(np.clip(nits, 0, 10000) / 10000, 0.1593017578125)
    return np.power((0.8359375 + 18.8515625 * y) / (1 + 18.6875 * y), 78.84375)


def hlg(e):
    e = np.clip(e, 0, 1)
    return np.where(e <= 1 / 12, np.sqrt(3 * e), 0.17883277 * np.log(np.maximum(12 * e - 0.28466892, 1e-9)) + 0.55991073)


def hdr_shown(light, nits=1000):
    """Light in units of diffuse white as the viewer presents it on a standard screen."""
    return tone(np.clip(light, 0, None) / math.sqrt(nits / 203), 0.6)


def hdr_pair(w, h, curve):
    """Stored 16 bit BT.2020 values and what they should look like."""
    a = linear(picture(w, h, 3)) * 0.9 * np.linspace(0.3, 1, w)[None, :, None] + 0.004
    if curve == "pq":
        nits = a * 900
        stored, light = pq(nits), nits / 203
    else:
        y = a @ np.array([0.2627, 0.678, 0.0593])
        stored, light = hlg(a), a * np.power(y, 0.2)[..., None] * 1000 / 203
    return np.rint(stored * 65535).astype("<u2"), hdr_shown(light @ M2020.T)


def rotated(a, quarter, mirror):
    a = np.rot90(a, quarter)
    return a[::-1] if mirror == 0 else a[:, ::-1] if mirror == 1 else a


@family
def g_avif(c):
    for i, (w, h) in enumerate([(16, 16), (65, 43), (200, 120)]):
        a = picture(w, h, i, True)
        for alpha in (False, True):
            src = a if alpha else a[..., :3]
            for sub in ("4:4:4", "4:2:2", "4:2:0", "4:0:0"):
                data = pil(Image.fromarray(src), "AVIF", quality=95, subsampling=sub, speed=8)
                c.add("avif", f"{'rgba' if alpha else 'rgb'}_{sub.replace(':', '')}_{w}x{h}.avif", data, shown(data), 1, 8, "Pillow/libavif")
        data = pil(Image.fromarray(a[..., :3]), "AVIF", quality=100, subsampling="4:4:4", tile_rows=1, tile_cols=1, range="limited", speed=8)
        c.add("avif", f"limited_{w}x{h}.avif", data, a[..., :3], 2.5, 8, "Pillow/libavif")
    a = picture(96, 64, 5)
    for pix in ("yuv420p10le", "yuv422p10le", "yuv444p10le", "yuv420p12le", "yuv444p12le", "gbrp", "gbrp10le", "gray", "gray10le"):
        g = pix.startswith("gray")
        src = np.dstack([grey(a)] * 3) if g else a
        data = ff_encode(src.astype("<u2") * 257, "rgb48le", ["-vf", f"scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format={pix}", "-c:v", "libaom-av1", "-crf", "2", "-still-picture", "1", "-cpu-used", "8", *([] if "gbr" in pix else ["-colorspace", "bt709", "-color_range", "tv"]), "-color_primaries", "bt709", "-color_trc", "iec61966-2-1"], "avif")
        if data:
            c.add("avif", f"aom_{pix}.avif", data, grey(a) if g else a, 3, 40, "FFmpeg/libaom")
    for curve, trc in (("pq", "smpte2084"), ("hlg", "arib-std-b67")):
        stored, ref = hdr_pair(96, 64, curve)
        data = ff_encode(stored, "rgb48le", ["-vf", f"scale=out_color_matrix=bt2020:out_range=pc:flags=accurate_rnd+full_chroma_int,format=yuv444p10le,setparams=color_primaries=bt2020:color_trc={trc}:colorspace=bt2020nc:range=pc", "-c:v", "libaom-av1", "-crf", "1", "-still-picture", "1", "-cpu-used", "8"], "avif")
        c.add("avif", f"{curve}_bt2020.avif", data, ref, 3, 16, "FFmpeg/libaom")
    p3 = np.clip(srgb(linear(a) @ np.linalg.inv(MP3).T), 0, 1)
    data = ff_encode(np.rint(p3 * 65535).astype("<u2"), "rgb48le", ["-vf", "scale=out_color_matrix=bt709:out_range=pc:flags=accurate_rnd+full_chroma_int,format=yuv444p10le,setparams=color_primaries=smpte432:color_trc=iec61966-2-1:colorspace=bt709:range=pc", "-c:v", "libaom-av1", "-crf", "1", "-still-picture", "1", "-cpu-used", "8"], "avif")
    c.add("avif", "display_p3.avif", data, a, 3, 16, "FFmpeg/libaom")
    frames = [Image.fromarray(picture(48, 32, k, True)) for k in range(4)]
    data = pil(frames[0], "AVIF", save_all=True, append_images=frames[1:], duration=100, quality=95)
    c.add("avif", "sequence.avif", data, shown(data), 1, 8, "Pillow/libavif")
    for o in range(1, 9):
        ex = Image.Exif()
        ex[274] = o
        data = pil(Image.fromarray(a), "AVIF", quality=95, subsampling="4:4:4", exif=ex)
        im = Image.open(io.BytesIO(data))
        base = np.asarray(im.convert("RGB"))
        ref = {1: base, 2: base[:, ::-1], 3: base[::-1, ::-1], 4: base[::-1], 5: base.transpose(1, 0, 2), 6: base.transpose(1, 0, 2)[:, ::-1], 7: base[::-1, ::-1].transpose(1, 0, 2), 8: base.transpose(1, 0, 2)[::-1]}
        c.add("avif", f"orientation{o}.avif", data, ref[o], 2, 8, "Pillow/libavif")
    data = pil(Image.fromarray(a), "AVIF", quality=95, icc_profile=ICC_SRGB, subsampling="4:4:4")
    c.add("avif", "icc.avif", data, a, 2, 8, "Pillow/libavif")


@family
def g_heif(c):
    from heif_writer import aux_alpha, box, full_box, heif, hevc_picture, ispe, nclx
    png = Path(TEMP) / "src.png"

    def code(a, pix, full=1, matrix="bt709"):
        if a.dtype == np.uint8:
            Image.fromarray(a).save(png)
            src = png
        else:
            src = Path(TEMP) / "src16.png"
            src.write_bytes(ff_encode(a, "rgb48le", [], "png"))
        rng = "pc" if full else "tv"
        vf = f"scale=out_color_matrix={matrix}:out_range={rng}:flags=accurate_rnd+full_chroma_int"
        return hevc_picture(FFMPEG, src, pix, f"crf=1:range={'full' if full else 'limited'}", vf)

    def still(cfg, data, w, h, colour, extra=()):
        props = [box(b"hvcC", cfg), ispe(w, h), colour, *extra]
        return heif([(1, b"hvc1", data, list(range(1, len(props) + 1)))], 1, props)

    a = picture(96, 64, 2)
    for w, h in [(96, 64), (64, 96), (160, 128)]:
        b = picture(w, h, w)
        for pix in ("yuv420p", "yuv422p", "yuv444p", "yuv420p10le", "yuv422p10le", "yuv444p10le", "gray"):
            for full in (0, 1):
                ref = np.dstack([grey(b)] * 3) if pix == "gray" else b
                cfg, data = code(ref, pix, full)
                c.add("heif", f"{pix}_{'full' if full else 'limited'}_{w}x{h}.heic", still(cfg, data, w, h, nclx(1, full)), ref, 5, 90, "FFmpeg/x265")
    cfg, data = code(a, "yuv444p")
    for q in range(4):
        for m in (0, 1, 2):
            extra = [box(b"irot", bytes([q]))] if q else []
            extra += [box(b"imir", bytes([m]))] if m < 2 else []
            c.add("heif", f"irot{q}_imir{m}.heic", still(cfg, data, 96, 64, nclx(1, 1), extra), rotated(a, q, m), 3, 20, "FFmpeg/x265")
    clap = box(b"clap", struct.pack(">IIIIiIiI", 60, 1, 40, 1, -10, 1, 4, 1))
    x0, y0 = int(48 - 10 - 30), int(32 + 4 - 20)
    c.add("heif", "clap.heic", still(cfg, data, 96, 64, nclx(1, 1), [clap]), a[y0:y0 + 40, x0:x0 + 60], 3, 20, "FFmpeg/x265")
    al = picture(96, 64, 4, True)
    cfg, data = code(al[..., :3], "yuv444p")
    acfg, adata = code(al[..., 3], "gray")
    props = [box(b"hvcC", cfg), ispe(96, 64), nclx(1, 1), box(b"hvcC", acfg), aux_alpha()]
    c.add("heif", "alpha.heic", heif([(1, b"hvc1", data, [1, 2, 3]), (2, b"hvc1", adata, [4, 2, 5])], 1, props, [(b"auxl", 2, [1])]), al, 3, 20, "FFmpeg/x265")
    big = picture(180, 120, 6)
    pad = np.pad(big, ((0, 8), (0, 12), (0, 0)), mode="edge")
    tiles, cfg = [], None
    for y in (0, 64):
        for x in (0, 64, 128):
            t = np.pad(pad[y:y + 64, x:x + 64], ((0, 0), (0, 64 - pad[y:y + 64, x:x + 64].shape[1]), (0, 0)), mode="edge")
            cfg, d = code(t, "yuv444p")
            tiles.append(d)
    items = [(1, b"grid", struct.pack(">BBBBHH", 0, 0, 1, 2, 180, 120), [3, 4])] + [(i + 2, b"hvc1", d, [1, 2, 4]) for i, d in enumerate(tiles)]
    c.add("heif", "grid.heic", heif(items, 1, [box(b"hvcC", cfg), ispe(64, 64), ispe(180, 120), nclx(1, 1)], [(b"dimg", 1, list(range(2, 8)))]), big, 4, 30, "FFmpeg/x265")
    for curve, trc in (("pq", 16), ("hlg", 18)):
        stored, ref = hdr_pair(96, 64, curve)
        cfg, data = code(stored, "yuv444p10le", 1, "bt2020")
        c.add("heif", f"{curve}.heic", still(cfg, data, 96, 64, nclx(9, 1, 9, trc)), ref, 3, 16, "FFmpeg/x265")
        c.add("heif", f"{curve}.hif", still(cfg, data, 96, 64, nclx(9, 1, 9, trc)), ref, 3, 16, "FFmpeg/x265")
    cfg1, d1 = code(picture(96, 64, 8), "yuv444p")
    cfg2, d2 = code(picture(96, 64, 9), "yuv444p")
    two = heif([(1, b"hvc1", d1, [1, 2, 3]), (2, b"hvc1", d2, [4, 2, 3])], 1, [box(b"hvcC", cfg1), ispe(96, 64), nclx(1, 1), box(b"hvcC", cfg2)])
    c.add("heif", "two_images0.heic", two, picture(96, 64, 8), 3, 20, "FFmpeg/x265", page=0)
    c.add("heif", "two_images1.heic", two, picture(96, 64, 9), 3, 20, "FFmpeg/x265", page=1)
    cfg, data = code(a, "yuv444p")
    prof = box(b"colr", b"prof" + ICC_SRGB)
    c.add("heif", "icc.heic", still(cfg, data, 96, 64, nclx(1, 1), [prof]), a, 3, 20, "FFmpeg/x265")
    ex = Image.Exif()
    ex[271], ex[272] = "Kova", "Kova One"
    item = struct.pack(">I", 6) + b"Exif\0\0" + ex.tobytes()[6:]
    c.add("heif", "exif.heic", heif([(1, b"hvc1", data, [1, 2, 3]), (2, b"Exif", item, [])], 1, [box(b"hvcC", cfg), ispe(96, 64), nclx(1, 1)], [(b"cdsc", 2, [1])]), a, 3, 20, "FFmpeg/x265")


def jxl_frames(frames):
    """Lossless animated JPEG XL with ten frames per second. The encoder hands out the stream in pieces."""
    h, w = frames[0].shape[:2]
    r = subprocess.run([FFMPEG, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", "10", "-i", "-", "-c:v", "libjxl_anim", "-distance", "0", "-f", "image2pipe", "-"], input=np.stack(frames).tobytes(), capture_output=True, check=True)
    return r.stdout


@family
def g_jxl(c):
    for i, (w, h) in enumerate([(1, 1), (17, 31), (160, 100), (300, 270)]):
        a = picture(w, h, i, True)
        g = grey(a)
        for pix, arr, ref in [("rgb24", a[..., :3].copy(), a[..., :3]), ("rgba", a, a), ("gray", g, g), ("ya8", np.dstack([g, a[..., 3]]), np.dstack([g, g, g, a[..., 3]])),
                              ("rgb48le", a[..., :3].astype("<u2") * 257, a[..., :3]), ("rgba64le", a.astype("<u2") * 257, a), ("gray16le", g.astype("<u2") * 257, g)]:
            for name, args in {"lossless": ["-distance", "0"], "lossless_modular": ["-distance", "0", "-modular", "1"], "d1": ["-distance", "0.5"], "xyb": ["-distance", "0.5", "-xyb", "1"]}.items():
                data = ff_encode(arr, pix, ["-vf", "setparams=color_primaries=bt709:color_trc=iec61966-2-1", "-c:v", "libjxl", *args], "jxl")
                if data:
                    low = name.startswith("lossless")
                    c.add("jxl", f"{pix}_{name}_{w}x{h}.jxl", data, ref, 0.6 if low else 4, 1 if low else 40, "FFmpeg/libjxl")
    a = picture(120, 80, 3)
    lin = linear(a)
    f = lin.astype("<f4")
    data = ff_encode(f, "rgbf32le", ["-vf", "setparams=color_primaries=bt709:color_trc=linear:colorspace=gbr:range=pc", "-c:v", "libjxl", "-distance", "0"], "jxl")
    if data:
        c.add("jxl", "float_linear.jxl", data, tone(lin), 1, 3, "FFmpeg/libjxl")
    for curve, trc in (("pq", "smpte2084"), ("hlg", "arib-std-b67")):
        stored, ref = hdr_pair(96, 64, curve)
        for dist in ("0", "0.3"):
            data = ff_encode(stored, "rgb48le", ["-vf", f"setparams=color_primaries=bt2020:color_trc={trc}:colorspace=gbr:range=pc", "-c:v", "libjxl", "-distance", dist], "jxl")
            if data:
                c.add("jxl", f"{curve}_{dist}.jxl", data, ref, 1 if dist == "0" else 4, 3 if dist == "0" else 24, "FFmpeg/libjxl")
    data = jxl_frames([picture(48, 32, k, True) for k in range(4)])
    c.add("jxl", "animated.jxl", data, picture(48, 32, 0, True), 0, 1, "FFmpeg/libjxl")


def one(job):
    """One family in a process of its own, so that slow encoders run side by side."""
    global RNG
    out, name = job
    RNG = np.random.default_rng(zlib.crc32(name.encode()))
    c = Corpus(out)
    try:
        FAMILIES[name](c)
    finally:
        shutil.rmtree(TEMP, ignore_errors=True)
    return name, c.items, c.skipped


# ---------------------------------------------------------------- SVG

@family
def g_svg(c):
    """Everything is aligned to whole pixels at 256 pixels, so edges need no assumptions on smoothing."""
    import base64, gzip
    n = 256
    ns = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'

    def canvas(*boxes, w=n, h=n):
        a = np.zeros((h, w, 4), np.uint8)
        for x, y, bw, bh, col in boxes:
            a[y:y + bh, x:x + bw] = col if len(col) == 4 else (*col, 255)
        return a

    def add(name, text, ref, tol=0.3, peak=2, side=n, pack=None):
        data = text if isinstance(text, bytes) else text.encode("utf-8")
        c.add("svg", name + (".svgz" if pack else ".svg"), pack(data) if pack else data, ref, tol, peak, "SVG 1.1", side=side)
    red, green, blue = (255, 0, 0), (0, 128, 0), (0, 0, 255)
    two = canvas((0, 0, 128, 128, red), (128, 128, 128, 128, blue))
    body = '<rect width="8" height="8" fill="red"/><rect x="8" y="8" width="8" height="8" fill="#00f"/>'
    for name, head in {"viewbox": 'viewBox="0 0 16 16"', "size": 'width="16" height="16"', "both": 'width="64" height="64" viewBox="0 0 16 16"', "mm": 'width="20mm" height="20mm" viewBox="0 0 16 16"',
                       "offset": 'viewBox="0 0 16 16" x="4" version="1.1"', "percent": 'width="100%" height="100%" viewBox="0 0 16 16"'}.items():
        add(name, f"<svg {ns} {head}>{body}</svg>", two)
    whole = f'<svg {ns} viewBox="0 0 16 16">{body}</svg>'
    add("gzip", whole, two, pack=gzip.compress)
    add("gzip_stored", whole, two, pack=lambda d: gzip.compress(d, 0))
    add("bom", "\ufeff" + whole, two)
    add("xml_head", '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n<!-- Kommentar -->\n' + whole, two)
    add("doctype", '<?xml version="1.0"?><!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">' + whole, two)
    add("utf16le", ("\ufeff" + '<?xml version="1.0" encoding="UTF-16"?>' + whole).encode("utf-16-le"), two)
    add("utf16be", ("\ufeff" + whole).encode("utf-16-be"), two)
    add("latin1", ('<?xml version="1.0" encoding="ISO-8859-1"?><!-- \u00e4\u00f6\u00fc -->' + whole).encode("latin-1"), two)
    add("entity", f'<!DOCTYPE svg [<!ENTITY rot "red"><!ENTITY ns_svg "http://www.w3.org/2000/svg">]><svg xmlns="&ns_svg;" viewBox="0 0 16 16"><rect width="8" height="8" fill="&rot;"/><rect x="8" y="8" width="8" height="8" fill="blue"/></svg>', two)
    add("css", f'<svg {ns} viewBox="0 0 16 16"><style>.a{{fill:red}} #b{{fill:blue}}</style><rect class="a" width="8" height="8"/><rect id="b" x="8" y="8" width="8" height="8"/></svg>', two)
    add("style_attribute", f'<svg {ns} viewBox="0 0 16 16"><rect style="fill:rgb(255,0,0)" width="8" height="8"/><rect style="fill:rgb(0%,0%,100%)" x="8" y="8" width="8" height="8"/></svg>', two)
    add("use", f'<svg {ns} viewBox="0 0 16 16"><defs><rect id="r" width="8" height="8"/></defs><use xlink:href="#r" fill="red"/><use href="#r" x="8" y="8" fill="blue"/></svg>', two)
    add("symbol", f'<svg {ns} viewBox="0 0 16 16"><symbol id="s" viewBox="0 0 1 1"><rect width="1" height="1"/></symbol><use xlink:href="#s" width="8" height="8" fill="red"/><use xlink:href="#s" x="8" y="8" width="8" height="8" fill="blue"/></svg>', two)
    add("path", f'<svg {ns} viewBox="0 0 16 16"><path d="M0 0H8V8H0z" fill="red"/><path d="m8 8 l8 0 0 8 -8 0 z" fill="blue"/></svg>', two)
    add("polygon", f'<svg {ns} viewBox="0 0 16 16"><polygon points="0,0 8,0 8,8 0,8" fill="red"/><polyline points="8 8 16 8 16 16 8 16" fill="blue"/></svg>', two)
    add("transform", f'<svg {ns} viewBox="0 0 16 16"><g transform="scale(8)"><rect width="1" height="1" fill="red"/><g transform="translate(1 1)"><rect width="1" height="1" fill="blue"/></g></g></svg>', two)
    add("matrix", f'<svg {ns} viewBox="0 0 16 16"><rect transform="matrix(8 0 0 8 0 0)" width="1" height="1" fill="red"/><rect transform="rotate(180 8 8)" width="8" height="8" fill="blue"/></svg>', two)
    add("nested", f'<svg {ns} viewBox="0 0 16 16"><svg width="8" height="8" viewBox="0 0 1 1"><rect width="1" height="1" fill="red"/></svg><svg x="8" y="8" width="8" height="8"><rect width="99" height="99" fill="blue"/></svg></svg>', two)
    add("clip", f'<svg {ns} viewBox="0 0 16 16"><clipPath id="c"><rect width="8" height="8"/></clipPath><rect width="16" height="16" fill="red" clip-path="url(#c)"/><rect x="8" y="8" width="8" height="8" fill="blue"/></svg>', two)
    add("mask", f'<svg {ns} viewBox="0 0 16 16"><mask id="c"><rect width="8" height="8" fill="white"/></mask><rect width="16" height="16" fill="red" mask="url(#c)"/><rect x="8" y="8" width="8" height="8" fill="blue"/></svg>', two)
    add("stroke", f'<svg {ns} viewBox="0 0 16 16"><path d="M0 4H8" stroke="red" stroke-width="8"/><path d="M8 12H16" stroke="blue" stroke-width="8"/></svg>', two)
    add("switch", f'<svg {ns} viewBox="0 0 16 16"><switch><rect requiredExtensions="x" width="16" height="16"/><g>{body}</g></switch></svg>', two)
    add("hidden", f'<svg {ns} viewBox="0 0 16 16">{body}<rect width="16" height="16" display="none"/><rect width="16" height="16" visibility="hidden"/></svg>', two)
    for op, a8 in [("0.5", 128), ("0.25", 64), ("0.75", 191)]:
        add(f"opacity_{op}", f'<svg {ns} viewBox="0 0 16 16"><rect width="16" height="16" fill="green" opacity="{op}"/></svg>', canvas((0, 0, n, n, (*green, a8))), 1, 2)
        add(f"fill_opacity_{op}", f'<svg {ns} viewBox="0 0 16 16"><rect width="16" height="16" fill="green" fill-opacity="{op}"/></svg>', canvas((0, 0, n, n, (*green, a8))), 1, 2)
    u = (np.arange(n) + 0.5) / n
    ramp = np.dstack([np.tile(np.rint(255 * (1 - u)), (n, 1)), np.zeros((n, n)), np.tile(np.rint(255 * u), (n, 1))]).astype(np.uint8)
    stops = '<stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/>'
    add("gradient_linear", f'<svg {ns} viewBox="0 0 16 16"><linearGradient id="g">{stops}</linearGradient><rect width="16" height="16" fill="url(#g)"/></svg>', ramp, 1, 3)
    add("gradient_vertical", f'<svg {ns} viewBox="0 0 16 16"><linearGradient id="g" x2="0" y2="1">{stops}</linearGradient><rect width="16" height="16" fill="url(#g)"/></svg>', ramp.transpose(1, 0, 2), 1, 3)
    add("gradient_user", f'<svg {ns} viewBox="0 0 16 16"><linearGradient id="g" gradientUnits="userSpaceOnUse" x1="0" x2="16" y1="0" y2="0">{stops}</linearGradient><rect width="16" height="16" fill="url(#g)"/></svg>', ramp, 1, 3)
    y, x = (np.mgrid[0:n, 0:n] + 0.5) / n
    r = np.clip(np.hypot(x - 0.5, y - 0.5) / 0.5, 0, 1)
    add("gradient_radial", f'<svg {ns} viewBox="0 0 16 16"><radialGradient id="g">{stops}</radialGradient><rect width="16" height="16" fill="url(#g)"/></svg>', np.dstack([255 * (1 - r), 0 * r, 255 * r]), 1.2, 4)
    dist = np.hypot(np.mgrid[0:n, 0:n][1] + 0.5 - 128, np.mgrid[0:n, 0:n][0] + 0.5 - 128)
    disc = canvas((0, 0, n, n, green))
    disc[..., 3] = np.clip((96 - dist + 0.5) * 255, 0, 255)
    for name, shape in {"circle": '<circle cx="8" cy="8" r="6" fill="green"/>', "ellipse": '<ellipse cx="8" cy="8" rx="6" ry="6" fill="green"/>', "arc": '<path d="M2 8a6 6 0 1 1 12 0a6 6 0 1 1-12 0z" fill="green"/>',
                        "rounded": '<rect x="2" y="2" width="12" height="12" rx="6" fill="green"/>'}.items():
        add(name, f'<svg {ns} viewBox="0 0 16 16">{shape}</svg>', disc, 1, 30)
    im = picture(256, 256, 5, True)
    for kind in ("png", "jpeg", "gif", "webp"):
        src = Image.fromarray(im if kind == "png" else im[..., :3])
        data = pil(src, kind, **({"quality": 95, "subsampling": 0} if kind == "jpeg" else {"lossless": True} if kind == "webp" else {}))
        uri = f"data:image/{kind};base64," + base64.b64encode(data).decode()
        for link in ("xlink:href", "href"):
            add(f"image_{kind}_{link[:2]}", f'<svg {ns} viewBox="0 0 256 256"><image {link}="{uri}" width="256" height="256"/></svg>', shown(data), 1.5, 12)
    inner = base64.b64encode(whole.encode()).decode()
    add("image_svg", f'<svg {ns} viewBox="0 0 16 16"><image xlink:href="data:image/svg+xml;base64,{inner}" width="16" height="16"/></svg>', two)
    for w, h in [(256, 128), (128, 256), (256, 1), (256, 100)]:
        add(f"aspect_{w}x{h}", f'<svg {ns} viewBox="0 0 {w} {h}"><rect width="{w}" height="{h}" fill="green"/></svg>', canvas((0, 0, w, h, green), w=w, h=h))
    # References out of the file must show nothing.
    out = Path(TEMP) / "secret.png"
    out.write_bytes(pil(Image.new("RGB", (4, 4), "red"), "PNG"))
    for name, ref in {"file": out.as_uri(), "path": str(out), "http": "http://127.0.0.1:9/a.png", "unc": "//127.0.0.1/x/a.png", "encoded": out.as_uri().replace("file", "&#102;ile")}.items():
        add(f"external_{name}", f'<svg {ns} viewBox="0 0 16 16">{body}<image xlink:href="{ref}" width="16" height="16"/></svg>', two)
    big = canvas((0, 0, 1024, 1024, red), (1024, 1024, 1024, 1024, blue), w=2048, h=2048)
    c.add("svg", "full.svg", whole.encode(), big, 0.3, 2, "SVG 1.1")


# ---------------------------------------------------------------- OpenRaster and Krita

@family
def g_ora(c):
    import zipfile
    a = picture(80, 60, 4, True)
    for kind, ext, mime in (("ora", "ora", "image/openraster"), ("kra", "kra", "application/x-krita")):
        for name in ("mergedimage.png", "preview.png"):
            for method in (0, 8):
                for mode, ref in (("RGBA", a), ("RGB", a[..., :3])):
                    b = io.BytesIO()
                    with zipfile.ZipFile(b, "w") as z:
                        z.writestr(zipfile.ZipInfo("mimetype"), mime)
                        z.writestr("stack.xml" if kind == "ora" else "maindoc.xml", "<image/>", method)
                        z.writestr(name, pil(Image.fromarray(ref, mode), "PNG"), method)
                    c.add("ora", f"{kind}_{name[:4]}_{method}_{mode}.{ext}", b.getvalue(), ref, 0, 0)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "image/openraster")
        z.writestr("stack.xml", "<image/>")
        z.writestr("Thumbnails/thumbnail.png", pil(Image.fromarray(a), "PNG"))
    c.add("ora", "thumbnail.ora", b.getvalue(), a, 0, 0)


# ---------------------------------------------------------------- OpenEXR

def exr_attr(name, kind, body):
    return name.encode() + b"\0" + kind.encode() + b"\0" + struct.pack("<I", len(body)) + body


def exr_predict(raw):
    """The byte reordering and differences before RLE and ZIP."""
    b = np.frombuffer(raw, np.uint8)
    t = np.concatenate([b[::2], b[1::2]]).astype(np.int32)
    d = t.copy()
    d[1:] = (t[1:] - t[:-1] + 384) & 255
    return d.astype(np.uint8).tobytes()


def exr_rle(raw):
    o, i = bytearray(), 0
    while i < len(raw):
        j = i
        while j < len(raw) and raw[j] == raw[i] and j - i < 128:
            j += 1
        if j - i >= 3:
            o += bytes([j - i - 1, raw[i]])
            i = j
        else:
            k = i
            while k < len(raw) and k - i < 127 and raw[k:k + 3] != raw[k:k + 1] * 3:
                k += 1
            o += bytes([256 - (k - i)]) + raw[i:k]
            i = k
    return bytes(o)


def exr_file(parts, comp=0, tile=None, order=0, extra=b"", at=(0, 0), window=None, single=None):
    """`parts` is a list of channel lists [(name, type 0 uint 1 half 2 float, values)]."""
    multi = len(parts) > 1 if single is None else not single
    heads, chunks = [], []
    lines = {3: 16, 6: 32}.get(comp, 1)
    for p, ch in enumerate(parts):
        ch = sorted(ch, key=lambda q: q[0])
        h, w = max(q[2].shape[0] for q in ch), max(q[2].shape[1] for q in ch)
        steps = [(max(1, round(h / q[2].shape[0])), max(1, round(w / q[2].shape[1]))) for q in ch]
        box = struct.pack("<4i", at[0], at[1], at[0] + w - 1, at[1] + h - 1)
        types = ["<u4", "<f2", "<f4"]
        body = b"".join(n.encode() + b"\0" + struct.pack("<iB3xii", t, 0, s[1], s[0]) for (n, t, _), s in zip(ch, steps)) + b"\0"
        head = exr_attr("channels", "chlist", body) + exr_attr("compression", "compression", bytes([comp])) + exr_attr("dataWindow", "box2i", box)
        head += exr_attr("displayWindow", "box2i", struct.pack("<4i", *window) if window else box) + exr_attr("lineOrder", "lineOrder", bytes([order]))
        head += exr_attr("pixelAspectRatio", "float", struct.pack("<f", 1)) + exr_attr("screenWindowCenter", "v2f", bytes(8)) + exr_attr("screenWindowWidth", "float", struct.pack("<f", 1)) + extra
        if tile:
            head += exr_attr("tiles", "tiledesc", struct.pack("<IIB", *tile, 0))
        blocks = [(x, y) for y in range(0, h, tile[1]) for x in range(0, w, tile[0])] if tile else [(0, y) for y in range(0, h, lines)]
        if multi:
            head += exr_attr("name", "string", b"teil%d" % p) + exr_attr("type", "string", b"tiledimage" if tile else b"scanlineimage") + exr_attr("chunkCount", "int", struct.pack("<i", len(blocks)))
        heads.append(head + b"\0")
        for x, y in blocks:
            raw = b""
            for yy in range(y, min(h, y + (tile[1] if tile else lines))):
                for (n, t, v), s in zip(ch, steps):
                    if (yy + at[1]) % s[0] == 0:
                        raw += v[yy // s[0], x // s[1]:(x + tile[0] if tile else w)].astype(types[t]).tobytes()
            data = raw
            if comp == 1:
                data = exr_rle(exr_predict(raw))
            elif 0 < comp < 4:
                data = zlib.compress(exr_predict(raw))
            if len(data) >= len(raw):
                data = raw
            pos = struct.pack("<4i", x // tile[0], y // tile[1], 0, 0) if tile else struct.pack("<i", y + at[1])
            chunks.append((p, (struct.pack("<i", p) if multi else b"") + pos + struct.pack("<i", len(data)) + data))
    out = bytearray(struct.pack("<II", 20000630, 2 | (0x200 if tile and not multi else 0) | (0x1000 if multi else 0)) + b"".join(heads) + (b"\0" if multi else b""))
    table = len(out)
    out += bytes(8 * len(chunks))
    seq = list(range(len(chunks)))
    for i in reversed(seq) if order == 1 else seq:
        struct.pack_into("<Q", out, table + 8 * i, len(out))
        out += chunks[i][1]
    return bytes(out)


def exr_library(ch, comp, tile=None):
    """The reference library packs what a short script can not: PIZ, PXR24, B44 and DWA."""
    import ctypes as C
    L = C.CDLL(str(Path(__file__).parent.parent / "build/deps/bin/OpenEXRCore-3_5.dll"))
    ch = sorted(ch, key=lambda q: q[0])
    h, w = ch[0][2].shape
    path = Path(TEMP) / f"e{os.getpid()}.exr"
    ctx, part, init = C.c_void_p(), C.c_int(), C.create_string_buffer(struct.pack("<Q", 112) + bytes(88) + struct.pack("<if", -1, -1) + bytes(8), 112)

    def ok(rc):
        assert rc == 0, rc
    ok(L.exr_start_write(C.byref(ctx), str(path).encode(), 0, init))
    ok(L.exr_add_part(ctx, b"a", 1 if tile else 0, C.byref(part)))
    ok(L.exr_initialize_required_attr_simple(ctx, 0, w, h, comp))
    if tile:
        ok(L.exr_set_tile_descriptor(ctx, 0, tile[0], tile[1], 0, 0))
    for n, t, _ in ch:
        ok(L.exr_add_channel(ctx, 0, n.encode(), t, 0, 1, 1))
    ok(L.exr_write_header(ctx))
    planes = [np.ascontiguousarray(v.astype("<f4")) for _, _, v in ch]
    lines = C.c_int(0)
    if not tile:
        ok(L.exr_get_scanlines_per_chunk(ctx, 0, C.byref(lines)))
    tw, th = tile or (w, lines.value)
    info, enc, first = C.create_string_buffer(64), C.create_string_buffer(520), True
    struct.pack_into("<Q", enc, 0, 520)
    for y in range(0, h, th):
        for x in range(0, w, tw):
            ok(L.exr_write_tile_chunk_info(ctx, 0, x // tw, y // th, 0, 0, info) if tile else L.exr_write_scanline_chunk_info(ctx, 0, y, info))
            ok((L.exr_encoding_initialize if first else L.exr_encoding_update)(ctx, 0, info, enc))
            at = struct.unpack_from("<Q", enc, 8)[0]
            for i, p in enumerate(planes):
                C.memmove(at + i * 48 + 28, struct.pack("<hHiiQ", 4, 2, 4, w * 4, p.ctypes.data + (y * w + x) * 4), 20)
            if first:
                ok(L.exr_encoding_choose_default_routines(ctx, 0, enc))
            ok(L.exr_encoding_run(ctx, 0, enc))
            first = False
    ok(L.exr_encoding_destroy(ctx, enc))
    ok(L.exr_finish(C.byref(ctx)))
    return path.read_bytes()


@family
def g_exr(c):
    w, h = 70, 41
    a = picture(w, h, 6, True)
    lin = linear(a[..., :3])
    al = a[..., 3] / 255.0
    rgb = [("R", lin[..., 0]), ("G", lin[..., 1]), ("B", lin[..., 2])]
    y = lin @ np.array([0.212639, 0.715169, 0.072192])
    show_rgb = tone(lin)
    show_a = np.dstack([tone(lin), a[..., 3]])
    pre = [(n, v * al) for n, v in rgb] + [("A", al)]
    for comp, cn in enumerate(["none", "rle", "zips", "zip"]):
        for t, tn in ((1, "half"), (2, "float")):
            for tile in (None, (32, 32), (16, 64)):
                x = f"{cn}_{tn}" + (f"_tile{tile[0]}x{tile[1]}" if tile else "")
                c.add("exr", f"rgb_{x}.exr", exr_file([[(n, t, v) for n, v in rgb]], comp, tile), show_rgb, 0.6, 1.5)
                c.add("exr", f"rgba_{x}.exr", exr_file([[(n, t, v) for n, v in pre]], comp, tile), show_a, 1, 3)
                c.add("exr", f"y_{x}.exr", exr_file([[("Y", t, y)]], comp, tile), tone(y), 0.6, 1.5)
        c.add("exr", f"decreasing_{cn}.exr", exr_file([[(n, 1, v) for n, v in rgb]], comp, order=1), show_rgb, 0.6, 1.5)
        for at in [(-5, -9), (100, 7), (3, 16)]:
            c.add("exr", f"window_{at[0]}_{at[1]}_{cn}.exr", exr_file([[(n, 1, v) for n, v in rgb]], comp, at=at, window=(0, 0, 99, 99)), show_rgb, 0.6, 1.5)
        many = exr_file([[(n, 1, v) for n, v in rgb], [("Y", 2, y)]], comp)
        c.add("exr", f"parts_{cn}.exr", many, show_rgb, 0.6, 1.5, page=0)
        c.add("exr", f"parts2_{cn}.exr", many, tone(y), 0.6, 1.5, page=1)
        c.add("exr", f"layer_{cn}.exr", exr_file([[("beauty." + n, 1, v) for n, v in rgb]], comp), show_rgb, 0.6, 1.5)
        c.add("exr", f"layers_{cn}.exr", exr_file([[(n, 1, v) for n, v in rgb] + [("depth.Z", 2, y * 99)]], comp), show_rgb, 0.6, 1.5)
        k = np.array([0.212639, 0.715169, 0.072192])
        ry, by = lin[..., 0] / np.maximum(y, 1e-6) - 1, lin[..., 2] / np.maximum(y, 1e-6) - 1
        flat = np.broadcast_to(linear(np.array([200, 90, 40]))[None, None], (h + 1, w, 3))
        fy = flat @ k
        c.add("exr", f"chroma_{cn}.exr", exr_file([[("Y", 1, y), ("RY", 1, ry), ("BY", 1, by)]], comp), show_rgb, 0.8, 2)
        c.add("exr", f"chroma420_{cn}.exr", exr_file([[("Y", 1, fy), ("RY", 1, (flat[..., 0] / fy - 1)[::2, ::2]), ("BY", 1, (flat[..., 2] / fy - 1)[::2, ::2])]], comp), tone(flat), 0.8, 2)
    # The same light described with BT.2020 primaries.
    wide = lin @ np.linalg.inv(M2020).T
    c.add("exr", "bt2020.exr", exr_file([[(n, 2, wide[..., i]) for i, n in enumerate("RGB")]], 3, extra=exr_attr("chromaticities", "chromaticities", struct.pack("<8f", 0.708, 0.292, 0.17, 0.797, 0.131, 0.046, 0.3127, 0.329))), show_rgb, 0.8, 2)
    c.add("exr", "bright.exr", exr_file([[(n, 1, v * 8) for n, v in rgb]], 3), tone(lin * 8), 0.8, 2)
    c.add("exr", "specials.exr", exr_file([[(n, 1, np.where(a[..., 0] > 240, np.inf, v)) for n, v in rgb]], 3), tone(np.where(a[..., :1] > 240, np.inf, lin)), 1, 3)
    c.add("exr", "b44_float.exr", exr_file([[(n, 2, v) for n, v in rgb]], 6), show_rgb, 0.6, 1.5)
    names = {4: "piz", 5: "pxr24", 6: "b44", 7: "b44a", 8: "dwaa", 9: "dwab", 10: "htj2k"}
    for comp, cn in names.items():
        # The core library writes 32 bit channels of B44 in the wrong order, so those come from exr_file.
        for t, tn in ((1, "half"),) if comp in (6, 7) else ((1, "half"), (2, "float")):
            for tile in (None, (32, 32)):
                try:
                    x = f"{cn}_{tn}" + ("_tile" if tile else "")
                    tol, peak = (0.6, 1.5) if comp in (4, 5, 10) else (3, 30)
                    c.add("exr", f"lib_rgb_{x}.exr", exr_library([(n, t, v) for n, v in rgb], comp, tile), show_rgb, tol, peak, "OpenEXR")
                    c.add("exr", f"lib_rgba_{x}.exr", exr_library([(n, t, v) for n, v in pre], comp, tile), show_a, tol + 1, peak + 4, "OpenEXR")
                    c.add("exr", f"lib_y_{x}.exr", exr_library([("Y", t, y)], comp, tile), tone(y), tol, peak, "OpenEXR")
                except AssertionError as e:
                    c.skipped.append(f"exr {cn} {tn} {tile}: {e}")
    for pix, arr, ref in [("gbrpf32le", lin[..., [1, 2, 0]].transpose(2, 0, 1), show_rgb), ("grayf32le", y, tone(y))]:
        for comp in ("none", "rle", "zip1", "zip16"):
            for fmt in ("half", "float"):
                b = np.ascontiguousarray(arr.astype("<f4"))
                data = ff_encode(b if b.ndim == 2 else b.reshape(3, h, w).transpose(1, 2, 0).copy().reshape(h, w, 3), pix, ["-c:v", "exr", "-compression", comp, "-format", fmt], "exr") if b.ndim == 2 else ff_planar(b, w, h, pix, ["-c:v", "exr", "-compression", comp, "-format", fmt], "exr")
                if data:
                    c.add("exr", f"ffmpeg_{pix}_{comp}_{fmt}.exr", data, ref, 0.8, 2, "FFmpeg")


def ff_planar(planes, w, h, pix, args, ext):
    out = Path(TEMP) / f"p{os.getpid()}.{ext}"
    out.unlink(missing_ok=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", pix, "-s", f"{w}x{h}", "-i", "-", *args, str(out)], input=planes.tobytes(), capture_output=True)
    return out.read_bytes() if out.exists() else None


# ---------------------------------------------------------------- JPEG XR

@family
def g_jxr(c):
    """Windows' own encoder, driven in one PowerShell process."""
    jobs, todo = [], []
    d = Path(TEMP)
    for k, (w, h) in enumerate([(1, 1), (16, 16), (37, 53), (130, 70)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        lin = np.dstack([linear(a[..., :3]), a[..., 3] / 255.0]).astype("<f4")
        q = quant(a, 5)
        for name, fmt, raw, ref in [
                ("grey", "Gray8", g, g), ("bgr", "Bgr24", a[..., [2, 1, 0]], a[..., :3]), ("rgb", "Rgb24", a[..., :3], a[..., :3]), ("bgra", "Bgra32", a[..., [2, 1, 0, 3]], a), ("bgrx", "Bgr32", a[..., [2, 1, 0, 3]], a[..., :3]),
                ("grey16", "Gray16", g.astype("<u2") * 257, g), ("rgb48", "Rgb48", a[..., :3].astype("<u2") * 257, a[..., :3]), ("rgba64", "Rgba64", a.astype("<u2") * 257, a),
                ("bgr555", "Bgr555", (q[0][..., 0] << 10 | q[0][..., 1] << 5 | q[0][..., 2]).astype("<u2"), q[1][..., :3]),
                ("float", "Rgba128Float", lin, np.dstack([tone(lin[..., :3]), a[..., 3]])), ("float3", "Rgb128Float", lin, tone(lin[..., :3])), ("greyfloat", "Gray32Float", linear(g).astype("<f4"), tone(linear(g)))]:
            for loss in (1, 0):
                raw = np.ascontiguousarray(raw)
                n = len(jobs)
                (d / f"{n}.raw").write_bytes(raw.tobytes())
                jobs.append(dict(i=n, w=w, h=h, f=fmt, s=raw.nbytes // h, l=loss))
                todo.append((f"{name}_{'lossless' if loss else 'q9'}_{w}x{h}.jxr", ref, loss, "float" in name))
    (d / "jobs.json").write_text(json.dumps(jobs))
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore, WindowsBase
Set-Location $args[0]
foreach ($j in Get-Content jobs.json | ConvertFrom-Json) {
  try {
    $b = [Windows.Media.Imaging.BitmapSource]::Create($j.w, $j.h, 96, 96, [Windows.Media.PixelFormats]::($j.f), $null, [IO.File]::ReadAllBytes("$PWD\\$($j.i).raw"), $j.s)
    $e = New-Object Windows.Media.Imaging.WmpBitmapEncoder
    if ($j.l) { $e.Lossless = $true } else { $e.ImageQualityLevel = 0.95 }
    $e.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($b))
    $s = [IO.File]::Create("$PWD\\$($j.i).jxr"); $e.Save($s); $s.Close()
  } catch { Write-Output "$($j.i) $($j.f): $_" }
}
"""
    (d / "jxr.ps1").write_text(script, encoding="utf-8")
    r = subprocess.run(["pwsh", "-NoProfile", "-Sta", "-File", str(d / "jxr.ps1"), str(d)], capture_output=True, text=True)
    c.skipped += [x for x in (r.stdout + r.stderr).splitlines() if x]
    for n, (name, ref, loss, fl) in enumerate(todo):
        f = d / f"{n}.jxr"
        if f.exists() and f.stat().st_size:
            c.add("jxr", name, f.read_bytes(), ref, 0.8 if loss else 6, (2 if loss else 45), "Windows")


# ---------------------------------------------------------------- Camera RAW (DNG)

@family
def g_raw(c):
    """DNG files with an sRGB camera, so developing them has to give the source back."""
    w, h = 160, 120
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    a = np.dstack([90 + 80 * np.sin(x / 40), 110 + 60 * np.sin(y / 30), 100 + 70 * np.cos((x + y) / 50)])
    # LibRaw brightens until one percent of the picture is white, so give it that.
    a[:, :4] = 255
    lin = linear(a)
    m = np.linalg.inv(np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.072175], [0.0193339, 0.119192, 0.9503041]]))
    ratio = [v for q in np.rint(m * 10000).astype(int).reshape(-1) for v in (int(q), 10000)]

    def dng(bits, photo, data, big=False, **more):
        base = {50706: (1, bytes([1, 4, 0, 0])), 50707: (1, bytes([1, 1, 0, 0])), 50708: (2, b"Kova Test\0"), 271: (2, b"Kova\0"), 272: (2, b"Test\0"), 50778: (3, [21]), 50728: (5, [1, 1, 1, 1, 1, 1]), 274: (3, [1]), 254: (4, [0])}
        t = tiff_tags(bits, 3 if photo == 34892 else 1, photo, rows=h)
        t.update(base)
        t.update({int(k[1:]): v for k, v in more.items()})
        # Signed fractions share their layout with the unsigned ones.
        b = bytearray(tiff_file(w, h, {**t, 50721: (5, [v & 0xFFFFFFFF for v in ratio])}, [data], big))
        e = ">" if big else "<"
        d = struct.unpack_from(e + "I", b, 4)[0]
        for i in range(struct.unpack_from(e + "H", b, d)[0]):
            if struct.unpack_from(e + "H", b, d + 2 + 12 * i)[0] == 50721:
                struct.pack_into(e + "H", b, d + 4 + 12 * i, 10)
        return bytes(b)
    for big in (False, True):
        o = ">u2" if big else "<u2"
        v = np.rint(lin * 65535).astype(o)
        c.add("raw", f"linear16{'_mm' if big else ''}.dng", dng(16, 34892, v.tobytes(), big, _50717=(4, [65535])), a, 2, 6, develop=1)
        for name, pat in {"rggb": (0, 1, 1, 2), "bggr": (2, 1, 1, 0), "grbg": (1, 0, 2, 1), "gbrg": (1, 2, 0, 1)}.items():
            pick = np.array(pat).reshape(2, 2)[y.astype(int) % 2, x.astype(int) % 2]
            for bits in (16, 14, 12, 10, 8):
                top, black = (1 << bits) - 1, (1 << bits) // 16
                s = np.rint(np.take_along_axis(lin, pick[..., None], 2)[..., 0] * (top - black) + black).astype(np.uint32)
                raw = s.astype(o).tobytes() if bits == 16 else b"".join(pack_msb(s, bits))
                c.add("raw", f"{name}{bits}{'_mm' if big else ''}.dng", dng(bits, 32803, raw, big, _33421=(3, [2, 2]), _33422=(1, bytes(pat)), _50717=(4, [top]), _50714=(4, [black])), a, 3 if bits > 8 else 5, 12 if bits > 8 else 18, develop=1)
    plain = np.rint(lin * 65535).astype("<u2").tobytes()

    def with_preview(jpg, pw, ph, **more):
        """Hangs a second directory with a JPEG behind the sensor data."""
        b = bytearray(dng(16, 34892, plain, False, _50717=(4, [65535]), **more))
        d = struct.unpack_from("<I", b, 4)[0]
        end = d + 2 + 12 * struct.unpack_from("<H", b, d)[0]
        at = len(b)
        struct.pack_into("<I", b, end, at)
        tags = [(254, 4, 1), (256, 4, pw), (257, 4, ph), (258, 3, 8), (259, 3, 6), (262, 3, 6), (277, 3, 3), (513, 4, at + 2 + 9 * 12 + 4), (514, 4, len(jpg))]
        return bytes(b + struct.pack("<H", 9) + b"".join(struct.pack("<HHII", k, f, 1, v) for k, f, v in tags) + bytes(4) + jpg)
    look = picture(w, h, 4)
    big, small = pil(Image.fromarray(look), "JPEG", quality=95), pil(Image.fromarray(look[::4, ::4]), "JPEG", quality=95)
    c.add("raw", "preview.dng", with_preview(big, w, h), shown(big), 1, 6)
    c.add("raw", "preview_turned.dng", with_preview(big, w, h, _274=(3, [6])), np.rot90(shown(big), -1), 1, 6)
    c.add("raw", "preview_unused.dng", with_preview(big, w, h), a, 2, 6, develop=1)
    c.add("raw", "preview_small.dng", with_preview(small, w // 4, h // 4), a, 2, 6)
    c.add("raw", "preview_none.dng", dng(16, 34892, plain, False, _50717=(4, [65535])), a, 2, 6)


# ---------------------------------------------------------------- KTX, KTX 2 and PVR

ETC_TABLE = [(2, 8), (5, 17), (9, 29), (13, 42), (18, 60), (24, 80), (33, 106), (47, 183)]
ETC_DIST = [3, 6, 11, 16, 23, 32, 41, 64]
EAC_TABLE = [(-3, -6, -9, -15), (-3, -7, -10, -13), (-2, -5, -8, -13), (-2, -4, -6, -13), (-3, -6, -8, -12), (-3, -7, -9, -11), (-4, -7, -8, -11), (-3, -5, -8, -11),
             (-2, -6, -8, -10), (-2, -5, -8, -10), (-2, -4, -8, -10), (-2, -5, -7, -10), (-3, -4, -7, -10), (-1, -2, -3, -10), (-4, -6, -8, -9), (-3, -5, -7, -9)]


def etc_block(b, punch=False, one=False):
    """One 8 byte ETC1 or ETC2 colour block as 4x4 RGBA, straight from the Khronos Data Format text."""
    v = int.from_bytes(b, "big")
    f = lambda hi, n: v >> (hi - n + 1) & ((1 << n) - 1)
    wide = lambda x, n: x << (8 - n) | x >> (2 * n - 8)
    clamp = lambda x: max(0, min(255, x))
    diff = f(33, 1)
    out = np.zeros((4, 4, 4), np.int32)
    index = lambda x, y: (v >> (16 + 4 * x + y) & 1) << 1 | (v >> (4 * x + y) & 1)

    def paint(cols, clear=True):
        for x in range(4):
            for y in range(4):
                i = index(x, y)
                out[y, x] = (0, 0, 0, 0) if punch and not diff and i == 2 and clear else (*map(clamp, cols[i]), 255)
        return out
    if diff or punch:
        base = [f(63, 5), f(55, 5), f(47, 5)]
        step = [((d + 4) & 7) - 4 for d in (f(58, 3), f(50, 3), f(42, 3))]
        other = [p + q for p, q in zip(base, step)]
        over = [not 0 <= o <= 31 for o in other]
        if any(over) and not one:
            if over[0]:
                a = [wide(f(60, 2) << 2 | f(57, 2), 4), wide(f(55, 4), 4), wide(f(51, 4), 4)]
                c = [wide(f(47, 4), 4), wide(f(43, 4), 4), wide(f(39, 4), 4)]
                d = ETC_DIST[f(35, 2) << 1 | f(32, 1)]
                return paint([a, [q + d for q in c], c, [q - d for q in c]])
            if over[1]:
                a4 = [f(62, 4), f(58, 3) << 1 | f(52, 1), f(51, 1) << 3 | f(49, 3)]
                c4 = [f(46, 4), f(42, 4), f(38, 4)]
                a, c = [wide(q, 4) for q in a4], [wide(q, 4) for q in c4]
                big = int((a[0] << 16 | a[1] << 8 | a[2]) >= (c[0] << 16 | c[1] << 8 | c[2]))
                d = ETC_DIST[f(34, 1) << 2 | f(32, 1) << 1 | big]
                return paint([[q + d for q in a], [q - d for q in a], [q + d for q in c], [q - d for q in c]])
            o = [wide(f(62, 6), 6), wide(f(56, 1) << 6 | f(54, 6), 7), wide(f(48, 1) << 5 | f(44, 2) << 3 | f(41, 3), 6)]
            hh = [wide(f(38, 5) << 1 | f(32, 1), 6), wide(f(31, 7), 7), wide(f(24, 6), 6)]
            vv = [wide(f(18, 6), 6), wide(f(12, 7), 7), wide(f(5, 6), 6)]
            for y in range(4):
                for x in range(4):
                    out[y, x] = [clamp((x * (q - p) + y * (r - p) + 4 * p + 2) >> 2) for p, q, r in zip(o, hh, vv)] + [255]
            return out
        pair = [[wide(q, 5) for q in base], [wide(q & 31, 5) for q in other]]
    else:
        pair = [[wide(f(63 - 8 * k, 4), 4) for k in range(3)], [wide(f(59 - 8 * k, 4), 4) for k in range(3)]]
    for x in range(4):
        for y in range(4):
            sub = (y if f(32, 1) else x) >= 2
            lo, hi = ETC_TABLE[f(39 - 3 * sub, 3)]
            i = index(x, y)
            m = (lo, hi, -lo, -hi)[i]
            if punch and not diff:
                m = (0, hi, 0, -hi)[i]
                if i == 2:
                    continue
            out[y, x] = [clamp(q + m) for q in pair[sub]] + [255]
    return out


def eac_block(b, mode):
    """mode 0: alpha of ETC2, 1: 11 bit unsigned, 2: 11 bit signed."""
    v = int.from_bytes(b, "big")
    base, mul = v >> 56, v >> 52 & 15
    t = EAC_TABLE[v >> 48 & 15]
    out = np.zeros((4, 4))
    if mode == 2:
        base = max(-127, base - 256 if base > 127 else base)
    for x in range(4):
        for y in range(4):
            i = v >> (45 - 3 * (4 * x + y)) & 7
            m = -t[i - 4] - 1 if i > 3 else t[i]
            if mode == 0:
                out[y, x] = max(0, min(255, base + m * mul))
            elif mode == 1:
                out[y, x] = max(0, min(2047, base * 8 + 4 + (m * mul * 8 if mul else m))) * 255 / 2047
            else:
                out[y, x] = (max(-1023, min(1023, base * 8 + (m * mul * 8 if mul else m))) / 1023 + 1) * 127.5
    return out


def etc_image(kind, raw, w, h):
    size = 16 if kind in ("a8", "rg", "rgs") else 8
    out = np.zeros(((h + 3) // 4 * 4, (w + 3) // 4 * 4, 4))
    out[..., 3] = 255
    for n in range(len(raw) // size):
        y, x = n // ((w + 3) // 4) * 4, n % ((w + 3) // 4) * 4
        b = raw[n * size:(n + 1) * size]
        t = out[y:y + 4, x:x + 4]
        if kind in ("r", "rs"):
            t[..., :3] = eac_block(b, 1 + (kind == "rs"))[..., None]
        elif kind in ("rg", "rgs"):
            t[..., 0], t[..., 1] = eac_block(b[:8], 1 + (kind == "rgs")), eac_block(b[8:], 1 + (kind == "rgs"))
        else:
            t[:] = etc_block(b[-8:], kind == "a1", kind == "etc1")
            if kind == "a8":
                t[..., 3] = eac_block(b[:8], 0)
    return out[:h, :w]


def pvrtc_image(raw, w, h, two):
    """PVRTC 1 from its description: two low images scaled up and a modulation value per pixel."""
    bw, bh = (8 if two else 4), 4
    nx, ny = max(2, w // bw), max(2, h // bh)
    words = np.frombuffer(raw, "<u4").reshape(-1, 2)

    def twiddle(x, y):
        r, s, k = 0, min(nx, ny), 0
        while 1 << k < s:
            r |= (y >> k & 1) << 2 * k | (x >> k & 1) << 2 * k + 1
            k += 1
        return r | (x if nx > ny else y) >> k << 2 * k
    mod, col = {}, {}
    for y in range(ny):
        for x in range(nx):
            m, c = map(int, words[twiddle(x, y)])
            mod[x, y] = (m, c & 1)
            if c >> 31:
                b = [c >> 26 & 31, c >> 21 & 31, c >> 16 & 31, 15]
            else:
                b = [(c >> 24 & 15) * 17 >> 3, (c >> 20 & 15) * 17 >> 3, (c >> 16 & 15) * 17 >> 3, (c >> 28 & 7) * 2]
            if c >> 15 & 1:
                a = [c >> 10 & 31, c >> 5 & 31, (c >> 1 & 15) * 17 >> 3, 15]
            else:
                a = [(c >> 8 & 15) * 17 >> 3, (c >> 4 & 15) * 17 >> 3, (c >> 1 & 7) * 9 >> 1, (c >> 12 & 7) * 2]
            col[x, y] = np.array([a, b])

    def raw2(px, py):
        """Stored modulation of the 2 bit mode before interpolation, or None for a missing one."""
        m, f = mod[px // 8 % nx, py // 4 % ny]
        x, y = px % 8, py % 4
        if not f:
            return 8 * (m >> (y * 8 + x) & 1)
        if (x + y) & 1:
            return None
        v = m >> (y * 8 + x // 2 * 2) & 3
        # The low bits of these two texels choose the kind of interpolation.
        if (x, y) == (0, 0) or m & 1 and (x, y) == (4, 2):
            v = v & 2 | v >> 1
        return (0, 3, 5, 8)[v]
    out = np.zeros((h, w, 4))
    W, H = nx * bw, ny * bh
    for y in range(h):
        for x in range(w):
            sx, sy = x - bw // 2, y - 2
            x0, y0 = sx // bw, sy // 4
            u, t = sx - x0 * bw, sy - y0 * 4
            q = sum(col[(x0 + i) % nx, (y0 + j) % ny] * ((u if i else bw - u) * (t if j else 4 - t)) for i in (0, 1) for j in (0, 1))
            q = np.array([[v + (v >> 5) for v in (int(z) >> (2 if two else 1) for z in e[:3])] + [(lambda v: v + (v >> 4))(int(e[3]) >> (1 if two else 0))] for e in q])
            zero = False
            m, f = mod[x // bw, y // 4]
            if not two:
                v = m >> (y % 4 * 4 + x % 4) * 2 & 3
                k = (0, 4, 4, 8)[v] if f else (0, 3, 5, 8)[v]
                zero = f and v == 2
            else:
                k = raw2(x, y)
                if k is None:
                    side = [raw2((x + dx) % W, (y + dy) % H) for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1))]
                    lr, ud = side[0] + side[1], side[2] + side[3]
                    if not m & 1:
                        k = (lr + ud + 2) // 4
                    elif m >> 20 & 1:
                        k = (ud + 1) // 2
                    else:
                        k = (lr + 1) // 2
            v = (q[0] * (8 - k) + q[1] * k) // 8
            out[y, x] = [*v[:3], 0 if zero else v[3]]
    return out


class Ktx:
    """libktx as writer and as encoder of Basis and ASTC."""
    def __init__(self):
        import ctypes as C
        self.C = C
        os.add_dll_directory(str(Path(__file__).parent.parent / "build/deps/bin"))
        self.L = C.CDLL(str(Path(__file__).parent.parent / "build/deps/bin/ktx.dll"))

    def make(self, vk, w, h, parts, deep=1, layers=1, faces=1, mips=1, work=None):
        """`parts` maps (level, layer, face or slice) to bytes."""
        C, L = self.C, self.L
        info = C.create_string_buffer(struct.pack("<IIQ7I2B2x", 0, vk, 0, w, h, deep, 3 if deep > 1 else 2, mips, layers, faces, layers > 1, 0))
        t = C.c_void_p()
        if L.ktxTexture2_Create(info, 1, C.byref(t)):
            return None
        for (l, a, f), b in parts.items():
            at = C.c_uint64()
            assert L.ktxTexture2_GetImageOffset(t, l, a, f, C.byref(at)) == 0
            C.memmove(C.c_uint64.from_address(t.value + 112).value + at.value, bytes(b), len(b))
        r = work(t) if work else 0
        assert not r, r
        out, n = C.c_void_p(), C.c_uint64()
        assert L.ktxTexture2_WriteToMemory(t, C.byref(out), C.byref(n)) == 0
        data = C.string_at(out.value, n.value)
        L.ktxTexture2_Destroy(t)
        return data


def ktx1_file(gltype, glformat, internal, w, h, levels, deep=0, layers=0, faces=1, big=False, meta=b""):
    """`levels` holds the stored bytes of whole levels."""
    e = ">" if big else "<"
    out = b"\xabKTX 11\xbb\r\n\x1a\n" + struct.pack(e + "13I", 0x04030201, gltype, max(1, {0x1401: 1, 0x1403: 2, 0x140B: 2, 0x1406: 4}.get(gltype, 1)), glformat, internal, glformat or 0x1908, w, h, deep, layers, faces, len(levels), len(meta)) + meta
    for l in levels:
        size = len(l) // 6 if faces == 6 and not layers else len(l)
        out += struct.pack(e + "I", size) + l + bytes(-len(l) % 4)
    return out


def pvr3(lo, hi, w, h, data, srgb=0, kind=0, deep=1, layers=1, faces=1, mips=1, flags=0, meta=b"", big=False):
    e = ">" if big else "<"
    fmt = struct.pack(e + "Q", hi << 32 | lo)
    return struct.pack(e + "II", 0x03525650, flags) + fmt + struct.pack(e + "9I", srgb, kind, h, w, deep, layers, faces, mips, len(meta)) + meta + data


def aligned_rows(a, n=4):
    a = np.ascontiguousarray(a)
    return b"".join(r.tobytes() + bytes(-r.nbytes % n) for r in a)


@family
def g_ktx(c):
    K = Ktx()
    w, h = 32, 24
    a = picture(w, h, 3, True)
    g = grey(a)
    small = [picture(max(1, w >> m), max(1, h >> m), m + 1, True) for m in range(6)]
    letters = lambda s, *n: (sum(ord(x) << 8 * i for i, x in enumerate(s)), sum(v << 8 * i for i, v in enumerate(n)))
    # Plain layouts, once in every container that knows them.
    fl = lambda x, t: linear(x).astype(t)
    lin4 = np.dstack([linear(a[..., :3]), a[..., 3] / 255.0])
    tone4 = np.dstack([tone(lin4[..., :3]), a[..., 3]])
    q5, s5 = quant(a, 5)
    q6, s6 = quant(a, 6)
    q4, s4 = quant(a, 4)
    q10, s10 = quant(a, 10)
    q2, s2 = quant(a, 2)
    rows = [("r8", 9, 0x1401, 0x1903, 0x8229, letters("r", 8), a[..., :1], a[..., 0]),
            ("rg8", 16, 0x1401, 0x8227, 0x822B, letters("rg", 8, 8), a[..., :2], np.dstack([a[..., :2], 0 * g])),
            ("rgb8", 23, 0x1401, 0x1907, 0x8051, letters("rgb", 8, 8, 8), a[..., :3], a[..., :3]),
            ("bgr8", 30, 0x1401, 0x80E0, 0x8051, letters("bgr", 8, 8, 8), a[..., [2, 1, 0]], a[..., :3]),
            ("rgba8", 37, 0x1401, 0x1908, 0x8058, letters("rgba", 8, 8, 8, 8), a, a),
            ("rgba8_srgb", 43, 0x1401, 0x1908, 0x8C43, letters("rgba", 8, 8, 8, 8), a, a),
            ("bgra8", 44, 0x1401, 0x80E1, 0x8058, letters("bgra", 8, 8, 8, 8), a[..., [2, 1, 0, 3]], a),
            ("r16", 70, 0x1403, 0x1903, 0x822A, letters("r", 16), a[..., :1].astype("<u2") * 257, a[..., 0]),
            ("rg16", 77, 0x1403, 0x8227, 0x822C, letters("rg", 16, 16), a[..., :2].astype("<u2") * 257, np.dstack([a[..., :2], 0 * g])),
            ("rgb16", 84, 0x1403, 0x1907, 0x8054, letters("rgb", 16, 16, 16), a[..., :3].astype("<u2") * 257, a[..., :3]),
            ("rgba16", 91, 0x1403, 0x1908, 0x805B, letters("rgba", 16, 16, 16, 16), a.astype("<u2") * 257, a),
            ("rgba16f", 97, 0x140B, 0x1908, 0x881A, letters("rgba", 16, 16, 16, 16), lin4.astype("<f2"), tone4),
            ("rgb32f", 106, 0x1406, 0x1907, 0x8815, letters("rgb", 32, 32, 32), lin4[..., :3].astype("<f4"), tone4[..., :3]),
            ("rgba32f", 109, 0x1406, 0x1908, 0x8814, letters("rgba", 32, 32, 32, 32), lin4.astype("<f4"), tone4),
            ("r32f", 100, 0x1406, 0x1903, 0x822E, letters("r", 32), lin4[..., :1].astype("<f4"), tone4[..., 0]),
            ("l8", 0, 0x1401, 0x1909, 0x1909, letters("l", 8), g[..., None], g),
            ("la8", 0, 0x1401, 0x190A, 0x190A, letters("la", 8, 8), np.dstack([g, a[..., 3]]), np.dstack([g, g, g, a[..., 3]])),
            ("a8", 0, 0x1401, 0x1906, 0x1906, letters("a", 8), a[..., 3:], np.dstack([0 * g] * 3 + [a[..., 3]])),
            ("rgb565", 4, 0x8363, 0x1907, 0x1907, letters("rgb", 5, 6, 5), (q5[..., 0] << 11 | q6[..., 1] << 5 | q5[..., 2]).astype("<u2")[..., None], np.dstack([s5[..., 0], s6[..., 1], s5[..., 2]])),
            ("rgba4444", 2, 0x8033, 0x1908, 0x1908, letters("rgba", 4, 4, 4, 4), (q4[..., 0] << 12 | q4[..., 1] << 8 | q4[..., 2] << 4 | q4[..., 3]).astype("<u2")[..., None], s4),
            ("rgba5551", 6, 0x8034, 0x1908, 0x1908, letters("rgba", 5, 5, 5, 1), (q5[..., 0] << 11 | q5[..., 1] << 6 | q5[..., 2] << 1 | (a[..., 3] > 127)).astype("<u2")[..., None], np.dstack([s5[..., :3], np.where(a[..., 3] > 127, 255, 0)])),
            ("a2bgr10", 64, 0x8368, 0x1908, 0x8059, letters("abgr", 2, 10, 10, 10), (q2[..., 3] << 30 | q10[..., 2] << 20 | q10[..., 1] << 10 | q10[..., 0]).astype("<u4")[..., None], np.dstack([s10[..., :3], s2[..., 3]]))]
    for name, vk, gltype, glf, gli, (lo, hi), stored, ref in rows:
        fl4 = "f" in name[-2:]
        tol = (0.8, 2) if fl4 or "10" in name else (0.6, 1)
        if vk:
            data = K.make(vk, w, h, {(0, 0, 0): stored.tobytes()})
            if data:
                c.add("ktx", f"{name}.ktx2", data, ref, *tol, "libktx")
        c.add("ktx", f"{name}.ktx", ktx1_file(gltype, glf, gli, w, h, [aligned_rows(stored)]), ref, *tol)
        c.add("ktx", f"{name}_mm.ktx", ktx1_file(gltype, glf, gli, w, h, [aligned_rows(stored.byteswap())], big=True), ref, *tol)
        c.add("ktx", f"{name}.pvr", pvr3(lo, hi, w, h, stored.tobytes(), kind=12 if fl4 else 0), ref, *tol)
        odd = np.ascontiguousarray(stored[:5, :7])
        c.add("ktx", f"{name}_odd.ktx", ktx1_file(gltype, glf, gli, 7, 5, [aligned_rows(odd)]), ref[:5, :7], *tol)
        c.add("ktx", f"{name}_odd.pvr", pvr3(lo, hi, 7, 5, odd.tobytes(), kind=12 if fl4 else 0), ref[:5, :7], *tol)
    # Levels, faces, layers and slices.
    lv = [x.tobytes() for x in small]
    k1 = ktx1_file(0x1401, 0x1908, 0x8058, w, h, lv, meta=struct.pack("<I", 27) + b"KTXorientation\0S=r,T=d,R=i\0\0"[:27] + b"\0")
    pv = pvr3(*letters("rgba", 8, 8, 8, 8), w, h, b"".join(lv), mips=6)
    k2 = K.make(37, w, h, {(m, 0, 0): x for m, x in enumerate(lv)}, mips=6)
    for m in range(6):
        for ext, d in (("ktx", k1), ("pvr", pv), ("ktx2", k2)):
            c.add("ktx", f"mips.{ext}", d, small[m], 0, 0, mip=m) if m else c.add("ktx", f"mips.{ext}", d, small[0], 0, 0)
    sq = [[picture(16 >> m, 16 >> m, f + 7 * m, True) for f in range(6)] for m in range(2)]
    k1 = ktx1_file(0x1401, 0x1908, 0x8058, 16, 16, [b"".join(x.tobytes() for x in fs) for fs in sq], faces=6)
    pv = pvr3(*letters("rgba", 8, 8, 8, 8), 16, 16, b"".join(x.tobytes() for fs in sq for x in fs), faces=6, mips=2)
    k2 = K.make(37, 16, 16, {(m, 0, f): sq[m][f].tobytes() for m in range(2) for f in range(6)}, faces=6, mips=2)
    for ext, d in (("ktx", k1), ("pvr", pv), ("ktx2", k2)):
        for f in range(6):
            c.add("ktx", f"cube.{ext}", d, sq[0][f], 0, 0, face=f)
            c.add("ktx", f"cube.{ext}", d, sq[1][f], 0, 0, face=f, mip=1)
    lay = [[picture(16 >> m, 8 >> m, f + 5 * m, True) for f in range(4)] for m in range(2)]
    k1 = ktx1_file(0x1401, 0x1908, 0x8058, 16, 8, [b"".join(x.tobytes() for x in fs) for fs in lay], layers=4)
    pv = pvr3(*letters("rgba", 8, 8, 8, 8), 16, 8, b"".join(x.tobytes() for fs in lay for x in fs), layers=4, mips=2)
    k2 = K.make(37, 16, 8, {(m, f, 0): lay[m][f].tobytes() for m in range(2) for f in range(4)}, layers=4, mips=2)
    vol = [lay[0], lay[1][:2]]
    v1 = ktx1_file(0x1401, 0x1908, 0x8058, 16, 8, [b"".join(x.tobytes() for x in fs) for fs in vol], deep=4)
    vp = pvr3(*letters("rgba", 8, 8, 8, 8), 16, 8, b"".join(x.tobytes() for fs in vol for x in fs), deep=4, mips=2)
    v2 = K.make(37, 16, 8, {(m, 0, f): vol[m][f].tobytes() for m in range(2) for f in range(len(vol[m]))}, deep=4, mips=2)
    for kind, src, files in (("array", lay, (k1, pv, k2)), ("volume", vol, (v1, vp, v2))):
        for ext, d in zip(("ktx", "pvr", "ktx2"), files):
            for m in range(2):
                for f in range(len(src[m])):
                    c.add("ktx", f"{kind}.{ext}", d, src[m][f], 0, 0, page=f, mip=m)
    # Block formats. Pillow's DDS reader is the reference for BC, the text of the standard for ETC and EAC.
    blk = lambda size, n=0: RNG.integers(0, 256, ((w + 3) // 4) * ((h + 3) // 4) * size, np.uint8).tobytes()
    for name, size, vk, gli, pf, dx in [("bc1", 8, 133, 0x83F1, 7, 71), ("bc2", 16, 135, 0x83F2, 9, 74), ("bc3", 16, 137, 0x83F3, 11, 77)]:
        raw = blk(size)
        ref = pil_dds(dds_head(w, h, dxgi=dx) + raw)
        c.add("ktx", f"{name}.ktx2", K.make(vk, w, h, {(0, 0, 0): raw}), ref, 0.6, 2, "Pillow")
        c.add("ktx", f"{name}.ktx", ktx1_file(0, 0, gli, w, h, [raw]), ref, 0.6, 2, "Pillow")
        c.add("ktx", f"{name}.pvr", pvr3(pf, 0, w, h, raw), ref, 0.6, 2, "Pillow")
    raw = bc7_blocks(w, h)
    ref = pil_dds(dds_head(w, h, dxgi=98) + raw)
    for name, d in (("bc7.ktx2", K.make(145, w, h, {(0, 0, 0): raw})), ("bc7.ktx", ktx1_file(0, 0, 0x8E8C, w, h, [raw])), ("bc7.pvr", pvr3(15, 0, w, h, raw))):
        c.add("ktx", name, d, ref, 0.6, 2, "Pillow")
    for ww, hh in ((32, 24), (13, 9)):
        n = ((ww + 3) // 4) * ((hh + 3) // 4)
        for kind, size, vk, gli, pf, sign in [("etc1", 8, 0, 0x8D64, 6, 0), ("etc2", 8, 147, 0x9274, 22, 0), ("etc2_srgb", 8, 148, 0x9275, 22, 0), ("a1", 8, 149, 0x9276, 24, 0), ("a8", 16, 151, 0x9278, 23, 0), ("r", 8, 153, 0x9270, 25, 0),
                                              ("rs", 8, 154, 0x9271, 25, 1), ("rg", 16, 155, 0x9272, 26, 0), ("rgs", 16, 156, 0x9273, 26, 1)]:
            for k in range(3):
                raw = bytearray(RNG.integers(0, 256, n * size, np.uint8).tobytes())
                if kind == "etc1":
                    for i in range(3, len(raw), 8):
                        raw[i] &= 0xFD
                raw = bytes(raw)
                ref = etc_image(kind.replace("_srgb", ""), raw, ww, hh)
                tag = f"{kind}_{ww}x{hh}_{k}"
                if vk:
                    c.add("ktx", f"{tag}.ktx2", K.make(vk, ww, hh, {(0, 0, 0): raw}), ref, 0.6, 1.1, "Khronos Data Format")
                c.add("ktx", f"{tag}.ktx", ktx1_file(0, 0, gli, ww, hh, [raw]), ref, 0.6, 1.1, "Khronos Data Format")
                c.add("ktx", f"{tag}.pvr", pvr3(pf, 0, ww, hh, raw, kind=sign), ref, 0.6, 1.1, "Khronos Data Format")
    for ww, hh in ((16, 16), (32, 16), (16, 32), (8, 8), (32, 32)):
        for two in (True, False):
            raw = RNG.integers(0, 256, max(2, ww // (8 if two else 4)) * max(2, hh // 4) * 8, np.uint8).tobytes()
            ref = pvrtc_image(raw, ww, hh, two)
            tag = f"pvrtc{2 if two else 4}_{ww}x{hh}"
            c.add("ktx", f"{tag}.pvr", pvr3(1 if two else 3, 0, ww, hh, raw), ref, 0.6, 1.1, "PVRTC description")
            c.add("ktx", f"{tag}.ktx", ktx1_file(0, 0, 0x8C03 if two else 0x8C02, ww, hh, [raw]), ref, 0.6, 1.1, "PVRTC description")
    # Basis Universal, with and without packing on top, and its transcoded output as encoder for the other block formats.
    big = picture(64, 64, 8, True)
    C, L = K.C, K.L

    def pack(uastc, then=None, rgba=big):
        import ctypes
        def work(t):
            class P(ctypes.Structure):
                _fields_ = [("structSize", C.c_uint32), ("uastc", C.c_bool), ("verbose", C.c_bool), ("noSSE", C.c_bool), ("threadCount", C.c_uint32), ("compressionLevel", C.c_uint32), ("qualityLevel", C.c_uint32),
                            ("maxEndpoints", C.c_uint32), ("e", C.c_float), ("maxSelectors", C.c_uint32), ("s", C.c_float), ("swizzle", C.c_char * 4), ("normalMap", C.c_bool), ("separate", C.c_bool), ("pre", C.c_bool), ("noE", C.c_bool), ("noS", C.c_bool),
                            ("flags", C.c_uint32), ("rdo", C.c_bool), ("scalar", C.c_float), ("dict", C.c_uint32), ("err", C.c_float), ("dev", C.c_float), ("simple", C.c_bool), ("single", C.c_bool)]
            p = P(structSize=C.sizeof(P), uastc=uastc, threadCount=1, compressionLevel=2, qualityLevel=255, flags=2)
            r = L.ktxTexture2_CompressBasisEx(t, C.byref(p))
            return r or (then(t) if then else 0)
        return K.make(43, 64, 64, {(0, 0, 0): rgba.tobytes()}, work=work)
    zstd = lambda t: L.ktxTexture2_DeflateZstd(t, 5)
    solid = big.copy()
    solid[..., 3] = 255
    for name, args in {"etc1s": (False,), "uastc": (True,), "uastc_zstd": (True, zstd)}.items():
        for alpha, src in (("rgba", big), ("solid", solid)):
            data = pack(*args, rgba=src)
            c.add("ktx", f"basis_{name}_{alpha}.ktx2", data, src, 6 if "etc" in name else 1.5, 100 if "etc" in name else 12, "Basis Universal")
    for name, fmt, uastc in [("etc1", 0, False), ("etc2", 1, True), ("eac_r", 20, True), ("eac_rg", 21, True), ("pvrtc4", 8, False), ("pvrtc4a", 9, False)]:
        src = solid if name in ("etc1", "pvrtc4") else big
        data = pack(uastc, lambda t: L.ktxTexture2_TranscodeBasis(t, fmt, 0), src)
        ref = np.dstack([src[..., 0]] * 3) if name == "eac_r" else src
        if name == "eac_rg":
            ref = np.dstack([src[..., 0], src[..., 3], 0 * src[..., 0]])
        c.add("ktx", f"transcoded_{name}.ktx2", data, ref, 12 if "pvr" in name else 6, 110 if "pvr" in name else 100, "Basis Universal")
    for name, squeeze in (("zstd", zstd), ("zlib", lambda t: L.ktxTexture2_DeflateZLIB(t, 6))):
        c.add("ktx", f"rgba8_{name}.ktx2", K.make(37, w, h, {(m, 0, 0): x for m, x in enumerate(lv)}, mips=6, work=squeeze), small[0], 0, 0, "libktx")
    # ASTC in all block sizes.
    for i, bs in enumerate(["4x4", "5x4", "5x5", "6x5", "6x6", "8x5", "8x6", "8x8", "10x5", "10x6", "10x8", "10x10", "12x10", "12x12"]):
        for ww, hh in ((64, 64), (50, 37)):
            src = big[:hh, :ww].copy()
            data = ff_encode(src, "rgba", ["-c:v", "libastcenc", "-block_size", bs, "-quality", "60"], "astc")
            if not data or data[:4] != b"\x13\xab\xa1\x5c":
                c.skipped.append(f"astc {bs}")
                continue
            raw = data[16:]
            tol, peak = 1.5 + i * 0.4, 20 + 6 * i
            for srgb in (0, 1):
                d2 = K.make(157 + 2 * i + srgb, ww, hh, {(0, 0, 0): raw})
                tag = f"astc{bs}{'s' if srgb else ''}_{ww}x{hh}"
                if d2:
                    c.add("ktx", f"{tag}.ktx2", d2, src, tol, peak, "astcenc")
                c.add("ktx", f"{tag}.ktx", ktx1_file(0, 0, (0x93D0 if srgb else 0x93B0) + i, ww, hh, [raw]), src, tol, peak, "astcenc")
                c.add("ktx", f"{tag}.pvr", pvr3(27 + i, 0, ww, hh, raw, srgb=srgb), src, tol, peak, "astcenc")
    # PVR version 2 and byte swapped version 3.
    v2h = lambda fmt, bits, data, m=(0, 0, 0, 0), mips=0, flags=0, n=1, ww=w, hh=h: struct.pack("<11I4sI", 52, hh, ww, mips, fmt | flags, len(data), bits, *m, b"PVR!", n) + data
    c.add("ktx", "v2_8888.pvr", v2h(0x12, 32, a.tobytes()), a, 0, 0)
    c.add("ktx", "v2_bgra.pvr", v2h(0x1A, 32, a[..., [2, 1, 0, 3]].tobytes()), a, 0, 0)
    c.add("ktx", "v2_888.pvr", v2h(0x15, 24, a[..., :3].tobytes()), a[..., :3], 0, 0)
    c.add("ktx", "v2_i8.pvr", v2h(0x16, 8, g.tobytes()), g, 0, 0)
    c.add("ktx", "v2_ai88.pvr", v2h(0x17, 16, np.dstack([g, a[..., 3]]).tobytes()), np.dstack([g, g, g, a[..., 3]]), 0, 0)
    for f, x in ((0x13, rows[18]), (0x10, rows[19]), (0x11, rows[20])):
        c.add("ktx", f"v2_{x[0]}.pvr", v2h(f, 16, x[6].tobytes()), x[7], 0.6, 1)
    c.add("ktx", "v2_mips.pvr", v2h(0x12, 32, b"".join(lv), mips=5), small[2], 0, 0, mip=2)
    faces = b"".join(x.tobytes() for f in range(6) for x in (sq[0][f], sq[1][f]))
    for f in range(6):
        c.add("ktx", "v2_cube.pvr", v2h(0x12, 32, faces, mips=1, flags=0x1000, n=6, ww=16, hh=16), sq[1][f], 0, 0, face=f, mip=1)
    c.add("ktx", "swapped.pvr", pvr3(*letters("rgba", 8, 8, 8, 8), w, h, a.tobytes(), big=True), a, 0, 0)


# ---------------------------------------------------------------- Simple rasters

SIZES = [(1, 1), (8, 5), (9, 7), (61, 34)]


@family
def g_pnm(c):
    for k, (w, h) in enumerate(SIZES):
        a = picture(w, h, k + 1, True)
        g = grey(a)
        tag = f"{w}x{h}"
        bw = g > 120
        c.add("pnm", f"p4_{tag}.pbm", b"P4\n%d %d\n" % (w, h) + np.packbits(~bw, axis=1).tobytes(), np.where(bw, 255, 0), 0, 0)
        c.add("pnm", f"p1_{tag}.pbm", b"P1\n# Kommentar\n%d %d\n" % (w, h) + b"\n".join(b" ".join(b"0" if v else b"1" for v in r) for r in bw) + b"\n", np.where(bw, 255, 0), 0, 0)
        c.add("pnm", f"p1dense_{tag}.pbm", b"P1 %d %d\n" % (w, h) + b"\n".join(b"".join(b"0" if v else b"1" for v in r) for r in bw), np.where(bw, 255, 0), 0, 0)
        for top in (1, 3, 15, 31, 100, 255, 256, 1023, 4095, 65535):
            for n, src, ext, bi, tx in ((1, g[..., None], "pgm", 5, 2), (3, a[..., :3], "ppm", 6, 3)):
                q = np.rint(src / 255 * top).astype(int)
                ref = q * 255 / top
                if n == 1:
                    ref = ref[..., 0]
                c.add("pnm", f"p{bi}_{top}_{tag}.{ext}", b"P%d\n%d %d\n%d\n" % (bi, w, h, top) + q.astype(">u2" if top > 255 else "u1").tobytes(), ref, 0.6, 1)
                c.add("pnm", f"p{tx}_{top}_{tag}.{ext}", b"P%d %d %d # Rand\n%d\n" % (tx, w, h, top) + b"\n".join(b" ".join(b"%d" % v for v in r.reshape(-1)) for r in q) + b"\n", ref, 0.6, 1)
            for n, name, src in ((1, "GRAYSCALE", g[..., None]), (2, "GRAYSCALE_ALPHA", np.dstack([g, a[..., 3]])), (3, "RGB", a[..., :3]), (4, "RGB_ALPHA", a)):
                q = np.rint(src / 255 * top).astype(int)
                c.add("pnm", f"p7_{n}_{top}_{tag}.pam", b"P7\nWIDTH %d\nHEIGHT %d\nDEPTH %d\nMAXVAL %d\nTUPLTYPE %s\nENDHDR\n" % (w, h, n, top, name.encode()) + q.astype(">u2" if top > 255 else "u1").tobytes(), q * 255 / top, 0.6, 1)


@family
def g_pfm(c):
    for k, (w, h) in enumerate(SIZES):
        a = linear(picture(w, h, k + 4))
        y = a @ np.array([0.2, 0.7, 0.1])
        for e, scale in (("<", b"-1.0"), (">", b"1.0")):
            for kind, src in (("PF", a), ("Pf", y)):
                name = "colour" if kind == "PF" else "grey"
                c.add("pfm", f"{name}{'b' if e == '>' else 'l'}_{w}x{h}.pfm", b"%s\n%d %d\n%s\n" % (kind.encode(), w, h, scale) + src[::-1].astype(e + "f4").tobytes(), tone(src), 0.6, 1.5)
                c.add("pfm", f"{name}{'b' if e == '>' else 'l'}_{w}x{h}.phm", b"%s\n%d %d\n%s\n" % (kind.replace("F", "H").replace("f", "h").encode(), w, h, scale) + src[::-1].astype(e + "f2").tobytes(), tone(src), 0.6, 1.5)
    deep = np.linspace(3, 90, 40 * 30).reshape(30, 40)
    c.add("pfm", "depth.pfm", b"Pf\n40 30\n-1\n" + deep[::-1].astype("<f4").tobytes(), tone((deep - 3) / 87), 1, 2)


def rgbe(a):
    m = a.max(2)
    e = np.where(m > 1e-32, np.ceil(np.log2(np.maximum(m, 1e-38)) + 1e-9), -128)
    q = np.dstack([np.clip(a * (256.0 / 2.0 ** e)[..., None], 0, 255), e + 128]).astype(np.uint8)
    q[m <= 1e-32] = 0
    return q


def rgbe_rle(row):
    o = bytearray(b"\2\2" + struct.pack(">H", len(row)))
    for ch in range(4):
        b, i = row[:, ch].tobytes(), 0
        while i < len(b):
            j = i
            while j < len(b) and b[j] == b[i] and j - i < 127:
                j += 1
            if j - i > 2:
                o += bytes([128 + j - i, b[i]])
                i = j
            else:
                k = i
                while k < len(b) and k - i < 128 and b[k:k + 3] != b[k:k + 1] * 3:
                    k += 1
                o += bytes([k - i]) + b[i:k]
                i = k
    return bytes(o)


def rgbe_old(row):
    o, i = bytearray(), 0
    r = [bytes(x) for x in row]
    while i < len(r):
        o += r[i]
        j = i + 1
        while j < len(r) and r[j] == r[i] and j - i - 1 < 70000:
            j += 1
        n = j - i - 1
        if n > 3:
            while n:
                o += bytes([1, 1, 1, n & 255])
                n >>= 8
            i = j
        else:
            i += 1
    return bytes(o)


@family
def g_hdr(c):
    turns = {"-Y {h} +X {w}": lambda a: a, "-Y {h} -X {w}": lambda a: a[:, ::-1], "+Y {h} +X {w}": lambda a: a[::-1], "+Y {h} -X {w}": lambda a: a[::-1, ::-1],
             "+X {w} -Y {h}": lambda a: a.transpose(1, 0, 2), "-X {w} -Y {h}": lambda a: a[:, ::-1].transpose(1, 0, 2), "+X {w} +Y {h}": lambda a: a[::-1].transpose(1, 0, 2), "-X {w} +Y {h}": lambda a: a[::-1, ::-1].transpose(1, 0, 2)}
    m = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.072175], [0.0193339, 0.119192, 0.9503041]])
    for k, (w, h) in enumerate([(5, 4), (40, 30), (130, 21)]):
        a = linear(picture(w, h, k + 5)) * 1.5
        a[:, :w // 3] = a[0, 0]
        q = rgbe(a)
        a = q[..., :3] * 2.0 ** (q[..., 3:].astype(int) - 136)
        for how, pack in (("flat", lambda r: r.tobytes()), ("rle", rgbe_rle), ("old", rgbe_old)):
            if how == "rle" and w < 8:
                continue
            for i, (line, turn) in enumerate(turns.items()):
                t = turn(a)
                if how == "rle" and t.shape[1] < 8:
                    continue
                c.add("hdr", f"{how}_{i}_{w}x{h}.hdr", b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n" + line.format(w=w, h=h).encode() + b"\n" + b"".join(pack(r) for r in rgbe(t)), tone(a), 1.2, 5)
            c.add("hdr", f"xyze_{how}_{w}x{h}.hdr", b"#?RADIANCE\n# x\nSOFTWARE=a\nFORMAT=32-bit_rle_xyze\nEXPOSURE=1.0\n\n-Y %d +X %d\n" % (h, w) + b"".join(pack(r) for r in rgbe(a @ m.T)), tone(a), 2, 20)
            c.add("hdr", f"rgbe_{how}_{w}x{h}.hdr", b"#?RGBE\nFORMAT=32-bit_rle_rgbe\n\n-Y %d +X %d\n" % (h, w) + b"".join(pack(r) for r in rgbe(a)), tone(a), 1.2, 5)
        data = ff_planar(np.ascontiguousarray(a[..., [1, 2, 0]].transpose(2, 0, 1).astype("<f4")), w, h, "gbrpf32le", ["-c:v", "hdr"], "hdr")
        if data:
            c.add("hdr", f"ffmpeg_{w}x{h}.hdr", data, tone(a), 1.2, 5, "FFmpeg")


def fits_file(parts):
    out = b""
    for i, (cards, body) in enumerate(parts):
        t = "".join(f"{x:<80}" for x in cards + ["END"])
        out += t.encode().ljust((len(t) + 2879) // 2880 * 2880) + body.ljust((len(body) + 2879) // 2880 * 2880, b"\0")
    return out


@family
def g_fits(c):
    card = lambda k, v, note="": f"{k:<8}= {v:>20}" + (f" / {note}" if note else "")

    def head(bits, shape, first=True, **more):
        r = [card("SIMPLE", "T", "standard")] if first else [f"XTENSION= 'IMAGE   '"]
        r += [card("BITPIX", bits), card("NAXIS", len(shape))] + [card(f"NAXIS{i + 1}", n) for i, n in enumerate(reversed(shape))]
        return r + ([] if first else [card("PCOUNT", 0), card("GCOUNT", 1)]) + [card(k, v, "Wert") for k, v in more.items()]

    def show(v):
        s = np.sort(v[np.isfinite(v)].reshape(-1))
        lo, hi = s[len(s) // 400], s[len(s) - 1 - len(s) // 400]
        return np.nan_to_num(np.clip((v - lo) / (hi - lo if hi > lo else 1), 0, 1) * 255)
    for k, (w, h) in enumerate([(8, 5), (61, 34), (100, 80)]):
        g = grey(picture(w, h, k + 3)).astype(np.float64)
        tag = f"{w}x{h}"
        c.add("fits", f"u8_{tag}.fits", fits_file([(head(8, (h, w)), g[::-1].astype("u1").tobytes())]), g, 0.6, 1)
        for bits, dt in ((16, ">i2"), (32, ">i4"), (64, ">i8"), (-32, ">f4"), (-64, ">f8")):
            v = g * 90 - 4000
            c.add("fits", f"b{bits}_{tag}.fits", fits_file([(head(bits, (h, w)), v[::-1].astype(dt).tobytes())]), show(v), 0.6, 1.5)
            c.add("fits", f"b{bits}_scaled_{tag}.fits", fits_file([(head(bits, (h, w), BZERO="3.2768E+04", BSCALE="2.0D0"), v[::-1].astype(dt).tobytes())]), show(v), 0.6, 1.5)
            c.add("fits", f"b{bits}_negative_{tag}.fits", fits_file([(head(bits, (h, w), BSCALE="-1.0"), v[::-1].astype(dt).tobytes())]), show(-v), 0.6, 1.5)
        cube = np.stack([np.roll(g, i * 3, 1) for i in range(4)]) * 10
        for page in range(4):
            c.add("fits", f"cube_{tag}.fits", fits_file([(head(16, (4, h, w)), cube[:, ::-1].astype(">i2").tobytes())]), show(cube[page]), 0.6, 1.5, page=page)
        ext = fits_file([([card("SIMPLE", "T"), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", "T")], b"")] + [(head(-32, (h, w), False), cube[i, ::-1].astype(">f4").tobytes()) for i in range(3)])
        for page in range(3):
            c.add("fits", f"extensions_{tag}.fits", ext, show(cube[page]), 0.6, 1.5, page=page)
        v = g.copy()
        v[0, 0] = np.nan
        c.add("fits", f"nan_{tag}.fits", fits_file([(head(-32, (h, w)), v[::-1].astype(">f4").tobytes())]), show(v), 0.8, 1.5)
        a = picture(w, h, k + 3)
        c.add("fits", f"rgb_{tag}.fits", fits_file([(head(8, (3, h, w), CTYPE3="'RGB     '"), a[::-1].transpose(2, 0, 1).tobytes())]), a, 0.6, 1)
        data = ff_encode(g.astype("u1"), "gray", ["-c:v", "fits"], "fits")
        if data:
            c.add("fits", f"ffmpeg_{tag}.fits", data, g, 0.6, 1, "FFmpeg")


@family
def g_other(c):
    """Farbfeld, QOI, JPEG-LS, WBMP, XBM, PGX, DPX and Cineon."""
    for k, (w, h) in enumerate(SIZES + [(200, 90)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        tag = f"{w}x{h}"
        c.add("other", f"{tag}.ff", b"farbfeld" + struct.pack(">II", w, h) + (a.astype(">u2") * 257).tobytes(), a, 0.6, 1)
        for pix, arr, ref in (("rgba", a, a), ("rgb24", a[..., :3].copy(), a[..., :3])):
            data = ff_encode(arr, pix, ["-c:v", "qoi"], "qoi")
            if data:
                c.add("other", f"{pix}_{tag}.qoi", data, ref, 0, 0, "FFmpeg")
        for pix, arr, ref in (("gray", g, g), ("rgb24", a[..., :3].copy(), a[..., :3]), ("gray16le", g.astype("<u2") * 257, g)):
            for pred in ("left", "plane", "median"):
                data = ff_encode(arr, pix, ["-c:v", "jpegls", "-pred", pred], "jls")
                if data:
                    c.add("other", f"{pix}_{pred}_{tag}.jls", data, ref, 2 if pred == "median" else 1, 2 if pred == "median" else 1, "FFmpeg")
        bw = g > 120
        size = lambda n: bytes([n]) if n < 128 else bytes([128 | n >> 7, n & 127])
        c.add("other", f"{tag}.wbmp", b"\0\0" + size(w) + size(h) + np.packbits(bw, axis=1).tobytes(), np.where(bw, 255, 0), 0, 0)
        bits = np.packbits(~bw, axis=1, bitorder="little")
        c.add("other", f"{tag}.xbm", (f"/* a */\n#define pic_width {w}\n#define pic_height {h}\n#define pic_x_hot 1\n#define pic_y_hot 1\nstatic unsigned char pic_bits[] = {{\n" + ", ".join("0x%02x" % v for v in bits.reshape(-1)) + "};\n").encode(), np.where(bw, 255, 0), 0, 0)
        b16 = np.zeros((h, (w + 15) // 16 * 2), np.uint8)
        b16[:, :bits.shape[1]] = bits
        c.add("other", f"x10_{tag}.xbm", (f"#define a_width {w}\n#define a_height {h}\nstatic short a_bits[] = {{\n" + ",".join("0x%04X" % v for v in b16.view("<u2").reshape(-1)) + "};\n").encode(), np.where(bw, 255, 0), 0, 0)
        for depth in (8, 12, 16):
            q = np.rint(g / 255.0 * ((1 << depth) - 1)).astype(int)
            c.add("other", f"{depth}_{tag}.pgx", b"PG ML + %d %d %d\n" % (depth, w, h) + q.astype(">u2" if depth > 8 else "u1").tobytes(), g, 0.6, 1)
        for pix, arr, ref in (("rgb24", a[..., :3].copy(), a[..., :3]), ("rgba", a, a), ("gray", g, g), ("rgb48be", a[..., :3].astype(">u2") * 257, a[..., :3]), ("rgb48le", a[..., :3].astype("<u2") * 257, a[..., :3]),
                              ("rgba64be", a.astype(">u2") * 257, a), ("rgba64le", a.astype("<u2") * 257, a)):
            data = ff_encode(arr, pix, ["-c:v", "dpx"], "dpx")
            if data:
                c.add("other", f"{pix}_{tag}.dpx", data, ref, 0.6, 1, "FFmpeg")
        for e in ("le", "be"):
            for pix, bitsn in (("gbrp10", 10), ("gbrp12", 12)):
                q = np.rint(a[..., [1, 2, 0]] / 255.0 * ((1 << bitsn) - 1)).astype("<u2" if e == "le" else ">u2")
                data = ff_planar(np.ascontiguousarray(q.transpose(2, 0, 1)), w, h, pix + e, ["-c:v", "dpx"], "dpx")
                if data:
                    c.add("other", f"{pix}{e}_{tag}.dpx", data, a[..., :3], 0.6, 1, "FFmpeg")
        lin = linear(a[..., :3])
        black = 10 ** ((95 - 685) * 0.002 / 0.6)
        code = np.rint(685 + np.log10(lin * (1 - black) + black) * 0.6 / 0.002).astype(np.uint32)
        word = code[..., 0] << 22 | code[..., 1] << 12 | code[..., 2] << 2
        for e in "><":
            head = bytearray(2048)
            struct.pack_into(e + "6I", head, 0, 0x802A5FD7, 2048, 1024, 1024, 0, 2048 + w * h * 4)
            struct.pack_into(e + "BB2x", head, 192, 0, 3)
            for i in range(3):
                struct.pack_into(e + "4B2I", head, 196 + 28 * i, 0, i + 1, 10, 0, w, h)
            c.add("other", f"{'be' if e == '>' else 'le'}_{tag}.cin", bytes(head) + word.astype(e + "u4").tobytes(), tone(lin), 0.8, 3)


def pcx_file(planes, w, h, bits, pal16=b"", tail=b"", version=5, encoded=True, kind=1):
    """`planes` are rows of equally long plane bytes: (h, planes, line)."""
    n, line = planes.shape[1], planes.shape[2]
    out = bytearray(struct.pack("<4B4H2H48sBBHH", 10, version, int(encoded), bits, 0, 0, w - 1, h - 1, 72, 72, pal16, 0, n, line, kind).ljust(128, b"\0"))
    for row in planes:
        b, i = row.tobytes(), 0
        if not encoded:
            out += b
            continue
        while i < len(b):
            j = i + 1
            while j < len(b) and b[j] == b[i] and j - i < 63 and j % line:
                j += 1
            if j - i > 1 or b[i] >= 192:
                out.append(192 + j - i)
            out.append(b[i])
            i = j
    return bytes(out) + tail


@family
def g_pcx(c):
    even = lambda n: n + n % 2
    for k, (w, h) in enumerate([(2, 2), (8, 5), (9, 7), (61, 34), (130, 50)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        tag = f"{w}x{h}"
        line = even(w)
        pad = lambda x, n: np.pad(x, ((0, 0), (0, n - x.shape[1])))
        for enc in (True, False):
            e = "" if enc else "_raw"
            rgb = np.stack([pad(a[..., i], line) for i in range(3)], 1)
            c.add("pcx", f"rgb_{tag}{e}.pcx", pcx_file(rgb, w, h, 8, encoded=enc), a[..., :3], 0, 0)
            idx = indexes(w, h, 256)
            pal = palette(256, k)
            c.add("pcx", f"index8_{tag}{e}.pcx", pcx_file(pad(idx, line)[:, None], w, h, 8, tail=b"\x0c" + pal[:, :3].tobytes(), encoded=enc), pal[idx][..., :3], 0, 0)
            c.add("pcx", f"grey8_{tag}{e}.pcx", pcx_file(pad(g, line)[:, None], w, h, 8, tail=b"\x0c" + bytes(v for v in range(256) for _ in range(3)), encoded=enc, kind=2), g, 0, 0)
            bw = g > 120
            l1 = even((w + 7) // 8)
            c.add("pcx", f"mono_{tag}{e}.pcx", pcx_file(pad(np.packbits(bw, axis=1), l1)[:, None], w, h, 1, pal16=bytes(3) + b"\xff" * 3, encoded=enc), np.where(bw, 255, 0), 0, 0)
            i16 = indexes(w, h, 16)
            p16 = palette(16, k)
            four = np.stack([pad(np.packbits(i16 >> b & 1, axis=1), l1) for b in range(4)], 1)
            c.add("pcx", f"ega_{tag}{e}.pcx", pcx_file(four, w, h, 1, pal16=p16[:, :3].tobytes(), encoded=enc), p16[i16][..., :3], 0, 0)
            i8 = indexes(w, h, 8)
            c.add("pcx", f"ega3_{tag}{e}.pcx", pcx_file(four[:, :3] * 0 + np.stack([pad(np.packbits(i8 >> b & 1, axis=1), l1) for b in range(3)], 1), w, h, 1, pal16=p16[:, :3].tobytes(), encoded=enc), p16[i8][..., :3], 0, 0)
            l4 = even((w + 1) // 2)
            c.add("pcx", f"index4_{tag}{e}.pcx", pcx_file(pad(np.frombuffer(b"".join(pack_msb(i16, 4)), np.uint8).reshape(h, -1), l4)[:, None], w, h, 4, pal16=p16[:, :3].tobytes(), encoded=enc), p16[i16][..., :3], 0, 0)


@family
def g_xpm(c):
    names = " .+@#$%&*=-;>,')!~{]^/(_:<[}|1234567890abcdefghijklmnopqrstuvwxyz"
    for k, (w, h) in enumerate([(1, 1), (8, 5), (31, 17), (60, 44)]):
        for n in (2, 16, 60, 256):
            idx, pal = indexes(w, h, n), palette(n, k)
            per = 1 if n <= len(names) else 2
            key = [names[i] if per == 1 else names[i // len(names)] + names[i % len(names)] for i in range(n)]
            for form in ("#%02x%02x%02x", "#%02X%02X%02X", "#%02x00%02x00%02x00"):
                text = "/* XPM */\nstatic char *a[] = {\n/* w h n c */\n" + f'"{w} {h} {n} {per}",\n' + "".join(f'"{key[i]} c {form % tuple(pal[i][:3])}",\n' for i in range(n)) + ",\n".join('"' + "".join(key[v] for v in r) + '"' for r in idx) + "\n};\n"
                c.add("xpm", f"{form.count('0') + form.count('X') * 9}_{n}_{w}x{h}.xpm", text.encode(), pal[idx][..., :3], 0.6, 1)
        idx = indexes(w, h, 3)
        pal = np.array([[0, 0, 0, 0], [255, 0, 0, 255], [0, 0, 255, 255]], np.uint8)
        text = "/* XPM */\nstatic const char * const a[] = {\n" + f'"{w} {h} 3 1 0 0",\n"  s mask c None",\n". m black c red",\n"+ c blue g gray",\n' + ",\n".join('"' + "".join(" .+"[v] for v in r) + '"' for r in idx) + "};\n"
        c.add("xpm", f"names_{w}x{h}.xpm", text.encode(), pal[idx], 0, 0)
        text = f"! XPM2\n{w} {h} 3 1\n  c None\n. c #ff0000\n+ c #0000ff\n" + "\n".join("".join(" .+"[v] for v in r) for r in idx) + "\n"
        c.add("xpm", f"xpm2_{w}x{h}.xpm", text.encode(), pal[idx], 0, 0)


def sgi_file(a, bpc=1, rle=False, kind=0):
    a = a[..., None] if a.ndim == 2 else a
    h, w, n = a.shape
    dim = 1 if h == 1 and n == 1 else 2 if n == 1 else 3
    head = struct.pack(">HBBHHHHII4x80sI", 474, int(rle), bpc, dim, w, h, n, 0, 255 if bpc == 1 else 65535, b"kova", kind).ljust(512, b"\0")
    rows = [a[y, :, z].astype(f">u{bpc}") for z in range(n) for y in reversed(range(h))]
    if not rle:
        return head + b"".join(r.tobytes() for r in rows)
    packed, dt = [], f">u{bpc}"
    for r in rows:
        o, i = [], 0
        while i < w:
            j = i
            while j < w and r[j] == r[i] and j - i < 127:
                j += 1
            if j - i > 2:
                o += [j - i, r[i]]
                i = j
            else:
                k = i
                while k < w and k - i < 127 and not (k + 2 < w and r[k] == r[k + 1] == r[k + 2]):
                    k += 1
                o += [128 | k - i, *r[i:k]]
                i = k
        packed.append(np.array(o + [0], dt).tobytes())
    at, starts = 512 + 8 * len(rows), []
    for p in packed:
        starts.append(at)
        at += len(p)
    return head + struct.pack(f">{len(rows)}I", *starts) + struct.pack(f">{len(rows)}I", *map(len, packed)) + b"".join(packed)


@family
def g_sgi(c):
    for k, (w, h) in enumerate([(1, 1), (8, 5), (61, 34), (130, 50)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        for name, src, ref in (("grey", g, g), ("greya", np.dstack([g, a[..., 3]]), np.dstack([g, g, g, a[..., 3]])), ("rgb", a[..., :3], a[..., :3]), ("rgba", a, a)):
            for bpc in (1, 2):
                for rle in (False, True):
                    c.add("sgi", f"{name}{bpc * 8}{'_rle' if rle else ''}_{w}x{h}.{'rgb' if 'rgb' in name else 'bw'}", sgi_file(src.astype(int) * (257 if bpc == 2 else 1), bpc, rle), ref, 0.6, 1)


def sun_file(w, h, bits, body, kind=1, cmap=b"", maptype=None, size=None):
    if kind == 2:
        o, i = bytearray(), 0
        while i < len(body):
            j = i
            while j < len(body) and body[j] == body[i] and j - i < 256:
                j += 1
            if j - i > 2:
                o += bytes([128, j - i - 1, body[i]])
                i = j
            elif body[i] == 128:
                o += b"\x80\0"
                i += 1
            else:
                o.append(body[i])
                i += 1
        body = bytes(o)
    return struct.pack(">8I", 0x59A66A95, w, h, bits, len(body) if size is None else size, kind, (1 if cmap else 0) if maptype is None else maptype, len(cmap)) + cmap + body


@family
def g_sun(c):
    for k, (w, h) in enumerate([(1, 1), (8, 5), (9, 7), (61, 34), (130, 50)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        tag = f"{w}x{h}"
        idx, pal = indexes(w, h, 200), palette(200, k)
        cmap = pal[:, :3].T.tobytes()
        bw = g > 120
        bgr, xbgr = a[..., [2, 1, 0]], a[..., [3, 2, 1, 0]]
        for kind in (0, 1, 2):
            r = lambda x: aligned_rows(x, 2)
            c.add("sun", f"rgb24_{kind}_{tag}.ras", sun_file(w, h, 24, r(bgr), kind, size=0 if kind == 0 else None), a[..., :3], 0, 0)
            c.add("sun", f"rgb32_{kind}_{tag}.ras", sun_file(w, h, 32, xbgr.tobytes(), kind), a[..., :3], 0, 0)
            c.add("sun", f"grey_{kind}_{tag}.ras", sun_file(w, h, 8, r(g), kind), g, 0, 0)
            c.add("sun", f"index_{kind}_{tag}.ras", sun_file(w, h, 8, r(idx), kind, cmap), pal[idx][..., :3], 0, 0)
            c.add("sun", f"mono_{kind}_{tag}.ras", sun_file(w, h, 1, r(np.packbits(~bw, axis=1)), kind), np.where(bw, 255, 0), 0, 0)
        c.add("sun", f"rgb24_3_{tag}.ras", sun_file(w, h, 24, aligned_rows(a[..., :3], 2), 3), a[..., :3], 0, 0)
        c.add("sun", f"rgb32_3_{tag}.ras", sun_file(w, h, 32, a[..., [3, 0, 1, 2]].tobytes(), 3), a[..., :3], 0, 0)


@family
def g_xwd(c):
    for k, (w, h) in enumerate([(1, 1), (8, 5), (61, 34), (130, 50)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        q5, s5 = quant(a, 5)
        q6, s6 = quant(a, 6)
        idx, pal = indexes(w, h, 256), palette(256, k)
        tag = f"{w}x{h}"

        def xwd(depth, bpp, visual, masks, body, line, order, cm=b"", bitorder=1, unit=32):
            n = len(cm) // 12
            return struct.pack(">25I", 100 + 5, 7, 2, depth, w, h, 0, order, unit, bitorder, 32, bpp, line, visual, *masks, 8, n, n, w, h, 0, 0, 0) + b"kova\0" + cm + body
        rgb = (0xFF0000, 0xFF00, 0xFF)
        v = a[..., 0].astype(np.uint32) << 16 | a[..., 1].astype(np.uint32) << 8 | a[..., 2]
        for order, e in ((0, "<"), (1, ">")):
            c.add("xwd", f"rgb32_{order}_{tag}.xwd", xwd(24, 32, 4, rgb, v.astype(e + "u4").tobytes(), w * 4, order), a[..., :3], 0, 0)
            b24 = a[..., [2, 1, 0]] if order == 0 else a[..., :3]
            body = aligned_rows(b24)
            c.add("xwd", f"rgb24_{order}_{tag}.xwd", xwd(24, 24, 4, rgb, body, len(body) // h, order), a[..., :3], 0, 0)
            p = (q5[..., 0] << 11 | q6[..., 1] << 5 | q5[..., 2]).astype(e + "u2")
            body = aligned_rows(p)
            c.add("xwd", f"rgb565_{order}_{tag}.xwd", xwd(16, 16, 4, (0xF800, 0x7E0, 0x1F), body, len(body) // h, order), np.dstack([s5[..., 0], s6[..., 1], s5[..., 2]]), 0.6, 1)
            p = (q5[..., 0] << 10 | q5[..., 1] << 5 | q5[..., 2]).astype(e + "u2")
            c.add("xwd", f"rgb555_{order}_{tag}.xwd", xwd(15, 16, 4, (0x7C00, 0x3E0, 0x1F), aligned_rows(p), len(body) // h, order), s5[..., :3], 0.6, 1)
        body = aligned_rows(idx)
        cm = b"".join(struct.pack(">I3HBx", i, *(int(x) * 257 for x in pal[i][:3]), 7) for i in range(256))
        c.add("xwd", f"index_{tag}.xwd", xwd(8, 8, 3, (0, 0, 0), body, len(body) // h, 1, cm), pal[idx][..., :3], 0, 0)
        body = aligned_rows(g)
        c.add("xwd", f"grey_{tag}.xwd", xwd(8, 8, 0, (0, 0, 0), body, len(body) // h, 1), g, 0, 0)
        bw = g > 120
        for bo in (0, 1):
            body = aligned_rows(np.packbits(bw, axis=1, bitorder="big" if bo else "little"))
            c.add("xwd", f"mono_{bo}_{tag}.xwd", xwd(1, 1, 0, (0, 0, 0), body, len(body) // h, bo, bitorder=bo), np.where(bw, 255, 0), 0, 0)
        for pix, arr, ref in (("rgb24", a[..., :3].copy(), a[..., :3]), ("bgra", a[..., [2, 1, 0, 3]], a[..., :3]), ("rgb565be", (q5[..., 0] << 11 | q6[..., 1] << 5 | q5[..., 2]).astype(">u2"), np.dstack([s5[..., 0], s6[..., 1], s5[..., 2]]))):
            data = ff_encode(np.ascontiguousarray(arr), pix, ["-c:v", "xwd"], "xwd")
            if data:
                c.add("xwd", f"ffmpeg_{pix}_{tag}.xwd", data, ref, 0.6, 1, "FFmpeg")


# ---------------------------------------------------------------- PSD and IFF

def psd_file(w, h, bits, mode, planes, packing=0, big=False, table=b"", resources=(), layers=0, alpha=False):
    """`planes` are big endian byte rows per channel."""
    res = b"".join(b"8BIM" + struct.pack(">HHI", i, 0, len(b)) + b + bytes(len(b) % 2) for i, b in resources)
    out = b"8BPS" + struct.pack(">H6xHIIHH", 2 if big else 1, len(planes), h, w, bits, mode) + struct.pack(">I", len(table)) + table + struct.pack(">I", len(res)) + res
    size = ">Q" if big else ">I"
    if layers or alpha:
        info = struct.pack(">h", -max(layers, 1) if alpha else layers) + b"".join(struct.pack(">4IH", 0, 0, 0, 0, 0) + b"8BIMnorm" + struct.pack(">BBBxI", 255, 0, 0, 12) + bytes(12) for _ in range(max(layers, 1)))
        info += bytes(len(info) % 2)
        body = struct.pack(size, len(info)) + info + struct.pack(">I", 0)
        out += struct.pack(size, len(body)) + body
    else:
        out += struct.pack(size, 0)
    out += struct.pack(">H", packing)
    rows = [r for p in planes for r in p]
    if packing == 0:
        return out + b"".join(rows)
    if packing == 1:
        done = [packbits(r) for r in rows]
        return out + b"".join(struct.pack(">I" if big else ">H", len(r)) for r in done) + b"".join(done)
    if packing == 3:
        diff = []
        for r in rows:
            if bits == 16:
                v = np.frombuffer(r, ">u2").astype(np.int64)
                diff.append((np.concatenate([v[:1], np.diff(v)]) & 0xFFFF).astype(">u2").tobytes())
            else:
                v = np.frombuffer(r, np.uint8)
                if bits == 32:
                    v = v.reshape(-1, 4).T.reshape(-1)
                v = v.astype(np.int64)
                diff.append((np.concatenate([v[:1], np.diff(v)]) & 255).astype(np.uint8).tobytes())
        rows = diff
    return out + zlib.compress(b"".join(rows))


@family
def g_psd(c):
    for k, (w, h) in enumerate([(1, 1), (9, 7), (61, 34), (200, 120)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        for big in (False, True):
            for packing in (0, 1, 2, 3):
                tag = f"{packing}_{w}x{h}.ps{'b' if big else 'd'}"
                for bits in (8, 16, 32):
                    def rows(x, linear_light=True):
                        if bits == 32:
                            x = (linear(x) if linear_light else x / 255.0).astype(">f4")
                        elif bits == 16:
                            x = np.rint(np.asarray(x) * 257.0).astype(">u2")
                        else:
                            x = np.rint(x).astype("u1")
                        return [r.tobytes() for r in x]
                    look = (lambda x: tone(linear(x))) if bits == 32 else (lambda x: x)
                    rgb = [rows(a[..., i]) for i in range(3)]
                    c.add("psd", f"rgb{bits}_{tag}", psd_file(w, h, bits, 3, rgb, packing, big), look(a[..., :3]), 0.6, 1.5)
                    c.add("psd", f"grey{bits}_{tag}", psd_file(w, h, bits, 1, [rows(g)], packing, big, layers=3), look(g), 0.6, 1.5)
                    c.add("psd", f"selection{bits}_{tag}", psd_file(w, h, bits, 3, rgb + [rows(a[..., 3], False)], packing, big, layers=2), look(a[..., :3]), 0.6, 1.5)
                    if bits < 32:
                        al = a[..., 3:] / 255.0
                        white = a[..., :3] * al + 255 * (1 - al)
                        c.add("psd", f"rgba{bits}_{tag}", psd_file(w, h, bits, 3, [rows(white[..., i]) for i in range(3)] + [rows(a[..., 3])], packing, big, layers=2, alpha=True), a, 0.8, 2)
                        gw = g * al[..., 0] + 255 * (1 - al[..., 0])
                        c.add("psd", f"greya{bits}_{tag}", psd_file(w, h, bits, 1, [rows(gw), rows(a[..., 3])], packing, big, alpha=True), np.dstack([g, g, g, a[..., 3]]), 0.8, 2)
                        cmy = 255 - 0.6 * (255 - a[..., :3].astype(np.float64))
                        key = np.full((h, w), 204.0)
                        c.add("psd", f"cmyk{bits}_{tag}", psd_file(w, h, bits, 4, [rows(cmy[..., i]) for i in range(3)] + [rows(key)], packing, big), cmy * 0.8, 1, 2)
                        lab = lab_of(a)
                        if bits == 8:
                            pl = [np.rint(lab[..., 0] * 2.55), np.rint(lab[..., 1] + 128), np.rint(lab[..., 2] + 128)]
                            body = [rows(np.clip(x, 0, 255)) for x in pl]
                        else:
                            body = [[r.tobytes() for r in np.rint(np.clip(x, 0, 65535)).astype(">u2")] for x in (lab[..., 0] * 655.35, lab[..., 1] * 256 + 32768, lab[..., 2] * 256 + 32768)]
                        c.add("psd", f"lab{bits}_{tag}", psd_file(w, h, bits, 9, body, packing, big), a[..., :3], 2 if bits == 8 else 0.8, 12 if bits == 8 else 2)
                if packing != 3:
                    idx, pal = indexes(w, h, 256), palette(256, k)
                    one = [r.tobytes() for r in idx]
                    c.add("psd", f"index_{tag}", psd_file(w, h, 8, 2, [one], packing, big, table=pal[:, :3].T.tobytes()), pal[idx][..., :3], 0, 0)
                    clear = np.dstack([pal[idx][..., :3], np.where(idx == 3, 0, 255)])
                    c.add("psd", f"index_clear_{tag}", psd_file(w, h, 8, 2, [one], packing, big, table=pal[:, :3].T.tobytes(), resources=[(1047, struct.pack(">H", 3))]), clear, 0, 0)
                    bw = g > 120
                    c.add("psd", f"bitmap_{tag}", psd_file(w, h, 1, 0, [[r.tobytes() for r in np.packbits(~bw, axis=1)]], packing, big), np.where(bw, 255, 0), 0, 0)
                    c.add("psd", f"duotone_{tag}", psd_file(w, h, 8, 8, [[r.tobytes() for r in g]], packing, big, table=bytes(524)), g, 0, 0)
            thumb = pil(Image.fromarray(a[..., :3]), "JPEG", quality=95, subsampling=0)
            res = [(1036, struct.pack(">6I2H", 1, w, h, w * 3, w * h * 3, len(thumb), 24, 1) + thumb), (1057, struct.pack(">IB", 1, 0) + bytes(13)), (1039, ICC_SRGB)]
            c.add("psd", f"thumbnail_{w}x{h}.ps{'b' if big else 'd'}", psd_file(w, h, 8, 3, [[b"\xff" * w] * h] * 3, 1, big, resources=res), shown(thumb), 1, 3)


@family
def g_iff(c):
    chunk = lambda n, b: n + struct.pack(">I", len(b)) + b + bytes(len(b) % 2)

    def form(kind, w, h, planes, body, cmap=b"", camg=None, mask=0, pack=0, clear=0, name=b"BODY"):
        b = kind + chunk(b"BMHD", struct.pack(">HHhhBBBxHBBHH", w, h, 0, 0, planes, mask, pack, clear, 1, 1, w, h)) + chunk(b"ANNO", b"abc")
        if cmap:
            b += chunk(b"CMAP", cmap)
        if camg is not None:
            b += chunk(b"CAMG", struct.pack(">I", camg))
        return chunk(b"FORM", b + chunk(name, body))
    for k, (w, h) in enumerate([(1, 1), (9, 7), (61, 34), (130, 50)]):
        a = picture(w, h, k + 2, True)
        g = grey(a)
        tag = f"{w}x{h}"
        line = (w + 15) // 16 * 2

        def planar(v, planes, pack, mask=None):
            v = v.astype(np.uint32)
            o = b""
            for y in range(h):
                for q in range(planes + (mask is not None)):
                    r = np.packbits((v[y] >> q & 1 if q < planes else mask[y]).astype(np.uint8)).tobytes().ljust(line, b"\0")
                    o += packbits(r) if pack else r
            return o
        for pack in (0, 1):
            for planes in range(1, 9):
                n = 1 << planes
                idx, pal = indexes(w, h, n), palette(n, k)
                cm = pal[:, :3].tobytes()
                if planes != 6:
                    c.add("iff", f"planes{planes}_{pack}_{tag}.iff", form(b"ILBM", w, h, planes, planar(idx, planes, pack), cm, pack=pack), pal[idx][..., :3], 0, 0)
                c.add("iff", f"grey{planes}_{pack}_{tag}.iff", form(b"ILBM", w, h, planes, planar(idx, planes, pack), pack=pack), idx * (255.0 / (n - 1)), 0.6, 1)
            idx, pal = indexes(w, h, 32), palette(32, k) | 1
            cm = pal[:, :3].tobytes()
            keep = np.where(idx == 5, 0, 255)
            c.add("iff", f"clear_{pack}_{tag}.iff", form(b"ILBM", w, h, 5, planar(idx, 5, pack), cm, pack=pack, mask=2, clear=5), np.dstack([pal[idx][..., :3], keep]), 0, 0)
            c.add("iff", f"mask_{pack}_{tag}.iff", form(b"ILBM", w, h, 5, planar(idx, 5, pack, g > 120), cm, pack=pack, mask=1), np.dstack([pal[idx][..., :3], np.where(g > 120, 255, 0)]), 0, 0)
            i64 = indexes(w, h, 64)
            both = np.concatenate([pal[:, :3], pal[:, :3] >> 1])
            c.add("iff", f"halfbrite_{pack}_{tag}.iff", form(b"ILBM", w, h, 6, planar(i64, 6, pack), cm, camg=0x80, pack=pack), both[i64], 0, 0)
            old = palette(16, k) & 0xF0
            i16 = indexes(w, h, 16)
            c.add("iff", f"old_{pack}_{tag}.iff", form(b"ILBM", w, h, 4, planar(i16, 4, pack), old[:, :3].tobytes(), pack=pack), (old | old >> 4)[i16][..., :3], 0, 0)
            deep = a[..., 0].astype(np.uint32) | a[..., 1].astype(np.uint32) << 8 | a[..., 2].astype(np.uint32) << 16
            c.add("iff", f"deep24_{pack}_{tag}.iff", form(b"ILBM", w, h, 24, planar(deep, 24, pack), pack=pack), a[..., :3], 0, 0)
            c.add("iff", f"deep32_{pack}_{tag}.iff", form(b"ILBM", w, h, 32, planar(deep | a[..., 3].astype(np.uint32) << 24, 32, pack), pack=pack), a, 0, 0)
            chunky = [r.tobytes() + bytes(w % 2) for r in indexes(w, h, 256)]
            p256 = palette(256, k)
            c.add("iff", f"pbm_{pack}_{tag}.lbm", form(b"PBM ", w, h, 8, b"".join(packbits(r) if pack else r for r in chunky), p256[:, :3].tobytes(), pack=pack), p256[indexes(w, h, 256)][..., :3], 0, 0)
            for planes, camg in ((6, 0x800), (8, 0x800)):
                b = planes - 2
                base = palette(1 << b, k) | 1
                code = RNG.integers(0, 1 << planes, (h, w))
                ref = np.zeros((h, w, 3), np.uint8)
                for y in range(h):
                    last = base[0][:3].copy()
                    for x in range(w):
                        v, op = int(code[y, x]) & (1 << b) - 1, int(code[y, x]) >> b
                        if op == 0:
                            last = base[v][:3].copy()
                        else:
                            last[{1: 2, 2: 0, 3: 1}[op]] = v << 2 | v >> 4 if b == 6 else v * 17
                        ref[y, x] = last
                c.add("iff", f"ham{planes}_{pack}_{tag}.iff", form(b"ILBM", w, h, planes, planar(code, planes, pack), base[:, :3].tobytes(), camg=camg, pack=pack), ref, 0, 0)
        idx, pal = indexes(w, h, 16), palette(16, k)
        body = b"".join(np.packbits((idx[y] >> q & 1).astype(np.uint8)).tobytes().ljust(line, b"\0") for q in range(4) for y in range(h))
        c.add("iff", f"acbm_{tag}.iff", form(b"ACBM", w, h, 4, body, pal[:, :3].tobytes(), name=b"ABIT"), pal[idx][..., :3], 0, 0)


# ---------------------------------------------------------------- XCF

XCF_KINDS = {"u8": (150, "u1", 255), "u16": (250, "u2", 65535), "u32": (350, "u4", 4294967295), "f16": (550, "f2", 1), "f32": (650, "f4", 1), "f64": (750, "f8", 1),
             "u8lin": (100, "u1", 255), "u16lin": (200, "u2", 65535), "f32lin": (600, "f4", 1)}


def xcf_rle(px):
    """`px` is (count, bpp) bytes; every byte plane is packed on its own."""
    o = bytearray()
    for p in px.T:
        b, i = p.tobytes(), 0
        while i < len(b):
            j = i
            while j < len(b) and b[j] == b[i]:
                j += 1
            if j - i > 2:
                n = j - i
                o += bytes([n - 1, b[i]]) if n <= 127 else b"\x7f" + struct.pack(">H", n) + b[i:i + 1]
                i = j
            else:
                k = i
                while k < len(b) and b[k:k + 3] != b[k:k + 1] * 3:
                    k += 1
                n = k - i
                o += (bytes([256 - n]) if n <= 127 else b"\x80" + struct.pack(">H", n)) + b[i:k]
                i = k
    return bytes(o)


def xcf_file(w, h, layers, base=0, version=0, kind="u8", pack=1, cmap=None, props=b""):
    """`layers` from top to bottom: dicts with px (h, w, n) in 0..1, and x, y, mode, opacity, mask, visible, group, path, spaces."""
    code, dt, top = XCF_KINDS[kind]
    if version == 4:
        code = {150: 0, 250: 1}[code]
    elif version in (5, 6):
        code = {150: 150, 250: 250, 550: 450, 650: 550, 100: 100, 200: 200, 600: 500}[code]
    wide, order = version >= 11, ">" if version >= 12 else "<"
    ptr = ">Q" if wide else ">I"
    prop = lambda i, b: struct.pack(">II", i, len(b)) + b
    out = bytearray(b"gimp xcf " + (b"file" if version == 0 else b"v%03d" % version) + b"\0" + struct.pack(">III", w, h, base) + (struct.pack(">I", code) if version >= 4 else b""))
    if cmap is not None:
        out += prop(1, struct.pack(">I", len(cmap)) + cmap.tobytes())
    out += prop(17, bytes([pack])) + props + prop(0, b"")
    table = len(out)
    size = struct.calcsize(ptr)
    out += bytes(size * (len(layers) + 2))

    def hierarchy(px):
        ph, pw, n = px.shape
        q = np.asarray(px, np.float64)
        q = (q * top if dt[0] == "u" else q)
        if dt[0] == "u":
            q = np.rint(q)
        raw = q.astype(order + dt if dt != "u1" else dt)
        bpp = raw.dtype.itemsize * n
        raw = np.ascontiguousarray(raw).view(np.uint8).reshape(ph, pw, bpp)
        here = len(out)
        out.extend(struct.pack(">III", pw, ph, bpp) + bytes(size * 2))
        struct.pack_into(ptr, out, here + 12, len(out))
        tiles = [(x, y) for y in range(0, ph, 64) for x in range(0, pw, 64)]
        level = len(out)
        out.extend(struct.pack(">II", pw, ph) + bytes(size * (len(tiles) + 1)))
        for i, (x, y) in enumerate(tiles):
            t = raw[y:y + 64, x:x + 64].reshape(-1, bpp)
            struct.pack_into(ptr, out, level + 8 + i * size, len(out))
            out.extend(t.tobytes() if pack == 0 else xcf_rle(t) if pack == 1 else zlib.compress(t.tobytes()))
        return here
    for i, l in enumerate(layers):
        px = l["px"]
        lh, lw, n = px.shape
        struct.pack_into(ptr, out, table + i * size, len(out))
        name = b"Ebene\0"
        out += struct.pack(">III", lw, lh, {1: 0, 3: 0, 2: 1, 4: 1}[n] + base * 2) + struct.pack(">I", len(name)) + name
        op = l.get("opacity", 1.0)
        out += prop(6, struct.pack(">I", round(op * 255))) + prop(33, struct.pack(">f", op)) + prop(8, struct.pack(">I", l.get("visible", 1))) + prop(7, struct.pack(">I", l.get("mode", 0)))
        out += prop(11, struct.pack(">I", l.get("use_mask", 1))) + prop(15, struct.pack(">ii", l.get("x", 0), l.get("y", 0)))
        for key, i2 in (("join", 35), ("join_space", 36), ("mix_space", 37)):
            if key in l:
                out += prop(i2, struct.pack(">i", l[key]))
        if l.get("group"):
            out += prop(29, b"")
        if "path" in l:
            out += prop(30, struct.pack(f">{len(l['path'])}I", *l["path"]))
        out += prop(0, b"")
        at = len(out)
        out += bytes(size * 2)
        struct.pack_into(ptr, out, at, hierarchy(px))
        if "mask" in l:
            m = len(out)
            struct.pack_into(ptr, out, at + size, m)
            out += struct.pack(">III", lw, lh, 5) + b"Maske" + prop(0, b"")
            hp = len(out)
            out += bytes(size)
            struct.pack_into(ptr, out, hp, hierarchy(l["mask"][..., None]))
    return bytes(out)


def lit(x):
    x = np.asarray(x, np.float64)
    return np.where(x <= 0.04045, x / 12.92, (np.maximum(x + 0.055, 0) / 1.055) ** 2.4)


def xcf_mix(mode, a, b):
    """GIMP's formulas, written out from its documentation of the layer modes."""
    div = lambda x, y: np.clip(np.where(np.abs(y) > 1e-6, x / np.where(np.abs(y) > 1e-6, y, 1), np.where(np.abs(x) > 1e-6, 42949672.0, 0)), -42949672.0, 42949672.0)
    screen = 1 - (1 - a) * (1 - b)
    return {3: lambda: a * b, 4: lambda: screen, 5: lambda: (1 - a) * a * b + a * screen, 6: lambda: abs(a - b), 7: lambda: a + b, 8: lambda: a - b, 9: lambda: np.minimum(a, b), 10: lambda: np.maximum(a, b),
            15: lambda: div(a, b), 16: lambda: div(a, 1 - b), 17: lambda: 1 - div(1 - a, b), 18: lambda: np.where(b > 0.5, 1 - (1 - a) * (1 - 2 * (b - 0.5)), 2 * a * b), 19: lambda: (1 - a) * a * b + a * screen,
            20: lambda: a - b + 0.5, 21: lambda: a + b - 0.5, 23: lambda: np.where(a < 0.5, 2 * a * b, 1 - 2 * (1 - a) * (1 - b)),
            48: lambda: np.where(b <= 0.5, np.maximum(1 - div(1 - a, 2 * b), 0), np.minimum(div(a, 2 * (1 - b)), 1)), 49: lambda: np.where(b > 0.5, np.maximum(a, 2 * (b - 0.5)), np.minimum(a, 2 * b)),
            50: lambda: a + 2 * b - 1, 51: lambda: np.where(a + b < 1, 0.0, 1.0), 52: lambda: 0.5 - 2 * (a - 0.5) * (b - 0.5), 53: lambda: a + b - 1}[mode]()


def xcf_hsv(mode, a, b):
    import colorsys
    out = np.zeros_like(a)
    for i in np.ndindex(a.shape[:2]):
        x, y = a[i], b[i]
        if mode == 13:
            hx, hy = colorsys.rgb_to_hls(*x), colorsys.rgb_to_hls(*y)
            out[i] = colorsys.hls_to_rgb(hy[0], hx[1], hy[2])
        else:
            hx, hy = colorsys.rgb_to_hsv(*x), colorsys.rgb_to_hsv(*y)
            out[i] = colorsys.hsv_to_rgb(*{11: (hy[0], hx[1], hx[2]) if hy[1] else hx, 12: (hx[0], hy[1], hx[2]), 14: (hx[0], hx[1], hy[2])}[mode])
    return out


def over(dst, src, mode=0, opacity=1.0, mask=None):
    """Straight RGBA in 0..1. New modes join in linear light, old ones in encoded values."""
    new = {30: 3, 31: 4, 32: 6, 33: 7, 34: 8, 35: 9, 36: 10, 41: 15, 42: 16, 43: 17, 44: 18, 45: 19, 46: 20, 47: 21, 37: 11, 38: 12, 39: 13, 40: 14}
    a, b = dst[..., :3], src[..., :3]
    la = src[..., 3:] * opacity * (1 if mask is None else mask[..., None])
    ia = dst[..., 3:]
    old = mode <= 22
    if mode in (0, 1, 28):
        comp, union = b, True
    else:
        base = new.get(mode, mode)
        f = xcf_hsv if base in (11, 12, 13, 14) else xcf_mix
        lin_mix = mode in (30, 33, 34, 41)
        comp = f(base, lit(a), lit(b)) if lin_mix else f(base, a, b)
        comp = np.where(comp < 0, comp * 12.92, srgb(comp)) if lin_mix else comp
        if old:
            comp = np.clip(comp, 0, 1)
        union = False
    go, back = (lambda v: v, lambda v: v) if old else (lambda v: np.where(v < 0, v / 12.92, lit(np.maximum(v, 0))), srgb)
    A, B, K = go(a), go(b), go(comp)
    if union:
        na = la + (1 - la) * ia
        rgb = (K * la * ia + B * la * (1 - ia) + A * ia * (1 - la)) / np.maximum(na, 1e-9)
    else:
        na = ia
        rgb = np.where(ia > 0, K * la + A * (1 - la), A)
    return np.dstack([back(rgb), na])


@family
def g_xcf(c):
    show = lambda x: np.clip(np.nan_to_num(x), 0, 1) * 255
    clear = lambda w, h: np.zeros((h, w, 4))
    for k, (w, h) in enumerate([(1, 1), (64, 64), (100, 70), (130, 65)]):
        a = picture(w, h, k + 2, True) / 255.0
        g = grey(picture(w, h, k + 2)) / 255.0
        tag = f"{w}x{h}"
        for version in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14):
            for kind in XCF_KINDS:
                if version < 4 and kind != "u8" or version == 4 and kind not in ("u8", "u16") or version in (5, 6) and kind in ("u32", "f64"):
                    continue
                pack = (k + version + len(kind)) % 3 if version >= 8 else 1
                enc = (lambda x: np.dstack([lit(x[..., :-1]), x[..., -1:]]) if x.shape[2] in (2, 4) else lit(x)) if "lin" in kind else lambda x: x
                tol, peak = (4, 24) if kind == "u8lin" else (0.6, 1.5)
                for n, px, ref in ((4, a, a), (3, a[..., :3], a[..., :3])):
                    c.add("xcf", f"v{version}_{kind}_{n}_{tag}.xcf", xcf_file(w, h, [dict(px=enc(px))], 0, version, kind, pack), show(ref), tol, peak)
                if version in (0, 9, 12):
                    c.add("xcf", f"v{version}_{kind}_grey_{tag}.xcf", xcf_file(w, h, [dict(px=enc(g[..., None]))], 1, version, kind, pack), show(g), tol, peak)
                    c.add("xcf", f"v{version}_{kind}_greya_{tag}.xcf", xcf_file(w, h, [dict(px=enc(np.dstack([g, a[..., 3]])))], 1, version, kind, pack), show(np.dstack([g, g, g, a[..., 3]])), tol, peak)
        for pack in (0, 1, 2):
            idx, pal = indexes(w, h, 200), palette(200, k)
            c.add("xcf", f"index_{pack}_{tag}.xcf", xcf_file(w, h, [dict(px=idx[..., None] / 255.0)], 2, 0, "u8", pack, cmap=pal[:, :3]), pal[idx][..., :3], 0, 0)
            hole = np.dstack([idx / 255.0, g > 0.5])
            c.add("xcf", f"indexa_{pack}_{tag}.xcf", xcf_file(w, h, [dict(px=hole)], 2, 3, "u8", pack, cmap=pal[:, :3]), np.dstack([pal[idx][..., :3], np.where(g > 0.5, 255, 0)]), 0, 0)
    w, h = 90, 70
    low = picture(w, h, 1) / 255.0
    low = np.dstack([low, np.ones((h, w))])
    part = picture(w, h, 9, True) / 255.0
    base = over(clear(w, h), low)
    faint = low.copy()
    faint[..., 3] = part[..., 3][::-1]
    for mode in list(range(3, 22)) + [23] + list(range(28, 29)) + list(range(30, 54)) + [0]:
        for opacity in (1.0, 0.6):
            for under, u in ((low, "solid"), (faint, "faint")):
                ref = over(over(clear(w, h), under, 28 if mode > 22 else 0), part, mode, opacity)
                version = 0 if mode < 22 else 12
                c.add("xcf", f"mode{mode}_{opacity}_{u}.xcf", xcf_file(w, h, [dict(px=part, mode=mode, opacity=opacity), dict(px=under, mode=28 if mode > 22 else 0)], 0, version, "u8" if mode < 22 else "f32"), show(ref), 1.5, 4)
    mask = grey(picture(w, h, 5)) / 255.0
    c.add("xcf", "mask.xcf", xcf_file(w, h, [dict(px=part, mask=mask), dict(px=low)]), show(over(base, part, 0, 1, mask)), 1, 2)
    c.add("xcf", "mask_off.xcf", xcf_file(w, h, [dict(px=part, mask=mask, use_mask=0), dict(px=low)]), show(over(base, part)), 1, 2)
    c.add("xcf", "hidden.xcf", xcf_file(w, h, [dict(px=part, visible=0), dict(px=low)]), show(low), 0.6, 1)
    for x, y in ((20, 10), (-15, -30), (60, 50), (-200, 0)):
        big = clear(w, h)
        sy, sx = slice(max(y, 0), min(h, y + h)), slice(max(x, 0), min(w, x + w))
        if sx.stop > sx.start:
            big[sy, sx] = part[max(-y, 0):max(-y, 0) + sy.stop - sy.start, max(-x, 0):max(-x, 0) + sx.stop - sx.start]
        c.add("xcf", f"offset_{x}_{y}.xcf", xcf_file(w, h, [dict(px=part, x=x, y=y), dict(px=low)]), show(over(base, big)), 1, 2)
    group = over(over(clear(w, h), faint), part, 3)
    empty = np.zeros((h, w, 4))
    for op in (1.0, 0.5):
        files = [dict(px=empty, group=1, path=[0], opacity=op), dict(px=part, mode=3, path=[0, 0]), dict(px=faint, path=[0, 1]), dict(px=low, path=[1])]
        c.add("xcf", f"group_{op}.xcf", xcf_file(w, h, files, 0, 3), show(over(base, group, 0, op)), 1, 2)
        files[0] = dict(px=empty, group=1, path=[0], opacity=op, mode=61)
        through = over(over(base, faint), part, 3)
        c.add("xcf", f"pass_{op}.xcf", xcf_file(w, h, files, 0, 10), show(base * (1 - op) + through * op), 1, 2)
    nested = [dict(px=empty, group=1, path=[0]), dict(px=empty, group=1, path=[0, 0]), dict(px=part, path=[0, 0, 0]), dict(px=low, path=[1])]
    c.add("xcf", "nested.xcf", xcf_file(w, h, nested, 0, 3), show(over(base, part)), 1, 2)


# ---------------------------------------------------------------- PNG

def png_file(w, h, depth, kind, rows, filters=None, extra=(), step=None, parts=1):
    """`rows` are packed rows. Filters are applied row by row; `step` is the filter distance."""
    chunk = lambda n, b: struct.pack(">I", len(b)) + n + b + struct.pack(">I", zlib.crc32(n + b))
    raw, prev = bytearray(), None
    for y, r in enumerate(rows):
        r = np.frombuffer(r, np.uint8).astype(np.int32)
        up = np.zeros_like(r) if prev is None else prev
        left = np.concatenate([np.zeros(step, np.int32), r])[:len(r)]
        ul = np.concatenate([np.zeros(step, np.int32), up])[:len(r)]
        f = filters[y % len(filters)] if filters else 0
        if f == 4:
            p = left + up - ul
            pa, pb, pc = abs(p - left), abs(p - up), abs(p - ul)
            pred = np.where((pa <= pb) & (pa <= pc), left, np.where(pb <= pc, up, ul))
        else:
            pred = [0, left, up, (left + up) // 2][f]
        raw += bytes([f]) + ((r - pred) & 255).astype(np.uint8).tobytes()
        prev = r
    z = zlib.compress(bytes(raw))
    cut = [len(z) * i // parts for i in range(parts + 1)]
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, kind, 0, 0, 0)) + b"".join(chunk(n, b) for n, b in extra) + b"".join(chunk(b"IDAT", z[a:b]) for a, b in zip(cut, cut[1:])) + chunk(b"IEND", b"")


@family
def g_png(c):
    for k, (w, h) in enumerate([(1, 1), (9, 7), (61, 34), (300, 400)]):
        a = picture(w, h, k + 2, True)
        noise = RNG.integers(0, 256, (h, w, 4), np.uint8)
        for src, sn in ((a, "smooth"), (noise, "noise")):
            g = src[..., 0]
            for depth in (1, 2, 4, 8, 16):
                for kind, n in ((0, 1), (2, 3), (3, 1), (4, 2), (6, 4)):
                    if depth < 8 and kind in (2, 4, 6) or depth == 16 and kind == 3:
                        continue
                    q, look = quant(src[..., [0, 3]] if n == 2 else src[..., :n], min(depth, 8))
                    if depth == 16:
                        q = q * 257
                    extra = []
                    if kind == 3:
                        pal = palette(1 << depth, k)
                        tr = RNG.integers(0, 256, 1 << depth, np.uint8)
                        look = np.dstack([pal[q[..., 0]], tr[q[..., 0]]])
                        extra = [(b"PLTE", pal.tobytes()), (b"tRNS", tr.tobytes())]
                    look = look[..., 0] if n == 1 and kind != 3 else np.dstack([look[..., :1]] * 3 + [look[..., 1:]]) if n == 2 else look
                    rows = pack_msb(q, depth) if depth < 8 else [r.tobytes() for r in q.astype(">u2" if depth == 16 else "u1").reshape(h, -1)]
                    for fn, f in {"none": [0], "sub": [1], "up": [2], "average": [3], "paeth": [4], "mixed": [1, 2, 4, 3, 0, 4, 4, 2]}.items():
                        c.add("png", f"{sn}_{kind}_{depth}_{fn}_{w}x{h}.png", png_file(w, h, depth, kind, rows, f, extra, max(1, n * depth // 8), 1 + (depth == 8) * 3), look, 0, 0)
        g = grey(a)
        rows = [r.tobytes() for r in a[..., :3]]
        key = tuple(int(v) for v in a[0, 0, :3])
        c.add("png", f"key_{w}x{h}.png", png_file(w, h, 8, 2, rows, [1], [(b"tRNS", struct.pack(">3H", *key))], 3), np.dstack([a[..., :3], np.where((a[..., :3] == key).all(2), 0, 255)]), 0, 0)
        c.add("png", f"gamma_{w}x{h}.png", png_file(w, h, 8, 2, rows, [1], [(b"gAMA", struct.pack(">I", 100000))], 3), srgb(a[..., :3] / 255.0) * 255, 1, 2)
        im = Image.fromarray(a)
        c.add("png", f"icc_{w}x{h}.png", pil(im, "PNG", icc_profile=ICC_SRGB), a, 0, 0, "Pillow")
        c.add("png", f"animated_{w}x{h}.png", pil(im, "PNG", save_all=True, append_images=[Image.fromarray(255 - a)], duration=100), a, 0, 0, "Pillow")
        for pix, arr in (("rgba", a), ("rgb24", a[..., :3].copy()), ("gray", g), ("rgb48be", a[..., :3].astype(">u2") * 257)):
            data = ff_encode(arr, pix, ["-c:v", "png", "-flags", "+ildct"], "png")
            if data:
                c.add("png", f"adam7_{pix}_{w}x{h}.png", data, arr if arr.dtype == np.uint8 else a[..., :3], 0, 0, "FFmpeg")
    w, h = 96, 64
    for curve, code in (("pq", 16), ("hlg", 18)):
        stored, ref = hdr_pair(w, h, curve)
        c.add("png", f"cicp_{curve}.png", png_file(w, h, 16, 2, [r.astype(">u2").tobytes() for r in stored], [1], [(b"cICP", bytes([9, code, 0, 1]))], 6), ref, 1, 3)
    a = picture(w, h, 3)
    wide = np.rint(srgb(linear(a) @ np.linalg.inv(M2020).T) * 65535).astype(">u2")
    c.add("png", "cicp_wide.png", png_file(w, h, 16, 2, [r.tobytes() for r in wide], [4], [(b"cICP", bytes([9, 13, 0, 1]))], 6), a, 1, 3)


def tj(a, fmt, bits=8, **set_):
    """A JPEG by TurboJPEG for the variants Pillow cannot write. `fmt` is its pixel format number."""
    path = Path(__file__).parent.parent / "build/deps/bin/turbojpeg.dll"
    if not path.exists():
        return None
    C = ctypes.CDLL(str(path))
    C.tj3Init.restype = ctypes.c_void_p
    keys = dict(quality=3, subsampling=4, space=8, progressive=12, arithmetic=14, lossless=15, rows=19)
    h, out, n = ctypes.c_void_p(C.tj3Init(0)), ctypes.c_void_p(), ctypes.c_size_t()
    for k, v in ({"quality": 95, "subsampling": 0} | set_ | ({"bits": bits} if bits != 8 else {})).items():
        C.tj3Set(h, 7 if k == "bits" else keys[k], v)
    a = np.ascontiguousarray(a, np.uint8 if bits == 8 else np.uint16)
    call = {8: C.tj3Compress8, 12: C.tj3Compress12, 16: C.tj3Compress16}[bits]
    assert call(h, a.ctypes.data_as(ctypes.c_void_p), a.shape[1], 0, a.shape[0], fmt, ctypes.byref(out), ctypes.byref(n)) == 0
    data = ctypes.string_at(out, n.value)
    C.tj3Free(out)
    C.tj3Destroy(h)
    return data


def icc_matrix(m, gamma):
    """An ICC display profile from an RGB to XYZ (D50) matrix and one gamma."""
    def tag(sig, body):
        return sig, body + bytes(-len(body) % 4)
    s15 = lambda v: struct.pack(">i", round(v * 65536))
    xyz = lambda v: b"XYZ " + bytes(4) + b"".join(s15(x) for x in v)
    curve = b"curv" + bytes(4) + struct.pack(">IH", 1, round(gamma * 256))
    tags = [tag(b"desc", b"desc" + bytes(4) + struct.pack(">I", 5) + b"wide\0" + bytes(78)), tag(b"cprt", b"text" + bytes(4) + b"CC0\0"), tag(b"wtpt", xyz((0.9642, 1, 0.8249)))]
    tags += [tag(n, xyz(m[:, i])) for i, n in enumerate((b"rXYZ", b"gXYZ", b"bXYZ"))] + [tag(n, curve) for n in (b"rTRC", b"gTRC", b"bTRC")]
    at, index, body = 128 + 4 + 12 * len(tags), b"", b""
    for sig, b in tags:
        index += sig + struct.pack(">II", at + len(body), len(b))
        body += b
    n = at + len(body)
    head = struct.pack(">I4sI4s4s4s", n, bytes(4), 0x2100000, b"mntr", b"RGB ", b"XYZ ") + bytes(12) + b"acsp" + bytes(28) + b"".join(s15(x) for x in (0.9642, 1, 0.8249))
    return head + bytes(128 - len(head)) + struct.pack(">I", len(tags)) + index + body


# Adobe RGB (1998) and sRGB, both adapted to D50.
ADOBE = np.array([[0.60974, 0.20528, 0.14919], [0.31111, 0.62567, 0.06322], [0.01947, 0.06087, 0.74457]])
SRGB50 = np.array([[0.43607, 0.38515, 0.14307], [0.22249, 0.71687, 0.06061], [0.01392, 0.09708, 0.71410]])


@family
def g_jpeg(c):
    for k, (w, h) in enumerate([(1, 1), (8, 8), (17, 31), (160, 100), (301, 211)]):
        a = picture(w, h, k + 2)
        g = grey(a)
        im = Image.fromarray(a)
        for q in (30, 75, 95):
            for ss in (0, 1, 2):
                for prog in (False, True):
                    data = pil(im, "JPEG", quality=q, subsampling=ss, progressive=prog, optimize=prog, restart_marker_blocks=2 if q == 75 else 0)
                    c.add("jpeg", f"q{q}_{ss}_{'prog' if prog else 'base'}_{w}x{h}.jpg", data, shown(data), 1.2, 14, "Pillow")
            data = pil(Image.fromarray(g), "JPEG", quality=q)
            c.add("jpeg", f"grey_{q}_{w}x{h}.jpg", data, shown(data), 0.5, 2, "Pillow")
        data = pil(im, "JPEG", quality=95, subsampling=0, icc_profile=ICC_SRGB)
        c.add("jpeg", f"icc_{w}x{h}.jpg", data, shown(data), 1.2, 14, "Pillow")
        for o in range(1, 9):
            ex = Image.Exif()
            ex[0x112] = o
            data = pil(im, "JPEG", quality=95, subsampling=0, exif=ex)
            t = shown(data)[..., :3]
            t = {1: t, 2: t[:, ::-1], 3: t[::-1, ::-1], 4: t[::-1], 5: t.transpose(1, 0, 2), 6: t[::-1].transpose(1, 0, 2), 7: t[::-1, ::-1].transpose(1, 0, 2), 8: t[:, ::-1].transpose(1, 0, 2)}[o]
            c.add("jpeg", f"turn{o}_{w}x{h}.jpg", data, t, 1.2, 14, "Pillow")
        cmyk = Image.fromarray(np.dstack([255 - a, np.full((h, w), 40, np.uint8)]), "CMYK")
        data = pil(cmyk, "JPEG", quality=95, subsampling=0)
        ink = 255 - np.asarray(Image.open(io.BytesIO(data))).astype(np.float64)
        c.add("jpeg", f"cmyk_{w}x{h}.jpg", data, ink[..., :3] * ink[..., 3:] / 255, 1.5, 6, "Pillow")
        data = pil(im, "JPEG", quality=95, keep_rgb=True)
        c.add("jpeg", f"rgb_{w}x{h}.jpg", data, shown(data), 1, 3, "Pillow")
        for pix, arr in (("yuvj411p", a), ("yuvj440p", a)):
            data = ff_encode(arr, "rgb24", ["-c:v", "mjpeg", "-pix_fmt", pix, "-q:v", "2"], "jpg")
            if data:
                c.add("jpeg", f"{pix}_{w}x{h}.jpg", data, shown(data), 1.5, 20, "FFmpeg")
        wide = np.clip(linear(a) @ (np.linalg.inv(ADOBE) @ SRGB50).T, 0, 1) ** (256 / 563) * 255
        data = pil(Image.fromarray(np.rint(wide).astype(np.uint8)), "JPEG", quality=100, subsampling=0, icc_profile=icc_matrix(ADOBE, 563 / 256))
        c.add("jpeg", f"adobe_rgb_{w}x{h}.jpg", data, a, 2, 16, "Pillow")
        deep = a.astype(np.uint16)
        ink = np.dstack([255 - a, np.full((h, w), 40, np.uint8)])
        for name, data, ref, tol, peak in (
            ("arithmetic", tj(a, 0, arithmetic=1), a, 3, 24),
            ("arithmetic_prog", tj(a, 0, arithmetic=1, progressive=1), a, 3, 24),
            ("restart_rows", tj(a, 0, rows=1), a, 3, 24),
            ("411", tj(a, 0, subsampling=5), None, 1.5, 20),
            ("441", tj(a, 0, subsampling=6), None, 1.5, 20),
            ("ycck", tj(255 - ink, 11, space=4), a * (215 / 255), 3, 24),
            ("deep12", tj(deep * 16 + deep // 16, 0, 12), a, 3, 24),
            ("lossless8", tj(a, 0, lossless=1), a, 0, 0),
            ("lossless16", tj(deep * 257, 0, 16, lossless=1), a, 0, 0),
        ):
            if data:
                c.add("jpeg", f"{name}_{w}x{h}.jpg", data, shown(data) if ref is None else ref, tol, peak, "TurboJPEG")
    data = pil(Image.fromarray(picture(301, 211, 5)), "JPEG", quality=95, subsampling=0)
    c.add("jpeg", "no_end_marker.jpg", data[:-2], shown(data), 1.2, 14, "Pillow")
    c.add("jpeg", "bytes_behind.jpg", data + bytes(range(256)) * 9, shown(data), 1.2, 14, "Pillow")
    c.add("jpeg", "bytes_before_marker.jpg", data[:2] + b"\xff" * 7 + data[2:], shown(data), 1.2, 14, "Pillow")


def pcd(rgb, turn):
    """Photo CD with the three sizes that are stored without Huffman codes."""
    d = bytearray(0x30000 + 768 * 512 * 3 // 2)
    d[2048:2055] = b"PCD_IPI"
    d[72] = turn
    for off, k in ((0x2000, 4), (0xB800, 2), (0x30000, 1)):
        s = rgb[::k, ::k].astype(float)
        y = s @ (0.299, 0.587, 0.114)
        half = lambda v: (v[::2, ::2] + v[1::2, ::2] + v[::2, 1::2] + v[1::2, 1::2]) / 4
        byte = lambda v: np.clip(np.rint(v), 0, 255).astype(np.uint8)
        l, c1, c2 = byte(y / 1.3584), byte(half(s[..., 2] - y) / 2.2179 + 156), byte(half(s[..., 0] - y) / 1.8215 + 137)
        for i in range(len(c1)):
            row = l[2 * i].tobytes() + l[2 * i + 1].tobytes() + c1[i].tobytes() + c2[i].tobytes()
            d[off + i * len(row):off + (i + 1) * len(row)] = row
    return bytes(d)


@family
def g_pcd(c):
    a = np.repeat(np.repeat(picture(384, 256, 3), 2, 0), 2, 1)
    for turn in range(4):
        c.add("pcd", f"turn{turn}.pcd", pcd(a, turn), np.rot90(a, turn), 1.5, 4)


@family
def g_play(c):
    """Every frame of animations, after one rewind."""
    def add(name, data, ref, times, loops, tol=0, peak=0, source="Pillow"):
        for i, (r, us) in enumerate(zip(ref, times)):
            c.add("play", name, data, r, tol, peak, source, frame=i + 1, stay=us, loops=loops, frames=len(times))

    def pillow(data):
        im = Image.open(io.BytesIO(data))
        return [shown(data, i) for i in range(im.n_frames)]

    for w, h in ((40, 30), (131, 97)):
        frames = []
        for k in range(6):
            f = np.zeros((h, w, 4), np.uint8) if k % 2 else picture(w, h, 1)
            f = rgba(f).copy()
            y, x = k * h // 9, k * w // 9
            f[y:y + h // 3, x:x + w // 3] = picture(w // 3, h // 3, k + 2, True)
            frames.append(f)
        solid = [f.copy() for f in frames]
        for f in solid:
            f[..., 3] = np.where(f[..., 3] > 127, 255, 0)
            f[f[..., 3] == 0] = 0
        ims, hard = [Image.fromarray(f) for f in frames], [Image.fromarray(f) for f in solid]
        ms = [0, 10, 20, 50, 100, 2550]
        for disp in (0, 1, 2, 3):
            for loop in (None, 0, 3):
                kw = {} if loop is None else {"loop": loop}
                data = pil(hard[0], "GIF", save_all=True, append_images=hard[1:], duration=ms, disposal=disp, optimize=False, **kw)
                add(f"gif_{disp}_{loop}_{w}.gif", data, pillow(data), [100000, 100000, 20000, 50000, 100000, 2550000], 1 if loop is None else loop and loop + 1)
        for disp in (0, 1, 2):
            for blend in (0, 1):
                for first in (False, True):
                    kw = dict(default_image=True) if first else {}
                    data = pil(ims[0], "PNG", save_all=True, append_images=ims[0 if first else 1:], duration=[33, 10, 20, 50, 100, 2550], disposal=disp, blend=blend, loop=blend * 2, **kw)
                    # Pillow mixes translucent frames without regard to the canvas alpha.
                    r = subprocess.run([FFMPEG, "-v", "error", "-f", "apng", "-i", "-", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgba", "-"], input=data, capture_output=True)
                    got = np.frombuffer(r.stdout, np.uint8).reshape(-1, h, w, 4)
                    add(f"apng_{disp}_{blend}_{first}_{w}.png", data, got, [33000, 100000, 20000, 50000, 100000, 2550000], blend * 2, 0.5, 2, "Pillow, FFmpeg")
        for kind, kw in (("lossless", dict(lossless=True)), ("lossy", dict(quality=80)), ("mixed", dict(allow_mixed=True))):
            data = pil(ims[0], "WEBP", save_all=True, append_images=ims[1:], duration=[33, 10, 20, 50, 100, 2550], loop=2, **kw)
            add(f"webp_{kind}_{w}.webp", data, pillow(data), [33000, 100000, 20000, 50000, 100000, 2550000], 2, 0.5, 2, "Pillow/libwebp")
        data = pil(ims[0], "AVIF", save_all=True, append_images=ims[1:], duration=[33, 10, 20, 50, 100, 2550], quality=90)
        add(f"avif_{w}.avif", data, pillow(data), [33000, 100000, 20000, 50000, 100000, 2550000], 0, 1, 8, "Pillow/libavif")
        add(f"jxl_{w}.jxl", jxl_frames(frames), frames, [100000] * 6, 0, 0, 1, "FFmpeg/libjxl")
        out = Path(TEMP) / "play.jxl"
        r = subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", "25", "-i", "-", "-c:v", "libjxl_anim", "-distance", "0", str(out)], input=b"".join(f.tobytes() for f in frames), capture_output=True)
        if r.returncode == 0:
            add(f"jxl_{w}.jxl", out.read_bytes(), frames, [40000] * 6, 0, 0, 1, "FFmpeg/libjxl")


def main():
    out = Path(sys.argv[1])
    items, skipped = [], []
    # Pillow's libtiff reports refused combinations on stderr; the summary below lists them.
    with ProcessPoolExecutor(8, initializer=quiet, max_tasks_per_child=1) as pool:
        for name, more, less in pool.map(one, [(out, n) for n in sys.argv[2:] or list(FAMILIES)]):
            print(f"{name}: {len(more)}", flush=True)
            items += more
            skipped += less
    (out / "manifest.json").write_text(json.dumps(items, indent=0), encoding="utf-8")
    print(f"{len(items)} cases, {len({i['file'] for i in items})} files")
    (out / "skipped.txt").write_text("\n".join(skipped), encoding="utf-8")


def quiet():
    os.dup2(os.open(os.devnull, os.O_WRONLY), 2)


if __name__ == "__main__":
    main()
