r"""map-mcp: MCP server (stdio) for the Phase 1 terrain iterate-to-zero loop.

    D:\nyc-map-build\.venv\Scripts\python.exe -B C:\Users\Joshua\nyc-map\tools\mcp_pipeline\server.py

See tools/mcp_pipeline/README.md for the Gemini CLI / Antigravity configuration.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
os.environ["TEMP"] = os.environ["TMP"] = r"D:\nyc-map-build\tmp"
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

import functools  # noqa: E402

try:                                        # mcp >= 2: FastMCP was renamed MCPServer
    from mcp.server.mcpserver import Image
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
    _V2 = True
except ImportError:                         # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore
    from mcp.server.fastmcp import Image  # type: ignore
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore
    _V2 = False

from tools.mcp_pipeline import files as FL  # noqa: E402
from tools.mcp_pipeline import game as G  # noqa: E402
from tools.mcp_pipeline import jobs as J  # noqa: E402
from tools.mcp_pipeline import pipeline as PL  # noqa: E402
from tools.mcp_pipeline import qa as QA  # noqa: E402
from tools.mcp_pipeline import rules as R  # noqa: E402
from tools.mcp_pipeline import shell as SH  # noqa: E402
from tools.mcp_pipeline.config import ensure_dirs  # noqa: E402

ensure_dirs()
mcp = _Server("map-mcp", instructions=R.INSTRUCTIONS)


def tool(fn):
    """Register as an unstructured tool: dicts are returned as JSON text, Image objects as image content. Expected
    failures (policy denials, bad arguments, missing files, job limits) reach the model with their reason."""
    @functools.wraps(fn)
    def wrapped(*a, **k):
        try:
            return _compact(fn(*a, **k))
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"{type(e).__name__}: {e}") from e

    kw = {"structured_output": False} if _V2 else {}
    return mcp.tool(**kw)(wrapped)


def _json(obj: Any) -> str:
    """Compact JSON: tool output lands in the client model's context, and the SDK's default indent=2 roughly
    triples the size of numeric grids (a long Gemini chat stalled after ~4 MB of tool output)."""
    return json.dumps(obj, separators=(",", ":"), default=str, ensure_ascii=False)


def _compact(r: Any) -> Any:
    if isinstance(r, (dict, tuple)) or (isinstance(r, list) and not any(isinstance(x, Image) for x in r)):
        return _json(r)
    return r


IMG_PX = 1024          # longest side of an image sent to the client (the full-size PNG stays on disk)


def _jpeg(data: bytes, max_px: int = IMG_PX) -> Any:
    """PNG bytes -> a JPEG Image for the client: ~5-10x smaller than PNG for renders and hillshades."""
    import io

    from PIL import Image as PImage

    im = PImage.open(io.BytesIO(data))
    im.load()
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = PImage.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    elif im.mode != "RGB":
        im = im.convert("RGB")
    if max(im.size) > max_px:
        r = max_px / max(im.size)
        im = im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), PImage.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82, optimize=True)
    return Image(data=buf.getvalue(), format="jpeg")


def _img(meta: dict[str, Any], key: str = "png") -> list[Any]:
    data = meta.pop(key)
    return [_json(meta), _jpeg(data)]


# ================================================================================================ rules
@tool
def get_operating_rules() -> str:
    """The hard rules and the build -> QA -> fix -> rebuild loop, plus AGENTS.md / CLAUDE.md. Read this first."""
    return R.full_rules(include_decisions=False)


@tool
def get_decisions() -> str:
    """Phase 1 design record: frames, seams, coast, waterfront edge types (port / esplanade / beach), piers, ring
    road, road grading, slope limit, QA classes + measurement decisions, iteration history, rejected approaches."""
    return R.decisions()


# ================================================================================================ files
@tool
def read_file(path: str, offset: int = 1, limit: int = 400, full: bool = False) -> Any:
    """Read any file under C:\\Users\\Joshua\\nyc-map or D:\\nyc-map-build (relative paths = repo root). Text comes back
    as numbered lines (page with offset / limit; next_offset is given; <= 60k chars per call); PNG/JPG come back as
    an image; .npy/.npz as shape/dtype/stats. Raw inputs (pipeline/dl_*, pipeline/work/*.geojson,
    preview/city-*.json, raw_data) and files > 8 MB first return metadata + a preview: pass full=true to page
    through them. Only secrets (server.cfg, .env, key files) and .git internals are denied."""
    r = FL.read_file(path, offset, limit, full)
    if "image" in r:
        return _img(r, "image")
    return r


@tool
def list_dir(path: str = ".", pattern: str = "*", recursive: bool = False, max_entries: int = 400) -> dict:
    """List a folder (glob pattern, optional recursion) with sizes and modified times. Secrets are hidden."""
    return FL.list_dir(path, pattern, recursive, max_entries)


@tool
def search_files(regex: str, path: str = ".", glob: str = "*", max_results: int = 100, context: int = 0,
                 ignore_case: bool = False) -> dict:
    """Regex search in text files under a folder (e.g. path='src/gis', glob='phase1_*.py'). Skips secrets, raw
    data, caches, .git and files > 2 MB."""
    return FL.search_files(regex, path, glob, max_results, context, ignore_case)


@tool
def write_file(path: str, content: str) -> dict:
    """Create / overwrite a text file anywhere under C:\\Users\\Joshua\\nyc-map or D:\\nyc-map-build (not secrets, not
    .git internals). The previous version is backed up to D:\\nyc-map-build\\tmp\\mcp\\backups; .py files are
    syntax-checked; .json must parse. Keep large / generated output on D: (AGENTS.md)."""
    return FL.write_file(path, content)


@tool
def edit_file(path: str, old_text: str, new_text: str, replace_all: bool = False) -> dict:
    """Replace exact text in any file under either root (same rules as write_file). old_text must match exactly once (include
    surrounding lines) unless replace_all. Prefer this to write_file for code changes."""
    return FL.edit_file(path, old_text, new_text, replace_all)


@tool
def check_python(paths: list[str]) -> dict:
    """Syntax-check Python files without running them."""
    return FL.check_python(paths)


@tool
def git_diff(path: str = "", stat_only: bool = False) -> dict:
    """Read-only git diff of the working tree (optionally one file). Several agents share this checkout: only
    review your own changes; never commit."""
    return FL.git_diff(path, stat_only)


# ================================================================================================ pipeline + jobs
@tool
def phase1_build(stages: str = "master,mesh,compile,qa", resume_compose: bool = False, eps: float | None = None,
                 force: bool = False, wait_seconds: float = 0) -> dict:
    """Run pipeline/scripts/phase1_build_terrain.py in the background (~10 min with caches; master alone is most of
    it). stages: comma list of master,mesh,compile,qa. resume_compose reuses the saved per-piece + seam stage
    (only valid when P0-P3 / P1 code and constants are unchanged). Refuses while another Phase 1 build runs on the
    machine unless force. Returns a job; poll job_status / job_log."""
    return PL.phase1_build(stages, resume_compose, eps, force, wait_seconds)


@tool
def phase1_atlas(force: bool = False, wait_seconds: float = 0) -> dict:
    """Build the QA atlas (src.gis.phase1_terrain_atlas.build_atlas: Blender shots of every probe / anomaly /
    landmass, maps, PDF) in the background. Run after a full build; maps land in
    D:\\nyc-map-build\\atlas\\phase1_terrain\\qa (map_hillshade.png, map_index.png, map_waterfront.png, ...)."""
    return PL.phase1_atlas(force, wait_seconds)


@tool
def phase1_report(wait_seconds: float = 60) -> dict:
    """Write D:\\nyc-map-build\\atlas\\phase1_terrain\\PHASE1_REPORT.md (datum audit, iteration log, RAGE compile
    summary, scorecard)."""
    return PL.phase1_report(wait_seconds)


@tool
def job_status(job_id: str, wait_seconds: float = 0) -> dict:
    """Status of a background job (running / succeeded / failed / cancelled / lost); optionally wait up to
    wait_seconds (max 300) for it to finish."""
    st = J.wait(job_id, wait_seconds) if wait_seconds else J.status(job_id)
    if st["status"] != "running":
        st["log_tail"] = J.tail(job_id, 30)["tail"]
    return st


@tool
def job_list(limit: int = 15) -> dict:
    """Recent jobs, newest first, plus how many are running (max 2)."""
    js = J.all_jobs()
    keep = ("id", "kind", "label", "status", "started", "elapsed_s", "returncode")
    return {"running": sum(j["status"] == "running" for j in js),
            "jobs": [{k: j.get(k) for k in keep} for j in js[:max(1, int(limit))]]}


@tool
def job_log(job_id: str, lines: int = 80, grep: str = "") -> dict:
    """Tail of a job's log (optionally only lines matching a regex)."""
    return J.tail(job_id, lines, grep or None)


@tool
def job_cancel(job_id: str) -> dict:
    """Kill a running job and its whole process tree."""
    return J.cancel(job_id)


@tool
def job_images(job_id: str, max_images: int = 4, name_filter: str = "") -> Any:
    """Return the PNG/JPG images a job wrote (Blender shots, CodeWalker previews, bpy script output), newest
    first, as image content."""
    imgs = J.outputs(job_id)
    if name_filter:
        imgs = [p for p in imgs if name_filter.lower() in p.name.lower()]
    out: list[Any] = [_json({"job": job_id, "found": len(imgs), "files": [str(p) for p in imgs[:50]]})]
    for p in imgs[:max(1, min(int(max_images), 8))]:
        out += [p.name, _jpeg(FL.image_bytes(p, 1400))]
    return out


@tool
def external_processes() -> dict:
    """Pipeline processes running on this machine (builds, pytest, Blender, CodeWalker), including ones other
    agents started. Check before starting heavy work."""
    return {"processes": J.external_processes(), "own_running_jobs": [j["id"] for j in J.running()]}


# ================================================================================================ QA
@tool
def scorecard() -> dict:
    """Current QA scorecard (compiler failures F / real geology G per class), totals, probe passes, accuracy,
    cracks, CodeWalker ok, and the delta vs the last logged iteration."""
    return QA.scorecard()


@tool
def qa_report_section(section: str) -> dict:
    """One raw section of phase1_terrain_qa_report.json: accuracy, scorecard, road_stats, tile_cracks, thresholds,
    tiles (use anomalies / probes for those lists)."""
    return QA.report_section(section)


@tool
def probes(status: str = "", landmass: str = "") -> dict:
    """The 45 mandatory blind probes (filter by status prefix PASS / FAIL, landmass)."""
    return QA.probes(status or None, landmass or None)


@tool
def anomalies(qa_class: str = "", status: str = "", landmass: str = "", limit: int = 40, offset: int = 0,
              near_x: float | None = None, near_y: float | None = None, radius_m: float = 300.0) -> dict:
    """Anomaly clusters worst first. qa_class: CLIFF_WATERFALL, PIT_CRATER, INLAND_FLOOD, SEAM_STEP,
    ROAD_SLANT_OR_GRADE, TILE_CRACK, COAST_CLIFF, MESH_ERROR_SPIKE. status: COMPILER_FAILURE or REAL_GEOLOGY.
    near_x/near_y + radius_m: only clusters near a point."""
    near = [near_x, near_y] if near_x is not None and near_y is not None else None
    return QA.anomalies(qa_class or None, status or None, landmass or None, limit, offset, near, radius_m)


@tool
def anomaly(anomaly_id: str) -> dict:
    """One anomaly (e.g. ANOM_0001) with its threshold and the probes it hits."""
    return QA.anomaly(anomaly_id)


@tool
def iteration_log(last: int = 0) -> dict:
    """The compiler iteration log (all entries, or the last N)."""
    return QA.iteration_log(last or None)


@tool
def iteration_log_append(title: str, findings: list[str], fixes: list[str], regression: str = "",
                         remaining: str = "") -> dict:
    """Append the next iteration to phase1_compiler_iteration_log.json AFTER the rebuild + QA. The scorecard is
    stamped from the current QA report. findings = what the inspection showed (with numbers); fixes = the general
    rules changed; regression = anything that got worse and why; remaining = what is left and the next idea."""
    return QA.iteration_log_append(title, findings, fixes, regression or None, remaining or None)


@tool
def waterfront_plan(section: str = "", offset: int = 0, limit: int = 50) -> dict:
    """Waterfront plan: summary (km per edge type, rules, ring road shift / drop, railing / fence / gates / trees,
    piers by source) or a paged list: section = runs | piers | gates."""
    return QA.waterfront_plan(section or None, offset, limit)


@tool
def grid_fields() -> dict:
    """Which master / QA grids grid_probe and crop_render can read, with what each means."""
    return QA.available_fields()


@tool
def grid_probe(x: float, y: float, radius: int = 6, step: int = 1, fields: list[str] | None = None) -> dict:
    """Numbers around layout (x, y): a (2r+1)^2 window (r <= 20, spacing step m) of master grids, rows NORTH FIRST.
    Default fields Z, Zsrc, owner, d_in, corridor; also d_out, road_id, B, wall, force, wf_surface, and the QA
    grids Zm (compiled mesh), slope, v_<CLASS> (violation masks)."""
    return QA.grid_probe(x, y, radius, step, fields)


@tool
def grid_probe_many(points: list[list[float]], radius: int = 0, fields: list[str] | None = None) -> dict:
    """Probe up to 25 layout points [[x, y], ...] in ONE call (use this instead of many grid_probe calls: clients
    limit tool calls per turn). radius 0 = values at each point + 0-r stats only; radius 1-6 adds the small window.
    Same fields as grid_probe."""
    if not points or len(points) > 25:
        raise ValueError("give 1-25 points [[x, y], ...]")
    radius = max(0, min(int(radius), 6))
    out, docs = [], {}
    for pt in points:
        x, y = float(pt[0]), float(pt[1])
        try:
            r = QA.grid_probe(x, y, max(radius, 1), 1, fields)
        except Exception as e:  # noqa: BLE001
            out.append({"xy": [x, y], "error": str(e)})
            continue
        docs.update(r.pop("field_doc", {}))
        if radius == 0:
            r = {k: v for k, v in r.items() if k not in ("fields", "x_cols", "y_rows_north_first", "window_stats")}
        out.append({"xy": [x, y], **r})
    return {"points": out, "field_doc": docs}


@tool
def read_files(paths: list[str], limit: int = 150) -> dict:
    """Read up to 10 text files (first `limit` lines each, <= 400) in ONE call; same rules as read_file. Use
    read_file to page further or for images."""
    if not paths or len(paths) > 10:
        raise ValueError("give 1-10 paths")
    limit = max(1, min(int(limit), 400))
    res = {}
    for pth in paths:
        try:
            r = FL.read_file(pth, 1, limit, False)
            r.pop("image", None)
            res[pth] = r
        except Exception as e:  # noqa: BLE001
            res[pth] = {"error": f"{type(e).__name__}: {e}"}
    return res


@tool
def crop_render(x0: float, y0: float, x1: float, y1: float, base: str = "Z", overlays: list[str] | None = None,
                max_px: int = 1024, anomaly_class: str = "") -> Any:
    """Top-down hillshade PNG of any layout box (<= 6 km), north up. base: Z | Zsrc | Zm | diff (Z - Zsrc,
    red raised / blue lowered, +-10 m) | slope | slope_Zm. overlays (default all): edges, piers, roads, features,
    anomalies, probes, sectors, seams, walls, scale."""
    return _img(QA.crop_render(x0, y0, x1, y1, base, overlays, max_px, anomaly_class or None))


# ================================================================================================ CodeWalker
@tool
def cw_phase1_report() -> dict:
    """The build's CodeWalker compile report (Legacy + Gen9 checks, NaN, BVH coverage, ymap extents, gen9 vs legacy
    vertex diff, mesh summary)."""
    return PL.cw_phase1_report()


@tool
def cw_compile(xml_dir: str, out_dir: str, gen9: bool = False, wait_seconds: float = 0) -> dict:
    """cw_compile.exe compile: CodeWalker XML folder -> RAGE binaries + JSON report (the CLI the build uses).
    out_dir must be under D:\\nyc-map-build (tmp\\mcp for experiments; the build owns atlas\\phase1_terrain)."""
    return PL.cw_compile(xml_dir, out_dir, gen9, wait_seconds)


@tool
def cw_dump(binaries: list[str], out_dir: str, gen9: bool = False, wait_seconds: float = 0) -> dict:
    """cw_compile.exe dump: reload compiled ydr/ybn through CodeWalker and write their meshes (.bin) to out_dir
    (under D:\\nyc-map-build). Inspect with cw_dump_summary."""
    return PL.cw_dump(binaries, out_dir, gen9, wait_seconds)


@tool
def cw_dump_summary(path: str) -> dict:
    """Vertex / triangle counts, bounds and NaNs of a CodeWalker dump .bin (e.g. the build's
    D:\\nyc-map-build\\cache\\phase1_terrain\\dump\\legacy\\rome_terr_x+00_y+00.ydr.bin)."""
    return PL.cw_dump_summary(path)


@tool
def cw_preview(slot: str = "bx_rpt", shots: str = "all", cam: list[float] | None = None,
               look: list[float] | None = None, fov: float = 55.0, name: str = "custom", check: bool = False,
               stop: bool = False, wait_seconds: float = 0) -> dict:
    """Headless CodeWalker renders of a slot build (qa_shots/cw_preview.py, cwshot.exe; first run loads the game
    files ~1 min). shots all|p4|p5|none, or a custom cam/look [x, y, z]. check=True is the verification gate
    (diff vs accepted baseline). --accept is not exposed. Images: job_images."""
    return PL.cw_preview(slot, shots, cam, look, fov, name, check, stop, wait_seconds=wait_seconds)


# ================================================================================================ GTA V game files
@tool
def game_info() -> dict:
    """The GTA V Enhanced install map-mcp can READ (never write): folder, top-level .rpf archives, index state.
    Loose files there are readable with read_file / list_dir; archive contents go through game_archetypes /
    game_export_models."""
    return G.info()


@tool
def game_archetypes(query: str = "", ytyp: str = "", min_size: float = 0.0, max_size: float = 0.0,
                    limit: int = 100) -> dict:
    """Search every model (archetype) in the game: regex on the name (e.g. "^prop_bench", "fence|railing"),
    optional regex on its .ytyp archive path, size filter on the largest bounding-box extent in metres. Returns
    name, hash, size_m [x, y, z] and ytyp. Use it to pick vanilla props / check what exists."""
    return G.archetypes(query, ytyp, min_size, max_size, limit)


@tool
def game_export_models(names: list[str], wait_seconds: float = 0) -> dict:
    """Export 1-60 game models by archetype name (high LOD) as OBJ + DDS textures into the job's out folder on D:
    (propdump.exe; ~1-2 min to load the game). manifest.json in the out folder lists tris / materials / errors.
    Read the OBJs with read_file, render them with blender_run_script."""
    return G.export_models(names, wait_seconds)


@tool
def game_index_refresh(wait_seconds: float = 0) -> dict:
    """Rebuild the archetype index from the game archives (propdump --list, a few minutes, background job).
    Only needed after a game update; an index already exists."""
    return G.index_refresh(wait_seconds)


# ================================================================================================ commands
@tool
def run_command(command: str, cwd: str = "", timeout_s: float = 120, background: bool = False,
                shell: str = "cmd", wait_seconds: float = 0) -> dict:
    """Run any command line (cmd.exe by default, shell="powershell" for PowerShell) with cwd under the repo or
    D:\\nyc-map-build (default: repo root). A leading `python` is the build venv
    (D:\\nyc-map-build\\.venv\\Scripts\\python.exe -B, repo importable, TEMP on D:). Foreground runs return exit_code +
    output (<= 300 s, last 20k chars); background=true starts a job (job_status / job_log / job_cancel; max 2 jobs).
    Refused: naming secret files, git commit / push / reset / checkout / stash, modifying the GTA V install."""
    return SH.run_command(command, cwd or None, timeout_s, background, shell, wait_seconds)


@tool
def run_python(code: str = "", script: str = "", args: list[str] | None = None, cwd: str = "",
               timeout_s: float = 120, background: bool = False, wait_seconds: float = 0) -> dict:
    """Run the build venv's python (NOT Blender's) on inline `code` (saved under D:\\nyc-map-build\\tmp\\mcp\\py) or on an
    existing `script` path, with args. numpy, rasterio, shapely and the repo's src/ packages are importable. Same
    timeout / background rules as run_command."""
    return SH.run_python(code, script, args, cwd or None, timeout_s, background, wait_seconds)


# ================================================================================================ Blender
@tool
def blender_phase1_shots(ids: list[str] | None = None, custom: list[dict] | None = None,
                         wait_seconds: float = 0) -> dict:
    """Headless Blender renders of the COMPILED terrain, atlas-style (red = compiler failure, amber = geology), for
    probe / anomaly / overview ids (PROBE_007, ANOM_0012, OVERVIEW_brooklyn) and/or custom cameras
    [{"name": "x", "cam": [x, y, z], "look": [x, y, z], "lens": 35}]. <= 24 shots. Images: job_images."""
    return PL.blender_phase1_shots(ids, custom, wait_seconds)


@tool
def blender_run_script(script_path: str, args: list[str] | None = None, wait_seconds: float = 0) -> dict:
    """Run a bpy script headless (blender --background --factory-startup --python script -- --out <dir> args).
    The script can be any .py under either root (e.g. D:\\nyc-map-build\\tmp\\mcp\\scripts, written with
    write_file) and should save PNGs into the folder after --out. Images: job_images."""
    return PL.blender_run_script(script_path, args, wait_seconds)


# ================================================================================================ tests
@tool
def run_pytest(target: str = "", keyword: str = "", deselect_known_failure: bool = True, max_fail: int = 0,
               wait_seconds: float = 0) -> dict:
    """pytest with the build venv: whole suite (target empty; slow, run in background), a file or node id under
    tests/ (e.g. tests/test_phase1_terrain.py). The known unrelated failure
    test_phase2...::test_high_pop_shared_txd_lods_occluders_2dfx_and_zero_deep_audit_defects is deselected."""
    return PL.run_pytest(target, keyword, deselect_known_failure, max_fail, wait_seconds)


# ================================================================================================ prompts / resources
@mcp.prompt()
def keep_working(focus: str = "") -> str:
    """Keep working on the Phase 1 map until it's perfect: the full operating rules, the decisions record and the
    live scorecard, then start the loop."""
    try:
        sc = json.dumps(QA.scorecard()["compact"])
    except Exception as e:  # noqa: BLE001
        sc = f"(no QA report yet: {e})"
    focus_txt = f"\nFocus requested by the user: {focus}\n" if focus else ""
    return (R.full_rules(include_decisions=True) + f"\n\nCURRENT SCORECARD: {sc}\n{focus_txt}\n"
            "Start now: call scorecard, then anomalies(status='COMPILER_FAILURE'), and work the loop. Keep going "
            "iteration after iteration until every class is 0F; report progress after each logged iteration.")


@mcp.prompt()
def map_rules() -> str:
    """Only the operating rules (no live data)."""
    return R.full_rules(include_decisions=False)


@mcp.resource("map://rules")
def rules_resource() -> str:
    """Operating rules + AGENTS.md + CLAUDE.md."""
    return R.full_rules(include_decisions=False)


@mcp.resource("map://decisions")
def decisions_resource() -> str:
    """Phase 1 design decisions (edges, roads, piers, seams, QA)."""
    return R.decisions()


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="map-mcp: stdio (default, for Gemini CLI / Antigravity) or HTTP "
                                             "(for remote clients such as Grok through ngrok)")
    ap.add_argument("--transport", choices=("stdio", "http", "sse"), default="stdio",
                    help="http = Streamable HTTP at /mcp (like server-everything streamableHttp); sse = /sse")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3002)
    ap.add_argument("--path", default="/mcp")
    ap.add_argument("--show-key", action="store_true", help="print the access key on start")
    ap.add_argument("--rotate-key", action="store_true", help="make a new access key (old one stops working)")
    ap.add_argument("--no-auth", action="store_true", help="no access key (only with --host 127.0.0.1)")
    ap.add_argument("--link", action="store_true",
                    help="print the paste-ready client link (https://<ngrok-host>/<key>/mcp) and exit")
    a = ap.parse_args()
    if a.link:
        from tools.mcp_pipeline.http_serve import link
        print(link(a.port, a.path, "sse" if a.transport == "sse" else "http"))
        return
    if a.transport == "stdio":
        mcp.run("stdio") if _V2 else mcp.run(transport="stdio")
        return
    from tools.mcp_pipeline.http_serve import serve
    serve(mcp, a.transport, a.host, a.port, a.path, a.no_auth, a.rotate_key, a.show_key)


if __name__ == "__main__":
    main()
