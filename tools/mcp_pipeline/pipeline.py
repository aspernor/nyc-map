"""Pipeline, CodeWalker, Blender and pytest launchers. Everything long runs as a background job (jobs.py) with the
build venv's python -B, TEMP/TMP on D:, at most 2 at once."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from tools.mcp_pipeline import jobs as J
from tools.mcp_pipeline import policy as P
from tools.mcp_pipeline.config import (BPY_SCRIPTS, BUILD, BUILD_SCRIPT, CW_COMPILE, CW_PREVIEW, CW_REPORT,
                                       KNOWN_FAILURE, PHASE1_OUT, PY, REPO, REPORT_SCRIPT)

DRIVERS = Path(__file__).resolve().parent / "drivers"
STAGES = ("master", "mesh", "compile", "qa")


def _guard_phase1(force: bool) -> None:
    other = J.phase1_build_running_elsewhere()
    if other and not force:
        raise J.JobError("a Phase 1 terrain build is already running on this machine (another agent?): "
                         + "; ".join(f"pid {p['pid']}" for p in other)
                         + ". Wait for it (external_processes) or pass force=true if you are sure it is yours.")


def _finish(st: dict[str, Any], wait_seconds: float) -> dict[str, Any]:
    if wait_seconds:
        st = J.wait(st["id"], wait_seconds)
    if st["status"] != "running":
        st["log_tail"] = J.tail(st["id"], 40)["tail"]
    return st


# ================================================================================================ phase 1
def phase1_build(stages: str = "master,mesh,compile,qa", resume_compose: bool = False, eps: float | None = None,
                 force: bool = False, wait_seconds: float = 0) -> dict[str, Any]:
    st = [s.strip() for s in stages.split(",") if s.strip()]
    bad = [s for s in st if s not in STAGES]
    if bad or not st:
        raise ValueError(f"stages must be a comma list of {STAGES}; got {stages!r}")
    _guard_phase1(force)
    if "master" in st:
        from tools.mcp_pipeline import qa as QA
        QA.clear_master_cache()
    cmd = [str(PY), "-B", str(BUILD_SCRIPT), "--stages", ",".join(st)]
    if resume_compose:
        cmd.append("--resume-compose")
    if eps is not None:
        cmd += ["--eps", str(float(eps))]
    job = J.start("phase1_build", cmd, label=f"stages={','.join(st)} resume_compose={resume_compose}",
                  exclusive="phase1")
    return _finish(job, wait_seconds)


def phase1_atlas(force: bool = False, wait_seconds: float = 0) -> dict[str, Any]:
    _guard_phase1(force)
    job = J.start("phase1_atlas", [str(PY), "-B", str(DRIVERS / "atlas.py")], label="build_atlas()",
                  exclusive="phase1", out_dir=PHASE1_OUT / "qa")
    return _finish(job, wait_seconds)


def phase1_report(wait_seconds: float = 60) -> dict[str, Any]:
    job = J.start("phase1_report", [str(PY), "-B", str(REPORT_SCRIPT)], label="PHASE1_REPORT.md")
    return _finish(job, wait_seconds)


# ================================================================================================ pytest
NODE_RE = re.compile(r"^tests[/\\][A-Za-z0-9_./\\-]+\.py(::[A-Za-z0-9_\[\]\-.,:]+)*$")


def run_pytest(target: str = "", keyword: str = "", deselect_known_failure: bool = True, max_fail: int = 0,
               wait_seconds: float = 0) -> dict[str, Any]:
    """Whole suite (target empty), a file or a node id under tests/."""
    cmd = [str(PY), "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "console_output_style=classic"]
    if target:
        if not NODE_RE.match(target.strip()):
            raise ValueError("target must be a tests/ file or node id, e.g. tests/test_phase1_terrain.py::test_x")
        cmd.append(target.strip())
    if keyword:
        cmd += ["-k", keyword]
    if deselect_known_failure:
        cmd += ["--deselect", KNOWN_FAILURE]
    if max_fail:
        cmd.append(f"--maxfail={int(max_fail)}")
    job = J.start("pytest", cmd, label=target or "full suite")
    return _finish(job, wait_seconds)


# ================================================================================================ CodeWalker
def _under(p: Path, root: Path) -> bool:
    return str(p).lower().startswith(str(root).lower().rstrip("\\") + "\\") or str(p).lower() == str(root).lower()


def _cw_out(out_dir: str) -> Path:
    p = P.check_write(out_dir)
    if not _under(p, BUILD):
        raise P.PolicyError(f"CodeWalker output is binary: keep it under {BUILD} (AGENTS.md: no large output on C:)")
    return p


def cw_compile(xml_dir: str, out_dir: str, gen9: bool = False, wait_seconds: float = 0) -> dict[str, Any]:
    """cw_compile.exe compile <xml_dir> <out_dir> <report.json> [--gen9]: CodeWalker XML -> RAGE binaries, the same
    CLI stage_compile uses. Output (and report) under D:\\nyc-map-build."""
    src = P.check_read(xml_dir)
    if not src.is_dir() or not _under(src, BUILD):
        raise ValueError(f"xml_dir must be a folder under {BUILD}")
    out = _cw_out(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rp = out / "cw_compile_report.json"
    cmd = [str(CW_COMPILE), "compile", str(src), str(out), str(rp)] + (["--gen9"] if gen9 else [])
    job = J.start("cw_compile", cmd, label=f"{src.name} -> {out}", out_dir=out, extra={"report": str(rp)})
    return _finish(job, wait_seconds)


def cw_dump(binaries: list[str], out_dir: str, gen9: bool = False, wait_seconds: float = 0) -> dict[str, Any]:
    """cw_compile.exe dump <ydr/ybn...> <out_dir>: reload compiled binaries through CodeWalker and write their meshes
    (read them back with cw_dump_summary)."""
    if not binaries or len(binaries) > 40:
        raise ValueError("give 1-40 binaries")
    files = [str(P.check_read(b)) for b in binaries]
    out = _cw_out(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cmd = [str(CW_COMPILE), "dump", *files, str(out)] + (["--gen9"] if gen9 else [])
    job = J.start("cw_dump", cmd, label=f"{len(files)} binaries", out_dir=out)
    return _finish(job, wait_seconds)


def cw_dump_summary(path: str) -> dict[str, Any]:
    """Parts / vertex / triangle counts and bounds of a CodeWalker dump .bin (phase1 QA's read_dump format)."""
    import numpy as np

    from src.gis import phase1_terrain_qa as Q

    p = P.check_read(path)
    kind, parts = Q.read_dump(p)
    out = {"path": str(p), "kind": kind, "parts": []}
    for k, pt in enumerate(parts[:200]):
        V = pt.get("V")
        T = pt.get("T")
        d = {"i": k, "tag": int(pt.get("tag", -1)) if np.ndim(pt.get("tag", -1)) == 0 else None,
             "vertices": int(len(V)) if V is not None else 0, "triangles": int(len(T)) if T is not None else 0}
        if V is not None and len(V):
            d["min"] = np.round(V.min(0), 3).tolist()
            d["max"] = np.round(V.max(0), 3).tolist()
            d["nan"] = int((~np.isfinite(V)).any(1).sum())
        out["parts"].append(d)
    out["total_vertices"] = sum(d["vertices"] for d in out["parts"])
    out["total_triangles"] = sum(d["triangles"] for d in out["parts"])
    return out


def cw_phase1_report() -> dict[str, Any]:
    """The build's CodeWalker compile report, without the per-tile list."""
    if not CW_REPORT.is_file():
        raise FileNotFoundError(str(CW_REPORT))
    rep = json.loads(CW_REPORT.read_text(encoding="utf-8"))
    per = rep.pop("per_tile", [])
    rep["per_tile_count"] = len(per)
    worst = sorted(per, key=lambda t: -t.get("max_geometry_verts", 0))[:5]
    rep["largest_tiles"] = [{k: t.get(k) for k in ("name", "triangles", "max_geometry_verts", "collision_tris")}
                            for t in worst]
    return rep


def cw_preview(slot: str = "bx_rpt", shots: str = "all", cam: list[float] | None = None,
               look: list[float] | None = None, fov: float = 55.0, name: str = "custom", check: bool = False,
               stop: bool = False, hour: float = 13.0, weather: str = "EXTRASUNNY", width: int = 1600,
               height: int = 900, wait_seconds: float = 0) -> dict[str, Any]:
    """qa_shots/cw_preview.py: headless CodeWalker (cwshot.exe) renders of a slot build. check=True runs the
    verification gate (renders + diff vs the accepted baseline into qa_shots/codewalker). --accept is deliberately
    not exposed: accepting a baseline needs a person (or Claude, per skills/map-change-verify) to inspect every shot."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", slot) or shots not in ("all", "p4", "p5", "none"):
        raise ValueError("bad slot / shots")
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", name) or not re.fullmatch(r"[A-Z_]+", weather):
        raise ValueError("bad name / weather")
    cmd = [str(PY), "-B", str(CW_PREVIEW)]
    if stop:
        cmd.append("--stop")
        return _finish(J.start("cw_preview", cmd, label="stop cwshot"), wait_seconds or 30)
    cmd += ["--slot", slot, "--shots", shots, "--fov", str(float(fov)), "--name", name, "--hour", str(float(hour)),
            "--weather", weather, "--width", str(int(width)), "--height", str(int(height))]
    if cam:
        if not look or len(cam) != 3 or len(look) != 3:
            raise ValueError("cam and look must both be [x, y, z]")
        cmd += ["--cam", ",".join(str(float(v)) for v in cam), "--look", ",".join(str(float(v)) for v in look)]
    if check:
        cmd.append("--check")          # gate: renders + diffs in qa_shots/codewalker next to the accepted baseline
        out = REPO / "qa_shots" / "codewalker"
    else:
        cmd += ["--out", J.JOB_OUT]    # render-only runs never touch the accepted-baseline tree
        out = None
    job = J.start("cw_preview", cmd, label=f"{slot} shots={shots} check={check}", out_dir=out)
    return _finish(job, wait_seconds)


# ================================================================================================ Blender
def blender_exe() -> Path:
    try:
        from src.gis.phase1_terrain_atlas import BLENDER
        if Path(BLENDER).is_file():
            return Path(BLENDER)
    except Exception:  # noqa: BLE001
        pass
    found = sorted(Path(r"C:\Program Files\Blender Foundation").glob("Blender*/blender.exe"))
    if not found:
        raise FileNotFoundError("Blender not found under C:\\Program Files\\Blender Foundation")
    return found[-1]


def blender_phase1_shots(ids: list[str] | None = None, custom: list[dict[str, Any]] | None = None,
                         wait_seconds: float = 0) -> dict[str, Any]:
    """Headless Blender Workbench renders of the COMPILED Phase 1 sectors, exactly as the atlas does them, for chosen
    probe / anomaly / overview ids (PROBE_001, ANOM_0007, OVERVIEW_manhattan) and/or custom cameras
    {name, cam: [x, y, z], look: [x, y, z], lens?: 35}. Red = compiler failure, amber = real geology."""
    ids = [i for i in (ids or []) if re.fullmatch(r"[A-Za-z0-9_]+", i)]
    custom = custom or []
    if not ids and not custom:
        raise ValueError("give ids and/or custom cameras")
    if len(ids) + len(custom) > 24:
        raise ValueError("at most 24 shots per job")
    for c in custom:
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", str(c.get("name", ""))) or len(c.get("cam", [])) != 3 \
                or len(c.get("look", [])) != 3:
            raise ValueError("custom camera needs name, cam [x, y, z], look [x, y, z]")
    spec = {"ids": ids, "custom": custom, "blender": str(blender_exe())}
    job = J.start("blender_shots", [str(PY), "-B", str(DRIVERS / "phase1_shots.py"), J.JOB_OUT], label=", ".join(
        ids + [c["name"] for c in custom])[:200], extra={"spec": spec})
    return _finish(job, wait_seconds)


def blender_run_script(script_path: str, args: list[str] | None = None, wait_seconds: float = 0) -> dict[str, Any]:
    """Run a bpy script headless: blender --background --factory-startup --python <script> -- --out <job out> args.
    The script may be any .py under either root; it should save its PNGs into the folder given after --out. Read
    them back with job_images."""
    p = P.check_read(script_path)
    if p.suffix.lower() != ".py" or not p.is_file():
        raise P.PolicyError(f"script must be an existing .py file (e.g. under {BPY_SCRIPTS})")
    args = [str(a) for a in (args or [])]
    if any(len(a) > 300 for a in args) or len(args) > 40:
        raise ValueError("too many / too long args")
    cmd = [str(blender_exe()), "--background", "--factory-startup", "--python", str(p), "--", "--out", J.JOB_OUT,
           *args]
    job = J.start("blender_script", cmd, label=p.name)
    return _finish(job, wait_seconds)
