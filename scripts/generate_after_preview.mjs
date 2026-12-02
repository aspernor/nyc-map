#!/usr/bin/env node
/**
 * Generates:
 *   1. config/slots_manifest.json (17 Wave 1 Launch Slots + 15 Wave 2 Reserved Slots)
 *   2. preview/after/city-*.json (Non-uniform borough compression, cut Upstate/Rockaways/City Island,
 *      compact NJ Palisades strip & SI North Shore, North Bronx coastal parkway cap, slot cutouts)
 */
import fs from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const BEFORE_DIR = path.join(ROOT, 'preview', 'before');
const AFTER_DIR = path.join(ROOT, 'preview', 'after');

const LAT0 = 40.755;
const LON0 = -73.975;
const KX = Math.cos((LAT0 * Math.PI) / 180) * 111320;
const KY = 110574;
const BASE_SCALE = 0.25; // 1:4 baseline for Manhattan & South/West Bronx

function llToBaseGame(lat, lon) {
  return [(lon - LON0) * KX * BASE_SCALE, (lat - LAT0) * KY * BASE_SCALE];
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function smoothstep(e0, e1, x) {
  const t = clamp((x - e0) / (e1 - e0), 0, 1);
  return t * t * (3 - 2 * t);
}

// Smooth non-uniform borough compression transform mapping original uniform 1:4 game (x, y)
// to compressed v2 game (x, y):
//   - Manhattan & South/West Bronx: 1:4 (ratio 1.00)
//   - Brooklyn: ~1:6 (ratio 4/6 = 0.667 around Downtown BK anchor)
//   - Queens: ~1:7.5 (ratio 4/7.5 = 0.533 around LIC/Queensbridge anchor)
//   - NJ: narrow Palisades + waterfront strip (pull western inland edge ~55% tighter toward Hudson)
//   - Staten Island: compact North Shore civilian/ferry town anchored near St. George
//   - North Bronx: capped cleanly at y <= 3420 with coastal parkway loop
function warpPoint(x, y) {
  // 1. Staten Island (southwest island)
  if (x < -1650 && y < -2650) {
    const ax = -1950;
    const ay = -2680;
    const dx = x - (-2080);
    const dy = y - (-3080);
    return [ax + dx * 0.52, ay + dy * 0.52];
  }

  // 2. Coney Island / Brighton Beach island (pulled north onto compressed Brooklyn shore)
  if (y < -3750 && x >= -1100 && x <= 1250) {
    const bx = 50;
    const by = -2980;
    return [bx + (x - 50) * 0.68, by + (y - (-4100)) * 0.62];
  }

  // 3. New Jersey west of Hudson River (approximated by river centerline x_hudson(y))
  const xHudson = -880 + (y + 1300) * 0.34;
  if (x < xHudson - 180 && y > -2000) {
    const riverEdge = xHudson - 160;
    const inland = riverEdge - x; // positive going west into NJ
    // Keep narrow waterfront + Palisades ridge (compress inland depth to 45% max ~380m)
    const compressedInland = Math.min(420, inland * 0.44);
    return [riverEdge - compressedInland, y];
  }

  // 4. Brooklyn & Queens (east of East River / south of Harlem River)
  // East River line roughly runs from (-450, -1450) -> (480, 300) -> (900, 1150)
  const xEastRiver = y < -1300 ? -460 : (-460 + (y + 1300) * 0.52);
  if (y < 1150 && x > xEastRiver + 40) {
    // Blend smoothly between Queens (y > -1050) and Brooklyn (y <= -1050)
    const wBK = smoothstep(-750, -1350, y); // 1 in Brooklyn, 0 in Queens
    const wEast = smoothstep(xEastRiver + 40, xEastRiver + 260, x);

    // Brooklyn 1:6 compression (factor 0.6667 relative to 1:4) anchored at Downtown BK (-220, -1650)
    const bkX = -220 + (x - (-220)) * 0.6667;
    const bkY = -1650 + (y - (-1650)) * 0.6667;

    // Queens 1:7.5 compression (factor 0.5333 relative to 1:4) anchored at LIC/Queensbridge (580, -240)
    const qnX = 580 + (x - 580) * 0.5333;
    const qnY = -240 + (y - (-240)) * 0.64;

    const targetX = wBK * bkX + (1 - wBK) * qnX;
    const targetY = wBK * bkY + (1 - wBK) * qnY;
    return [
      x + (targetX - x) * wEast,
      y + (targetY - y) * wEast,
    ];
  }

  // 5. North Bronx smooth cap (Van Cortlandt / Pelham Bay coastal parkway boundary)
  if (y > 3200) {
    const excess = y - 3200;
    const cappedY = 3200 + Math.min(230, excess * 0.52);
    return [x, cappedY];
  }

  // Manhattan & South/West Bronx remain 1:4
  return [x, y];
}

function isCutRegionPoint(x, y) {
  // Upstate (north of Bronx)
  if (y > 3640) return true;
  // City Island (east of Bronx)
  if (x > 2920 && y > 900 && y < 2500) return true;
  // Rockaways & Jamaica Bay outer spits (southeast)
  if (y < -3420 && x > 1180) return true;
  if (y < -4370 && x > 540) return true;
  return false;
}

function pairs(flat) {
  const out = [];
  for (let i = 0; i + 1 < flat.length; i += 2) out.push([flat[i], flat[i + 1]]);
  return out;
}

function flatten(pts) {
  const out = [];
  for (const [x, y] of pts) out.push(Math.round(x * 10) / 10, Math.round(y * 10) / 10);
  return out;
}

function centroid(pts) {
  let sx = 0;
  let sy = 0;
  for (const [x, y] of pts) {
    sx += x;
    sy += y;
  }
  return [sx / pts.length, sy / pts.length];
}

// Terrain height sampler matching preview/city-terrain.json
function makeTerrainSampler(terrRec) {
  const { x0, y0, step, nx, ny, h } = terrRec;
  return (x, y) => {
    const fi = (x - x0) / step;
    const fj = (y - y0) / step;
    if (fi < 0 || fj < 0 || fi > nx - 1.001 || fj > ny - 1.001) return 4.0;
    const i = Math.floor(fi);
    const j = Math.floor(fj);
    const fx = fi - i;
    const fy = fj - j;
    const v =
      h[j * nx + i] * (1 - fx) * (1 - fy) +
      h[j * nx + i + 1] * fx * (1 - fy) +
      h[(j + 1) * nx + i] * (1 - fx) * fy +
      h[(j + 1) * nx + i + 1] * fx * fy;
    // Regional elevation in meters (city-terrain stores tenths of meters x0.5)
    return Math.max(1.2, Math.round(v * 0.05 * 10) / 10);
  };
}

// Build rotated rectangular slot footprint aligned with borough street grid
function makeSlotPolygon(cx, cy, halfW, halfH, angleDeg) {
  const rad = (angleDeg * Math.PI) / 180;
  const ca = Math.cos(rad);
  const sa = Math.sin(rad);
  const corners = [
    [-halfW, -halfH],
    [halfW, -halfH],
    [halfW, halfH],
    [-halfW, halfH],
  ];
  return corners.map(([lx, ly]) => [
    Math.round((cx + lx * ca - ly * sa) * 10) / 10,
    Math.round((cy + lx * sa + ly * ca) * 10) / 10,
  ]);
}

function makeCurbEntries(poly, padZ) {
  // Midpoints of two primary street-facing edges slightly outside the parcel curb line
  const entries = [];
  for (const idx of [0, 2]) {
    const a = poly[idx];
    const b = poly[(idx + 1) % poly.length];
    const mx = (a[0] + b[0]) * 0.5;
    const my = (a[1] + b[1]) * 0.5;
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    const len = Math.hypot(dx, dy) || 1;
    // Outward normal for CCW polygon
    const nx = dy / len;
    const ny = -dx / len;
    entries.push([
      Math.round((mx + nx * 3.0) * 10) / 10,
      Math.round((my + ny * 3.0) * 10) / 10,
      padZ,
    ]);
  }
  return entries;
}

// Authoritative real-GPS NYC housing slots (zero NJ turf slots; server-agnostic clean-IP labels)
// Canonical MLO archetype IDs: highrise_tower, nycha_6story, cruciform_slab, brownstone_walkup, canarsie_detached
const SLOT_DEFS = [
  // === WAVE 1 LAUNCH SLOTS (18) ===
  // Bronx (6)
  { slot_id: 'bx_rpt', borough: 'bronx', wave: 1, archetype: 'highrise_tower', lat: 40.8548, lon: -73.9165, hw: 58, hh: 46, deg: 24, radius: 180 },
  { slot_id: 'bx_highbridge', borough: 'bronx', wave: 1, archetype: 'nycha_6story', lat: 40.83730, lon: -73.92980, hw: 56, hh: 46, deg: 24, radius: 180 },
  { slot_id: 'bx_sevside_187', borough: 'bronx', wave: 1, archetype: 'brownstone_walkup', lat: 40.8568, lon: -73.8892, hw: 62, hh: 48, deg: 24, radius: 180 },
  { slot_id: 'bx_courtlandt', borough: 'bronx', wave: 1, archetype: 'cruciform_slab', lat: 40.82080, lon: -73.91900, hw: 60, hh: 50, deg: 24, radius: 180 },
  { slot_id: 'bx_mott_haven', borough: 'bronx', wave: 1, archetype: 'cruciform_slab', lat: 40.81180, lon: -73.92250, hw: 64, hh: 52, deg: 24, radius: 180 },
  { slot_id: 'bx_monterey', borough: 'bronx', wave: 1, archetype: 'nycha_6story', lat: 40.84680, lon: -73.89350, hw: 58, hh: 46, deg: 24, radius: 180 },

  // Manhattan (5)
  { slot_id: 'mn_sugar_hill', borough: 'manhattan', wave: 1, archetype: 'brownstone_walkup', lat: 40.8268, lon: -73.9438, hw: 64, hh: 48, deg: 29, radius: 180 },
  { slot_id: 'mn_polo_grounds', borough: 'manhattan', wave: 1, archetype: 'highrise_tower', lat: 40.83170, lon: -73.93720, hw: 58, hh: 48, deg: 29, radius: 180 },
  { slot_id: 'mn_grant', borough: 'manhattan', wave: 1, archetype: 'cruciform_slab', lat: 40.8128, lon: -73.9562, hw: 62, hh: 50, deg: 29, radius: 180 },
  { slot_id: 'mn_wagner', borough: 'manhattan', wave: 1, archetype: 'cruciform_slab', lat: 40.80026, lon: -73.93230, hw: 80, hh: 87.5, deg: 29, radius: 180 },
  { slot_id: 'mn_taft', borough: 'manhattan', wave: 1, archetype: 'cruciform_slab', lat: 40.79850, lon: -73.94620, hw: 80, hh: 87.5, deg: 29, radius: 180 },

  // Brooklyn (5)
  { slot_id: 'bk_brownsville', borough: 'brooklyn', wave: 1, archetype: 'cruciform_slab', lat: 40.66527, lon: -73.90606, hw: 90, hh: 82.5, deg: 2, radius: 180 },
  { slot_id: 'bk_canarsie', borough: 'brooklyn', wave: 1, archetype: 'canarsie_detached', lat: 40.6442, lon: -73.9012, hw: 62, hh: 50, deg: 2, radius: 180 },
  { slot_id: 'bk_flatbush', borough: 'brooklyn', wave: 1, archetype: 'brownstone_walkup', lat: 40.6498, lon: -73.9562, hw: 62, hh: 48, deg: 2, radius: 180 },
  { slot_id: 'bk_bedstuy_marcy', borough: 'brooklyn', wave: 1, archetype: 'nycha_6story', lat: 40.69720, lon: -73.95160, hw: 64, hh: 50, deg: 2, radius: 180 },
  { slot_id: 'bk_east_ny_pink', borough: 'brooklyn', wave: 1, archetype: 'cruciform_slab', lat: 40.66830, lon: -73.86700, hw: 62, hh: 50, deg: 2, radius: 180 },

  // Queens (2) — South Jamaica pulled inward onto compact ~1:7.5 Queens eastern edge
  { slot_id: 'qn_queensbridge', borough: 'queens', wave: 1, archetype: 'nycha_6story', lat: 40.7554, lon: -73.9462, hw: 66, hh: 50, deg: 12, radius: 180 },
  { slot_id: 'qn_south_jamaica', borough: 'queens', wave: 1, archetype: 'nycha_6story', lat: 40.7420, lon: -73.8960, hw: 60, hh: 48, deg: 12, radius: 180 },

  // === WAVE 2 RESERVED SLOTS (16) ===
  { slot_id: 'bx_gun_hill', borough: 'bronx', wave: 2, archetype: 'nycha_6story', lat: 40.8705, lon: -73.8685, hw: 56, hh: 46, deg: 24, radius: 180 },
  { slot_id: 'bx_edenwald', borough: 'bronx', wave: 2, archetype: 'cruciform_slab', lat: 40.8625, lon: -73.8545, hw: 60, hh: 48, deg: 24, radius: 180 },
  { slot_id: 'bx_forest', borough: 'bronx', wave: 2, archetype: 'cruciform_slab', lat: 40.8286, lon: -73.9065, hw: 58, hh: 46, deg: 24, radius: 180 },
  { slot_id: 'bx_st_marys', borough: 'bronx', wave: 2, archetype: 'cruciform_slab', lat: 40.8135, lon: -73.9112, hw: 58, hh: 46, deg: 24, radius: 180 },
  { slot_id: 'mn_st_nicholas', borough: 'manhattan', wave: 2, archetype: 'cruciform_slab', lat: 40.8124, lon: -73.9482, hw: 58, hh: 46, deg: 29, radius: 180 },
  { slot_id: 'mn_jefferson', borough: 'manhattan', wave: 2, archetype: 'cruciform_slab', lat: 40.7948, lon: -73.9362, hw: 58, hh: 46, deg: 29, radius: 180 },
  { slot_id: 'mn_smith', borough: 'manhattan', wave: 2, archetype: 'cruciform_slab', lat: 40.71100, lon: -73.99900, hw: 77.5, hh: 67.5, deg: 29, radius: 180 },
  { slot_id: 'mn_baruch', borough: 'manhattan', wave: 2, archetype: 'cruciform_slab', lat: 40.71750, lon: -73.97720, hw: 80, hh: 72.5, deg: 29, radius: 180 },
  { slot_id: 'bk_howard', borough: 'brooklyn', wave: 2, archetype: 'cruciform_slab', lat: 40.6725, lon: -73.9082, hw: 56, hh: 46, deg: 2, radius: 180 },
  { slot_id: 'bk_breukelen', borough: 'brooklyn', wave: 2, archetype: 'nycha_6story', lat: 40.6462, lon: -73.8925, hw: 58, hh: 46, deg: 2, radius: 180 },
  { slot_id: 'bk_red_hook', borough: 'brooklyn', wave: 2, archetype: 'nycha_6story', lat: 40.6742, lon: -74.0068, hw: 58, hh: 46, deg: 2, radius: 180 },
  { slot_id: 'bk_coney_island_surfside', borough: 'brooklyn', wave: 2, archetype: 'highrise_tower', lat: 40.6068, lon: -73.9850, hw: 60, hh: 46, deg: 0, radius: 180 },
  { slot_id: 'qn_ravenswood', borough: 'queens', wave: 2, archetype: 'nycha_6story', lat: 40.7618, lon: -73.9362, hw: 58, hh: 46, deg: 12, radius: 180 },
  { slot_id: 'qn_astoria', borough: 'queens', wave: 2, archetype: 'nycha_6story', lat: 40.7712, lon: -73.9308, hw: 58, hh: 46, deg: 12, radius: 180 },
  { slot_id: 'si_park_hill', borough: 'staten_island', wave: 2, archetype: 'nycha_6story', lat: 40.6185, lon: -74.0842, hw: 54, hh: 44, deg: 8, radius: 180 },
  { slot_id: 'si_stapleton', borough: 'staten_island', wave: 2, archetype: 'nycha_6story', lat: 40.6295, lon: -74.0752, hw: 54, hh: 44, deg: 8, radius: 180 },
];

function main() {
  fs.mkdirSync(AFTER_DIR, { recursive: true });
  const beforeBase = JSON.parse(fs.readFileSync(path.join(BEFORE_DIR, 'city-base.json'), 'utf8'));
  const beforeBlds = JSON.parse(fs.readFileSync(path.join(BEFORE_DIR, 'city-buildings.json'), 'utf8'));
  const beforeStreets = JSON.parse(fs.readFileSync(path.join(BEFORE_DIR, 'city-streets.json'), 'utf8'));
  const beforeLayers = JSON.parse(fs.readFileSync(path.join(BEFORE_DIR, 'city-layers.json'), 'utf8'));
  const beforeTerrain = JSON.parse(fs.readFileSync(path.join(BEFORE_DIR, 'city-terrain.json'), 'utf8'));
  const sampleZ = makeTerrainSampler(beforeTerrain[0]);

  // 1. Build & validate config/slots_manifest.json
  const slots = SLOT_DEFS.map((d) => {
    const [bx, by] = llToBaseGame(d.lat, d.lon);
    const [wx, wy] = warpPoint(bx, by);
    const padZ = sampleZ(bx, by);
    const poly = makeSlotPolygon(wx, wy, d.hw, d.hh, d.deg);
    const entries = makeCurbEntries(poly, padZ);
    return {
      slot_id: d.slot_id,
      borough: d.borough,
      wave: d.wave,
      archetype: d.archetype,
      footprint_polygon_world: poly,
      pad_z: padZ,
      curb_entry_points: entries,
      streaming_radius_m: d.radius,
    };
  });

  // Verify GPS-relative spatial invariants requested by user
  const byId = Object.fromEntries(slots.map((s) => [s.slot_id, centroid(s.footprint_polygon_world)]));
  const centralPark = [191.2, 769.8];
  const checks = [
    ['RPT east of Sugar Hill (east bank of Harlem River)', byId.bx_rpt[0] > byId.mn_sugar_hill[0]],
    ['Highbridge east of Polo Grounds (east bank of Harlem River)', byId.bx_highbridge[0] > byId.mn_polo_grounds[0]],
    ['Sev Side / 187th north of Highbridge', byId.bx_sevside_187[1] > byId.bx_highbridge[1]],
    ['Grant north of Central Park & West of Wagner/Taft', byId.mn_grant[1] > centralPark[1] && byId.mn_grant[0] < byId.mn_taft[0] && byId.mn_taft[0] < byId.mn_wagner[0]],
    ['Wagner & Taft north of Central Park (East Harlem)', byId.mn_wagner[1] > centralPark[1] && byId.mn_taft[1] > centralPark[1]],
    ['Zero turf slots in New Jersey', slots.every((s) => s.borough !== 'new_jersey' && s.borough !== 'nj')],
  ];
  for (const [desc, ok] of checks) {
    if (!ok) throw new Error(`GPS placement check FAILED: ${desc}`);
    console.log(`  [OK] ${desc}`);
  }

  fs.writeFileSync(path.join(ROOT, 'config', 'slots_manifest.json'), JSON.stringify(slots, null, 2) + '\n', 'utf8');
  console.log(`Wrote config/slots_manifest.json (${slots.length} slots: ${slots.filter((s) => s.wave === 1).length} Wave 1, ${slots.filter((s) => s.wave === 2).length} Wave 2)`);

  // 2. Transform city-base.json for After preview
  const CUT_BRIDGE_NAMES = new Set(['City Island Bridge', 'Marine Parkway Bridge']);
  const CUT_PLACE_NAMES = new Set(['City Island', 'Rockaway Park', 'Far Rockaway', 'Meadowlands', 'Upstate']);
  const afterBase = [];
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  const trackBounds = (x, y) => {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  };

  for (const r of beforeBase) {
    if (r.k === 'meta') {
      continue; // recomputed at the end with updated bounds & counts
    }
    if (r.k === 'proj') {
      continue; // replaced with official 32 Launch + Wave 2 slots
    }
    if (r.k === 'site' || r.k === 'lot') {
      continue; // NJ stadium lot cut to narrow Palisades ridge + waterfront strip
    }
    if (r.k === 'lm' && (r.n === 'Meadows Stadium' || r.n === 'Meadows Arena')) {
      continue;
    }
    if (r.k === 'bridge' && CUT_BRIDGE_NAMES.has(r.n)) {
      continue;
    }
    if (r.k === 'place' && CUT_PLACE_NAMES.has(r.n)) {
      continue;
    }
    if (r.k === 'poi') {
      if (isCutRegionPoint(r.x, r.y) || r.t === 'country' || /Rockaway|City Island|Bear Mountain|Meadowlands/i.test(r.n || '')) {
        continue;
      }
      const [wx, wy] = warpPoint(r.x, r.y);
      afterBase.push({ ...r, x: Math.round(wx * 10) / 10, y: Math.round(wy * 10) / 10 });
      continue;
    }
    if (r.k === 'place') {
      if (isCutRegionPoint(r.x, r.y)) continue;
      const [wx, wy] = warpPoint(r.x, r.y);
      afterBase.push({ ...r, x: Math.round(wx * 10) / 10, y: Math.round(wy * 10) / 10 });
      continue;
    }
    if (r.o && Array.isArray(r.o)) {
      const pts = pairs(r.o);
      if (pts.length < 3) continue;
      const [cx, cy] = centroid(pts);
      if (isCutRegionPoint(cx, cy)) continue;
      const wpts = pts.map(([x, y]) => {
        const p = warpPoint(x, y);
        if (r.k === 'land') trackBounds(p[0], p[1]);
        return p;
      });
      const rec = { ...r, o: flatten(wpts) };
      if (r.taxi && Array.isArray(r.taxi)) {
        rec.taxi = flatten(pairs(r.taxi).map(([x, y]) => warpPoint(x, y)));
      }
      if (r.c && Array.isArray(r.c) && r.c.length === 2) {
        const wc = warpPoint(r.c[0], r.c[1]);
        rec.c = [Math.round(wc[0] * 10) / 10, Math.round(wc[1] * 10) / 10];
      }
      afterBase.push(rec);
      continue;
    }
    if (r.c && Array.isArray(r.c)) {
      const pts = pairs(r.c);
      if (pts.length < 2) continue;
      const [cx, cy] = centroid(pts);
      if (isCutRegionPoint(cx, cy)) continue;
      const wpts = pts.map(([x, y]) => warpPoint(x, y));
      afterBase.push({ ...r, c: flatten(wpts) });
      continue;
    }
    afterBase.push(r);
  }

  // Add North Bronx Coastal Parkway Loop Cap (Van Cortlandt -> Pelham Bay coastal loop, open water north)
  const northBronxLoop = [
    [1040, 3260],
    [1180, 3380],
    [1460, 3425],
    [1820, 3430],
    [2190, 3415],
    [2520, 3330],
    [2710, 3140],
    [2755, 2860],
    [2680, 2560],
  ];
  afterBase.push({
    k: 'xway',
    n: 'North Bronx Coastal Parkway Loop',
    parkway_cap: true,
    c: flatten(northBronxLoop),
  });

  // Add South Jamaica neighborhood label inside compressed Queens crescent
  const sjC = byId.qn_south_jamaica;
  afterBase.push({ k: 'place', n: 'South Jamaica', x: Math.round(sjC[0] * 10) / 10, y: Math.round(sjC[1] * 10) / 10 });

  // Embed all 32 slots as visible proj footprints in the 3D After preview
  for (const s of slots) {
    const [cx, cy] = centroid(s.footprint_polygon_world);
    afterBase.push({
      k: 'proj',
      n: `${s.slot_id} (Wave ${s.wave})`,
      slot_id: s.slot_id,
      wave: s.wave,
      boro: s.borough,
      o: flatten(s.footprint_polygon_world),
      x: Math.round(cx * 10) / 10,
      y: Math.round(cy * 10) / 10,
      b: s.wave === 1 ? 6 : 4,
      hood: s.archetype,
    });
  }

  // 3. Transform city-buildings.json (drop cut regions, warp coordinates)
  const afterBlds = [];
  for (const b of beforeBlds) {
    const pts = pairs(b.slice(2));
    if (pts.length < 3) continue;
    const [cx, cy] = centroid(pts);
    if (isCutRegionPoint(cx, cy)) continue;
    // Also trim NJ stadium-site & deep inland buildings beyond compressed strip
    const xHudson = -880 + (cy + 1300) * 0.34;
    if (cx < xHudson - 780 && cy > -2000) continue;
    const [wcx, wcy] = warpPoint(cx, cy);
    // Preserve 1:1 building footprint dimensions! Translate each building rigidly to warped block centroid
    const dx = wcx - cx;
    const dy = wcy - cy;
    const moved = pts.map(([x, y]) => [x + dx, y + dy]);
    afterBlds.push([b[0], b[1], ...flatten(moved)]);
  }

  // 4. Transform city-streets.json (drop cut regions, warp centerlines)
  const afterStreets = [];
  for (const s of beforeStreets) {
    const pts = pairs(s.slice(1));
    if (pts.length < 2) continue;
    const [cx, cy] = centroid(pts);
    if (isCutRegionPoint(cx, cy)) continue;
    const xHudson = -880 + (cy + 1300) * 0.34;
    if (cx < xHudson - 780 && cy > -2000) continue;
    const wpts = pts.map(([x, y]) => warpPoint(x, y));
    afterStreets.push([s[0], ...flatten(wpts)]);
  }

  // 4b. Hard-snap all non-rail road bridge endpoints to real compressed road/expressway nodes (zero gaps)
  const roadNodes = [];
  for (const s of afterStreets) {
    for (let i = 1; i + 1 < s.length; i += 2) {
      roadNodes.push([s[i], s[i + 1]]);
    }
  }
  for (const r of afterBase) {
    if (r.k === 'xway' && Array.isArray(r.c)) {
      for (let i = 0; i + 1 < r.c.length; i += 2) {
        roadNodes.push([r.c[i], r.c[i + 1]]);
      }
    }
  }
  const snapBridgeEnd = (pt, oppositePt, maxDist = 300) => {
    const midX = (pt[0] + oppositePt[0]) * 0.5;
    const midY = (pt[1] + oppositePt[1]) * 0.5;
    const dirX = pt[0] - midX;
    const dirY = pt[1] - midY;
    let best = null;
    let bestD = Infinity;
    for (const n of roadNodes) {
      // Strictly stay on the same side of the bridge span midpoint so neither end jumps across the river
      const sideDot = (n[0] - midX) * dirX + (n[1] - midY) * dirY;
      if (sideDot <= 0) continue;
      const d = Math.hypot(n[0] - pt[0], n[1] - pt[1]);
      if (d < bestD) {
        bestD = d;
        best = n;
      }
    }
    return best && bestD <= maxDist ? { pt: best, delta: Math.round(bestD * 10) / 10 } : { pt, delta: 0 };
  };

  const snappedBridgeByName = new Map();
  for (const r of afterBase) {
    if (r.k !== 'bridge' || r.r) continue;
    const pts = pairs(r.c || []);
    if (pts.length < 2) continue;
    const s0 = snapBridgeEnd(pts[0], pts[pts.length - 1]);
    const s1 = snapBridgeEnd(pts[pts.length - 1], pts[0]);
    const d0x = s0.pt[0] - pts[0][0];
    const d0y = s0.pt[1] - pts[0][1];
    const d1x = s1.pt[0] - pts[pts.length - 1][0];
    const d1y = s1.pt[1] - pts[pts.length - 1][1];
    const denom = Math.max(1, pts.length - 1);
    const aligned = pts.map(([px, py], idx) => {
      if (idx === 0) return s0.pt;
      if (idx === pts.length - 1) return s1.pt;
      const t = idx / denom;
      return [px + d0x * (1 - t) + d1x * t, py + d0y * (1 - t) + d1y * t];
    });
    r.c = flatten(aligned);
    r.snapped_to_road_nodes = true;
    r.endpoint_snap_m = [s0.delta, s1.delta];
    snappedBridgeByName.set(r.n, r);
  }
  console.log(`Snapped ${snappedBridgeByName.size} road bridges cleanly to compressed road nodes`);

  // Sync snapped bridge endpoints into pipeline/work/designed_v6.json
  const d6Path = path.join(ROOT, 'pipeline', 'work', 'designed_v6.json');
  if (fs.existsSync(d6Path)) {
    const d6 = JSON.parse(fs.readFileSync(d6Path, 'utf8'));
    if (Array.isArray(d6.bridges)) {
      d6.bridges = d6.bridges.map((b) => {
        const hit = snappedBridgeByName.get(b.n);
        return hit ? { ...b, c: hit.c, snapped_to_road_nodes: true } : b;
      });
    }
    const riverNames = [
      'Brooklyn Bridge',
      'Manhattan Bridge',
      'Williamsburg Bridge',
      'Queensboro Bridge',
      'Roosevelt Island Bridge',
      'Robert F. Kennedy Bridge',
      'Third Avenue Bridge',
      'Madison Avenue Bridge',
    ];
    d6.snapped_river_bridges = riverNames
      .map((n) => snappedBridgeByName.get(n))
      .filter(Boolean)
      .map((b) => ({ n: b.n, c: b.c, H: b.H, snapped_to_road_nodes: true }));
    fs.writeFileSync(d6Path, JSON.stringify(d6, null, 2) + '\n', 'utf8');
  }

  // 5. Transform city-layers.json
  const afterLayers = [];
  for (const r of beforeLayers) {
    if (r.k === 'store' && Array.isArray(r.c)) {
      const out = [];
      for (let i = 0; i + 1 < r.c.length; i += 2) {
        if (isCutRegionPoint(r.c[i], r.c[i + 1])) continue;
        const [wx, wy] = warpPoint(r.c[i], r.c[i + 1]);
        out.push(Math.round(wx * 10) / 10, Math.round(wy * 10) / 10);
      }
      if (out.length >= 2) afterLayers.push({ ...r, c: out });
    } else if (r.k === 'block' && Array.isArray(r.o)) {
      const pts = pairs(r.o);
      const [cx, cy] = centroid(pts);
      if (isCutRegionPoint(cx, cy)) continue;
      afterLayers.push({ ...r, o: flatten(pts.map(([x, y]) => warpPoint(x, y))) });
    } else {
      afterLayers.push(r);
    }
  }

  // 6. Recompute meta record
  const oldMeta = beforeBase.find((r) => r.k === 'meta') || {};
  afterBase.unshift({
    ...oldMeta,
    version: 8,
    compression: {
      manhattan_bronx: '1:4',
      brooklyn: '1:6',
      queens: '1:7.5',
      cut_regions: ['upstate', 'rockaways', 'city_island'],
      nj_mode: 'narrow_palisades_waterfront_strip',
      staten_island_mode: 'compact_north_shore',
      north_bronx_cap: 'van_cortlandt_pelham_coastal_parkway_loop',
    },
    slots: {
      launch_wave_1: slots.filter((s) => s.wave === 1).length,
      reserved_wave_2: slots.filter((s) => s.wave === 2).length,
    },
    buildings: afterBlds.length,
    bounds: [
      Math.round(minX),
      Math.round(minY),
      Math.round(maxX),
      Math.round(maxY),
    ],
  });

  // 7. Write preview/after/city-*.json (Upstate city-country.json is empty [])
  fs.writeFileSync(path.join(AFTER_DIR, 'city-base.json'), JSON.stringify(afterBase), 'utf8');
  fs.writeFileSync(path.join(AFTER_DIR, 'city-buildings.json'), JSON.stringify(afterBlds), 'utf8');
  fs.writeFileSync(path.join(AFTER_DIR, 'city-streets.json'), JSON.stringify(afterStreets), 'utf8');
  fs.writeFileSync(path.join(AFTER_DIR, 'city-layers.json'), JSON.stringify(afterLayers), 'utf8');
  fs.writeFileSync(path.join(AFTER_DIR, 'city-country.json'), '[]', 'utf8');
  fs.copyFileSync(path.join(BEFORE_DIR, 'city-terrain.json'), path.join(AFTER_DIR, 'city-terrain.json'));

  console.log(`Generated preview/after/ (buildings: ${beforeBlds.length} -> ${afterBlds.length}, streets: ${beforeStreets.length} -> ${afterStreets.length}, country: 715 -> 0)`);
}

main();
