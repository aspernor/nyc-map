import json, sys, math
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, SCALE, to_xy
from layout_v2 import ZONES
def load(p): return json.loads(Path(p).read_text(encoding="utf-8"))
for label, f in [("v1", WORK/"final"/"city-buildings.json"), ("v2", WORK/"v2"/"city-buildings.json")]:
    B = load(f)
    for name, ll, rin, rout, sz in ZONES:
        zx, zy = to_xy(*ll); zx *= SCALE; zy *= SCALE
        inz = []
        for b in B:
            xs, ys = b[2::2], b[3::2]
            cx, cy = sum(xs)/len(xs), sum(ys)/len(ys)
            if math.hypot(cx-zx, cy-zy) < rin: inz.append(b[0])
        print(label, name.ljust(20), "bldgs", len(inz), " >60m", sum(h>60 for h in inz), " >100m", sum(h>100 for h in inz), " mean h", round(sum(inz)/max(1,len(inz)),1))
