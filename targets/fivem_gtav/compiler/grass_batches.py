"""Desaturated urban grass `CGrassInstanceBatch` lists for a slot's lawns (`grass_parks` polygons).

Batches follow vanilla layout: one archetype per batch, a world AABB per spatial cell, packed
instance positions relative to that AABB, per-instance colour/scale/AO, and a short urban LOD
distance. Density is capped per batch and per slot so lawns stay cheap to stream.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

# Vanilla procedural grass models verified in the GTA V Enhanced archives (see prop_map.json notes)
GRASS_ARCHETYPE_LUSH = "proc_grasses01"
GRASS_ARCHETYPE_DRY = "proc_drygrasses01"


@dataclass(frozen=True)
class GrassSettings:
    cell_m: float = 32.0
    spacing_m: float = 0.72  # jittered grid -> ~1.9 instances / m^2 before the dry/lush split
    edge_inset_m: float = 0.30
    path_clear_m: float = 0.45  # clump centres stay this far from any paving (tufts never poke onto concrete)
    building_clear_m: float = 0.60
    dry_fraction: float = 0.12  # in-game QA: straw-coloured dry tufts read as an untended meadow
    max_instances_per_batch: int = 2500
    max_instances_total: int = 40000
    lod_dist: int = 110
    lod_fade_start_dist: float = 70.0
    lod_inst_fade_range: float = 0.75
    orient_to_terrain: float = 1.0
    # Mowed urban turf (campus lawns, backyards), not meadow: at (0.55, 1.0) proc_grasses01 stood ~0.6 m tall
    # and spilled over walkways in the in-game QA shots; these keep tufts ankle-high.
    scale_range: tuple[float, float, float] = (0.30, 0.50, 0.12)
    grass_height_m: float = 0.35
    seed: int = 4242
    # Phase 5C: thin with distance from the slot focus so the per-slot cap covers every lawn (campus lawns,
    # yards, parks) instead of exhausting near the focus; full density inside `falloff_start_m`.
    falloff_start_m: float = 120.0
    falloff_end_m: float = 380.0
    falloff_min_keep: float = 0.30
    # Desaturated, slightly olive urban turf; dry tufts lean to faded straw
    lush_rgb: tuple[int, int, int] = (84, 92, 66)
    dry_rgb: tuple[int, int, int] = (110, 104, 78)


@dataclass
class GrassBatchSpec:
    archetype: str
    aabb_min: tuple[float, float, float]
    aabb_max: tuple[float, float, float]
    positions: np.ndarray  # (n, 3) world
    colors: np.ndarray  # (n, 3) uint8
    scales: np.ndarray  # (n,) uint8
    aos: np.ndarray  # (n,) uint8
    settings: GrassSettings = field(default_factory=GrassSettings)


def grass_keep_fraction(dist_m: float, st: "GrassSettings") -> float:
    """Fraction of the base density kept for a cell `dist_m` from the focus (1.0 near, linear to the floor)."""
    if dist_m <= st.falloff_start_m:
        return 1.0
    if dist_m >= st.falloff_end_m:
        return st.falloff_min_keep
    t = (dist_m - st.falloff_start_m) / max(1e-6, st.falloff_end_m - st.falloff_start_m)
    return 1.0 - t * (1.0 - st.falloff_min_keep)


def plan_grass_batches(
    grass_nu: Any,
    *,
    nu_to_world: Callable[[float, float], tuple[float, float]],
    ground_z: float,
    buildings_nu: Any = None,
    blockers_nu: Any = None,
    paved_nu: Any = None,
    focus_nu: tuple[float, float] = (0.0, 0.0),
    settings: GrassSettings | None = None,
) -> tuple[list[GrassBatchSpec], dict[str, Any]]:
    """Sample instances over `grass_nu` (shapely, slot `nu` metres) and group them into cell batches."""
    import shapely
    from shapely.geometry import box

    st = settings or GrassSettings()
    stats: dict[str, Any] = {
        "batches": 0, "instances": 0, "cells": 0, "capped_cells": 0, "total_cap_hit": False,
        "archetypes": [GRASS_ARCHETYPE_LUSH, GRASS_ARCHETYPE_DRY], "lod_dist": st.lod_dist,
    }
    if grass_nu is None or grass_nu.is_empty:
        return [], stats
    area = grass_nu.buffer(-st.edge_inset_m)
    if buildings_nu is not None and not buildings_nu.is_empty:
        area = area.difference(buildings_nu.buffer(st.building_clear_m))
    if blockers_nu is not None and not blockers_nu.is_empty:
        area = area.difference(blockers_nu)
    if paved_nu is not None and not paved_nu.is_empty:
        area = area.difference(paved_nu.buffer(st.path_clear_m, quad_segs=4))
        stats["path_clear_m"] = st.path_clear_m
    if area.is_empty:
        return [], stats
    stats["grass_area_m2"] = round(float(grass_nu.area), 1)
    stats["plantable_area_m2"] = round(float(area.area), 1)

    rng = np.random.default_rng(st.seed)
    minx, miny, maxx, maxy = area.bounds
    cells = []
    cx0 = math.floor(minx / st.cell_m)
    cy0 = math.floor(miny / st.cell_m)
    for ix in range(cx0, int(math.floor(maxx / st.cell_m)) + 1):
        for iy in range(cy0, int(math.floor(maxy / st.cell_m)) + 1):
            cb = box(ix * st.cell_m, iy * st.cell_m, (ix + 1) * st.cell_m, (iy + 1) * st.cell_m)
            if not cb.intersects(area):
                continue
            c = cb.centroid
            cells.append(((c.x - focus_nu[0]) ** 2 + (c.y - focus_nu[1]) ** 2, ix, iy, cb))
    cells.sort(key=lambda t: t[0])  # nearest the hero building first, so the total cap trims the far edge

    near_bldg = buildings_nu.buffer(2.0) if buildings_nu is not None and not buildings_nu.is_empty else None
    specs: list[GrassBatchSpec] = []
    total = 0
    for _d2, ix, iy, cb in cells:
        if total >= st.max_instances_total:
            stats["total_cap_hit"] = True
            break
        part = area.intersection(cb)
        if part.is_empty:
            continue
        x0, y0, x1, y1 = cb.bounds
        gx = np.arange(x0 + 0.5 * st.spacing_m, x1, st.spacing_m)
        gy = np.arange(y0 + 0.5 * st.spacing_m, y1, st.spacing_m)
        xx, yy = np.meshgrid(gx, gy)
        xx = xx.ravel() + rng.uniform(-0.45, 0.45, xx.size) * st.spacing_m
        yy = yy.ravel() + rng.uniform(-0.45, 0.45, yy.size) * st.spacing_m
        inside = shapely.contains_xy(part, xx, yy)
        xx, yy = xx[inside], yy[inside]
        keep_frac = grass_keep_fraction(math.sqrt(_d2), st)
        if keep_frac < 1.0 and xx.size:
            sel = rng.random(xx.size) < keep_frac
            stats["thinned"] = stats.get("thinned", 0) + int((~sel).sum())
            xx, yy = xx[sel], yy[sel]
        if xx.size == 0:
            continue
        stats["cells"] += 1
        # Clumped dry patches from a smooth field rather than salt-and-pepper noise
        clump = np.sin(xx * 0.21 + 1.3) * np.cos(yy * 0.17 - 0.4) + 0.5 * np.sin((xx + yy) * 0.47)
        is_dry = clump > np.quantile(clump, 1.0 - st.dry_fraction) if xx.size > 4 else np.zeros(xx.size, bool)
        for arch, mask, rgb in ((GRASS_ARCHETYPE_LUSH, ~is_dry, st.lush_rgb), (GRASS_ARCHETYPE_DRY, is_dry, st.dry_rgb)):
            bx, by = xx[mask], yy[mask]
            if bx.size == 0:
                continue
            room = min(st.max_instances_per_batch, st.max_instances_total - total)
            if room <= 0:
                stats["total_cap_hit"] = True
                break
            if bx.size > room:
                keep = rng.choice(bx.size, room, replace=False)
                bx, by = bx[keep], by[keep]
                stats["capped_cells"] += 1
            wxy = np.array([nu_to_world(float(a), float(b)) for a, b in zip(bx, by)], dtype=np.float64)
            pos = np.column_stack([wxy, np.full(len(wxy), ground_z)])
            jitter = rng.integers(-9, 10, (len(pos), 3))
            colors = np.clip(np.asarray(rgb)[None, :] + jitter, 0, 255).astype(np.uint8)
            scales = rng.integers(150, 256, len(pos)).astype(np.uint8)
            aos = np.full(len(pos), 255, dtype=np.uint8)
            if near_bldg is not None:
                aos[shapely.contains_xy(near_bldg, bx, by)] = 180  # wall-base shading
            mn = pos.min(axis=0)
            mx = pos.max(axis=0)
            specs.append(GrassBatchSpec(
                archetype=arch,
                aabb_min=(float(mn[0]) - 0.5, float(mn[1]) - 0.5, ground_z - 0.05),
                aabb_max=(float(mx[0]) + 0.5, float(mx[1]) + 0.5, ground_z + st.grass_height_m),
                positions=pos, colors=colors, scales=scales, aos=aos, settings=st,
            ))
            total += len(pos)
    stats["batches"] = len(specs)
    stats["instances"] = total
    stats["max_batch_instances"] = max((len(s.positions) for s in specs), default=0)
    if specs:
        ext = np.array([[*s.aabb_max[:2]] for s in specs]) - np.array([[*s.aabb_min[:2]] for s in specs])
        stats["max_batch_extent_m"] = round(float(ext.max()), 1)
        stats["density_per_m2"] = round(total / max(1.0, stats["plantable_area_m2"]), 2)
    return specs, stats


def to_fivefury_batches(specs: list[GrassBatchSpec]) -> list[Any]:
    """Convert planned specs to `fivefury.ymap.grass.GrassInstanceBatch` objects."""
    from fivefury import Vector3
    from fivefury.ymap.grass import Aabb, GrassInstance, GrassInstanceBatch

    out = []
    for s in specs:
        st = s.settings
        batch = GrassInstanceBatch(
            batch_aabb=Aabb(minimum=Vector3(*s.aabb_min), maximum=Vector3(*s.aabb_max)),
            scale_range=Vector3(*st.scale_range),
            archetype_name=s.archetype,
            lod_dist=int(st.lod_dist),
            lod_fade_start_dist=float(st.lod_fade_start_dist),
            lod_inst_fade_range=float(st.lod_inst_fade_range),
            orient_to_terrain=float(st.orient_to_terrain),
            instances=[
                GrassInstance(
                    position=Vector3(float(p[0]), float(p[1]), float(p[2])),
                    normal=Vector3(0.0, 0.0, 1.0),
                    color=(int(c[0]), int(c[1]), int(c[2])),
                    scale=int(sc),
                    ao=int(ao),
                )
                for p, c, sc, ao in zip(s.positions, s.colors, s.scales, s.aos)
            ],
        )
        out.append(batch)
    return out
