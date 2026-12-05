import pathlib, subprocess, time, traceback
from PIL import ImageGrab

out_dir = pathlib.Path(r'C:\Users\Joshua\nyc-map\qa_shots\phase3')
res_dir = pathlib.Path(r'D:\nyc-map-build\fxserver\server-data\resources\nyc_p3_qa_cam')
out_dir.mkdir(parents=True, exist_ok=True)

signals = [res_dir / 'snap_signal.txt', out_dir / '_signal.txt']
for s in signals:
    if s.exists():
        s.unlink(missing_ok=True)

test_img = ImageGrab.grab().convert('RGB')
print(f'[OK] Capture self-test passed ({test_img.width}x{test_img.height})', flush=True)
print(f'[OK] Watching:\n  1) {signals[0]}\n  2) {signals[1]}', flush=True)
print('Switch to FiveM (Windowed/Borderless) and type /p3qa in chat (Ctrl+C to stop)...', flush=True)

last_msg = None
last_ts = 0.0
saved = 0

while True:
    for sig in signals:
        if sig.exists():
            time.sleep(0.12)
            try:
                msg = sig.read_text(encoding='utf-8', errors='ignore').strip()
                sig.unlink(missing_ok=True)
            except OSError:
                continue
            if not msg:
                continue
            now = time.time()
            if msg == last_msg and (now - last_ts) < 2.0:
                continue
            last_msg, last_ts = msg, now
            if msg == 'DONE':
                print(f'[DONE] Saved {saved} shot(s) to {out_dir}', flush=True)
                subprocess.Popen(['explorer', str(out_dir)])
                raise SystemExit(0)
            try:
                img = ImageGrab.grab().convert('RGB')
                dest = out_dir / msg
                img.save(dest, 'JPEG', quality=92)
                saved += 1
                print(f'  [SAVED {saved}/7] {dest} ({img.width}x{img.height})', flush=True)
            except Exception:
                traceback.print_exc()
    time.sleep(0.1)
