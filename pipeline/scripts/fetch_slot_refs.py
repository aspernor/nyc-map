#!/usr/bin/env python3
"""Automated Layer 0 Hero (Wikimedia Commons GeoSearch) + Street (Mapillary) Reference Harvester.

Zero manual photo saving and zero hardcoded slot-ID photo tables.
Supports `--slot <slot_id>` or `--all-wave1`:
  1. Resolves each slot's canonical WGS84 center from ground-truth metadata
     (`mlo_1to1_blueprint.json`, `cameras.json`, `WAVE1_MLO_SLOTS`, or
     `restitch_slots_manifest.CANONICAL_WGS84_ORIGINS`).
  2. Queries Wikimedia Commons GeoSearch FIRST (`generator=geosearch`,
     `ggsradius=350`, `ggsnamespace=6`, `ggslimit=30`), expanding radius to
     `500 m` only if fewer than `max_photos` (4) valid architectural photos exist,
     and falling back to strict landmark-name text search only if still `< max_photos`.
  3. Filters out non-architectural / off-site junk generically via filename +
     category + description denylist regex, minimum resolution (`>= 800 px` wide),
     and HSV color-saturation filtering (preferring modern color architectural
     photos over B&W archival scans).
  4. Downloads 2-4 unobstructed architectural hero photos (`hero_01.jpg`, ...)
     into `builds/<slot_id>/ref_board/` and stitches `hero_ref_board.png`.
     (Layer 0 visual reference only — NEVER exported to Layer 2/3.)
  5. Curates 8-12 non-time-travel street captures from `refs/mlo_ground_truth/<slot_id>/`
     (via `build_ref_board.py`) and stitches `street_ref_board.png`.
"""
from __future__ import annotations

import argparse
import io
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
USER_AGENT = "NYCMloRefHarvester/2.0 (https://github.com/nyc-map-local; architectural-reference-qa)"

MIN_WIDTH_PX = 800
MIN_HEIGHT_PX = 450
MIN_COLOR_SATURATION = 0.055  # Below this threshold is effectively B&W / archival scan

# Generic non-architectural / off-site denylist checked across filename, categories & metadata.
_DENYLIST_RE = re.compile(
    r"(census|NARA|enumeration|demolished|locker|marshalling|Jersey|LOC\s+gsc|"
    r"Brooklyn\s+Tower|plaque|logo|(?<![a-z])map(?![a-z])|diagram|floorplan|"
    r"(?<![a-z])svg(?![a-z])|portrait|mayor|governor|baseball|stadium|"
    r"firefighter|police|arrest|protest|parade|coat_of_arms|flag\b|"
    r"paterson|dunbar|gravestone|cemetery|headstone|poster|flyer|leaflet|"
    r"postcard|screenshot|newspaper|menu|receipt|ticket|HABS|historic_american_buildings_survey|"
    r"black\s*&\s*white|black_and_white|interior_crowd|subway_station_sign|"
    r"station\s+sign|NYCS-bull-trans|bullet|shield|icon|"
    r"squirrel|squirel|brush\s+fire|track\s+installation|"
    r"subway\s+ACF|rolling\s+stock|subway\s+car)",
    re.I,
)

# Positive architectural/neighborhood cues used purely for ranking among valid local GeoSearch hits.
_ARCH_BONUS_RE = re.compile(
    r"(house|houses|tower|towers|apartment|apartments|building|buildings|nycha|"
    r"projects|brownstone|rowhouse|tenement|courtyard|plaza|gardens|ave|avenue|"
    r"street|st\b|blvd|boulevard|facade|housing|residential|block)",
    re.I,
)

# Mild penalty for purely non-building street subjects (vehicles, signs, bridges, equirectangular panos) when buildings exist.
_NON_BLDG_PENALTY_RE = re.compile(
    r"(bridge|subway_car|train|locomotive|bus\b|truck|car\b|bicycle|dog|cat|bird|"
    r"food|pizza|sandwich|coffee|mural|graffiti|statue|monument|memorial|signage|"
    r"street_sign|traffic_light|hydrant|manhole|mailbox|tree_trunk|flower|mapillary\s*\()",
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


def _http_get_bytes(url: str, *, retries: int = 3, timeout: float = 20.0) -> bytes:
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


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _resolve_slot_origin_and_label(
    slot_id: str,
    refs_root: Path,
    slots_manifest_path: Path | None = None,
) -> tuple[float | None, float | None, str, str]:
    """Resolve canonical (lat, lon, display_label, borough) generically with zero hardcoding."""
    lat: float | None = None
    lon: float | None = None
    label = ""
    borough = ""

    # 1. Check Wave 1 registry in harvest_mlo_ground_truth (canonical WGS84 source of truth)
    try:
        import harvest_mlo_ground_truth as hgt  # noqa: E402
        if slot_id in hgt.WAVE1_MLO_SLOTS:
            lbl, la, lo, _rad = hgt.WAVE1_MLO_SLOTS[slot_id]
            lat, lon, label = float(la), float(lo), str(lbl)
    except Exception:
        pass

    # 2. Check restitch_slots_manifest CANONICAL_WGS84_ORIGINS if not found above
    if lat is None or lon is None:
        try:
            import restitch_slots_manifest as rsm  # noqa: E402
            if slot_id in rsm.CANONICAL_WGS84_ORIGINS:
                la, lo = rsm.CANONICAL_WGS84_ORIGINS[slot_id]
                lat, lon = float(la), float(lo)
        except Exception:
            pass

    # 3. Check local ground-truth blueprint / cameras.json
    for fname in ("mlo_1to1_blueprint.json", "cameras.json"):
        p = refs_root / slot_id / fname
        if p.is_file():
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
                ow = doc.get("origin_wgs84")
                if (lat is None or lon is None) and isinstance(ow, dict) and "lat" in ow and "lon" in ow:
                    lat, lon = float(ow["lat"]), float(ow["lon"])
                if not label and doc.get("label"):
                    label = str(doc["label"])
            except Exception:
                pass

    # 4. Read borough from slots_manifest.json
    mpath = slots_manifest_path or (REPO_ROOT / "config" / "slots_manifest.json")
    if mpath.is_file():
        try:
            for s in json.loads(mpath.read_text(encoding="utf-8")):
                if str(s.get("slot_id")) == slot_id:
                    borough = str(s.get("borough") or "").replace("_", " ").title()
                    break
        except Exception:
            pass

    if not label:
        label = slot_id.replace("_", " ").title()
    return lat, lon, label, borough


def _build_strict_fallback_queries(label: str, borough: str) -> list[str]:
    """Derive strict landmark-name text queries generically from slot display label & borough."""
    queries: list[str] = []
    boro_clean = borough.strip() or "New York"
    core = label.split(" - ", 1)[1].strip() if " - " in label else label.strip()
    area = label.split(" - ", 1)[0].strip() if " - " in label else ""

    # Split compound labels like "Brownsville / Van Dyke / Tilden" or "Bed-Stuy & Marcy Houses"
    raw_parts = [p.strip() for p in re.split(r"\s*/\s*|\s+&\s+", core) if p.strip()]
    for part in raw_parts:
        # Strip trailing roman numerals like "I" / "II" that rarely appear in Commons titles
        clean_part = re.sub(r"\b(?:I|II|III)\b", "", part).strip()
        if len(clean_part) < 4:
            continue
        if any(k in clean_part.lower() for k in ("houses", "towers", "gardens", "plaza")):
            queries.append(f'"{clean_part}"')
            queries.append(f'"{clean_part}" {boro_clean}')
            # Also try short surname + Houses (e.g. "Senator Robert A. Taft Houses" -> "Taft Houses")
            m_short = re.search(r"([A-Za-z]+)\s+(Houses|Towers|Gardens)\b", clean_part, re.I)
            if m_short:
                short_name = f"{m_short.group(1)} {m_short.group(2)}"
                if short_name.lower() != clean_part.lower():
                    queries.append(f'"{short_name}" {boro_clean}')
            if area and "houses" in clean_part.lower():
                queries.append(f'"{area}" NYCHA')
        else:
            if area and area.lower() not in clean_part.lower():
                queries.append(f'"{clean_part}" {area}')
            queries.append(f'"{clean_part}" {boro_clean} building')

    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for q in queries:
        ql = q.lower()
        if ql not in seen:
            seen.add(ql)
            out.append(q)
    return out[:6]


def _extract_year(date_str: str) -> int:
    m = re.search(r"\b(18\d{2}|19\d{2}|20\d{2})\b", date_str or "")
    return int(m.group(1)) if m else 0


def _strip_html(raw: str) -> str:
    return re.sub(r"<[^>]+>", " ", str(raw or "")).strip()


def _parse_commons_pages(
    pages: dict[str, Any],
    *,
    origin_lat: float | None,
    origin_lon: float | None,
    method: str,
    query_label: str,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for page in sorted(pages.values(), key=lambda p: int(p.get("index", 9999))):
        title_full = str(page.get("title") or "")
        title = title_full.replace("File:", "").strip()
        cats = [str(c.get("title") or "").replace("Category:", "") for c in (page.get("categories") or [])]

        infos = page.get("imageinfo") or []
        if not infos:
            continue
        ii = infos[0]
        mime = str(ii.get("mime") or "")
        if mime not in ("image/jpeg", "image/png"):
            continue

        w = int(ii.get("width") or 0)
        h = int(ii.get("height") or 0)
        if w < MIN_WIDTH_PX or h < MIN_HEIGHT_PX:
            continue
        aspect = w / max(1, h)
        if aspect < 0.55 or aspect > 3.2:
            continue

        meta = ii.get("extmetadata") or {}
        desc = _strip_html((meta.get("ImageDescription") or {}).get("value") or "")
        ext_cats = _strip_html((meta.get("Categories") or {}).get("value") or "")
        obj_name = _strip_html((meta.get("ObjectName") or {}).get("value") or "")
        lic = _strip_html((meta.get("LicenseShortName") or {}).get("value") or "Wikimedia Commons")[:40]
        date_raw = _strip_html(
            (meta.get("DateTimeOriginal") or meta.get("DateTime") or {}).get("value") or ""
        )
        date_clean = date_raw[:10]
        year = _extract_year(date_raw)

        # Generic denylist check across title, categories, and extmetadata
        haystack = " | ".join([title, " ".join(cats), ext_cats, obj_name, desc[:300]])
        if _DENYLIST_RE.search(haystack):
            continue

        # Skip pre-1990 archival scans generically
        if 1800 <= year < 1990:
            continue

        dl_url = str(ii.get("thumburl") or ii.get("url") or "")
        if not dl_url:
            continue

        dist_m: float | None = None
        coords = page.get("coordinates") or []
        if coords and origin_lat is not None and origin_lon is not None:
            try:
                plat = float(coords[0]["lat"])
                plon = float(coords[0]["lon"])
                dist_m = round(_haversine_m(origin_lat, origin_lon, plat, plon), 1)
            except Exception:
                dist_m = None

        # Compute generic architectural relevance score (zero slot-ID hardcoding)
        score = 0.0
        if method.startswith("geosearch"):
            score += 40.0
            if dist_m is not None:
                score += max(0.0, 30.0 * (1.0 - dist_m / 550.0))
        if _ARCH_BONUS_RE.search(title) or _ARCH_BONUS_RE.search(" ".join(cats)):
            score += 18.0
        if _NON_BLDG_PENALTY_RE.search(title):
            score -= 55.0 if re.search(r"mapillary\s*\(", title, re.I) else 22.0
        if year >= 2015:
            score += 8.0
        elif year >= 2005:
            score += 4.0
        if w >= 1600:
            score += 3.0

        results.append({
            "title": title,
            "url": dl_url,
            "orig_url": str(ii.get("url") or dl_url),
            "width": w,
            "height": h,
            "license": lic,
            "date": date_clean,
            "year": year,
            "distance_m": dist_m,
            "method": method,
            "query": query_label,
            "rank_score": round(score, 2),
        })

    results.sort(key=lambda r: (-float(r["rank_score"]), float(r["distance_m"] or 9999.0)))
    return results


def _geosearch_wikimedia_commons(
    lat: float,
    lon: float,
    *,
    radius_m: int = 350,
    limit: int = 30,
) -> list[dict[str, Any]]:
    params = {
        "action": "query",
        "format": "json",
        "generator": "geosearch",
        "ggscoord": f"{lat:.6f}|{lon:.6f}",
        "ggsradius": str(radius_m),
        "ggsnamespace": "6",  # File:
        "ggslimit": str(limit),
        "prop": "imageinfo|categories|coordinates",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": "1280",
        "cllimit": "20",
    }
    url = f"{COMMONS_API}?{urllib.parse.urlencode(params)}"
    payload = json.loads(_http_get_bytes(url).decode("utf-8"))
    pages = (payload.get("query") or {}).get("pages") or {}
    return _parse_commons_pages(
        pages,
        origin_lat=lat,
        origin_lon=lon,
        method=f"geosearch_{radius_m}m",
        query_label=f"geosearch({lat:.5f},{lon:.5f},r={radius_m}m)",
    )


def _search_wikimedia_commons(
    query: str,
    *,
    origin_lat: float | None = None,
    origin_lon: float | None = None,
    limit: int = 15,
) -> list[dict[str, Any]]:
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": "6",  # File:
        "gsrsearch": f"{query} filetype:bitmap",
        "gsrlimit": str(limit),
        "prop": "imageinfo|categories|coordinates",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": "1280",
        "cllimit": "20",
    }
    url = f"{COMMONS_API}?{urllib.parse.urlencode(params)}"
    payload = json.loads(_http_get_bytes(url).decode("utf-8"))
    pages = (payload.get("query") or {}).get("pages") or {}
    return _parse_commons_pages(
        pages,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        method="text_fallback",
        query_label=query,
    )


def _measure_color_saturation(raw_bytes: bytes) -> tuple[bool, float, int, int]:
    """Return (is_valid_image, mean_hsv_saturation_0_1, img_w, img_h)."""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im.load()
        w, h = im.size
        rgb = im.convert("RGB")
        thumb = rgb.resize((160, 160), Image.Resampling.BILINEAR)
        s_bytes = thumb.convert("HSV").getchannel(1).tobytes()
        mean_sat = (sum(s_bytes) / max(1, len(s_bytes))) / 255.0
        # Also verify RGB channel spread so tinted sepia scans don't fool HSV saturation
        rgb_bytes = thumb.tobytes()
        n_px = len(rgb_bytes) // 3
        spread_sum = 0
        for i in range(0, len(rgb_bytes), 3):
            r, g, b = rgb_bytes[i], rgb_bytes[i + 1], rgb_bytes[i + 2]
            spread_sum += max(r, g, b) - min(r, g, b)
        mean_spread = (spread_sum / max(1, n_px)) / 255.0
        # Require both reasonable HSV saturation and non-monochrome RGB spread
        eff_sat = min(mean_sat, mean_spread * 1.6)
        return True, round(eff_sat, 4), w, h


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
        "Layer 0 visual reference only (Wikimedia Commons GeoSearch / local aerial fallback) — zero trademarks exported to Layer 2/3",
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
        dist_tag = f" | {item['distance_m']:.0f}m" if item.get("distance_m") is not None else ""
        line2 = (
            f"Source: {item.get('method', item.get('source', 'wikimedia_commons'))}{dist_tag} | "
            f"{item.get('width', 0)}x{item.get('height', 0)} | {item.get('license', '')} {item.get('date', '')}"
        )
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
    slots_manifest_path: Path | None = None,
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

    # Remove stale hero_*.jpg files before re-harvesting so count stays exact
    for old_img in ref_board_dir.glob("hero_*.jpg"):
        old_img.unlink(missing_ok=True)

    origin_lat, origin_lon, label, borough = _resolve_slot_origin_and_label(
        slot_id, refs_root, slots_manifest_path=slots_manifest_path
    )

    api_errors: list[str] = []
    candidates: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    def _add_candidates(hits: list[dict[str, Any]]) -> None:
        for h in hits:
            tkey = h["title"].lower()
            if tkey in seen_titles:
                continue
            seen_titles.add(tkey)
            candidates.append(h)

    # 1. Wikimedia Commons GeoSearch FIRST: 350 m radius
    if origin_lat is not None and origin_lon is not None:
        try:
            _add_candidates(_geosearch_wikimedia_commons(origin_lat, origin_lon, radius_m=350, limit=30))
        except Exception as exc:
            api_errors.append(f"geosearch_350m: {exc}")

        # 2. Expand GeoSearch radius to 500 m ONLY if < max_photos valid candidates found
        if len(candidates) < max_photos:
            try:
                _add_candidates(_geosearch_wikimedia_commons(origin_lat, origin_lon, radius_m=500, limit=30))
            except Exception as exc:
                api_errors.append(f"geosearch_500m: {exc}")

    # 3. Secondary fallback: strict landmark-name text search ONLY if still < max_photos
    if len(candidates) < max_photos:
        for q in _build_strict_fallback_queries(label, borough):
            if len(candidates) >= max_photos * 3:
                break
            try:
                _add_candidates(
                    _search_wikimedia_commons(q, origin_lat=origin_lat, origin_lon=origin_lon, limit=15)
                )
            except Exception as exc:
                api_errors.append(f"search {q}: {exc}")

    # Download and evaluate color saturation so modern color architectural photos win over B&W scans
    color_picked: list[tuple[dict[str, Any], bytes]] = []
    bw_backup: list[tuple[dict[str, Any], bytes]] = []
    prefix_counts: dict[str, int] = {}

    def _title_prefix(t: str) -> str:
        norm = re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()
        return norm[:22]

    def _try_evaluate(pool: list[dict[str, Any]], *, allow_dup_prefix: bool = False) -> None:
        for h in pool:
            if len(color_picked) >= max_photos:
                break
            pref = _title_prefix(h["title"])
            max_same_prefix = 1 if pref.startswith("mapillary") else 2
            if not allow_dup_prefix and prefix_counts.get(pref, 0) >= max_same_prefix:
                continue
            try:
                raw = _http_get_bytes(h["url"], retries=2, timeout=18.0)
                ok, sat, _iw, _ih = _measure_color_saturation(raw)
                if not ok:
                    continue
                enriched = {
                    **h,
                    "source": "wikimedia_commons",
                    "color_saturation": sat,
                }
                if sat >= MIN_COLOR_SATURATION:
                    color_picked.append((enriched, raw))
                    prefix_counts[pref] = prefix_counts.get(pref, 0) + 1
                else:
                    bw_backup.append((enriched, raw))
                time.sleep(0.20)  # Polite pacing for Commons API
            except Exception as exc:
                api_errors.append(f"download {h['title']}: {exc}")

    _try_evaluate(candidates)

    # If color filtering left us with < max_photos and we haven't tried 500 m GeoSearch or strict text yet, do so now
    if len(color_picked) < max_photos and origin_lat is not None and origin_lon is not None:
        extra_hits: list[dict[str, Any]] = []
        try:
            for h in _geosearch_wikimedia_commons(origin_lat, origin_lon, radius_m=500, limit=30):
                tkey = h["title"].lower()
                if tkey not in seen_titles:
                    seen_titles.add(tkey)
                    extra_hits.append(h)
        except Exception as exc:
            api_errors.append(f"geosearch_500m_expand: {exc}")
        if extra_hits:
            _try_evaluate(extra_hits)

    if len(color_picked) < max_photos:
        fallback_hits: list[dict[str, Any]] = []
        for q in _build_strict_fallback_queries(label, borough):
            try:
                for h in _search_wikimedia_commons(q, origin_lat=origin_lat, origin_lon=origin_lon, limit=15):
                    tkey = h["title"].lower()
                    if tkey not in seen_titles:
                        seen_titles.add(tkey)
                        fallback_hits.append(h)
            except Exception as exc:
                api_errors.append(f"fallback {q}: {exc}")
        if fallback_hits:
            _try_evaluate(fallback_hits)

    chosen_pairs = color_picked[:max_photos]
    # Only fall back to low-saturation modern photos if fewer than 2 color photos exist
    if len(chosen_pairs) < 2 and bw_backup:
        bw_backup.sort(key=lambda pair: -float(pair[0].get("color_saturation", 0.0)))
        for pair in bw_backup:
            if len(chosen_pairs) >= 2:
                break
            chosen_pairs.append(pair)

    picked: list[dict[str, Any]] = []
    for idx, (meta_rec, raw_bytes) in enumerate(chosen_pairs, start=1):
        out_img = ref_board_dir / f"hero_{idx:02d}.jpg"
        out_img.write_bytes(raw_bytes)
        picked.append({**meta_rec, "local_file": str(out_img)})

    # Graceful offline fallback: copy local NYS ortho aerial overview if Commons had < 2 valid photos
    if len(picked) < 2:
        aerial_dir = refs_root / slot_id / "aerial"
        site_aerial = refs_root / slot_id / "site_gis" / "aerial_topdown.png"
        cands: list[Path] = []
        if aerial_dir.is_dir():
            cands.extend(sorted(aerial_dir.glob("*.jpg")))
        if not cands and site_aerial.is_file():
            cands.append(site_aerial)
        for cand in cands[: max(0, 2 - len(picked))]:
            out_img = ref_board_dir / f"hero_{len(picked) + 1:02d}.jpg"
            with Image.open(cand) as im:
                im = im.convert("RGB")
                w, h = im.size
                im.save(out_img, format="JPEG", quality=90)
            picked.append({
                "title": f"Local Aerial Fallback ({cand.name})",
                "source": "local_aerial_fallback",
                "method": "local_aerial_fallback",
                "local_file": str(out_img),
                "width": w,
                "height": h,
                "license": "NYS ITS Ortho",
                "date": "2024",
            })

    _stitch_hero_board(slot_id, picked, board_p)
    result = {
        "slot_id": slot_id,
        "origin_wgs84": {"lat": origin_lat, "lon": origin_lon} if origin_lat is not None else None,
        "hero_count": len(picked),
        "wikimedia_count": sum(1 for h in picked if h.get("source") == "wikimedia_commons"),
        "geosearch_count": sum(1 for h in picked if str(h.get("method", "")).startswith("geosearch")),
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
    slots_manifest_path: Path | None = None,
    skip_hero: bool = False,
    skip_street: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    ref_board_dir = builds_root / slot_id / "ref_board"
    ref_board_dir.mkdir(parents=True, exist_ok=True)

    hero_res: dict[str, Any] = {"skipped": True}
    if not skip_hero:
        hero_res = harvest_hero_refs(
            slot_id,
            ref_board_dir,
            refs_root,
            slots_manifest_path=slots_manifest_path,
            max_photos=4,
            force=force,
        )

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
    parser = argparse.ArgumentParser(description="Automated GeoSearch Hero + Street Visual Reference Harvester")
    parser.add_argument("--slot", default="", help="Single slot_id (e.g. bx_rpt)")
    parser.add_argument("--slots", default="", help="Comma-separated list of slot_ids")
    parser.add_argument("--all-wave1", action="store_true", help="Harvest all 18 Wave 1 slots")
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
    elif args.slots.strip():
        target_ids = [s.strip() for s in args.slots.split(",") if s.strip()]
    elif args.slot:
        target_ids = [args.slot]
    else:
        raise SystemExit("Pass --slot <slot_id>, --slots <a,b,c>, or --all-wave1")

    for sid in target_ids:
        res = harvest_slot_refs(
            sid,
            refs_root=args.refs_root,
            builds_root=args.builds_root,
            slots_manifest_path=args.slots_manifest,
            skip_hero=args.skip_hero,
            skip_street=args.skip_street,
            force=args.force,
        )
        hc = res["hero"].get("hero_count", 0)
        wc = res["hero"].get("wikimedia_count", 0)
        gc = res["hero"].get("geosearch_count", 0)
        sc = res["street"].get("selected_count", 0)
        print(f"  [REFS] {sid:18s} -> hero={hc} (commons={wc}, geosearch={gc}), street={sc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
