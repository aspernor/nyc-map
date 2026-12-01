#!/usr/bin/env python3
"""Automated Layer 0 Hero (Wikimedia Commons) + Street (Mapillary) Reference Harvester.

Zero manual photo saving. Supports `--slot <slot_id>` or `--all-wave1`:
  1. Queries the Wikimedia Commons MediaWiki API with graceful retry/caching to
     download 2-4 unobstructed architectural hero photos (`hero_01.jpg`, ...)
     into `builds/<slot_id>/ref_board/` and stitches `hero_ref_board.png`.
     (Search keywords live strictly in Layer 0 reference harvesting and are NEVER
     written into Layer 2 Master IR or Layer 3 FiveM outputs.)
  2. Curates 8-12 non-time-travel street captures from `refs/mlo_ground_truth/<slot_id>/`
     (via `build_ref_board.py`, filtering out highway/obstructed frames where possible)
     and stitches `builds/<slot_id>/ref_board/street_ref_board.png`.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "pipeline" / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "pipeline" / "scripts"))

from build_ref_board import build_reference_board  # noqa: E402

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "NYCMloRefHarvester/1.0 (https://github.com/nyc-map-local; architectural-reference-qa)"

# Layer 0 reference-only Wikimedia Commons search queries for all 17 Wave 1 slots.
# NEVER exported to Layer 2 Master IR or Layer 3 compiled game assets.
WAVE1_COMMONS_QUERIES: dict[str, list[str]] = {
    "bx_rpt": ['"River Park Towers" Bronx', "River Park Towers Harlem River", "Richman Plaza Bronx"],
    "bx_highbridge": ['"Highbridge Gardens" Bronx', "Highbridge Bronx apartment building", "Ogden Avenue Bronx"],
    "bx_sevside_187": ['"Arthur Avenue" Bronx buildings', '"East 187th Street" Bronx', "Belmont Bronx tenement"],
    "bx_courtlandt": ['"Melrose Houses" Bronx', '"Courtlandt Avenue" Bronx', "Melrose Bronx apartments"],
    "bx_mott_haven": ['"Mott Haven Houses" Bronx', '"Mott Haven" Bronx housing', "Willis Avenue Bronx"],
    "bx_monterey": ['"Twin Parks" Bronx', "Twin Parks Northeast Bronx", "Tremont Bronx apartments"],
    "mn_sugar_hill": ['"Sugar Hill" Harlem brownstones', '"Sugar Hill" Manhattan rowhouse', "Hamilton Heights brownstones"],
    "mn_polo_grounds": ['"Polo Grounds Towers"', "Polo Grounds Towers Harlem", "Polo Grounds housing Manhattan"],
    "mn_grant": ['"General Grant Houses"', "Grant Houses Manhattanville", "Manhattanville Houses"],
    "mn_wagner_taft": ['"Wagner Houses" East Harlem', '"Taft Houses" Harlem', "East Harlem housing projects"],
    "bk_brownsville": ['"Brownsville Houses" Brooklyn', "Brownsville Brooklyn housing", "Livonia Avenue Brooklyn"],
    "bk_canarsie": ['"Canarsie" Brooklyn houses', "Canarsie Brooklyn residential street", "Canarsie Brooklyn"],
    "bk_flatbush": ['"Flatbush Avenue" Brooklyn buildings', '"Church Avenue" Flatbush', "Flatbush Brooklyn rowhouse"],
    "bk_bedstuy_marcy": ['"Marcy Houses" Brooklyn', "Marcy Houses Bedford-Stuyvesant", "Bedford-Stuyvesant brownstones"],
    "bk_east_ny_pink": ['"Pink Houses" Brooklyn', "Louis Heaton Pink Houses", "East New York Brooklyn housing"],
    "qn_queensbridge": ['"Queensbridge Houses"', "Queensbridge Houses Long Island City", "Queensbridge housing"],
    "qn_south_jamaica": ['"South Jamaica Houses"', "South Jamaica Queens houses", "Jamaica Queens residential"],
}

_SKIP_TITLE_RE = re.compile(
    r"(logo|map|plan|diagram|svg|plaque|sign|portrait|mayor|governor|baseball|stadium|game|"
    r"firefighter|police|arrest|protest|parade|subway_station|train|bus|interior_crowd|flag|coat_of_arms)",
    re.I,
)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fname in ("segoeuib.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        for base in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts/Supplemental"):
            p = Path(base) / fname
            if p.is_file():
                try:
                    return ImageFont.truetype(str(p), size)
                except Exception:
                    pass
    return ImageFont.load_default()


def _http_get_bytes(url: str, *, retries: int = 3, timeout: float = 15.0) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except Exception as exc:
            last_err = exc
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"HTTP fetch failed after {retries} attempts for {url}: {last_err}")


def _search_wikimedia_commons(query: str, limit: int = 12) -> list[dict[str, Any]]:
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": "6",  # File:
        "gsrsearch": f"{query} filetype:bitmap",
        "gsrlimit": str(limit),
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": "1280",
    }
    url = f"{COMMONS_API}?{urllib.parse.urlencode(params)}"
    payload = json.loads(_http_get_bytes(url).decode("utf-8"))
    pages = (payload.get("query") or {}).get("pages") or {}
    results: list[dict[str, Any]] = []
    for page in sorted(pages.values(), key=lambda p: int(p.get("index", 9999))):
        title = str(page.get("title") or "")
        if _SKIP_TITLE_RE.search(title):
            continue
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        ii = infos[0]
        mime = str(ii.get("mime") or "")
        if mime not in ("image/jpeg", "image/png"):
            continue
        w = int(ii.get("width") or 0)
        h = int(ii.get("height") or 0)
        if w < 500 or h < 350:
            continue
        aspect = w / max(1, h)
        if aspect < 0.55 or aspect > 3.2:
            continue
        dl_url = str(ii.get("thumburl") or ii.get("url") or "")
        if not dl_url:
            continue
        meta = ii.get("extmetadata") or {}
        lic = str((meta.get("LicenseShortName") or {}).get("value") or "Wikimedia Commons")
        date_str = str((meta.get("DateTimeOriginal") or meta.get("DateTime") or {}).get("value") or "")
        date_clean = re.sub(r"<[^>]+>", "", date_str).strip()[:10]
        results.append({
            "title": title.replace("File:", "").strip(),
            "url": dl_url,
            "orig_url": str(ii.get("url") or dl_url),
            "width": w,
            "height": h,
            "license": re.sub(r"<[^>]+>", "", lic).strip()[:40],
            "date": date_clean,
            "query": query,
        })
    return results


def _stitch_hero_board(slot_id: str, heroes: list[dict[str, Any]], out_png: Path) -> Path | None:
    if not heroes:
        return None
    cols = 2 if len(heroes) >= 2 else 1
    rows = math.ceil(len(heroes) / cols)
    tw, th, cap_h, pad, hdr_h = 640, 420, 44, 16, 58
    W = cols * tw + (cols + 1) * pad
    H = hdr_h + rows * (th + cap_h) + (rows + 1) * pad

    board = Image.new("RGB", (W, H), (12, 16, 24))
    draw = ImageDraw.Draw(board)
    f_hdr = _load_font(20)
    f_sub = _load_font(13)
    f_cap = _load_font(13)

    draw.rectangle([0, 0, W, hdr_h], fill=(18, 25, 38))
    draw.text(
        (pad, 10),
        f"HERO ARCHITECTURAL REFERENCE BOARD — SLOT {slot_id.upper()} ({len(heroes)} PHOTOS)",
        fill=(241, 245, 249),
        font=f_hdr,
    )
    draw.text(
        (pad, 36),
        "Layer 0 visual reference only (Wikimedia Commons / local aerial fallback) — zero trademarks exported to Layer 2/3",
        fill=(148, 163, 184),
        font=f_sub,
    )

    for idx, item in enumerate(heroes):
        r, c = idx // cols, idx % cols
        x0 = pad + c * (tw + pad)
        y0 = hdr_h + pad + r * (th + cap_h + pad)
        img_p = Path(item["local_file"])
        if img_p.is_file():
            with Image.open(img_p) as raw_im:
                im = raw_im.convert("RGB")
                src_w, src_h = im.size
                target_ar = tw / th
                src_ar = src_w / max(1, src_h)
                if src_ar > target_ar:
                    cw = int(round(src_h * target_ar))
                    left = max(0, (src_w - cw) // 2)
                    im = im.crop((left, 0, left + cw, src_h))
                else:
                    ch = int(round(src_w / target_ar))
                    top = max(0, (src_h - ch) // 2)
                    im = im.crop((0, top, src_w, top + ch))
                im = im.resize((tw, th), Image.Resampling.LANCZOS)
            board.paste(im, (x0, y0))
        draw.rectangle([x0, y0, x0 + tw - 1, y0 + th + cap_h - 1], outline=(51, 65, 85), width=2)
        draw.rectangle([x0 + 1, y0 + th, x0 + tw - 2, y0 + th + cap_h - 2], fill=(20, 29, 44))
        line1 = f"#{idx + 1:02d}  {item.get('title', 'Hero Reference')}"[:76]
        line2 = f"Source: {item.get('source', 'wikimedia_commons')} | {item.get('width', 0)}x{item.get('height', 0)} | {item.get('license', '')} {item.get('date', '')}"
        draw.text((x0 + 10, y0 + th + 5), line1, fill=(241, 245, 249), font=f_cap)
        draw.text((x0 + 10, y0 + th + 23), line2[:86], fill=(125, 211, 252), font=f_cap)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    board.save(out_png, format="PNG", optimize=True)
    return out_png


def harvest_hero_refs(
    slot_id: str,
    ref_board_dir: Path,
    refs_root: Path,
    *,
    max_photos: int = 4,
    force: bool = False,
) -> dict[str, Any]:
    ref_board_dir.mkdir(parents=True, exist_ok=True)
    manifest_p = ref_board_dir / "hero_manifest.json"
    board_p = ref_board_dir / "hero_ref_board.png"

    # Reuse cached hero photos unless --force
    if not force and manifest_p.is_file() and board_p.is_file():
        cached = json.loads(manifest_p.read_text(encoding="utf-8"))
        if cached.get("heroes") and all(Path(h["local_file"]).is_file() for h in cached["heroes"]):
            return {**cached, "cached": True}

    queries = WAVE1_COMMONS_QUERIES.get(slot_id) or [f"{slot_id.replace('_', ' ')} New York City building"]
    picked: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    api_errors: list[str] = []

    for q in queries:
        if len(picked) >= max_photos:
            break
        try:
            hits = _search_wikimedia_commons(q, limit=10)
        except Exception as exc:
            api_errors.append(f"{q}: {exc}")
            continue
        for h in hits:
            if len(picked) >= max_photos:
                break
            tkey = h["title"].lower()
            if tkey in seen_titles:
                continue
            out_img = ref_board_dir / f"hero_{len(picked) + 1:02d}.jpg"
            try:
                raw = _http_get_bytes(h["url"], retries=2, timeout=15.0)
                out_img.write_bytes(raw)
                with Image.open(out_img) as im:
                    im.verify()
                seen_titles.add(tkey)
                picked.append({
                    **h,
                    "source": "wikimedia_commons",
                    "local_file": str(out_img),
                })
                time.sleep(0.25)  # Polite pacing for Commons API
            except Exception as exc:
                api_errors.append(f"download {h['title']}: {exc}")
                if out_img.is_file():
                    out_img.unlink(missing_ok=True)

    # Graceful offline fallback: copy local NYS ortho aerial overview if Commons was unreachable
    if len(picked) < 2:
        aerial_dir = refs_root / slot_id / "aerial"
        if aerial_dir.is_dir():
            for cand in sorted(aerial_dir.glob("*.jpg"))[: max(0, 2 - len(picked))]:
                out_img = ref_board_dir / f"hero_{len(picked) + 1:02d}.jpg"
                out_img.write_bytes(cand.read_bytes())
                with Image.open(out_img) as im:
                    w, h = im.size
                picked.append({
                    "title": f"Local Aerial Fallback ({cand.name})",
                    "source": "local_aerial_fallback",
                    "local_file": str(out_img),
                    "width": w,
                    "height": h,
                    "license": "NYS ITS Ortho",
                    "date": "2024",
                })

    _stitch_hero_board(slot_id, picked, board_p)
    result = {
        "slot_id": slot_id,
        "hero_count": len(picked),
        "wikimedia_count": sum(1 for h in picked if h.get("source") == "wikimedia_commons"),
        "hero_ref_board": str(board_p) if board_p.is_file() else None,
        "heroes": picked,
        "api_errors": api_errors[:6],
        "cached": False,
    }
    manifest_p.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def harvest_slot_refs(
    slot_id: str,
    *,
    refs_root: Path = REPO_ROOT / "refs" / "mlo_ground_truth",
    builds_root: Path = REPO_ROOT / "builds",
    skip_hero: bool = False,
    skip_street: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    ref_board_dir = builds_root / slot_id / "ref_board"
    ref_board_dir.mkdir(parents=True, exist_ok=True)

    hero_res: dict[str, Any] = {"skipped": True}
    if not skip_hero:
        hero_res = harvest_hero_refs(slot_id, ref_board_dir, refs_root, max_photos=4, force=force)

    street_res: dict[str, Any] = {"skipped": True}
    if not skip_street:
        street_png = ref_board_dir / "street_ref_board.png"
        if (refs_root / slot_id / "cameras.json").is_file():
            try:
                street_res = build_reference_board(slot_id, refs_root, street_png, count=12)
                # Keep legacy `<slot>_street_ref_board.png` copy synced for compatibility
                legacy_png = ref_board_dir / f"{slot_id}_street_ref_board.png"
                if street_png.is_file():
                    legacy_png.write_bytes(street_png.read_bytes())
            except Exception as exc:
                street_res = {"error": str(exc), "selected_count": 0}
        else:
            street_res = {"error": f"No cameras.json in {refs_root / slot_id}", "selected_count": 0}

    return {
        "slot_id": slot_id,
        "hero": hero_res,
        "street": street_res,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automated Hero + Street Visual Reference Harvester")
    parser.add_argument("--slot", default="", help="Single slot_id (e.g. bx_rpt)")
    parser.add_argument("--all-wave1", action="store_true", help="Harvest all 17 Wave 1 slots")
    parser.add_argument("--slots-manifest", type=Path, default=REPO_ROOT / "config" / "slots_manifest.json")
    parser.add_argument("--refs-root", type=Path, default=REPO_ROOT / "refs" / "mlo_ground_truth")
    parser.add_argument("--builds-root", type=Path, default=REPO_ROOT / "builds")
    parser.add_argument("--skip-hero", action="store_true")
    parser.add_argument("--skip-street", action="store_true")
    parser.add_argument("--force", action="store_true", help="Re-download even if cached")
    args = parser.parse_args(argv)

    slots_doc = json.loads(args.slots_manifest.read_text(encoding="utf-8"))
    if args.all_wave1:
        target_ids = [str(s["slot_id"]) for s in slots_doc if int(s.get("wave", 0)) == 1]
    elif args.slot:
        target_ids = [args.slot]
    else:
        raise SystemExit("Pass either --slot <slot_id> or --all-wave1")

    for sid in target_ids:
        res = harvest_slot_refs(
            sid,
            refs_root=args.refs_root,
            builds_root=args.builds_root,
            skip_hero=args.skip_hero,
            skip_street=args.skip_street,
            force=args.force,
        )
        hc = res["hero"].get("hero_count", 0)
        wc = res["hero"].get("wikimedia_count", 0)
        sc = res["street"].get("selected_count", 0)
        print(f"  [REFS] {sid:18s} -> hero={hc} (commons={wc}), street={sc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
