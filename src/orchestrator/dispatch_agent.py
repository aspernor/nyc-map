"""Headless multi-agent dispatcher for Antigravity orchestration.

Routes isolated worktree tasks to:
  1. claude   -> Claude Code CLI (Claude Pro subscription)
  2. codex    -> OpenAI Codex CLI (ChatGPT $100 student credits)
  3. azure    -> OpenAI Codex CLI (--profile azure -> Azure for Students gpt-5-mini)

Automatically logs runs to D:\\nyc-map-build\\logs and fails over across providers
if a 5-hour session cap or rate limit is detected.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
try:
    import winreg
except ImportError:
    winreg = None  # type: ignore[assignment]


def hydrated_env(*, strip_keys: tuple[str, ...] = ()) -> dict[str, str]:
    """Merge current process env with Windows HKCU\\Environment so fresh User keys are always visible."""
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

NPM_BIN = Path(os.environ.get("APPDATA", "")) / "npm"
CLAUDE_CMD = NPM_BIN / "claude.cmd"
CODEX_CMD = NPM_BIN / "codex.cmd"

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
    "429",
    "quota exceeded",
    "5-hour",
)


def looks_rate_limited(text: str) -> bool:
    low = text.lower()
    return any(p in low for p in RATE_LIMIT_PATTERNS)


def run_claude(prompt: str, cwd: Path, model: str = "sonnet", timeout: int = 1800) -> dict:
    env = hydrated_env(strip_keys=("ANTHROPIC_API_KEY",))
    cmd = [
        str(CLAUDE_CMD),
        "-p",
        prompt,
        "--model",
        model,
        "--allowedTools",
        "Read,Edit,Write,Grep,Glob,Bash",
        "--output-format",
        "json",
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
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


def run_codex(prompt: str, cwd: Path, profile: str | None = None, timeout: int = 1800) -> dict:
    env = hydrated_env()
    cmd = [str(CODEX_CMD), "exec", "--skip-git-repo-check", "-s", "workspace-write", "--ephemeral"]
    if profile:
        cmd += ["-p", profile]
    cmd.append(prompt)
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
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
    ap.add_argument("--prompt", required=True)
    args = ap.parse_args()

    out = dispatch(args.agent, args.worktree, args.prompt, args.model)
    print(json.dumps({"log": out["log"], "provider": out["final"]["provider"], "rc": out["final"]["returncode"]}))
    if out["final"]["stdout"]:
        print(out["final"]["stdout"])
    if out["final"]["returncode"] != 0 and out["final"]["stderr"]:
        print(out["final"]["stderr"], file=sys.stderr)
    return out["final"]["returncode"]


if __name__ == "__main__":
    raise SystemExit(main())
