"""Decodes a corpus with `kova-image.exe --probe` and compares every pixel with the manifest.

    python scripts/check_corpus.py CORPUS [family ...] [--exe build/release/kova-image.exe] [--jobs 8] [--show N]

CORPUS/results.csv lists every case. Its column `displayed` comes from the last run of ui_corpus.py.
"""
import argparse, csv, json, subprocess, tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
from PIL import Image

KEYS = ("mip", "face", "page", "side", "develop", "frame")


def run(exe, root, items, tmp, k):
    """One process per share. A crash costs one file: the rest continues in a new process."""
    out, rest, part = [], items, 0
    while rest:
        lst, res, dump = tmp / f"{k}_{part}.txt", tmp / f"{k}_{part}.jsonl", tmp / f"{k}_{part}"
        dump.mkdir()
        lst.write_text("".join("\t".join([str(root / i["file"])] + [f"{n}={i[n]}" for n in KEYS if n in i]) + "\n" for i in rest), encoding="utf-8")
        why = "crash"
        try:
            p = subprocess.run([exe, "--probe", str(lst), str(res), str(dump)], capture_output=True, timeout=50)
            why = (p.stderr.decode("utf-8", "replace").strip().splitlines() or ["crash"])[0]
        except subprocess.TimeoutExpired:
            why = "timeout"
        lines = [json.loads(x) for x in res.read_text("utf-8", "replace").splitlines()] if res.exists() else []
        out += [(i, r, dump / f"{n}.raw") for n, (i, r) in enumerate(zip(rest, lines))]
        rest = rest[len(lines):]
        if rest:
            out.append((rest[0], {"error": "CRASH " + why, "w": 0, "h": 0}, None))
            rest = rest[1:]
        part += 1
    return out


def judge(root, item, res, raw):
    if res["error"]:
        return "error: " + res["error"]
    if (res["w"], res["h"]) != (item["width"], item["height"]):
        return f"size {res['w']}x{res['h']} instead of {item['width']}x{item['height']}"
    for key in ("stay", "loops", "frames"):
        if key in item and res[key] != item[key]:
            return f"{key} {res[key]} instead of {item[key]}"
    got = np.fromfile(raw, np.uint8).reshape(res["h"], res["w"], 4)[..., [2, 1, 0, 3]].astype(np.float64)
    if res["opaque"]:
        got[..., 3] = 255
    ref = np.asarray(Image.open(root / item["reference"])).astype(np.float64)
    # Colour below a transparent pixel has no meaning, so compare premultiplied colours.
    for a in (got, ref):
        a[..., :3] *= a[..., 3:] / 255
    d = np.abs(got - ref)
    mean, peak = d.mean(), np.percentile(d, 99)
    if mean > item["tolerance"] or peak > item["peak"]:
        return f"pixels: mean {mean:.2f} > {item['tolerance']} or p99 {peak:.0f} > {item['peak']}"
    return ""


def main():
    a = argparse.ArgumentParser()
    a.add_argument("corpus")
    a.add_argument("family", nargs="*")
    a.add_argument("--exe", default="build/release/kova-image.exe")
    a.add_argument("--jobs", type=int, default=8)
    a.add_argument("--show", type=int, default=12)
    o = a.parse_args()
    o.exe = str(Path(o.exe).resolve())
    root = Path(o.corpus).resolve()
    items = [i for i in json.loads((root / "manifest.json").read_text("utf-8")) if not o.family or i["family"] in o.family]
    with tempfile.TemporaryDirectory() as t, ThreadPoolExecutor(o.jobs) as pool:
        done = [r for f in [pool.submit(run, o.exe, root, items[k::o.jobs], Path(t), k) for k in range(o.jobs)] for r in f.result()]
        verdicts = [(i, r, judge(root, i, r, raw)) for i, r, raw in done]
        bad = [v for v in verdicts if v[2]]
        # The results stay next to the corpus for a closer look.
        (root / "results.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for _, r, _ in done), "utf-8")
    seen_in_window = json.loads((root / "shown.json").read_text("utf-8")) if (root / "shown.json").exists() else {}
    with open(root / "results.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["file", "request", "format", "variant", "width", "height", "decoder", "opened", "pixels_right", "displayed", "fallback", "ms", "pixel_kib", "reference", "error"])
        for i, r, why in sorted(verdicts, key=lambda v: v[0]["file"]):
            request = " ".join(f"{n}={i[n]}" for n in KEYS if n in i)
            shown = "" if request else seen_in_window.get(i["file"], "")
            w.writerow([i["file"], request, r.get("kind", ""), i["variant"], r["w"], r["h"], r.get("decoder", ""), not r["error"], not why, shown, r.get("fallback", ""), r.get("ms", ""), r["w"] * r["h"] * 4 // 1024, i["source"], why])
    total, fail = Counter(i["family"] for i in items), Counter(i["family"] for i, _, _ in bad)
    seen = Counter()
    for i, r, why in sorted(bad, key=lambda b: b[0]["file"]):
        seen[i["family"]] += 1
        if seen[i["family"]] <= o.show:
            print(f"  {i['file']} {' '.join(f'{n}={i[n]}' for n in KEYS if n in i)}: {why} [{r.get('decoder', '')}] {r.get('note', '')}")
    for f in total:
        print(f"{f:12} {total[f] - fail[f]:5} / {total[f]:5}")
    print(f"{'total':12} {len(items) - len(bad):5} / {len(items):5}   fallback used: {sum(bool(r.get('fallback')) for _, r, _ in done)}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
