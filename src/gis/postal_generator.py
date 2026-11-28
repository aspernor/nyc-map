"""Generate deterministic, city-agnostic postal points from a city-base file."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def _xy(record: dict[str, Any]) -> tuple[float, float] | None:
    try:
        x, y = float(record["x"]), float(record["y"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


def generate_postals(city_base_path: Path, out_json_path: Path) -> list[dict]:
    """Write postal points derived from place, seam and POI records.

    Codes are assigned in coordinate order, making output stable for unchanged
    input data. ``area`` comes from the nearest named place, with a generic
    fallback for source data that has no named places.
    """
    records = json.loads(Path(city_base_path).read_text(encoding="utf-8"))
    places = []
    for record in records:
        if record.get("k") == "place":
            xy = _xy(record)
            if xy:
                places.append((xy[0], xy[1], str(record.get("n") or "Central")))

    points: dict[tuple[float, float], str | None] = {}
    for record in records:
        kind = record.get("k")
        if kind == "place" or kind == "poi":
            xy = _xy(record)
            if xy:
                points.setdefault(xy, None)
        elif kind == "seam":
            coords = record.get("c", [])
            if isinstance(coords, list) and len(coords) >= 4:
                try:
                    values = [float(value) for value in coords]
                    if all(math.isfinite(value) for value in values[:4]):
                        points.setdefault(((values[0] + values[2]) / 2, (values[1] + values[3]) / 2), None)
                except (TypeError, ValueError):
                    continue

    ordered = sorted(points)
    if len(ordered) > 8999:
        # Four digit allocation begins at 1001 and ends at 9999.
        ordered = ordered[:8999]
    result = []
    for index, (x, y) in enumerate(ordered, start=1001):
        area = min(places, key=lambda place: (place[0] - x) ** 2 + (place[1] - y) ** 2)[2] if places else "Central"
        result.append({"code": f"{index:04d}", "x": float(x), "y": float(y), "area": area})

    output = Path(out_json_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
