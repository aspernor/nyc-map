"""Dev loop without reconnecting: mirror a rebuilt slot into FXServer, hot-reload it, retake the QA shots.

Uses two dev-only resources the server already runs:
  * `city_devreload` (server.cfg: `set city_devreload_enabled 1` + `add_ace resource.city_devreload command allow`)
    restarts every resource listed in its `reload_stamp.json` within ~1 s; FXServer and the game stay up.
  * `city_qa_remote` runs client console commands for the first connected player and saves a GPU frame
    capture (no screen grab, works with the game window in the background).

Steps:
  1. Mirror builds/fivem_wave1 (the slot resource + `nyc_shared_pbr`) over the live resource folders
     (robocopy /MIR).
     LIMIT (verified in-game 2026-12-03): a connected client reads a resource's DLC_ITYP_REQUEST .ytyp and
     the shared texture dictionary only at connect. A restart swaps ymaps (fences, grass, entity placement)
     and drawable geometry under already-registered archetype names (new shared textures stay missing:
     `stale_shared_textures`), but a NEW archetype (renamed per build) is never registered and the
     walk-in MLO interior keeps the instance/rooms/portals it had at connect. Changes to the .ytyp (MLO rooms,
     portals, instance rotation, new archetypes) therefore need ONE reconnect; this script reports that via
     `stale_shared_textures` and the walk-in probe (`pass` false + `interior_yaw` != `expected_yaw`).
  2. If the QA cam script changed, reload it first. Then `/p4park` the player 3 km away + 800 m up and wait
     for streaming to drop the slot: GTA keeps a resident MLO interior / shell drawable through a resource
     restart when the player is still next to it (the reload then silently shows the old build).
  3. Write the reload stamp for the slot + shared PBR; wait until the client reports them `started` again.
  4. `/p4shot` each /p4qa + /p5qa shot and capture it into qa_shots/phase4 and qa_shots/phase5.

Usage (game connected, standing anywhere outside the walk-in interior):
  python -B qa_shots/dev_reload.py --slot bx_rpt               # mirror + reload + all shots
  python -B qa_shots/dev_reload.py --slot bx_rpt --shots p5    # only the Phase 5 shots
  python -B qa_shots/dev_reload.py --no-mirror --shots none    # just hot-reload
Same thing from the F8 console by hand: `cityreload nyc_shared_pbr nyc_slot_bx_rpt_mlo nyc_p4_qa_cam`.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from targets.fivem_gtav.qa_remote_cli import DEFAULT_FX_RESOURCES, run_qa_request  # noqa: E402

FX_RES = DEFAULT_FX_RESOURCES.parent  # ...\server-data\resources
STAMP = DEFAULT_FX_RESOURCES / "city_devreload" / "reload_stamp.json"
QA_CLIENT = REPO / "qa_resources" / "nyc_p4_qa_cam" / "client.lua"
SHOT_RE = re.compile(r'\{\s*file\s*=\s*"([^"]+)".*?cx\s*=\s*(-?[\d.]+),\s*cy\s*=\s*(-?[\d.]+),\s*cz\s*=\s*(-?[\d.]+)')


def parse_shots(lua: str) -> dict[str, list[tuple[str, float, float, float]]]:
    """{'p4': [(file, cx, cy, cz), ...], 'p5': [...]} from the SHOTS / SHOTS_P5 tables of client.lua."""
    out: dict[str, list[tuple[str, float, float, float]]] = {}
    for key, name in (("p4", "SHOTS"), ("p5", "SHOTS_P5")):
        m = re.search(rf"local {name} = \{{(.*?)\n\}}", lua, re.S)
        out[key] = [(f, float(x), float(y), float(z)) for f, x, y, z in SHOT_RE.findall(m.group(1))] if m else []
    return out


def mirror(src: Path, dst: Path) -> None:
    rc = subprocess.run(["robocopy", str(src), str(dst), "/MIR", "/XJ", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"],
                        capture_output=True, text=True).returncode
    if rc >= 8:  # robocopy: 0-7 success (1 = files copied)
        raise RuntimeError(f"robocopy {src} -> {dst} failed rc={rc}")
    print(f"[mirror] {src.name} rc={rc}")


def walkin_inside_point(slot: str) -> tuple[float, float, float, float]:
    """(x, y, z, camera heading) 2 m inside the walk-in door, looking inward."""
    import math

    man = json.loads((REPO / "builds" / slot / "master_ir_mlo" / "mlo_manifest.json").read_text(encoding="utf-8"))
    wx, wy, wz = (float(v) for v in man["world_position"])
    h = math.radians(float(man.get("heading_deg", 0.0)))  # MLO instance heading (local +y = inward)
    ix, iy = -math.sin(h), math.cos(h)
    return wx + ix * 2.0, wy + iy * 2.0, wz + 1.6, math.degrees(math.atan2(-ix, iy))


def stale_shared_textures() -> list[str]:
    """Shared PBR textures the client cannot resolve (0x0) although the deployed build has them: the client
    keeps the texture dictionary it loaded at connect, so these show only after one reconnect."""
    rep = json.loads((REPO / "builds" / "fivem_wave1" / "[base]" / "nyc_shared_pbr" / "shared_pbr_report.json")
                     .read_text(encoding="utf-8"))
    names = [n for n in rep.get("texture_names") or [] if n.endswith("_albedo")]
    res = run_qa_request([], texture_res=[[rep.get("shared_txd") or "nyc_shared_pbr", n] for n in names],
                         settle_ms=100, hide_hud=False, timeout_s=60.0)
    got = res.get("texture_res") or {}
    return sorted(k.split("/", 1)[1] for k, v in got.items() if not v or not v[0])


def walkin_probe(slot: str) -> dict:
    """Camera 2 m inside the walk-in door: the engine must put the viewport inside an MLO room there, with the
    interior placed at the manifest heading (GET_INTERIOR_ROTATION, decoded as-is like CMloInstanceDef)."""
    import math

    man = json.loads((REPO / "builds" / slot / "master_ir_mlo" / "mlo_manifest.json").read_text(encoding="utf-8"))
    cx, cy, cz, cam_hdg = walkin_inside_point(slot)
    res = run_qa_request(["p4exit", f"qacam {cx:.2f} {cy:.2f} {cz:.2f} -5 {cam_hdg:.1f} 70"], screenshot="p4_walkin_inside.jpg",
                         stream_xyz=[cx, cy, cz], settle_ms=3000, visual_baseline=True, timeout_s=40.0)
    run_qa_request(["qacam off"], settle_ms=100, hide_hud=False)
    rot = res.get("interior_cam_rot") or {}
    yaw = round(math.degrees(2 * math.atan2(rot.get("z", 0.0), rot.get("w", 1.0))) % 360, 2) if rot else None
    want = float(man.get("heading_deg", 0.0)) % 360
    vp = res.get("viewport_room")
    out = {"cam": [round(cx, 2), round(cy, 2), round(cz, 2)], "interior_cam": res.get("interior_cam"),
           "interior_yaw": yaw, "expected_yaw": round(want, 2), "viewport_room": vp,
           "viewport_in_room": vp not in (None, 0, -1),
           "yaw_ok": yaw is not None and abs((yaw - want + 180) % 360 - 180) < 1.0,
           "screenshot_ok": bool(res.get("screenshot_ok"))}
    out["pass"] = bool(out["viewport_in_room"] and out["yaw_ok"])
    src = Path(str(res.get("qa_file") or ""))
    if src.is_file():
        shutil.copy2(src, REPO / "qa_shots" / "phase4" / "p4_walkin_inside.jpg")
        out["file"] = "qa_shots/phase4/p4_walkin_inside.jpg"
    return out


def wait_started(names: list[str], timeout_s: float = 60.0) -> dict[str, str]:
    deadline = time.time() + timeout_s
    states: dict[str, str] = {}
    while time.time() < deadline:
        res = run_qa_request([], check_resources=names, settle_ms=100, hide_hud=False, timeout_s=15.0)
        if res.get("error"):
            raise RuntimeError(f"city_qa_remote: {res['error']} (is the game connected?)")
        states = res.get("resources") or {}
        if all(states.get(n) == "started" for n in names):
            return states
        time.sleep(1.5)
    raise TimeoutError(f"resources not started after reload: {states}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--slot", default="bx_rpt")
    ap.add_argument("--no-mirror", action="store_true")
    ap.add_argument("--no-reload", action="store_true")
    ap.add_argument("--shots", choices=("all", "p4", "p5", "none"), default="all")
    ap.add_argument("--settle-ms", type=int, default=3500, help="streaming settle time per shot")
    ap.add_argument("--park-ms", type=int, default=6000, help="time parked away before the swap (streaming unload)")
    args = ap.parse_args()

    slot_res = f"nyc_slot_{args.slot}_mlo"
    run_info: dict = {"slot": args.slot, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "shots": []}
    names = ["nyc_shared_pbr", slot_res]
    qa_cam_changed = False
    if not args.no_mirror:
        build = REPO / "builds" / "fivem_wave1"
        mirror(build / "[slots]" / slot_res, FX_RES / "[wave1]" / "[slots]" / slot_res)
        mirror(build / "[base]" / "nyc_shared_pbr", FX_RES / "[wave1]" / "[base]" / "nyc_shared_pbr")
        dst = FX_RES / "nyc_p4_qa_cam"
        for f in ("fxmanifest.lua", "client.lua", "server.lua"):
            if not (dst / f).is_file() or (dst / f).read_bytes() != (QA_CLIENT.parent / f).read_bytes():
                shutil.copy2(QA_CLIENT.parent / f, dst / f)
                qa_cam_changed = True
        print(f"[mirror] nyc_p4_qa_cam ({'changed' if qa_cam_changed else 'unchanged'})")

    shots = parse_shots(QA_CLIENT.read_text(encoding="utf-8"))
    # The QA cam is not in server.cfg: after a reconnect the client can lack it (`missing`) and every `p4shot`
    # silently captures the gameplay camera. Start it whenever the client does not report it started.
    cam_state = (run_qa_request([], check_resources=["nyc_p4_qa_cam"], settle_ms=100, hide_hud=False,
                                timeout_s=20.0).get("resources") or {}).get("nyc_p4_qa_cam")
    if cam_state != "started":
        qa_cam_changed = True
        print(f"[reload] nyc_p4_qa_cam is {cam_state!r} on the client -> starting it")
    if qa_cam_changed:
        STAMP.write_text(json.dumps({"stamp": time.time(), "resources": ["nyc_p4_qa_cam"]}), encoding="utf-8")
        time.sleep(3.0)
        wait_started(["nyc_p4_qa_cam"])
        print("[reload] nyc_p4_qa_cam (re)started first")
    if not args.no_reload:
        # Park the player far away so the slot is streamed out before the restart (resident drawables otherwise
        # survive it and the reload silently shows the old build)
        run_qa_request(["p4exit", "qacam off", "p4park"], settle_ms=args.park_ms, hide_hud=False, timeout_s=40.0)
        STAMP.write_text(json.dumps({"stamp": time.time(), "resources": names}), encoding="utf-8")
        print(f"[reload] parked; stamp -> {', '.join(names)}")
        time.sleep(3.0)
        print("[reload] client states:", wait_started(names))
        time.sleep(2.0)
    run_info["stale_shared_textures"] = stale_shared_textures()
    if run_info["stale_shared_textures"]:
        print("[warn] client still has the connect-time shared TXD; reconnect once to see:", run_info["stale_shared_textures"])

    sets = ["p4", "p5"] if args.shots == "all" else ([] if args.shots == "none" else [args.shots])
    saved = []
    for key in sets:
        out_dir = REPO / "qa_shots" / ("phase5" if key == "p5" else "phase4")
        out_dir.mkdir(parents=True, exist_ok=True)
        for i, (fname, cx, cy, cz) in enumerate(shots[key], start=1):
            res = run_qa_request([f"p4shot {key} {i}"], screenshot=fname, stream_xyz=[cx, cy, cz],
                                 settle_ms=args.settle_ms, visual_baseline=True, timeout_s=40.0)
            src = Path(str(res.get("qa_file") or res.get("saved_path") or ""))
            cam = res.get("cam") or {}
            off_m = ((cam.get("x", 1e9) - cx) ** 2 + (cam.get("y", 1e9) - cy) ** 2) ** 0.5
            ok = bool(res.get("screenshot_ok")) and src.is_file() and off_m < 3.0
            if off_m >= 3.0:
                print(f"[shot] {key} {i}: camera is {off_m:.0f} m from the shot position (QA cam not running?)")
            if ok:
                shutil.copy2(src, out_dir / fname)
                saved.append(str((out_dir / fname).relative_to(REPO)))
                print(f"[shot] {key} {i}/{len(shots[key])} {fname}")
            else:
                print(f"[shot] {key} {i} FAILED: {res.get('screenshot_error') or res}")
            run_info["shots"].append({"set": key, "file": fname, "ok": ok, "interior_cam": res.get("interior_cam"),
                                      "cam": res.get("cam")})
    if sets:
        run_info["walkin_probe"] = walkin_probe(args.slot)
        print("[probe] walk-in:", run_info["walkin_probe"])
    if sets or not args.no_reload:
        run_qa_request(["p4exit"], settle_ms=200, hide_hud=False)  # player back where they stood
    run_info["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (REPO / "qa_shots" / "qa_run.json").write_text(json.dumps(run_info, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"saved": saved, "qa_run": "qa_shots/qa_run.json"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
