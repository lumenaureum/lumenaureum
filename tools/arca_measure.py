import argparse
import io
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import arca

WORDS = "bunny cadet river canal cameo quiet cedar aloe cable cargo"
MB = 1024 * 1024

def photos_for(size_mb):

    import random
    from PIL import Image
    rnd = random.Random(size_mb)
    base = []
    for k in range(6):
        im = Image.effect_noise((3000, 2000), 40 + 8 * k).convert("RGB")
        im = Image.merge("RGB", [im.getchannel(0), im.getchannel(0).rotate(90, expand=False), im.getchannel(0)])
        b = io.BytesIO()
        im.save(b, "JPEG", quality=88)
        base.append(b.getvalue())
    out, sizes = [], []
    while True:
        b = base[len(out) % len(base)]
        b = b[:-2] + rnd.randbytes(16) + b[-2:]
        if out and arca.estimate_bytes(sizes + [len(b)]) > size_mb * MB:
            return out
        out.append((f"photo-{len(out) + 1:04d}.jpg", b))
        sizes.append(len(b))

def descendants(pid):
    kids = {}
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                with open(f"/proc/{p}/stat") as f:
                    ppid = int(f.read().rsplit(")", 1)[1].split()[1])
                kids.setdefault(ppid, []).append(int(p))
            except (OSError, ValueError, IndexError):
                pass
    out, todo = [], [pid]
    while todo:
        for c in kids.get(todo.pop(), []):
            out.append(c)
            todo.append(c)
    return out

def rss_mb(pids):
    total = 0
    for p in pids:
        try:
            if b"run-driver" in Path(f"/proc/{p}/cmdline").read_bytes():
                continue
            for line in Path(f"/proc/{p}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except OSError:
            pass
    return total / 1024

class Peak:
    def __init__(self):
        self.peak, self.stop = 0.0, False
        self.t = threading.Thread(target=self.run, daemon=True)
        self.t.start()

    def run(self):
        while not self.stop:
            self.peak = max(self.peak, rss_mb(descendants(os.getpid())))
            time.sleep(0.2)

    def reset(self):
        self.peak = 0.0

def measure(pw, name, path, timeout_s, dl_dir):
    r = dict(browser=name, file_mb=round(path.stat().st_size / MB, 1), open_s=None, unlock_s=None, save_all_s=None,
             peak_mb=None, failure="")
    peak = Peak()
    try:
        b = getattr(pw, name).launch()
    except Exception as e:
        peak.stop = True
        r["failure"] = f"browser not available: {e}"[:200]
        return r
    try:
        ctx = b.new_context(accept_downloads=True)
        page = ctx.new_page()
        page.set_default_timeout(timeout_s * 1000)
        crashed = []
        page.on("crash", lambda *_: crashed.append(1))
        peak.reset()
        t = time.monotonic()
        page.goto(path.as_uri(), wait_until="domcontentloaded")
        page.wait_for_selector("#word")
        r["open_s"] = round(time.monotonic() - t, 1)
        t = time.monotonic()
        page.fill("#word", WORDS)
        page.click("#open")
        page.wait_for_function("() => document.querySelectorAll('.cell').length > 0")
        r["unlock_s"] = round(time.monotonic() - t, 1)
        t = time.monotonic()
        saved = 0
        if page.evaluate("() => document.getElementById('dlallb') !== null"):
            with page.expect_download(timeout=timeout_s * 1000) as dl:
                page.click("#dlallb")
            target = dl_dir / f"{name}-{path.stem}.zip"
            dl.value.save_as(target)
            saved = target.stat().st_size
            target.unlink()
        r["save_all_s"] = round(time.monotonic() - t, 1)
        r["saved_mb"] = round(saved / MB, 1)
        if crashed:
            r["failure"] = "page crashed"
        ctx.close()
    except Exception as e:
        r["failure"] = (type(e).__name__ + ": " + str(e).splitlines()[0])[:200]
    finally:
        r["peak_mb"] = round(peak.peak)
        peak.stop = True
        try:
            b.close()
        except Exception:
            pass
    return r

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--sizes", default="100,250,500,1000")
    ap.add_argument("--browsers", default="chromium,firefox,webkit")
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright
    results = []
    for size in [int(s) for s in a.sizes.split(",")]:
        path = out / f"arca-{size}mb.html"
        if not path.exists():
            t = time.monotonic()
            ph = photos_for(size)
            path.write_bytes(arca.build_arca(ph, WORDS).data)
            print(f"built {path.name}: {path.stat().st_size / MB:.0f} MB, {len(ph)} photos, "
                  f"{time.monotonic() - t:.0f} s", flush=True)
            del ph
        for name in a.browsers.split(","):
            with sync_playwright() as pw:
                r = measure(pw, name, path, a.timeout, out)
            r["size"] = size
            results.append(r)
            print(json.dumps(r), flush=True)
            (out / "results.json").write_text(json.dumps(results, indent=1))
    print("\n| size | browser | file MB | open s | unlock s | save all s | peak MB | failure |")
    print("|---|---|---|---|---|---|---|---|")
    for r in results:
        print(f"| {r['size']} MB | {r['browser']} | {r['file_mb']} | {r['open_s']} | {r['unlock_s']} | "
              f"{r['save_all_s']} | {r['peak_mb']} | {r['failure'] or '-'} |")

if __name__ == "__main__":
    main()

