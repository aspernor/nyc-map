"""Job wrapper (stdlib only): runs one command with its output already redirected to the job log, then writes
exit.json next to it, so job status survives MCP server restarts.

    python -B runner.py <job_dir> -- <command...>
"""
import json
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    argv = sys.argv[1:]
    job = Path(argv[0])
    cmd = argv[argv.index("--") + 1:]
    t0 = time.time()
    try:
        rc = subprocess.call(cmd, cwd=json.loads((job / "job.json").read_text(encoding="utf-8")).get("cwd"))
    except Exception as e:  # noqa: BLE001
        print(f"[runner] failed to start: {type(e).__name__}: {e}", flush=True)
        rc = 127
    (job / "exit.json").write_text(json.dumps({"returncode": rc, "ended": time.strftime("%Y-%m-%d %H:%M:%S"),
                                               "elapsed_s": round(time.time() - t0, 1)}), encoding="utf-8")
    print(f"[runner] exit {rc} after {time.time() - t0:.0f}s", flush=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
