"""GTA V Enhanced game files (read-only). The install is a read root for the file tools; the archives (.rpf) are
encrypted binaries, so their CONTENTS are reached through propdump.exe (CodeWalker.Core):
  - game_archetypes: search the archetype index (every model in the game: name, hash, bounding box, .ytyp source),
  - game_index_refresh: rebuild that index from the game (propdump --list, ~2-4 min, background job),
  - game_export_models: export named models as OBJ + DDS textures into a job folder on D: (background job).
Nothing is ever written inside the game folder."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from tools.mcp_pipeline import jobs as J
from tools.mcp_pipeline.config import GAME, GAME_INDEX, GAME_INDEX_FALLBACK, PROPDUMP

_INDEX: dict[str, Any] = {"path": None, "mtime": None, "rows": None}
NAME_RE = re.compile(r"^[A-Za-z0-9_\-.]{1,80}$")


def _need_game() -> Path:
    if not GAME.is_dir():
        raise FileNotFoundError(f"GTA V Enhanced folder not found: {GAME} (set MAP_MCP_GTA_DIR)")
    if not PROPDUMP.is_file():
        raise FileNotFoundError(f"propdump.exe not found: {PROPDUMP}")
    return GAME


def info() -> dict[str, Any]:
    """Where the game is, its top-level archives, and the index state."""
    out: dict[str, Any] = {"game_dir": str(GAME), "exists": GAME.is_dir(), "writable": False,
                           "propdump": str(PROPDUMP), "propdump_ok": PROPDUMP.is_file()}
    if GAME.is_dir():
        rpfs = []
        for p in sorted(GAME.glob("*.rpf")):
            rpfs.append({"name": p.name, "mb": round(p.stat().st_size / 2**20, 1)})
        out["top_level_rpfs"] = rpfs
        out["subdirs"] = sorted(p.name for p in GAME.iterdir() if p.is_dir())
    idx = _index_path()
    out["index"] = {"path": str(idx) if idx else None,
                    "rows": len(_rows()) if idx else 0}
    return out


def _index_path() -> Path | None:
    for p in (GAME_INDEX, GAME_INDEX_FALLBACK):
        if p.is_file():
            return p
    return None


def _rows() -> list[dict[str, Any]]:
    p = _index_path()
    if p is None:
        raise FileNotFoundError("no archetype index yet: run game_index_refresh")
    mt = p.stat().st_mtime
    if _INDEX["rows"] is None or _INDEX["path"] != p or _INDEX["mtime"] != mt:
        _INDEX.update(path=p, mtime=mt, rows=json.loads(p.read_text(encoding="utf-8")))
    return _INDEX["rows"]


def archetypes(query: str = "", ytyp: str = "", min_size: float = 0.0, max_size: float = 0.0,
               limit: int = 100) -> dict[str, Any]:
    """Regex search (case-insensitive) on archetype names, optional regex on the .ytyp path, size filter on the
    largest bounding-box extent in metres."""
    rows = _rows()
    rq = re.compile(query, re.IGNORECASE) if query else None
    ry = re.compile(ytyp, re.IGNORECASE) if ytyp else None
    limit = max(1, min(int(limit), 1000))
    hits, total = [], 0
    for r in rows:
        nm = r.get("name") or ""
        if rq and not rq.search(nm):
            continue
        if ry and not ry.search(r.get("ytyp") or ""):
            continue
        lo, hi = r.get("bb_min") or [0, 0, 0], r.get("bb_max") or [0, 0, 0]
        size = [round(float(b) - float(a), 2) for a, b in zip(lo, hi)]
        ext = max(size) if size else 0.0
        if (min_size and ext < min_size) or (max_size and ext > max_size):
            continue
        total += 1
        if len(hits) < limit:
            hits.append({"name": nm or None, "hash": r.get("hash"), "size_m": size, "ytyp": r.get("ytyp")})
    return {"index": str(_INDEX["path"]), "index_rows": len(rows), "matches": total, "shown": len(hits),
            "archetypes": hits}


def index_refresh(wait_seconds: float = 0) -> dict[str, Any]:
    """propdump --list over the whole game into a job folder; the job then installs it as the index."""
    _need_game()
    GAME_INDEX.parent.mkdir(parents=True, exist_ok=True)
    driver = Path(__file__).resolve().parent / "drivers" / "game_index.py"
    from tools.mcp_pipeline.config import PY
    cmd = [str(PY), "-B", str(driver), str(PROPDUMP), str(GAME), J.JOB_OUT, str(GAME_INDEX)]
    st = J.start("game_index", cmd, label="propdump --list", exclusive="game")
    return _finish(st, wait_seconds)


def export_models(names: list[str], wait_seconds: float = 0) -> dict[str, Any]:
    """Export 1-60 named models (high LOD) as OBJ + DDS into the job's out folder (manifest.json lists results)."""
    _need_game()
    names = [n.strip().lower() for n in names or [] if n and n.strip()]
    if not names or len(names) > 60:
        raise ValueError("give 1-60 archetype names (find them with game_archetypes)")
    bad = [n for n in names if not NAME_RE.match(n)]
    if bad:
        raise ValueError(f"not archetype names: {bad}")
    cmd = [str(PROPDUMP), str(GAME), J.JOB_OUT, *names]
    st = J.start("game_export", cmd, label=", ".join(names[:5]) + (" ..." if len(names) > 5 else ""),
                 exclusive="game")
    return _finish(st, wait_seconds)


def _finish(st: dict[str, Any], wait_seconds: float) -> dict[str, Any]:
    if wait_seconds:
        st = J.wait(st["id"], wait_seconds)
    if st["status"] != "running":
        st["log_tail"] = J.tail(st["id"], 30)["tail"]
    return st

