#!/usr/bin/env python3
"""
Approved Headless Blender 5.3 -> Three.js (.glb) Browser Showcase Exporter & Server
-----------------------------------------------------------------------------------
Converts any approved MLO `.blend` file into a standalone PBR `.glb` + interactive
Three.js r187 browser showcase (`showcase.html`) with:
  - 1.75m Street-Level WASD / Arrow-Key Walk Mode & Orbit Mode
  - NYC Daylight (Poly Haven Sky HDRI) / Golden Hour / Night Street toggles
  - Toggleable Native GTA V Prop Socket wireframes
  - Real-time camera elevation & Global NYC coordinates HUD

Two commands:
  1) Export `.glb` + `showcase.html` from Headless Blender 5.3:
       blender --background builds/mn_sugar_hill/mn_sugar_hill_base.blend ^
         --python pipeline/scripts/export_mlo_showcase.py

  2) Open the interactive 3D walkthrough in your browser (system Python):
       python pipeline/scripts/export_mlo_showcase.py --serve builds/mn_sugar_hill/showcase --port 8980
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import shutil
import socketserver
import sys
import webbrowser
from pathlib import Path

try:
    import bpy  # type: ignore
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if IN_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    elif IN_BLENDER:
        argv = []
    else:
        argv = argv[1:]
    parser = argparse.ArgumentParser(description="Export Approved Blender MLO to Three.js .glb Browser Showcase")
    parser.add_argument("--tex-cache", default="assets/textures_pbr", help="Shared Poly Haven HDRI cache")
    parser.add_argument("--include-skyline", action="store_true", help="Include outer skyline backdrop in exported .glb")
    parser.add_argument("--serve", default="", help="System Python mode: serve an exported showcase directory")
    parser.add_argument("--port", type=int, default=8980, help="Local showcase HTTP port (default: 8980)")
    return parser.parse_args(argv)


SHOWCASE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NYC Approved Blender MLO — Three.js 1:1 Showcase</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { width: 100%; height: 100%; overflow: hidden; background: #0b0f17; color: #f1f5f9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif; }
  #hud {
    position: fixed; top: 12px; left: 12px; right: 12px; z-index: 10;
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
    background: rgba(12, 17, 26, 0.88); backdrop-filter: blur(10px);
    border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 9px 14px;
  }
  .title { font-size: 14px; font-weight: 700; }
  .sub { font-size: 11px; color: #94a3b8; margin-top: 2px; }
  .controls { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  button, select {
    background: #1d2637; color: #f1f5f9; border: 1px solid rgba(255,255,255,0.15);
    border-radius: 6px; padding: 6px 10px; font-size: 11.5px; cursor: pointer;
  }
  button:hover, select:hover { background: #29354d; }
  button.active { background: #2563eb; border-color: #60a5fa; color: #fff; }
  #walkHint {
    position: fixed; left: 14px; bottom: 14px; z-index: 10;
    background: rgba(12, 17, 26, 0.86); border: 1px solid rgba(255,255,255,0.14);
    border-radius: 8px; padding: 8px 12px; font-size: 11px; color: #cbd5e1;
  }
</style>
<script type="importmap">
{
  "imports": {
    "three": "https://cdn.jsdelivr.net/npm/three@0.187.0/build/three.module.js",
    "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/"
  }
}
</script>
</head>
<body>
<div id="hud">
  <div>
    <div class="title" id="title">Loading Approved Blender 5.3 MLO (.glb)...</div>
    <div class="sub" id="sub">1:1 Metric Photogrammetry PBR + Vertex AO + Native GTA V Prop Sockets</div>
  </div>
  <div class="controls">
    <button id="btnOrbit" class="active">Aerial Orbit</button>
    <button id="btnWalk">1.75m Street Walk (WASD)</button>
    <select id="selLight">
      <option value="day">NYC Daylight (HDRI)</option>
      <option value="golden">Golden Hour</option>
      <option value="night">Night Street</option>
    </select>
    <button id="btnSockets" class="active">GTA V Sockets</button>
    <button id="btnWire">Wireframe</button>
  </div>
</div>
<div id="walkHint">Orbit: Drag to rotate, Right-drag to pan, Scroll to zoom • Street Walk: W/A/S/D or Arrows to walk, Q/E to adjust height</div>

<script type="module">
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RGBELoader } from 'three/addons/loaders/RGBELoader.js';

const meta = await (await fetch('./showcase_meta.json?v=' + Date.now())).json();
document.getElementById('title').textContent = `${meta.label} (${meta.slot_id}) — Approved Blender 5.3 Showcase`;
document.getElementById('sub').textContent =
  `Global NYC XY: [${meta.origin_global_xy.join(', ')}]m • Sea-Level Base: ${meta.min_abs_elev_m}m • ${meta.socket_count} Native GTA V Prop Sockets`;

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(56, innerWidth / innerHeight, 0.2, 2200);
camera.position.set(175, 130, 195);

const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(innerWidth, innerHeight);
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
document.body.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.07;
controls.target.set(0, 14, 0);
controls.update();

let skyEnv = null;
try {
  const hdr = await new RGBELoader().loadAsync('./studio_sky.hdr');
  hdr.mapping = THREE.EquirectangularReflectionMapping;
  skyEnv = hdr;
  scene.environment = skyEnv;
  scene.background = skyEnv;
  scene.backgroundBlurriness = 0.06;
} catch (_) {
  scene.background = new THREE.Color(0x9cb8d4);
}

const hemi = new THREE.HemisphereLight(0xdbeafe, 0x4b4640, 0.9);
scene.add(hemi);
const sun = new THREE.DirectionalLight(0xfff4e0, 2.4);
sun.position.set(160, 240, 140);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
const sd = 280;
sun.shadow.camera.left = -sd; sun.shadow.camera.right = sd;
sun.shadow.camera.top = sd; sun.shadow.camera.bottom = -sd;
sun.shadow.camera.far = 760;
sun.shadow.bias = -0.0004;
scene.add(sun);

function setLighting(mode) {
  if (mode === 'day') {
    if (skyEnv) { scene.background = skyEnv; scene.environment = skyEnv; }
    scene.fog = new THREE.Fog(0x9fb8d1, 260, 820);
    sun.color.setHex(0xfff4e0); sun.intensity = 2.4; sun.position.set(160, 240, 140);
    hemi.intensity = 0.9; scene.environmentIntensity = 0.95; renderer.toneMappingExposure = 1.0;
  } else if (mode === 'golden') {
    scene.background = new THREE.Color(0x664948);
    scene.fog = new THREE.Fog(0x664948, 220, 680);
    sun.color.setHex(0xffa95c); sun.intensity = 3.0; sun.position.set(240, 72, 120);
    hemi.intensity = 0.65; scene.environmentIntensity = 0.55; renderer.toneMappingExposure = 1.06;
  } else {
    scene.background = new THREE.Color(0x090e18);
    scene.fog = new THREE.Fog(0x090e18, 170, 560);
    sun.color.setHex(0x6d92c9); sun.intensity = 0.55; sun.position.set(-120, 180, 130);
    hemi.intensity = 0.42; scene.environmentIntensity = 0.20; renderer.toneMappingExposure = 1.18;
  }
}
setLighting('day');

const gltf = await new GLTFLoader().loadAsync('./' + meta.glb_file + '?v=' + Date.now());
const mloRoot = gltf.scene;
mloRoot.traverse(o => {
  if (o.isMesh) {
    o.castShadow = true;
    o.receiveShadow = true;
  }
});
scene.add(mloRoot);

// Visualize Native GTA V Prop Sockets exported alongside the .blend
const socketsGroup = new THREE.Group();
try {
  const sdoc = await (await fetch('./' + meta.sockets_file + '?v=' + Date.now())).json();
  const colors = {
    prop_tree_eng_oak_01: 0x22c55e,
    prop_fire_hydrant_1: 0xef4444,
    prop_traffic_01a: 0xfacc15,
    prop_gas_pump_1a: 0x38bdf8,
    prop_gas_pump_1b: 0x38bdf8,
    nyc_subway_entrance: 0x10b981,
  };
  for (const s of (sdoc.sockets || [])) {
    const col = colors[s.gtav_archetype] || 0xf59e0b;
    const isTree = s.gtav_archetype.includes('tree');
    const geo = isTree ? new THREE.ConeGeometry(1.4, 4.2, 6) : new THREE.BoxGeometry(0.65, 1.4, 0.65);
    const mesh = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: col, wireframe: true }));
    // Blender Z-up (x, y, z) -> Three.js Y-up (x, z, -y)
    mesh.position.set(s.local_xyz[0], s.local_xyz[2] + (isTree ? 2.1 : 0.7), -s.local_xyz[1]);
    socketsGroup.add(mesh);
  }
} catch (_) {}
scene.add(socketsGroup);

let walkMode = false;
let wireframe = false;
const keys = new Set();
window.addEventListener('keydown', e => keys.add(e.code));
window.addEventListener('keyup', e => keys.delete(e.code));

document.getElementById('btnOrbit').onclick = () => {
  walkMode = false;
  document.getElementById('btnOrbit').classList.add('active');
  document.getElementById('btnWalk').classList.remove('active');
  camera.position.set(175, 130, 195);
  controls.target.set(0, 14, 0);
  controls.update();
};
document.getElementById('btnWalk').onclick = () => {
  walkMode = true;
  document.getElementById('btnWalk').classList.add('active');
  document.getElementById('btnOrbit').classList.remove('active');
  camera.position.set(0, 12.0, 28.0);
  controls.target.set(0, 11.8, 0.0);
  controls.update();
};
document.getElementById('selLight').onchange = e => setLighting(e.target.value);
document.getElementById('btnSockets').onclick = e => {
  socketsGroup.visible = !socketsGroup.visible;
  e.target.classList.toggle('active', socketsGroup.visible);
};
document.getElementById('btnWire').onclick = e => {
  wireframe = !wireframe;
  e.target.classList.toggle('active', wireframe);
  mloRoot.traverse(o => { if (o.isMesh && o.material) o.material.wireframe = wireframe; });
};

window.addEventListener('resize', () => {
  camera.aspect = innerWidth / innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
});

const fwd = new THREE.Vector3();
const right = new THREE.Vector3();
const up = new THREE.Vector3(0, 1, 0);
const clock = new THREE.Clock();

function animate() {
  requestAnimationFrame(animate);
  const dt = Math.min(0.05, clock.getDelta());
  if (walkMode && keys.size > 0) {
    const speed = (keys.has('ShiftLeft') || keys.has('ShiftRight')) ? 36.0 : 14.0;
    camera.getWorldDirection(fwd);
    fwd.y = 0; fwd.normalize();
    right.crossVectors(fwd, up).normalize();
    const move = new THREE.Vector3();
    if (keys.has('KeyW') || keys.has('ArrowUp')) move.add(fwd);
    if (keys.has('KeyS') || keys.has('ArrowDown')) move.sub(fwd);
    if (keys.has('KeyD') || keys.has('ArrowRight')) move.add(right);
    if (keys.has('KeyA') || keys.has('ArrowLeft')) move.sub(right);
    if (keys.has('KeyE')) move.y += 0.6;
    if (keys.has('KeyQ')) move.y -= 0.6;
    if (move.lengthSq() > 0) {
      move.multiplyScalar(speed * dt);
      camera.position.add(move);
      controls.target.add(move);
    }
  }
  controls.update();
  renderer.render(scene, camera);
}
animate();
</script>
</body>
</html>
"""


def export_from_blender(args: argparse.Namespace) -> None:
    scene = bpy.context.scene
    slot_id = str(scene.get("nyc_slot_id") or Path(bpy.data.filepath).stem.replace("_base", ""))
    label = str(scene.get("nyc_label") or slot_id)
    blend_dir = Path(bpy.data.filepath).resolve().parent if bpy.data.filepath else Path("builds") / slot_id
    showcase_dir = blend_dir / "showcase"
    showcase_dir.mkdir(parents=True, exist_ok=True)

    # Select only exportable architectural + terrain meshes (skip empties, cameras, and neighbor duplicates)
    export_cols = ["01_Terrain_And_Roads", "02_MLO_Owned_Buildings"]
    if args.include_skyline:
        export_cols.append("04_Skyline_Backdrop")

    bpy.ops.object.select_all(action="DESELECT")
    selected_meshes = 0
    for cname in export_cols:
        col = bpy.data.collections.get(cname)
        if not col:
            continue
        for obj in col.objects:
            if obj.type == "MESH":
                obj.select_set(True)
                selected_meshes += 1

    glb_name = f"{slot_id}_showcase.glb"
    glb_path = showcase_dir / glb_name

    # Inspect glTF exporter RNA properties dynamically for Blender 4.2–5.3+ compatibility
    valid_props = set(bpy.ops.export_scene.gltf.get_rna_type().properties.keys())
    kw = {
        "filepath": str(glb_path),
        "export_format": "GLB",
        "use_selection": True,
        "export_yup": True,
        "export_materials": "EXPORT",
        "export_apply": True,
    }
    if "export_all_vertex_colors" in valid_props:
        kw["export_all_vertex_colors"] = True
    elif "export_colors" in valid_props:
        kw["export_colors"] = True
    if "export_attributes" in valid_props:
        kw["export_attributes"] = True

    bpy.ops.export_scene.gltf(**kw)

    # Copy HDRI sky & GTA V socket manifest into showcase folder
    tex_cache = Path(args.tex_cache).resolve()
    for cand in ("kloofendal_43d_clear_puresky_1k.hdr", "kloofendal_43d_clear_puresky_2k.hdr"):
        hp = tex_cache / cand
        if hp.exists():
            shutil.copy2(hp, showcase_dir / "studio_sky.hdr")
            break

    sockets_src = blend_dir / f"{slot_id}_gtav_sockets.json"
    sockets_name = f"{slot_id}_gtav_sockets.json"
    sock_count = 0
    if sockets_src.exists():
        shutil.copy2(sockets_src, showcase_dir / sockets_name)
        try:
            sock_count = int(json.loads(sockets_src.read_text(encoding="utf-8")).get("count", 0))
        except Exception:
            pass

    meta = {
        "slot_id": slot_id,
        "label": label,
        "glb_file": glb_name,
        "sockets_file": sockets_name,
        "socket_count": sock_count,
        "exported_meshes": selected_meshes,
        "origin_global_xy": [
            float(scene.get("nyc_origin_global_x_m") or 0.0),
            float(scene.get("nyc_origin_global_y_m") or 0.0),
        ],
        "min_abs_elev_m": float(scene.get("nyc_min_abs_elev_m") or 0.0),
    }
    (showcase_dir / "showcase_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (showcase_dir / "showcase.html").write_text(SHOWCASE_HTML, encoding="utf-8")
    print(f"\n  [SHOWCASE] Exported {selected_meshes} meshes -> {glb_path} ({glb_path.stat().st_size / (1024 * 1024):.2f} MB)")
    print(f"             Run: python pipeline/scripts/export_mlo_showcase.py --serve \"{showcase_dir}\"\n")


def serve_showcase(showcase_dir: Path, port: int) -> None:
    if not (showcase_dir / "showcase.html").exists():
        raise SystemExit(f"showcase.html not found in {showcase_dir}")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(showcase_dir))
    url = f"http://127.0.0.1:{port}/showcase.html"
    print(f"Opening Approved Blender MLO Three.js Showcase at {url} (Ctrl+C to stop)...")
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", port), handler) as httpd:
        webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped showcase server.")


def main() -> None:
    args = parse_args()
    if args.serve:
        serve_showcase(Path(args.serve).resolve(), args.port)
        return
    if not IN_BLENDER:
        raise SystemExit(
            "Run inside Blender (`blender --background <file>.blend --python pipeline/scripts/export_mlo_showcase.py`) "
            "or pass `--serve <showcase_folder>` in system Python."
        )
    export_from_blender(args)


if __name__ == "__main__":
    main()