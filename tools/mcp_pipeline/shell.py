"""General command runner for map-mcp: any program or shell command, with the build venv's python standing in for
`python` (blender_run_script uses Blender's embedded python; this is the .venv one, with numpy / rasterio / the
repo importable).

Short commands run in the foreground (<= 300 s, output returned). Long ones run as background jobs (job_status /
job_log / job_cancel), sharing the 2-job limit.

Guards (best effort; the operating rules carry the rest):
  - cwd must be under the repo or D:\\nyc-map-build;
  - a command or inline code that names a secret file (server.cfg, .env, key / credential files, the HTTP key file)
    is refused, and secret values in output are redacted;
  - git commands that change history or the working tree (commit, push, reset, stash, checkout, ...) are refused;
  - commands that would modify the GTA V install (delete / move / copy / redirect into it) are refused."""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from tools.mcp_pipeline import jobs as J
from tools.mcp_pipeline import policy as P
from tools.mcp_pipeline.config import GAME, MCP_TMP, PY, REPO, child_env

PY_SCRIPTS = MCP_TMP / "py"                 # run_python(code=...) scripts are saved here (kept for the record)
FG_MAX_S = 300
OUT_MAX = 20_000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000

PY_ALIASES = {"python", "python.exe", "python3", "python3.exe", "py", "py.exe"}
GIT_RE = re.compile(r"\bgit(\.exe)?\s+(-c\s+\S+\s+)*(commit|push|reset|stash|checkout|switch|restore|rebase|clean|merge|"
                    r"cherry-pick|revert|am|pull|filter-branch|update-ref|gc|prune)\b", re.IGNORECASE)
MODIFY_RE = re.compile(r"\b(del|erase|rd|rmdir|rm|move|mv|ren|rename|copy|cp|xcopy|robocopy|mklink|remove-item|"
                       r"move-item|copy-item|rename-item|set-content|add-content|out-file|new-item|clear-content|"
                       r"shutil|unlink|rmtree|write_bytes|write_text|open\([^)]*['\"][wa])\b|>", re.IGNORECASE)
TOKEN_SPLIT = re.compile(r"[\s\"'`;|&<>(),=\[\]{}]+")


class CommandError(PermissionError):
    pass


def _denied_names(text: str) -> list[str]:
    """Secret-looking file names / folders mentioned anywhere in a command or script."""
    hits = []
    for tok in TOKEN_SPLIT.split(text):
        if not tok:
            continue
        parts = [x for x in re.split(r"[\\/]+", tok) if x]
        if not parts:
            continue
        name = parts[-1].lower()
        if any(fnmatch.fnmatch(name, pat) for pat in P.DENY_NAMES) \
                or any(x.lower() in P.DENY_DIRS for x in parts):
            hits.append(tok)
    return hits


def _guard(text: str, game_check: bool = True) -> None:
    bad = _denied_names(text)
    if bad:
        raise CommandError(f"refused: the command names secret / denied files {bad[:5]} (server.cfg, .env, keys, "
                           ".git internals are never exposed)")
    if GIT_RE.search(text):
        raise CommandError("refused: no git commits / pushes / resets / checkouts (rule 5). Read-only git "
                           "(status, diff, log, show) is fine; or use git_diff")
    low = text.lower()
    if game_check and (str(GAME).lower() in low or "gtavenhanced" in low) and MODIFY_RE.search(text):
        raise CommandError(f"refused: the GTA V install ({GAME}) is read-only; write copies under D:\\nyc-map-build")


def _cwd(cwd: str | None) -> Path:
    p = P.resolve(cwd or str(REPO))
    if not any(P._under(p, r) for r in (P.REPO, P.BUILD)):
        raise CommandError(f"cwd must be under {P.REPO} or {P.BUILD} (got {p})")
    if not p.is_dir():
        raise NotADirectoryError(str(p))
    return p


def _venv(argv: list[str]) -> list[str]:
    if argv and Path(argv[0]).name.lower() in PY_ALIASES:
        argv = [str(PY), *(["-B"] if "-B" not in argv[1:2] else []), *argv[1:]]
    return argv


def _prepare(command: str | list[str], shell: str) -> tuple[list[str], str]:
    """argv to execute and the text the guards look at."""
    shell = (shell or "auto").lower()
    if isinstance(command, list):
        argv = [str(a) for a in command]
        if not argv:
            raise ValueError("empty command")
        if shell in ("auto", "none"):
            return _venv(argv), " ".join(argv)
        command = subprocess.list2cmdline(argv)
    text = str(command).strip()
    if not text:
        raise ValueError("empty command")
    first = TOKEN_SPLIT.split(text, maxsplit=1)[0]
    if Path(first).name.lower() in PY_ALIASES:          # `python ...` always means the build venv
        text = f'"{PY}" -B' + text[len(first):] if "-B" not in text.split()[1:2] else f'"{PY}"' + text[len(first):]
    # The command line goes into a script file: passing it as an argv element makes Python escape its quotes for
    # the C runtime, which cmd.exe does not understand ("\"D:\...python.exe\"" is not recognized).
    PY_SCRIPTS.mkdir(parents=True, exist_ok=True)
    stem = PY_SCRIPTS / f"cmd_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 1_000_000}"
    if shell == "powershell":
        f = stem.with_suffix(".ps1")
        f.write_text(text + "\n", encoding="utf-8-sig")
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(f)], text
    f = stem.with_suffix(".cmd")
    f.write_text("@echo off\r\nchcp 65001 >nul\r\n" + text + "\r\n", encoding="utf-8")
    return ["cmd.exe", "/d", "/c", str(f)], text


def _clean(out: str) -> str:
    out = out[-OUT_MAX:]
    return P.redact(out)


def run_command(command: str | list[str], cwd: str | None = None, timeout_s: float = 120, background: bool = False,
                shell: str = "auto", wait_seconds: float = 0) -> dict[str, Any]:
    argv, text = _prepare(command, shell)
    _guard(text)
    wd = _cwd(cwd)
    if background:
        st = J.start("cmd", argv, label=text[:80], cwd=wd)
        if wait_seconds:
            st = J.wait(st["id"], wait_seconds)
        if st["status"] != "running":
            st["log_tail"] = J.tail(st["id"], 60)["tail"]
        return st
    timeout_s = max(1.0, min(float(timeout_s or 120), FG_MAX_S))
    flags = (CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW) if sys.platform == "win32" else 0
    t0 = time.time()
    proc = subprocess.Popen(argv, cwd=str(wd), env=child_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=flags)
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        timed_out = False
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        out, _ = proc.communicate()
        timed_out = True
    text_out = (out or b"").decode("utf-8", "replace")
    res = {"command": text[:500], "cwd": str(wd), "exit_code": proc.returncode, "seconds": round(time.time() - t0, 1),
           "output": _clean(text_out), "output_truncated": len(text_out) > OUT_MAX}
    if timed_out:
        res["timed_out"] = True
        res["note"] = f"killed after {timeout_s:.0f} s; run it with background=true (then job_status / job_log)"
    return res


def run_python(code: str = "", script: str = "", args: list[str] | None = None, cwd: str | None = None,
               timeout_s: float = 120, background: bool = False, wait_seconds: float = 0) -> dict[str, Any]:
    """Build-venv python on inline code (saved to tmp/mcp/py/) or on an existing .py under the roots."""
    if bool(code) == bool(script):
        raise ValueError("give exactly one of code or script")
    args = [str(a) for a in (args or [])]
    if code:
        if P.has_secret(code):
            raise CommandError("refused: the code contains a secret value")
        _guard(code, game_check=False)      # code that reads game files and writes results to D: is fine
        PY_SCRIPTS.mkdir(parents=True, exist_ok=True)
        path = PY_SCRIPTS / f"run_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid() % 1000}_{int(time.time() * 1e3) % 1000}.py"
        path.write_text(code, encoding="utf-8")
    else:
        path = P.check_read(script)
        if path.suffix.lower() != ".py" or not path.is_file():
            raise ValueError(f"script must be an existing .py file: {path}")
        # existing scripts are not content-checked (pipeline code may mention server.cfg); output is still redacted
    res = run_command([str(PY), "-B", str(path), *args], cwd=cwd, timeout_s=timeout_s, background=background,
                      shell="none", wait_seconds=wait_seconds)
    res["script"] = str(path)
    return res
