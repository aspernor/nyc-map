r"""map-mcp driver: headless Blender renders of chosen Phase 1 shots (probe / anomaly / overview ids, custom
cameras) from the COMPILED sector dumps, the same way src/gis/phase1_terrain_atlas.py renders the atlas, but only
the sectors those shots need and into this job's own folder.

    python -B phase1_shots.py <job_out_dir>     (the spec is in <job_out_dir>\..\job.json)
"""
from __future__ import annotations

import json
import math
import pickle
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from src.gis import phase1_grid as G  # noqa: E402
from src.gis import phase1_terrain_atlas as A  # noqa: E402
from src.gis import phase1_terrain_compiler as C  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1])
    spec = json.loads((out.parent / "job.json").read_text(encoding="utf-8"))["spec"]
    ids = set(spec.get("ids") or [])
    res = json.loads((A.QA / "phase1_terrain_qa_report.json").read_text(encoding="utf-8"))
    tiles = json.loads((C.CACHE / "tiles.json").read_text(encoding="utf-8"))["tiles"]
    F = {k: np.load(C.MASTER / f"{k}.npy", mmap_mode="r") for k in ("Z", "owner")}
    lines = pickle.load(open(C.MASTER / "lines.pkl", "rb"))
    sub = {**res, "probes": [p for p in res["probes"] if p["id"] in ids],
           "anomalies": [a for a in res["anomalies"] if a["id"] in ids]}
    ov = {i.split("OVERVIEW_", 1)[1] for i in ids if i.startswith("OVERVIEW_")}
    world = {"landmasses": {}}
    if ov:
        w = pickle.load(open(C.CACHE / "world_geometry.pkl", "rb"))
        world["landmasses"] = {k: v for k, v in w["landmasses"].items() if k in ov}
    shots = A.plan_shots(sub, F, lines, world)
    for s in shots:
        s["out"] = str(out / f"{s['id']}.png")
    for c in spec.get("custom") or []:
        shots.append({"kind": "custom", "id": c["name"], "out": str(out / f"{c['name']}.png"),
                      "loc": [float(v) for v in c["cam"]], "look": [float(v) for v in c["look"]],
                      "lens": float(c.get("lens", 35)), "res": list(A.PANEL)})
    found = {s["id"] for s in shots}
    missing = sorted(ids - found)
    if missing:
        print(f"[shots] unknown ids (not in the current QA report): {missing}", flush=True)
    if not shots:
        print("[shots] nothing to render", flush=True)
        return 2
    # sectors each shot can see: within max(900 m, 1.6 x camera distance) of the look point
    need = set()
    for s in shots:
        lx, ly = s["look"][0], s["look"][1]
        dist = math.dist(s["loc"][:2], s["look"][:2]) + abs(s["loc"][2] - s["look"][2])
        r = max(900.0, 1.6 * dist)
        for t in tiles:
            cx, cy = (t["ti"] + 0.5) * G.TILE, (t["tj"] + 0.5) * G.TILE
            if math.hypot(cx - lx, cy - ly) <= r + G.TILE * 0.71:
                need.add(t["name"])
    sel = [t for t in tiles if t["name"] in need]
    A.NPZ = out / "_npz"
    npz = A.build_npz(sel, res, log=lambda m: print(m, flush=True))
    job = {"tiles": npz, "shots": [{k: s[k] for k in ("out", "loc", "look", "lens", "res")} for s in shots]}
    jp = out / "_render_job.json"
    jp.write_text(json.dumps(job), encoding="utf-8")
    blender = spec.get("blender") or str(A.BLENDER)
    print(f"[shots] {len(shots)} shots over {len(sel)} sectors with {blender}", flush=True)
    r = subprocess.run([blender, "--background", "--factory-startup", "--python", str(A.SCRIPT), "--", "--job", str(jp)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    for ln in r.stdout.splitlines():
        if ln.startswith("[blender]") or "Error" in ln:
            print(ln, flush=True)
    if r.returncode != 0:
        print(r.stdout[-2000:] + r.stderr[-2000:], flush=True)
    shutil.rmtree(out / "_npz", ignore_errors=True)
    meta = [{k: s.get(k) for k in ("id", "kind", "aim", "loc", "look", "lens")} | {"png": Path(s["out"]).name,
                                                                                 "rendered": Path(s["out"]).is_file()}
            for s in shots]
    (out / "shots.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"[shots] rendered {sum(m['rendered'] for m in meta)}/{len(meta)}", flush=True)
    return 0 if r.returncode == 0 else r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
