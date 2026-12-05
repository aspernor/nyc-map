"""Background jobs: every long run (build, atlas, pytest, CodeWalker, Blender) is a detached process with a job
folder under D:\\nyc-map-build\\tmp\\mcp\\jobs\\<id> (job.json, log.txt, exit.json, out\\). At most MAX_JOBS run at
once. Status is recomputed from disk, so it survives MCP server restarts."""
from __future__ import annotations

import ctypes
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from tools.mcp_pipeline import policy as P
from tools.mcp_pipeline.config import JOBS, MAX_JOBS, MAX_WAIT_S, PY, REPO, child_env, ensure_dirs

RUNNER = Path(__file__).resolve().parent / "runner.py"
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
JOB_OUT = "{JOB_OUT}"            # placeholder in a command, replaced by the job's own out\ folder


class JobError(RuntimeError):
    pass


def _pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        import os
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _job_dir(job_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", job_id or ""):
        raise JobError(f"bad job id {job_id!r}")
    d = JOBS / job_id
    if not (d / "job.json").is_file():
        raise JobError(f"no such job {job_id}")
    return d


def _status(d: Path) -> dict[str, Any]:
    j = json.loads((d / "job.json").read_text(encoding="utf-8"))
    ex = d / "exit.json"
    if (d / "cancelled").exists():
        j["status"] = "cancelled"
    elif ex.is_file():
        e = json.loads(ex.read_text(encoding="utf-8"))
        j.update(e)
        j["status"] = "succeeded" if e["returncode"] == 0 else "failed"
    elif _pid_alive(j["pid"]):
        j["status"] = "running"
        j["elapsed_s"] = round(time.time() - j["started_ts"], 1)
    else:
        j["status"] = "lost"
    return j


def all_jobs() -> list[dict[str, Any]]:
    ensure_dirs()
    out = []
    for d in sorted(JOBS.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if (d / "job.json").is_file():
            try:
                out.append(_status(d))
            except Exception:  # noqa: BLE001
                continue
    return out


def running() -> list[dict[str, Any]]:
    return [j for j in all_jobs() if j["status"] == "running"]


def start(kind: str, cmd: list[str], *, label: str = "", cwd: Path = REPO, out_dir: Path | None = None,
          exclusive: str | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Launch cmd detached. exclusive: refuse while another job of that exclusivity group runs (e.g. 'phase1')."""
    ensure_dirs()
    run = running()
    if len(run) >= MAX_JOBS:
        raise JobError(f"{len(run)} jobs already running (max {MAX_JOBS}): " + ", ".join(j["id"] for j in run)
                       + ". Wait for one (job_status) or cancel it (job_cancel).")
    if exclusive and any(j.get("exclusive") == exclusive for j in run):
        raise JobError(f"a '{exclusive}' job is already running: "
                       + ", ".join(j["id"] for j in run if j.get("exclusive") == exclusive))
    job_id = f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    d = JOBS / job_id
    (d / "out").mkdir(parents=True)
    out_dir = out_dir or (d / "out")
    cmd = [str(c).replace(JOB_OUT, str(d / "out")) for c in cmd]
    meta = {"id": job_id, "kind": kind, "label": label, "cmd": [str(c) for c in cmd], "cwd": str(cwd),
            "out_dir": str(out_dir), "exclusive": exclusive, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "started_ts": time.time(), "log": str(d / "log.txt"), **(extra or {})}
    (d / "job.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    log = open(d / "log.txt", "wb")
    flags = (CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW) if sys.platform == "win32" else 0
    proc = subprocess.Popen([str(PY), "-B", str(RUNNER), str(d), "--", *[str(c) for c in cmd]], cwd=str(cwd),
                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=child_env(),
                            creationflags=flags, close_fds=True)
    log.close()
    meta["pid"] = proc.pid
    (d / "job.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return _status(d)


def status(job_id: str) -> dict[str, Any]:
    return _status(_job_dir(job_id))


def wait(job_id: str, seconds: float) -> dict[str, Any]:
    seconds = max(0.0, min(float(seconds or 0), MAX_WAIT_S))
    t_end = time.time() + seconds
    st = status(job_id)
    while st["status"] == "running" and time.time() < t_end:
        time.sleep(min(2.0, max(0.1, t_end - time.time())))
        st = status(job_id)
    return st


def tail(job_id: str, lines: int = 80, grep: str | None = None) -> dict[str, Any]:
    d = _job_dir(job_id)
    lp = d / "log.txt"
    text = lp.read_text(encoding="utf-8", errors="replace") if lp.is_file() else ""
    ls = text.splitlines()
    if grep:
        rx = re.compile(grep, re.IGNORECASE)
        ls = [ln for ln in ls if rx.search(ln)]
    lines = max(1, min(int(lines), 1000))
    return {**_status(d), "total_lines": len(ls), "tail": P.redact("\n".join(ls[-lines:])[-50_000:])}


def cancel(job_id: str) -> dict[str, Any]:
    d = _job_dir(job_id)
    st = _status(d)
    if st["status"] != "running":
        return {**st, "note": "not running"}
    (d / "cancelled").write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    r = subprocess.run(["taskkill", "/PID", str(st["pid"]), "/T", "/F"], capture_output=True, text=True)
    time.sleep(0.5)
    return {**_status(d), "taskkill": (r.stdout + r.stderr).strip()[-500:]}


def outputs(job_id: str, newer_only: bool = True) -> list[Path]:
    """Image files the job wrote to its out_dir (newest first)."""
    d = _job_dir(job_id)
    st = _status(d)
    od = Path(st["out_dir"])
    if not od.is_dir():
        return []
    imgs = [p for p in od.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
    if newer_only:
        imgs = [p for p in imgs if p.stat().st_mtime >= st["started_ts"] - 1]
    return sorted(imgs, key=lambda p: p.stat().st_mtime, reverse=True)


def external_processes(pattern: str = r"phase1_build_terrain|phase1_terrain_atlas|build_atlas|-m pytest|"
                                      r"blender\.exe|cw_compile\.exe|cwshot\.exe|cw_preview\.py"
                      ) -> list[dict[str, Any]]:
    """Pipeline processes running on this machine that this server did not necessarily start (another agent's
    build, for example). Command lines are filtered to pipeline tools and redacted."""
    if sys.platform != "win32":
        return []
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -ne $null } | "
          "Select-Object ProcessId,ParentProcessId,Name,CommandLine,CreationDate | ConvertTo-Json -Compress")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           text=True, timeout=30, encoding="utf-8", errors="replace")
        data = json.loads(r.stdout or "[]")
    except Exception:  # noqa: BLE001
        return []
    data = data if isinstance(data, list) else [data]
    rx = re.compile(pattern, re.IGNORECASE)
    out = []
    for p in data:
        cl = p.get("CommandLine") or ""
        if not rx.search(cl) or "Get-CimInstance" in cl or "mcp_pipeline" in cl:
            continue
        out.append({"pid": p.get("ProcessId"), "ppid": p.get("ParentProcessId"), "name": p.get("Name"),
                    "cmd": P.redact(cl)[:400]})
    return out


def phase1_build_running_elsewhere() -> list[dict[str, Any]]:
    return [p for p in external_processes(r"phase1_build_terrain")
            if (p["name"] or "").lower().startswith("python")]
