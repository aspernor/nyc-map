"""Engine-agnostic fence / gate panel slots along straight runs (Layer 2).

A panel socket has a fixed slot length (its native model's extent along the run; kept in sync with the
target's measured `panel_span_local_x` in `targets/fivem_gtav/prop_map.json` by a test). A row's `xy_nu` is
the slot START and `heading_deg` turns the panel's local +X onto the run (heading_of(run) + 90); rows carry
`"panel": True` so the target compiler can move the archetype's own pivot (start / centre / end) onto the slot.
"""
from __future__ import annotations

import math
import zlib
from typing import Any

# socket -> slot length (m) along the run
PANEL_SLOT_M: dict[str, float] = {
    "yard_fence_ny": 2.06,
    "front_yard_iron_ny": 1.786,
    "front_yard_green_iron_ny": 1.305,
    "front_yard_iron_curb_ny": 1.931,
    "front_yard_picket_ny": 1.853,
    "front_yard_iron_gate_ny": 1.338,
    "front_yard_green_gate_ny": 1.411,
    "yard_privacy_white_ny": 2.07,
    "yard_privacy_lattice_ny": 2.008,
    "yard_privacy_wood_ny": 2.005,
    "yard_privacy_wood_alt_ny": 1.996,
    "yard_privacy_wood_gate_ny": 1.696,
    "vacant_plywood_fence_ny": 2.775,
    "vacant_plywood_wide_ny": 5.599,
    "vacant_corrugated_fence_ny": 2.32,
    "parking_arm_barrier_ny": 5.528,
    "parking_arm_barrier_wide_ny": 7.957,
    "court_gate_double_ny": 3.391,
    "court_gate_wide_ny": 5.858,
    "park_iron_fence_ny": 1.255,
    "park_iron_fence_wide_ny": 2.519,
    "park_iron_gate_ny": 1.255,
}
# Solid panels (boards, plywood, sheet metal) would z-fight where fitted slots overlap: alternate slots step
# this far off the run line.
SOLID_PANEL_SOCKETS = frozenset({
    "yard_privacy_white_ny", "yard_privacy_lattice_ny", "yard_privacy_wood_ny", "yard_privacy_wood_alt_ny",
    "vacant_plywood_fence_ny", "vacant_plywood_wide_ny", "vacant_corrugated_fence_ny",
})
SOLID_STAGGER_M = 0.03
MIN_FILL = 0.6  # a run shorter than 60 % of a slot gets no panel


def run_heading_deg(ux: float, uy: float) -> float:
    """Heading that turns a panel's local +X onto the run direction (ux, uy)."""
    return (math.degrees(math.atan2(-ux, uy)) + 90.0) % 360.0


def stable_pick(key: str, choices: tuple[tuple[str, float], ...]) -> str:
    """Deterministic weighted choice from a string key (same lot -> same fence style on every rebuild)."""
    total = sum(w for _, w in choices)
    r = (zlib.crc32(key.encode("utf-8")) % 10_000) / 10_000.0 * total
    for name, w in choices:
        r -= w
        if r < 0:
            return name
    return choices[-1][0]


def fitted_panel_rows(a: tuple[float, float], b: tuple[float, float], socket: str, *, source: str,
                      z_offset_m: float, slot_m: float | None = None) -> list[dict[str, Any]]:
    """Panels that exactly span a -> b: n = ceil(len / slot) slots spread so the first starts at `a` and the
    last ends at `b` (neighbours overlap a little instead of leaving gaps or overshooting the run)."""
    L = float(slot_m or PANEL_SLOT_M[socket])
    seg = math.hypot(b[0] - a[0], b[1] - a[1])
    if seg < MIN_FILL * L:
        return []
    ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
    hdg = round(run_heading_deg(ux, uy), 1)
    n = max(1, math.ceil(seg / L - 1e-6))
    starts = [0.5 * (seg - L)] if n == 1 else [k * (seg - L) / (n - 1) for k in range(n)]
    solid = socket in SOLID_PANEL_SOCKETS
    rows = []
    for k, d in enumerate(starts):
        off = (SOLID_STAGGER_M if k % 2 else 0.0) if solid else 0.0
        x = a[0] + ux * d - uy * off
        y = a[1] + uy * d + ux * off
        rows.append({"socket": socket, "xy_nu": [round(x, 3), round(y, 3)], "heading_deg": hdg,
                     "z_offset_m": z_offset_m, "panel": True, "source": f"{source}:{k}"})
    return rows


def gate_row(center: tuple[float, float], direction: tuple[float, float], socket: str, *, source: str,
             z_offset_m: float, slot_m: float | None = None) -> dict[str, Any]:
    """One gate leaf centred on `center`, hinged at the low end of `direction`."""
    L = float(slot_m or PANEL_SLOT_M[socket])
    dl = math.hypot(*direction) or 1.0
    ux, uy = direction[0] / dl, direction[1] / dl
    return {"socket": socket, "xy_nu": [round(center[0] - ux * 0.5 * L, 3), round(center[1] - uy * 0.5 * L, 3)],
            "heading_deg": round(run_heading_deg(ux, uy), 1), "z_offset_m": z_offset_m, "panel": True,
            "source": source}
