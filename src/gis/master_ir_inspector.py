"""Write a lightweight browser inspector for the *actual* Master-IR GLBs.

This is deliberately a QA tool, not a new map renderer.  It streams the same
SLOD/LOD/HD files that go through the FiveM compiler, so a reviewer can inspect
the current city without starting FiveM or Blender.  SLOD is loaded for a broad
overview; individual tiles can then be promoted to LOD or HD.
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path
from typing import Any

from targets.fivem_gtav.compiler.compiled_collision_audit import read_ybn_root_bounds


DEFAULT_MASTER_IR = Path(r"D:\nyc-map-build\master_ir")
DEFAULT_RESOURCES = Path(r"D:\nyc-map-build\fivem_out\resources")
DEFAULT_GEOMETRY_REPORT = Path(r"D:\nyc-map-build\qa\geometry_audit.json")
DEFAULT_COLLISION_REPORT = Path(r"D:\nyc-map-build\qa\compiled_collision_audit.json")
DEFAULT_OUT_DIR = Path(r"D:\nyc-map-build\qa\master_ir_inspector")

# Pinned, MIT-licensed viewer dependencies.  They are written beside a QA
# report on D:, not bundled into any game target or Master IR artifact.  The
# original external-module imports left the inspector blank on machines where
# a browser blocks third-party module requests.
VIEWER_VENDOR_URLS: dict[str, str] = {
    "three.min.js": "https://cdn.jsdelivr.net/npm/three@0.147.0/build/three.min.js",
    "OrbitControls.js": "https://cdn.jsdelivr.net/npm/three@0.147.0/examples/js/controls/OrbitControls.js",
    "GLTFLoader.js": "https://cdn.jsdelivr.net/npm/three@0.147.0/examples/js/loaders/GLTFLoader.js",
}


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _stream_dir(resource_dir: Path) -> Path | None:
    for name in ("stream_enhanced", "stream"):
        candidate = resource_dir / name
        if candidate.is_dir():
            return candidate
    return None


def _relative_url(out_dir: Path, path: Path) -> str:
    """A browser URL relative to index.html, always using forward slashes."""
    return Path(__import__("os").path.relpath(path, out_dir)).as_posix()


def _issues_by_tile(report: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    output: dict[int, list[dict[str, Any]]] = {}
    for issue in report.get("issues", []):
        tile_id = issue.get("tile_id")
        if tile_id is not None:
            output.setdefault(int(tile_id), []).append({
                "severity": issue.get("severity", "warning"),
                "code": issue.get("code", "unknown"),
                "message": issue.get("message", ""),
            })
    return output


def build_inspector_manifest(
    master_ir_root: Path = DEFAULT_MASTER_IR,
    resources_root: Path = DEFAULT_RESOURCES,
    out_dir: Path = DEFAULT_OUT_DIR,
    geometry_report_path: Path = DEFAULT_GEOMETRY_REPORT,
    collision_report_path: Path = DEFAULT_COLLISION_REPORT,
) -> dict[str, Any]:
    """Build a serializable asset manifest, including deployed collision AABBs."""
    master_ir_root, resources_root, out_dir = Path(master_ir_root), Path(resources_root), Path(out_dir)
    source_issues = _issues_by_tile(_read_json(Path(geometry_report_path)))
    compiled_issues = _issues_by_tile(_read_json(Path(collision_report_path)))
    slices: list[dict[str, Any]] = []
    tiles: list[dict[str, Any]] = []

    for manifest_path in sorted(master_ir_root.glob("*/slice_manifest.json")):
        source = _read_json(manifest_path)
        slice_id = str(source.get("slice_id") or manifest_path.parent.name)
        stream_dir = _stream_dir(resources_root / f"city_map_{slice_id}")
        slice_entry = {
            "slice_id": slice_id,
            "deployed": stream_dir is not None,
            "cluster_origin": source.get("cluster_origin", [0, 0, 0]),
            "slod_glb": _relative_url(out_dir, manifest_path.parent / str((source.get("slod_block") or {}).get("glb", ""))),
        }
        slices.append(slice_entry)
        for source_tile in source.get("tiles", []):
            if not isinstance(source_tile, dict) or "tile_id" not in source_tile:
                continue
            tile_id = int(source_tile["tile_id"])
            collision_bounds = None
            if stream_dir is not None:
                ybn = stream_dir / f"block_{tile_id}_hd.ybn"
                if ybn.is_file():
                    try:
                        minimum, maximum, children = read_ybn_root_bounds(ybn)
                        if children:
                            collision_bounds = {"min": minimum, "max": maximum}
                    except (OSError, ValueError):
                        # A missing/corrupt box is already represented by the collision audit.
                        pass
            meta = _read_json(manifest_path.parent / str(source_tile.get("hd_meta", "")))
            sockets = []
            for socket in meta.get("prop_sockets", []):
                if not isinstance(socket, dict) or not socket.get("socket"):
                    continue
                try:
                    sockets.append({
                        "socket": str(socket["socket"]), "x": float(socket.get("x", 0)),
                        "y": float(socket.get("y", 0)), "z": float(socket.get("z", 0)),
                    })
                except (TypeError, ValueError):
                    continue
            tiles.append({
                "slice_id": slice_id,
                "tile_id": tile_id,
                "world_origin": source_tile.get("world_origin", [0, 0, 0]),
                "hd_glb": _relative_url(out_dir, manifest_path.parent / str(source_tile.get("hd_glb", ""))),
                "lod_glb": _relative_url(out_dir, manifest_path.parent / str(source_tile.get("lod_glb", ""))),
                "infra_span_count": int(source_tile.get("infra_span_count", 0)),
                "source_issues": source_issues.get(tile_id, []),
                "compiled_issues": compiled_issues.get(tile_id, []),
                "collision_bounds": collision_bounds,
                # Target props are deliberately not baked into Layer 2 GLBs.
                # These neutral markers expose their exact final placement without
                # copying any GTA V mesh or texture into the inspector.
                "prop_sockets": sockets,
            })

    slices.sort(key=lambda item: item["slice_id"])
    tiles.sort(key=lambda item: (item["slice_id"], item["tile_id"]))
    return {
        "schema_version": 1,
        "title": "Master-IR 3D QA Inspector",
        "notes": [
            "SLOD is an overview; promote a selected tile to LOD or HD before judging mesh quality.",
            "Yellow boxes are compiled FiveM collision root bounds, not rendered geometry.",
            "Red boxes identify source geometry audit errors; orange means warning-only.",
        ],
        "slices": slices,
        "tiles": tiles,
        "summary": {
            "slices": len(slices), "deployed_slices": sum(item["deployed"] for item in slices),
            "tiles": len(tiles), "infra_tiles": sum(item["infra_span_count"] > 0 for item in tiles),
            "source_error_tiles": sum(any(i["severity"] == "error" for i in item["source_issues"]) for item in tiles),
        },
    }


VIEWER_HTML = r'''<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Master-IR 3D QA Inspector</title>
<style>
html,body,#viewport{width:100%;height:100%;margin:0;overflow:hidden;background:#101216;color:#e8edf3;font:13px system-ui,sans-serif}canvas{display:block}.panel{position:fixed;z-index:2;background:#171b22e8;border:1px solid #3a4250;border-radius:7px;padding:10px;box-shadow:0 4px 18px #0008}.top{top:12px;left:12px;display:grid;gap:7px;max-width:360px}.bottom{bottom:12px;left:12px;max-width:520px}.right{top:12px;right:12px;max-width:280px}select,button,input{color:inherit;background:#252b35;border:1px solid #4b5665;border-radius:4px;padding:6px}button{cursor:pointer}button:hover{background:#354151}label{display:flex;gap:6px;align-items:center}.row{display:flex;gap:6px;flex-wrap:wrap}.muted{color:#a9b4c2}.bad{color:#ff8989}.warn{color:#ffc467}#status{white-space:pre-wrap;max-height:130px;overflow:auto}#help{line-height:1.45}.hidden{display:none!important}</style>
<div id="viewport"></div>
<section class="panel top"><strong>Master-IR 3D QA Inspector</strong><span class="muted" id="summary">Loading manifest…</span><select id="tile"><option>Loading tiles…</option></select><div class="row"><button id="focus">Focus tile</button><button id="lod">Load LOD</button><button id="hd">Load HD</button><button id="unload">Unload detail</button></div><div class="row"><label><input id="wire" type="checkbox"> wireframe</label><label><input id="audit" type="checkbox" checked> audit boxes</label><label><input id="collision" type="checkbox"> collision boxes</label><label><input id="props" type="checkbox" checked> prop markers</label></div></section>
<section class="panel right"><strong>Selection</strong><div id="selection" class="muted">No tile selected.</div></section>
<section class="panel bottom"><div id="status">Starting…</div><details><summary>How to inspect</summary><div id="help">Orbit: left drag. Pan: right drag. Zoom: wheel. This loads the actual Master-IR GLBs whether they are a candidate or deployed. The overview uses SLOD; select a tile and load HD before judging curves, joins, roofs, lots, or level changes. Send a screenshot and its tile ID for a precise repair pass.</div></details></section>
<script src="vendor/three.min.js"></script><script src="vendor/OrbitControls.js"></script><script src="vendor/GLTFLoader.js"></script>
<script>
const el=id=>document.getElementById(id), loader=new THREE.GLTFLoader(), world=new THREE.Group(), detail=new THREE.Group(), overlays=new THREE.Group(), propMarkers=new THREE.Group();
const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,2));renderer.setSize(innerWidth,innerHeight);renderer.outputEncoding=THREE.sRGBEncoding;el('viewport').append(renderer.domElement);
const scene=new THREE.Scene();scene.background=new THREE.Color(0x101216);scene.add(world,detail,overlays,propMarkers);scene.add(new THREE.HemisphereLight(0xc8dbff,0x283324,2.2));const sun=new THREE.DirectionalLight(0xffffff,1.7);sun.position.set(800,1400,700);scene.add(sun);const grid=new THREE.GridHelper(1400,28,0x354151,0x1f2730);scene.add(grid);
const camera=new THREE.PerspectiveCamera(55,innerWidth/innerHeight,.5,30000);camera.position.set(900,1000,900);const controls=new THREE.OrbitControls(camera,renderer.domElement);controls.enableDamping=true;controls.target.set(0,0,0);
let manifest, selected, currentDetail;const loadedSlod=[];const toThree=p=>new THREE.Vector3(+p[0],+p[2],-(+p[1]));const setStatus=s=>el('status').textContent=s;
function tileLabel(t){return `${t.slice_id} · tile ${t.tile_id}${t.infra_span_count?` · ${t.infra_span_count} infrastructure spans`:''}`}
function severity(t){return [...t.source_issues,...t.compiled_issues].some(x=>x.severity==='error')?'error':([...t.source_issues,...t.compiled_issues].length?'warning':'ok')}
function dispose(group){while(group.children.length){const o=group.children.pop();o.traverse(n=>{n.geometry?.dispose();if(n.material){for(const m of (Array.isArray(n.material)?n.material:[n.material]))m.dispose()}})}}
function showSelection(){if(!selected)return;const all=[...selected.source_issues,...selected.compiled_issues];el('selection').innerHTML=`<b>${tileLabel(selected)}</b><br>Origin: ${selected.world_origin.map(x=>Number(x).toFixed(1)).join(', ')}<br>Target props: ${selected.prop_sockets.length}<br>Audit: ${all.length?all.map(i=>`<span class="${i.severity==='error'?'bad':'warn'}">${i.code}</span>`).join(', '):'clear'}`;drawOverlays();drawProps()}
function drawOverlays(){dispose(overlays);if(!selected)return;const audit=el('audit').checked, collision=el('collision').checked, origin=toThree(selected.world_origin);if(audit&&severity(selected)!=='ok'){const color=severity(selected)==='error'?0xff5555:0xffa142;const box=new THREE.Box3().setFromCenterAndSize(origin,new THREE.Vector3(145,80,145));overlays.add(new THREE.Box3Helper(box,color))}if(collision&&selected.collision_bounds){const b=selected.collision_bounds,c=toThree([(b.min[0]+b.max[0])/2,(b.min[1]+b.max[1])/2,(b.min[2]+b.max[2])/2]),s=new THREE.Vector3(b.max[0]-b.min[0],b.max[2]-b.min[2],b.max[1]-b.min[1]);overlays.add(new THREE.Box3Helper(new THREE.Box3().setFromCenterAndSize(c,s),0xffdf52))}}
function drawProps(){dispose(propMarkers);if(!selected||!el('props').checked)return;for(const socket of selected.prop_sockets){const signal=socket.socket.includes('traffic_signal'),light=socket.socket.includes('light');const mat=new THREE.MeshBasicMaterial({color:signal?0xff4f4f:light?0xffdc52:0x74d4ff});const pin=new THREE.Mesh(signal?new THREE.ConeGeometry(2.2,8,8):new THREE.SphereGeometry(1.7,8,6),mat);pin.position.copy(toThree([+selected.world_origin[0]+socket.x,+selected.world_origin[1]+socket.y,+selected.world_origin[2]+socket.z+(signal?4:1.7)]));pin.userData.socket=socket.socket;propMarkers.add(pin)}}
function applyWire(group){group.traverse(o=>{if(o.isMesh)for(const m of (Array.isArray(o.material)?o.material:[o.material]))m.wireframe=el('wire').checked})}
function load(url, group, label){setStatus(`Loading ${label}…`);return new Promise((resolve,reject)=>loader.load(url,g=>{group.add(g.scene);applyWire(g.scene);setStatus(`${label} loaded.`);resolve(g.scene)},undefined,e=>{setStatus(`Could not load ${label}: ${e.message||e}`);reject(e)}))}
async function loadDetail(kind){if(!selected)return;dispose(detail);currentDetail=kind;try{const model=await load(selected[kind+'_glb'],detail,`${kind.toUpperCase()} for ${tileLabel(selected)}`);model.position.copy(toThree(selected.world_origin));}catch(e){console.error(e)}}
function focus(){if(!selected)return;const p=toThree(selected.world_origin);controls.target.copy(p);camera.position.copy(p).add(new THREE.Vector3(180,150,180));controls.update();showSelection()}
async function start(){manifest=await fetch('inspector_manifest.json').then(r=>{if(!r.ok)throw Error(r.statusText);return r.json()});el('summary').textContent=`${manifest.summary.deployed_slices} deployed · ${manifest.summary.slices-manifest.summary.deployed_slices} candidate clusters · ${manifest.summary.tiles} tiles`;const select=el('tile');select.innerHTML='';for(const t of manifest.tiles){const slice=manifest.slices.find(s=>s.slice_id===t.slice_id),o=document.createElement('option');o.value=`${t.slice_id}/${t.tile_id}`;o.textContent=tileLabel(t)+(slice?.deployed?'':' · candidate');if(severity(t)==='error')o.textContent+=' ⚠';select.append(o)}selected=manifest.tiles.find(t=>`${t.slice_id}/${t.tile_id}`===select.value);showSelection();setStatus('Loading Master-IR SLOD overview…');for(const s of manifest.slices){try{const m=await load(s.slod_glb,world,`SLOD ${s.slice_id}${s.deployed?'':' (candidate)'}`);m.position.copy(toThree(s.cluster_origin));loadedSlod.push(m)}catch(e){console.error(e)}}setStatus('Overview ready. Select a tile, focus it, then load HD.');}
el('tile').onchange=e=>{selected=manifest.tiles.find(t=>`${t.slice_id}/${t.tile_id}`===e.target.value);showSelection()};el('focus').onclick=focus;el('lod').onclick=()=>loadDetail('lod');el('hd').onclick=()=>loadDetail('hd');el('unload').onclick=()=>{dispose(detail);setStatus('Detail mesh unloaded; SLOD overview remains.')};el('wire').onchange=()=>{applyWire(world);applyWire(detail)};el('audit').onchange=drawOverlays;el('collision').onchange=drawOverlays;el('props').onchange=drawProps;addEventListener('resize',()=>{camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();renderer.setSize(innerWidth,innerHeight)});(function animate(){requestAnimationFrame(animate);controls.update();renderer.render(scene,camera)})();start().catch(e=>setStatus(`Inspector setup failed: ${e.message}`));
</script>'''


def _vendor_viewer_assets(out_dir: Path) -> None:
    """Install pinned browser-only viewer code locally beside a QA report."""
    vendor_dir = out_dir / "vendor"
    vendor_dir.mkdir(parents=True, exist_ok=True)
    for name, url in VIEWER_VENDOR_URLS.items():
        target = vendor_dir / name
        if target.is_file() and target.stat().st_size > 1000:
            continue
        temp = target.with_suffix(target.suffix + ".partial")
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                data = response.read()
        except OSError as exc:
            raise RuntimeError(f"unable to stage local inspector dependency {name}: {exc}") from exc
        if len(data) <= 1000:
            raise RuntimeError(f"viewer dependency {name} download was unexpectedly small")
        temp.write_bytes(data)
        temp.replace(target)


def write_master_ir_inspector(**kwargs: Any) -> dict[str, Any]:
    """Write index.html and its matching manifest; return the manifest."""
    out_dir = Path(kwargs.get("out_dir", DEFAULT_OUT_DIR))
    vendor_assets = bool(kwargs.pop("vendor_assets", False))
    manifest = build_inspector_manifest(**kwargs)
    out_dir.mkdir(parents=True, exist_ok=True)
    if vendor_assets:
        _vendor_viewer_assets(out_dir)
    (out_dir / "inspector_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (out_dir / "index.html").write_text(VIEWER_HTML, encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Write a browser inspector for current Master-IR GLBs.")
    parser.add_argument("--master-ir", type=Path, default=DEFAULT_MASTER_IR)
    parser.add_argument("--resources", type=Path, default=DEFAULT_RESOURCES)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--geometry-report", type=Path, default=DEFAULT_GEOMETRY_REPORT)
    parser.add_argument("--collision-report", type=Path, default=DEFAULT_COLLISION_REPORT)
    parser.add_argument("--no-vendor-assets", action="store_true",
                        help="Do not download the pinned local browser viewer dependencies.")
    args = parser.parse_args()
    manifest = write_master_ir_inspector(master_ir_root=args.master_ir, resources_root=args.resources, out_dir=args.out_dir,
                                         geometry_report_path=args.geometry_report, collision_report_path=args.collision_report,
                                         vendor_assets=not args.no_vendor_assets)
    print(json.dumps({"out_dir": str(args.out_dir), **manifest["summary"]}, sort_keys=True))


if __name__ == "__main__":
    main()
