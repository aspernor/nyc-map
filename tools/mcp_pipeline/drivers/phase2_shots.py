"""Render full-material Phase 2 + upgraded Phase 1 terrain QA shots in Blender Cycles.

Loads:
  - Phase 2 infrastructure XMLs (rome_infra_*.ydr.xml + .ymap.xml)
  - Upgraded multi-material terrain XMLs (rome_terr_*.ydr.xml + .ymap.xml: urban, grass, rock, concrete, sand, mud)
  - Actual DDS PBR diffuse / normal / alpha-decal textures generated alongside the XMLs
  - Realistic river/bay water plane at Z = 0.0
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

TILE = 512.0


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--sectors", default="x+01_y+03,x+02_y+03,x+01_y+04,x+02_y+04")
    ap.add_argument("--master-dir", type=Path, default=Path(r"D:\nyc-map-build\cache\phase1_terrain\master"))
    ap.add_argument("--samples", type=int, default=24)
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    return ap.parse_args(argv)


def parse_sectors(spec: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for tok in spec.split(","):
        m = re.match(r"x([+-]?\d+)_y([+-]?\d+)", tok.strip())
        if m:
            out.append((int(m.group(1)), int(m.group(2))))
    return out


def _fallback_color(sn: str) -> tuple[float, float, float, float]:
    s = sn.lower()
    if "asphalt" in s:
        return (0.07, 0.075, 0.082, 1.0)
    if "urban" in s:
        return (0.34, 0.33, 0.31, 1.0)
    if "grass" in s:
        return (0.16, 0.30, 0.12, 1.0)
    if "sand" in s:
        return (0.76, 0.68, 0.48, 1.0)
    if "mud" in s:
        return (0.24, 0.18, 0.13, 1.0)
    if "rock" in s:
        return (0.32, 0.30, 0.28, 1.0)
    if "concrete" in s:
        return (0.52, 0.51, 0.48, 1.0)
    if "curb" in s:
        return (0.76, 0.74, 0.70, 1.0)
    if "pavers" in s:
        return (0.48, 0.39, 0.33, 1.0)
    if "path" in s:
        return (0.38, 0.37, 0.35, 1.0)
    if "double_yellow" in s:
        return (0.98, 0.72, 0.04, 1.0)
    if "crosswalk" in s:
        return (0.94, 0.94, 0.92, 1.0)
    if "tire_lanes" in s:
        return (0.04, 0.04, 0.045, 1.0)
    if "gutter_grime" in s:
        return (0.08, 0.07, 0.06, 1.0)
    if "railbed" in s:
        return (0.25, 0.21, 0.17, 1.0)
    if "steel" in s:
        return (0.24, 0.27, 0.30, 1.0)
    if "tunnel_dark" in s:
        return (0.015, 0.016, 0.018, 1.0)
    if "sleeper" in s:
        return (0.20, 0.14, 0.09, 1.0)
    return (0.35, 0.35, 0.35, 1.0)


def _find_tex(xml_dir: Path, tex_name: str | None) -> Path | None:
    if not tex_name:
        return None
    for ext in (".dds", ".png", ".jpg"):
        p = xml_dir / f"{tex_name}{ext}"
        if p.is_file():
            return p
    return None


def _get_or_make_material(
    xml_dir: Path,
    sh_type: str,
    diff_name: str,
    bump_name: str | None,
) -> bpy.types.Material:
    is_decal = "decal" in sh_type.lower() or "decal" in diff_name.lower()
    mat_name = f"M_{diff_name}"
    existing = bpy.data.materials.get(mat_name)
    if existing is not None:
        return existing

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    out_node.location = (500, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    nt.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

    sn = diff_name.lower()
    bsdf.inputs["Base Color"].default_value = _fallback_color(sn)
    if "asphalt" in sn:
        bsdf.inputs["Roughness"].default_value = 0.74
    elif "grass" in sn or "sand" in sn or "mud" in sn:
        bsdf.inputs["Roughness"].default_value = 0.92
    elif "steel" in sn:
        bsdf.inputs["Roughness"].default_value = 0.38
        bsdf.inputs["Metallic"].default_value = 0.75
    elif is_decal:
        bsdf.inputs["Roughness"].default_value = 0.60
    else:
        bsdf.inputs["Roughness"].default_value = 0.82

    diff_path = _find_tex(xml_dir, diff_name)
    if diff_path is not None:
        try:
            img = bpy.data.images.load(str(diff_path), check_existing=True)
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = img
            tex.location = (-260, 120)
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
            if is_decal:
                nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
                if hasattr(mat, "blend_method"):
                    mat.blend_method = "BLEND"
        except Exception:
            pass

    bump_path = _find_tex(xml_dir, bump_name)
    if bump_path is not None and not is_decal:
        try:
            nimg = bpy.data.images.load(str(bump_path), check_existing=True)
            nimg.colorspace_settings.name = "Non-Color"
            ntex = nt.nodes.new("ShaderNodeTexImage")
            ntex.image = nimg
            ntex.location = (-260, -180)
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.inputs["Strength"].default_value = 0.45
            nmap.location = (-20, -180)
            nt.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        except Exception:
            pass

    return mat


def _parse_int_elem(elem: ET.Element | None, default: int = 0) -> int:
    if elem is None:
        return default
    v = elem.attrib.get("value")
    if v is not None and str(v).strip():
        return int(str(v).strip())
    if elem.text and elem.text.strip():
        return int(elem.text.strip())
    return default


def _load_ydr_xml_mesh(
    xml_path: Path,
    xml_dir: Path,
    origin: tuple[float, float, float],
    name_prefix: str,
) -> list[bpy.types.Object]:
    root = ET.parse(xml_path).getroot()
    shaders = root.find("ShaderGroup/Shaders")
    shader_specs: list[tuple[str, str, str | None]] = []
    if shaders is not None:
        for sh in shaders.findall("Item"):
            sh_type = (sh.findtext("Name") or "surf").strip()
            diff_tex = (sh.findtext("./Parameters/Item[@name='DiffuseSampler']/Name") or sh_type).strip()
            bump_tex = sh.findtext("./Parameters/Item[@name='BumpSampler']/Name")
            bump_tex = bump_tex.strip() if bump_tex else None
            shader_specs.append((sh_type, diff_tex, bump_tex))

    objs: list[bpy.types.Object] = []
    ox, oy, oz = origin
    g_idx = 0
    for geom in root.findall("./DrawableModelsHigh/Item/Geometries/Item"):
        si = _parse_int_elem(geom.find("ShaderIndex"), 0)
        if 0 <= si < len(shader_specs):
            sh_type, diff_name, bump_name = shader_specs[si]
        else:
            sh_type, diff_name, bump_name = "surf", f"sh_{si}", None

        vb = geom.find("VertexBuffer")
        ib = geom.find("IndexBuffer")
        if vb is None or ib is None:
            continue

        # Determine TexCoord0 token offset from Layout
        layout = vb.find("Layout")
        uv_offset = None
        if layout is not None:
            off = 0
            for col in layout:
                tag = col.tag
                if tag == "Position":
                    off += 3
                elif tag == "Normal":
                    off += 3
                elif tag in ("Colour0", "Colour1"):
                    off += 4
                elif tag == "TexCoord0":
                    uv_offset = off
                    off += 2
                elif tag.startswith("TexCoord"):
                    off += 2
                elif tag == "Tangent":
                    off += 4

        v_lines = [ln.strip() for ln in (vb.findtext("Data") or "").splitlines() if ln.strip()]
        i_lines = [ln.strip() for ln in (ib.findtext("Data") or "").splitlines() if ln.strip()]
        verts: list[tuple[float, float, float]] = []
        uvs: list[tuple[float, float]] = []
        for ln in v_lines:
            toks = ln.split()
            if len(toks) >= 3:
                verts.append((float(toks[0]) + ox, float(toks[1]) + oy, float(toks[2]) + oz))
                if uv_offset is not None and len(toks) >= uv_offset + 2:
                    # Flip V for DirectX/DDS -> Blender UV convention
                    uvs.append((float(toks[uv_offset]), 1.0 - float(toks[uv_offset + 1])))
                else:
                    uvs.append((0.0, 0.0))

        idx_vals: list[int] = []
        for ln in i_lines:
            for tok in ln.split():
                idx_vals.append(int(tok))
        n_verts = len(verts)
        faces = [
            (idx_vals[k], idx_vals[k + 1], idx_vals[k + 2])
            for k in range(0, len(idx_vals) - 2, 3)
            if idx_vals[k] < n_verts and idx_vals[k + 1] < n_verts and idx_vals[k + 2] < n_verts
        ]
        if not verts or not faces:
            continue

        bm = bpy.data.meshes.new(f"{name_prefix}_{diff_name}_{g_idx}")
        bm.from_pydata(verts, [], faces)
        if uvs and len(uvs) == len(verts):
            uv_layer = bm.uv_layers.new(name="UVMap")
            loop_uvs = np.empty(len(bm.loops) * 2, dtype=np.float32)
            v_idx = np.empty(len(bm.loops), dtype=np.int64)
            bm.loops.foreach_get("vertex_index", v_idx)
            uv_arr = np.asarray(uvs, dtype=np.float32)
            loop_uvs[0::2] = uv_arr[v_idx, 0]
            loop_uvs[1::2] = uv_arr[v_idx, 1]
            uv_layer.data.foreach_set("uv", loop_uvs)
        bm.update()

        ob = bpy.data.objects.new(bm.name, bm)
        bpy.context.collection.objects.link(ob)
        mat = _get_or_make_material(xml_dir, sh_type, diff_name, bump_name)
        ob.data.materials.append(mat)
        objs.append(ob)
        g_idx += 1
    return objs


def _add_water_plane(sectors: list[tuple[int, int]]) -> None:
    xs = [ti * TILE for ti, _ in sectors] + [(ti + 1) * TILE for ti, _ in sectors]
    ys = [tj * TILE for _, tj in sectors] + [(tj + 1) * TILE for _, tj in sectors]
    x0, x1 = min(xs) - 512.0, max(xs) + 512.0
    y0, y1 = min(ys) - 512.0, max(ys) + 512.0
    verts = [(x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0)]
    bm = bpy.data.meshes.new("river_water")
    bm.from_pydata(verts, [], [(0, 1, 2, 3)])
    bm.update()
    ob = bpy.data.objects.new("river_water", bm)
    bpy.context.collection.objects.link(ob)

    mat = bpy.data.materials.new("M_river_water")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.025, 0.075, 0.105, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.10
    bsdf.inputs["IOR"].default_value = 1.333
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.65

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.22
    noise.inputs["Detail"].default_value = 6.0
    noise.inputs["Roughness"].default_value = 0.55
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.08
    bump.inputs["Distance"].default_value = 0.15

    nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])
    ob.data.materials.append(mat)


def _setup_scene(samples: int) -> bpy.types.Scene:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 760
    scene.render.image_settings.file_format = "PNG"
    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        pass

    world = bpy.data.worlds.new("World")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None)
    if bg is not None:
        bg.inputs["Color"].default_value = (0.45, 0.64, 0.88, 1.0)
        bg.inputs["Strength"].default_value = 0.65

    sun_data = bpy.data.lights.new("Sun", type="SUN")
    sun_data.energy = 4.2
    sun_data.angle = math.radians(1.2)
    sun_obj = bpy.data.objects.new("Sun", sun_data)
    sun_obj.location = (1300, 1750, 220)
    direction = Vector((1100, 1950, 0)) - sun_obj.location
    sun_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(sun_obj)

    cam_data = bpy.data.cameras.new("Cam")
    cam_data.lens = 35.0
    cam_data.clip_end = 4000.0
    cam_obj = bpy.data.objects.new("Cam", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    return scene


def _aim_cam(cam_obj: bpy.types.Object, cam_xyz: tuple[float, float, float], look_xyz: tuple[float, float, float], lens: float = 35.0) -> None:
    cam_obj.location = Vector(cam_xyz)
    cam_obj.data.lens = lens
    direction = Vector(look_xyz) - Vector(cam_xyz)
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _load_sector_pair(xml_dir: Path, prefix: str, ti: int, tj: int) -> bool:
    stem = f"{prefix}_x{ti:+03d}_y{tj:+03d}"
    ydr_path = xml_dir / f"{stem}.ydr.xml"
    ymap_path = xml_dir / f"{stem}.ymap.xml"
    if not ydr_path.is_file():
        return False
    origin = (float(ti * TILE + TILE / 2.0), float(tj * TILE + TILE / 2.0), 0.0)
    if ymap_path.is_file():
        try:
            pos = ET.parse(ymap_path).getroot().find(".//entities/Item/position")
            if pos is not None:
                origin = (
                    float(pos.attrib.get("x", origin[0])),
                    float(pos.attrib.get("y", origin[1])),
                    float(pos.attrib.get("z", origin[2])),
                )
        except Exception:
            pass
    _load_ydr_xml_mesh(ydr_path, xml_dir, origin, stem)
    return True


def main() -> int:
    t0 = time.time()
    args = parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    sectors = parse_sectors(args.sectors)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = _setup_scene(args.samples)
    _add_water_plane(sectors)

    loaded_infra = 0
    loaded_terr = 0
    for ti, tj in sectors:
        if _load_sector_pair(args.xml_dir, "rome_terr", ti, tj):
            loaded_terr += 1
        if _load_sector_pair(args.xml_dir, "rome_infra", ti, tj):
            loaded_infra += 1

    shots = [
        ("bx_rpt_corridor_overview", (1055.0, 1850.0, 48.0), (1165.0, 1945.0, 6.0), 32.0),
        ("bx_rpt_sedgwick_street_decals", (1168.0, 1882.0, 15.5), (1188.0, 1904.0, 11.8), 35.0),
        ("bx_rpt_waterfront_ring_edge", (1065.0, 2035.0, 14.0), (1135.0, 1995.0, 3.0), 35.0),
        ("bx_rpt_junction_curbs_crosswalk", (1125.0, 1820.0, 22.0), (1155.0, 1845.0, 11.0), 35.0),
    ]

    rendered: list[str] = []
    for name, cam_xyz, look_xyz, lens in shots:
        _aim_cam(scene.camera, cam_xyz, look_xyz, lens)
        out_png = args.out / f"{name}.png"
        scene.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)
        rendered.append(out_png.name)

    summary = {
        "terrain_sectors_loaded": loaded_terr,
        "infra_sectors_loaded": loaded_infra,
        "rendered": rendered,
        "elapsed_s": round(time.time() - t0, 2),
    }
    (args.out / "phase2_shots_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
