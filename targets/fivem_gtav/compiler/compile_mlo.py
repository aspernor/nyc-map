"""Layer 3 FiveM Gen9 & Gen8 Standalone Modular MLO Compiler.

Compiles an engine-agnostic Layer 2 Master IR MLO package (`mlo_manifest.json` +
per-room `.glb` meshes + PBR textures) into a standalone, commercially clean
FiveM MLO resource (`CMloArchetypeDef` + `CMloInstanceDef` + room-tagged `.ybn`
collision + room `.ydr` drawables + BC7 `.ytd`).

Every compiled MLO resource works standalone (for individual Tebex sales) or as
a modular plug-in alongside the full city map.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

from fivefury import (
    ArchetypeAssetType,
    ArchetypeFlags,
    AssetSet,
    BaseArchetypeDef,
    BoundMaterial,
    BoundMaterialType,
    BuildContext,
    GameTarget,
    MloArchetype,
    MloInstanceDef,
    MloInteriorFlags,
    PortalFlags,
    Quaternion,
    RoomFlags,
    Vector3,
    Ybn,
    Ymap,
    YmapEntityFlags,
    YmapLodLevel,
    Ytyp,
    build_bound_from_triangles,
    build_ymf_for_ymaps,
    coerce_game_target,
    register_names,
    save_ybn,
    save_ymf,
    save_ytyp,
)
import numpy as np
import trimesh

from .compile_fivem import (
    COLLISION_TAG_TO_BOUND_MATERIAL,
    DEFAULT_PROP_MAP_PATH,
    DEFAULT_TEXCONV_PATH,
    HD_LOD_DIST,
    HD_TEXTURE_DIST,
    MATERIAL_TO_COLLISION_TAG,
    MAX_YDR_BYTES,
    MAX_YTD_BYTES,
    _compile_glb_to_ydr,
    _compile_pbr_ytd,
    _iter_scene_meshes_yup,
    _resolve_slice_path,
    _sanitize_rage_name,
    _write_fxmanifest,
    gltf_yup_to_gta_zup,
    heading_deg_to_ymap_quat,
)


def _extract_room_triangles_gta(
    glb_path: Path,
    room_id: int,
    mat_pair_to_idx: dict[tuple[int, BoundMaterialType], int],
    bound_materials: list[BoundMaterial],
    triangles: list[tuple[Vector3, Vector3, Vector3]],
    tri_mat_indices: list[int],
) -> int:
    """Append MLO-local Z-up collision triangles tagged with `room_id`."""
    scene = trimesh.load(glb_path, force="scene", process=False)
    added = 0
    for _geom_name, geom, node_mat in _iter_scene_meshes_yup(scene):
        mat_obj = getattr(geom.visual, "material", None)
        mat_name = str(getattr(mat_obj, "name", "") or "")
        tag = MATERIAL_TO_COLLISION_TAG.get(mat_name)
        if tag is None:
            for k, v in MATERIAL_TO_COLLISION_TAG.items():
                if k.lower() == mat_name.lower():
                    tag = v
                    break
        bmat_type = COLLISION_TAG_TO_BOUND_MATERIAL.get(tag or "", BoundMaterialType.CONCRETE)
        key = (int(room_id), bmat_type)
        mat_idx = mat_pair_to_idx.get(key)
        if mat_idx is None:
            mat_idx = len(bound_materials)
            bound_materials.append(BoundMaterial(type=bmat_type, room_id=int(room_id)))
            mat_pair_to_idx[key] = mat_idx

        verts_yup = np.asarray(geom.vertices, dtype=np.float64)
        verts_world_yup = (verts_yup @ node_mat[:3, :3].T) + node_mat[:3, 3]
        verts_gta = gltf_yup_to_gta_zup(verts_world_yup)
        det_node = float(np.linalg.det(node_mat[:3, :3]))
        faces = np.asarray(geom.faces, dtype=np.int64)
        vec_pool = [Vector3(float(v[0]), float(v[1]), float(v[2])) for v in verts_gta]
        for face in faces:
            i0, i1, i2 = int(face[0]), int(face[1]), int(face[2])
            if det_node < 0.0:
                i1, i2 = i2, i1
            triangles.append((vec_pool[i0], vec_pool[i1], vec_pool[i2]))
            tri_mat_indices.append(mat_idx)
            added += 1
    return added


def compile_mlo_to_fivem(
    mlo_dir: Path,
    out_resource_dir: Path,
    *,
    game: str | GameTarget = "gta5_enhanced",
    prop_map_path: Path = DEFAULT_PROP_MAP_PATH,
    texconv_path: Path = DEFAULT_TEXCONV_PATH,
) -> dict[str, Any]:
    """Compile a Layer 2 `mlo_manifest.json` package into a standalone FiveM MLO resource."""
    mlo_dir = Path(mlo_dir)
    out_resource_dir = Path(out_resource_dir)
    game_target = coerce_game_target(game)

    manifest_path = mlo_dir / "mlo_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing mlo_manifest.json in {mlo_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    prop_map_doc = json.loads(Path(prop_map_path).read_text(encoding="utf-8"))
    socket_to_prop: dict[str, str] = {
        str(k): str(v) for k, v in (prop_map_doc.get("sockets") or {}).items()
    }

    mlo_id = _sanitize_rage_name(manifest.get("mlo_id") or mlo_dir.name)
    txd_name = f"{mlo_id}_pbr"
    stream_folder = "stream_enhanced" if game_target is GameTarget.GTA5_ENHANCED else "stream"
    stream_dir = out_resource_dir / stream_folder
    stream_dir.mkdir(parents=True, exist_ok=True)
    other_stream = out_resource_dir / ("stream" if stream_folder == "stream_enhanced" else "stream_enhanced")
    if other_stream.is_dir():
        shutil.rmtree(other_stream)

    # 1. Compile BC7 mipmapped PBR `.ytd`
    pbr_dir = _resolve_slice_path(mlo_dir, manifest.get("pbr_dir", "pbr"))
    ytd_path = stream_dir / f"{txd_name}.ytd"
    ytd_tex_names, ytd_bytes = _compile_pbr_ytd(
        pbr_dir,
        ytd_path,
        out_resource_dir / ".tmp_texconv",
        game_target=game_target,
        texconv_path=Path(texconv_path),
    )

    env = manifest["envelope"]
    env_min = Vector3(*(float(c) for c in env["bb_min"]))
    env_max = Vector3(*(float(c) for c in env["bb_max"]))
    env_centre = Vector3(
        (env_min.x + env_max.x) * 0.5,
        (env_min.y + env_max.y) * 0.5,
        (env_min.z + env_max.z) * 0.5,
    )
    env_radius = float(
        np.linalg.norm([
            env_max.x - env_min.x,
            env_max.y - env_min.y,
            env_max.z - env_min.z,
        ])
        * 0.5
    )

    mlo_arch = MloArchetype(
        name=mlo_id,
        asset_name=mlo_id,
        asset_type=ArchetypeAssetType.ASSETLESS,
        texture_dictionary=0,
        physics_dictionary=mlo_id,
        lod_dist=HD_LOD_DIST,
        hd_texture_dist=HD_TEXTURE_DIST,
        flags=0,
        bb_min=env_min,
        bb_max=env_max,
        bs_centre=env_centre,
        bs_radius=max(1.0, env_radius),
        mlo_flags=int(MloInteriorFlags.ALLOW_RUN),
    )

    drawable_archetypes: list[BaseArchetypeDef] = []
    ydr_sizes: dict[str, int] = {}
    bound_materials: list[BoundMaterial] = []
    mat_pair_to_idx: dict[tuple[int, BoundMaterialType], int] = {}
    triangles: list[tuple[Vector3, Vector3, Vector3]] = []
    tri_mat_indices: list[int] = []
    used_names: list[str] = [mlo_id, txd_name, *ytd_tex_names]

    rooms_raw = sorted(manifest.get("rooms") or [], key=lambda r: int(r["index"]))
    for room_spec in rooms_raw:
        r_idx = int(room_spec["index"])
        r_name = str(room_spec["name"])
        r_min = Vector3(*(float(c) for c in room_spec["bb_min"]))
        r_max = Vector3(*(float(c) for c in room_spec["bb_max"]))
        r_flags = 0 if r_idx == 0 else int(RoomFlags.FORCE_DIR_LIGHT_ON)
        tc_name = str(room_spec.get("timecycle") or "") if r_idx > 0 else ""
        if tc_name:
            used_names.append(tc_name)
        mlo_arch.room(
            r_name,
            bb_min=r_min,
            bb_max=r_max,
            blend=1.0,
            flags=r_flags,
            timecycle_name=tc_name or 0,
        )

        glb_rel = room_spec.get("glb")
        if glb_rel:
            glb_path = _resolve_slice_path(mlo_dir, glb_rel)
            if glb_path is None or not glb_path.is_file():
                raise FileNotFoundError(f"Missing MLO room GLB {glb_rel} in {mlo_dir}")
            mesh_arch = _sanitize_rage_name(glb_path.stem)
            used_names.append(mesh_arch)
            ydr_path = stream_dir / f"{mesh_arch}.ydr"
            ydr_bytes, (bb_min, bb_max, bs_centre, bs_radius) = _compile_glb_to_ydr(
                glb_path,
                ydr_path,
                archetype_name=mesh_arch,
                available_textures=ytd_tex_names,
                game_target=game_target,
            )
            ydr_sizes[f"{stream_folder}/{mesh_arch}.ydr"] = ydr_bytes
            drawable_archetypes.append(
                BaseArchetypeDef(
                    name=mesh_arch,
                    asset_name=mesh_arch,
                    asset_type=ArchetypeAssetType.DRAWABLE,
                    texture_dictionary=txd_name,
                    physics_dictionary=0,
                    lod_dist=HD_LOD_DIST if r_idx == 0 else 80.0,
                    hd_texture_dist=HD_TEXTURE_DIST if r_idx == 0 else 60.0,
                    flags=int(ArchetypeFlags.IS_FIXED),
                    bb_min=bb_min,
                    bb_max=bb_max,
                    bs_centre=bs_centre,
                    bs_radius=bs_radius,
                )
            )
            mlo_arch.entity(
                mesh_arch,
                room=r_name,
                position=Vector3(0.0, 0.0, 0.0),
                rotation=Quaternion(0.0, 0.0, 0.0, 1.0),
                flags=int(YmapEntityFlags.IS_FIXED),
                lod_dist=HD_LOD_DIST if r_idx == 0 else 80.0,
            )
            _extract_room_triangles_gta(
                glb_path,
                r_idx,
                mat_pair_to_idx,
                bound_materials,
                triangles,
                tri_mat_indices,
            )

    # 3. Portals
    for p_spec in manifest.get("portals") or []:
        corners = [Vector3(*(float(c) for c in pt)) for pt in p_spec["corners"]]
        is_ext = bool(p_spec.get("exterior") or int(p_spec["room_to"]) == 0 or int(p_spec["room_from"]) == 0)
        p_flags = (
            int(
                PortalFlags.MIRROR_CAN_SEE_EXTERIOR_VIEW
                | PortalFlags.MIRROR_CAN_SEE_DIRECTIONAL_LIGHT
                | PortalFlags.USE_LIGHT_BLEED
            )
            if is_ext
            else int(PortalFlags.USE_LIGHT_BLEED)
        )
        mlo_arch.portal(
            int(p_spec["room_from"]),
            int(p_spec["room_to"]),
            corners=corners,
            flags=p_flags,
        )

    # 4. Interior mapped prop sockets
    unmapped_sockets: list[str] = []
    for sock in manifest.get("prop_sockets") or []:
        sname = str(sock["socket"])
        vprop = socket_to_prop.get(sname)
        if not vprop:
            unmapped_sockets.append(sname)
            continue
        used_names.append(vprop)
        mlo_arch.entity(
            vprop,
            room=sock.get("room", 1),
            position=Vector3(float(sock["x"]), float(sock["y"]), float(sock.get("z", 0.0))),
            rotation=heading_deg_to_ymap_quat(float(sock.get("heading_deg", 0.0))),
            flags=int(YmapEntityFlags.IS_FIXED),
            lod_dist=50.0,
        )

    mlo_arch.build()
    mlo_arch.validate().raise_for_errors()

    # 5. Compile room-tagged MLO `.ybn` collision & validate against `mlo_arch`
    ybn_path = stream_dir / f"{mlo_id}.ybn"
    comp_bound = build_bound_from_triangles(
        triangles,
        materials=bound_materials,
        triangle_material_indices=tri_mat_indices,
    )
    ybn_res = Ybn.from_bound(comp_bound, game=game_target, path=str(ybn_path))
    mlo_arch.validate_collision(ybn_res).raise_for_errors()
    save_ybn(ybn_res, ybn_path, game=game_target)
    ybn_bytes = ybn_path.stat().st_size

    # 6. Save `.ytyp`
    ymap_name = f"{mlo_id}_milo_"
    used_names.append(ymap_name)
    register_names(used_names)

    ytyp_obj = Ytyp(name=mlo_id, archetypes=[*drawable_archetypes, mlo_arch])
    ytyp_path = stream_dir / f"{mlo_id}.ytyp"
    save_ytyp(ytyp_obj, ytyp_path)
    ytyp_bytes = ytyp_path.stat().st_size

    # 7. Save MLO placement `.ymap`
    wpos = manifest.get("world_position") or [0.0, 0.0, 0.0]
    hdg = float(manifest.get("heading_deg", 0.0))
    mlo_inst = MloInstanceDef(
        archetype_name=mlo_id,
        position=Vector3(float(wpos[0]), float(wpos[1]), float(wpos[2])),
        rotation=heading_deg_to_ymap_quat(hdg),
        flags=int(YmapEntityFlags.IS_FIXED),
        lod_dist=HD_LOD_DIST,
        lod_level=YmapLodLevel.DEPTH_ORPHANHD,
    )
    mlo_inst.build(mlo_arch)
    mlo_inst.validate(mlo_arch).raise_for_errors()

    asset_set = AssetSet()
    asset_set[f"stream/{mlo_id}.ytyp"] = ytyp_obj
    build_ctx = BuildContext(game=game_target, assets=asset_set, strict=False)
    ymap_obj = Ymap(name=ymap_name, entities=[mlo_inst])
    ymap_path = stream_dir / f"{ymap_name}.ymap"
    ymap_obj.save(ymap_path, auto_extents=True, auto_flags=True, context=build_ctx)
    ymap_bytes = ymap_path.stat().st_size

    # 8. Pack manifest, as every vanilla interior archive ships one (`_manifest.ymf`): it links the
    # interior to its collision file (CInteriorBoundsFiles, the `.ybn` named after the interior) and flags
    # the model-definition and placement files as interior data. Without it the game crashed the moment
    # the interior streamed in (GTA5_Enhanced.exe+0xc6ebe6, ~200 m away; reproduced 2026-11-29).
    # Named after the interior so several interior resources never replace each other's manifest.
    manifest_name = f"{mlo_id}_manifest"
    asset_set[f"stream/{mlo_id}.ybn"] = ybn_res
    ymf_obj = build_ymf_for_ymaps(
        [ymap_obj],
        context=BuildContext(game=game_target, assets=asset_set, strict=True),
        interior_bounds={mlo_id: [mlo_id]},
        name=manifest_name,
    )
    ymf_obj.manifest.validate().raise_for_errors()
    ymf_path = stream_dir / f"{manifest_name}.ymf"
    save_ymf(ymf_obj, ymf_path)
    ymf_bytes = ymf_path.stat().st_size

    fx_path = _write_fxmanifest(out_resource_dir, mlo_id, stream_folder)
    fx_bytes = fx_path.stat().st_size

    max_ydr_actual = max(ydr_sizes.values(), default=0)
    ytd_ok = ytd_bytes <= MAX_YTD_BYTES
    ydr_ok = max_ydr_actual <= MAX_YDR_BYTES
    if not (ytd_ok and ydr_ok):
        raise ValueError(f"MLO {mlo_id} exceeded streaming budget (ytd={ytd_bytes}, max_ydr={max_ydr_actual})")

    report: dict[str, Any] = {
        "mlo_id": mlo_id,
        "category": manifest.get("category", "custom_mlo"),
        "lore_name": manifest.get("lore_name", mlo_id),
        "game": game_target.value,
        "room_count": len(mlo_arch.rooms),
        "portal_count": len(mlo_arch.portals),
        "exit_portal_count": int(mlo_inst.num_exit_portals),
        "collision_triangles": len(triangles),
        "world_position": [float(wpos[0]), float(wpos[1]), float(wpos[2])],
        "heading_deg": hdg,
        "unmapped_sockets": sorted(set(unmapped_sockets)),
        "budgets": {
            "ytd_bytes": ytd_bytes,
            "max_ydr_bytes": max_ydr_actual,
            "within_budget": True,
        },
        "files": {
            "fxmanifest.lua": fx_bytes,
            f"{stream_folder}/{txd_name}.ytd": ytd_bytes,
            **ydr_sizes,
            f"{stream_folder}/{mlo_id}.ybn": ybn_bytes,
            f"{stream_folder}/{mlo_id}.ytyp": ytyp_bytes,
            f"{stream_folder}/{ymap_name}.ymap": ymap_bytes,
            f"{stream_folder}/{manifest_name}.ymf": ymf_bytes,
        },
    }
    (out_resource_dir / "build_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    from .compile_fivem import (
        DEFAULT_ALCHEMIST_PATH,
        DEFAULT_SLOTS_MANIFEST_PATH,
        compile_slot_to_fivem,
        run_alchemist_enhanced,
    )

    parser = argparse.ArgumentParser(description="Compile a Layer 2 MLO Master IR package or slot to FiveM.")
    parser.add_argument("--mlo-dir", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--slot", type=str, default=None, help="Compile an isolated MLO slot into [slots]/nyc_slot_<slot_id>_mlo.")
    parser.add_argument("--slots-manifest", type=Path, default=DEFAULT_SLOTS_MANIFEST_PATH)
    parser.add_argument("--enhanced", action="store_true", help="Force GTA V Enhanced (Gen9) stream_enhanced/ output via Alchemist adapter.")
    parser.add_argument("--alchemist", type=Path, default=DEFAULT_ALCHEMIST_PATH)
    parser.add_argument("--game", default="gta5_enhanced", choices=("gta5_enhanced", "gta5"))
    args = parser.parse_args(argv)

    if args.slot:
        rep = compile_slot_to_fivem(
            slot_id=args.slot,
            slot_mode="mlo",
            slots_manifest_path=args.slots_manifest,
            mlo_dir=args.mlo_dir,
            out_root=args.out_dir,
            enhanced=args.enhanced or (args.game == "gta5_enhanced"),
            game=args.game,
            alchemist_path=args.alchemist,
        )
        print(
            f"Compiled MLO slot {rep['resource_name']} ({rep['archetype']}): "
            f"{rep['room_count']} rooms, {rep['portal_count']} portals -> {rep['resource_dir']}"
        )
        return 0

    if args.mlo_dir is None:
        raise SystemExit("Either --mlo-dir or --slot must be provided.")

    target_game = GameTarget.GTA5_ENHANCED if args.enhanced else args.game
    rep = compile_mlo_to_fivem(args.mlo_dir, args.out_dir, game=target_game)
    if args.enhanced:
        run_alchemist_enhanced(args.out_dir, alchemist_path=args.alchemist)
    print(f"Compiled MLO {rep['mlo_id']}: {rep['room_count']} rooms, {rep['portal_count']} portals -> {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
