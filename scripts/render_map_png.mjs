#!/usr/bin/env node
/**
 * Pure Node.js PNG orthographic map screenshot renderer for NYC preview datasets.
 * Zero external dependencies — encodes genuine RGB PNG via node:zlib.
 */
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';

function crc32Table() {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    table[n] = c >>> 0;
  }
  return table;
}
const CRC_TABLE = crc32Table();

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crcBuf = Buffer.alloc(4);
  const combined = Buffer.concat([typeBuf, data]);
  crcBuf.writeUInt32BE(crc32(combined), 0);
  return Buffer.concat([len, typeBuf, data, crcBuf]);
}

function encodePNG(width, height, rgb) {
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 2; // RGB
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const stride = width * 3;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (stride + 1)] = 0;
    rgb.copy(raw, y * (stride + 1) + 1, y * stride, (y + 1) * stride);
  }
  const idat = zlib.deflateSync(raw, { level: 6 });
  return Buffer.concat([
    sig,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

class Canvas {
  constructor(w, h, bg) {
    this.w = w;
    this.h = h;
    this.buf = Buffer.alloc(w * h * 3);
    for (let i = 0; i < w * h; i++) {
      this.buf[i * 3] = bg[0];
      this.buf[i * 3 + 1] = bg[1];
      this.buf[i * 3 + 2] = bg[2];
    }
  }

  setPx(x, y, col, alpha = 1) {
    if (x < 0 || y < 0 || x >= this.w || y >= this.h) return;
    const idx = (y * this.w + x) * 3;
    if (alpha >= 1) {
      this.buf[idx] = col[0];
      this.buf[idx + 1] = col[1];
      this.buf[idx + 2] = col[2];
    } else {
      const inv = 1 - alpha;
      this.buf[idx] = Math.round(this.buf[idx] * inv + col[0] * alpha);
      this.buf[idx + 1] = Math.round(this.buf[idx + 1] * inv + col[1] * alpha);
      this.buf[idx + 2] = Math.round(this.buf[idx + 2] * inv + col[2] * alpha);
    }
  }

  fillRect(x0, y0, w, h, col, alpha = 1) {
    const sx = Math.max(0, Math.floor(x0));
    const sy = Math.max(0, Math.floor(y0));
    const ex = Math.min(this.w, Math.ceil(x0 + w));
    const ey = Math.min(this.h, Math.ceil(y0 + h));
    for (let y = sy; y < ey; y++) {
      for (let x = sx; x < ex; x++) this.setPx(x, y, col, alpha);
    }
  }

  fillCircle(cx, cy, r, col, alpha = 1) {
    const r2 = r * r;
    const sx = Math.max(0, Math.floor(cx - r));
    const ex = Math.min(this.w - 1, Math.ceil(cx + r));
    const sy = Math.max(0, Math.floor(cy - r));
    const ey = Math.min(this.h - 1, Math.ceil(cy + r));
    for (let y = sy; y <= ey; y++) {
      const dy = y - cy;
      for (let x = sx; x <= ex; x++) {
        const dx = x - cx;
        if (dx * dx + dy * dy <= r2) this.setPx(x, y, col, alpha);
      }
    }
  }

  drawLine(x0, y0, x1, y1, col, width = 1, alpha = 1) {
    const dx = x1 - x0;
    const dy = y1 - y0;
    const steps = Math.max(Math.abs(dx), Math.abs(dy), 1);
    const rad = width > 1 ? Math.floor(width / 2) : 0;
    for (let i = 0; i <= steps; i++) {
      const px = Math.round(x0 + (dx * i) / steps);
      const py = Math.round(y0 + (dy * i) / steps);
      if (rad === 0) {
        this.setPx(px, py, col, alpha);
      } else {
        for (let oy = -rad; oy <= rad; oy++) {
          for (let ox = -rad; ox <= rad; ox++) {
            if (ox * ox + oy * oy <= rad * rad + 0.5) this.setPx(px + ox, py + oy, col, alpha);
          }
        }
      }
    }
  }

  fillPolygon(pts, col, alpha = 1) {
    if (pts.length < 3) return;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const p of pts) {
      if (p[1] < minY) minY = p[1];
      if (p[1] > maxY) maxY = p[1];
    }
    const yStart = Math.max(0, Math.floor(minY));
    const yEnd = Math.min(this.h - 1, Math.ceil(maxY));
    const n = pts.length;
    for (let y = yStart; y <= yEnd; y++) {
      const sy = y + 0.5;
      const xs = [];
      for (let i = 0, j = n - 1; i < n; j = i++) {
        const yi = pts[i][1];
        const yj = pts[j][1];
        if ((yi > sy) !== (yj > sy)) {
          const x = pts[i][0] + ((sy - yi) * (pts[j][0] - pts[i][0])) / (yj - yi);
          xs.push(x);
        }
      }
      if (xs.length < 2) continue;
      xs.sort((a, b) => a - b);
      for (let k = 0; k + 1 < xs.length; k += 2) {
        const x0 = Math.max(0, Math.floor(xs[k]));
        const x1 = Math.min(this.w - 1, Math.ceil(xs[k + 1]));
        for (let x = x0; x <= x1; x++) this.setPx(x, y, col, alpha);
      }
    }
  }

  strokePolygon(pts, col, width = 1, alpha = 1) {
    if (pts.length < 2) return;
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i];
      const b = pts[(i + 1) % pts.length];
      this.drawLine(a[0], a[1], b[0], b[1], col, width, alpha);
    }
  }
}

// Tiny 5x7 bitmap font for crisp legend/title overlays
const FONT = {
  A: ['01110','10001','10001','11111','10001','10001','10001'],
  B: ['11110','10001','10001','11110','10001','10001','11110'],
  C: ['01110','10001','10000','10000','10000','10001','01110'],
  D: ['11100','10010','10001','10001','10001','10010','11100'],
  E: ['11111','10000','10000','11110','10000','10000','11111'],
  F: ['11111','10000','10000','11110','10000','10000','10000'],
  G: ['01110','10001','10000','10111','10001','10001','01110'],
  H: ['10001','10001','10001','11111','10001','10001','10001'],
  I: ['01110','00100','00100','00100','00100','00100','01110'],
  J: ['00111','00010','00010','00010','10010','10010','01100'],
  K: ['10001','10010','10100','11000','10100','10010','10001'],
  L: ['10000','10000','10000','10000','10000','10000','11111'],
  M: ['10001','11011','10101','10001','10001','10001','10001'],
  N: ['10001','11001','10101','10011','10001','10001','10001'],
  O: ['01110','10001','10001','10001','10001','10001','01110'],
  P: ['11110','10001','10001','11110','10000','10000','10000'],
  Q: ['01110','10001','10001','10001','10101','10010','01101'],
  R: ['11110','10001','10001','11110','10100','10010','10001'],
  S: ['01111','10000','10000','01110','00001','00001','11110'],
  T: ['11111','00100','00100','00100','00100','00100','00100'],
  U: ['10001','10001','10001','10001','10001','10001','01110'],
  V: ['10001','10001','10001','10001','10001','01010','00100'],
  W: ['10001','10001','10001','10001','10101','11011','10001'],
  X: ['10001','10001','01010','00100','01010','10001','10001'],
  Y: ['10001','10001','01010','00100','00100','00100','00100'],
  Z: ['11111','00001','00010','00100','01000','10000','11111'],
  0: ['01110','10011','10101','10101','11001','10001','01110'],
  1: ['00100','01100','00100','00100','00100','00100','01110'],
  2: ['01110','10001','00001','00110','01000','10000','11111'],
  3: ['11110','00001','00001','01110','00001','00001','11110'],
  4: ['00010','00110','01010','10010','11111','00010','00010'],
  5: ['11111','10000','11110','00001','00001','10001','01110'],
  6: ['01110','10000','11110','10001','10001','10001','01110'],
  7: ['11111','00001','00010','00100','01000','01000','01000'],
  8: ['01110','10001','10001','01110','10001','10001','01110'],
  9: ['01110','10001','10001','01111','00001','00001','01110'],
  '-': ['00000','00000','00000','11111','00000','00000','00000'],
  ':': ['00000','00100','00100','00000','00100','00100','00000'],
  '.': ['00000','00000','00000','00000','00000','01100','01100'],
  '/': ['00001','00010','00100','00100','01000','10000','00000'],
  '(': ['00010','00100','01000','01000','01000','00100','00010'],
  ')': ['01000','00100','00010','00010','00010','00100','01000'],
  '+': ['00000','00100','00100','11111','00100','00100','00000'],
  '_': ['00000','00000','00000','00000','00000','00000','11111'],
  ' ': ['00000','00000','00000','00000','00000','00000','00000'],
};

function drawText(canvas, x, y, text, col, scale = 2) {
  const s = String(text).toUpperCase();
  let cx = x;
  for (const ch of s) {
    const g = FONT[ch] || FONT[' '];
    for (let r = 0; r < 7; r++) {
      for (let c = 0; c < 5; c++) {
        if (g[r][c] === '1') {
          canvas.fillRect(cx + c * scale, y + r * scale, scale, scale, col);
        }
      }
    }
    cx += 6 * scale;
  }
}

function pairs(flat) {
  const out = [];
  for (let i = 0; i + 1 < flat.length; i += 2) out.push([flat[i], flat[i + 1]]);
  return out;
}

function main() {
  const args = process.argv.slice(2);
  if (args.length < 2) {
    console.error('Usage: render_map_png.mjs <preview_dir> <out_png> [--slots path] [--label text]');
    process.exit(1);
  }
  const previewDir = args[0];
  const outPng = args[1];
  let slotsPath = null;
  let label = 'NYC PREVIEW';
  for (let i = 2; i < args.length; i++) {
    if (args[i] === '--slots' && args[i + 1]) slotsPath = args[++i];
    else if (args[i] === '--label' && args[i + 1]) label = args[++i];
  }

  const base = JSON.parse(fs.readFileSync(path.join(previewDir, 'city-base.json'), 'utf8'));
  const blds = JSON.parse(fs.readFileSync(path.join(previewDir, 'city-buildings.json'), 'utf8'));
  const streets = JSON.parse(fs.readFileSync(path.join(previewDir, 'city-streets.json'), 'utf8'));
  const countryPath = path.join(previewDir, 'city-country.json');
  const country = fs.existsSync(countryPath) ? JSON.parse(fs.readFileSync(countryPath, 'utf8')) : [];
  const slots = slotsPath && fs.existsSync(slotsPath) ? JSON.parse(fs.readFileSync(slotsPath, 'utf8')) : null;

  // Fixed shared world bounding box so Before & After screenshots align 1:1 visually!
  const X0 = -4350;
  const X1 = 4450;
  const Y0 = -5050;
  const Y1 = 5600;
  const W = 1400;
  const H = 1600;
  const sx = W / (X1 - X0);
  const sy = H / (Y1 - Y0);
  const K = Math.min(sx, sy);
  const ox = (W - (X1 - X0) * K) * 0.5;
  const oy = (H - (Y1 - Y0) * K) * 0.5;
  const P = (x, y) => [ox + (x - X0) * K, oy + (Y1 - y) * K];

  const c = new Canvas(W, H, [34, 58, 70]); // deep harbor water

  // Subtle coordinate grid
  for (let gx = -4000; gx <= 4000; gx += 1000) {
    const [px] = P(gx, 0);
    c.drawLine(px, 0, px, H, [42, 70, 84], 1);
  }
  for (let gy = -5000; gy <= 5000; gy += 1000) {
    const [, py] = P(0, gy);
    c.drawLine(0, py, W, py, [42, 70, 84], 1);
  }

  // Upstate country grid (only present in Before)
  const countryGrid = country.find((r) => r.k === 'grid');
  if (countryGrid) {
    const { x0, y0, step, nx, ny, h } = countryGrid;
    const cellPx = Math.max(2, Math.ceil(step * K) + 1);
    for (let j = 0; j < ny; j += 2) {
      for (let i = 0; i < nx; i += 2) {
        const hv = h[j * nx + i];
        if (hv <= 0) continue;
        const [px, py] = P(x0 + i * step, y0 + j * step);
        const shade = Math.min(255, Math.round(92 + hv * 0.04));
        c.fillRect(px - cellPx, py - cellPx, cellPx * 2, cellPx * 2, [shade - 22, shade, shade - 35], 0.92);
      }
    }
  }

  // Land polygons
  for (const r of base) {
    if (r.k === 'land' && Array.isArray(r.o)) {
      const pts = pairs(r.o).map(([x, y]) => P(x, y));
      c.fillPolygon(pts, [196, 193, 184]);
      c.strokePolygon(pts, [120, 126, 122], 1);
    }
  }

  // Parks / woods / beaches / water areas
  const areaCol = {
    park: [106, 146, 86],
    wood: [82, 122, 68],
    cemetery: [128, 152, 108],
    beach: [222, 206, 156],
    water: [44, 80, 96],
  };
  for (const r of base) {
    if (r.k === 'area' && Array.isArray(r.o)) {
      const pts = pairs(r.o).map(([x, y]) => P(x, y));
      c.fillPolygon(pts, areaCol[r.t] || areaCol.park, 0.92);
    }
  }

  // Airport pad & runway
  for (const r of base) {
    if (r.k === 'pad' && r.o) c.fillPolygon(pairs(r.o).map(([x, y]) => P(x, y)), [166, 164, 156]);
    if (r.k === 'runway' && r.o) c.fillPolygon(pairs(r.o).map(([x, y]) => P(x, y)), [52, 56, 60]);
    if (r.k === 'prison' && r.o) c.fillPolygon(pairs(r.o).map(([x, y]) => P(x, y)), [140, 134, 126]);
  }

  // Streets
  for (const rec of streets) {
    const pts = pairs(rec.slice(1)).map(([x, y]) => P(x, y));
    for (let i = 0; i + 1 < pts.length; i++) {
      c.drawLine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], [116, 120, 124], 1, 0.55);
    }
  }

  // Buildings colored by height & type
  for (const b of blds) {
    const h = b[0];
    const ty = b[1];
    const pts = pairs(b.slice(2)).map(([x, y]) => P(x, y));
    let col = [148, 114, 96];
    if (ty === 5) col = [168, 88, 198]; // projects
    else if (h > 90) col = [110, 156, 196];
    else if (h > 40) col = [174, 162, 142];
    c.fillPolygon(pts, col, 0.9);
  }

  // Expressways, bridges, tunnels, coastal parkway cap
  for (const r of base) {
    if (r.k === 'xway' && r.c) {
      const pts = pairs(r.c).map(([x, y]) => P(x, y));
      const col = r.parkway_cap ? [56, 224, 168] : [224, 178, 72];
      const w = r.parkway_cap ? 4 : 2;
      for (let i = 0; i + 1 < pts.length; i++) c.drawLine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], col, w);
    } else if (r.k === 'bridge' && r.c) {
      const pts = pairs(r.c).map(([x, y]) => P(x, y));
      for (let i = 0; i + 1 < pts.length; i++) c.drawLine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], [240, 240, 240], 3);
    } else if (r.k === 'tunnel' && r.c) {
      const pts = pairs(r.c).map(([x, y]) => P(x, y));
      for (let i = 0; i + 1 < pts.length; i++) c.drawLine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], [245, 190, 68], 2, 0.7);
    }
  }

  // Existing proj polygons (Before)
  if (!slots) {
    for (const r of base) {
      if (r.k === 'proj' && r.o) {
        const pts = pairs(r.o).map(([x, y]) => P(x, y));
        c.fillPolygon(pts, [155, 89, 208], 0.55);
        c.strokePolygon(pts, [242, 224, 255], 2);
      }
    }
  }

  // Plug-and-play slots overlay (After)
  if (Array.isArray(slots)) {
    for (const s of slots) {
      const pts = (s.footprint_polygon_world || []).map(([x, y]) => P(x, y));
      const isWave1 = s.wave === 1;
      const fill = isWave1 ? [255, 92, 56] : [82, 188, 255];
      const stroke = isWave1 ? [255, 240, 180] : [200, 236, 255];
      if (pts.length >= 3) {
        c.fillPolygon(pts, fill, isWave1 ? 0.52 : 0.34);
        c.strokePolygon(pts, stroke, isWave1 ? 3 : 2);
        const cx = pts.reduce((a, p) => a + p[0], 0) / pts.length;
        const cy = pts.reduce((a, p) => a + p[1], 0) / pts.length;
        c.fillCircle(cx, cy, isWave1 ? 5 : 4, stroke);
        if (isWave1) {
          drawText(c, Math.round(cx + 8), Math.round(cy - 6), s.slot_id.replace(/^(bx|mn|bk|qn)_/, ''), [255, 248, 220], 1);
        }
      }
    }
  }

  // Borough / key place labels
  for (const r of base) {
    if (r.k === 'place' && ['Manhattan', 'The Bronx', 'Brooklyn', 'Queens', 'Staten Island', 'New Jersey', 'Upstate', 'Rockaways', 'City Island', 'Coney Island'].includes(r.n)) {
      const [px, py] = P(r.x, r.y);
      drawText(c, Math.round(px - r.n.length * 5), Math.round(py - 6), r.n, [255, 255, 255], 2);
    }
  }

  // Header & Legend Bar
  c.fillRect(18, 18, 690, 94, [15, 22, 26], 0.88);
  c.strokePolygon([[18, 18], [708, 18], [708, 112], [18, 112]], [82, 112, 126], 2);
  drawText(c, 34, 32, `NYC MAP SNAPSHOT - ${label}`, [255, 220, 120], 2);
  const meta = base.find((r) => r.k === 'meta') || {};
  const statsLine = `BLDGS:${blds.length} STREETS:${streets.length} LAND:${base.filter((r) => r.k === 'land').length} COUNTRY:${country.length}`;
  drawText(c, 34, 58, statsLine, [216, 228, 232], 2);
  if (Array.isArray(slots)) {
    const w1 = slots.filter((s) => s.wave === 1).length;
    const w2 = slots.filter((s) => s.wave === 2).length;
    drawText(c, 34, 84, `SLOTS W1:${w1} (ORANGE) W2:${w2} (CYAN) + N.BRONX PARKWAY CAP (TEAL)`, [130, 238, 198], 1);
  } else {
    drawText(c, 34, 84, `ORIGINAL PREVIEW: INCLUDES UPSTATE + ROCKAWAYS + CITY ISLAND (UNIFORM 1:4)`, [216, 200, 175], 1);
  }

  fs.mkdirSync(path.dirname(outPng), { recursive: true });
  fs.writeFileSync(outPng, encodePNG(W, H, c.buf));
  console.log(`Wrote ${outPng} (${W}x${H}, buildings=${blds.length}, slots=${slots ? slots.length : 0})`);
}

main();
