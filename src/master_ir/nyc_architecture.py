"""Layer 2 Clean-IP 1:1 NYC Architecture, Sloped-Terrain Draping & Streetscape Builder.

Converts real 1:1 NYC Planimetric & OSM features (sidewalks, parking lots with
aligned stall markings, athletic courts, grass lawns, fences/retaining walls,
courtyard/street canopies, parapets, and elevator bulkheads) into sloped-terrain
glTF geometry that sits flush on Claude's continuous ``GroundField`` without
exceeding the 20,000-triangle per-block streaming budget.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any

try:
    from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, box
except ImportError:  # pragma: no cover - pure-Python facade/AO/bridge builders remain available
    GeometryCollection = MultiPolygon = Polygon = box = None  # type: ignore[assignment]

UV_TILE_METRES = 4.0

# --------------------------------------------------------------------------- BIN-Seeded NYC Material & Roof Variety
_BRICK_PALETTES: dict[str, tuple[str, tuple[float, float, float]]] = {
    "red_brick": ("WallSurface_Brick", (0.76, 0.42, 0.34)),
    "deep_red_brick": ("WallSurface_Brick", (0.62, 0.31, 0.26)),
    "buff_tan_brick": ("WallSurface_Brick", (0.86, 0.76, 0.58)),
    "ochre_brick": ("WallSurface_Brick", (0.82, 0.64, 0.44)),
    "brownstone": ("WallSurface_Brick", (0.56, 0.41, 0.33)),
    "limestone_masonry": ("WallSurface_Concrete", (0.82, 0.79, 0.72)),
    "precast_concrete": ("WallSurface_Concrete", (0.70, 0.70, 0.68)),
    "curtain_glass": ("WallSurface_Glass", (0.58, 0.72, 0.82)),
}

_ROOF_PALETTES: dict[str, tuple[str, tuple[float, float, float], str]] = {
    "tar_membrane_dark": ("RoofSurface_Tar", (0.44, 0.45, 0.48), "flat"),
    "membrane_slate": ("RoofSurface_Tar", (0.56, 0.59, 0.64), "flat"),
    "membrane_tan": ("RoofSurface_Tar", (0.72, 0.67, 0.58), "flat"),
    "gravel_ballast": ("RoofSurface_Tar", (0.64, 0.62, 0.59), "flat"),
    "green_roof": ("RoofSurface_Green", (0.42, 0.68, 0.36), "flat"),
    "shingle_sloped": ("RoofSurface_Shingle", (0.55, 0.46, 0.40), "sloped_gable"),
}

_OSM_COLOR_MAP: dict[str, tuple[float, float, float]] = {
    "red": (0.76, 0.38, 0.32),
    "brown": (0.56, 0.41, 0.33),
    "beige": (0.86, 0.78, 0.64),
    "tan": (0.84, 0.74, 0.56),
    "yellow": (0.86, 0.76, 0.50),
    "grey": (0.68, 0.69, 0.70),
    "gray": (0.68, 0.69, 0.70),
    "white": (0.90, 0.89, 0.86),
    "black": (0.34, 0.35, 0.38),
    "blue": (0.52, 0.68, 0.82),
    "green": (0.44, 0.60, 0.48),
}

_BIN_MATERIAL_CACHE: dict[str, dict[str, Any]] = {}


def _deterministic_seed_int(seed_key: str) -> int:
    digest = hashlib.sha256(seed_key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little")


def _parse_osm_colour(raw: Any) -> tuple[float, float, float] | None:
    if not raw:
        return None
    text = str(raw).strip().lower()
    if text in _OSM_COLOR_MAP:
        return _OSM_COLOR_MAP[text]
    if text.startswith("#") and len(text) == 7:
        try:
            r = int(text[1:3], 16) / 255.0
            g = int(text[3:5], 16) / 255.0
            b = int(text[5:7], 16) / 255.0
            return (round(r, 3), round(g, 3), round(b, 3))
        except ValueError:
            return None
    return None


def enrich_building_from_nyc_records(
    building: dict[str, Any],
    *,
    pluto_by_bbl: dict[str, dict[str, Any]] | None = None,
    fisp_by_bin: dict[str, dict[str, Any]] | None = None,
    green_roof_by_bin: dict[str, float] | None = None,
    pluto_row: dict[str, Any] | None = None,
    footprint_row: dict[str, Any] | None = None,
    fisp_row: dict[str, Any] | None = None,
    green_roof_row: dict[str, Any] | None = None,
    osm_tags: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Enrich a building record by BIN/BBL with MapPLUTO, Building Footprints, DOB FISP, green roofs, and OSM tags."""
    out = dict(building)
    bin_id = str(out.get("bin") or out.get("BIN") or "").strip()
    bbl_id = str(out.get("bbl") or out.get("BBL") or "").strip()

    pluto = pluto_row or (pluto_by_bbl.get(bbl_id) if pluto_by_bbl and bbl_id else None)
    if pluto:
        for key in ("yearbuilt", "bldgclass", "landuse", "numfloors"):
            if key in pluto and key not in out:
                out[key] = pluto[key]

    if footprint_row and "height_roof" in footprint_row:
        hr = float(footprint_row["height_roof"])
        out.setdefault("height_roof", hr)
        out.setdefault("height", hr)

    fisp = fisp_row or (fisp_by_bin.get(bin_id) if fisp_by_bin and bin_id else None)
    if fisp and "fisp_material" not in out:
        mat = (
            fisp.get("exterior_wall_material")
            or fisp.get("exterior_wall")
            or fisp.get("material")
            or fisp.get("fisp_material")
        )
        if mat:
            out["fisp_material"] = str(mat)

    if green_roof_row and "gr_area" in green_roof_row and "gr_area" not in out:
        out["gr_area"] = float(green_roof_row["gr_area"])
    elif green_roof_by_bin and bin_id and bin_id in green_roof_by_bin and "gr_area" not in out:
        out["gr_area"] = float(green_roof_by_bin[bin_id])

    if osm_tags:
        colour = osm_tags.get("building:colour") or osm_tags.get("building_colour")
        if colour and "building:colour" not in out:
            out["building:colour"] = str(colour)
            out["osm_colour"] = str(colour)

    return out


def resolve_building_material_variety(building: dict[str, Any]) -> dict[str, Any]:
    """Resolve deterministic per-building wall & roof materials/tints from real NYC data.

    Seeded by ``BIN`` (falling back to ``BBL``, ``footprint_id``, or footprint
    centroid) and cached across rebuilds so adjacent buildings never collapse
    to uniform brick or flat dark-gray roofs.
    """
    bin_id = str(building.get("bin") or building.get("BIN") or "").strip()
    bbl_id = str(building.get("bbl") or building.get("BBL") or "").strip()
    fp_id = str(building.get("footprint_id") or building.get("id") or "").strip()
    if bin_id:
        seed_key = f"bin:{bin_id}"
    elif bbl_id:
        seed_key = f"bbl:{bbl_id}"
    elif fp_id:
        seed_key = f"fp:{fp_id}"
    else:
        fp = building.get("footprint_xy") or []
        if fp and isinstance(fp[0], (list, tuple)):
            cx = sum(float(p[0]) for p in fp) / len(fp)
            cy = sum(float(p[1]) for p in fp) / len(fp)
        elif len(fp) >= 2:
            cx = sum(float(fp[i]) for i in range(0, len(fp) - 1, 2)) / (len(fp) // 2)
            cy = sum(float(fp[i + 1]) for i in range(0, len(fp) - 1, 2)) / (len(fp) // 2)
        else:
            cx, cy = 0.0, 0.0
        seed_key = f"xy:{round(cx, 1)}:{round(cy, 1)}"

    yearbuilt = int(building.get("yearbuilt") or 0)
    bldgclass = str(building.get("bldgclass") or "").strip().upper()
    landuse = str(building.get("landuse") or "").strip()
    numfloors = float(building.get("numfloors") or 0.0)
    height = float(building.get("height_roof") or building.get("height") or 12.0)
    gr_area = float(building.get("gr_area") or 0.0)
    fisp_mat = str(building.get("fisp_material") or building.get("exterior_wall") or "").strip().lower()
    osm_colour = building.get("building:colour") or building.get("osm_colour")
    btype = str(building.get("btype") or "").strip().lower()

    cache_key = f"{seed_key}|{yearbuilt}|{bldgclass}|{landuse}|{round(height,1)}|{round(gr_area,1)}|{fisp_mat}|{osm_colour}|{btype}"
    if cache_key in _BIN_MATERIAL_CACHE:
        return dict(_BIN_MATERIAL_CACHE[cache_key])

    h_val = _deterministic_seed_int(seed_key)
    h_roof = _deterministic_seed_int(seed_key + ":roof")

    # 1. Wall finish selection (DOB FISP > MapPLUTO era/class > height/btype)
    if "glass" in fisp_mat or "curtain" in fisp_mat or btype in ("1", "glass", "curtain_wall"):
        wall_variant = "curtain_glass"
    elif "stone" in fisp_mat or "limestone" in fisp_mat or "terra" in fisp_mat:
        wall_variant = "limestone_masonry"
    elif "brownstone" in fisp_mat or (bldgclass.startswith(("A", "B", "C0")) and 0 < yearbuilt <= 1920):
        wall_variant = "brownstone"
    elif "concrete" in fisp_mat or "stucco" in fisp_mat or landuse in ("06", "6", "industrial") or btype in ("2", "3", "concrete"):
        wall_variant = "precast_concrete" if (h_val % 2 == 0) else "limestone_masonry"
    elif "buff" in fisp_mat or "tan" in fisp_mat:
        wall_variant = "buff_tan_brick"
    elif height >= 65.0 and yearbuilt >= 1965:
        wall_variant = ("curtain_glass", "limestone_masonry", "precast_concrete")[h_val % 3]
    elif btype in ("5", "project", "project_tower", "nycha"):
        # Authentic NYCHA / highrise brick variety (red, deep red, buff/tan, ochre brick)
        wall_variant = ("red_brick", "deep_red_brick", "buff_tan_brick", "ochre_brick")[h_val % 4]
    elif 0 < yearbuilt <= 1935:
        wall_variant = ("red_brick", "brownstone", "buff_tan_brick", "limestone_masonry")[h_val % 4]
    else:
        wall_variant = ("red_brick", "buff_tan_brick", "ochre_brick", "limestone_masonry", "precast_concrete")[h_val % 5]

    wall_material, base_wall_rgb = _BRICK_PALETTES[wall_variant]

    # Subtle deterministic BIN-seeded hue/value jitter (+/- 7%) unless OSM colour overrides
    osm_rgb = _parse_osm_colour(osm_colour)
    if osm_rgb is not None:
        wall_rgb = osm_rgb
    else:
        jitter_r = ((h_val >> 8) % 15 - 7) * 0.01
        jitter_g = ((h_val >> 16) % 15 - 7) * 0.01
        jitter_b = ((h_val >> 24) % 15 - 7) * 0.01
        wall_rgb = (
            round(min(1.0, max(0.18, base_wall_rgb[0] + jitter_r)), 3),
            round(min(1.0, max(0.18, base_wall_rgb[1] + jitter_g)), 3),
            round(min(1.0, max(0.18, base_wall_rgb[2] + jitter_b)), 3),
        )

    # 2. Roof finish & geometry style (green roof > suburban sloped shingle > varied flat membranes)
    is_detached_suburban = (
        bldgclass.startswith(("A0", "A1", "A2", "A5", "B1", "B2"))
        or (0 < numfloors <= 3.0 and height <= 11.5 and landuse in ("01", "1", "residential"))
    )
    if gr_area > 0.0:
        roof_variant = "green_roof"
    elif is_detached_suburban and (h_roof % 3 != 0):
        roof_variant = "shingle_sloped"
    else:
        roof_variant = ("tar_membrane_dark", "membrane_slate", "membrane_tan", "gravel_ballast")[h_roof % 4]

    roof_material, base_roof_rgb, roof_style = _ROOF_PALETTES[roof_variant]
    rj = ((h_roof >> 8) % 13 - 6) * 0.01
    roof_rgb = (
        round(min(1.0, max(0.18, base_roof_rgb[0] + rj)), 3),
        round(min(1.0, max(0.18, base_roof_rgb[1] + rj)), 3),
        round(min(1.0, max(0.18, base_roof_rgb[2] + rj)), 3),
    )

    resolved = {
        "seed_key": seed_key,
        "wall_variant": wall_variant,
        "wall_material": wall_material,
        "wall_rgb": wall_rgb,
        "roof_variant": roof_variant,
        "roof_material": roof_material,
        "roof_rgb": roof_rgb,
        "roof_style": roof_style,
        "has_green_roof": gr_area > 0.0,
    }
    _BIN_MATERIAL_CACHE[cache_key] = dict(resolved)
    return resolved


# --------------------------------------------------------------------------- Python RAGE Vertex-Color AO Baker
def bake_rage_vertex_colors(
    positions_gltf: list[list[float]],
    normals_gltf: list[list[float]],
    *,
    base_z: float = 0.0,
    top_z: float | None = None,
    recess_factor: float = 0.0,
    under_cornice_m: float = 0.75,
    rgb_tint: tuple[float, float, float] | None = None,
) -> list[list[float]]:
    """Bake RAGE-style vertex colors (RGBA float32) for glTF ``COLOR_0``.

    Channels encode lighting/AO cues directly on vertices (zero runtime cost):
      - **Red (R)**: Ground-contact & crevice AO — darkens building bases
        (``0.0–1.5 m`` above ``base_z``), recessed window jambs/backs
        (``recess_factor > 0``), and under-cornice shadow bands.
      - **Green (G)**: Warm streetlamp bounce strongest near street level
        (``0.0–5.0 m`` above ``base_z``) on vertical/downward-tilted facades.
      - **Blue (B)**: Cool moonlight/sky exposure strongest on roofs and upper
        facades, attenuated inside recessed bays.
      - **Alpha (A)**: 1.0 (or tint blend weight).

    When ``rgb_tint`` is supplied (per-building BIN-seeded brick/roof color),
    it modulates the baked channels softly so buildings exhibit both authentic
    AO shading and real NYC brick/roof color diversity.
    """
    if not positions_gltf:
        return []
    if top_z is None:
        top_z = max(p[1] for p in positions_gltf)
    recess = max(0.0, min(1.0, float(recess_factor)))
    colors: list[list[float]] = []

    for pos, nrm in zip(positions_gltf, normals_gltf):
        # glTF Y is game Z-up
        h_above_ground = float(pos[1]) - float(base_z)
        h_below_roof = float(top_z) - float(pos[1])
        ny_up = float(nrm[1])

        # Red: ground-contact AO (0..1.5m) + recessed window AO + under-cornice AO
        ground_ao = 0.52 + 0.48 * min(1.0, max(0.0, h_above_ground / 1.5))
        cornice_ao = 0.74 + 0.26 * min(1.0, max(0.0, h_below_roof / max(0.2, under_cornice_m))) if (0.0 < h_below_roof < under_cornice_m and ny_up < 0.7) else 1.0
        recess_ao = 1.0 - 0.45 * recess
        r_ao = max(0.20, min(1.0, ground_ao * cornice_ao * recess_ao))

        # Green: warm streetlamp bounce (0..5.0m near curb/storefront)
        lamp_falloff = max(0.0, 1.0 - max(0.0, h_above_ground) / 5.5)
        g_bounce = max(0.22, min(1.0, (0.42 + 0.48 * lamp_falloff * (1.0 - 0.35 * max(0.0, ny_up))) * (1.0 - 0.25 * recess)))

        # Blue: moonlight / cool sky exposure (brighter on upper walls & roofs)
        height_sky = 0.55 + 0.45 * min(1.0, max(0.0, h_above_ground / max(6.0, float(top_z) - float(base_z) + 1e-3)))
        roof_boost = 1.0 if ny_up > 0.65 else 0.85
        b_moon = max(0.24, min(1.0, height_sky * roof_boost * (1.0 - 0.38 * recess)))

        if rgb_tint is not None:
            r_out = max(0.12, min(1.0, r_ao * (0.45 + 0.55 * rgb_tint[0])))
            g_out = max(0.12, min(1.0, g_bounce * (0.45 + 0.55 * rgb_tint[1])))
            b_out = max(0.12, min(1.0, b_moon * (0.45 + 0.55 * rgb_tint[2])))
        else:
            r_out, g_out, b_out = r_ao, g_bounce, b_moon

        colors.append([round(r_out, 4), round(g_out, 4), round(b_out, 4), 1.0])
    return colors


def build_tiered_facade_3d(
    buckets: dict[str, dict[str, list[Any]]],
    pts_ccw: list[tuple[float, float]],
    base_z: float,
    height: float,
    *,
    wall_mat: str = "WallSurface_Brick",
    family: str = "tenement_midrise",
    floor_count: int = 4,
    wall_rgb: tuple[float, float, float] | None = None,
    window_recess_m: float = 0.18,
    storefront_recess_m: float = 0.35,
) -> dict[str, int]:
    """Emit true 3D tiered facade relief (no flat box quads) + baked RAGE vertex colors.

    Creates:
      - Ground-floor recessed storefronts (``0.35 m`` depth) or brownstone stoop
      - Upper-floor ``15–20 cm`` recessed window openings with 3D stone sills & lintels
      - Protruding cornice & parapet cap
    """
    if len(pts_ccw) < 3 or height < 4.5:
        return {"recessed_windows": 0, "storefront_bays": 0, "tris_added": 0}

    concrete_bucket = buckets["WallSurface_Concrete"]
    glass_bucket = buckets["WallSurface_Glass"]
    wall_bucket = buckets[wall_mat]
    metal_bucket = buckets.get("Fence_Metal", concrete_bucket)

    # Select primary street-facing edge (longest edge >= 4.0m)
    best_edge = None
    for i in range(len(pts_ccw)):
        x0, y0 = pts_ccw[i]
        x1, y1 = pts_ccw[(i + 1) % len(pts_ccw)]
        elen = math.hypot(x1 - x0, y1 - y0)
        if elen >= 4.0 and (best_edge is None or elen > best_edge[4]):
            best_edge = (x0, y0, x1, y1, elen)
    if best_edge is None:
        return {"recessed_windows": 0, "storefront_bays": 0, "tris_added": 0}

    x0, y0, x1, y1, elen = best_edge
    ux, uy = (x1 - x0) / elen, (y1 - y0) / elen
    nx, ny = uy, -ux  # outward normal of CCW perimeter
    floors = max(1, min(18, int(floor_count)))
    floor_h = max(2.6, height / floors)
    recess_w = max(0.15, min(0.20, float(window_recess_m)))
    recess_sf = max(0.25, float(storefront_recess_m))
    top_z = base_z + height

    start_tris = sum(len(b["indices"]) // 3 for b in buckets.values())
    recessed_windows = 0
    storefront_bays = 0

    def _color_tail(bucket: dict[str, list[Any]], prev_n: int, recess_f: float, tint: tuple[float, float, float] | None) -> None:
        new_pos = bucket["positions"][prev_n:]
        new_nrm = bucket["normals"][prev_n:]
        cols = bake_rage_vertex_colors(
            new_pos, new_nrm, base_z=base_z, top_z=top_z, recess_factor=recess_f, rgb_tint=tint
        )
        bucket.setdefault("colors", [[1.0, 1.0, 1.0, 1.0]] * prev_n)
        if len(bucket["colors"]) < prev_n:
            bucket["colors"].extend([[1.0, 1.0, 1.0, 1.0]] * (prev_n - len(bucket["colors"])))
        bucket["colors"].extend(cols)

    # 1. Ground-floor recessed storefront bays or brownstone stoop
    emissive_bucket = buckets.get("WallSurface_WindowEmissive")
    emissive_windows = 0
    if family in ("brownstone_walkup", "rowhouse", "brownstone") and elen >= 4.2:
        # 3D stepped brownstone entry stoop + iron railings
        mx, my = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        stoop_w = min(2.2, elen * 0.34)
        for step_i in range(4):
            step_h = 0.24 * (step_i + 1)
            step_out = 1.45 - step_i * 0.32
            prev_s = len(concrete_bucket["positions"])
            append_oriented_box(
                concrete_bucket, concrete_bucket,
                mx + nx * step_out, my + ny * step_out,
                stoop_w, 0.34, base_z, step_h, ux, uy,
            )
            _color_tail(concrete_bucket, prev_s, recess_f=0.25, tint=(0.62, 0.49, 0.41))
        for side in (-1.0, 1.0):
            _append_sloped_beam(
                metal_bucket,
                mx + ux * side * (stoop_w * 0.52) + nx * 1.55,
                my + uy * side * (stoop_w * 0.52) + ny * 1.55,
                base_z + 0.95,
                mx + ux * side * (stoop_w * 0.52) + nx * 0.15,
                my + uy * side * (stoop_w * 0.52) + ny * 0.15,
                base_z + 1.85,
                0.08,
                0.12,
            )
        storefront_bays += 1
    elif family in ("mixed_use_streetfront", "tenement_midrise", "prewar_apartment", "highrise_campus") and elen >= 5.0:
        bays = min(4, max(2, int(elen / 3.4)))
        bay_w = min(2.4, (elen / bays) * 0.72)
        bay_h = min(3.4, max(2.4, floor_h * 0.92))
        for col in range(bays):
            t = (col + 0.5) / bays
            px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            # Recessed glass pane inset into wall by storefront_recess_m
            prev_g = len(glass_bucket["positions"])
            append_oriented_box(
                glass_bucket, metal_bucket,
                px - nx * (recess_sf * 0.5), py - ny * (recess_sf * 0.5),
                bay_w, 0.06, base_z + 0.15, bay_h, ux, uy,
            )
            _color_tail(glass_bucket, prev_g, recess_f=0.75, tint=(0.62, 0.74, 0.84))
            # Left/right masonry pilasters framing the recessed storefront opening
            for side in (-1.0, 1.0):
                prev_w = len(wall_bucket["positions"])
                append_oriented_box(
                    wall_bucket, concrete_bucket,
                    px + ux * side * (bay_w * 0.5 + 0.14) + nx * 0.06,
                    py + uy * side * (bay_w * 0.5 + 0.14) + ny * 0.06,
                    0.26, recess_sf + 0.12, base_z, bay_h + 0.25, ux, uy,
                )
                _color_tail(wall_bucket, prev_w, recess_f=0.25, tint=wall_rgb)
            storefront_bays += 1

    # 2. Upper-floor 15-20cm recessed windows with 3D stone sills, lintels & night-emissive accents
    cols = min(5, max(2, int(elen / 3.2)))
    shown_floors = min(5, max(1, floors))
    win_w = min(1.35, max(0.75, (elen / cols) * 0.44))
    win_h = min(1.70, max(1.05, floor_h * 0.54))
    for fl in range(1 if storefront_bays > 0 else 0, shown_floors):
        wz = base_z + floor_h * fl + floor_h * 0.30
        if wz + win_h + 0.35 >= top_z:
            break
        for col in range(cols):
            t = (col + 0.5) / cols
            px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            # Deterministic night-lit upper window pattern (~35% lit for authentic NYC evening skyline)
            is_lit_night = (
                emissive_bucket is not None
                and fl >= 1
                and ((int(round(px * 3 + py * 5)) + fl * 7 + col * 11) % 3 == 0)
            )
            target_glass = emissive_bucket if is_lit_night else glass_bucket
            # Recessed window glazing (inset 18 cm behind outer masonry face)
            prev_g = len(target_glass["positions"])
            append_oriented_box(
                target_glass, metal_bucket,
                px - nx * (recess_w * 0.5), py - ny * (recess_w * 0.5),
                win_w, 0.06, wz, win_h, ux, uy,
            )
            _color_tail(
                target_glass,
                prev_g,
                recess_f=0.15 if is_lit_night else 0.85,
                tint=(1.0, 0.88, 0.58) if is_lit_night else (0.56, 0.68, 0.78),
            )
            if is_lit_night:
                emissive_windows += 1
            # 3D protruding stone sill below window (+0.08 m outward)
            prev_c = len(concrete_bucket["positions"])
            append_oriented_box(
                concrete_bucket, concrete_bucket,
                px + nx * 0.05, py + ny * 0.05,
                win_w + 0.18, recess_w + 0.10, wz - 0.12, 0.12, ux, uy,
            )
            # 3D protruding lintel above window (+0.10 m outward)
            append_oriented_box(
                concrete_bucket, concrete_bucket,
                px + nx * 0.06, py + ny * 0.06,
                win_w + 0.22, recess_w + 0.12, wz + win_h, 0.16, ux, uy,
            )
            _color_tail(concrete_bucket, prev_c, recess_f=0.30, tint=(0.82, 0.80, 0.75))
            recessed_windows += 1

    # 3. Protruding roof cornice with under-cornice AO darkening
    prev_corn = len(wall_bucket["positions"])
    append_oriented_box(
        wall_bucket, concrete_bucket,
        (x0 + x1) * 0.5 + nx * 0.20, (y0 + y1) * 0.5 + ny * 0.20,
        elen + 0.22, 0.40, top_z - 0.42, 0.34, ux, uy,
    )
    _color_tail(wall_bucket, prev_corn, recess_f=0.20, tint=wall_rgb)

    end_tris = sum(len(b["indices"]) // 3 for b in buckets.values())
    return {
        "recessed_windows": recessed_windows,
        "emissive_windows": emissive_windows,
        "storefront_bays": storefront_bays,
        "tris_added": end_tris - start_tris,
    }


def build_sloped_gable_roof_submesh(
    pts_ccw: list[tuple[float, float]],
    top_z: float,
    *,
    ridge_height_m: float = 2.6,
    roof_rgb: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """Generate a sloped pitched/hipped shingle roof cap for detached suburban homes."""
    if len(pts_ccw) < 3:
        return {"positions": [], "normals": [], "uvs": [], "indices": []}
    cx = sum(p[0] for p in pts_ccw) / len(pts_ccw)
    cy = sum(p[1] for p in pts_ccw) / len(pts_ccw)
    peak_z = float(top_z) + max(1.2, float(ridge_height_m))
    positions: list[list[float]] = []
    normals: list[list[float]] = []
    uvs: list[list[float]] = []
    indices: list[int] = []
    n = len(pts_ccw)
    for i in range(n):
        ax, ay = pts_ccw[i]
        bx, by = pts_ccw[(i + 1) % n]
        pa = (ax, ay, float(top_z))
        pb = (bx, by, float(top_z))
        pc = (cx, cy, peak_z)
        ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
        vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        nx, ny, nz = nx / ln, ny / ln, nz / ln
        if nz < 0.0:
            nx, ny, nz = -nx, -ny, -nz
        base = len(positions)
        positions.extend([_to_gltf(*pa), _to_gltf(*pb), _to_gltf(*pc)])
        n_g = _nrm_gltf(nx, ny, nz)
        normals.extend([n_g, n_g, n_g])
        seg = math.hypot(bx - ax, by - ay)
        uvs.extend([[0.0, 0.0], [seg / UV_TILE_METRES, 0.0], [0.5 * seg / UV_TILE_METRES, ridge_height_m / UV_TILE_METRES]])
        indices.extend([base, base + 1, base + 2])
    colors = bake_rage_vertex_colors(
        positions, normals, base_z=float(top_z), top_z=peak_z, rgb_tint=roof_rgb
    )
    return {"positions": positions, "normals": normals, "uvs": uvs, "indices": indices, "colors": colors}


def build_building_part_setbacks(
    buckets: dict[str, dict[str, list[Any]]],
    building: dict[str, Any],
    *,
    wall_mat: str,
    roof_mat: str,
    wall_rgb: tuple[float, float, float] | None = None,
    roof_rgb: tuple[float, float, float] | None = None,
    bake_ao: bool = True,
) -> int:
    """Extrude NYC 3D / OSM ``building:part`` setback tiers with baked RAGE vertex colors."""
    from .glb_exporter import _append_submesh, extrude_footprint_mesh

    parts = building.get("building_parts") or []
    if not isinstance(parts, list) or not parts:
        return 0
    base_z = float(building.get("base_z", 0.0))
    emitted_parts = 0
    for part in parts:
        if not isinstance(part, dict) or not part.get("footprint_xy"):
            continue
        min_h = float(part.get("min_height", 0.0))
        top_h = float(part.get("height", 0.0))
        tier_h = top_h - min_h
        if tier_h <= 0.5:
            continue
        extruded = extrude_footprint_mesh(part["footprint_xy"], base_z=base_z + min_h, height=tier_h)
        wall_sub = extruded["wall_surface"]
        roof_sub = extruded["roof_surface"]
        if bake_ao:
            wall_sub["colors"] = bake_rage_vertex_colors(
                wall_sub["positions"], wall_sub["normals"],
                base_z=base_z + min_h, top_z=base_z + top_h, rgb_tint=wall_rgb,
            )
            roof_sub["colors"] = bake_rage_vertex_colors(
                roof_sub["positions"], roof_sub["normals"],
                base_z=base_z + min_h, top_z=base_z + top_h, rgb_tint=roof_rgb,
            )
        _append_submesh(buckets[wall_mat], wall_sub)
        _append_submesh(buckets[roof_mat], roof_sub)
        emitted_parts += 1
    return emitted_parts


def build_parametric_bridge_3d(
    centerline_xy: list[tuple[float, float]],
    start_z: float,
    end_z: float,
    *,
    clearance_h: float = 24.0,
    deck_width_m: float = 17.0,
    style: str = "suspension",
    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """Generate a parametric 3D bridge (zero Image-to-3D meshes).

    Produces:
      - Smooth roadway deck spline (asphalt surface + solid underside collision)
      - Matching left/right steel/concrete guard rails (collision-backed)
      - Procedural bridge towers, river piers, and suspension cables / trusses
    """
    from src.gis.road_grading import smooth_bridge_deck_profile

    profile = smooth_bridge_deck_profile(centerline_xy, start_z, end_z, clearance_h, samples=20)
    if len(profile) < 2:
        return {"deck": {}, "structure": {}, "rails": {}, "deck_profile": []}

    ox, oy, oz = (float(origin_xyz[0]), float(origin_xyz[1]), float(origin_xyz[2]))
    half_w = max(4.0, float(deck_width_m) * 0.5)
    deck_bucket: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": []}
    rail_bucket: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": []}
    struct_bucket: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": []}
    abutment_bucket: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": []}

    # 1. Swept 3D roadway deck + concrete parapet guard rails + underside slab
    cum_s = 0.0
    for i in range(len(profile) - 1):
        ax, ay, az = profile[i]
        bx, by, bz = profile[i + 1]
        seg = math.hypot(bx - ax, by - ay)
        if seg < 0.25:
            continue
        tx, ty = (bx - ax) / seg, (by - ay) / seg
        rx, ry = ty, -tx
        p0 = (ax - rx * half_w - ox, ay - ry * half_w - oy, az - oz)
        p1 = (ax + rx * half_w - ox, ay + ry * half_w - oy, az - oz)
        p2 = (bx + rx * half_w - ox, by + ry * half_w - oy, bz - oz)
        p3 = (bx - rx * half_w - ox, by - ry * half_w - oy, bz - oz)
        _append_quad(deck_bucket, p0, p1, p2, p3, (0.0, 0.0, 1.0), deck_width_m / UV_TILE_METRES, seg / UV_TILE_METRES)
        # Concrete girder fascia under road edge
        for side in (-1.0, 1.0):
            gx0 = ax + rx * side * (half_w - 0.22) - ox
            gy0 = ay + ry * side * (half_w - 0.22) - oy
            gx1 = bx + rx * side * (half_w - 0.22) - ox
            gy1 = by + ry * side * (half_w - 0.22) - oy
            _append_sloped_beam(rail_bucket, gx0, gy0, az - 0.55 - oz, gx1, gy1, bz - 0.55 - oz, 0.36, 1.55)
        cum_s += seg

    if style == "truss":
        # Concrete abutments at both ends (seated cleanly down to -4.0 m)
        for end_idx in (0, len(profile) - 1):
            ex, ey, ez = profile[end_idx]
            nxt = profile[min(len(profile) - 1, end_idx + 1)]
            prv = profile[max(0, end_idx - 1)]
            dx, dy = nxt[0] - prv[0], nxt[1] - prv[1]
            d = math.hypot(dx, dy) or 1.0
            ux, uy = dx / d, dy / d
            append_oriented_box(
                abutment_bucket, abutment_bucket,
                ex - ox, ey - oy, 2.2, (half_w + 0.6) * 2.0,
                -4.0 - oz, max(1.0, (ez - (-4.0)) - 0.08), ux, uy,
            )

        # Slender Warren/Pratt steel truss bays (Fence_Metal): chords, verticals, diagonals, overhead portals
        truss_h = max(4.2, min(6.0, float(clearance_h) + 0.8))
        bay_step = max(1, len(profile) // 6)
        bay_indices = list(range(0, len(profile), bay_step))
        if bay_indices[-1] != len(profile) - 1:
            bay_indices.append(len(profile) - 1)

        def _station_axes(idx: int) -> tuple[float, float, float, float, float]:
            sx, sy, sz = profile[idx]
            nxt = profile[min(len(profile) - 1, idx + 1)]
            prv = profile[max(0, idx - 1)]
            dx, dy = nxt[0] - prv[0], nxt[1] - prv[1]
            d = math.hypot(dx, dy) or 1.0
            return sx, sy, sz, dy / d, -dx / d

        for bi in range(len(bay_indices)):
            idx = bay_indices[bi]
            sx, sy, sz, rx, ry = _station_axes(idx)
            # Slender vertical truss posts on both sides + intermediate river piers under quarter points
            for side in (-1.0, 1.0):
                px = sx + rx * side * (half_w + 0.28) - ox
                py = sy + ry * side * (half_w + 0.28) - oy
                append_oriented_box(
                    struct_bucket, struct_bucket,
                    px, py, 0.34, 0.34, sz - 0.2 - oz, truss_h + 0.2, 1.0, 0.0,
                )
            # Overhead slender portal strut & cross-bracing between left/right upper chords
            if bi in (1, len(bay_indices) // 2, len(bay_indices) - 2):
                lx = sx - rx * (half_w + 0.28) - ox
                ly = sy - ry * (half_w + 0.28) - oy
                rxp = sx + rx * (half_w + 0.28) - ox
                ryp = sy + ry * (half_w + 0.28) - oy
                _append_sloped_beam(struct_bucket, lx, ly, sz + truss_h - oz, rxp, ryp, sz + truss_h - oz, 0.30, 0.32)
            # Concrete intermediate piers under deck at interior stations
            if 0 < bi < len(bay_indices) - 1 and bi % 2 == 1:
                for side in (-1.0, 1.0):
                    px = sx + rx * side * (half_w - 1.2) - ox
                    py = sy + ry * side * (half_w - 1.2) - oy
                    append_oriented_box(
                        abutment_bucket, abutment_bucket,
                        px, py, 1.1, 1.1, -4.0 - oz, max(1.0, sz - (-4.0) - 0.3), 1.0, 0.0,
                    )

            # Upper chord, lower chord, and alternating diagonal cross-bracing across each bay
            if bi < len(bay_indices) - 1:
                nidx = bay_indices[bi + 1]
                nx_p, ny_p, nz_p, nrx, nry = _station_axes(nidx)
                for side in (-1.0, 1.0):
                    ax0 = sx + rx * side * (half_w + 0.28) - ox
                    ay0 = sy + ry * side * (half_w + 0.28) - oy
                    bx0 = nx_p + nrx * side * (half_w + 0.28) - ox
                    by0 = ny_p + nry * side * (half_w + 0.28) - oy
                    # Top chord
                    _append_sloped_beam(struct_bucket, ax0, ay0, sz + truss_h - oz, bx0, by0, nz_p + truss_h - oz, 0.32, 0.32)
                    # Bottom chord
                    _append_sloped_beam(struct_bucket, ax0, ay0, sz + 0.25 - oz, bx0, by0, nz_p + 0.25 - oz, 0.28, 0.28)
                    # X-bracing diagonals (slender 0.22 m steel members)
                    _append_sloped_beam(struct_bucket, ax0, ay0, sz + 0.35 - oz, bx0, by0, nz_p + truss_h - 0.15 - oz, 0.22, 0.22)
                    _append_sloped_beam(struct_bucket, ax0, ay0, sz + truss_h - 0.15 - oz, bx0, by0, nz_p + 0.35 - oz, 0.22, 0.22)
    else:
        # 2. Procedural bridge piers & towers at 25% and 75% span stations (suspension style)
        tower_stations = [len(profile) // 4, (3 * len(profile)) // 4]
        tower_tops: list[tuple[float, float, float, float, float]] = []
        for idx in tower_stations:
            tx_p, ty_p, tz_p = profile[idx]
            nxt = profile[min(len(profile) - 1, idx + 1)]
            prv = profile[max(0, idx - 1)]
            dx, dy = nxt[0] - prv[0], nxt[1] - prv[1]
            d = math.hypot(dx, dy) or 1.0
            ux, uy = dx / d, dy / d
            rx, ry = uy, -ux
            tower_h = max(18.0, float(clearance_h) * 1.15)
            for side in (-1.0, 1.0):
                px = tx_p + rx * side * (half_w + 1.2) - ox
                py = ty_p + ry * side * (half_w + 1.2) - oy
                append_oriented_box(
                    struct_bucket, struct_bucket,
                    px, py, 2.2, 2.2, -4.0 - oz, (tz_p - (-4.0)) + tower_h, ux, uy,
                )
            append_oriented_box(
                struct_bucket, struct_bucket,
                tx_p - ox, ty_p - oy, 1.8, (half_w + 1.2) * 2.0,
                tz_p + tower_h - 3.5 - oz, 2.0, ux, uy,
            )
            tower_tops.append((tx_p, ty_p, tz_p + tower_h - 1.5, rx, ry))

        if style == "suspension" and len(tower_tops) == 2:
            p_start = profile[0]
            p_mid = profile[len(profile) // 2]
            p_end = profile[-1]
            t1, t2 = tower_tops[0], tower_tops[1]
            for side in (-1.0, 1.0):
                anchors = [
                    (p_start[0] + t1[3] * side * (half_w + 0.8) - ox, p_start[1] + t1[4] * side * (half_w + 0.8) - oy, p_start[2] + 1.4 - oz),
                    (t1[0] + t1[3] * side * (half_w + 1.0) - ox, t1[1] + t1[4] * side * (half_w + 1.0) - oy, t1[2] - oz),
                    (p_mid[0] + t1[3] * side * (half_w + 0.8) - ox, p_mid[1] + t1[4] * side * (half_w + 0.8) - oy, p_mid[2] + 3.2 - oz),
                    (t2[0] + t2[3] * side * (half_w + 1.0) - ox, t2[1] + t2[4] * side * (half_w + 1.0) - oy, t2[2] - oz),
                    (p_end[0] + t2[3] * side * (half_w + 0.8) - ox, p_end[1] + t2[4] * side * (half_w + 0.8) - oy, p_end[2] + 1.4 - oz),
                ]
                for k in range(len(anchors) - 1):
                    a, b = anchors[k], anchors[k + 1]
                    _append_sloped_beam(struct_bucket, a[0], a[1], a[2], b[0], b[1], b[2], 0.45, 0.45)

    return {
        "deck": deck_bucket,
        "rails": rail_bucket,
        "structure": struct_bucket,
        "abutments": abutment_bucket,
        "deck_profile": profile,
        "span_m": round(cum_s, 2),
        "style": style,
    }


def _to_gltf(gx: float, gy: float, gz: float) -> list[float]:
    return [float(gx), float(gz), float(-gy)]


def _nrm_gltf(nx: float, ny: float, nz: float) -> list[float]:
    return [float(nx), float(nz), float(-ny)]


def _ensure_ccw(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    area2 = sum(
        pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
        for i in range(len(pts))
    )
    return list(reversed(pts)) if area2 < 0.0 else list(pts)


def _point_in_poly(px: float, py: float, pts: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _interior_anchor(pts: list[tuple[float, float]]) -> tuple[float, float]:
    """Find a point guaranteed inside concave/cruciform footprints for rooftop bulkheads."""
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    if _point_in_poly(cx, cy, pts):
        return cx, cy
    min_x, max_x = min(p[0] for p in pts), max(p[0] for p in pts)
    min_y, max_y = min(p[1] for p in pts), max(p[1] for p in pts)
    best_pt = (cx, cy)
    best_clear = -1.0
    for gx in range(7):
        for gy in range(7):
            tx = min_x + (max_x - min_x) * (gx + 1) / 8.0
            ty = min_y + (max_y - min_y) * (gy + 1) / 8.0
            if not _point_in_poly(tx, ty, pts):
                continue
            d = min(math.hypot(tx - vx, ty - vy) for vx, vy in pts)
            if d > best_clear:
                best_clear = d
                best_pt = (tx, ty)
    return best_pt


class GridHeightSampler:
    """Exact height interpolator matching ``glb_exporter._build_ground_grid_submesh``."""

    def __init__(self, ground_quad: Any):
        self.patches: list[dict[str, Any]] = []
        self.default_z = 0.0
        self.uv_origin = (0.0, 0.0)

        if ground_quad is None:
            return
        raw_list = list(ground_quad) if isinstance(ground_quad, (list, tuple)) and ground_quad and isinstance(ground_quad[0], dict) else ([ground_quad] if isinstance(ground_quad, dict) else [])
        for g in raw_list:
            if not isinstance(g, dict):
                continue
            if "uv_origin" in g and isinstance(g["uv_origin"], (list, tuple)) and len(g["uv_origin"]) >= 2:
                self.uv_origin = (float(g["uv_origin"][0]), float(g["uv_origin"][1]))
            grid = g.get("grid")
            fp = g.get("footprint_xy")
            if grid and fp and len(fp) == 4:
                p0 = (float(fp[0][0]), float(fp[0][1]))
                p1 = (float(fp[1][0]), float(fp[1][1]))
                p3 = (float(fp[3][0]), float(fp[3][1]))
                ex = (p1[0] - p0[0], p1[1] - p0[1])
                ey = (p3[0] - p0[0], p3[1] - p0[1])
                det = ex[0] * ey[1] - ex[1] * ey[0]
                if abs(det) > 1e-8:
                    self.patches.append({
                        "p0": p0,
                        "ex": ex,
                        "ey": ey,
                        "det": det,
                        "n": int(grid["n"]),
                        "zs": [float(v) for v in grid["z"]],
                    })
            else:
                self.default_z = float(g.get("z", g.get("base_z", 0.0)))

    def z_at(self, lx: float, ly: float) -> float:
        for pat in self.patches:
            dx = lx - pat["p0"][0]
            dy = ly - pat["p0"][1]
            ex, ey, det = pat["ex"], pat["ey"], pat["det"]
            s = (dx * ey[1] - dy * ey[0]) / det
            t = (ex[0] * dy - ex[1] * dx) / det
            if -0.05 <= s <= 1.05 and -0.05 <= t <= 1.05:
                n = pat["n"]
                fa = min(float(n), max(0.0, s * n))
                fb = min(float(n), max(0.0, t * n))
                ia = min(n - 1, max(0, int(math.floor(fa))))
                ib = min(n - 1, max(0, int(math.floor(fb))))
                u = min(1.0, max(0.0, fa - ia))
                v = min(1.0, max(0.0, fb - ib))
                zs = pat["zs"]
                stride = n + 1
                z00 = zs[ib * stride + ia]
                z10 = zs[ib * stride + ia + 1]
                z01 = zs[(ib + 1) * stride + ia]
                z11 = zs[(ib + 1) * stride + ia + 1]
                # Exact match to glb_exporter triangles: (i0,i1,i2) when v <= u, (i0,i2,i3) when v > u
                if v <= u:
                    return z00 + u * (z10 - z00) + v * (z11 - z10)
                return z00 + v * (z01 - z00) + u * (z11 - z01)
        return self.default_z


def _append_quad(
    bucket: dict[str, list[Any]],
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    normal_game: tuple[float, float, float],
    u_span: float,
    v_span: float,
) -> None:
    base = len(bucket["positions"])
    bucket["positions"].extend([_to_gltf(*p0), _to_gltf(*p1), _to_gltf(*p2), _to_gltf(*p3)])
    n = _nrm_gltf(*normal_game)
    bucket["normals"].extend([n, n, n, n])
    bucket["uvs"].extend([
        [0.0, 0.0],
        [float(u_span), 0.0],
        [float(u_span), float(v_span)],
        [0.0, float(v_span)],
    ])
    bucket["indices"].extend([base, base + 1, base + 2, base, base + 2, base + 3])


def append_oriented_box(
    wall_bucket: dict[str, list[Any]],
    top_bucket: dict[str, list[Any]],
    cx: float,
    cy: float,
    len_u: float,
    wid_v: float,
    z0: float,
    height: float,
    ux: float = 1.0,
    uy: float = 0.0,
) -> None:
    """Append a 5-face (4 walls + top) oriented 3D box aligned to unit vector (ux, uy)."""
    if height <= 0.0 or len_u <= 0.0 or wid_v <= 0.0:
        return
    vx, vy = -uy, ux
    hu, hv = len_u * 0.5, wid_v * 0.5
    z1 = z0 + height

    c0 = (cx - ux * hu - vx * hv, cy - uy * hu - vy * hv)
    c1 = (cx + ux * hu - vx * hv, cy + uy * hu - vy * hv)
    c2 = (cx + ux * hu + vx * hv, cy + uy * hu + vy * hv)
    c3 = (cx - ux * hu + vx * hv, cy - uy * hu + vy * hv)
    corners = (c0, c1, c2, c3)
    normals = ((-vx, -vy, 0.0), (ux, uy, 0.0), (vx, vy, 0.0), (-ux, -uy, 0.0))
    lengths = (len_u, wid_v, len_u, wid_v)

    for i in range(4):
        a = corners[i]
        b = corners[(i + 1) % 4]
        _append_quad(
            wall_bucket,
            (a[0], a[1], z0),
            (b[0], b[1], z0),
            (b[0], b[1], z1),
            (a[0], a[1], z1),
            normals[i],
            lengths[i] / UV_TILE_METRES,
            height / UV_TILE_METRES,
        )

    _append_quad(
        top_bucket,
        (c0[0], c0[1], z1),
        (c1[0], c1[1], z1),
        (c2[0], c2[1], z1),
        (c3[0], c3[1], z1),
        (0.0, 0.0, 1.0),
        len_u / UV_TILE_METRES,
        wid_v / UV_TILE_METRES,
    )


def _append_sloped_beam(
    bucket: dict[str, list[Any]],
    x0: float,
    y0: float,
    z0_bot: float,
    x1: float,
    y1: float,
    z1_bot: float,
    thickness: float,
    height: float,
) -> None:
    """Append a sloped 3D rail/wall prism between `(x0, y0, z0_bot)` and `(x1, y1, z1_bot)`."""
    dx, dy = x1 - x0, y1 - y0
    seg_len = math.hypot(dx, dy)
    if seg_len < 0.08 or height <= 0.0:
        return
    ux, uy = dx / seg_len, dy / seg_len
    vx, vy = -uy * (thickness * 0.5), ux * (thickness * 0.5)
    nx, ny = -uy, ux

    # Two side faces + top cap (keeps fence tri count tiny while visible from all angles)
    b0 = (x0 - vx, y0 - vy, z0_bot)
    b1 = (x1 - vx, y1 - vy, z1_bot)
    b2 = (x1 + vx, y1 + vy, z1_bot)
    b3 = (x0 + vx, y0 + vy, z0_bot)

    t0 = (b0[0], b0[1], b0[2] + height)
    t1 = (b1[0], b1[1], b1[2] + height)
    t2 = (b2[0], b2[1], b2[2] + height)
    t3 = (b3[0], b3[1], b3[2] + height)

    u_s = seg_len / UV_TILE_METRES
    v_h = height / UV_TILE_METRES
    _append_quad(bucket, b0, b1, t1, t0, (-nx, -ny, 0.0), u_s, v_h)
    _append_quad(bucket, b2, b3, t3, t2, (nx, ny, 0.0), u_s, v_h)
    _append_quad(bucket, t0, t1, t2, t3, (0.0, 0.0, 1.0), u_s, thickness / UV_TILE_METRES)


def _extract_polys(geom: Any) -> list[Any]:
    if Polygon is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area >= 0.4 else []
    if isinstance(geom, (MultiPolygon, GeometryCollection)):
        out: list[Any] = []
        for g in geom.geoms:
            out.extend(_extract_polys(g))
        return out
    return []


def _split_holes_recursive(poly: Any, depth: int = 0) -> list[Any]:
    """Recursively cut a Shapely Polygon with interior holes into simple hole-free Polygons."""
    if not poly.interiors or depth > 7:
        return [poly] if poly.area >= 0.4 else []

    ring = Polygon(poly.interiors[0])
    minx, miny, maxx, maxy = poly.bounds
    hx, hy = ring.representative_point().coords[0]
    cut_vertical = (maxx - minx) >= (maxy - miny)

    if cut_vertical and minx + 0.05 < hx < maxx - 0.05:
        a = poly.intersection(box(minx - 1.0, miny - 1.0, hx, maxy + 1.0))
        b = poly.intersection(box(hx, miny - 1.0, maxx + 1.0, maxy + 1.0))
    elif miny + 0.05 < hy < maxy - 0.05:
        a = poly.intersection(box(minx - 1.0, miny - 1.0, maxx + 1.0, hy))
        b = poly.intersection(box(minx - 1.0, hy, maxx + 1.0, maxy + 1.0))
    else:
        mx, my = (minx + maxx) * 0.5, (miny + maxy) * 0.5
        a = poly.intersection(box(minx - 1.0, miny - 1.0, mx, maxy + 1.0))
        b = poly.intersection(box(mx, miny - 1.0, maxx + 1.0, maxy + 1.0))

    pieces: list[Polygon] = []
    for sub in _extract_polys(a) + _extract_polys(b):
        pieces.extend(_split_holes_recursive(sub, depth + 1))
    return pieces


def _slice_on_grid(poly: Any, step_m: float = 14.0) -> list[Any]:
    """Slice a simple polygon across a regular world-XY grid so sloped draping is smooth."""
    if box is None:
        return [poly]
    minx, miny, maxx, maxy = poly.bounds
    if maxx - minx <= step_m * 1.1 and maxy - miny <= step_m * 1.1:
        return [poly]
    gx0 = math.floor(minx / step_m) * step_m
    gy0 = math.floor(miny / step_m) * step_m
    out: list[Any] = []
    x = gx0
    while x < maxx - 1e-4:
        nx = x + step_m
        y = gy0
        while y < maxy - 1e-4:
            ny = y + step_m
            piece = poly.intersection(box(x, y, nx, ny))
            for sub in _extract_polys(piece):
                out.extend(_split_holes_recursive(sub))
            y = ny
        x = nx
    return out


def _poly_from_raw(raw: Any) -> Any | None:
    if Polygon is None:
        return None
    if isinstance(raw, dict):
        ext = raw.get("outer") or raw.get("pts") or raw.get("footprint_xy") or []
        holes = raw.get("holes") or []
    elif isinstance(raw, (list, tuple)):
        if raw and isinstance(raw[0], (list, tuple)) and isinstance(raw[0][0], (list, tuple)):
            ext, holes = raw[0], raw[1:]
        else:
            ext, holes = raw, []
    else:
        return None
    if len(ext) < 3:
        return None
    clean_holes = [[(float(p[0]), float(p[1])) for p in h] for h in holes if len(h) >= 3]
    p = Polygon([(float(p[0]), float(p[1])) for p in ext], clean_holes).buffer(0)
    return p if isinstance(p, Polygon) and p.area >= 0.5 else None


def _emit_ring_curbs(
    curb_bucket: dict[str, list[Any]],
    ring_coords: list[tuple[float, float]],
    sampler: GridHeightSampler,
    lift_m: float,
    curb_h: float,
    is_outer: bool,
    step_m: float = 12.0,
) -> int:
    """Emit crisp vertical sidewalk curb skirts along ring edges inside the block interior."""
    pts = list(ring_coords[:-1])
    if len(pts) < 3:
        return 0
    # Ensure outward normal matches exterior (CCW) vs hole (CW)
    area2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    if (is_outer and area2 < 0) or (not is_outer and area2 > 0):
        pts.reverse()

    added_tris = 0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        dx, dy = x1 - x0, y1 - y0
        seg_len = math.hypot(dx, dy)
        if seg_len < 0.35:
            continue
        nx, ny = dy / seg_len, -dx / seg_len
        n_sub = max(1, int(math.ceil(seg_len / step_m)))
        for s in range(n_sub):
            t0, t1 = s / n_sub, (s + 1) / n_sub
            ax, ay = x0 + dx * t0, y0 + dy * t0
            bx, by = x0 + dx * t1, y0 + dy * t1
            zt0 = sampler.z_at(ax, ay) + lift_m
            zt1 = sampler.z_at(bx, by) + lift_m
            _append_quad(
                curb_bucket,
                (ax, ay, zt0 - curb_h),
                (bx, by, zt1 - curb_h),
                (bx, by, zt1),
                (ax, ay, zt0),
                (nx, ny, 0.0),
                (seg_len / n_sub) / UV_TILE_METRES,
                curb_h / UV_TILE_METRES,
            )
            added_tris += 2
    return added_tris


def drape_polygons_to_bucket(
    bucket: dict[str, list[Any]],
    poly_items: list[Any],
    sampler: GridHeightSampler,
    lift_m: float,
    *,
    grid_step_m: float = 14.0,
    curb_bucket: dict[str, list[Any]] | None = None,
    curb_h: float = 0.0,
    max_tris: int | None = None,
) -> int:
    """Drape real Planimetric/OSM polygons onto the sloped ground grid.

    ``max_tris`` is a hard cap on triangles emitted by this call (curbs included).
    """
    from .glb_exporter import _parse_footprint_xy, _signed_area_2d, _triangulate_ccw_polygon

    ox, oy = sampler.uv_origin
    tris_added = 0

    for item in poly_items:
        if max_tris is not None and tris_added >= max_tris:
            break
        heading_deg = float(item.get("heading_deg", 0.0)) if isinstance(item, dict) else None
        poly = _poly_from_raw(item)
        if poly is None:
            continue

        ca = sa = None
        if heading_deg is not None and abs(heading_deg) > 1e-3:
            rad = math.radians(-heading_deg)
            ca, sa = math.cos(rad), math.sin(rad)

        if curb_bucket is not None and curb_h > 0.0:
            perim = poly.exterior.length + sum(h.length for h in poly.interiors)
            n_verts = len(poly.exterior.coords) + sum(len(h.coords) for h in poly.interiors)
            curb_cost = 2 * (int(math.ceil(perim / 12.0)) + n_verts)
            if max_tris is None or tris_added + curb_cost <= max_tris:
                tris_added += _emit_ring_curbs(curb_bucket, list(poly.exterior.coords), sampler, lift_m, curb_h, True)
                for hole in poly.interiors:
                    tris_added += _emit_ring_curbs(curb_bucket, list(hole.coords), sampler, lift_m, curb_h, False)

        for simple in _split_holes_recursive(poly):
            for cell_poly in _slice_on_grid(simple, step_m=grid_step_m):
                raw_coords = list(cell_poly.exterior.coords)[:-1]
                if len(raw_coords) < 3:
                    continue
                try:
                    pts = _parse_footprint_xy(raw_coords)
                except ValueError:
                    continue
                if abs(_signed_area_2d(pts)) < 0.08:
                    continue
                if _signed_area_2d(pts) < 0.0:
                    pts.reverse()
                tri_list = _triangulate_ccw_polygon(pts)
                if not tri_list:
                    continue
                if max_tris is not None and tris_added + len(tri_list) > max_tris:
                    return tris_added

                base_idx = len(bucket["positions"])
                g_pts = [(x, y, sampler.z_at(x, y) + lift_m) for x, y in pts]

                # Compute smooth triangle-averaged vertex normals
                acc = [[0.0, 0.0, 0.0] for _ in g_pts]
                for ia, ib, ic in tri_list:
                    pa, pb, pc = g_pts[ia], g_pts[ib], g_pts[ic]
                    ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
                    vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
                    nx = uy * vz - uz * vy
                    ny = uz * vx - ux * vz
                    nz = ux * vy - uy * vx
                    for idx in (ia, ib, ic):
                        acc[idx][0] += nx
                        acc[idx][1] += ny
                        acc[idx][2] += nz

                for idx, (gx, gy, gz) in enumerate(g_pts):
                    nx, ny, nz = acc[idx]
                    nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                    bucket["positions"].append(_to_gltf(gx, gy, gz))
                    bucket["normals"].append(_nrm_gltf(nx / nlen, ny / nlen, nz / nlen))
                    wx, wy = gx + ox, gy + oy
                    if ca is not None and sa is not None:
                        rx = wx * ca - wy * sa
                        ry = wx * sa + wy * ca
                        bucket["uvs"].append([rx / UV_TILE_METRES, ry / UV_TILE_METRES])
                    else:
                        bucket["uvs"].append([wx / UV_TILE_METRES, wy / UV_TILE_METRES])

                for ia, ib, ic in tri_list:
                    bucket["indices"].extend([base_idx + ia, base_idx + ib, base_idx + ic])
                    tris_added += 1

    return tris_added


def drape_curb_edges_to_bucket(
    bucket: dict[str, list[Any]],
    curb_edges: list[dict[str, Any]],
    sampler: GridHeightSampler,
    *,
    road_lift_m: float,
    walk_lift_m: float,
    max_tris: int | None = None,
) -> int:
    """Emit a vertical curb face on every derived road/sidewalk boundary segment.

    Each face runs from the roadway surface up to the sidewalk surface and faces the road
    (``nx, ny`` from ``src.gis.curb_edges``), so the step height is exactly the lift difference.
    """
    tris = 0
    for rec in curb_edges:
        if max_tris is not None and tris + 2 > max_tris:
            break
        coords = rec.get("coords") or []
        if len(coords) < 2:
            continue
        (x0, y0), (x1, y1) = (float(coords[0][0]), float(coords[0][1])), (float(coords[-1][0]), float(coords[-1][1]))
        nx, ny = float(rec.get("nx", 0.0)), float(rec.get("ny", 0.0))
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg < 0.05:
            continue
        # _append_quad's front face is (p1 - p0) x +Z; flip the run if that points away from the road.
        dx, dy = x1 - x0, y1 - y0
        if dy * nx - dx * ny < 0.0:
            x0, y0, x1, y1 = x1, y1, x0, y0
        z0, z1 = sampler.z_at(x0, y0), sampler.z_at(x1, y1)
        _append_quad(
            bucket,
            (x0, y0, z0 + road_lift_m),
            (x1, y1, z1 + road_lift_m),
            (x1, y1, z1 + walk_lift_m),
            (x0, y0, z0 + walk_lift_m),
            (nx, ny, 0.0),
            seg / UV_TILE_METRES,
            max(0.01, walk_lift_m - road_lift_m) / UV_TILE_METRES,
        )
        tris += 2
    return tris


def drape_fences_to_bucket(
    metal_bucket: dict[str, list[Any]],
    concrete_bucket: dict[str, list[Any]],
    grass_bucket: dict[str, list[Any]],
    fences: list[dict[str, Any]],
    sampler: GridHeightSampler,
    max_tris: int = 2400,
) -> int:
    """Emit sloped 3D real fences, retaining walls, hedges, and athletic-court cages."""
    tris = 0
    for rec in fences:
        if tris >= max_tris:
            break
        coords = rec.get("coords") or []
        if len(coords) < 2:
            continue
        kind = str(rec.get("kind", "fence")).lower()
        height = float(rec.get("height", 3.2 if kind == "court_fence" else (1.45 if "wall" in kind else 1.15)))
        is_wall = "wall" in kind
        is_hedge = kind == "hedge"
        bucket = concrete_bucket if is_wall else (grass_bucket if is_hedge else metal_bucket)
        step_m = 6.0 if (is_wall or is_hedge) else 3.4
        thick = 0.28 if is_wall else (0.55 if is_hedge else 0.08)

        for i in range(len(coords) - 1):
            x0, y0 = float(coords[i][0]), float(coords[i][1])
            x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
            seg_len = math.hypot(x1 - x0, y1 - y0)
            if seg_len < 0.3:
                continue
            n_sub = max(1, int(math.ceil(seg_len / step_m)))
            for s in range(n_sub):
                if tris >= max_tris:
                    break
                t0, t1 = s / n_sub, (s + 1) / n_sub
                ax, ay = x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0
                bx, by = x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1
                za = sampler.z_at(ax, ay) + 0.06
                zb = sampler.z_at(bx, by) + 0.06

                if is_wall or is_hedge:
                    _append_sloped_beam(bucket, ax, ay, za, bx, by, zb, thick, height)
                    tris += 6
                else:
                    # Top rail + bottom rail (+ mid rail for 3.2m basketball court fences)
                    rail_offsets = [0.14, height - 0.08]
                    if height >= 2.3:
                        rail_offsets.append(height * 0.52)
                    for ro in rail_offsets:
                        _append_sloped_beam(bucket, ax, ay, za + ro, bx, by, zb + ro, thick, 0.07)
                        tris += 6
                    # Start post (+ closing post at end of polyline)
                    append_oriented_box(bucket, bucket, ax, ay, 0.09, 0.09, za, height + 0.04)
                    tris += 10
            if not is_wall and not is_hedge and tris < max_tris:
                ex, ey = float(coords[-1][0]), float(coords[-1][1])
                append_oriented_box(bucket, bucket, ex, ey, 0.09, 0.09, sampler.z_at(ex, ey) + 0.06, height + 0.04)
                tris += 10
    return tris


def emit_building_arch_details(
    buckets: dict[str, dict[str, list[Any]]],
    pts_raw: list[tuple[float, float]],
    base_z: float,
    height: float,
    btype: Any,
    wall_mat: str,
    *,
    sampler: GridHeightSampler | None = None,
    has_parts: bool = False,
    allow_parapet: bool = True,
    is_mlo_open: bool = False,
    facade_recipe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit source-derived clean-IP facade/roof details for one building.

    ``facade_recipe`` is a classification made from the building's public
    footprint, height and land-use attributes.  It never contains copied
    signs, address text, a logo, or a photographic facade.  It gives a narrow
    rowhouse a stoop and vertical window rhythm, a mixed-use building a
    transparent ground-floor bay, and a larger apartment house a denser
    regular facade -- instead of assigning every source building the same
    brick box treatment.
    """
    if len(pts_raw) < 3 or height < 7.0:
        return {}
    pts = _ensure_ccw(pts_raw)
    top_z = base_z + height
    btype_str = str(btype).strip().lower()
    is_project = btype_str in ("5", "project", "project_tower", "nycha")

    concrete_bucket = buckets["WallSurface_Concrete"]
    wall_bucket = buckets[wall_mat]
    glass_bucket = buckets["WallSurface_Glass"]
    metal_bucket = buckets.get("Fence_Metal", concrete_bucket)
    sidewalk_bucket = buckets.get("Ground_Concrete", concrete_bucket)

    longest_edge: tuple[float, float, float, float, float] | None = None
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        elen = math.hypot(x1 - x0, y1 - y0)
        if elen >= 0.8 and (longest_edge is None or elen > longest_edge[4]):
            longest_edge = (x0, y0, x1, y1, elen)
        if allow_parapet and elen >= 1.2:
            ux, uy = (x1 - x0) / elen, (y1 - y0) / elen
            nx, ny = uy, -ux
            mx, my = (x0 + x1) * 0.5 - nx * 0.16, (y0 + y1) * 0.5 - ny * 0.16
            parapet_h = 0.85 if is_project else 0.55
            # Concrete top cap (NOT RoofSurface_Tar, keeping navmesh compilation fast)
            append_oriented_box(wall_bucket, concrete_bucket, mx, my, elen, 0.34, top_z, parapet_h, ux, uy)

    recipe = facade_recipe or {}
    family = str(recipe.get("family") or "").strip().lower()
    try:
        variant = int(recipe.get("variant", 0))
    except (TypeError, ValueError):
        variant = 0
    try:
        floor_count = max(1, min(120, int(recipe.get("floor_count", round(height / 3.25)))))
    except (TypeError, ValueError):
        floor_count = max(1, min(120, round(height / 3.25)))

    # The longest public-footprint edge is an intentionally conservative
    # facade proxy.  A dedicated frontage source can replace it later, but it
    # yields visible, deterministic architecture now without inventing a real
    # shop name or copying a photographed elevation.
    if longest_edge is not None and family:
        x0, y0, x1, y1, elen = longest_edge
        ux, uy = (x1 - x0) / elen, (y1 - y0) / elen
        nx, ny = uy, -ux  # exterior/right normal of a CCW perimeter
        floor_h = max(2.55, height / floor_count)
        facade_z = (sampler.z_at((x0 + x1) * 0.5, (y0 + y1) * 0.5) if sampler is not None else base_z) + 0.10

        # A shallow clean-IP glass inset layer establishes actual window
        # placement at street level.  It is geometry, not a deceptive texture
        # or a claimed replica of a particular address.  Cap panels hard so a
        # dense block stays inside the tile's streaming triangle budget.
        if family not in ("industrial_lowrise", "campus_tower") and elen >= 4.2:
            cols = min(5, max(2, int(elen / (3.0 if family == "rowhouse_brownstone" else 3.8))))
            shown_floors = min(4, max(1, floor_count - (1 if family == "mixed_use_streetfront" else 0)))
            panel_w = min(1.35, max(0.68, (elen / cols) * 0.46))
            panel_h = min(1.65, max(1.05, floor_h * 0.53))
            for level in range(shown_floors):
                z = facade_z + floor_h * (level + 0.34)
                # Reserve the ground floor of a mixed-use building for bays.
                if family == "mixed_use_streetfront" and level == 0:
                    continue
                for col in range(cols):
                    t = (col + 0.5) / cols
                    px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                    append_oriented_box(
                        glass_bucket, metal_bucket,
                        px + nx * 0.045, py + ny * 0.045,
                        panel_w, 0.09, z, panel_h, ux, uy,
                    )

        if family == "mixed_use_streetfront" and elen >= 5.0:
            bays = min(4, max(2, int(elen / 3.2)))
            bay_w = min(2.25, (elen / bays) * 0.72)
            bay_h = min(3.6, max(2.6, floor_h * 1.05))
            for col in range(bays):
                t = (col + 0.5) / bays
                px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                append_oriented_box(glass_bucket, metal_bucket, px + nx * 0.06, py + ny * 0.06,
                                    bay_w, 0.12, facade_z + 0.08, bay_h, ux, uy)
            # A plain awning/cornice is intentionally unbranded.
            append_oriented_box(metal_bucket, metal_bucket, (x0 + x1) * 0.5 + nx * 0.42,
                                (y0 + y1) * 0.5 + ny * 0.42, min(elen * 0.88, 14.0), 0.85,
                                facade_z + bay_h - 0.12, 0.14, ux, uy)

        if family == "rowhouse_brownstone" and elen >= 4.5:
            # Small stacked stoop placed outside the inferred frontage; unlike
            # an arbitrary plaza it is tied to this individual narrow parcel.
            stair_w = min(3.2, max(1.7, elen * 0.38))
            for step in range(4):
                depth = 0.48 + step * 0.30
                append_oriented_box(
                    concrete_bucket, concrete_bucket,
                    (x0 + x1) * 0.5 + nx * (0.34 + depth * 0.5),
                    (y0 + y1) * 0.5 + ny * (0.34 + depth * 0.5),
                    stair_w, depth, facade_z, 0.16 * (step + 1), ux, uy,
                )
            append_oriented_box(glass_bucket, metal_bucket, (x0 + x1) * 0.5 + nx * 0.055,
                                (y0 + y1) * 0.5 + ny * 0.055, 1.15, 0.10,
                                facade_z + 0.62, min(2.25, floor_h * 0.72), ux, uy)

        # Cornice changes the skyline and breaks the repeated flat brick-box
        # silhouette.  Its small depth is suitable for clean generated art and
        # does not copy a distinctive protected facade ornament.
        if family in ("rowhouse_brownstone", "tenement_midrise", "prewar_apartment", "mixed_use_streetfront"):
            cornice_d = 0.30 + 0.05 * (variant % 3)
            append_oriented_box(wall_bucket, concrete_bucket,
                                (x0 + x1) * 0.5 + nx * cornice_d * 0.5,
                                (y0 + y1) * 0.5 + ny * cornice_d * 0.5,
                                elen + 0.18, cornice_d, top_z - 0.55, 0.34, ux, uy)

    # Central brick/concrete elevator bulkhead & stair penthouse (skip if real OSM building:part tiers already exist)
    min_x, max_x = min(p[0] for p in pts), max(p[0] for p in pts)
    min_y, max_y = min(p[1] for p in pts), max(p[1] for p in pts)
    span = min(max_x - min_x, max_y - min_y)
    if (not has_parts) and height >= 14.0 and span >= 8.0 and longest_edge is not None:
        ax, ay = _interior_anchor(pts)
        ux = (longest_edge[2] - longest_edge[0]) / longest_edge[4]
        uy = (longest_edge[3] - longest_edge[1]) / longest_edge[4]
        bh_u = min(5.4, span * 0.35) if is_project else min(4.2, span * 0.28)
        bh_v = min(4.6, span * 0.31) if is_project else min(3.6, span * 0.26)
        bh_h = 4.4 if is_project else 3.1
        bulk_mat = wall_bucket if is_project else concrete_bucket
        append_oriented_box(bulk_mat, concrete_bucket, ax, ay, bh_u, bh_v, top_z, bh_h, ux, uy)
        if height >= 26.0:
            append_oriented_box(
                bulk_mat, concrete_bucket, ax, ay, bh_u * 0.56, bh_v * 0.56, top_z + bh_h, 2.2, ux, uy
            )

    # Ground-floor lobby entrance canopy seated accurately at sloped door ground_z
    portal_info: dict[str, Any] = {}
    if longest_edge is not None and longest_edge[4] >= 6.5 and height >= 8.5 and (is_project or height >= 16.0):
        x0, y0, x1, y1, elen = longest_edge
        ux, uy = (x1 - x0) / elen, (y1 - y0) / elen
        nx, ny = uy, -ux
        ex, ey = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        door_z = (sampler.z_at(ex, ey) if sampler is not None else base_z) + 0.14
        canopy_w = min(3.8, elen * 0.42)
        canopy_d = 1.55
        append_oriented_box(
            concrete_bucket, concrete_bucket, ex + nx * (canopy_d * 0.5), ey + ny * (canopy_d * 0.5),
            canopy_w, canopy_d, door_z + 3.15, 0.24, ux, uy
        )
        if not is_mlo_open:
            append_oriented_box(
                metal_bucket, metal_bucket, ex + nx * 0.07, ey + ny * 0.07, 2.3, 0.14, door_z, 2.65, ux, uy
            )
            append_oriented_box(
                glass_bucket, glass_bucket, ex + nx * 0.12, ey + ny * 0.12, 1.9, 0.08, door_z + 0.12, 2.35, ux, uy
            )
        portal_info = {
            "x": round(ex, 3),
            "y": round(ey, 3),
            "z": round(door_z, 3),
            "heading_deg": round(math.degrees(math.atan2(-nx, ny)), 2),
        }
    return portal_info


def emit_real_nyc_block_details(
    buckets: dict[str, dict[str, list[Any]]],
    buildings: list[dict[str, Any]],
    *,
    ground_quad: Any = None,
    real_features: dict[str, Any] | None = None,
    arch_details: bool = False,
    max_tris: int = 20_000,
) -> None:
    """Drapes 1:1 NYC sidewalks, parking lots, lawns, courts, fences & arch details within `max_tris`."""
    from .glb_exporter import _parse_footprint_xy, _resolve_wall_material

    sampler = GridHeightSampler(ground_quad)

    def current_tris() -> int:
        return sum(len(b["indices"]) // 3 for b in buckets.values())

    # Priority 2: Real 1:1 ground overlays.  Road pavement comes first so
    # the exact surveyed roadway silhouette replaces the coarse ground grid;
    # sidewalks, parking and landscape are subsequently layered at their
    # proper elevations.
    if real_features:
        # Source layers can contain overlapping rows for one physical surface
        # (notably multi-sport courts).  Canonicalize them once before
        # tessellation so the renderer never emits stacked ground triangles.
        from src.gis.ground_topology import canonicalize_ground_features
        real_features = canonicalize_ground_features(real_features)
        est_rem = max_tris - current_tris()
        # Use finer 14m draping grid unless a dense skyscraper block needs 24m grid to fit budget
        grid_step = 14.0 if est_rem > 10_500 else 26.0
        curb_bucket = buckets["WallSurface_Concrete"] if est_rem > 8_500 else None

        if real_features.get("road_pavements") and current_tris() < max_tris - 2200:
            drape_polygons_to_bucket(
                buckets["Ground_Asphalt"],
                real_features["road_pavements"],
                sampler,
                lift_m=0.04,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        if real_features.get("parking_lots") and current_tris() < max_tris - 1800:
            drape_polygons_to_bucket(
                buckets["Ground_Parking"],
                real_features["parking_lots"],
                sampler,
                lift_m=0.06,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        if real_features.get("grass_lawns") and current_tris() < max_tris - 1400:
            drape_polygons_to_bucket(
                buckets["Ground_Grass"],
                real_features["grass_lawns"],
                sampler,
                lift_m=0.08,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        if real_features.get("athletic_courts") and current_tris() < max_tris - 1200:
            court_polys = [c["poly"] if isinstance(c, dict) and "poly" in c else c for c in real_features["athletic_courts"]]
            drape_polygons_to_bucket(
                buckets["Ground_Concrete"],
                court_polys,
                sampler,
                lift_m=0.11,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        # Curbs come from the surveyed road/sidewalk boundary when it was derived; the legacy
        # "every sidewalk edge" skirt is only a fallback for callers without curb_edges.
        curb_edges = real_features.get("curb_edges") or []
        walk_lift = 0.19 if curb_edges else 0.14
        if real_features.get("sidewalks") and current_tris() < max_tris - 900:
            drape_polygons_to_bucket(
                buckets["Ground_Concrete"],
                real_features["sidewalks"],
                sampler,
                lift_m=walk_lift,
                grid_step_m=grid_step,
                curb_bucket=None if curb_edges else curb_bucket,
                curb_h=0.14 if (curb_bucket is not None and not curb_edges) else 0.0,
                max_tris=max(0, max_tris - current_tris() - 250),
            )
        if curb_edges and current_tris() < max_tris - 300:
            drape_curb_edges_to_bucket(
                buckets["Ground_Concrete"],
                curb_edges,
                sampler,
                road_lift_m=0.04,
                walk_lift_m=walk_lift,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        # Priority 3: Real fences, retaining walls & court cages
        rem_for_fence = max_tris - current_tris() - 400
        if real_features.get("fences") and rem_for_fence > 180:
            drape_fences_to_bucket(
                buckets["Fence_Metal"],
                buckets["WallSurface_Concrete"],
                buckets["Ground_Grass"],
                real_features["fences"],
                sampler,
                max_tris=min(2400, rem_for_fence),
            )

    # Priority 4: Architectural bulkheads, canopies & parapets (guard budget closely!)
    if arch_details:
        allow_parapets = (max_tris - current_tris()) > 3500 and len(buildings) <= 32
        # Prioritize tall/project buildings first so landmark & project towers always get bulkheads/canopies
        ranked = sorted(
            buildings,
            key=lambda b: (str(b.get("btype")) == "5", float(b.get("height", 0.0))),
            reverse=True,
        )
        for bld in ranked:
            if bld.get("infra") or bld.get("skip_shell"):
                continue
            # Source-fidelity exports explicitly mark buildings whose facade
            # is not covered by a lawful individual reference.  Retain their
            # exact massing, but never fill the data gap with generic windows,
            # stoops, canopies, or storefronts.
            if bld.get("facade_details_allowed") is False:
                continue
            rem = max_tris - current_tris()
            if rem < 280:
                break
            try:
                pts_clean = _parse_footprint_xy(bld["footprint_xy"])
            except ValueError:
                continue
            wall_mat = _resolve_wall_material(bld.get("btype"))
            variety = resolve_building_material_variety(bld)
            raw_parts = bld.get("building_parts") if isinstance(bld.get("building_parts"), list) else []
            has_setback_parts = bool(raw_parts) or bool(bld.get("has_parts"))
            base_z_b = float(bld.get("base_z", 0.0))
            full_h = float(bld["height"])

            # When a building has setback building_parts, clamp the base-footprint tiered facade
            # to the lower podium height so cornices/windows never float around a narrower upper tower.
            facade_h = full_h
            if raw_parts:
                lower_parts = [p for p in raw_parts if float(p.get("min_height", 0.0)) <= 0.5]
                if lower_parts:
                    facade_h = max(4.5, float(lower_parts[0].get("height", full_h)))

            if bld.get("use_tiered_facade_3d", True) and rem > 900:
                recipe = bld.get("facade_recipe") if isinstance(bld.get("facade_recipe"), dict) else {}
                build_tiered_facade_3d(
                    buckets,
                    _ensure_ccw(pts_clean),
                    base_z=base_z_b,
                    height=facade_h,
                    wall_mat=variety.get("wall_material", wall_mat),
                    family=str(recipe.get("family") or ("highrise_campus" if str(bld.get("btype")) == "5" else "tenement_midrise")),
                    floor_count=int(recipe.get("floor_count") or max(1, round(facade_h / 3.25))),
                    wall_rgb=variety.get("wall_rgb"),
                )

            if raw_parts and allow_parapets and rem > 1600:
                # Emit roof coping/parapets strictly on EACH part's own footprint & roof elevation
                parapet_mat = buckets.get("WallSurface_Concrete_Plain", buckets["WallSurface_Concrete"])
                wall_b = buckets.get(variety.get("wall_material", wall_mat), buckets[wall_mat])
                for part in raw_parts:
                    pfp = part.get("footprint_xy")
                    if not pfp:
                        continue
                    try:
                        p_pts = _ensure_ccw(_parse_footprint_xy(pfp))
                    except ValueError:
                        continue
                    p_top = base_z_b + float(part.get("height", 0.0))
                    for pi in range(len(p_pts)):
                        px0, py0 = p_pts[pi]
                        px1, py1 = p_pts[(pi + 1) % len(p_pts)]
                        pelen = math.hypot(px1 - px0, py1 - py0)
                        if pelen >= 1.2:
                            ux, uy = (px1 - px0) / pelen, (py1 - py0) / pelen
                            nx, ny = uy, -ux
                            mx, my = (px0 + px1) * 0.5 - nx * 0.16, (py0 + py1) * 0.5 - ny * 0.16
                            append_oriented_box(wall_b, parapet_mat, mx, my, pelen, 0.34, p_top, 0.55, ux, uy)

            emit_building_arch_details(
                buckets,
                pts_clean,
                base_z=base_z_b,
                height=facade_h if raw_parts else full_h,
                btype=bld.get("btype"),
                wall_mat=wall_mat,
                sampler=sampler,
                has_parts=has_setback_parts,
                allow_parapet=(allow_parapets and rem > 1600 and not raw_parts),
                is_mlo_open=bool(bld.get("mlo_open_portal")),
                facade_recipe=bld.get("facade_recipe") if isinstance(bld.get("facade_recipe"), dict) else None,
            )
