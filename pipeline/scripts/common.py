"""Shared settings for the compressed-NYC preview.

Coordinates: local metres, x east / y north, origin in Midtown.
Game world = real world scaled by SCALE about the origin, but every block
is a 1:1 sample of the real city taken from the matching real location.
"""
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"
DL_CENSUS = ROOT / "dl_census"
DL_OSM = ROOT / "dl_osm"

LAT0, LON0 = 40.755, -73.975
KX = math.cos(math.radians(LAT0)) * 111320.0
KY = 110574.0

SCALE = 0.25          # game distance / real distance
PITCH = 140.0         # game metres between block centres
WINDOW = 120.0        # size of the real-world sample copied into each block
GRID_DEG = 29.0       # Manhattan street grid rotation (east of north)

# Outer edge of the playable city (real metres, rotated with the grid)
REGION_CENTER_LL = (40.765, -73.962)
REGION_A = 14800.0    # half-length along the avenues
REGION_B = 7600.0     # half-width across


def to_xy(lat, lon):
    return ((lon - LON0) * KX, (lat - LAT0) * KY)


def to_ll(x, y):
    return (LAT0 + y / KY, LON0 + x / KX)


_t = math.radians(GRID_DEG)
U = (math.sin(_t), math.cos(_t))     # along the avenues
V = (math.cos(_t), -math.sin(_t))    # along the cross streets


def from_uv(u, v):
    return (u * U[0] + v * V[0], u * U[1] + v * V[1])


def to_uv(x, y):
    return (x * U[0] + y * U[1], x * V[0] + y * V[1])
