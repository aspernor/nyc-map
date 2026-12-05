"""Permission-free QA screenshots through CodeWalker (no game, no reconnect, no computer-use).

`cwshot.exe` (D:/nyc-map-build/tools/cwshot, a headless CodeWalker renderer) loads the GTA V Enhanced
game files once (~1 min) and then serves jobs: every job re-reads the slot's built loose files
(ytyp/ydr/ytd/ymap/gtxd + nyc_shared_pbr.ytd) from disk and renders the /p4qa + /p5qa shots offscreen.
So after a rebuild, re-running this script shows the NEW build within seconds — the preview path
the FiveM Enhanced client cannot give us (no streamed-asset hot reload there).

    python qa_shots/cw_preview.py --slot bx_rpt --shots all          # -> qa_shots/codewalker/{p4,p5}/
    python qa_shots/cw_preview.py --cam 1201,2753,7.7 --look 1207,2747,7.9 --fov 55 --name door
    python qa_shots/cw_preview.py --stop                              # shut the server down

Not the game renderer: CodeWalker lighting/sky/timecycle approximate GTA (no nycaura modifier,
no game LOD streaming rules, no script-spawned props). Use it for geometry, placements, textures,
grass, fences, MLO room contents; keep the in-game pass (dev_reload.py) for final look sign-off.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dev_reload import QA_CLIENT, parse_shots  # noqa: E402

CW_DIR = Path(r"D:\nyc-map-build\tools\CodeWalker\CodeWalker")
CW_EXE = CW_DIR / "cwshot.exe"
JOBS = Path(r"D:\nyc-map-build\qa\cwshot")
GTA = r"D:\Program Files (x86)\Epic Games\GTAVEnhanced"
WAVE = REPO / "builds" / "fivem_wave1"
# city_blank_world streams empty files over the vanilla ymaps overlapping the city; hide the same ones
BLANK_WORLD = Path(r"D:\nyc-map-build\fxserver\server-data\resources\[city]\city_blank_world\stream_enhanced")
# the city's water quads (city_world_loader replaces the game's water.xml)
WATER_XML = BLANK_WORLD.parents[1] / "city_world_loader" / "data" / "water.xml"
STREAM_EXT = {".ytyp", ".ydr", ".ydd", ".yft", ".ytd", ".ymap"}


def pid_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return "cwshot.exe" in out


def server_pid() -> int | None:
    ready = JOBS / "ready.json"
    if not ready.exists():
        return None
    try:
        pid = int(json.loads(ready.read_text(encoding="utf-8"))["pid"])
    except Exception:
        return None
    return pid if pid_alive(pid) else None


def ensure_server(width: int, height: int, timeout_s: float = 600.0) -> int:
    pid = server_pid()
    if pid:
        return pid
    JOBS.mkdir(parents=True, exist_ok=True)
    (JOBS / "ready.json").unlink(missing_ok=True)
    (JOBS / "server.json").write_text(json.dumps({"gta": GTA, "dlc": "", "width": width, "height": height}),
                                      encoding="utf-8")
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: outlive this script
    proc = subprocess.Popen([str(CW_EXE), "--serve", str(JOBS)], cwd=str(CW_DIR), creationflags=flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"[cw] starting cwshot server pid {proc.pid} (game file init ~1 min)...", flush=True)
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if proc.poll() is not None:
            raise SystemExit(f"cwshot exited with {proc.returncode}; see {JOBS / 'cwshot.log'}")
        pid = server_pid()
        if pid:
            print(f"[cw] server ready in {time.time() - t0:.0f}s", flush=True)
            return pid
        time.sleep(1.0)
    raise SystemExit("cwshot server did not become ready")


def slot_files(slot: str) -> list[str]:
    dirs = sorted((WAVE / "[slots]").glob(f"nyc_slot_{slot}*"))
    if not dirs:
        raise SystemExit(f"no built slot resource for {slot} under {WAVE / '[slots]'}")
    files: list[str] = []
    for d in dirs:
        st = d / "stream_enhanced"
        for p in sorted(st.iterdir()) if st.is_dir() else []:
            ext = p.suffix.lower()
            if ext in STREAM_EXT or (ext == ".ymt" and "gtxd" in p.name.lower()):
                files.append(str(p))
    shared = WAVE / "[base]" / "nyc_shared_pbr" / "stream_enhanced" / "nyc_shared_pbr.ytd"
    if shared.exists():
        files.append(str(shared))
    return files


def blanked_vanilla_ymaps() -> list[str]:
    return sorted(p.stem for p in BLANK_WORLD.rglob("*.ymap")) if BLANK_WORLD.is_dir() else []


def submit(job: dict, timeout_s: float = 900.0) -> dict:
    name = f"{int(time.time() * 1000)}"
    tmp = JOBS / f"{name}.job.tmp"
    tmp.write_text(json.dumps(job, indent=1), encoding="utf-8")
    tmp.rename(JOBS / f"{name}.job.json")
    res = JOBS / f"{name}.result.json"
    t0 = time.time()
    while not res.exists():
        if time.time() - t0 > timeout_s:
            raise SystemExit("cwshot job timed out")
        if not server_pid():
            raise SystemExit(f"cwshot server died; see {JOBS / 'cwshot.log'}")
        time.sleep(0.5)
    out = json.loads(res.read_text(encoding="utf-8"))
    res.unlink(missing_ok=True)
    return out


def triple(s: str) -> tuple[float, float, float]:
    x, y, z = (float(v) for v in s.split(","))
    return x, y, z


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--slot", default="bx_rpt")
    ap.add_argument("--shots", choices=("all", "p4", "p5", "none"), default="all")
    ap.add_argument("--cam", type=triple, help="custom shot camera x,y,z")
    ap.add_argument("--look", type=triple, help="custom shot look-at x,y,z")
    ap.add_argument("--fov", type=float, default=55.0)
    ap.add_argument("--name", default="custom")
    ap.add_argument("--hour", type=float, default=13.0)
    ap.add_argument("--weather", default="EXTRASUNNY", help="EXTRASUNNY matches the in-game captures best")
    ap.add_argument("--lod", default="ORPHANHD", help="max world LOD depth (ORPHANHD = everything, HD = HD only)")
    ap.add_argument("--lights", choices=("auto", "on", "off"), default="auto",
                    help="drawable lights; auto = off by day (CodeWalker draws them at full strength, the game "
                    "fades them in daylight), on at night")
    ap.add_argument("--vanilla", action="store_true", help="also render the GTA world (the server's city_level "
                    "swap removes it in game, so the default leaves it out)")
    ap.add_argument("--width", type=int, default=1600)
    ap.add_argument("--height", type=int, default=900)
    ap.add_argument("--out", type=Path, default=REPO / "qa_shots" / "codewalker")
    ap.add_argument("--stop", action="store_true", help="stop the cwshot server and exit")
    ap.add_argument("--check", action="store_true", help="verification gate: render all shots + materials, compare "
                    "against the accepted baseline (qa_shots/codewalker/diff/*, check.json); exit 2 on hard failures")
    ap.add_argument("--accept", action="store_true", help="after a clean --check you have inspected: make this "
                    "render the slot's new baseline")
    ap.add_argument("--dump", action="store_true", help="also write materials.json: every drawable's shaders, "
                    "texture params and where each texture resolves (MISSING = CodeWalker cannot find it)")
    args = ap.parse_args()

    if args.stop:
        if server_pid():
            print(json.dumps(submit({"quit": True}, timeout_s=60)))
        else:
            print("[cw] no server running")
        return 0

    shots: list[dict] = []
    if args.cam and args.look:
        shots.append({"out": str(args.out / "custom" / f"{args.name}.jpg"), "cx": args.cam[0], "cy": args.cam[1],
                      "cz": args.cam[2], "lx": args.look[0], "ly": args.look[1], "lz": args.look[2], "fov": args.fov})
    else:
        lua = QA_CLIENT.read_text(encoding="utf-8")
        sets = ["p4", "p5"] if args.shots == "all" else ([] if args.shots == "none" else [args.shots])
        full = parse_full_shots(lua)
        for key in sets:
            for s in full[key]:
                shots.append(dict(s, out=str(args.out / key / s["file"])))

    if args.accept and not args.check:
        return accept_baseline(args.slot, args.out)
    if args.check:
        args.dump = True
        if args.cam:
            raise SystemExit("--check renders the fixed QA shot list; render --cam views separately")
    ensure_server(args.width, args.height)
    res = submit({"files": slot_files(args.slot), "shots": shots, "hour": args.hour, "weather": args.weather,
                  "lod": args.lod, "hide_ymaps": blanked_vanilla_ymaps(),
                  "vanilla": args.vanilla, "dump": args.dump,
                  "lights": args.lights == "on" or (args.lights == "auto" and not 7.0 <= args.hour <= 19.0),
                  "water_xml": str(WATER_XML) if WATER_XML.exists() else ""})
    res["slot"] = args.slot
    (args.out).mkdir(parents=True, exist_ok=True)
    mats = res.pop("materials", None)
    if mats is not None:
        (args.out / "materials.json").write_text(json.dumps(mats, indent=1), encoding="utf-8")
        print(f"[cw] materials.json: {len(mats.get('shaders', {}))} shaders, "
              f"{len(mats.get('missing_textures', {}))} missing textures")
    (args.out / "cw_run.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    load = res.get("load", {})
    if args.vanilla:
        print(f"[cw] hid {len(blanked_vanilla_ymaps())} vanilla ymaps blanked by city_blank_world")
    print(f"[cw] loaded {load.get('resources')} resources, {load.get('archetypes')} archetypes, "
          f"{load.get('ymaps')} ymaps, {load.get('txd_parents')} txd parents, {load.get('bc_textures_padded')} BC textures padded; "
          f"errors: {load.get('errors')}")
    for s in res.get("shots", []):
        flag = "" if s.get("settled") else "  (NOT settled: streaming still busy at timeout)"
        print(f"[cw] {s['out']}  {s['seconds']}s  ymaps={s.get('visible_ymaps')} "
              f"hidden={s.get('hidden_hits')}{flag}")
    rc = 0 if all(s.get("settled") for s in res.get("shots", [])) else 1
    if args.check:
        rc = run_check(args.slot, args.out, res, mats or {})
        if args.accept:
            if rc != 0:
                print("[check] NOT accepting: hard failures above")
            else:
                accept_baseline(args.slot, args.out)
    return rc


# ---------------------------------------------------------------- verification gate (--check / --accept)
BASELINE_ROOT = Path(r"D:\nyc-map-build\qa\cw_baseline")
# cwshot renders are deterministic (frozen wind/clock, snapped weather, fully adapted exposure: 0.00% diff
# between runs and server restarts), so the gate can be strict enough to catch one moved fence panel.
DIFF_PIXEL_DELTA = 16          # grey-level delta (0-255, after a 1 px blur) that counts as a changed pixel
CHANGED_MIN_PIXELS = 40        # a shot with at least this many changed pixels is CHANGED


def _shot_files(out: Path) -> list[Path]:
    return sorted(p for key in ("p4", "p5") for p in (out / key).glob("*.jpg"))


def _image_diff(base: Path, cur: Path, diff_out: Path) -> dict:
    from PIL import Image, ImageChops, ImageFilter, ImageDraw
    a = Image.open(base).convert("RGB")
    b = Image.open(cur).convert("RGB")
    if a.size != b.size:
        a = a.resize(b.size)
    # light blur: JPEG block noise must not read as a change
    d = ImageChops.difference(a.filter(ImageFilter.GaussianBlur(1)), b.filter(ImageFilter.GaussianBlur(1)))
    dm = d.convert("L").point(lambda v: 255 if v >= DIFF_PIXEL_DELTA else 0)
    changed_px = dm.histogram()[255]
    pct = 100.0 * changed_px / (b.size[0] * b.size[1])
    bbox = dm.getbbox()
    w, h = b.size[0] // 2, b.size[1] // 2
    sheet = Image.new("RGB", (w * 3, h), "black")
    sheet.paste(a.resize((w, h)), (0, 0))
    sheet.paste(b.resize((w, h)), (w, 0))
    heat = Image.composite(Image.new("RGB", b.size, (255, 0, 255)), b.point(lambda v: v // 3), dm)
    sheet.paste(heat.resize((w, h)), (w * 2, 0))
    dr = ImageDraw.Draw(sheet)
    for i, t in enumerate(("BASELINE", "CURRENT", f"CHANGED {pct:.2f}%")):
        dr.text((i * w + 8, 6), t, fill=(255, 40, 40))
    diff_out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(diff_out, quality=85)
    return {"changed_px": changed_px, "changed_pct": round(pct, 3), "bbox": list(bbox) if bbox else None,
            "diff": str(diff_out)}


def run_check(slot: str, out: Path, res: dict, mats: dict) -> int:
    """Hard failures (exit 2) + per-shot visual diff and material diff vs the accepted baseline."""
    base = BASELINE_ROOT / slot
    hard: list[str] = []
    load = res.get("load", {})
    if load.get("errors"):
        hard.append(f"load errors: {load['errors']}")
    missing = mats.get("missing_textures") or {}
    if missing:
        hard.append(f"{len(missing)} textures CodeWalker cannot resolve: {sorted(missing)[:20]}")
    unsettled = [Path(s["out"]).name for s in res.get("shots", []) if not s.get("settled")]
    if unsettled:
        hard.append(f"shots still streaming at timeout: {unsettled}")
    rendered = {f"{p.parent.name}/{p.name}" for p in _shot_files(out)}

    report: dict = {"slot": slot, "baseline": str(base), "hard_failures": hard, "shots": {}, "materials": {}}
    if not (base / "meta.json").exists():
        report["note"] = "no baseline yet: inspect every shot, then run --accept to create one"
    else:
        diff_dir = out / "diff"
        if diff_dir.exists():
            for old in diff_dir.glob("*.jpg"):
                old.unlink()
        base_shots = {f"{p.parent.name}/{p.name}" for p in _shot_files(base)}
        for gone in sorted(base_shots - rendered):
            hard.append(f"baseline shot no longer rendered: {gone}")
        for key in sorted(rendered):
            cur = out / key
            if key not in base_shots:
                report["shots"][key] = {"status": "NEW"}
                continue
            d = _image_diff(base / key, cur, diff_dir / key.replace("/", "_"))
            d["status"] = "CHANGED" if d["changed_px"] >= CHANGED_MIN_PIXELS else "same"
            report["shots"][key] = d
        bm_path = base / "materials.json"
        if bm_path.exists() and mats:
            bm = json.loads(bm_path.read_text(encoding="utf-8"))

            def texset(m: dict) -> set[str]:
                return {k.split(":", 1)[1] for y in m.get("ydrs", []) for k in y.get("textures", {})}

            bt, ct = texset(bm), texset(mats)
            bs, cs = bm.get("shaders", {}), mats.get("shaders", {})
            report["materials"] = {
                "textures_added": sorted(ct - bt), "textures_removed": sorted(bt - ct),
                "shader_count_changes": {k: [bs.get(k, 0), cs.get(k, 0)] for k in sorted(set(bs) | set(cs))
                                         if bs.get(k, 0) != cs.get(k, 0)},
                "archetypes": [len(bm.get("archetypes", [])), len(mats.get("archetypes", []))],
            }
    (out / "check.json").write_text(json.dumps(report, indent=1), encoding="utf-8")

    print("[check] ---------------------------------------------------------------")
    for h in hard:
        print(f"[check] HARD FAIL: {h}")
    if "note" in report:
        print(f"[check] {report['note']}")
    for key, d in report["shots"].items():
        extra = (f"  {d['changed_px']} px ({d['changed_pct']:.2f}%) changed, bbox {d['bbox']} -> {d['diff']}"
                 if "changed_px" in d else "")
        print(f"[check] {d['status']:7s} {key}{extra}")
    mt = report.get("materials") or {}
    for k in ("textures_added", "textures_removed", "shader_count_changes"):
        if mt.get(k):
            print(f"[check] materials {k}: {mt[k]}")
    print(f"[check] report: {out / 'check.json'}")
    print("[check] NEXT: open every CHANGED/NEW diff sheet and every current shot; confirm the intended change, "
          "hunt for new defects, fix, re-run --check; --accept only when clean.")
    return 2 if hard else 0


def accept_baseline(slot: str, out: Path) -> int:
    import shutil
    base = BASELINE_ROOT / slot
    shots = _shot_files(out)
    if not shots:
        raise SystemExit(f"nothing rendered in {out} to accept")
    if base.exists():
        shutil.rmtree(base)
    for p in shots:
        dst = base / p.parent.name / p.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
    for extra in ("materials.json", "cw_run.json", "check.json"):
        if (out / extra).exists():
            shutil.copy2(out / extra, base / extra)
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=REPO).stdout.strip()
    (base / "meta.json").write_text(json.dumps({"slot": slot, "accepted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                                "git_head": head, "shots": len(shots)}, indent=1), encoding="utf-8")
    print(f"[check] baseline for {slot} accepted: {len(shots)} shots -> {base}")
    return 0


def parse_full_shots(lua: str) -> dict[str, list[dict]]:
    """Like dev_reload.parse_shots but keeps look-at + fov: {'p4': [{file,cx,cy,cz,lx,ly,lz,fov}], 'p5': [...]}."""
    import re
    keys = ("cx", "cy", "cz", "lx", "ly", "lz", "fov")
    out: dict[str, list[dict]] = {"p4": [], "p5": []}
    for key, name in (("p4", "SHOTS"), ("p5", "SHOTS_P5")):
        m = re.search(rf"local {name} = \{{(.*?)\n\}}", lua, re.S)
        for line in (m.group(1).splitlines() if m else []):
            f = re.search(r'file\s*=\s*"([^"]+)"', line)
            if not f:
                continue
            vals = {k: float(v.group(1)) for k in keys if (v := re.search(rf"\b{k}\s*=\s*(-?[\d.]+)", line))}
            if len(vals) == len(keys):
                out[key].append({"file": f.group(1), **vals})
    # sanity: same shots as dev_reload sees
    assert [s["file"] for s in out["p4"]] == [s[0] for s in parse_shots(lua)["p4"]]
    return out


if __name__ == "__main__":
    raise SystemExit(main())
