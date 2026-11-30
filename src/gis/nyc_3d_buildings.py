"""Official NYC 3D building-massing source preparation.

The GIS footprint/height layer answers *where* a building is.  It does not
describe roof planes, setbacks, towers, bays, or non-rectangular massing.
This module stages the public CityGML source on D: so fidelity scopes can
derive those unique forms instead of substituting a generic prism.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(r"D:\nyc-map-build\raw_data\nyc\building_3d")
ARCHIVE = ROOT / "DA_WISE_GML.zip"
URL = "https://maps.nyc.gov/download/3dmodel/DA_WISE_GML.zip"
METADATA_URL = "https://data.cityofnewyork.us/City-Government/3-D-Building-Model/tnru-abg2/about_data"


def find_citygml(root: Path = ROOT) -> list[Path]:
    return sorted(Path(root).rglob("*.gml"))


def preflight(root: Path = ROOT) -> dict[str, Any]:
    root = Path(root)
    gml = find_citygml(root)
    return {
        "official_metadata": METADATA_URL,
        "download_url": URL,
        "archive": str(root / ARCHIVE.name) if (root / ARCHIVE.name).is_file() else None,
        "citygml_files": len(gml),
        "ready": bool(gml),
        "rule": "Use this public geometric source to derive clean-IP building massing and roof/facade recipes; do not ship raw source files or real-world signs/textures.",
    }


def download(*, root: Path = ROOT, extract: bool = False) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    archive = root / ARCHIVE.name
    result = subprocess.run(["curl.exe", "-L", "--fail", "--retry", "3", "--continue-at", "-", "-o", str(archive), URL], check=False)
    if result.returncode:
        raise RuntimeError(f"official 3D building-massing download failed with exit code {result.returncode}")
    if extract:
        shutil.unpack_archive(str(archive), str(root))
    return archive


def _local_name(tag: str) -> str:
    """Return an XML local name without coupling this reader to CityGML v1 URI text."""
    return tag.rsplit("}", 1)[-1].split(":")[-1]


def _numeric_poslists(element: ET.Element) -> list[list[tuple[float, float, float]]]:
    """Read CityGML ``posList`` rings, retaining only valid 3-D coordinate runs."""
    rings: list[list[tuple[float, float, float]]] = []
    for node in element.iter():
        if _local_name(node.tag) != "posList" or not node.text:
            continue
        try:
            vals = [float(v) for v in node.text.split()]
        except ValueError:
            continue
        if len(vals) < 12 or len(vals) % 3:
            continue
        ring = [(vals[i], vals[i + 1], vals[i + 2]) for i in range(0, len(vals), 3)]
        if len(ring) >= 4:
            rings.append(ring)
    return rings


def _building_bin(element: ET.Element) -> str | None:
    """Extract the public BIN which also keys the DoITT footprint feed."""
    for node in element.iter():
        if _local_name(node.tag) != "stringAttribute" or node.attrib.get("name") != "BIN":
            continue
        for child in node.iter():
            if _local_name(child.tag) == "value" and child.text:
                value = child.text.strip()
                if value:
                    return value
    return None


def _envelope(path: Path) -> tuple[float, float, float, float] | None:
    """Read a CityGML file envelope without loading its multi-hundred-MB XML tree."""
    try:
        head = path.open("rb").read(20_000).decode("utf-8", errors="ignore")
    except OSError:
        return None
    import re

    lo = re.search(r"<gml:lowerCorner>\s*([^<]+)", head)
    hi = re.search(r"<gml:upperCorner>\s*([^<]+)", head)
    if not lo or not hi:
        return None
    try:
        a = [float(v) for v in lo.group(1).split()]
        b = [float(v) for v in hi.group(1).split()]
        return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
    except (IndexError, ValueError):
        return None


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _scope_bbox_epsg2263(tiles_path: Path, *, margin_m: float = 10.0) -> tuple[float, float, float, float]:
    """Transform a scope's rotated source cells into a State Plane request bbox."""
    from rasterio.warp import transform
    from src.gis.contiguous_rebuild import _common

    from_uv, to_ll, to_uv, _to_xy = _common()
    tiles = json.loads(Path(tiles_path).read_text(encoding="utf-8"))
    lats: list[float] = []
    lons: list[float] = []
    for tile in tiles:
        rx, ry = (float(v) for v in tile["rc"])
        half = float(tile.get("tile_size_m", 140.0)) * 0.5 + margin_m
        ru, rv = to_uv(rx, ry)
        for du in (-half, half):
            for dv in (-half, half):
                lat, lon = to_ll(*from_uv(ru + du, rv + dv))
                lats.append(lat)
                lons.append(lon)
    xs, ys = transform("EPSG:4326", "EPSG:2263", lons, lats)
    return min(xs), min(ys), max(xs), max(ys)


def _to_scope_local(
    points: list[tuple[float, float, float]], *, reference_xy: tuple[float, float], reference_z_ft: float,
) -> list[list[float]]:
    """Convert a CityGML ring into metre offsets around its own source building.

    We intentionally persist offsets rather than global State Plane values in
    the derived index.  The exporter reapplies them to the matching footprint
    in its selected game-world anchor, which preserves the roof/massing form
    without leaking raw source coordinates into target metadata.
    """
    from rasterio.warp import transform
    from src.gis.contiguous_rebuild import _common

    _from_uv, to_ll, _to_uv, to_xy = _common()
    lons, lats = transform("EPSG:2263", "EPSG:4326", [p[0] for p in points], [p[1] for p in points])
    out: list[list[float]] = []
    for lon, lat, (_x_ft, _y_ft, z_ft) in zip(lons, lats, points):
        sx, sy = to_xy(lat, lon)
        out.append([
            round(sx - reference_xy[0], 3),
            round(sy - reference_xy[1], 3),
            round((z_ft - reference_z_ft) * 0.3048, 3),
        ])
    return out


def build_scope_massing_index(
    *,
    tiles_path: Path,
    out_path: Path,
    root: Path = ROOT,
) -> Path:
    """Stream the official CityGML files that intersect a fidelity scope.

    The compact result is keyed by BIN and contains source-derived roof faces
    expressed as metre offsets.  It is deliberately a derived geometry index,
    not a redistribution of the full CityGML archive.  Only roof topology and
    relative heights are retained for buildings inside the requested scope.
    """
    root = Path(root)
    source_bbox = _scope_bbox_epsg2263(Path(tiles_path))
    candidates = [p for p in find_citygml(root) if (_envelope(p) and _overlap(_envelope(p), source_bbox))]
    if not candidates:
        raise FileNotFoundError("no extracted CityGML file intersects the requested fidelity scope")

    records: dict[str, dict[str, Any]] = {}
    scanned = 0
    for path in candidates:
        # Clear each completed bldg:Building element immediately; this keeps a
        # 500+ MB CityGML tile well inside the 16 GB machine budget.
        for _event, element in ET.iterparse(path, events=("end",)):
            if _local_name(element.tag) != "Building":
                continue
            scanned += 1
            source_id = _building_bin(element)
            if not source_id:
                element.clear()
                continue
            roof_rings: list[list[tuple[float, float, float]]] = []
            ground_rings: list[list[tuple[float, float, float]]] = []
            for surface in element.iter():
                local = _local_name(surface.tag)
                if local == "RoofSurface":
                    roof_rings.extend(_numeric_poslists(surface))
                elif local == "GroundSurface":
                    ground_rings.extend(_numeric_poslists(surface))
            all_pts = [p for ring in (roof_rings or ground_rings) for p in ring]
            if not all_pts:
                element.clear()
                continue
            bounds = (min(p[0] for p in all_pts), min(p[1] for p in all_pts),
                      max(p[0] for p in all_pts), max(p[1] for p in all_pts))
            if not _overlap(bounds, source_bbox):
                element.clear()
                continue
            base_pts = [p for ring in (ground_rings or roof_rings) for p in ring]
            # Reference is the source building's own ground-face centre, not
            # an arbitrary map origin, so it can be translated to any target.
            ref_x = sum(p[0] for p in base_pts) / len(base_pts)
            ref_y = sum(p[1] for p in base_pts) / len(base_pts)
            ref_z = min(p[2] for p in base_pts)
            # Convert the reference to the local metre frame just once.
            from rasterio.warp import transform
            from src.gis.contiguous_rebuild import _common

            _from_uv, to_ll, _to_uv, to_xy = _common()
            ref_lon, ref_lat = transform("EPSG:2263", "EPSG:4326", [ref_x], [ref_y])
            ref_local = to_xy(ref_lat[0], ref_lon[0])
            faces = [_to_scope_local(ring, reference_xy=ref_local, reference_z_ft=ref_z) for ring in roof_rings]
            faces = [face for face in faces if len(face) >= 4]
            if faces:
                zs = [p[2] for face in faces for p in face]
                records[source_id] = {
                    "roof_faces": faces,
                    "reference": [round(ref_local[0], 3), round(ref_local[1], 3)],
                    "roof_min_m": round(min(zs), 3),
                    "roof_max_m": round(max(zs), 3),
                    "roof_kind": "faceted" if max(zs) - min(zs) > 0.25 else "flat",
                    "source": "official_nyc_citygml_3d_building_model",
                }
            element.clear()

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "source": "official_nyc_citygml_3d_building_model",
        "source_bbox_epsg2263": [round(v, 3) for v in source_bbox],
        "citygml_files": [p.name for p in candidates],
        "buildings_scanned": scanned,
        "massing_records": records,
        "clean_ip": "Derived massing/roof geometry only; no raw CityGML, signs, logos, addresses, or photographic textures are exported.",
    }
    out_path.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage the official NYC 3D building model on D:.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--extract", action="store_true", help="Extract after download; requires --download.")
    parser.add_argument("--tiles-path", type=Path, help="Contiguous scope plan to slice into a compact massing index.")
    parser.add_argument("--out-path", type=Path, help="Output JSON path for --tiles-path.")
    args = parser.parse_args()
    if args.extract and not args.download:
        parser.error("--extract requires --download")
    if args.download:
        print(json.dumps({"archive": str(download(root=args.root, extract=args.extract))}, indent=2))
    if args.tiles_path:
        if not args.out_path:
            parser.error("--tiles-path requires --out-path")
        print(json.dumps({"massing_index": str(build_scope_massing_index(
            tiles_path=args.tiles_path, out_path=args.out_path, root=args.root,
        ))}, indent=2))
    print(json.dumps(preflight(args.root), indent=2))


if __name__ == "__main__":
    main()
