import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union
from common import WORK, WINDOW, to_xy, to_uv, from_uv
tiles = json.loads((WORK / "tiles_v2.json").read_text(encoding="utf-8"))
def win(t):
    ru, rv = to_uv(*t["rc"]); h = WINDOW / 2
    return Polygon([from_uv(ru + a * h, rv + b * h) for a, b in [(-1,-1),(1,-1),(1,1),(-1,1)]])
W = unary_union([win(t) for t in tiles])
P = [("Queensbridge",40.7560,-73.9445,"marked"),("Marcy",40.6955,-73.9495,"marked"),("Polo Grounds",40.8300,-73.9370,"marked"),
     ("Patterson",40.8140,-73.9230,"marked"),("Red Hook Houses",40.6755,-74.0050,"marked"),("Wagner",40.7985,-73.9365,"marked"),
     ("Smith Houses",40.7105,-73.9985,"marked"),("Farragut",40.6995,-73.9800,"marked"),
     ("Lincoln Houses",40.8090,-73.9400,""),("Grant Houses",40.8145,-73.9570,""),("St. Nicholas Houses",40.8120,-73.9440,""),
     ("Johnson Houses",40.7945,-73.9425,""),("Ingersoll",40.6935,-73.9810,""),("Whitman",40.6915,-73.9775,""),
     ("Sumner",40.6960,-73.9410,""),("Tompkins",40.6970,-73.9475,""),("Lafayette Gardens",40.6905,-73.9585,""),
     ("Gowanus Houses",40.6845,-73.9855,""),("Mott Haven Houses",40.8105,-73.9245,""),("Melrose",40.8205,-73.9175,""),
     ("Ravenswood",40.7635,-73.9330,""),("Astoria Houses",40.7735,-73.9325,""),("Woodside Houses",40.7495,-73.9045,""),
     ("Baruch Houses",40.7160,-73.9780,""),("Riis Houses",40.7230,-73.9765,""),("Douglass Houses",40.7985,-73.9645,"")]
for n, lat, lon, tag in P:
    d = Point(to_xy(lat, lon)).buffer(150)
    frac = d.intersection(W).area / d.area
    print(f"{n:22s} {tag:7s} sampled: {frac*100:4.0f}% of a 300 m circle")
