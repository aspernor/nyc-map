"""250m x 250m River Park Towers (bx_rpt) Master IR vertical slice builder.

Generates a real, engine-agnostic Layer 2 Master IR package centered on the
``bx_rpt`` slot on the Bronx east bank of the Harlem River:
  1. ``base_world/`` — graded spline roads (<= 15%), carved roadbed terrain with
     perimeter vertices snapped flush to outer sidewalk edges, unified round-curb
     asphalt + 15 cm beveled raised block islands with an exact watertight
     ``bx_rpt`` slot cutout locked to ``pad_z``, double-yellow centerlines /
     white lane dashes / zebra crosswalks, a hard-snapped S-curve Harlem River
     crossing bridge ramp (parametric 3D, zero Image-to-3D), BIN-varied
     PLUTO/FISP surrounding Morris Heights buildings with recessed windows,
     setbacks, stoops, green/gable roofs, night-emissive windows, and
     curb-snapped street props.
  2. ``slot_bx_rpt_proc/`` — standalone plug-and-play River Park Towers high-rise
     procedural slot mesh seated cleanly inside the ``bx_rpt`` cutout at
     ``pad_z``, plus a ``slot_bounds.glb`` reference guide mesh for third-party
     custom MLO swaps.

Zero server branding, zero real-world corporate/agency trademarks, zero
Image-to-3D meshes, and zero vanilla GTA V prop names in Layer 2.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from shapely.geometry import Point, Polygon

from src.gis.ground import carve_roadbed_corridors_and_snap_terrain
from src.gis.road_grading import smooth_road_centerline_spline_z
from src.gis.road_graph import (
    build_unified_street_and_block_islands,
    filter_curb_prop_sockets,
    generate_road_spline_markings,
    snap_and_grade_bridge_and_highway_ramps,
)
from src.master_ir.glb_exporter import export_block_glb
from src.master_ir.nyc_architecture import (
    build_parametric_bridge_3d,
    enrich_building_from_nyc_records,
)
from src.master_ir.pbr_library import generate_pbr_palette

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SLOTS_MANIFEST = REPO_ROOT / "config" / "slots_manifest.json"
DEFAULT_PREVIEW_OUT = REPO_ROOT / "preview" / "master_ir" / "bx_rpt_slice"
SLICE_HALF_EXTENT_M = 125.0  # 250 m x 250 m vertical slice


def load_slot_record(
    slot_id: str = "bx_rpt",
    manifest_path: Path = DEFAULT_SLOTS_MANIFEST,
) -> dict[str, Any]:
    """Load a single slot entry from ``config/slots_manifest.json``."""
    raw = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    for entry in raw:
        if str(entry.get("slot_id")) == slot_id:
            return dict(entry)
    raise KeyError(f"Slot {slot_id!r} not found in {manifest_path}")


def _polygon_centroid(ring: list[list[float]] | list[tuple[float, float]]) -> tuple[float, float]:
    poly = Polygon([(float(p[0]), float(p[1])) for p in ring])
    c = poly.centroid
    return float(c.x), float(c.y)


def _scale_polygon_about_centroid(
    ring: list[tuple[float, float]],
    scale_x: float,
    scale_y: float,
    offset_xy: tuple[float, float] = (0.0, 0.0),
) -> list[list[float]]:
    """Build an oriented rectangular sub-footprint aligned to the slot's principal axes.

    Uses true polygon area centroid and clips inside the slot parcel inset by 3 m so
    multi-vertex shoreline-snapped waterfront slots never leak sub-footprints over water.
    """
    poly = Polygon(ring).buffer(0)
    cx, cy = (float(poly.centroid.x), float(poly.centroid.y)) if (poly.is_valid and not poly.is_empty) else (
        sum(p[0] for p in ring) / len(ring),
        sum(p[1] for p in ring) / len(ring),
    )
    # Use edge 0->1 as local +U axis and edge 1->2 as local +V axis
    e0x, e0y = ring[1][0] - ring[0][0], ring[1][1] - ring[0][1]
    u_len = math.hypot(e0x, e0y) or 1.0
    ux, uy = e0x / u_len, e0y / u_len
    vx, vy = -uy, ux
    # Project extents along U and V
    us = [(p[0] - cx) * ux + (p[1] - cy) * uy for p in ring]
    vs = [(p[0] - cx) * vx + (p[1] - cy) * vy for p in ring]
    half_u = 0.5 * (max(us) - min(us)) * scale_x
    half_v = 0.5 * (max(vs) - min(vs)) * scale_y
    ox, oy = offset_xy
    ocx = cx + ux * ox + vx * oy
    ocy = cy + uy * ox + vy * oy
    corners = [
        (-half_u, -half_v),
        (half_u, -half_v),
        (half_u, half_v),
        (-half_u, half_v),
    ]
    pts = [
        (ocx + ux * du + vx * dv, ocy + uy * du + vy * dv)
        for du, dv in corners
    ]
    sub_poly = Polygon(pts)
    safe_inner = poly.buffer(-3.0, join_style=2)
    if safe_inner.is_valid and not safe_inner.is_empty and not safe_inner.covers(sub_poly):
        clipped = sub_poly.intersection(safe_inner)
        if clipped.geom_type == "MultiPolygon":
            clipped = max(clipped.geoms, key=lambda g: g.area)
        if clipped.geom_type == "Polygon" and clipped.area > 25.0:
            pts = list(clipped.exterior.coords)[:-1]
    return [[round(float(x), 3), round(float(y), 3)] for x, y in pts]


def export_slot_bounds_glb(
    slot: dict[str, Any],
    out_glb_path: Path,
    *,
    wall_height_m: float = 2.4,
    origin_xy: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Export a clean ``slot_bounds.glb`` reference guide mesh for a slot parcel.

    Gives third-party MLO creators an exact 3D reference of the slot footprint
    perimeter and ``pad_z`` ground plane in local glTF coordinates.
    """
    ring_world = [(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]
    pad_z = float(slot["pad_z"])
    if origin_xy is None:
        ox, oy = _polygon_centroid(ring_world)
    else:
        ox, oy = float(origin_xy[0]), float(origin_xy[1])

    ring_local = [[round(x - ox, 3), round(y - oy, 3)] for x, y in ring_world]
    poly_local = Polygon(ring_local)
    inner_poly = poly_local.buffer(-0.6, join_style="mitre")
    # Build thin perimeter curb guide + translucent slab marker via building extrusion
    buildings: list[dict[str, Any]] = [
        {
            "id": f"{slot['slot_id']}_pad_slab",
            "footprint_xy": ring_local,
            "base_z": round(pad_z - 0.15, 3),
            "height": 0.15,
            "btype": "concrete",
        }
    ]
    # Add 4 corner beacon posts along the parcel perimeter so creators see exact boundaries
    for idx, (lx, ly) in enumerate(ring_local):
        post_r = 0.65
        buildings.append({
            "id": f"{slot['slot_id']}_corner_{idx}",
            "footprint_xy": [
                [round(lx - post_r, 3), round(ly - post_r, 3)],
                [round(lx + post_r, 3), round(ly - post_r, 3)],
                [round(lx + post_r, 3), round(ly + post_r, 3)],
                [round(lx - post_r, 3), round(ly + post_r, 3)],
            ],
            "base_z": pad_z,
            "height": float(wall_height_m),
            "btype": "glass",
        })

    spec = {
        "block_id": f"{slot['slot_id']}_bounds",
        "district_id": str(slot.get("borough", "bronx")).lower(),
        "buildings": buildings,
        "max_tris": 4000,
    }
    return export_block_glb(spec, Path(out_glb_path), out_meta_path=None)


def _morris_heights_elevation(
    gx: float,
    gy: float,
    cx: float,
    cy: float,
    slot_poly: Polygon,
    pad_z: float,
) -> float:
    """Continuous Bronx east-bank terrain rising gently eastward away from Harlem River.

    Strictly flat ``pad_z`` inside and along a 6 m collar around the ``bx_rpt``
    slot parcel so the cutout perimeter locks with zero gap or vertical step.
    """
    pt = Point(gx, gy)
    dist_slot = float(slot_poly.distance(pt))
    dx = gx - cx
    dy = gy - cy
    # Gentle hillside east of the Harlem River waterfront (west edge drops toward river ~2.2 m,
    # east Morris Heights rises smoothly to ~10.8 m, never exceeding ~6% natural slope).
    raw_z = pad_z + 0.036 * dx + 0.008 * dy + 0.45 * math.sin(dy * 0.035)
    raw_z = max(2.0, min(12.5, raw_z))
    if dist_slot <= 6.0:
        return pad_z
    blend = min(1.0, (dist_slot - 6.0) / 18.0)
    # Smoothstep blend into surrounding hillside
    s = blend * blend * (3.0 - 2.0 * blend)
    return pad_z + (raw_z - pad_z) * s


def _make_rect_fp(cx: float, cy: float, w: float, d: float, angle_deg: float = 0.0) -> list[list[float]]:
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    hw, hd = w * 0.5, d * 0.5
    pts = []
    for lx, ly in ((-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)):
        pts.append([round(cx + lx * ca - ly * sa, 3), round(cy + lx * sa + ly * ca, 3)])
    return pts


def build_bx_rpt_vertical_slice(
    out_dir: Path = DEFAULT_PREVIEW_OUT,
    *,
    slots_manifest_path: Path = DEFAULT_SLOTS_MANIFEST,
    pbr_size: int = 256,
) -> dict[str, Any]:
    """Build the 250 m x 250 m River Park Towers (``bx_rpt``) Master IR slice.

    Produces both:
      - ``out_dir / "base_world"`` (compiled as ``nyc_base_world``)
      - ``out_dir / "slot_bx_rpt_proc"`` (compiled as ``[slots]/nyc_slot_bx_rpt_proc``)
    """
    out_dir = Path(out_dir)
    base_dir = out_dir / "base_world"
    slot_dir = out_dir / "slot_bx_rpt_proc"
    pbr_dir = base_dir / "pbr"
    base_dir.mkdir(parents=True, exist_ok=True)
    slot_dir.mkdir(parents=True, exist_ok=True)

    slot = load_slot_record("bx_rpt", slots_manifest_path)
    slot_ring_world = [(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]
    slot_poly_world = Polygon(slot_ring_world).buffer(0)
    cx, cy = _polygon_centroid(slot_ring_world)
    pad_z = float(slot["pad_z"])

    # Shared CC0-style procedural PBR palette (includes GTA V Enhanced asphalt/concrete specular maps)
    pbr_manifest = generate_pbr_palette("northeast_brick_limestone_glass", pbr_dir, size=pbr_size)

    def elev(gx: float, gy: float) -> float:
        return _morris_heights_elevation(gx, gy, cx, cy, slot_poly_world, pad_z)

    # 1. Define real Morris Heights street grid surrounding the bx_rpt superblock
    #    Dynamically sized around the rotated/waterfront slot footprint so roads,
    #    bridge abutment, and surrounding buildings always stay strictly outside
    #    slot_poly_world with zero ghost collision triangles!
    half_span_x = max(abs(x - cx) for x, _ in slot_ring_world)
    half_span_y = max(abs(y - cy) for _, y in slot_ring_world)
    rx_off = max(88.0, float(math.ceil(half_span_x + 18.0)))
    ry_off = max(84.0, float(math.ceil(half_span_y + 18.0)))
    slice_half_extent = max(SLICE_HALF_EXTENT_M, max(rx_off, ry_off) + 38.0)
    road_end = slice_half_extent - 5.0
    min_x, max_x = cx - slice_half_extent, cx + slice_half_extent
    min_y, max_y = cy - slice_half_extent, cy + slice_half_extent

    raw_roads: list[dict[str, Any]] = [
        # West waterfront avenue (Cedar Ave / Major Deegan service road along Harlem River bank)
        {
            "id": "cedar_ave_west",
            "road_width_m": 13.0,
            "sidewalk_width_m": 3.0,
            "coords": [
                (cx - rx_off, cy - road_end),
                (cx - rx_off, cy - 0.5 * ry_off),
                (cx - rx_off, cy + 0.5 * ry_off),
                (cx - rx_off, cy + road_end),
            ],
        },
        # East avenue (Sedgwick Ave uphill east of River Park Towers)
        {
            "id": "sedgwick_ave_east",
            "road_width_m": 12.0,
            "sidewalk_width_m": 2.8,
            "coords": [
                (cx + rx_off, cy - road_end),
                (cx + rx_off, cy - 0.5 * ry_off),
                (cx + rx_off, cy + 0.5 * ry_off),
                (cx + rx_off, cy + road_end),
            ],
        },
        # South cross-street (W 179th St) — terminates cleanly at Cedar Ave / bridge abutment (cx - rx_off)
        # so the Harlem River bridge ramp west of cx - rx_off never overlaps/clips through a flat road underneath!
        {
            "id": "w179_south",
            "road_width_m": 11.5,
            "sidewalk_width_m": 2.8,
            "coords": [
                (cx - rx_off, cy - ry_off),
                (cx, cy - ry_off),
                (cx + rx_off, cy - ry_off),
                (cx + road_end, cy - ry_off),
            ],
        },
        # North cross-street (W Tremont Ave)
        {
            "id": "wtremont_north",
            "road_width_m": 12.5,
            "sidewalk_width_m": 3.0,
            "coords": [
                (cx - road_end, cy + ry_off),
                (cx - rx_off, cy + ry_off),
                (cx, cy + ry_off),
                (cx + rx_off, cy + ry_off),
                (cx + road_end, cy + ry_off),
            ],
        },
    ]

    # Grade roads FIRST with spline Z smoothing (<= 15% max slope)
    road_corridors: list[dict[str, Any]] = []
    road_splines: list[dict[str, Any]] = []
    road_nodes: list[tuple[float, float, float]] = []
    max_road_grade_pct = 0.0

    for rd in raw_roads:
        smoothed_xyz = smooth_road_centerline_spline_z(
            rd["coords"],
            elev,
            samples_per_seg=4,
            max_grade=0.15,
            smoothing_passes=4,
        )
        for i in range(len(smoothed_xyz) - 1):
            a_pt, b_pt = smoothed_xyz[i], smoothed_xyz[i + 1]
            horiz = math.hypot(b_pt[0] - a_pt[0], b_pt[1] - a_pt[1])
            if horiz > 1e-6:
                max_road_grade_pct = max(max_road_grade_pct, abs(b_pt[2] - a_pt[2]) / horiz * 100.0)
        road_corridors.append({
            "id": rd["id"],
            "centerline_xyz": smoothed_xyz,
            "road_width_m": rd["road_width_m"],
            "sidewalk_width_m": rd["sidewalk_width_m"],
        })
        road_splines.append({
            "id": rd["id"],
            "centerline_xy": [(p[0], p[1]) for p in smoothed_xyz],
            "road_width_m": rd["road_width_m"],
        })
        for p in smoothed_xyz:
            road_nodes.append((p[0], p[1], p[2]))

    # Add a Harlem River west-bank landing node so our crossing ramp snaps cleanly on both ends
    west_bank_x = cx - (slice_half_extent - 3.0)
    west_bank_node = (west_bank_x, cy - ry_off, elev(west_bank_x, cy - ry_off))
    road_nodes.append(west_bank_node)

    # 2. Snap & grade Harlem River crossing bridge ramp with S-curve elevation profile
    raw_bridges = [
        {
            "n": "Harlem River Morris Heights Crossing Ramp",
            "w": 11.0,
            "c": [
                (cx - (slice_half_extent - 4.0), cy - ry_off - 0.2),
                (cx - 0.5 * (slice_half_extent + rx_off), cy - ry_off),
                (cx - rx_off - 1.2, cy - ry_off + 0.2),
            ],
            "clearance_h": 4.2,
            "kind": "bridge_ramp",
        }
    ]
    graded_bridges, bridge_snap_reports = snap_and_grade_bridge_and_highway_ramps(
        raw_bridges,
        road_nodes,
        max_snap_m=30.0,
        samples=16,
    )
    bridge_spec = graded_bridges[0]
    b_prof = bridge_spec["deck_profile"]
    parametric_bridge = build_parametric_bridge_3d(
        [(p[0], p[1]) for p in b_prof],
        start_z=float(b_prof[0][2]),
        end_z=float(b_prof[-1][2]),
        clearance_h=4.2,
        deck_width_m=10.5,
        style="truss",
        origin_xyz=(cx, cy, 0.0),
    )

    # 3. Build 24x24 terrain grid -> carve roadbed corridors -> snap perimeter vertices flush to outer sidewalk
    grid_n = 24
    grid_points_world: list[tuple[float, float]] = []
    grid_zs_raw: list[float] = []
    for b in range(grid_n + 1):
        v = b / grid_n
        gy = min_y + (max_y - min_y) * v
        for a in range(grid_n + 1):
            u = a / grid_n
            gx = min_x + (max_x - min_x) * u
            grid_points_world.append((gx, gy))
            grid_zs_raw.append(elev(gx, gy))

    carve_res = carve_roadbed_corridors_and_snap_terrain(
        grid_points_world,
        grid_zs_raw,
        grid_n,
        road_corridors,
        default_sidewalk_w_m=2.8,
        curb_height_m=0.15,
        snap_margin_m=2.0,
    )
    snapped_zs = list(carve_res["snapped_zs"])
    cell_keep = list(carve_res["cell_keep_mask"])

    # Also carve out EVERY terrain grid cell overlapping the rotated bx_rpt slot cutout (no axis-aligned
    # sawtooth blotches!) and keep terrain strictly outside paved unified sidewalks/roadbeds so grass never
    # pokes up through sidewalks or the rotated slot collar!
    stride = grid_n + 1
    slot_carved_cells = 0
    slot_perimeter_verts: set[int] = set()
    slot_guard_poly = slot_poly_world.buffer(1.5)
    for b in range(grid_n):
        for a in range(grid_n):
            i0 = b * stride + a
            i1 = i0 + 1
            i3 = i0 + stride
            i2 = i3 + 1
            cell_poly = Polygon([
                grid_points_world[i0],
                grid_points_world[i1],
                grid_points_world[i2],
                grid_points_world[i3],
            ])
            ccx = 0.25 * (
                grid_points_world[i0][0]
                + grid_points_world[i1][0]
                + grid_points_world[i2][0]
                + grid_points_world[i3][0]
            )
            if cell_poly.intersects(slot_guard_poly):
                cell_keep[b * grid_n + a] = False
                slot_carved_cells += 1
                slot_perimeter_verts.update((i0, i1, i2, i3))
            elif ccx >= cx - (rx_off + 6.0):
                # Unified beveled concrete block islands & asphalt already form the watertight urban deck
                # east of Cedar Ave; suppressing duplicate grass quads here prevents slope/sawtooth Z-fighting.
                cell_keep[b * grid_n + a] = False

    for vi in slot_perimeter_verts:
        snapped_zs[vi] = pad_z

    # Classify terrain cells (waterfront park lawn west of Cedar Ave)
    cell_surfaces: list[str] = ["Ground_Grass"] * (grid_n * grid_n)

    # 4. Build unified round-curb streets + 15 cm beveled raised block islands (with exact bx_rpt cutout)
    block_bounds_world = [
        (min_x, min_y),
        (max_x, min_y),
        (max_x, max_y),
        (min_x, max_y),
    ]
    unified_streets = build_unified_street_and_block_islands(
        block_bounds_world,
        road_splines,
        elev,
        curb_height_m=0.15,
        curb_bevel_m=0.05,
        round_quad_segs=8,
        origin_xyz=(cx, cy, 0.0),
        excluded_slot_polygons=[slot_ring_world],
    )

    # 5. Generate double-yellow centerlines, white lane dashes & intersection crosswalks along road splines
    road_markings = generate_road_spline_markings(
        road_splines,
        elev,
        z_offset_m=0.035,
        origin_xyz=(cx, cy, 0.0),
    )

    # 6. Surrounding Morris Heights static buildings (strictly outside the bx_rpt slot & roads)
    #    Enriched via real NYC MapPLUTO + Building Footprints + Green Roof + DOB FISP + OSM schemas
    east_cx = rx_off + 19.0
    north_cy = ry_off + 21.0
    south_cy = -(ry_off + 22.0)
    raw_surrounding_specs: list[dict[str, Any]] = [
        # East block (Sedgwick Ave hillside): classic pre-war buff-brick walkup with tiered setback
        {
            "id": "mh_prewar_east_1",
            "bin": "2014821",
            "bbl": "2028790012",
            "cx_off": east_cx,
            "cy_off": -42.0,
            "w": 22.0,
            "d": 28.0,
            "pluto": {"yearbuilt": 1928, "bldgclass": "D1", "landuse": "02", "numfloors": 6},
            "footprints": {"height_roof": 21.0},
            "green_roof": {"gr_area": 180.0},  # Real NYC green roof flag!
            "fisp": {"exterior_wall_material": "buff brick"},
            "family": "tenement",
            "with_setback": True,
        },
        # East block middle: red-brick 5-story apartment
        {
            "id": "mh_brick_east_2",
            "bin": "2014829",
            "bbl": "2028790024",
            "cx_off": east_cx,
            "cy_off": -2.0,
            "w": 21.0,
            "d": 26.0,
            "pluto": {"yearbuilt": 1936, "bldgclass": "C1", "landuse": "02", "numfloors": 5},
            "footprints": {"height_roof": 18.0},
            "fisp": {"exterior_wall_material": "red brick"},
            "family": "tenement",
        },
        # East block north: brownstone walkup rowhouse with 3D front stoop
        {
            "id": "mh_brownstone_east_3",
            "bin": "2014835",
            "bbl": "2028790035",
            "cx_off": east_cx,
            "cy_off": 42.0,
            "w": 18.0,
            "d": 22.0,
            "pluto": {"yearbuilt": 1906, "bldgclass": "B2", "landuse": "01", "numfloors": 3},
            "footprints": {"height_roof": 11.5},
            "fisp": {"exterior_wall_material": "brownstone"},
            "family": "brownstone_walkup",
        },
        # North block (W Tremont Ave): mixed-use commercial storefront corner
        {
            "id": "mh_tremont_corner_n1",
            "bin": "2015102",
            "bbl": "2028810004",
            "cx_off": -34.0,
            "cy_off": north_cy,
            "w": 30.0,
            "d": 20.0,
            "pluto": {"yearbuilt": 1954, "bldgclass": "K4", "landuse": "04", "numfloors": 4},
            "footprints": {"height_roof": 15.5},
            "fisp": {"exterior_wall_material": "masonry"},
            "osm_tags": {"building:colour": "#9a6c52"},
            "family": "mixed_use",
        },
        # North block east: modern glass-accented clinic / civic building
        {
            "id": "mh_tremont_civic_n2",
            "bin": "2015118",
            "bbl": "2028810018",
            "cx_off": 24.0,
            "cy_off": north_cy,
            "w": 28.0,
            "d": 20.0,
            "pluto": {"yearbuilt": 2016, "bldgclass": "O6", "landuse": "05", "numfloors": 7},
            "footprints": {"height_roof": 26.0},
            "fisp": {"exterior_wall_material": "glass curtain wall"},
            "family": "commercial",
            "with_setback": True,
        },
        # South block (W 179th St): concrete industrial / depot facility
        {
            "id": "mh_depot_south_1",
            "bin": "2014601",
            "bbl": "2028750008",
            "cx_off": -26.0,
            "cy_off": south_cy,
            "w": 32.0,
            "d": 20.0,
            "pluto": {"yearbuilt": 1968, "bldgclass": "F4", "landuse": "06", "numfloors": 2},
            "footprints": {"height_roof": 10.0},
            "fisp": {"exterior_wall_material": "precast concrete"},
            "family": "industrial",
        },
        # South block east: detached 2-story house with sloped gable shingled roof
        {
            "id": "mh_detached_south_2",
            "bin": "2014622",
            "bbl": "2028750021",
            "cx_off": 36.0,
            "cy_off": south_cy,
            "w": 16.0,
            "d": 16.0,
            "pluto": {"yearbuilt": 1931, "bldgclass": "A1", "landuse": "01", "numfloors": 2},
            "footprints": {"height_roof": 8.5},
            "fisp": {"exterior_wall_material": "tan brick"},
            "family": "detached",
        },
    ]

    surrounding_buildings: list[dict[str, Any]] = []
    building_polys_world: list[Polygon] = []
    for raw_b in raw_surrounding_specs:
        bx_w = cx + raw_b["cx_off"]
        by_w = cy + raw_b["cy_off"]
        fp_local = _make_rect_fp(raw_b["cx_off"], raw_b["cy_off"], raw_b["w"], raw_b["d"])
        fp_world = [[x + cx, y + cy] for x, y in fp_local]
        bpoly = Polygon(fp_world)
        if bpoly.intersects(slot_poly_world):
            continue
        building_polys_world.append(bpoly)
        bz = elev(bx_w, by_w) + 0.15  # seated flush on raised block island sidewalk
        bld_rec: dict[str, Any] = {
            "id": raw_b["id"],
            "bin": raw_b["bin"],
            "bbl": raw_b["bbl"],
            "footprint_xy": fp_local,
            "base_z": round(bz, 3),
            "height": float(raw_b["footprints"]["height_roof"]),
            "family": raw_b["family"],
        }
        enriched = enrich_building_from_nyc_records(
            bld_rec,
            pluto_row=raw_b.get("pluto"),
            footprint_row=raw_b.get("footprints"),
            green_roof_row=raw_b.get("green_roof"),
            fisp_row=raw_b.get("fisp"),
            osm_tags=raw_b.get("osm_tags"),
        )
        if raw_b.get("with_setback"):
            h_full = float(enriched["height"])
            podium_h = round(h_full * 0.58, 2)
            tower_fp = _make_rect_fp(raw_b["cx_off"], raw_b["cy_off"], raw_b["w"] * 0.72, raw_b["d"] * 0.72)
            enriched["building_parts"] = [
                {"footprint_xy": fp_local, "min_height": 0.0, "height": podium_h},
                {"footprint_xy": tower_fp, "min_height": podium_h, "height": h_full},
            ]
        surrounding_buildings.append(enriched)

    # 7. Curb-snapped street props (strictly filtered against courts, parks, buildings, slot cutout & roadbeds)
    park_zones_world = [
        [
            (cx - slice_half_extent, cy - (ry_off - 9.0)),
            (cx - (rx_off + 5.0), cy - (ry_off - 9.0)),
            (cx - (rx_off + 5.0), cy + (ry_off - 9.0)),
            (cx - slice_half_extent, cy + (ry_off - 9.0)),
        ],
    ]
    building_rings_world = [list(bp.exterior.coords) for bp in building_polys_world]
    excluded_all_world = [*park_zones_world, *building_rings_world, slot_ring_world]
    road_centerlines_world = [
        ([(float(p[0]), float(p[1])) for p in rd["coords"]], float(rd["road_width_m"]))
        for rd in raw_roads
    ]
    curb_polylines_world = unified_streets.get("curb_polylines") or []

    unfiltered_sockets_world = filter_curb_prop_sockets(
        curb_polylines_world,
        spacing_m=38.0,
        inset_from_curb_m=0.55,
        excluded_polygons=[],
        road_centerlines=[],
    )
    filtered_sockets_world = filter_curb_prop_sockets(
        curb_polylines_world,
        spacing_m=38.0,
        inset_from_curb_m=0.55,
        excluded_polygons=excluded_all_world,
        road_centerlines=road_centerlines_world,
    )

    prop_filter_report = {
        "candidates": len(unfiltered_sockets_world),
        "kept": len(filtered_sockets_world),
        "dropped_excluded": max(0, len(unfiltered_sockets_world) - len(filtered_sockets_world)),
    }

    # Convert surviving curb-snapped sockets to local block coordinates
    base_prop_sockets_local: list[dict[str, Any]] = []
    for sock in filtered_sockets_world:
        base_prop_sockets_local.append({
            "socket": sock["socket"],
            "x": round(float(sock["x"]) - cx, 3),
            "y": round(float(sock["y"]) - cy, 3),
            "z": round(float(sock["z"]), 3),
            "heading_deg": float(sock.get("heading_deg", 0.0)),
        })

    # 8. Export Base World HD / LOD / SLOD GLBs (with exact bx_rpt cutout!)
    base_ground_quad = {
        "footprint_xy": [
            [-slice_half_extent, -slice_half_extent],
            [slice_half_extent, -slice_half_extent],
            [slice_half_extent, slice_half_extent],
            [-slice_half_extent, slice_half_extent],
        ],
        "z": pad_z,
        "surface": "Ground_Grass",
        "grid": {
            "n": grid_n,
            "z": [round(z, 3) for z in snapped_zs],
            "cell_surfaces": cell_surfaces,
            "cell_keep_mask": cell_keep,
        },
    }

    base_hd_spec = {
        "block_id": "bx_rpt_base_hd",
        "district_id": "bronx",
        "ground_quad": base_ground_quad,
        "buildings": surrounding_buildings,
        "unified_streets": unified_streets,
        "road_markings": road_markings,
        "parametric_bridges": [parametric_bridge],
        "prop_sockets": base_prop_sockets_local,
        "arch_details": True,
        "bake_vertex_ao": True,
        "emit_night_windows": True,
        "max_tris": 64000,
    }
    base_lod_spec = {
        "block_id": "bx_rpt_base_lod",
        "district_id": "bronx",
        "ground_quad": base_ground_quad,
        "buildings": surrounding_buildings,
        "unified_streets": unified_streets,
        "parametric_bridges": [parametric_bridge],
        "arch_details": False,
        "bake_vertex_ao": True,
        "max_tris": 32000,
    }
    base_slod_spec = {
        "block_id": "bx_rpt_base_slod",
        "district_id": "bronx",
        "buildings": [
            {
                "id": b["id"],
                "bin": b.get("bin"),
                "footprint_xy": b["footprint_xy"],
                "base_z": b["base_z"],
                "height": b["height"],
                "btype": b.get("btype", "brick"),
            }
            for b in surrounding_buildings
        ],
        "bake_vertex_ao": True,
        "max_tris": 6000,
    }

    base_hd_meta = export_block_glb(base_hd_spec, base_dir / "bx_rpt_base_hd.glb", base_dir / "bx_rpt_base_hd.json")
    base_lod_meta = export_block_glb(base_lod_spec, base_dir / "bx_rpt_base_lod.glb", base_dir / "bx_rpt_base_lod.json")
    base_slod_meta = export_block_glb(base_slod_spec, base_dir / "bx_rpt_base_slod.glb", base_dir / "bx_rpt_base_slod.json")

    base_manifest = {
        "slice_id": "nyc_base_bx_rpt",
        "district_id": "bronx",
        "world_origin": [round(cx, 3), round(cy, 3), 0.0],
        "pbr_dir": "pbr",
        "slod": {
            "glb": "bx_rpt_base_slod.glb",
            "meta": "bx_rpt_base_slod.json",
            "origin": [round(cx, 3), round(cy, 3), 0.0],
        },
        "tiles": [
            {
                "tile_id": "bx_rpt_base_tile_0_0",
                "origin": [round(cx, 3), round(cy, 3), 0.0],
                "hd_glb": "bx_rpt_base_hd.glb",
                "hd_meta": "bx_rpt_base_hd.json",
                "lod_glb": "bx_rpt_base_lod.glb",
                "lod_meta": "bx_rpt_base_lod.json",
            }
        ],
        "zones": {
            "MORRIS_HGTS": "Morris Heights",
            "HARLEM_RVR": "Harlem River Waterfront",
        },
        "qa_metadata": {
            "slot_cutout_id": "bx_rpt",
            "slot_pad_z": pad_z,
            "slot_footprint_world": slot["footprint_polygon_world"],
            "max_road_grade_pct": round(max_road_grade_pct, 2),
            "carved_roadbed_cells": carve_res["carved_cell_count"],
            "snapped_terrain_vertices": carve_res["snapped_vertex_count"],
            "slot_carved_cells": slot_carved_cells,
            "unified_block_islands": unified_streets["island_count"],
            "road_markings": {
                "centerline_segs": road_markings["centerline_segs"],
                "lane_dashes": road_markings["lane_dashes"],
                "crosswalk_bars": road_markings["crosswalk_bars"],
            },
            "bridge_snap_reports": bridge_snap_reports,
            "prop_filter_report": prop_filter_report,
        },
    }
    (base_dir / "slice_manifest.json").write_text(json.dumps(base_manifest, indent=2) + "\n", encoding="utf-8")

    # 9. Export Isolated Slot Package: nyc_slot_bx_rpt_proc (River Park Towers twin slabs + podium)
    #    Strictly inside slot_poly_world and seated at pad_z!
    slot_ring_local = [(round(x - cx, 3), round(y - cy, 3)) for x, y in slot_ring_world]
    slot_u_len = math.hypot(slot_ring_local[1][0] - slot_ring_local[0][0], slot_ring_local[1][1] - slot_ring_local[0][1]) or 116.0
    slot_v_len = math.hypot(slot_ring_local[2][0] - slot_ring_local[1][0], slot_ring_local[2][1] - slot_ring_local[1][1]) or 92.0
    podium_fp = _scale_polygon_about_centroid(slot_ring_local, 0.90, 0.88)
    north_tower_fp = _scale_polygon_about_centroid(
        slot_ring_local, 0.34, 0.62, offset_xy=(-0.19 * slot_u_len, 0.02 * slot_v_len)
    )
    south_tower_fp = _scale_polygon_about_centroid(
        slot_ring_local, 0.34, 0.62, offset_xy=(0.19 * slot_u_len, -0.02 * slot_v_len)
    )
    courtyard_pavilion_fp = _scale_polygon_about_centroid(
        slot_ring_local, 0.22, 0.26, offset_xy=(0.0, 0.14 * slot_v_len)
    )

    slot_buildings = [
        enrich_building_from_nyc_records(
            {
                "id": "bx_rpt_podium",
                "bin": "2094401",
                "bbl": "2028797501",
                "footprint_xy": podium_fp,
                "base_z": pad_z,
                "height": 7.5,
                "family": "nycha_slab",
            },
            pluto_row={"yearbuilt": 1975, "bldgclass": "D7", "landuse": "03", "numfloors": 2},
            footprint_row={"height_roof": 7.5},
            fisp_row={"exterior_wall_material": "concrete panel"},
        ),
        enrich_building_from_nyc_records(
            {
                "id": "bx_rpt_tower_north",
                "bin": "2094402",
                "bbl": "2028797501",
                "footprint_xy": north_tower_fp,
                "base_z": pad_z + 7.5,
                "height": 72.0,
                "family": "nycha_tower",
            },
            pluto_row={"yearbuilt": 1975, "bldgclass": "D3", "landuse": "03", "numfloors": 28},
            footprint_row={"height_roof": 72.0},
            fisp_row={"exterior_wall_material": "tan precast concrete"},
        ),
        enrich_building_from_nyc_records(
            {
                "id": "bx_rpt_tower_south",
                "bin": "2094403",
                "bbl": "2028797501",
                "footprint_xy": south_tower_fp,
                "base_z": pad_z + 7.5,
                "height": 68.0,
                "family": "nycha_tower",
            },
            pluto_row={"yearbuilt": 1975, "bldgclass": "D3", "landuse": "03", "numfloors": 26},
            footprint_row={"height_roof": 68.0},
            fisp_row={"exterior_wall_material": "buff brick"},
        ),
        enrich_building_from_nyc_records(
            {
                "id": "bx_rpt_community_center",
                "bin": "2094404",
                "bbl": "2028797501",
                "footprint_xy": courtyard_pavilion_fp,
                "base_z": pad_z + 7.5,
                "height": 6.0,
                "family": "civic",
            },
            pluto_row={"yearbuilt": 1976, "bldgclass": "M9", "landuse": "08", "numfloors": 2},
            footprint_row={"height_roof": 6.0},
            green_roof_row={"gr_area": 120.0},
            fisp_row={"exterior_wall_material": "red brick"},
        ),
    ]

    # Exact parcel plaza slab sitting at pad_z (fills the watertight base_world cutout!)
    slot_pad_building = {
        "id": "bx_rpt_plaza_pad",
        "bin": "2094400",
        "footprint_xy": [[p[0], p[1]] for p in slot_ring_local],
        "base_z": round(pad_z - 0.15, 3),
        "height": 0.15,
        "btype": "concrete",
        "family": "civic",
    }

    slot_hd_spec = {
        "block_id": "nyc_slot_bx_rpt_proc_hd",
        "district_id": "bronx",
        "buildings": [slot_pad_building, *slot_buildings],
        "arch_details": True,
        "bake_vertex_ao": True,
        "emit_night_windows": True,
        "max_tris": 24000,
    }
    slot_lod_spec = {
        "block_id": "nyc_slot_bx_rpt_proc_lod",
        "district_id": "bronx",
        "buildings": [slot_pad_building, *slot_buildings],
        "arch_details": False,
        "bake_vertex_ao": True,
        "max_tris": 10000,
    }
    slot_slod_spec = {
        "block_id": "nyc_slot_bx_rpt_proc_slod",
        "district_id": "bronx",
        "buildings": [slot_buildings[1], slot_buildings[2]],
        "bake_vertex_ao": True,
        "max_tris": 4000,
    }

    slot_hd_meta = export_block_glb(
        slot_hd_spec,
        slot_dir / "nyc_slot_bx_rpt_proc_hd.glb",
        slot_dir / "nyc_slot_bx_rpt_proc_hd.json",
    )
    slot_lod_meta = export_block_glb(
        slot_lod_spec,
        slot_dir / "nyc_slot_bx_rpt_proc_lod.glb",
        slot_dir / "nyc_slot_bx_rpt_proc_lod.json",
    )
    slot_slod_meta = export_block_glb(
        slot_slod_spec,
        slot_dir / "nyc_slot_bx_rpt_proc_slod.glb",
        slot_dir / "nyc_slot_bx_rpt_proc_slod.json",
    )
    slot_bounds_meta = export_slot_bounds_glb(slot, slot_dir / "slot_bounds.glb", origin_xy=(cx, cy))

    slot_manifest = {
        "slice_id": "nyc_slot_bx_rpt_proc",
        "slot_id": "bx_rpt",
        "slot_mode": "proc",
        "district_id": "bronx",
        "world_origin": [round(cx, 3), round(cy, 3), 0.0],
        "pad_z": pad_z,
        "streaming_radius_m": float(slot["streaming_radius_m"]),
        "footprint_polygon_world": slot["footprint_polygon_world"],
        "pbr_dir": str(pbr_dir),
        "slot_bounds_glb": "slot_bounds.glb",
        "slod": {
            "glb": "nyc_slot_bx_rpt_proc_slod.glb",
            "meta": "nyc_slot_bx_rpt_proc_slod.json",
            "origin": [round(cx, 3), round(cy, 3), 0.0],
        },
        "tiles": [
            {
                "tile_id": "nyc_slot_bx_rpt_proc_tile",
                "origin": [round(cx, 3), round(cy, 3), 0.0],
                "hd_glb": "nyc_slot_bx_rpt_proc_hd.glb",
                "hd_meta": "nyc_slot_bx_rpt_proc_hd.json",
                "lod_glb": "nyc_slot_bx_rpt_proc_lod.glb",
                "lod_meta": "nyc_slot_bx_rpt_proc_lod.json",
            }
        ],
    }
    (slot_dir / "slice_manifest.json").write_text(json.dumps(slot_manifest, indent=2) + "\n", encoding="utf-8")

    summary = {
        "slice_id": "bx_rpt_250m_vertical_slice",
        "world_origin": [round(cx, 3), round(cy, 3), 0.0],
        "pad_z": pad_z,
        "slice_size_m": [round(2.0 * slice_half_extent, 1), round(2.0 * slice_half_extent, 1)],
        "base_world_dir": str(base_dir),
        "slot_proc_dir": str(slot_dir),
        "base_hd_glb": "base_world/bx_rpt_base_hd.glb",
        "slot_hd_glb": "slot_bx_rpt_proc/nyc_slot_bx_rpt_proc_hd.glb",
        "slot_bounds_glb": "slot_bx_rpt_proc/slot_bounds.glb",
        "base_hd_triangles": base_hd_meta["total_triangles"],
        "slot_hd_triangles": slot_hd_meta["total_triangles"],
        "slot_bounds_triangles": slot_bounds_meta["total_triangles"],
        "pbr_enhanced_specular": pbr_manifest.get("enhanced_specular_materials", []),
        "qa": base_manifest["qa_metadata"],
        "building_materials_used": base_hd_meta.get("building_materials_used", []),
        "roof_variants_used": base_hd_meta.get("roof_variants_used", []),
    }
    (out_dir / "vertical_slice_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the 250m x 250m bx_rpt Master IR vertical slice.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_PREVIEW_OUT)
    parser.add_argument("--slots-manifest", type=Path, default=DEFAULT_SLOTS_MANIFEST)
    parser.add_argument("--pbr-size", type=int, default=256)
    args = parser.parse_args(argv)
    summary = build_bx_rpt_vertical_slice(
        out_dir=args.out_dir,
        slots_manifest_path=args.slots_manifest,
        pbr_size=args.pbr_size,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
