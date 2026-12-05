"""File tools: read / list / search / write / patch anywhere under the repo and D:\\nyc-map-build, except secrets
(server.cfg, .env, key files) and .git internals."""
from __future__ import annotations

import fnmatch
import io
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from tools.mcp_pipeline import policy as P
from tools.mcp_pipeline.config import BACKUPS, BUILD, REPO, child_env

TEXT_MAX_CHARS = 60_000
PREVIEW_CHARS = 1_500
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
IMAGE_MAX_PX = 1600
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", "pip_cache", "ytd_cache", "tile_cache",
             "cw_bin", "cw_delta", "dump", "render_npz", "pieces"}
SEARCH_MAX_BYTES = 2 * 1024 * 1024


def _meta(p: Path) -> dict[str, Any]:
    st = p.stat()
    return {"path": str(p), "is_dir": p.is_dir(), "bytes": st.st_size,
            "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))}


def _is_text(p: Path, head: bytes) -> bool:
    return b"\x00" not in head[:4096]


def _npy_meta(p: Path) -> dict[str, Any]:
    import numpy as np

    a = np.load(p, mmap_mode="r")
    out = {"shape": list(a.shape), "dtype": str(a.dtype)}
    if a.size:
        step = max(1, a.size // 200_000)
        s = np.asarray(a.reshape(-1)[::step], dtype=np.float64)
        s = s[np.isfinite(s)]
        if s.size:
            out["sampled_stats"] = {"min": float(s.min()), "max": float(s.max()), "mean": round(float(s.mean()), 4),
                                    "samples": int(s.size)}
    return out


def _npz_meta(p: Path) -> dict[str, Any]:
    import zipfile

    with zipfile.ZipFile(p) as z:
        return {"members": [{"name": i.filename, "bytes": i.file_size} for i in z.infolist()][:200]}


def _preview(p: Path) -> dict[str, Any]:
    """Metadata + a small sampled preview; never the full content."""
    out = _meta(p)
    out["preview_only"] = True
    if p.is_dir():
        kids = sorted(p.iterdir())
        out["entries"] = len(kids)
        out["sample_entries"] = [k.name for k in kids[:25]]
        return out
    suf = p.suffix.lower()
    try:
        if suf == ".npy":
            out.update(_npy_meta(p))
        elif suf == ".npz":
            out.update(_npz_meta(p))
        else:
            with open(p, "rb") as f:
                head = f.read(PREVIEW_CHARS)
            if _is_text(p, head):
                txt = head.decode("utf-8", "replace")
                out["head_sample"] = P.redact(txt)
                if p.stat().st_size > 2 * PREVIEW_CHARS:
                    with open(p, "rb") as f:
                        f.seek(p.stat().st_size // 2)
                        out["middle_sample"] = P.redact(f.read(400).decode("utf-8", "replace"))
            else:
                out["binary"] = True
    except Exception as e:  # preview is best effort
        out["preview_error"] = f"{type(e).__name__}: {e}"
    return out


def image_bytes(p: Path, max_px: int = IMAGE_MAX_PX) -> bytes:
    """PNG bytes, downscaled so the longer side is <= max_px."""
    from PIL import Image

    im = Image.open(p)
    im.load()
    if im.mode not in ("RGB", "RGBA", "L"):
        im = im.convert("RGBA")
    if max(im.size) > max_px:
        r = max_px / max(im.size)
        im = im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def read_file(path: str, offset: int = 1, limit: int = 400, full: bool = False) -> dict[str, Any]:
    """Text: numbered lines [offset, offset + limit), at most 60k chars per call (page with next_offset).
    Raw inputs (pipeline/dl_*, pipeline/work/*.geojson, preview/city-*.json, raw_data, dl_*) and text files > 8 MB
    return metadata + a preview unless full=True, which pages through them like any other text file.
    Images: {'image': bytes}. .npy / .npz: shape, dtype, sampled stats. Pickles are never loaded."""
    p = P.check_read(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    if p.is_dir():
        return {"error": "is a directory; use list_dir", "path": str(p)}
    suf = p.suffix.lower()
    size = p.stat().st_size
    if suf in IMAGE_EXT:
        return {**_meta(p), "image": image_bytes(p)}
    if suf == ".npy":
        return {**_meta(p), **_npy_meta(p)}
    if suf == ".npz":
        return {**_meta(p), **_npz_meta(p)}
    if suf in (".pkl", ".pickle"):
        return {**_meta(p), "note": "pickles are not loaded (arbitrary code); use the QA / grid tools"}
    big = P.is_raw(p) or size > P.BIG_FILE_BYTES
    if big and not full:
        out = _preview(p)
        out["note"] = "raw / large file: preview only. Call again with full=true (and offset / limit) to page it."
        return out
    with open(p, "rb") as f:
        head = f.read(8192)
    if not _is_text(p, head):
        return {**_meta(p), "binary": True}
    offset = max(1, int(offset))
    limit = max(1, min(int(limit), 4000))
    chunk, n_chars, last, total = [], 0, offset - 1, None
    if not big:
        text = p.read_text(encoding="utf-8", errors="replace")
        if P.has_secret(text):
            raise P.PolicyError(f"{p.name} contains a credential / license key value and is never exposed")
        lines = text.splitlines()
        total = len(lines)
        it = enumerate(lines[offset - 1:offset - 1 + limit], start=offset)
    else:                                   # stream: never load a huge file into memory
        def gen():
            with open(p, encoding="utf-8", errors="replace") as f:
                for i, ln in enumerate(f, start=1):
                    if i >= offset + limit:
                        return
                    if i >= offset:
                        yield i, ln.rstrip("\r\n")
        it = gen()
    more = False
    for i, line in it:
        ln = f"{i:6d}\t{line[:4000]}"
        if n_chars + len(ln) > TEXT_MAX_CHARS:
            more = True
            break
        chunk.append(ln)
        n_chars += len(ln) + 1
        last = i
    body = "\n".join(chunk)
    if big and P.has_secret(body):
        raise P.PolicyError(f"{p.name} contains a credential / license key value and is never exposed")
    out = {**_meta(p), "from_line": offset, "to_line": last, "content": P.redact(body)}
    if total is not None:
        out["total_lines"] = total
        if last < total:
            out["next_offset"] = last + 1
    elif more or last == offset + limit - 1:
        out["next_offset"] = last + 1
    return out


def list_dir(path: str = ".", pattern: str = "*", recursive: bool = False, max_entries: int = 400) -> dict[str, Any]:
    p = P.check_read(path)
    if not p.is_dir():
        raise NotADirectoryError(str(p))
    max_entries = max(1, min(int(max_entries), 2000))
    it = p.rglob(pattern) if recursive else p.glob(pattern)
    entries, hidden, truncated = [], 0, False
    for q in it:
        if P.is_denied(q) or any(part in SKIP_DIRS for part in q.relative_to(p).parts[:-1]):
            hidden += 1
            continue
        if len(entries) >= max_entries:
            truncated = True
            break
        try:
            m = _meta(q)
        except OSError:
            continue
        m["path"] = str(q.relative_to(p))
        if P.is_raw(q):
            m["raw_preview_only"] = True
        entries.append(m)
    entries.sort(key=lambda e: (not e["is_dir"], e["path"].lower()))
    return {"dir": str(p), "entries": entries, "truncated": truncated, "hidden_or_skipped": hidden}


def search_files(regex: str, path: str = ".", glob: str = "*", max_results: int = 100, context: int = 0,
                 ignore_case: bool = False) -> dict[str, Any]:
    """Regex search over text files (<= 2 MB each), skipping secrets, raw data, caches and VCS folders."""
    root = P.check_read(path)
    in_raw = P.is_raw(root)                 # searching inside raw data only when the path points there
    rx = re.compile(regex, re.IGNORECASE if ignore_case else 0)
    max_results = max(1, min(int(max_results), 500))
    context = max(0, min(int(context), 5))
    hits, scanned, t0 = [], 0, time.time()
    files = [root] if root.is_file() else None

    def walk():
        for dp, dns, fns in os.walk(root):
            dpp = Path(dp)
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not P.is_denied(dpp / d)
                       and (in_raw or not P.is_raw(dpp / d))]
            for fn in fns:
                if fnmatch.fnmatch(fn, glob):
                    yield dpp / fn

    for f in files or walk():
        if len(hits) >= max_results or time.time() - t0 > 60:
            break
        if P.is_denied(f) or (P.is_raw(f) and not in_raw) or f.suffix.lower() in IMAGE_EXT | {".npy", ".npz", ".pkl", ".pdf"}:
            continue
        try:
            if f.stat().st_size > SEARCH_MAX_BYTES:
                continue
            raw = f.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue
        scanned += 1
        text = raw.decode("utf-8", "replace")
        if P.has_secret(text):
            continue
        lines = text.splitlines()
        for i, ln in enumerate(lines):
            if rx.search(ln):
                h = {"file": str(f), "line": i + 1, "text": P.redact(ln[:400])}
                if context:
                    h["context"] = [P.redact(x[:400]) for x in lines[max(0, i - context):i + context + 1]]
                hits.append(h)
                if len(hits) >= max_results:
                    break
    return {"root": str(root), "hits": hits, "files_scanned": scanned, "truncated": len(hits) >= max_results,
            "seconds": round(time.time() - t0, 2)}


def _backup(p: Path) -> str | None:
    if not p.is_file():
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(p, REPO if str(p).lower().startswith(str(REPO).lower()) else BUILD)
    dst = BACKUPS / time.strftime("%Y%m%d-%H%M%S") / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, dst)
    return str(dst)


def _write_checked(p: Path, text: str) -> None:
    if P.has_secret(text):
        raise P.PolicyError("refusing to write content that contains a credential / license key value")
    if p.suffix.lower() == ".json":
        json.loads(text)
    p.write_text(text, encoding="utf-8", newline="")


def write_file(path: str, content: str, create_dirs: bool = True) -> dict[str, Any]:
    p = P.check_write(path)
    if create_dirs:
        p.parent.mkdir(parents=True, exist_ok=True)
    bak = _backup(p)
    _write_checked(p, content)
    return {"written": str(p), "bytes": p.stat().st_size, "backup_of_previous": bak, **_py_check(p)}


def edit_file(path: str, old_text: str, new_text: str, replace_all: bool = False) -> dict[str, Any]:
    """Exact-text replacement. old_text must occur exactly once unless replace_all."""
    p = P.check_write(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    text = p.read_text(encoding="utf-8")
    if P.has_secret(text):
        raise P.PolicyError(f"{p.name} contains a credential / license key value and is never exposed")
    n = text.count(old_text)
    if not old_text or n == 0:
        raise ValueError("old_text not found (it must match the file exactly, including indentation)")
    if n > 1 and not replace_all:
        raise ValueError(f"old_text occurs {n} times; add surrounding lines to make it unique or set replace_all")
    bak = _backup(p)
    _write_checked(p, text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1))
    return {"edited": str(p), "replacements": n if replace_all else 1, "backup_of_previous": bak, **_py_check(p)}


def _py_check(p: Path) -> dict[str, Any]:
    if p.suffix.lower() != ".py":
        return {}
    return {"syntax": check_python([str(p)])["results"][0]}


def check_python(paths: list[str]) -> dict[str, Any]:
    """Syntax-check Python files (compile only, nothing is executed or written)."""
    res = []
    for s in paths:
        p = P.check_read(s)
        src = p.read_text(encoding="utf-8", errors="replace")
        try:
            compile(src, str(p), "exec")
            res.append({"path": str(p), "ok": True})
        except SyntaxError as e:
            res.append({"path": str(p), "ok": False, "error": f"{e.msg} at line {e.lineno}:{e.offset}",
                        "line": (e.text or "").rstrip()})
    return {"results": res}


def git_diff(path: str = "", stat_only: bool = False, max_chars: int = 40_000) -> dict[str, Any]:
    """Read-only `git diff` of the working tree (optionally one path) so changes can be reviewed. Never commits."""
    args = ["git", "-C", str(REPO), "diff", "--no-color"]
    if stat_only:
        args.append("--stat")
    if path:
        p = P.check_read(path)
        args += ["--", str(p)]
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", env=child_env())
    out = P.redact(r.stdout)
    return {"diff": out[:max_chars], "truncated": len(out) > max_chars, "stderr": r.stderr[-1000:]}

