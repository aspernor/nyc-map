"""Headless multi-agent dispatcher & batch runner for Antigravity orchestration.

Designed to stretch Antigravity's Carbon 5-hour rolling window by offloading ~95%
of coding, GIS processing, and RAGE compilation to separate quota pools in ONE wakeup:
  1. codex    -> node.exe @openai/codex/bin/codex.js (ChatGPT rolling sub + 2,500 student credits)
  2. neon     -> agy.exe --model gemini-4-neon-high (Separate Gemini AI quota — zero Carbon burn)
  3. argon    -> agy.exe --model gemini-4-argon-high (Separate Gemini AI Pro quota — zero Carbon burn)
  4. hydrogen -> agy.exe --model gemini-4-hydrogen-high (Fast repeated tasks — zero Carbon burn)
  5. azure    -> node.exe @openai/codex/bin/codex.js -p azure (Azure for Students $100 cap)
  6. claude   -> @anthropic-ai/claude-code/bin/claude.exe (Claude Pro subscription)

Supports `--batch-file <jobs.json>` to run up to 3 worktree jobs concurrently in ONE
background command so the lead Carbon orchestrator only wakes up ONCE per batch.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import winreg
except ImportError:
    winreg = None  # type: ignore[assignment]

NPM_ROOT = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules"
CLAUDE_EXE = NPM_ROOT / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
CODEX_JS = NPM_ROOT / "@openai" / "codex" / "bin" / "codex.js"
NODE_EXE = Path(shutil.which("node") or r"C:\Program Files\nodejs\node.exe")
AGY_EXE = Path(
    shutil.which("agy")
    or str(Path.home() / ".gemini" / "antigravity-cli" / "agy.exe")
)

BUILD_ROOT = Path(r"D:\nyc-map-build")
LOG_DIR = BUILD_ROOT / "logs"
WORKTREES = {
    "claude": BUILD_ROOT / "worktrees" / "wt-claude",
    "codex": BUILD_ROOT / "worktrees" / "wt-codex",
    "agy": BUILD_ROOT / "worktrees" / "wt-agy",
}

AGY_GEMINI_DEFAULTS = {
    "neon": "gemini-4-neon-high",
    "argon": "gemini-4-argon-high",
    "hydrogen": "gemini-4-hydrogen-high",
    "gemini": "gemini-4-neon-high",
}

RATE_LIMIT_PATTERNS = (
    "usage limit",
    "rate limit",
    "too many requests",
    "http 429",
    "status 429",
    "error 429",
    "429 too many",
    "resource_exhausted",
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


def run_claude(prompt: str, cwd: Path, model: str = "sonnet", timeout: int = 2400) -> dict[str, Any]:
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


def run_codex(prompt: str, cwd: Path, profile: str | None = None, timeout: int = 2400) -> dict[str, Any]:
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


def run_agy_gemini(prompt: str, cwd: Path, model: str = "gemini-4-neon-high", timeout: int = 2400) -> dict[str, Any]:
    """Run non-Carbon Gemini 4 (Neon / Argon / Hydrogen) via agy CLI on separate Gemini quota."""
    if "carbon" in model.lower():
        raise ValueError(f"Refusing to dispatch Carbon model {model!r} as background worker; use Neon/Argon/Hydrogen.")
    env = hydrated_env()
    cmd = [
        str(AGY_EXE),
        "--model",
        model,
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--add-dir",
        str(BUILD_ROOT),
        "--output-format",
        "json",
        "-p",
        prompt,
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return {
        "provider": f"agy-gemini:{model}",
        "returncode": proc.returncode,
        "rate_limited": looks_rate_limited(combined),
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def dispatch(agent_kind: str, worktree_key: str, prompt: str, model: str | None = None) -> dict[str, Any]:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cwd = WORKTREES[worktree_key]
    if not cwd.exists():
        raise FileNotFoundError(f"Worktree does not exist: {cwd}")

    claude_model = model if (agent_kind == "claude" and model) else "sonnet"
    agy_model = (
        model
        if (agent_kind in AGY_GEMINI_DEFAULTS and model)
        else AGY_GEMINI_DEFAULTS.get(agent_kind, "gemini-4-neon-high")
    )

    if agent_kind == "codex":
        order = [
            ("codex", None),
            ("codex", "azure"),
            ("agy_gemini", "gemini-4-neon-high"),
            ("claude", claude_model),
        ]
    elif agent_kind in AGY_GEMINI_DEFAULTS:
        order = [
            ("agy_gemini", agy_model),
            ("agy_gemini", "gemini-4-hydrogen-high"),
            ("codex", None),
            ("codex", "azure"),
        ]
    elif agent_kind == "azure":
        order = [
            ("codex", "azure"),
            ("codex", None),
            ("agy_gemini", "gemini-4-neon-high"),
        ]
    else:  # claude
        order = [
            ("claude", claude_model),
            ("codex", None),
            ("agy_gemini", "gemini-4-argon-high"),
            ("codex", "azure"),
        ]

    attempts = []
    for prov, arg in order:
        if prov == "claude":
            res = run_claude(prompt, cwd, str(arg))
        elif prov == "agy_gemini":
            res = run_agy_gemini(prompt, cwd, str(arg))
        else:
            res = run_codex(prompt, cwd, arg)
        attempts.append(res)
        if res["returncode"] == 0 and not res["rate_limited"]:
            break
        if not res["rate_limited"]:
            break

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = LOG_DIR / f"dispatch_{stamp}_{worktree_key}.json"
    payload = {"timestamp": stamp, "worktree": str(cwd), "prompt": prompt, "attempts": attempts}
    log_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {
        "worktree": worktree_key,
        "log": str(log_path),
        "final": attempts[-1],
        "attempt_count": len(attempts),
    }


def run_batch(batch_file: Path) -> int:
    """Run multiple worktree jobs concurrently and return a single aggregated summary."""
    spec = json.loads(batch_file.read_text(encoding="utf-8"))
    jobs = spec["jobs"] if isinstance(spec, dict) else spec
    results: list[dict[str, Any]] = []

    def _exec_one(job: dict[str, Any]) -> dict[str, Any]:
        prompt_text = (
            job["prompt"]
            if "prompt" in job and job["prompt"] is not None
            else Path(job["prompt_file"]).read_text(encoding="utf-8")
        )
        return dispatch(
            job["agent"],
            job["worktree"],
            prompt_text,
            job.get("model"),
        )

    max_workers = min(3, max(1, len(jobs)))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(_exec_one, job): job for job in jobs}
        for fut in as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r["worktree"])
    summary = [
        {
            "worktree": r["worktree"],
            "provider": r["final"]["provider"],
            "rc": r["final"]["returncode"],
            "log": r["log"],
        }
        for r in results
    ]
    print(json.dumps({"batch_summary": summary}, indent=2))
    any_fail = any(r["final"]["returncode"] != 0 for r in results)
    for r in results:
        if r["final"]["returncode"] != 0 and r["final"]["stderr"]:
            print(f"=== {r['worktree']} STDERR ===\n{r['final']['stderr'][-1200:]}", file=sys.stderr)
    return 1 if any_fail else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Dispatch headless agent job(s) with automatic quota failover.")
    ap.add_argument("--batch-file", type=Path, help="JSON file of parallel jobs (single wakeup mode)")
    ap.add_argument(
        "--agent",
        choices=["claude", "codex", "azure", "neon", "argon", "hydrogen", "gemini"],
    )
    ap.add_argument("--worktree", choices=list(WORKTREES))
    ap.add_argument("--model", default=None, help="Model override (e.g. sonnet, gemini-4-neon-xhigh)")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--prompt", help="Inline prompt string")
    grp.add_argument("--prompt-file", type=Path, help="Path to UTF-8 prompt markdown/text file")
    args = ap.parse_args()

    if args.batch_file is not None:
        return run_batch(args.batch_file)

    if not args.agent or not args.worktree or (args.prompt is None and args.prompt_file is None):
        ap.error("Provide either --batch-file OR (--agent, --worktree, and --prompt/--prompt-file).")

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
