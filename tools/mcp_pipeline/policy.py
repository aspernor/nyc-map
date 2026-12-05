"""Path policy for map-mcp: both roots (repo + D:\nyc-map-build) are fully readable and writable, the GTA V
Enhanced install is readable only (never writable); raw data is previewed first (paged on request); license keys, API keys, credentials and .git internals are never exposed.
Every file tool resolves its path through here."""
from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

from tools.mcp_pipeline.config import BUILD, GAME, REPO


class PolicyError(PermissionError):
    pass


READ_ROOTS = (REPO, BUILD, GAME)  # GAME = the GTA V Enhanced install, read-only (never in WRITE_ROOTS)
WRITE_ROOTS = (REPO, BUILD)        # the user's decision (2026-12-04): full read + write on both roots

# Never readable or writable, matched case-insensitively against the file name.
DENY_NAMES = (
    "server.cfg", "server*.cfg", "server*.cfg.*", "*.cfg.bak", ".env", ".env.*", "*.env", "*.pem", "*.key", "*.pfx",
    "*.p12", "*.kdbx", "id_rsa*", "id_ed25519*", "id_ecdsa*", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "*secret*", "*credential*", "*licen?e*key*", "*licensekey*", "*api_key*", "*apikey*", "*token*.json",
    "settings.local.json", "google_accounts.json", "oauth*.json",
)
# Never readable or writable, matched against any directory component.
DENY_DIRS = {".git", ".ssh", ".gnupg", ".aws", ".azure", ".gemini", ".claude"}

# An actual secret VALUE (not just the setting's name): a file holding one is refused even if its name passed.
SECRET_RE = re.compile(
    r"((sv_licen[cs]eKey|steam_webApiKey)\s+[\"']?(?!changeme|none\b|\{|\$|<|%)[A-Za-z0-9_\-]{16,}|"
    r"cfxk_[A-Za-z0-9_]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9_\-]{20,}|"
    r"ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|xox[baprs]-[A-Za-z0-9\-]{10,})", re.IGNORECASE)
# A quoted literal assigned to a key-like name: redacted in output, not refused.
ASSIGN_RE = re.compile(r"((api[_-]?key|secret|password|passwd|token|licen[cs]e_?key)\w*[\"']?\s*[=:]\s*)"
                       r"([\"'])[A-Za-z0-9_\-/+=.]{16,}\3", re.IGNORECASE)

# Large raw inputs: metadata + a small sampled preview only (CLAUDE.md).
RAW_RULES = (
    (REPO / "pipeline", "dl_*", True),             # pipeline/dl_*/** (any depth)
    (REPO / "pipeline" / "work", "*.geojson", False),
    (REPO / "preview", "city-*.json", False),
    (BUILD / "raw_data", "*", True),
    (BUILD, "dl_*", True),
)
BIG_FILE_BYTES = 8 * 1024 * 1024                 # any other file larger than this is also preview-only


def _norm(p: Path) -> str:
    return os.path.normcase(str(p))


def _under(p: Path, root: Path) -> bool:
    a, b = _norm(p), _norm(root)
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def resolve(path: str | os.PathLike) -> Path:
    """Absolute, symlink-resolved path. Relative paths are taken from the repo root."""
    p = Path(path)
    if not p.is_absolute():
        p = REPO / p
    return Path(os.path.realpath(p))


def is_denied(p: Path) -> bool:
    name = p.name.lower()
    if any(fnmatch.fnmatch(name, pat) for pat in DENY_NAMES):
        return True
    return any(part.lower() in DENY_DIRS for part in p.parts)


def is_raw(p: Path) -> bool:
    for root, pat, deep in RAW_RULES:
        if not _under(p, root):
            continue
        rel = Path(os.path.relpath(p, root)).parts
        if not rel or rel == (".",):
            continue
        if deep:
            if fnmatch.fnmatch(rel[0].lower(), pat.lower()):
                return True
        elif len(rel) == 1 and fnmatch.fnmatch(rel[0].lower(), pat.lower()):
            return True
    return False


def check_read(path: str | os.PathLike) -> Path:
    p = resolve(path)
    if not any(_under(p, r) for r in READ_ROOTS):
        raise PolicyError(f"outside the readable roots ({', '.join(map(str, READ_ROOTS))}): {p}")
    if is_denied(p):
        raise PolicyError(f"denied: {p.name} may hold secrets / license keys and is never exposed")
    return p


def check_write(path: str | os.PathLike) -> Path:
    p = resolve(path)
    if is_denied(p):
        raise PolicyError(f"denied: {p.name} may hold secrets / license keys and is never exposed")
    if not any(_under(p, r) for r in WRITE_ROOTS):
        raise PolicyError("writes are allowed only under: " + ", ".join(str(r) for r in WRITE_ROOTS) + f" (got {p})")
    return p


def has_secret(text: str) -> bool:
    return SECRET_RE.search(text) is not None


def redact(text: str) -> str:
    return ASSIGN_RE.sub(r"\1\3<redacted>\3", SECRET_RE.sub("<redacted>", text))
