#!/usr/bin/env python3
"""
Full-Map Mapillary Street-Level Reference Sweeper + Contact Sheet Builder
- Sweeps all 17 Wave 1 MLO slots + 15 macro NYC zones (32 zones total).
- Filters for sharp, non-pano street views spread across different capture
  sequences, compass angles, and street blocks (respecting the 0.01 deg^2 bbox cap).
- Auto-builds 4x3 labeled contact sheets in refs/mapillary/_contact_sheets/
  and an interactive gallery.html viewer for rapid missing-asset scanning.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import math
import os
import socketserver
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Dict, List, Tuple

try:
    from PIL import Image, ImageDraw, ImageOps
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


# (category, display_name, lat, lon)
NYC_ZONES: Dict[str, Tuple[str, str, float, float]] = {
    # --- 18 Wave 1 MLO Slots ---
    "bx_rpt": ("mlo", "Bronx - River Park Towers", 40.8558, -73.9209),
    "bx_highbridge": ("mlo", "Bronx - Highbridge Gardens", 40.83730, -73.92980),
    "bx_sevside_187": ("mlo", "Bronx - Belmont / E 187th St", 40.8554, -73.8891),
    "bx_courtlandt": ("mlo", "Bronx - Melrose / Courtlandt", 40.82080, -73.91900),
    "bx_mott_haven": ("mlo", "Bronx - Mott Haven Houses", 40.81180, -73.92250),
    "bx_monterey": ("mlo", "Bronx - E 180th / Monterey Ave", 40.84680, -73.89350),
    "mn_sugar_hill": ("mlo", "Harlem - Sugar Hill", 40.8296, -73.9437),
    "mn_polo_grounds": ("mlo", "Harlem - Polo Grounds Towers", 40.83170, -73.93720),
    "mn_grant": ("mlo", "Harlem - General Grant Houses", 40.8139, -73.9565),
    "mn_wagner": ("mlo", "East Harlem - Robert F. Wagner Houses", 40.80026, -73.93230),
    "mn_taft": ("mlo", "East Harlem - Senator Robert A. Taft Houses", 40.79850, -73.94620),
    "bk_brownsville": ("mlo", "Brooklyn - Brownsville / Van Dyke / Tilden", 40.66527, -73.90606),
    "bk_canarsie": ("mlo", "Brooklyn - Canarsie Residential", 40.6402, -73.9016),
    "bk_flatbush": ("mlo", "Brooklyn - Flatbush / Church Ave", 40.6497, -73.9585),
    "bk_bedstuy_marcy": ("mlo", "Brooklyn - Bed-Stuy & Marcy Houses", 40.69720, -73.95160),
    "bk_east_ny_pink": ("mlo", "Brooklyn - East NY / Pink Houses", 40.66830, -73.86700),
    "qn_queensbridge": ("mlo", "Queens - Queensbridge Houses", 40.7554, -73.9452),
    "qn_south_jamaica": ("mlo", "Queens - South Jamaica Houses I & II", 40.69770, -73.79600),

    # --- 15 Macro Corridors & Borough Zones (Full-Map Asset Coverage) ---
    "mn_times_square": ("macro", "Manhattan - Times Square / Midtown", 40.7580, -73.9855),
    "mn_fidi_lower": ("macro", "Manhattan - FiDi / Lower Manhattan", 40.7074, -74.0113),
    "mn_125th_harlem": ("macro", "Manhattan - 125th St Commercial", 40.8090, -73.9484),
    "mn_chinatown_les": ("macro", "Manhattan - Chinatown / LES", 40.7158, -73.9970),
    "mn_wash_heights": ("macro", "Manhattan - Washington Heights / GWB", 40.8484, -73.9375),
    "bx_fordham_rd": ("macro", "Bronx - Fordham Rd Commercial", 40.8617, -73.8975),
    "bx_yankee_161": ("macro", "Bronx - 161st St / Yankee Stadium El", 40.8276, -73.9259),
    "bk_dumbo_waterfront": ("macro", "Brooklyn - DUMBO / Bridge Waterfront", 40.7033, -73.9881),
    "bk_fulton_downtown": ("macro", "Brooklyn - Downtown / Fulton Mall", 40.6912, -73.9875),
    "bk_coney_island": ("macro", "Brooklyn - Coney Island / Surf Ave", 40.5755, -73.9795),
    "qn_astoria_steinway": ("macro", "Queens - Astoria / Steinway St", 40.7615, -73.9182),
    "qn_roosevelt_el": ("macro", "Queens - Jackson Heights / 7-Train El", 40.7466, -73.8913),
    "qn_flushing_main": ("macro", "Queens - Flushing Main St", 40.7595, -73.8300),
    "si_st_george": ("macro", "Staten Island - St. George North Shore", 40.6437, -74.0760),
    "nj_hudson_estates": ("macro", "NJ - Edgewater / Palisades Strip", 40.8270, -73.9752),
}


def api_get_json(url: str, token: str, retries: int = 3) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"OAuth {token}",
            "User-Agent": "NYCMapRefSweeper/2.0",
        },
    )
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise SystemExit("Mapillary returned 401 Unauthorized. Check your Client Token (format: MLY|...).")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    return {}


def download_cdn_image(url: str, dst: Path, retries: int = 3) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": "NYCMapRefSweeper/2.0"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                dst.write_bytes(resp.read())
            return True
        except Exception:
            if attempt < retries - 1:
                time.sleep(1.0 * (attempt + 1))
    return False


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def query_zone_images(lat: float, lon: float, pad: float, token: str, recent_only: bool) -> List[dict]:
    # Enforce Mapillary < 0.01 sq deg bbox cap
    bbox = f"{lon - pad:.5f},{lat - pad:.5f},{lon + pad:.5f},{lat + pad:.5f}"
    params: dict = {
        "bbox": bbox,
        "is_pano": "false",
        "fields": "id,thumb_1024_url,quality_score,compass_angle,captured_at,sequence,geometry",
        "limit": 500,
    }
    if recent_only:
        params["start_captured_at"] = "2020-01-01T00:00:00Z"
    url = f"https://graph.mapillary.com/images?{urllib.parse.urlencode(params)}"
    return api_get_json(url, token).get("data", [])


def select_diverse_images(candidates: List[dict], target_count: int) -> List[dict]:
    valid = [c for c in candidates if c.get("thumb_1024_url")]
    # Rank by visual quality_score first, then newer capture timestamp
    valid.sort(
        key=lambda d: (float(d.get("quality_score") or 0.0), int(d.get("captured_at") or 0)),
        reverse=True,
    )

    picked: List[dict] = []
    picked_coords: List[Tuple[float, float]] = []
    seen_seq_angle = set()

    # Pass 1: Strict spatial (>= 35m apart) + sequence/angle diversity
    for item in valid:
        seq = item.get("sequence") or item["id"]
        ang_bucket = int((item.get("compass_angle") or 0.0) // 45)
        coords = (item.get("geometry") or {}).get("coordinates") or [0.0, 0.0]
        lon, lat = float(coords[0]), float(coords[1])

        if (seq, ang_bucket) in seen_seq_angle:
            continue
        if any(haversine_m(lat, lon, plat, plon) < 35.0 for plat, plon in picked_coords):
            continue

        seen_seq_angle.add((seq, ang_bucket))
        picked_coords.append((lat, lon))
        picked.append(item)
        if len(picked) >= target_count:
            return picked

    # Pass 2: Relax spacing if zone is sparse
    picked_ids = {p["id"] for p in picked}
    for item in valid:
        if item["id"] in picked_ids:
            continue
        picked.append(item)
        picked_ids.add(item["id"])
        if len(picked) >= target_count:
            break
    return picked


def build_contact_sheet(zone_id: str, label: str, img_paths: List[Path], out_sheet: Path) -> None:
    if not HAS_PIL or not img_paths:
        return
    cols, rows = 4, math.ceil(len(img_paths) / 4)
    tw, th = 420, 270
    header_h = 44
    pad = 8
    sheet_w = cols * tw + (cols + 1) * pad
    sheet_h = header_h + rows * th + (rows + 1) * pad

    canvas = Image.new("RGB", (sheet_w, sheet_h), (18, 22, 29))
    draw = ImageDraw.Draw(canvas)
    draw.text((14, 14), f"{zone_id.upper()}  |  {label}  ({len(img_paths)} Mapillary street refs)", fill=(238, 242, 247))

    for idx, p in enumerate(img_paths):
        r, c = divmod(idx, cols)
        x = pad + c * (tw + pad)
        y = header_h + pad + r * (th + pad)
        try:
            with Image.open(p) as im:
                thumb = ImageOps.fit(im.convert("RGB"), (tw, th), method=Image.Resampling.LANCZOS)
                canvas.paste(thumb, (x, y))
        except Exception:
            draw.rectangle([x, y, x + tw, y + th], fill=(40, 44, 52))
        draw.rectangle([x, y, x + 52, y + 22], fill=(12, 15, 22))
        draw.text((x + 8, y + 5), f"#{idx + 1:02d}", fill=(250, 204, 21))

    out_sheet.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_sheet, format="JPEG", quality=86, optimize=True)


def write_gallery_html(out_root: Path, summary: List[dict]) -> None:
    data_json = json.dumps(summary)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NYC Mapillary Full-Map Reference Gallery</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ background: #10141c; color: #e2e8f0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
  header {{
    position: sticky; top: 0; z-index: 10; padding: 12px 18px;
    background: rgba(16, 20, 28, 0.94); backdrop-filter: blur(8px);
    border-bottom: 1px solid rgba(255,255,255,0.1);
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  }}
  h1 {{ font-size: 15px; }}
  .controls {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  button, select {{
    background: #1e293b; color: #f8fafc; border: 1px solid rgba(255,255,255,0.15);
    border-radius: 6px; padding: 6px 10px; font-size: 12px; cursor: pointer;
  }}
  button.active {{ background: #2563eb; border-color: #60a5fa; }}
  main {{ padding: 16px 18px 40px; }}
  .zone {{ margin-bottom: 28px; }}
  .zone-hdr {{
    display: flex; align-items: baseline; justify-content: space-between;
    margin-bottom: 10px; padding-bottom: 6px; border-bottom: 1px solid rgba(255,255,255,0.1);
  }}
  .zone-hdr h2 {{ font-size: 14px; color: #f8fafc; }}
  .zone-hdr span {{ font-size: 11px; color: #94a3b8; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 10px; }}
  .card {{ background: #181f2c; border-radius: 8px; overflow: hidden; border: 1px solid rgba(255,255,255,0.08); }}
  .card img {{ width: 100%; height: 175px; object-fit: cover; display: block; cursor: zoom-in; }}
  .card .meta {{ padding: 6px 8px; font-size: 11px; color: #94a3b8; display: flex; justify-content: space-between; }}
  #modal {{
    position: fixed; inset: 0; background: rgba(0,0,0,0.88); display: none;
    align-items: center; justify-content: center; z-index: 50; padding: 24px;
  }}
  #modal img {{ max-width: 95vw; max-height: 92vh; border-radius: 8px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>NYC Mapillary Full-Map Street Reference Sweep</h1>
    <div id="stats" style="font-size:11px;color:#94a3b8;margin-top:2px;"></div>
  </div>
  <div class="controls">
    <button id="fAll" class="active">All Zones</button>
    <button id="fMlo">17 Wave 1 MLOs</button>
    <button id="fMacro">15 Macro Corridors</button>
    <select id="selZone"><option value="">Jump to Zone...</option></select>
  </div>
</header>
<main id="content"></main>
<div id="modal" onclick="this.style.display='none'"><img id="modalImg" src="" /></div>
<script>
const ZONES = {data_json};
const content = document.getElementById('content');
const selZone = document.getElementById('selZone');
const stats = document.getElementById('stats');
let filter = 'all';

ZONES.forEach(z => {{
  const o = document.createElement('option');
  o.value = z.zone_id;
  o.textContent = `${{z.label}} (${{z.count}})`;
  selZone.appendChild(o);
}});

function render() {{
  const list = ZONES.filter(z => filter === 'all' || z.category === filter);
  const totalImgs = list.reduce((s, z) => s + z.count, 0);
  stats.textContent = `${{list.length}} zones • ${{totalImgs}} street-level photos • Contact sheets saved in _contact_sheets/`;
  content.innerHTML = list.map(z => `
    <section class="zone" id="z-${{z.zone_id}}">
      <div class="zone-hdr">
        <h2>${{z.label}} <code style="color:#60a5fa;font-size:12px;">(${{z.zone_id}})</code></h2>
        <span>${{z.count}} images • <a href="_contact_sheets/${{z.zone_id}}.jpg" target="_blank" style="color:#93c5fd;">Open 4×3 Contact Sheet</a></span>
      </div>
      <div class="grid">
        ${{z.images.map((im, i) => `
          <div class="card">
            <img loading="lazy" src="${{z.zone_id}}/${{im.file}}" onclick="openModal('${{z.zone_id}}/${{im.file}}')" />
            <div class="meta"><span>#${{String(i+1).padStart(2,'0')}} • Q:${{im.quality_score ? im.quality_score.toFixed(2) : 'n/a'}}</span><span>${{im.captured_year || ''}}</span></div>
          </div>
        `).join('')}}
      </div>
    </section>
  `).join('');
}}
window.openModal = src => {{
  document.getElementById('modalImg').src = src;
  document.getElementById('modal').style.display = 'flex';
}};
function setFilter(f, btnId) {{
  filter = f;
  ['fAll','fMlo','fMacro'].forEach(id => document.getElementById(id).classList.toggle('active', id === btnId));
  render();
}}
document.getElementById('fAll').onclick = () => setFilter('all', 'fAll');
document.getElementById('fMlo').onclick = () => setFilter('mlo', 'fMlo');
document.getElementById('fMacro').onclick = () => setFilter('macro', 'fMacro');
selZone.onchange = () => {{
  if (!selZone.value) return;
  const el = document.getElementById('z-' + selZone.value);
  if (el) el.scrollIntoView({{ behavior: 'smooth' }});
}};
render();
</script>
</body>
</html>"""
    (out_root / "gallery.html").write_text(html, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Sweep Mapillary street refs for the full NYC map + build contact sheets")
    parser.add_argument("--token", default=os.environ.get("MAPILLARY_TOKEN", ""), help="Mapillary Client Token (MLY|...)")
    parser.add_argument("--scope", choices=["all", "mlos", "macro"], default="all", help="Which zones to sweep")
    parser.add_argument("--zone", default="", help="Optional single zone_id to sweep")
    parser.add_argument("--per-zone", type=int, default=12, help="Curated diverse photos per zone (default: 12)")
    parser.add_argument("--pad", type=float, default=0.0032, help="Half-bbox in degrees (~350m radius; stays << 0.01 deg^2)")
    parser.add_argument("--out", default="refs/mapillary", help="Output folder")
    parser.add_argument("--serve", action="store_true", help="Open local HTML reference gallery when done")
    parser.add_argument("--port", type=int, default=8940, help="Local gallery port")
    args = parser.parse_args()

    if not args.token:
        raise SystemExit(
            "Missing Mapillary token. Get a free Client Token (MLY|...) at "
            "https://www.mapillary.com/dashboard/developers and pass --token \"MLY|...\""
        )

    if args.zone:
        if args.zone not in NYC_ZONES:
            raise SystemExit(f"Unknown zone '{args.zone}'. Available: {', '.join(NYC_ZONES)}")
        targets = {args.zone: NYC_ZONES[args.zone]}
    elif args.scope == "mlos":
        targets = {k: v for k, v in NYC_ZONES.items() if v[0] == "mlo"}
    elif args.scope == "macro":
        targets = {k: v for k, v in NYC_ZONES.items() if v[0] == "macro"}
    else:
        targets = NYC_ZONES

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    sheets_dir = out_root / "_contact_sheets"

    print(f"\nSweeping Mapillary v4 across {len(targets)} NYC zones ({args.per_zone} photos/zone) -> {out_root}\n")
    summary: List[dict] = []
    total_saved = 0

    for idx, (zone_id, (cat, label, lat, lon)) in enumerate(targets.items(), 1):
        zone_dir = out_root / zone_id
        zone_dir.mkdir(parents=True, exist_ok=True)
        index_path = zone_dir / "index.json"

        # Fast resume if this zone was already fetched with enough images
        existing_jpgs = sorted(zone_dir.glob("*.jpg"))
        if index_path.exists() and len(existing_jpgs) >= args.per_zone:
            meta = json.loads(index_path.read_text(encoding="utf-8"))
            summary.append(meta)
            total_saved += len(meta.get("images", []))
            build_contact_sheet(zone_id, label, existing_jpgs[: args.per_zone], sheets_dir / f"{zone_id}.jpg")
            print(f"  [{idx:02d}/{len(targets):02d}] {zone_id:<20} cached ({len(existing_jpgs):>2} photos)")
            continue

        raw = query_zone_images(lat, lon, args.pad, args.token, recent_only=True)
        if len(raw) < args.per_zone:
            raw = query_zone_images(lat, lon, args.pad * 1.4, args.token, recent_only=False)

        picked = select_diverse_images(raw, args.per_zone)
        saved_records = []
        saved_paths: List[Path] = []

        for n, item in enumerate(picked, 1):
            img_id = item["id"]
            dst = zone_dir / f"{n:02d}_{img_id}.jpg"
            ok = dst.exists() or download_cdn_image(item["thumb_1024_url"], dst)
            if ok:
                saved_paths.append(dst)
                cap_ms = item.get("captured_at")
                cap_yr = time.gmtime(cap_ms / 1000.0).tm_year if cap_ms else None
                saved_records.append({
                    "file": dst.name,
                    "id": img_id,
                    "quality_score": item.get("quality_score"),
                    "compass_angle": item.get("compass_angle"),
                    "captured_year": cap_yr,
                    "coords": (item.get("geometry") or {}).get("coordinates"),
                })
                time.sleep(0.06)

        zone_meta = {
            "zone_id": zone_id,
            "category": cat,
            "label": label,
            "center": [lat, lon],
            "count": len(saved_records),
            "images": saved_records,
        }
        index_path.write_text(json.dumps(zone_meta, indent=2), encoding="utf-8")
        build_contact_sheet(zone_id, label, saved_paths, sheets_dir / f"{zone_id}.jpg")
        summary.append(zone_meta)
        total_saved += len(saved_records)
        print(f"  [{idx:02d}/{len(targets):02d}] {zone_id:<20} saved {len(saved_records):>2} photos (from {len(raw):>3} candidates)")

    (out_root / "manifest.json").write_text(json.dumps({"zones": summary, "total_images": total_saved}, indent=2), encoding="utf-8")
    write_gallery_html(out_root, summary)

    print(f"\nDone: {total_saved} curated NYC street-level images across {len(summary)} zones.")
    print(f"Contact sheets ready to upload for asset scanning: {sheets_dir}\n")

    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_root))
        url = f"http://127.0.0.1:{args.port}/gallery.html"
        print(f"Opening reference gallery at {url} (Ctrl+C to stop)...")
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("127.0.0.1", args.port), handler) as httpd:
            webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped local gallery server.")


if __name__ == "__main__":
    main()