"""Screen-capture watcher for the in-game /p4qa and /p5qa camera runs (nyc_p4_qa_cam resource).

The resource's server writes each shot's filename to a signal file; this grabs the screen and saves it:
`p5_*` shots go to qa_shots/phase5, everything else to qa_shots/phase4. Exits after `--sets` DONE signals
(default 2: one /p4qa run + one /p5qa run). Run FiveM windowed/borderless.
"""
import argparse
import pathlib
import time
import traceback

from PIL import ImageGrab

ap = argparse.ArgumentParser()
ap.add_argument("--sets", type=int, default=2)
args = ap.parse_args()

root = pathlib.Path(r"C:\Users\Joshua\nyc-map\qa_shots")
res_dir = pathlib.Path(r"D:\nyc-map-build\fxserver\server-data\resources\nyc_p4_qa_cam")
signals = [res_dir / "snap_signal.txt", root / "phase4" / "_signal.txt"]
for s in signals:
    s.unlink(missing_ok=True)
(root / "phase5").mkdir(parents=True, exist_ok=True)
test = ImageGrab.grab()
print(f"[OK] Capture self-test passed ({test.width}x{test.height}); waiting for /p4qa and /p5qa ...", flush=True)
last_msg, last_ts, saved, done = None, 0.0, 0, 0
while True:
    for sig in signals:
        if not sig.exists():
            continue
        time.sleep(0.12)
        try:
            msg = sig.read_text(encoding="utf-8", errors="ignore").strip()
            sig.unlink(missing_ok=True)
        except OSError:
            continue
        now = time.time()
        if not msg or (msg == last_msg and now - last_ts < 2.0):
            continue
        last_msg, last_ts = msg, now
        if msg == "DONE":
            done += 1
            print(f"[DONE {done}/{args.sets}] {saved} shot(s) saved", flush=True)
            if done >= args.sets:
                raise SystemExit(0)
            continue
        try:
            img = ImageGrab.grab().convert("RGB")
            dest = root / ("phase5" if msg.startswith("p5_") else "phase4") / msg
            img.save(dest, "JPEG", quality=92)
            saved += 1
            print(f"  [SAVED {saved}] {dest} ({img.width}x{img.height})", flush=True)
        except Exception:
            traceback.print_exc()
    time.sleep(0.1)
