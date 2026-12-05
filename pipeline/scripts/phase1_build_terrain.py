r"""Phase 1 citywide terrain build: master heightfield -> 512 m sectors -> CodeWalker XML -> Legacy + Gen9 binaries
-> reload/dump -> exhaustive QA of the compiled meshes.

    python -B pipeline/scripts/phase1_build_terrain.py [--stages master,mesh,compile,qa] [--eps 0.12]

Outputs under D:\nyc-map-build\atlas\phase1_terrain\:
    xml\                     CodeWalker XML + DDS (intermediate)
    stream\                  Legacy ydr / ybn / ytyp / ymap / ytd + water.xml + fxmanifest.lua
    stream_enhanced\         Gen9 copies + water.xml + fxmanifest.lua
    qa\phase1_codewalker_report.json, qa\phase1_terrain_qa_report.json, qa\fields.npz
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import phase1_grid as G  # noqa: E402
from src.gis import phase1_terrain_compiler as C  # noqa: E402
from src.gis import phase1_terrain_mesh as PM  # noqa: E402

OUT = Path(r"D:\nyc-map-build\atlas\phase1_terrain")
XML = OUT / "xml"
QA = OUT / "qa"
CWC = Path(r"D:\nyc-map-build\tools\CodeWalker\CodeWalker\cw_compile.exe")
DUMP = C.CACHE / "dump"
FIELDS = ("Z", "owner", "force", "B", "d_in", "wall", "wf_surface")
_F = None


def _init():
    global _F
    _F = {k: np.load(C.MASTER / f"{k}.npy", mmap_mode="r") for k in FIELDS}


def _tile_input_hash(ti: int, tj: int, eps: float, code_hash: str) -> str:
    import hashlib

    rs, cs = G.tile_slice(ti, tj)
    mr, mc = G.tile_slice(ti, tj, margin=33)
    h = hashlib.sha1()
    h.update(f"{code_hash}:{eps:.6f}:{ti}:{tj}".encode("ascii"))
    h.update(np.ascontiguousarray(_F["Z"][mr, mc]).view(np.uint8))
    for k in ("owner", "force", "B", "d_in", "wall", "wf_surface"):
        h.update(np.ascontiguousarray(_F[k][rs, cs]).view(np.uint8))
    return h.hexdigest()


def _mesh_one(args):
    ti, tj, eps, code_hash, prev = args
    rs, cs = G.tile_slice(ti, tj)
    if not (_F["owner"][rs, cs] > 0).any():
        return None
    name = G.tile_name(ti, tj)
    th = _tile_input_hash(ti, tj, eps, code_hash)
    if (prev is not None and prev.get("hash") == th
            and all((XML / f"{name}.{ext}.xml").is_file() for ext in ("ydr", "ybn", "ymap"))):
        return th, prev["summary"], True
    m = PM.tile_mesh(ti, tj, _F, eps)
    if m is None:
        return None
    parts = PM.drawable_parts(m)
    used = [s for s in PM.MATS if any(p["surface"] == s for p in parts)]
    (XML / f"{m['name']}.ydr.xml").write_text(PM.ydr_xml(m["name"], parts, used), encoding="utf-8")
    cparts = PM.collision_parts(m)
    (XML / f"{m['name']}.ybn.xml").write_text(PM.CW.ybn_xml(cparts), encoding="utf-8")
    b = PM.CW.bounds_of([p["V"] for p in parts])
    arch = {"name": m["name"], "bounds": b, "lodDist": PM.LOD_DIST}
    (XML / f"{m['name']}.ymap.xml").write_text(PM.ymap_xml(m["name"], arch, m["origin"]), encoding="utf-8")
    summ = {"name": m["name"], "ti": ti, "tj": tj, "origin": list(m["origin"]),
            "welded_vertices": int(len(m["V"])), "triangles": int(len(m["T"])),
            "render_vertices": int(sum(len(p["V"]) for p in parts)), "geometries": len(parts),
            "max_geometry_tris": int(max(len(p["I"]) for p in parts)),
            "max_geometry_verts": int(max(len(p["V"]) for p in parts)),
            "collision_children": len(cparts), "collision_tris": int(sum(len(p["I"]) for p in cparts)),
            "max_child_tris": int(max(len(p["I"]) for p in cparts)),
            "max_child_verts": int(max(len(p["V"]) for p in cparts)),
            "materials": {s: int((m["M"] == i).sum()) for i, s in enumerate(PM.MATS) if (m["M"] == i).any()},
            "ao_min": round(float(m["AO"].min()), 3), "ao_mean": round(float(m["AO"].mean()), 3),
            "arch": {"name": m["name"], "min": b["min"].tolist(), "max": b["max"].tolist(),
                     "center": b["center"].tolist(), "radius": b["radius"]}}
    return th, summ, False


def stage_mesh(eps, log):
    import hashlib

    XML.mkdir(parents=True, exist_ok=True)
    code_hash = hashlib.sha1(Path(PM.__file__).read_bytes()).hexdigest()
    mf = C.CACHE / "mesh_manifest.json"
    prev_man = json.loads(mf.read_text(encoding="utf-8")) if mf.is_file() else {}
    jobs = [(ti, tj, eps, code_hash, prev_man.get(G.tile_name(ti, tj))) for ti in G.TI for tj in G.TJ]
    tiles = []
    new_man = {}
    reused = 0
    with ProcessPoolExecutor(max_workers=2, initializer=_init) as ex:
        for res in ex.map(_mesh_one, jobs):
            if res is not None:
                th, s, hit = res
                tiles.append(s)
                new_man[s["name"]] = {"hash": th, "summary": s}
                if hit:
                    reused += 1
                else:
                    log(f"  {s['name']}: {s['triangles']} tris, {s['welded_vertices']} welded verts, {s['geometries']} geoms, "
                        f"{s['collision_children']} coll children")
    keep_names = {t["name"] for t in tiles}
    for old in XML.glob("rome_terr_*.xml"):
        sec = old.name.split(".", 1)[0]
        if sec not in keep_names:
            old.unlink()
    mf.write_text(json.dumps(new_man), encoding="utf-8")
    archs = [{"name": t["name"], "lodDist": PM.LOD_DIST,
              "bounds": {k: np.asarray(v) if k != "radius" else v for k, v in t["arch"].items()}} for t in tiles]
    (XML / f"{PM.YTYP}.ytyp.xml").write_text(PM.ytyp_xml(archs), encoding="utf-8")
    txd = PM.write_txd(XML)
    QA.mkdir(parents=True, exist_ok=True)
    (C.CACHE / "tiles.json").write_text(json.dumps({"eps": eps, "tiles": tiles, "txd": txd}, indent=1), encoding="utf-8")
    log(f"mesh: {len(tiles)} sectors ({len(tiles) - reused} rebuilt, {reused} cached), {sum(t['triangles'] for t in tiles)} tris")


def _xml_hashes() -> dict[str, str]:
    import hashlib

    aux = hashlib.sha1()
    for f in sorted(XML.iterdir()):
        if f.is_file() and not f.name.endswith(".xml"):
            aux.update(f.name.encode())
            aux.update(f.read_bytes())
    out = {}
    for f in sorted(XML.glob("*.xml")):
        h = hashlib.sha1(f.read_bytes())
        if f.name.endswith(".ytd.xml"):
            h.update(aux.digest())
        out[f.name] = h.hexdigest()
    return out


def stage_compile(log):
    """Incremental, parallel CodeWalker compile: a per-target binary cache (CACHE/cw_bin/<target>) keyed by the
    hash of each XML; only new or changed XML is compiled, Legacy and Gen9 run side by side (2 processes), and the
    stream folders + reports are assembled from the cache."""
    hashes = _xml_hashes()
    targets = (("legacy", "stream", []), ("gen9", "stream_enhanced", ["--gen9"]))
    jobs = {}
    t0 = time.time()
    for target, sub, flag in targets:
        cdir = C.CACHE / "cw_bin" / target
        cdir.mkdir(parents=True, exist_ok=True)
        mf = cdir / "manifest.json"
        man = json.loads(mf.read_text(encoding="utf-8")) if mf.is_file() else {}
        todo = [n for n, h in hashes.items() if man.get(n, {}).get("hash") != h
                or not (cdir / man[n].get("binary", "?")).is_file()]
        delta = C.CACHE / "cw_delta" / target
        if delta.exists():
            shutil.rmtree(delta)
        delta.mkdir(parents=True)
        for n in todo:
            shutil.copy2(XML / n, delta / n)
        if todo:
            for f in XML.iterdir():
                if f.is_file() and not f.name.endswith(".xml"):
                    shutil.copy2(f, delta / f.name)
        tmp = C.CACHE / "cw_delta" / f"{target}_out"
        if tmp.exists():
            shutil.rmtree(tmp)
        rp = C.CACHE / f"cw_{target}_delta.json"
        proc = None
        if todo:
            proc = subprocess.Popen([str(CWC), "compile", str(delta), str(tmp), str(rp), *flag],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        jobs[target] = (sub, cdir, mf, man, todo, tmp, rp, proc)
        log(f"  cw_compile {target}: {len(todo)}/{len(hashes)} XML changed")
    reports = {}
    for target, (sub, cdir, mf, man, todo, tmp, rp, proc) in jobs.items():
        if proc is not None:
            outp, _ = proc.communicate()
            log(f"  cw_compile {target}: exit {proc.returncode} in {time.time() - t0:.0f}s")
            if proc.returncode not in (0, 1):
                log(outp[-3000:])
            rep = json.loads(rp.read_text(encoding="utf-8"))
            by_xml = {f["xml"]: f for f in rep.get("files", [])}
            for n in todo:
                f = by_xml.get(n)
                if f is None:
                    man.pop(n, None)
                    continue
                if (tmp / f["binary"]).is_file():
                    (tmp / f["binary"]).replace(cdir / f["binary"])
                man[n] = {"hash": hashes[n], "binary": f["binary"], "report": f}
        for n in [n for n in man if n not in hashes]:          # sectors that no longer exist
            b = cdir / man[n].get("binary", "?")
            if b.is_file():
                b.unlink()
            man.pop(n)
        mf.write_text(json.dumps(man), encoding="utf-8")
        files = [man[n]["report"] for n in sorted(man)]
        rep = {"tool": "cw_compile", "target": target, "xml_dir": str(XML), "files": files,
               "ok": all(f.get("ok") for f in files), "incremental": {"compiled": len(todo), "reused": len(files) - len(todo)}}
        (C.CACHE / f"cw_{target}.json").write_text(json.dumps(rep), encoding="utf-8")
        reports[target] = rep
        out = OUT / sub
        if out.exists():
            shutil.rmtree(out)
        st = out / "stream"
        st.mkdir(parents=True)
        for n in sorted(man):
            shutil.copy2(cdir / man[n]["binary"], st / man[n]["binary"])
        x0, y0 = G.X0, G.Y0
        x1, y1 = G.X0 + G.NX - 1, G.Y0 + G.NY - 1
        (out / "water.xml").write_text(PM.water_xml((x0, y0, x1, y1)), encoding="utf-8")
        (out / "fxmanifest.lua").write_text(PM.FXMANIFEST.format(target="Legacy" if target == "legacy" else "Gen9 / Enhanced"),
                                            encoding="utf-8")
    # dumps (incremental + parallel legacy/gen9: reload only changed binaries through CodeWalker)
    from concurrent.futures import ThreadPoolExecutor

    def _dump_target(target_sub):
        target, sub = target_sub
        d = DUMP / target
        d.mkdir(parents=True, exist_ok=True)
        dmf = d / "dump_manifest.json"
        dman = json.loads(dmf.read_text(encoding="utf-8")) if dmf.is_file() else {}
        bins = sorted((OUT / sub / "stream").glob("rome_terr_*.y[db][rn]"))
        keep_b = {p.name for p in bins}
        for old in d.glob("*.bin"):
            if old.name[:-4] not in keep_b:
                old.unlink()
        todo_b = [p for p in bins if dman.get(p.name) != hashes.get(p.name + ".xml")
                  or not (d / f"{p.name}.bin").is_file()]
        flag = ["--gen9"] if target == "gen9" else []
        for k in range(0, len(todo_b), 40):
            r = subprocess.run([str(CWC), "dump", *(str(p) for p in todo_b[k:k + 40]), str(d), *flag],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(r.stdout[-1500:] + r.stderr[-1500:])
        new_dman = {p.name: hashes.get(p.name + ".xml") for p in bins}
        dmf.write_text(json.dumps(new_dman), encoding="utf-8")
        return target, len(todo_b), len(bins)

    with ThreadPoolExecutor(max_workers=2) as tex:
        dres = list(tex.map(_dump_target, (("legacy", "stream"), ("gen9", "stream_enhanced"))))
    log("  dumps written: " + ", ".join(f"{t} {nd}/{nb} redumped" for t, nd, nb in dres))
    return reports


def codewalker_report(reports, log):
    tiles = json.loads((C.CACHE / "tiles.json").read_text(encoding="utf-8"))
    from src.gis import phase1_terrain_qa as Q

    out = {"tool": reports["legacy"].get("tool"), "targets": {}, "tiles": len(tiles["tiles"])}
    allok = True
    for target, rep in reports.items():
        files = rep.get("files", [])
        f_ok = all(f.get("ok") for f in files)
        ydr = [f for f in files if f["binary"].endswith(".ydr")]
        ybn = [f for f in files if f["binary"].endswith(".ybn")]
        ymap = [f for f in files if f["binary"].endswith(".ymap")]
        checks = {
            "all_files_ok": f_ok,
            "files": len(files),
            "ydr": len(ydr), "ybn": len(ybn), "ymap": len(ymap),
            "nan_vertices": int(sum(f.get("nan_vertices", 0) for f in ydr)),
            "max_geometry_vertices": int(max([f.get("max_geometry_vertices", 0) for f in ydr] or [0])),
            "max_geometry_indices": int(max([f.get("max_geometry_indices", 0) for f in ydr] or [0])),
            "degenerate_collision_tris": int(sum(f.get("degenerate_triangles", 0) for f in ybn)),
            "bvh_children": int(sum(len(f.get("children", [])) for f in ybn)),
            "bvh_full_leaf_coverage": all(c["bvh_covered_polys"] == c["polygons"] for f in ybn for c in f.get("children", [])),
            "max_bvh_child_tris": int(max([c["polygons"] for f in ybn for c in f.get("children", [])] or [0])),
            "ymap_extents_ok": all(e.get("inside_entities_extents") and e.get("inside_streaming_extents")
                                   for f in ymap for e in f.get("entity_list", [])),
            "errors": [(f["binary"], f["errors"]) for f in files if f.get("errors")][:20],
        }
        stream = OUT / ("stream" if target == "legacy" else "stream_enhanced")
        sizes = {}
        for f in sorted((stream / "stream").iterdir()):
            sizes.setdefault(f.suffix, 0)
            sizes[f.suffix] += f.stat().st_size
        checks["stream_bytes_by_type"] = sizes
        checks["stream_bytes_total"] = int(sum(sizes.values()))
        checks["water_xml"] = (stream / "water.xml").is_file()
        ok = (f_ok and checks["nan_vertices"] == 0 and checks["max_geometry_vertices"] < 65535
              and checks["degenerate_collision_tris"] == 0 and checks["bvh_full_leaf_coverage"] and checks["ymap_extents_ok"])
        checks["ok"] = bool(ok)
        allok &= ok
        out["targets"][target] = checks
    # gen9 vs legacy: reloaded geometry must be identical
    worst = 0.0
    for t in tiles["tiles"]:
        for ext in ("ydr", "ybn"):
            _, a = Q.read_dump(DUMP / "legacy" / f"{t['name']}.{ext}.bin")
            _, b = Q.read_dump(DUMP / "gen9" / f"{t['name']}.{ext}.bin")
            Va, _, _ = Q.merged(a)
            Vb, _, _ = Q.merged(b)
            if Va.shape != Vb.shape:
                worst = float("inf")
            else:
                worst = max(worst, float(np.abs(Va - Vb).max()))
    out["gen9_vs_legacy_max_vertex_diff_m"] = worst
    out["mesh_summary"] = {
        "sectors": len(tiles["tiles"]), "eps_m": tiles["eps"],
        "triangles": int(sum(t["triangles"] for t in tiles["tiles"])),
        "welded_vertices": int(sum(t["welded_vertices"] for t in tiles["tiles"])),
        "render_vertices": int(sum(t["render_vertices"] for t in tiles["tiles"])),
        "geometries": int(sum(t["geometries"] for t in tiles["tiles"])),
        "max_geometry_tris": int(max(t["max_geometry_tris"] for t in tiles["tiles"])),
        "max_geometry_verts": int(max(t["max_geometry_verts"] for t in tiles["tiles"])),
        "collision_tris": int(sum(t["collision_tris"] for t in tiles["tiles"])),
        "max_bvh_child_tris": int(max(t["max_child_tris"] for t in tiles["tiles"])),
        "max_bvh_child_verts": int(max(t["max_child_verts"] for t in tiles["tiles"])),
        "ao_min": min(t["ao_min"] for t in tiles["tiles"]),
        "materials": {m: int(sum(t["materials"].get(m, 0) for t in tiles["tiles"])) for m in PM.MATS},
        "texture_dictionary": tiles["txd"]}
    out["ok"] = bool(allok and worst < 1e-4)
    out["per_tile"] = [{k: t[k] for k in t if k != "arch"} for t in tiles["tiles"]]
    QA.mkdir(parents=True, exist_ok=True)
    (QA / "phase1_codewalker_report.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    log(f"  codewalker report ok={out['ok']} legacy={out['targets']['legacy']['ok']} gen9={out['targets']['gen9']['ok']}")
    return out


def stage_qa(log):
    from src.gis import phase1_terrain_qa as Q

    tiles = json.loads((C.CACHE / "tiles.json").read_text(encoding="utf-8"))["tiles"]
    F, lines = Q.load_master()
    Zd, Zc, border = Q.compiled_rasters(DUMP / "legacy", tiles, log=log)
    cracks = Q.tile_cracks(border, log=log)
    res = Q.scan(Zd, Zc, F, lines, cracks, log=log)
    fields = res.pop("_fields")
    res["tiles"] = len(tiles)
    res["thresholds"] = Q.TH
    (QA / "phase1_terrain_qa_report.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    np.savez_compressed(C.CACHE / "qa_fields.npz", Zm=fields["Zm"].astype(np.float32), slope=fields["slope"],
                        **{f"v_{k}": v for k, v in fields["viol"].items()})
    sc = res["scorecard"]
    log("  scorecard: " + ", ".join(f"{k} {v['compiler_failures']}F/{v['real_geology']}G" for k, v in sc.items()))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="master,mesh,compile,qa")
    ap.add_argument("--eps", type=float, default=PM.EPS)
    ap.add_argument("--resume-compose", action="store_true", help="reuse the saved per-piece + seam stage")
    a = ap.parse_args()
    t0 = time.time()

    def log(m):
        print(f"[{time.time() - t0:7.1f}s] {m}", flush=True)

    st = a.stages.split(",")
    if "master" in st:
        C.compile_master(log=log, resume_compose=a.resume_compose)
    if "mesh" in st:
        stage_mesh(a.eps, log)
    if "compile" in st:
        reps = stage_compile(log)
        codewalker_report(reps, log)
    if "qa" in st:
        stage_qa(log)
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
