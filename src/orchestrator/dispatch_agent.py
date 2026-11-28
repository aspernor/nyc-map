"""Headless multi-agent dispatcher for Antigravity orchestration.

Calls the native executables directly (bypassing Windows .cmd %* newline truncation)
and feeds full multi-line task specs cleanly via stdin:
  1. claude -> node_modules/@anthropic-ai/claude-code/bin/claude.exe (Claude Pro)
  2. codex  -> node.exe node_modules/@openai/codex/bin/codex.js (ChatGPT $100 credits)
  3. azure  -> node.exe node_modules/@openai/codex/bin/codex.js -p azure (Azure for Students)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import winreg
except ImportError:
    winreg = None  # type: ignore[assignment]

NPM_ROOT = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules"
CLAUDE_EXE = NPM_ROOT / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
CODEX_JS = NPM_ROOT / "@openai" / "codex" / "bin" / "codex.js"
NODE_EXE = Path(shutil.which("node") or r"C:\Program Files\nodejs\node.exe")

BUILD_ROOT = Path(r"D:\nyc-map-build")
LOG_DIR = BUILD_ROOT / "logs"
WORKTREES = {
    "claude": BUILD_ROOT / "worktrees" / "wt-claude",
    "codex": BUILD_ROOT / "worktrees" / "wt-codex",
    "agy": BUILD_ROOT / "worktrees" / "wt-agy",
}

RATE_LIMIT_PATTERNS = (
    "usage limit",
    "rate limit",
    "too many requests",
    "http 429",
    "status 429",
    "error 429",
    "429 too many",
    "quota exceeded",
    "5-hour",
)


def hydrated_env(*, strip_keys: tuple[str, ...] = ()) -> dict[str, str]:
    """Merge current process env with Windows HKCU\\Environment case-insensitively."""
    env = dict(os.environ)
    existing_upper = {k.upper() for k in env}
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                idx = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(key, idx)
                        if name.upper() not in existing_upper and isinstance(val, str):
                            env[name] = val
                            existing_upper.add(name.upper())
                        idx += 1
                    except OSError:
                        break
        except OSError:
            pass
    for k in strip_keys:
        for existing in [ek for ek in env if ek.upper() == k.upper()]:
            env.pop(existing, None)
    return env


def looks_rate_limited(text: str) -> bool:
    low = text.lower()
    return any(p in low for p in RATE_LIMIT_PATTERNS)


def run_claude(prompt: str, cwd: Path, model: str = "sonnet", timeout: int = 2400) -> dict:
    env = hydrated_env(strip_keys=("ANTHROPIC_API_KEY",))
    cmd = [
        str(CLAUDE_EXE),
        "-p",
        "--model",
        model,
        "--dangerously-skip-permissions",
        "--add-dir",
        str(BUILD_ROOT),
        "--output-format",
        "json",
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        input=prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return {
        "provider": f"claude:{model}",
        "returncode": proc.returncode,
        "rate_limited": looks_rate_limited(combined),
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def run_codex(prompt: str, cwd: Path, profile: str | None = None, timeout: int = 2400) -> dict:
    env = hydrated_env()
    cmd = [
        str(NODE_EXE),
        str(CODEX_JS),
        "exec",
        "-C",
        str(cwd),
        "--skip-git-repo-check",
        "--dangerously-bypass-approvals-and-sandbox",
        "--ephemeral",
    ]
    if profile:
        cmd += ["-p", profile]
    cmd.append("-")
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        input=prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return {
        "provider": f"codex:{profile or 'chatgpt'}",
        "returncode": proc.returncode,
        "rate_limited": looks_rate_limited(combined),
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def dispatch(agent_kind: str, worktree_key: str, prompt: str, model: str = "sonnet") -> dict:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cwd = WORKTREES[worktree_key]
    if not cwd.exists():
        raise FileNotFoundError(f"Worktree does not exist: {cwd}")

    order = (
        [("claude", model), ("codex", None), ("codex", "azure")]
        if agent_kind == "claude"
        else [("codex", "azure"), ("codex", None)]
        if agent_kind == "azure"
        else [("codex", None), ("codex", "azure"), ("claude", model)]
    )

    attempts = []
    for prov, arg in order:
        res = run_claude(prompt, cwd, arg) if prov == "claude" else run_codex(prompt, cwd, arg)
        attempts.append(res)
        if res["returncode"] == 0 and not res["rate_limited"]:
            break
        if not res["rate_limited"]:
            break

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = LOG_DIR / f"dispatch_{stamp}_{worktree_key}.json"
    payload = {"timestamp": stamp, "worktree": str(cwd), "prompt": prompt, "attempts": attempts}
    log_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"log": str(log_path), "final": attempts[-1], "attempt_count": len(attempts)}


def main() -> int:
    ap = argparse.ArgumentParser(description="Dispatch headless agent job with automatic quota failover.")
    ap.add_argument("--agent", choices=["claude", "codex", "azure"], required=True)
    ap.add_argument("--worktree", choices=list(WORKTREES), required=True)
    ap.add_argument("--model", default="sonnet", help="Claude model alias when --agent=claude")
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument("--prompt", help="Inline prompt string")
    grp.add_argument("--prompt-file", type=Path, help="Path to UTF-8 prompt markdown/text file")
    args = ap.parse_args()

    prompt_text = args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8")
    out = dispatch(args.agent, args.worktree, prompt_text, args.model)
    print(json.dumps({"log": out["log"], "provider": out["final"]["provider"], "rc": out["final"]["returncode"]}))
    if out["final"]["stdout"]:
        print(out["final"]["stdout"])
    if out["final"]["returncode"] != 0 and out["final"]["stderr"]:
        print(out["final"]["stderr"], file=sys.stderr)
    return out["final"]["returncode"]


if __name__ == "__main__":
    raise SystemExit(main())
