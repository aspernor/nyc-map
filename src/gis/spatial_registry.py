"""Layer 1/2 Unified 3D Spatial Occupancy & Clearance Registry.

Provides a deterministic, zero-hardcoding 3D occupancy registry backed by
``shapely.STRtree`` combining 2D footprint polygons with vertical ``[z_min, z_max]``
clearance envelopes.

Hard clearance volumes (drivable roadbeds, bike lanes, crosswalks, sports
pitches/pools, buildings, retaining walls/parapets, and walk-in portal cones)
are reserved first; primary street infrastructure (highway sign gantries,
street lamps, traffic signals, bus shelters, fire hydrants, keep-right beacons)
is placed next; secondary props and foliage (organic trees, benches, litter
baskets, playground structures, bollards, planters, bike racks) are placed last.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from shapely.affinity import translate
from shapely.geometry import Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree


@dataclass
class OccupancyRecord:
    """Single 2D footprint + vertical Z-range occupancy entry."""

    item_id: str
    category: str
    geom_2d: BaseGeometry
    z_min: float
    z_max: float
    hard: bool = True
    meta: dict[str, Any] = field(default_factory=dict)

    def to_serializable(self) -> dict[str, Any]:
        """Serialize polygon bounds/ring + Z-range for ``site_compiled_layers.json`` & linter."""
        b = self.geom_2d.bounds if not self.geom_2d.is_empty else (0.0, 0.0, 0.0, 0.0)
        ring: list[list[float]] = []
        if self.geom_2d.geom_type == "Polygon":
            ring = [[round(float(x), 3), round(float(y), 3)] for x, y in list(self.geom_2d.exterior.coords)[:-1]]
        else:
            cx, cy = float(self.geom_2d.centroid.x), float(self.geom_2d.centroid.y)
            r_est = max(0.2, 0.5 * math.hypot(b[2] - b[0], b[3] - b[1]))
            ring = [
                [round(cx - r_est, 3), round(cy - r_est, 3)],
                [round(cx + r_est, 3), round(cy - r_est, 3)],
                [round(cx + r_est, 3), round(cy + r_est, 3)],
                [round(cx - r_est, 3), round(cy + r_est, 3)],
            ]
        return {
            "id": self.item_id,
            "category": self.category,
            "hard": self.hard,
            "z_min": round(float(self.z_min), 3),
            "z_max": round(float(self.z_max), 3),
            "ring": ring,
            "bounds": [round(float(v), 3) for v in b],
            "meta": self.meta,
        }


def make_oriented_rect(
    cx: float,
    cy: float,
    half_u: float,
    half_v: float,
    ux: float,
    uy: float,
) -> Polygon:
    """Construct a 2D oriented rectangle polygon centered at ``(cx, cy)``."""
    ul = math.hypot(ux, uy) or 1.0
    ux, uy = ux / ul, uy / ul
    vx, vy = -uy, ux
    return Polygon([
        (cx - ux * half_u - vx * half_v, cy - uy * half_u - vy * half_v),
        (cx + ux * half_u - vx * half_v, cy + uy * half_u - vy * half_v),
        (cx + ux * half_u + vx * half_v, cy + uy * half_u + vy * half_v),
        (cx - ux * half_u + vx * half_v, cy - uy * half_u + vy * half_v),
    ])


class SpatialOccupancyRegistry:
    """3D spatial occupancy & clearance registry backed by ``shapely.STRtree``."""

    def __init__(self) -> None:
        self._records: list[OccupancyRecord] = []
        self._tree: STRtree | None = None
        self._tree_len: int = 0
        self.placed_props: list[dict[str, Any]] = []
        self.rejected_counts: dict[str, int] = {}
        self._seq: int = 0

    def _ensure_tree(self) -> None:
        if self._tree is None or len(self._records) - self._tree_len >= 64:
            geoms = [r.geom_2d for r in self._records]
            self._tree = STRtree(geoms) if geoms else None
            self._tree_len = len(self._records)

    def _next_id(self, category: str) -> str:
        self._seq += 1
        return f"{category}_{self._seq:04d}"

    def reserve(
        self,
        geom_2d: BaseGeometry | None,
        z_min: float,
        z_max: float,
        category: str,
        *,
        item_id: str = "",
        hard: bool = True,
        meta: dict[str, Any] | None = None,
    ) -> None:
        """Reserve a hard clearance volume or pre-existing obstacle."""
        if geom_2d is None or geom_2d.is_empty:
            return
        g_clean = geom_2d.buffer(0) if geom_2d.geom_type in ("Polygon", "MultiPolygon") else geom_2d
        if g_clean.is_empty:
            return
        parts = list(g_clean.geoms) if hasattr(g_clean, "geoms") else [g_clean]
        for idx, part in enumerate(parts):
            if part.is_empty:
                continue
            rid = f"{item_id}_{idx}" if (item_id and len(parts) > 1) else (item_id or self._next_id(category))
            self._records.append(
                OccupancyRecord(
                    item_id=rid,
                    category=category,
                    geom_2d=part,
                    z_min=float(z_min),
                    z_max=float(z_max),
                    hard=bool(hard),
                    meta=dict(meta or {}),
                )
            )
        # Invalidate STRtree after bulk hard reservations so next query builds cleanly
        if hard:
            self._tree = None

    def has_conflict(
        self,
        geom_2d: BaseGeometry,
        z_min: float,
        z_max: float,
        *,
        ignore_categories: set[str] | None = None,
        only_categories: set[str] | None = None,
        min_overlap_area: float = 0.015,
    ) -> list[OccupancyRecord]:
        """Return all existing records conflicting in 3D with ``(geom_2d, [z_min, z_max])``."""
        if geom_2d is None or geom_2d.is_empty or not self._records:
            return []
        self._ensure_tree()
        cand_indices: list[int] = []
        if self._tree is not None and self._tree_len > 0:
            raw_idxs = self._tree.query(geom_2d)
            cand_indices.extend(int(i) for i in raw_idxs)
        # Linearly inspect any tail records appended since the last STRtree rebuild
        if len(self._records) > self._tree_len:
            cand_indices.extend(range(self._tree_len, len(self._records)))

        conflicts: list[OccupancyRecord] = []
        ign = ignore_categories or set()
        for idx in cand_indices:
            rec = self._records[idx]
            if rec.category in ign:
                continue
            if only_categories is not None and rec.category not in only_categories:
                continue
            if not (z_min < rec.z_max - 1e-3 and z_max > rec.z_min + 1e-3):
                continue
            if not geom_2d.intersects(rec.geom_2d):
                continue
            # Allow flush boundary contact without area overlap
            inter = geom_2d.intersection(rec.geom_2d)
            if inter.is_empty:
                continue
            if geom_2d.geom_type in ("Polygon", "MultiPolygon") and rec.geom_2d.geom_type in ("Polygon", "MultiPolygon"):
                if float(inter.area) <= min_overlap_area:
                    continue
            conflicts.append(rec)
        return conflicts

    def try_place(
        self,
        geom_2d: BaseGeometry,
        z_min: float,
        z_max: float,
        category: str,
        *,
        item_id: str = "",
        shift_axis_xy: tuple[float, float] | None = None,
        max_shift_m: float = 0.0,
        shift_step_m: float = 1.0,
        allowed_surface: BaseGeometry | None = None,
        ignore_categories: set[str] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> tuple[bool, BaseGeometry | None, tuple[float, float]]:
        """Attempt to place a prop envelope, shifting along ``shift_axis_xy`` if blocked."""
        if geom_2d is None or geom_2d.is_empty:
            self.rejected_counts[category] = self.rejected_counts.get(category, 0) + 1
            return False, None, (0.0, 0.0)

        offsets: list[tuple[float, float]] = [(0.0, 0.0)]
        if shift_axis_xy is not None and max_shift_m > 0.0:
            ax, ay = float(shift_axis_xy[0]), float(shift_axis_xy[1])
            al = math.hypot(ax, ay)
            if al > 1e-6:
                ux, uy = ax / al, ay / al
                steps = max(1, int(round(max_shift_m / max(0.25, shift_step_m))))
                for k in range(1, steps + 1):
                    d = k * shift_step_m
                    if d > max_shift_m + 1e-6:
                        break
                    offsets.append((ux * d, uy * d))
                    offsets.append((-ux * d, -uy * d))

        for dx, dy in offsets:
            g_cand = geom_2d if (dx == 0.0 and dy == 0.0) else translate(geom_2d, xoff=dx, yoff=dy)
            if allowed_surface is not None:
                if allowed_surface.is_empty or not allowed_surface.buffer(0.05).covers(g_cand):
                    continue
            if not self.has_conflict(g_cand, z_min, z_max, ignore_categories=ignore_categories):
                rid = item_id or self._next_id(category)
                rec = OccupancyRecord(
                    item_id=rid,
                    category=category,
                    geom_2d=g_cand,
                    z_min=float(z_min),
                    z_max=float(z_max),
                    hard=False,
                    meta=dict(meta or {}),
                )
                self._records.append(rec)
                self.placed_props.append(rec.to_serializable())
                return True, g_cand, (dx, dy)

        self.rejected_counts[category] = self.rejected_counts.get(category, 0) + 1
        return False, None, (0.0, 0.0)

    def try_place_tree(
        self,
        x: float,
        y: float,
        z_base: float,
        *,
        trunk_r: float = 0.35,
        crown_r: float = 1.95,
        crown_z_min: float = 3.55,
        crown_z_max: float = 6.80,
        allowed_surface: BaseGeometry | None = None,
        is_median_island: bool = False,
        shift_axis_xy: tuple[float, float] | None = None,
        max_shift_m: float = 3.0,
        item_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> tuple[bool, tuple[float, float] | None]:
        """Place an organic tree enforcing narrow-island exclusion and dual trunk+crown envelopes."""
        offsets: list[tuple[float, float]] = [(0.0, 0.0)]
        if shift_axis_xy is not None and max_shift_m > 0.0:
            ax, ay = float(shift_axis_xy[0]), float(shift_axis_xy[1])
            al = math.hypot(ax, ay)
            if al > 1e-6:
                ux, uy = ax / al, ay / al
                for d in (1.0, -1.0, 2.0, -2.0, 3.0, -3.0):
                    if abs(d) <= max_shift_m + 1e-6:
                        offsets.append((ux * d, uy * d))

        # Hard narrow-island rule: NEVER place trees on traffic islands < 4.0 m wide
        island_safe = allowed_surface.buffer(-2.0) if (is_median_island and allowed_surface is not None and not allowed_surface.is_empty) else None
        if is_median_island and (island_safe is None or island_safe.is_empty):
            self.rejected_counts["tree"] = self.rejected_counts.get("tree", 0) + 1
            return False, None

        for dx, dy in offsets:
            tx, ty = float(x + dx), float(y + dy)
            pt = Point(tx, ty)
            trunk_g = pt.buffer(trunk_r, resolution=6)
            crown_g = pt.buffer(crown_r, resolution=8)

            if is_median_island:
                if island_safe is None or not island_safe.contains(pt):
                    continue
            elif allowed_surface is not None:
                if allowed_surface.is_empty or not allowed_surface.buffer(0.05).covers(trunk_g):
                    continue

            # 1. Trunk + lower stem [z_base, z_base + crown_z_min] must clear ALL obstacles
            if self.has_conflict(trunk_g, z_base, z_base + crown_z_min):
                continue

            # 2. Low-clearance check: crown must stay strictly clear of shelters, lamps, signals,
            #    gantries, buildings, portal cones, and road/bike clearance volumes below 3.5 m!
            #    We check crown over [z_base + 2.2, z_base + crown_z_max] against structures & poles,
            #    and over [z_base + crown_z_min, z_base + crown_z_max] against roadbeds [0, 4.8] / pitches!
            if self.has_conflict(
                crown_g,
                z_base + 2.0,
                z_base + crown_z_max,
                only_categories={
                    "building",
                    "bus_shelter",
                    "street_lamp",
                    "traffic_signal",
                    "gantry",
                    "gantry_truss",
                    "portal_cone",
                    "pitch_or_pool",
                    "security_booth",
                    "keep_right_beacon",
                },
            ):
                continue
            # Prevent overhanging active roadbeds/bike lanes below 3.5 m (crown starts at 3.55 m,
            # and also keep crown clear of tall 4.8 m truck envelope on roadbeds!)
            if self.has_conflict(
                crown_g,
                z_base + crown_z_min,
                z_base + crown_z_max,
                only_categories={"roadbed", "bike_lane", "crosswalk", "tree_crown"},
                min_overlap_area=0.12,
            ):
                continue

            rid = item_id or self._next_id("tree")
            base_meta = dict(meta or {})
            base_meta["xy"] = [round(tx, 3), round(ty, 3)]
            base_meta["z_base"] = round(float(z_base), 3)
            trunk_rec = OccupancyRecord(
                item_id=rid,
                category="tree_trunk",
                geom_2d=trunk_g,
                z_min=float(z_base),
                z_max=float(z_base + crown_z_min),
                hard=False,
                meta=base_meta,
            )
            crown_rec = OccupancyRecord(
                item_id=f"{rid}_crown",
                category="tree_crown",
                geom_2d=crown_g,
                z_min=float(z_base + crown_z_min),
                z_max=float(z_base + crown_z_max),
                hard=False,
                meta={"parent_tree": rid},
            )
            self._records.append(trunk_rec)
            self._records.append(crown_rec)
            self.placed_props.append(trunk_rec.to_serializable())
            self.placed_props.append(crown_rec.to_serializable())
            return True, (tx, ty)

        self.rejected_counts["tree"] = self.rejected_counts.get("tree", 0) + 1
        return False, None

    def try_place_gantry(
        self,
        mx: float,
        my: float,
        ux: float,
        uy: float,
        half_span: float,
        z_base: float,
        retaining_walls_geom: BaseGeometry | None,
        *,
        min_wall_clearance_m: float = 3.0,
        item_id: str = "",
    ) -> tuple[bool, dict[str, Any] | None]:
        """Place an overhead highway sign gantry with >= 3.0 m footing clearance from retaining walls."""
        ul = math.hypot(ux, uy) or 1.0
        ux, uy = ux / ul, uy / ul
        nx, ny = -uy, ux
        wall_buf = (
            retaining_walls_geom.buffer(min_wall_clearance_m)
            if (retaining_walls_geom is not None and not retaining_walls_geom.is_empty)
            else None
        )

        # Try shifting longitudinally and widening span outside the trench retaining walls (strictly <= 12.0 m half-span = 24 m max!)
        for s_long in (0.0, 8.0, -8.0, 16.0, -16.0):
            cx = mx + ux * s_long
            cy = my + uy * s_long
            for span_extra in (3.4, 2.0, 0.0, 4.2):
                hs = min(12.0, float(half_span) + span_extra)
                left_xy = (cx - nx * hs, cy - ny * hs)
                right_xy = (cx + nx * hs, cy + ny * hs)
                left_f = Point(left_xy).buffer(0.45, quad_segs=6)
                right_f = Point(right_xy).buffer(0.45, quad_segs=6)
                if wall_buf is not None and (wall_buf.intersects(left_f) or wall_buf.intersects(right_f)):
                    continue
                if self.has_conflict(left_f.buffer(2.5), z_base, z_base + 7.4, only_categories={"building"}):
                    continue
                if self.has_conflict(right_f.buffer(2.5), z_base, z_base + 7.4, only_categories={"building"}):
                    continue
                if self.has_conflict(left_f, z_base, z_base + 7.4):
                    continue
                if self.has_conflict(right_f, z_base, z_base + 7.4):
                    continue
                truss_g = make_oriented_rect(cx, cy, 0.35, hs, ux, uy)
                if self.has_conflict(truss_g, z_base + 5.7, z_base + 7.4, only_categories={"building", "bridge_deck", "wall_or_parapet", "gantry_truss"}):
                    continue

                rid = item_id or self._next_id("gantry")
                g_meta = {
                    "center_nu": [round(cx, 3), round(cy, 3)],
                    "dir_nu": [round(ux, 5), round(uy, 5)],
                    "half_span_m": round(hs, 3),
                    "z_base": round(float(z_base), 3),
                    "left_footing_nu": [round(left_xy[0], 3), round(left_xy[1], 3)],
                    "right_footing_nu": [round(right_xy[0], 3), round(right_xy[1], 3)],
                }
                for suffix, fgeom in (("L", left_f), ("R", right_f)):
                    rec = OccupancyRecord(
                        item_id=f"{rid}_{suffix}",
                        category="gantry",
                        geom_2d=fgeom,
                        z_min=float(z_base),
                        z_max=float(z_base + 7.4),
                        hard=False,
                        meta=g_meta,
                    )
                    self._records.append(rec)
                    self.placed_props.append(rec.to_serializable())
                trec = OccupancyRecord(
                    item_id=f"{rid}_truss",
                    category="gantry_truss",
                    geom_2d=truss_g,
                    z_min=float(z_base + 5.7),
                    z_max=float(z_base + 7.4),
                    hard=False,
                    meta=g_meta,
                )
                self._records.append(trec)
                self.placed_props.append(trec.to_serializable())
                return True, g_meta

        self.rejected_counts["gantry"] = self.rejected_counts.get("gantry", 0) + 1
        return False, None

    def export_summary(self) -> dict[str, Any]:
        """Serialize hard clearance envelopes & placed props for Geometry Linter auditing."""
        return {
            "hard_count": sum(1 for r in self._records if r.hard),
            "placed_count": len(self.placed_props),
            "rejected_counts": dict(self.rejected_counts),
            "hard_volumes": [r.to_serializable() for r in self._records if r.hard],
            "placed_props": list(self.placed_props),
        }
