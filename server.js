import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PORT || 3000);
const HOST = '0.0.0.0';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.geojson': 'application/geo+json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.glb': 'model/gltf-binary',
  '.gltf': 'model/gltf+json',
  '.zip': 'application/zip',
};

function loadPreviewHtml(mode) {
  const htmlPath = path.join(__dirname, 'preview', 'index.html');
  let html = fs.readFileSync(htmlPath, 'utf8');

  // Enable preserveDrawingBuffer so WebGL canvas screenshots work at any camera angle
  html = html.replace(
    "new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' })",
    "new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true, powerPreference: 'high-performance' })"
  );

  // Add base href so relative city-*.json fetches stay scoped to /before/ or /after/
  const baseTag = `<base href="/${mode}/">`;
  html = html.replace('<meta charset="utf-8">', `<meta charset="utf-8">\n${baseTag}`);

  // Inject postMessage screenshot hook + After-mode 3D slot overlay hook before closing script
  const extraHook = `
<script>
(() => {
  window.addEventListener('message', (ev) => {
    if (ev.data && ev.data.type === 'CAPTURE_3D_SCREENSHOT') {
      const c = document.getElementById('scene');
      if (!c) return;
      try {
        const dataUrl = c.toDataURL('image/png');
        window.parent.postMessage({ type: 'SCREENSHOT_RESULT', mode: '${mode}', dataUrl }, '*');
      } catch (err) {
        window.parent.postMessage({ type: 'SCREENSHOT_ERROR', mode: '${mode}', error: String(err) }, '*');
      }
    }
  });
})();
</script>`;

  if (mode === 'after') {
    const slotOverlayScript = `
<script>
(() => {
  const tryLoadSlots = async () => {
    try {
      const res = await fetch('/api/slots');
      if (!res.ok) return;
      const slots = await res.json();
      if (!Array.isArray(slots) || !slots.length) return;
      const hdr = document.querySelector('header.top .eyebrow');
      if (hdr) hdr.textContent = 'MODULAR NYC V2 · NON-UNIFORM COMPRESSION + ' + slots.filter(s => s.wave === 1).length + ' LAUNCH SLOTS + ' + slots.filter(s => s.wave === 2).length + ' WAVE 2 SLOTS';
      const titleH1 = document.querySelector('header.top h1');
      if (titleH1) titleH1.innerHTML = 'NYC V2 <em>PLUG-AND-PLAY</em> SLOTS';
      const lede = document.querySelector('header.top .lede');
      if (lede) lede.textContent = 'Non-uniform borough compression (Manhattan/Bronx 1:4, Brooklyn 1:6, Queens 1:7.5), Upstate/Rockaways/City Island cut for v1, North Bronx coastal parkway cap, and standalone Layer B housing slots.';

      // Render interactive slot summary table at top of main.read
      const main = document.querySelector('main.read');
      if (main && !document.getElementById('slots-section')) {
        const sec = document.createElement('section');
        sec.id = 'slots-section';
        const w1 = slots.filter(s => s.wave === 1);
        const w2 = slots.filter(s => s.wave === 2);
        sec.innerHTML = '<h2>Plug-and-Play District Slots (' + w1.length + ' Launch + ' + w2.length + ' Wave 2)</h2>' +
          '<p>Every housing project and swappable hood compiles into an isolated Layer B FiveM resource (<code>[slots]/nyc_slot_&lt;borough&gt;_&lt;slot_id&gt;_&lt;proc|mlo&gt;</code>) seated inside an exact ground cutout locked to <code>pad_z</code>.</p>' +
          '<div class="tablewrap"><table class="towers"><thead><tr><th>Slot ID</th><th>Borough</th><th>Wave</th><th>Archetype</th><th>Pad Z (m)</th><th>Radius (m)</th></tr></thead><tbody>' +
          slots.map(s => '<tr><td><code>' + s.slot_id + '</code></td><td>' + s.borough + '</td><td>Wave ' + s.wave + '</td><td>' + s.archetype + '</td><td class="h">' + Number(s.pad_z).toFixed(1) + '</td><td class="h">' + s.streaming_radius_m + '</td></tr>').join('') +
          '</tbody></table></div>';
        main.prepend(sec);
      }
    } catch (_) {}
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', tryLoadSlots);
  else tryLoadSlots();
})();
</script>`;
    return html + extraHook + slotOverlayScript;
  }

  return html + extraHook;
}

function renderShellHtml() {
  const hasAfter = fs.existsSync(path.join(__dirname, 'preview', 'after', 'city-base.json'));
  const hasBeforePng = fs.existsSync(path.join(__dirname, 'preview', 'screenshots', 'before_map.png'));
  const hasAfterPng = fs.existsSync(path.join(__dirname, 'preview', 'screenshots', 'after_map.png'));
  const hasMasterIr = fs.existsSync(path.join(__dirname, 'preview', 'master_ir', 'bx_rpt_slice', 'base_world', 'bx_rpt_base_hd.glb'));
  const hasQaRefs = fs.existsSync(path.join(__dirname, 'builds', 'bx_rpt', 'qa_refs', 'manifest.json'));
  const defaultTab = hasQaRefs ? 'qa-refs' : (hasAfter ? 'after-3d' : 'before-3d');

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NYC Modular 3D Map Compiler &amp; Preview</title>
<meta name="description" content="Server-agnostic 3D NYC map compiler and interactive Before/After preview featuring non-uniform borough compression and plug-and-play housing slots.">
<meta property="og:title" content="NYC Modular 3D Map Compiler &amp; Preview">
<meta property="og:description" content="Interactive Before/After 3D preview and map comparison for the Modular NYC FiveM &amp; Project ROME compiler.">
<style>
  :root {
    --bg: #0e1417;
    --bar: #151e23;
    --panel: #1a252c;
    --ink: #e8eff2;
    --muted: #8ea0aa;
    --rule: #283740;
    --accent: #f0a443;
    --teal: #38e0a8;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; height: 100%; background: var(--bg); color: var(--ink); font: 14px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; overflow: hidden; }
  .shell { display: flex; flex-direction: column; height: 100%; }
  .topbar {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    padding: 8px 14px; background: var(--bar); border-bottom: 1px solid var(--rule);
    flex-wrap: wrap;
  }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase; font-size: 13px; }
  .brand span { color: var(--accent); }
  .tabs { display: flex; gap: 6px; flex-wrap: wrap; }
  .tab {
    appearance: none; border: 1px solid var(--rule); background: var(--panel); color: var(--ink);
    padding: 7px 12px; border-radius: 6px; font: 600 13px/1 system-ui, sans-serif; cursor: pointer;
    display: inline-flex; align-items: center; gap: 6px; text-decoration: none;
  }
  .tab:hover { border-color: var(--accent); }
  .tab[aria-selected="true"] { background: var(--accent); color: #111; border-color: var(--accent); }
  .tab.after-tab[aria-selected="true"] { background: var(--teal); color: #071912; border-color: var(--teal); }
  .actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .btn {
    appearance: none; border: 1px solid var(--rule); background: transparent; color: var(--ink);
    padding: 6px 11px; border-radius: 6px; font: 600 12px/1 system-ui, sans-serif; cursor: pointer;
    text-decoration: none; display: inline-flex; align-items: center; gap: 5px;
  }
  .btn:hover { border-color: var(--accent); color: var(--accent); }
  .stage { position: relative; flex: 1; background: #090d10; }
  .pane { position: absolute; inset: 0; display: none; }
  .pane.active { display: block; }
  .pane iframe { width: 100%; height: 100%; border: 0; display: block; background: #101513; }
  .shot-wrap {
    width: 100%; height: 100%; overflow: auto; display: flex; flex-direction: column;
    align-items: center; padding: 18px; gap: 12px; background: #0c1216;
  }
  .shot-bar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; color: var(--muted); }
  .shot-wrap img { max-width: 100%; height: auto; border: 1px solid var(--rule); border-radius: 6px; box-shadow: 0 10px 30px rgba(0,0,0,.45); }
  .modal {
    position: fixed; inset: 0; background: rgba(6,10,13,.84); display: none; align-items: center; justify-content: center; z-index: 99; padding: 20px;
  }
  .modal.open { display: flex; }
  .modal-card {
    background: var(--panel); border: 1px solid var(--rule); border-radius: 10px; max-width: 92vw; max-height: 92vh;
    padding: 14px; display: flex; flex-direction: column; gap: 10px;
  }
  .modal-card img { max-width: 100%; max-height: 76vh; object-fit: contain; border-radius: 6px; border: 1px solid var(--rule); }
  .modal-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
</style>
</head>
<body>
<div class="shell">
  <div class="topbar">
    <div class="brand">NYC MAP <span>COMPILER</span></div>
    <div class="tabs" role="tablist">
      <button class="tab" role="tab" data-tab="before-3d" aria-selected="${defaultTab === 'before-3d' ? 'true' : 'false'}">1. Before (Original 3D)</button>
      <button class="tab" role="tab" data-tab="before-shot" aria-selected="false">2. Before Screenshot${hasBeforePng ? '' : ' (pending)'}</button>
      <button class="tab after-tab" role="tab" data-tab="after-3d" aria-selected="${defaultTab === 'after-3d' ? 'true' : 'false'}">3. After (v2 Compressed + Slots 3D)</button>
      <button class="tab after-tab" role="tab" data-tab="after-shot" aria-selected="false">4. After Screenshot${hasAfterPng ? '' : ' (pending)'}</button>
      <button class="tab after-tab" role="tab" data-tab="master-ir-3d" aria-selected="false">5. 1:1 Master IR (.glb) Slice</button>
      <button class="tab after-tab" role="tab" data-tab="qa-refs" aria-selected="${defaultTab === 'qa-refs' ? 'true' : 'false'}">6. All 18 MLO Blueprints &amp; QA</button>
      <button class="tab after-tab" role="tab" data-tab="housing-refs" aria-selected="false">7. All 52 Housing Projects Photos</button>
    </div>
    <div class="actions">
      <button class="btn" id="btn-snap" type="button">Capture 3D View</button>
      <a class="btn" href="/before/" target="_blank" rel="noopener">Open Before Tab &#8599;</a>
      <a class="btn" href="/after/" target="_blank" rel="noopener">Open After Tab &#8599;</a>
      <a class="btn" href="/master-ir/" target="_blank" rel="noopener">Open .glb Slice &#8599;</a>
      <a class="btn" href="/qa-refs/" target="_blank" rel="noopener">Open 18 MLOs &#8599;</a>
      <a class="btn" href="/housing-refs/" target="_blank" rel="noopener">All 52 Housing Photos &#8599;</a>
      <a class="btn" href="/compare" target="_blank" rel="noopener">Side-by-Side Shots &#8599;</a>
    </div>
  </div>
  <div class="stage">
    <div class="pane ${defaultTab === 'before-3d' ? 'active' : ''}" id="pane-before-3d">
      <iframe id="iframe-before" src="/before/" title="Before Original NYC 3D Preview"></iframe>
    </div>
    <div class="pane" id="pane-before-shot">
      <div class="shot-wrap">
        <div class="shot-bar">
          <strong>Before Snapshot (Original Uniform 1:4 + Upstate + Rockaways + City Island)</strong>
          <a class="btn" href="/screenshots/before_map.png" download="nyc_before_map.png">Download PNG</a>
          <a class="btn" href="/before-screenshot" target="_blank" rel="noopener">Open in New Tab &#8599;</a>
        </div>
        ${hasBeforePng ? '<img src="/screenshots/before_map.png" alt="Before NYC Map Snapshot">' : '<p>Before screenshot not rendered yet.</p>'}
      </div>
    </div>
    <div class="pane ${defaultTab === 'after-3d' ? 'active' : ''}" id="pane-after-3d">
      ${hasAfter
        ? '<iframe id="iframe-after" src="/after/" title="After Compressed NYC + Slots 3D Preview"></iframe>'
        : '<div class="shot-wrap"><p>Generating After v2 dataset...</p></div>'}
    </div>
    <div class="pane" id="pane-after-shot">
      <div class="shot-wrap">
        <div class="shot-bar">
          <strong>After Snapshot (Non-Uniform Compression + North Bronx Parkway Cap + Launch &amp; Wave 2 Slots)</strong>
          <a class="btn" href="/screenshots/after_map.png" download="nyc_after_map.png">Download PNG</a>
          <a class="btn" href="/after-screenshot" target="_blank" rel="noopener">Open in New Tab &#8599;</a>
        </div>
        ${hasAfterPng ? '<img src="/screenshots/after_map.png" alt="After NYC Map Snapshot">' : '<p>After screenshot not rendered yet.</p>'}
      </div>
    </div>
    <div class="pane" id="pane-master-ir-3d">
      ${hasMasterIr
        ? '<iframe id="iframe-master-ir" src="/master-ir/" title="1:1 Master IR .glb Slice Preview"></iframe>'
        : '<div class="shot-wrap"><p>Generating 250m &times; 250m bx_rpt Master IR .glb slice...</p></div>'}
    </div>
    <div class="pane ${defaultTab === 'qa-refs' ? 'active' : ''}" id="pane-qa-refs">
      ${hasQaRefs
        ? '<iframe id="iframe-qa-refs" src="/qa-refs/" title="RPT Copyright-Free QA Reference Photos"></iframe>'
        : '<div class="shot-wrap"><p>No QA reference photos downloaded yet.</p></div>'}
    </div>
    <div class="pane" id="pane-housing-refs">
      <iframe id="iframe-housing-refs" src="/housing-refs/" title="All 52 NYC Housing Projects &amp; MLOs Commercial-Free Reference Gallery"></iframe>
    </div>
  </div>
</div>

<div class="modal" id="snap-modal">
  <div class="modal-card">
    <div class="modal-head">
      <strong id="snap-title">3D Viewport Screenshot</strong>
      <div style="display:flex;gap:8px;">
        <a class="btn" id="snap-dl" download="nyc_3d_capture.png">Download PNG</a>
        <button class="btn" id="snap-close" type="button">Close</button>
      </div>
    </div>
    <img id="snap-img" alt="Captured 3D screenshot">
  </div>
</div>

<script>
(() => {
  let activeTab = '${defaultTab}';
  const tabs = Array.from(document.querySelectorAll('.tab'));
  const panes = {
    'before-3d': document.getElementById('pane-before-3d'),
    'before-shot': document.getElementById('pane-before-shot'),
    'after-3d': document.getElementById('pane-after-3d'),
    'after-shot': document.getElementById('pane-after-shot'),
    'master-ir-3d': document.getElementById('pane-master-ir-3d'),
    'qa-refs': document.getElementById('pane-qa-refs'),
    'housing-refs': document.getElementById('pane-housing-refs'),
  };
  function activate(id) {
    activeTab = id;
    tabs.forEach(t => t.setAttribute('aria-selected', String(t.dataset.tab === id)));
    Object.entries(panes).forEach(([k, el]) => el.classList.toggle('active', k === id));
  }
  tabs.forEach(t => t.addEventListener('click', () => activate(t.dataset.tab)));

  const modal = document.getElementById('snap-modal');
  const snapImg = document.getElementById('snap-img');
  const snapDl = document.getElementById('snap-dl');
  const snapTitle = document.getElementById('snap-title');
  document.getElementById('snap-close').addEventListener('click', () => modal.classList.remove('open'));
  modal.addEventListener('click', (e) => { if (e.target === modal) modal.classList.remove('open'); });

  document.getElementById('btn-snap').addEventListener('click', () => {
    const iframe = activeTab === 'before-3d'
      ? document.getElementById('iframe-before')
      : activeTab === 'master-ir-3d'
        ? document.getElementById('iframe-master-ir')
        : document.getElementById('iframe-after') || document.getElementById('iframe-before');
    if (iframe && iframe.contentWindow) {
      iframe.contentWindow.postMessage({ type: 'CAPTURE_3D_SCREENSHOT' }, '*');
    }
  });

  window.addEventListener('message', (ev) => {
    if (ev.data && ev.data.type === 'SCREENSHOT_RESULT') {
      snapImg.src = ev.data.dataUrl;
      snapDl.href = ev.data.dataUrl;
      snapDl.download = 'nyc_' + ev.data.mode + '_3d_view.png';
      snapTitle.textContent = '3D Viewport Screenshot (' + ev.data.mode.toUpperCase() + ')';
      modal.classList.add('open');
    }
  });
})();
</script>
</body>
</html>`;
}

function renderCompareHtml() {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Before vs After — NYC Map Screenshots</title>
<style>
  body { margin: 0; background: #0c1216; color: #e8eff2; font: 14px system-ui, sans-serif; padding: 16px; }
  h1 { margin: 0 0 12px; font-size: 18px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 16px; }
  figure { margin: 0; background: #151e23; border: 1px solid #283740; border-radius: 8px; padding: 10px; }
  figcaption { font-weight: 600; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; }
  img { width: 100%; height: auto; border-radius: 4px; display: block; }
  a { color: #f0a443; text-decoration: none; font-size: 12px; }
</style>
</head>
<body>
  <h1>NYC Map Layout — Before vs After Comparison</h1>
  <div class="grid">
    <figure>
      <figcaption><span>BEFORE (Original Uniform 1:4 + Upstate + Rockaways + City Island)</span><a href="/before/" target="_blank">Open 3D &#8599;</a></figcaption>
      <img src="/screenshots/before_map.png" alt="Before NYC Map">
    </figure>
    <figure>
      <figcaption><span>AFTER (Non-Uniform Compression + N. Bronx Parkway Cap + Launch/Wave 2 Slots)</span><a href="/after/" target="_blank">Open 3D &#8599;</a></figcaption>
      <img src="/screenshots/after_map.png" alt="After NYC Map">
    </figure>
  </div>
</body>
</html>`;
}

function renderSingleShotHtml(which) {
  const title = which === 'before' ? 'Before Map Screenshot (Original)' : 'After Map Screenshot (v2 Compressed + Slots)';
  const imgUrl = `/screenshots/${which}_map.png`;
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>${title}</title>
<style>
  body { margin: 0; background: #0c1216; color: #e8eff2; font: 14px system-ui, sans-serif; display: flex; flex-direction: column; align-items: center; padding: 16px; gap: 12px; }
  .bar { display: flex; gap: 12px; align-items: center; }
  a { color: #f0a443; }
  img { max-width: 100%; height: auto; border: 1px solid #283740; border-radius: 6px; }
</style>
</head>
<body>
  <div class="bar">
    <strong>${title}</strong>
    <a href="${imgUrl}" download="nyc_${which}_map.png">Download PNG</a>
    <a href="/${which}/">Open Interactive 3D View</a>
    <a href="/">Back to Tabbed Workspace</a>
  </div>
  <img src="${imgUrl}" alt="${title}">
</body>
</html>`;
}

function serveFile(res, filePath) {
  if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Not found');
    return;
  }
  const ext = path.extname(filePath).toLowerCase();
  res.writeHead(200, {
    'Content-Type': MIME[ext] || 'application/octet-stream',
    'Cache-Control': 'no-cache',
  });
  fs.createReadStream(filePath).pipe(res);
}

function escHtml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

const ALL_18_MLOS = [
  { id: 'bx_rpt', borough: 'Bronx', short: 'RPT (Morris Heights)' },
  { id: 'bx_highbridge', borough: 'Bronx', short: 'Highbridge' },
  { id: 'bx_sevside_187', borough: 'Bronx', short: 'Belmont / 187th' },
  { id: 'bx_courtlandt', borough: 'Bronx', short: 'Melrose / Courtlandt' },
  { id: 'bx_mott_haven', borough: 'Bronx', short: 'Mott Haven' },
  { id: 'bx_monterey', borough: 'Bronx', short: 'Monterey / 180th' },
  { id: 'mn_sugar_hill', borough: 'Manhattan', short: 'Sugar Hill' },
  { id: 'mn_polo_grounds', borough: 'Manhattan', short: 'Polo Grounds' },
  { id: 'mn_grant', borough: 'Manhattan', short: 'Manhattanville / 125th' },
  { id: 'mn_wagner', borough: 'Manhattan', short: 'East Harlem North' },
  { id: 'mn_taft', borough: 'Manhattan', short: 'East Harlem Central' },
  { id: 'bk_brownsville', borough: 'Brooklyn', short: 'Brownsville' },
  { id: 'bk_canarsie', borough: 'Brooklyn', short: 'Canarsie' },
  { id: 'bk_flatbush', borough: 'Brooklyn', short: 'Flatbush / Church' },
  { id: 'bk_bedstuy_marcy', borough: 'Brooklyn', short: 'Bed-Stuy / Marcy' },
  { id: 'bk_east_ny_pink', borough: 'Brooklyn', short: 'East NY / Linden' },
  { id: 'qn_queensbridge', borough: 'Queens', short: 'Queensbridge' },
  { id: 'qn_south_jamaica', borough: 'Queens', short: 'South Jamaica' },
];
const VALID_MLO_SLOTS = new Set(ALL_18_MLOS.map(m => m.id));

function renderQaRefsGalleryHtml(requestedSlot) {
  const slotId = VALID_MLO_SLOTS.has(requestedSlot) ? requestedSlot : 'bx_rpt';
  const slotMeta = ALL_18_MLOS.find(m => m.id === slotId) || ALL_18_MLOS[0];
  const slotQaRoot = path.join(__dirname, 'builds', slotId, 'qa_refs');
  const assetBase = '/qa-refs-assets/' + slotId;
  const manifestPath = path.join(slotQaRoot, 'manifest.json');

  // Build 18-MLO switcher bar grouped by borough
  const masterPath = path.join(__dirname, 'builds', 'all_18_mlos_atlas_index.json');
  const masterInfo = fs.existsSync(masterPath) ? JSON.parse(fs.readFileSync(masterPath, 'utf8')) : null;
  const masterMap = new Map((masterInfo && masterInfo.mlos ? masterInfo.mlos : []).map(m => [m.slot_id, m]));
  const builtCount = ALL_18_MLOS.filter(m => fs.existsSync(path.join(__dirname, 'builds', m.id, 'qa_refs', 'atlas', m.id + '_full_atlas_index.json'))).length;
  const boroughs = ['Bronx', 'Manhattan', 'Brooklyn', 'Queens'];
  const switcherHtml = boroughs.map(boro => {
    const items = ALL_18_MLOS.filter(m => m.borough === boro);
    const pills = items.map(m => {
      const info = masterMap.get(m.id);
      const isReady = Boolean(info) || fs.existsSync(path.join(__dirname, 'builds', m.id, 'qa_refs', 'atlas', m.id + '_full_atlas_index.json'));
      const featTxt = info ? (info.total_labeled_features + ' feat') : (isReady ? '64 tiles' : 'pending');
      const cls = 'fbtn mlo-btn' + (m.id === slotId ? ' active' : '') + (isReady ? '' : ' pending');
      return `<a class="${cls}" href="/qa-refs/?slot=${escHtml(m.id)}" title="${escHtml(m.id)} — ${escHtml(m.short)}">${escHtml(m.short)} <span class="mlo-cnt">${escHtml(featTxt)}</span></a>`;
    }).join('');
    return `<div class="mlo-boro-row"><span class="mlo-boro-lbl">${escHtml(boro)} (${items.length})</span><div class="mlo-boro-btns">${pills}</div></div>`;
  }).join('');

  if (!fs.existsSync(manifestPath)) {
    return `<!doctype html><html><head><meta charset="utf-8"><title>${escHtml(slotId)} — Pending</title><style>body{margin:0;background:#0c1216;color:#e8eff2;font:14px system-ui;padding:24px;}a{color:#38e0a8;}</style></head><body><h2>${escHtml(slotMeta.short)} (${escHtml(slotId)}) is still generating...</h2><p><a href="/qa-refs/?slot=bx_rpt">&larr; Back to RPT (bx_rpt)</a></p></body></html>`;
  }
  const data = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const groupDefs = slotId === 'bx_rpt' ? [
    { key: '01_rpt_towers', shortLabel: 'RPT Towers', label: '1. River Park Towers (10–40 Richman Plaza) — Twin Towers, Parking Podium & Approaches' },
    { key: '02_roberto_clemente_park', shortLabel: 'Roberto Clemente Park', label: '2. Roberto Clemente State Park (301 W Tremont Ave) — Plaza, Waterfront, Playgrounds, Fields & Docks' },
    { key: '03_bx_rpt_streets_bridge_rail', shortLabel: 'Bridge, Rail & Streets', label: '3. Roberto Clemente Bridge, I.S. 229 / P.S. 274, Major Deegan, Sedgwick/Cedar & Morris Heights Station' },
    { key: '04_rpt_panoramax_street', shortLabel: 'Street-Level Captures', label: '4. bx_rpt Street-Level Captures (Major Deegan Overpass, RPT Edge & Surrounding Morris Heights Blocks)' },
  ] : [];

  const orthoViews = data.ortho_views || [];
  const orthoCardsHtml = orthoViews.map((it, idx) => {
    const yr = Number(it.captured_year || 0);
    const recentCls = yr >= 2020 ? 'date-recent' : 'date-older';
    return `
      <article class="card ortho-card" data-group="ortho" data-year="${yr}">
        <button class="thumb-btn" type="button" data-src="${assetBase}/${escHtml(it.file)}" data-title="${escHtml(it.title)}" data-date="${escHtml(it.captured_date || 'Unknown')}" data-lic="${escHtml(it.license)} · ${escHtml(it.source || 'Open')}" data-url="${escHtml(it.page_url || '')}">
          <img src="${assetBase}/${escHtml(it.file)}" alt="${escHtml(it.title)}">
          <span class="date-tag ${recentCls}">${escHtml(it.captured_date || 'Unknown')}</span>
        </button>
        <div class="meta">
          <div class="meta-top">
            <span class="lic">${escHtml(it.license)}</span>
            <span class="date-inline ${recentCls}">${escHtml(it.captured_date || 'Unknown')}</span>
          </div>
          <div class="title" title="${escHtml(it.title)}">#${idx + 1} ${escHtml(it.title)}</div>
          <div class="src-line">${escHtml(it.source || '')}</div>
        </div>
      </article>`;
  }).join('');

  const center = data.gps_center || [40.8515, -73.9225];
  const bbox = data.bbox_535m || data.bbox_slice || { south: 0, west: 0, north: 0, east: 0 };
  const places = data.places_inside_bx_rpt || {};
  const coverage = data.coverage_notes || {};

  const placesListHtml = slotId === 'bx_rpt' ? [
    { label: 'Housing / Campus', items: places.housing || [] },
    { label: 'Parks & Waterfront', items: places.parks_and_rec || [] },
    { label: 'Schools & Civic', items: places.schools_and_civic || [] },
    { label: 'Transit & Streets', items: places.transit_and_streets || [] },
  ].map(cat => `
    <div class="pcat">
      <div class="plabel">${escHtml(cat.label)}</div>
      <ul>${cat.items.map(item => `<li>${escHtml(item)}</li>`).join('')}</ul>
    </div>`).join('') : '';

  const gapsHtml = (coverage.no_public_cc_photos_available || []).length
    ? `<div class="gaps">
        <div class="glabel">Ground-Level Coverage Notes (No Unrelated Locations Padded)</div>
        <ul>${coverage.no_public_cc_photos_available.map(x => `<li>${escHtml(x)}</li>`).join('')}</ul>
      </div>`
    : '';

  const sectionsHtml = groupDefs.map(g => {
    const items = (data.groups && data.groups[g.key]) || [];
    const cards = items.map((it, idx) => {
      const yr = Number(it.captured_year || 0);
      const cdate = it.captured_date || 'Unknown';
      const recentCls = yr >= 2020 ? 'date-recent' : 'date-older';
      return `
      <article class="card" data-group="${escHtml(g.key)}" data-year="${yr}">
        <button class="thumb-btn" type="button" data-src="${assetBase}/${escHtml(it.file)}" data-title="${escHtml(it.title)}" data-date="${escHtml(cdate)}" data-lic="${escHtml(it.license)} · ${escHtml(it.source || 'Open')}" data-url="${escHtml(it.page_url || '')}">
          <img loading="lazy" src="${assetBase}/${escHtml(it.file)}" alt="${escHtml(it.title)}">
          <span class="date-tag ${recentCls}">${escHtml(cdate)}</span>
        </button>
        <div class="meta">
          <div class="meta-top">
            <span class="lic">${escHtml(it.license)} &middot; ${escHtml(it.source || 'Open')}</span>
            <span class="date-inline ${recentCls}">${escHtml(cdate)}</span>
          </div>
          <div class="title" title="${escHtml(it.title)}">#${idx + 1} ${escHtml(it.title)}</div>
          ${it.page_url ? `<a class="src" href="${escHtml(it.page_url)}" target="_blank" rel="noopener">Source &#8599;</a>` : ''}
        </div>
      </article>`;
    }).join('');
    return `
      <section class="group" data-group="${escHtml(g.key)}">
        <h2>${escHtml(g.label)} <span class="cnt" data-cnt>${items.length} photos</span></h2>
        <div class="grid">${cards}</div>
      </section>`;
  }).join('');

  const groundCount = Object.values(data.groups || {}).reduce((acc, arr) => acc + arr.length, 0);
  const totalCount = groundCount + orthoViews.length;
  const filterBtnsHtml = groupDefs.map(g => {
    const cnt = ((data.groups && data.groups[g.key]) || []).length;
    return `<button class="fbtn" data-filter="${escHtml(g.key)}">${escHtml(g.shortLabel)} (${cnt})</button>`;
  }).join('');

  const blueprintFiles = (data.blueprints || []).map(b => {
    const p = path.join(slotQaRoot, b.blueprint_json);
    if (!fs.existsSync(p)) return null;
    return { ...b, full: JSON.parse(fs.readFileSync(p, 'utf8')) };
  }).filter(Boolean);
  const blueprintPayloadJson = JSON.stringify(blueprintFiles.map(b => b.full)).replace(/</g, '\\u003c');
  const heroLabeledFeatures = blueprintFiles.reduce((acc, b) => acc + (b.item_count || 0), 0);

  let atlasIndex = null;
  if (data.full_slice_atlas && data.full_slice_atlas.index_json) {
    const ap = path.join(slotQaRoot, data.full_slice_atlas.index_json);
    if (fs.existsSync(ap)) {
      atlasIndex = JSON.parse(fs.readFileSync(ap, 'utf8'));
    }
  }
  const atlasPayloadJson = JSON.stringify(atlasIndex).replace(/</g, '\\u003c');
  const atlasTileCount = atlasIndex ? (atlasIndex.tile_count || 0) : 0;
  const atlasFeatureCount = atlasIndex ? (atlasIndex.total_labeled_features || 0) : 0;
  const totalLabeledFeatures = atlasFeatureCount + heroLabeledFeatures;
  const sliceW = atlasIndex ? Math.round(atlasIndex.slice_width_m || 500) : 500;
  const sliceH = atlasIndex ? Math.round(atlasIndex.slice_height_m || 500) : 500;
  const mergedJsonRel = (data.full_slice_atlas && data.full_slice_atlas.merged_json) || `atlas/${slotId}_full_slice_complete.json`;
  const geminiZipRel = (data.full_slice_atlas && data.full_slice_atlas.gemini_zip) || `atlas/${slotId}_full_slice_gemini_pack.zip`;

  const bldgColorsRel = `atlas/${slotId}_building_colors.json`;
  const bldgColorMapRel = `atlas/${slotId}_building_color_map.jpg`;
  const bldgColorsPath = path.join(slotQaRoot, bldgColorsRel);
  const bldgColorMapPath = path.join(slotQaRoot, bldgColorMapRel);
  let bldgColorsSummary = null;
  if (fs.existsSync(bldgColorsPath)) {
    try {
      const parsedBc = JSON.parse(fs.readFileSync(bldgColorsPath, 'utf8'));
      bldgColorsSummary = parsedBc.counts || null;
    } catch (_) {}
  }
  const hasBldgColorMap = fs.existsSync(bldgColorMapPath);
  const hasMasterBldgColors = fs.existsSync(path.join(__dirname, 'builds', 'all_18_mlos_building_colors_master.json'));

  // Quick landmark jumps: curated for bx_rpt, auto-picked top interesting tiles for the other 17 MLOs
  let quickJumpsHtml = '';
  if (slotId === 'bx_rpt') {
    quickJumpsHtml = `
      <button class="fbtn" type="button" data-jump="R3C5">RPT Courts &amp; Pool (R3C5)</button>
      <button class="fbtn" type="button" data-jump="R4C4">RPT Courtyard &amp; Play (R4C4)</button>
      <button class="fbtn" type="button" data-jump="R5C3">South Tower &amp; Spiral Ramp (R5C3)</button>
      <button class="fbtn" type="button" data-jump="R4C6">Tremont Bridge &amp; Deegan (R4C6)</button>
      <button class="fbtn" type="button" data-jump="R5C7">Undercliff Residential (R5C7)</button>
      <button class="fbtn" type="button" data-jump="R7C6">W 176th Step Street (R7C6)</button>
      <button class="fbtn" type="button" data-jump="R2C6">Roberto Clemente Park N (R2C6)</button>
      <button class="fbtn" type="button" data-jump="R2C2">Highbridge &amp; HRD (R2C2)</button>`;
  } else if (atlasIndex && atlasIndex.tiles) {
    const scored = atlasIndex.tiles.map(t => {
      const st = t.stats || {};
      const score = (st.courts ? 50 : 0) + (st.rail ? 25 : 0) + (st.water ? 18 : 0) + (t.item_count || 0) - Math.abs(t.row - 4.5) * 2 - Math.abs(t.col - 4.5) * 2;
      return { t, score };
    }).sort((a, b) => b.score - a.score);
    const picked = [];
    for (const { t } of scored) {
      if (picked.length >= 6) break;
      if (picked.some(p => Math.abs(p.row - t.row) + Math.abs(p.col - t.col) <= 1)) continue;
      picked.push(t);
    }
    quickJumpsHtml = picked.map(t =>
      `<button class="fbtn" type="button" data-jump="${escHtml(t.tile_id)}">${escHtml(t.short_label || t.tile_id)} (${escHtml(t.tile_id)})</button>`
    ).join('');
  }

  const atlasGalleryCardsHtml = atlasIndex ? (atlasIndex.tiles || []).map(t => {
    const src = assetBase + '/' + t.annotated_png;
    const rawSrc = assetBase + '/' + t.source_image;
    const st = t.stats || {};
    const tags = [
      st.courts ? 'courts' : '',
      st.buildings ? 'bldgs' : '',
      st.rail ? 'rail' : '',
      st.water ? 'water' : '',
      st.lights ? 'lights' : '',
    ].filter(Boolean).join(' ');
    return `<article class="card atlas-card" data-tags="${escHtml(tags)}" data-tile-id="${escHtml(t.tile_id)}">
      <button class="thumb-btn" type="button" data-src="${escHtml(src)}" data-title="${escHtml(t.title)}" data-lic="Public Domain · ${t.item_count} Labeled Features" data-date="2024 6-in NYS GIS" data-url="">
        <img src="${escHtml(src)}" alt="${escHtml(t.title)}" loading="lazy">
        <span class="date-tag date-recent">${escHtml(t.tile_id)} &middot; ${t.item_count}</span>
      </button>
      <div class="meta">
        <div class="meta-top">
          <span class="lic">${escHtml(t.short_label || t.tile_id)}</span>
          <button class="fbtn atlas-inspect-btn" type="button" data-tile-id="${escHtml(t.tile_id)}" style="padding:3px 7px;font-size:11px;">Inspect 1:1</button>
        </div>
        <div class="src-line">Blender E [${t.nu_bounds_m[0]}, ${t.nu_bounds_m[2]}]m · N [${t.nu_bounds_m[1]}, ${t.nu_bounds_m[3]}]m</div>
        <div style="display:flex;gap:8px;margin-top:2px;">
          <a class="src" href="${escHtml(rawSrc)}" download="${escHtml(slotId)}_${escHtml(t.zone_id)}_raw.jpg">Raw 960px</a>
          <a class="src" href="${escHtml(src)}" download="${escHtml(slotId)}_${escHtml(t.zone_id)}_labeled.jpg">Labeled Sheet</a>
          <a class="src" href="${assetBase}/${escHtml(t.blueprint_json)}" download="${escHtml(slotId)}_${escHtml(t.zone_id)}_blueprint.json">Blender JSON</a>
        </div>
      </div>
    </article>`;
  }).join('') : '';

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RPT (bx_rpt) — 1:1 Labeled Aerial Blueprints &amp; Copyright-Free QA Pack</title>
<style>
  :root { --bg:#0c1216; --panel:#151e24; --panel2:#10181d; --rule:#263540; --ink:#e9f0f4; --muted:#8ea1ad; --accent:#38e0a8; --amber:#f0a443; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:14px/1.45 system-ui, -apple-system, sans-serif; padding:20px 24px 64px; }
  header { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-end; gap:12px; border-bottom:1px solid var(--rule); padding-bottom:14px; margin-bottom:20px; }
  h1 { margin:0; font-size:20px; letter-spacing:.01em; }
  .sub { color:var(--muted); font-size:13px; margin-top:4px; }
  .controls { display:flex; gap:10px; flex-wrap:wrap; align-items:center; }
  .filters { display:flex; gap:6px; flex-wrap:wrap; }
  .fbtn { appearance:none; border:1px solid var(--rule); background:var(--panel); color:var(--ink); padding:6px 11px; border-radius:6px; font:600 12px/1 system-ui; cursor:pointer; text-decoration:none; display:inline-flex; align-items:center; gap:5px; }
  .fbtn:hover { border-color:var(--accent); }
  .fbtn.active { background:var(--accent); color:#061a12; border-color:var(--accent); }
  .fbtn.recency.active { background:var(--amber); color:#140e04; border-color:var(--amber); }
  h2 { font-size:15px; margin:26px 0 12px; display:flex; align-items:center; gap:10px; color:#f3f7fa; flex-wrap:wrap; }
  .cnt { font-size:12px; color:var(--accent); font-weight:600; }

  /* Interactive 1:1 Blueprint Studio */
  .bp-wrap { background:var(--panel); border:1px solid var(--rule); border-radius:10px; padding:14px; margin-bottom:20px; display:flex; flex-direction:column; gap:12px; }
  .bp-bar { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; }
  .bp-tabs { display:flex; gap:6px; flex-wrap:wrap; }
  .bp-actions { display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
  .bp-layers { display:flex; gap:6px; flex-wrap:wrap; align-items:center; padding-top:4px; border-top:1px solid var(--rule); }
  .lchip { appearance:none; border:1px solid var(--rule); background:var(--panel2); color:var(--ink); padding:4px 9px; border-radius:4px; font:600 11.5px/1.1 system-ui; cursor:pointer; display:inline-flex; align-items:center; gap:6px; opacity:.45; }
  .lchip.on { opacity:1; border-color:#445c6b; }
  .lchip .ldot { width:9px; height:9px; border-radius:2px; display:inline-block; }
  .bp-stage { display:grid; grid-template-columns: minmax(360px, 1.35fr) minmax(320px, 1fr); gap:14px; align-items:start; }
  @media (max-width: 1080px) { .bp-stage { grid-template-columns: 1fr; } }
  .bp-canvas-box { position:relative; width:100%; aspect-ratio:1000/800; background:#090d10; border:1px solid var(--rule); border-radius:8px; overflow:hidden; }
  .bp-canvas-box img { width:100%; height:100%; object-fit:fill; display:block; user-select:none; }
  .bp-canvas-box svg { position:absolute; inset:0; width:100%; height:100%; display:block; }
  .bp-marker { cursor:pointer; transition:opacity .12s ease; }
  .bp-marker.dim { opacity:.22; }
  .bp-marker.hi rect.pill { stroke-width:2.8; }
  .bp-list-wrap { display:flex; flex-direction:column; gap:10px; max-height:760px; }
  .bp-detail { background:var(--panel2); border:1px solid #2e4552; border-radius:8px; padding:11px 13px; display:flex; flex-direction:column; gap:6px; }
  .bp-detail-head { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
  .bp-swatch-lg { width:26px; height:26px; border-radius:5px; border:1.5px solid #fff; flex-shrink:0; }
  .bp-mono { font:600 11.5px/1.35 ui-monospace, SFMono-Regular, Menlo, monospace; color:#bfe8da; }
  .bp-desc { font-size:12.5px; color:var(--ink); }
  .bp-kind { display:inline-block; margin-top:3px; padding:2px 7px; border-radius:4px; background:#172731; border:1px solid #304b5a; color:#7de6c4; font:600 11px/1.25 system-ui; }
  .bp-mat { font-size:12px; color:#c8d8e2; background:#142027; border-left:3px solid var(--accent); padding:6px 8px; border-radius:3px; }
  .bp-layers-box { display:flex; flex-direction:column; gap:5px; margin-top:2px; }
  .bp-layers-hdr { font:700 10.5px/1.1 system-ui; text-transform:uppercase; letter-spacing:.05em; color:var(--amber); }
  .bp-layer-row { display:grid; grid-template-columns: 20px 1fr; gap:8px; align-items:start; background:#0f181f; border:1px solid #22333f; border-radius:5px; padding:6px 8px; font-size:11.5px; }
  .bp-layer-sw { width:18px; height:18px; border-radius:3px; border:1px solid rgba(255,255,255,.8); margin-top:2px; }
  .bp-layer-top { display:flex; flex-wrap:wrap; gap:6px; align-items:baseline; }
  .bp-layer-part { font-weight:700; color:#f2f7fa; }
  .bp-layer-col { color:#ffd479; font-weight:600; }
  .bp-layer-hex { font:600 11px/1 ui-monospace, SFMono-Regular, Menlo, monospace; color:#8de8c8; }
  .bp-layer-mat { color:#d2e0e8; margin-top:2px; }
  .bp-layer-prof { color:#8ea8b8; font-size:11px; margin-top:1px; }
  .bp-subkind { font-size:11px; color:#8ba3b2; margin-top:2px; }
  .bp-table-scroll { overflow:auto; flex:1; border:1px solid var(--rule); border-radius:8px; background:var(--panel2); max-height:420px; }
  .bp-table { width:100%; border-collapse:collapse; font-size:12px; }
  .bp-table th { position:sticky; top:0; background:#142028; color:var(--amber); text-align:left; padding:7px 8px; font-size:11px; text-transform:uppercase; letter-spacing:.03em; border-bottom:1px solid var(--rule); z-index:2; }
  .bp-table td { padding:6px 8px; border-bottom:1px solid #1a2730; vertical-align:middle; }
  .bp-table tr { cursor:pointer; }
  .bp-table tbody tr:hover, .bp-table tbody tr.active { background:#1d303c; }
  .sw { width:16px; height:14px; border-radius:3px; border:1px solid rgba(255,255,255,.7); display:inline-block; vertical-align:middle; margin-right:5px; }

  /* 8x8 Full-Slice Aerial Navigator */
  .atlas-nav { display:grid; grid-template-columns: minmax(280px, 390px) 1fr; gap:14px; align-items:start; background:var(--panel2); border:1px solid var(--rule); border-radius:8px; padding:12px; }
  @media (max-width: 900px) { .atlas-nav { grid-template-columns: 1fr; } }
  .atlas-map-wrap { position:relative; width:100%; aspect-ratio:1/1; border:1px solid #355061; border-radius:6px; overflow:hidden; background:#090d10; }
  .atlas-map-wrap img { width:100%; height:100%; object-fit:cover; display:block; }
  .atlas-grid { position:absolute; inset:0; display:grid; grid-template-columns:repeat(8, 1fr); grid-template-rows:repeat(8, 1fr); }
  .atlas-cell { appearance:none; border:1px solid rgba(56,224,168,0.28); background:rgba(7,14,19,0.14); color:#eef6fa; padding:1px; cursor:pointer; display:flex; flex-direction:column; align-items:center; justify-content:center; font:700 9px/1.05 ui-monospace, SFMono-Regular, Menlo, monospace; text-shadow:0 1px 3px #000, 0 0 4px #000; transition:background .1s ease, border-color .1s ease; }
  .atlas-cell:hover { background:rgba(56,224,168,0.28); border-color:#56f0bd; z-index:2; }
  .atlas-cell.active { background:rgba(56,224,168,0.42); border:2px solid #56f0bd; color:#fff; z-index:3; box-shadow:inset 0 0 0 1px #061a12; }
  .atlas-cell .ac-cnt { font-size:8.5px; color:#ffd479; margin-top:1px; }
  .atlas-ctrl { display:flex; flex-direction:column; gap:10px; }
  .atlas-row { display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
  .atlas-select { background:#0c1419; color:var(--ink); border:1px solid var(--rule); border-radius:6px; padding:6px 9px; font:600 12px/1.2 system-ui; max-width:100%; }
  .atlas-info-box { background:#0e171d; border:1px solid #243846; border-radius:6px; padding:9px 11px; font-size:12px; color:#c8dae4; display:flex; flex-direction:column; gap:4px; }
  .atlas-grid-cards { display:grid; grid-template-columns:repeat(auto-fill, minmax(290px, 1fr)); gap:12px; }
  .atlas-card .thumb-btn { aspect-ratio:1580/1022; }

  .ortho-panel { background:var(--panel); border:1px solid var(--rule); border-radius:10px; padding:16px; margin-bottom:18px; display:flex; flex-direction:column; gap:14px; }
  .ortho-cards { display:grid; grid-template-columns:repeat(auto-fit, minmax(260px, 1fr)); gap:14px; }
  .coords { font-family:ui-monospace, SFMono-Regular, Menlo, monospace; font-size:12px; background:var(--panel2); border:1px solid var(--rule); border-radius:6px; padding:8px 10px; color:#bfe8da; }
  .places-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(230px, 1fr)); gap:10px; }
  .pcat { background:var(--panel2); border:1px solid var(--rule); border-radius:6px; padding:9px 11px; }
  .plabel { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.04em; color:var(--amber); margin-bottom:5px; }
  .pcat ul, .gaps ul { margin:0; padding-left:16px; font-size:12.5px; color:var(--ink); display:flex; flex-direction:column; gap:3px; }
  .gaps { background:#1b1612; border:1px solid #4c3621; border-radius:6px; padding:9px 11px; }
  .glabel { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.04em; color:#f0a443; margin-bottom:5px; }
  .gaps ul { color:#d8c9b8; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr)); gap:14px; }
  .card { background:var(--panel); border:1px solid var(--rule); border-radius:8px; overflow:hidden; display:flex; flex-direction:column; }
  .thumb-btn { position:relative; appearance:none; border:0; padding:0; background:#090d10; cursor:zoom-in; aspect-ratio:4/3; overflow:hidden; display:block; width:100%; }
  .thumb-btn img { width:100%; height:100%; object-fit:cover; display:block; transition:transform .18s ease; }
  .thumb-btn:hover img { transform:scale(1.03); }
  .date-tag { position:absolute; top:8px; right:8px; padding:3px 7px; border-radius:4px; font:700 11px/1.1 ui-monospace, SFMono-Regular, Menlo, monospace; letter-spacing:.02em; box-shadow:0 2px 6px rgba(0,0,0,.6); }
  .date-tag.date-recent { background:rgba(12, 46, 36, .92); color:#56f0bd; border:1px solid #2ab586; }
  .date-tag.date-older { background:rgba(46, 33, 15, .92); color:#f5bf6b; border:1px solid #8a6024; }
  .meta { padding:10px 12px; display:flex; flex-direction:column; gap:5px; }
  .meta-top { display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; }
  .lic { font-size:11px; font-weight:700; color:var(--accent); text-transform:uppercase; letter-spacing:.03em; }
  .date-inline { font:700 11px/1 ui-monospace, SFMono-Regular, Menlo, monospace; }
  .date-inline.date-recent { color:#56f0bd; }
  .date-inline.date-older { color:#f5bf6b; }
  .title { font-size:12.5px; color:var(--ink); display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
  .src { font-size:11.5px; color:var(--amber); text-decoration:none; align-self:flex-start; }
  .src:hover { text-decoration:underline; }
  .src-line { font-size:11px; color:var(--muted); }
  .mlo-switcher { background:var(--panel); border:1px solid var(--rule); border-radius:10px; padding:12px 14px; margin-bottom:18px; display:flex; flex-direction:column; gap:8px; }
  .mlo-sw-head { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; border-bottom:1px solid var(--rule); padding-bottom:8px; }
  .mlo-boro-row { display:grid; grid-template-columns: 112px 1fr; gap:8px; align-items:center; }
  @media (max-width: 720px) { .mlo-boro-row { grid-template-columns: 1fr; } }
  .mlo-boro-lbl { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.04em; color:var(--amber); }
  .mlo-boro-btns { display:flex; gap:6px; flex-wrap:wrap; }
  .mlo-btn { font-size:11.5px; padding:5px 9px; }
  .mlo-btn.pending { opacity:.55; border-style:dashed; }
  .mlo-cnt { font-family:ui-monospace, SFMono-Regular, Menlo, monospace; font-size:10px; opacity:.82; padding-left:3px; }
  .lb { position:fixed; inset:0; background:rgba(5,9,12,.92); display:none; align-items:center; justify-content:center; padding:20px; z-index:99; }
  .lb.open { display:flex; }
  .lb-card { background:var(--panel); border:1px solid var(--rule); border-radius:10px; max-width:94vw; max-height:94vh; padding:14px; display:flex; flex-direction:column; gap:10px; }
  .lb-head { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }
  .lb-card img { max-width:90vw; max-height:78vh; object-fit:contain; border-radius:6px; background:#090d10; }
</style>
</head>
<body>
<header>
  <div>
    <h1>${escHtml(slotMeta.short)} (${escHtml(slotId)}) — Full ${sliceW}&times;${sliceH}m 1:1 Zoomed Aerial Blueprint Atlas</h1>
    <div class="sub">${escHtml(data.location)} &middot; ${atlasTileCount} zoomed 6-inch tiles (${atlasFeatureCount} features)${blueprintFiles.length ? ` + ${blueprintFiles.length} Hero Close-Ups (${heroLabeledFeatures} features)` : ''} &middot; Saved in <code>builds/${escHtml(slotId)}/qa_refs/</code></div>
  </div>
  <div class="controls">
    <div class="filters">
      <button class="fbtn active" data-filter="all">All</button>
      <button class="fbtn" data-filter="blueprints">1:1 Interactive Studio (${atlasTileCount} Tiles${blueprintFiles.length ? ` + ${blueprintFiles.length} Hero` : ''})</button>
      ${atlasTileCount ? `<button class="fbtn" data-filter="atlas_gallery">All ${atlasTileCount} Labeled Sheets</button>` : ''}
      <button class="fbtn" data-filter="ortho">6-in Orthos (${orthoViews.length})</button>
      ${filterBtnsHtml}
    </div>
    ${groupDefs.length ? '<button class="fbtn recency" id="btn-recent" type="button" aria-pressed="false">2020–2026 Only</button>' : ''}
  </div>
</header>

<section class="mlo-switcher" aria-label="All 18 Wave-1 MLO Blueprint Selector">
  <div class="mlo-sw-head">
    <div>
      <strong style="font-size:13px;color:#f3f7fa;">All 18 Wave-1 MLO Blueprint Atlases</strong>
      <span class="cnt" style="margin-left:8px;">${builtCount} / 18 ready${masterInfo ? ` · ${masterInfo.total_tiles} zoomed tiles · ${masterInfo.total_labeled_features} total labeled features` : ''}</span>
    </div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;">
      <a class="fbtn" href="/housing-refs/" style="border-color:var(--amber);color:var(--amber);">All 52 Housing Projects Street Photos &rarr;</a>
      ${masterInfo ? '<a class="fbtn" href="/api/all-18-mlos-index" download="all_18_mlos_atlas_index.json">All 18 MLOs Master Index (.json)</a>' : ''}
      ${hasMasterBldgColors ? `<a class="fbtn active" href="/api/all-18-mlos-building-colors" download="all_18_mlos_building_colors_master.json">All 18 MLOs Building Colors (${masterInfo && masterInfo.total_uncapped_buildings ? masterInfo.total_uncapped_buildings : 'All'} Buildings .json)</a>` : ''}
    </div>
  </div>
  ${switcherHtml}
</section>

${(blueprintFiles.length || atlasTileCount) ? `
<section class="group" data-group="blueprints" id="bp-studio-section">
  <h2>A. 1:1 Blender Semantic Blueprint Studio — ${escHtml(slotMeta.short)} (${sliceW}m &times; ${sliceH}m, ${atlasTileCount} Zoomed 6-in Tiles) <span class="cnt">${totalLabeledFeatures} total labeled features · Outer&rarr;Inner Materials + Real Hex + Blender (E,N)</span></h2>
  <div class="bp-wrap">
    <div class="bp-bar">
      <div class="bp-tabs" id="bp-mode-tabs">
        ${atlasTileCount ? `<button class="fbtn active" id="bp-mode-atlas" type="button">Full ${sliceW}&times;${sliceH}m Slice Atlas (${atlasTileCount} Zoomed Tiles)</button>` : ''}
        ${blueprintFiles.length ? `<button class="fbtn${atlasTileCount ? '' : ' active'}" id="bp-mode-hero" type="button">Hero Close-Ups (${blueprintFiles.length} Zones)</button>` : ''}
      </div>
      <div class="bp-actions">
        <button class="fbtn active" id="bp-toggle-overlay" type="button">Labels: ON</button>
        <button class="fbtn" id="bp-view-baked" type="button">View Full Baked Sheet</button>
        <a class="fbtn" id="bp-dl-png" download>Download Baked Sheet</a>
        <a class="fbtn" id="bp-dl-json" download>Download Tile JSON</a>
        ${bldgColorsSummary ? `<a class="fbtn" href="${assetBase}/${escHtml(bldgColorsRel)}" download="${escHtml(slotId)}_building_colors.json">All ${bldgColorsSummary.total_buildings} Building Colors (.json)</a>` : ''}
        ${atlasTileCount ? `<a class="fbtn active" href="${assetBase}/${escHtml(mergedJsonRel)}" download="${escHtml(slotId)}_full_slice_complete.json">Full Merged JSON (All ${atlasTileCount} Tiles)</a>` : ''}
        ${atlasTileCount ? `<a class="fbtn" href="${assetBase}/${escHtml(geminiZipRel)}" download="${escHtml(slotId)}_full_slice_gemini_pack.zip">Download All ${atlasTileCount} Sheets + JSON (.zip)</a>` : ''}
      </div>
    </div>

    ${atlasTileCount ? `
    <div class="atlas-nav" id="atlas-nav-panel">
      <div class="atlas-map-wrap">
        <img src="${assetBase}/${escHtml(atlasIndex.overview_image)}" alt="Full ${sliceW}m x ${sliceH}m ${escHtml(slotId)} 6-inch overview">
        <div class="atlas-grid" id="atlas-grid"></div>
      </div>
      <div class="atlas-ctrl">
        <div class="atlas-row">
          <button class="fbtn" id="atlas-prev" type="button">&larr; Prev Tile</button>
          <select class="atlas-select" id="atlas-select" aria-label="Select map slice tile"></select>
          <button class="fbtn" id="atlas-next" type="button">Next Tile &rarr;</button>
        </div>
        <div class="atlas-info-box" id="atlas-tile-meta">
          <strong>Click any cell on the 8&times;8 map (R1C1–R8C8)</strong>
          <span>Each zoomed tile covers ~${Math.round(atlasIndex.tile_span_m || 70)}m &times; ${Math.round(atlasIndex.tile_span_m || 70)}m (with 4m seamless overlap) at 960&times;960 px native 6-inch NYS GIS 2024 resolution.</span>
        </div>
        <div>
          <div style="font-size:11px;font-weight:700;text-transform:uppercase;color:var(--amber);margin-bottom:5px;">Quick Landmark Jumps</div>
          <div class="atlas-row" id="atlas-quick-jumps">${quickJumpsHtml}</div>
        </div>
      </div>
    </div>` : ''}

    <div class="bp-tabs" id="bp-zone-tabs" style="display:none;"></div>
    <div class="bp-layers" id="bp-layers"></div>
    <div class="bp-stage">
      <div class="bp-canvas-box" id="bp-canvas-box">
        <img id="bp-img" alt="6-inch aerial blueprint">
        <svg id="bp-svg" viewBox="0 0 960 960" preserveAspectRatio="none"></svg>
      </div>
      <div class="bp-list-wrap">
        <div class="bp-detail" id="bp-detail">
          <div class="bp-mono">Click or hover any pin, polygon, or row below to inspect exact sampled Hex color, Outer &rarr; Inner material layers, Blender (East, North) meters, and GPS.</div>
        </div>
        <div class="bp-table-scroll">
          <table class="bp-table">
            <thead>
              <tr><th>ID</th><th>Sampled Color</th><th>Blender (E, N)</th><th>Labeled Feature</th></tr>
            </thead>
            <tbody id="bp-tbody"></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</section>` : ''}

${(bldgColorsSummary && hasBldgColorMap) ? `
<section class="group" data-group="blueprints" id="bldg-colors-section">
  <h2>A2. 100% Uncapped Per-House &amp; Per-Building Roof + Exterior Wall Color Blueprint — ${escHtml(slotMeta.short)} <span class="cnt">${bldgColorsSummary.total_buildings} buildings (zero cap) · ${bldgColorsSummary.street_photo_raycast} street-photo raycast · ${bldgColorsSummary.block_neighbor_propagation} block-propagated · ${bldgColorsSummary.pluto_nyc_architecture} MapPLUTO architecture</span></h2>
  <div class="bp-wrap" style="padding:14px;">
    <div class="bp-bar">
      <div style="font-size:12.5px;color:var(--muted);">
        Every single house &amp; building in <strong style="color:var(--ink);">${escHtml(slotId)}</strong> mapped with its exact <strong>2024 6-in aerial roof Hex</strong> + <strong>exterior facade wall Hex</strong> (from ${bldgColorsSummary.street_cameras_used} geolocated street views, OSM tags &amp; MapPLUTO records) + trim, ground-floor &amp; window tint Hexes.
      </div>
      <div class="bp-actions">
        <a class="fbtn active" href="${assetBase}/${escHtml(bldgColorsRel)}" download="${escHtml(slotId)}_building_colors.json">Download ${escHtml(slotId)} Building Colors (.json)</a>
        <a class="fbtn" href="${assetBase}/${escHtml(bldgColorMapRel)}" download="${escHtml(slotId)}_building_color_map.jpg">Download 1:1 Building Color Map (.jpg)</a>
      </div>
    </div>
    <button class="thumb-btn" type="button" style="width:100%;max-height:520px;border:1px solid var(--rule);border-radius:8px;overflow:hidden;background:#0a0f14;" data-src="${assetBase}/${escHtml(bldgColorMapRel)}" data-title="${escHtml(slotMeta.short)} (${escHtml(slotId)}) — 100% Per-Building Roof &amp; Facade Color Blueprint" data-lic="${bldgColorsSummary.total_buildings} Buildings · ${bldgColorsSummary.street_photo_raycast} Street-Photo Raycast · ${bldgColorsSummary.street_cameras_used} Street Cameras" data-date="2024 6-in NYS GIS + Street-Level Raycast" data-url="">
      <img src="${assetBase}/${escHtml(bldgColorMapRel)}" alt="${escHtml(slotId)} 100% Per-Building Color Map" style="width:100%;height:auto;max-height:520px;object-fit:contain;display:block;">
    </button>
  </div>
</section>` : ''}

${atlasTileCount ? `
<section class="group" data-group="atlas_gallery">
  <h2>B. Complete 8&times;8 Zoomed &amp; Labeled Map-Slice Contact Gallery — ${escHtml(slotMeta.short)} (All ${atlasTileCount} Tiles, R1C1–R8C8) <span class="cnt" data-cnt>${atlasTileCount} baked 1:1 sheets · ${atlasFeatureCount} features</span></h2>
  <div class="bp-wrap" style="padding:12px;">
    <div class="atlas-row" id="atlas-gallery-filters">
      <button class="fbtn active" type="button" data-gtag="all">All ${atlasTileCount} Tiles</button>
      <button class="fbtn" type="button" data-gtag="courts">Courts &amp; Playgrounds</button>
      <button class="fbtn" type="button" data-gtag="bldgs">Buildings &amp; Blocks</button>
      <button class="fbtn" type="button" data-gtag="lights">Streetlights</button>
      <button class="fbtn" type="button" data-gtag="rail">Rail &amp; Transit</button>
      <button class="fbtn" type="button" data-gtag="water">Waterfront &amp; Pools</button>
    </div>
    <div class="atlas-grid-cards" id="atlas-gallery-grid">${atlasGalleryCardsHtml}</div>
  </div>
</section>` : ''}

<section class="group" data-group="ortho">
  <h2>0. Official NYS GIS 6-Inch True Orthos — ${escHtml(slotMeta.short)} (${escHtml(slotId)}) <span class="cnt" data-cnt>${orthoViews.length} views · Public Domain</span></h2>
  <div class="ortho-panel">
    <div class="ortho-cards">${orthoCardsHtml}</div>
    <div class="coords">Exact ${escHtml(slotId)} Studio Origin: ${center[0]}, ${center[1]} (${sliceW} m &times; ${sliceH} m) &nbsp;|&nbsp; Bounds: S ${bbox.south} &ndash; N ${bbox.north}, W ${bbox.west} &ndash; E ${bbox.east}</div>
    ${placesListHtml ? `<div class="places-grid">${placesListHtml}</div>` : ''}
    ${gapsHtml}
  </div>
</section>

${sectionsHtml}

<div class="lb" id="lb">
  <div class="lb-card">
    <div class="lb-head">
      <div>
        <div class="lic" id="lb-lic"></div>
        <strong id="lb-title" style="font-size:14px;"></strong>
      </div>
      <div style="display:flex;gap:8px;align-items:center;">
        <a class="fbtn" id="lb-src" target="_blank" rel="noopener" style="text-decoration:none;">Source Page &#8599;</a>
        <button class="fbtn" id="lb-close" type="button">Close</button>
      </div>
    </div>
    <img id="lb-img" alt="">
  </div>
</div>

<script>
(() => {
  const SLOT_ID = ${JSON.stringify(slotId)};
  const ASSET_BASE = ${JSON.stringify(assetBase)};
  const BLUEPRINTS = ${blueprintPayloadJson};
  const ATLAS = ${atlasPayloadJson};
  let activeGroup = 'all';
  let recentOnly = false;
  const btns = Array.from(document.querySelectorAll('.fbtn[data-filter]'));
  const recentBtn = document.getElementById('btn-recent');
  const groups = Array.from(document.querySelectorAll('section.group'));

  function applyFilters() {
    groups.forEach(g => {
      const groupMatch = (activeGroup === 'all' || g.dataset.group === activeGroup);
      g.style.display = groupMatch ? '' : 'none';
      if (!groupMatch || g.dataset.group === 'blueprints' || g.dataset.group === 'atlas_gallery') return;
      const cards = Array.from(g.querySelectorAll('article.card'));
      let shown = 0;
      cards.forEach(c => {
        const yr = Number(c.dataset.year || 0);
        const ok = !recentOnly || yr >= 2020;
        c.style.display = ok ? '' : 'none';
        if (ok) shown++;
      });
      const cntEl = g.querySelector('[data-cnt]');
      if (cntEl) cntEl.textContent = shown + (g.dataset.group === 'ortho' ? ' views · Public Domain' : ' photos');
    });
  }

  btns.forEach(b => b.addEventListener('click', () => {
    activeGroup = b.dataset.filter;
    btns.forEach(x => x.classList.toggle('active', x === b));
    applyFilters();
  }));

  if (recentBtn) {
    recentBtn.addEventListener('click', () => {
      recentOnly = !recentOnly;
      recentBtn.classList.toggle('active', recentOnly);
      recentBtn.setAttribute('aria-pressed', String(recentOnly));
      applyFilters();
    });
  }

  const lb = document.getElementById('lb');
  const lbImg = document.getElementById('lb-img');
  const lbTitle = document.getElementById('lb-title');
  const lbLic = document.getElementById('lb-lic');
  const lbSrc = document.getElementById('lb-src');
  function openLightbox(src, title, metaLine, url) {
    lbImg.src = src;
    lbTitle.textContent = title;
    lbLic.textContent = metaLine;
    lbSrc.href = url || '#';
    lbSrc.style.display = url ? '' : 'none';
    lb.classList.add('open');
  }
  document.querySelectorAll('.thumb-btn').forEach(btn => btn.addEventListener('click', () => {
    openLightbox(btn.dataset.src, btn.dataset.title, 'Captured: ' + (btn.dataset.date || 'Unknown') + '  ·  ' + btn.dataset.lic, btn.dataset.url || '');
  }));
  document.getElementById('lb-close').addEventListener('click', () => lb.classList.remove('open'));
  lb.addEventListener('click', e => { if (e.target === lb) lb.classList.remove('open'); });

  // Interactive 1:1 Blueprint Studio (Full 64-Tile Atlas + optional Hero Zones)
  if (BLUEPRINTS.length || (ATLAS && ATLAS.tiles && ATLAS.tiles.length)) {
    let mode = (ATLAS && ATLAS.tiles && ATLAS.tiles.length) ? 'atlas' : 'hero';
    let heroIdx = 0;
    const defaultTileId = SLOT_ID === 'bx_rpt' ? 'R3C5' : 'R4C4';
    let atlasIdx = ATLAS && ATLAS.tiles ? Math.max(0, ATLAS.tiles.findIndex(t => t.tile_id === defaultTileId)) : 0;
    let currentBp = null;
    let showLabels = true;
    let activeCats = new Set();
    let selectedId = null;
    const tileCache = new Map();

    const modeAtlasBtn = document.getElementById('bp-mode-atlas');
    const modeHeroBtn = document.getElementById('bp-mode-hero');
    const atlasNavPanel = document.getElementById('atlas-nav-panel');
    const atlasGridEl = document.getElementById('atlas-grid');
    const atlasSelectEl = document.getElementById('atlas-select');
    const atlasPrevBtn = document.getElementById('atlas-prev');
    const atlasNextBtn = document.getElementById('atlas-next');
    const atlasMetaEl = document.getElementById('atlas-tile-meta');
    const tabsEl = document.getElementById('bp-zone-tabs');
    const layersEl = document.getElementById('bp-layers');
    const canvasBoxEl = document.getElementById('bp-canvas-box');
    const imgEl = document.getElementById('bp-img');
    const svgEl = document.getElementById('bp-svg');
    const tbodyEl = document.getElementById('bp-tbody');
    const detailEl = document.getElementById('bp-detail');
    const toggleBtn = document.getElementById('bp-toggle-overlay');
    const viewBakedBtn = document.getElementById('bp-view-baked');
    const dlPng = document.getElementById('bp-dl-png');
    const dlJson = document.getElementById('bp-dl-json');

    const NS = 'http://www.w3.org/2000/svg';
    function svgNode(tag, attrs) {
      const el = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, String(v));
      return el;
    }

    function selectItem(item) {
      selectedId = item ? item.id : null;
      svgEl.querySelectorAll('.bp-marker').forEach(g => {
        const isMe = g.dataset.id === selectedId;
        g.classList.toggle('hi', isMe);
        g.classList.toggle('dim', Boolean(selectedId) && !isMe);
      });
      tbodyEl.querySelectorAll('tr').forEach(tr => {
        tr.classList.toggle('active', tr.dataset.id === selectedId);
      });
      if (!item) return;
      const bxy = item.blender_xy_m || [0, 0];
      const gps = item.gps_latlon || [0, 0];
      const rgb = item.sampled_rgb || [128, 128, 128];
      const layers = Array.isArray(item.layers) ? item.layers : [];
      const layersHtml = layers.length ? (
        '<div class="bp-layers-box">' +
          '<div class="bp-layers-hdr">Outer &rarr; Inner / Bottom &rarr; Top Material Layers (' + layers.length + ')</div>' +
          layers.map(ly => {
            const pbr = ly.pbr || {};
            const pbrTxt = (pbr.roughness != null) ? (' · Roughness ' + pbr.roughness + ', Metallic ' + (pbr.metallic || 0)) : '';
            return '<div class="bp-layer-row">' +
              '<div class="bp-layer-sw" style="background:' + ly.hex + '"></div>' +
              '<div>' +
                '<div class="bp-layer-top">' +
                  '<span class="bp-layer-part">' + ly.part + '</span>' +
                  '<span class="bp-layer-col">' + ly.color_name + '</span>' +
                  '<span class="bp-layer-hex">' + ly.hex + '</span>' +
                '</div>' +
                '<div class="bp-layer-mat"><strong>Material:</strong> ' + ly.material + '</div>' +
                '<div class="bp-layer-prof"><strong>Height / Profile:</strong> ' + ly.profile + pbrTxt + '</div>' +
              '</div>' +
            '</div>';
          }).join('') +
        '</div>'
      ) : '';
      detailEl.innerHTML =
        '<div class="bp-detail-head">' +
          '<div class="bp-swatch-lg" style="background:' + item.sampled_hex + '"></div>' +
          '<div>' +
            '<div><strong style="color:' + item.cat_color + '">' + item.id + '</strong> &middot; <strong>' + item.name + '</strong></div>' +
            (item.surface_kind ? '<div class="bp-kind">' + item.surface_kind + '</div>' : '') +
            '<div class="bp-mono" style="margin-top:3px;">Primary Hex: ' + item.sampled_hex + ' (RGB ' + rgb.join(', ') + ') &nbsp;|&nbsp; Blender: (' + (bxy[0]>=0?'+':'') + bxy[0].toFixed(1) + 'm E, ' + (bxy[1]>=0?'+':'') + bxy[1].toFixed(1) + 'm N) &nbsp;|&nbsp; GPS: ' + gps[0].toFixed(6) + ', ' + gps[1].toFixed(6) + '</div>' +
          '</div>' +
        '</div>' +
        layersHtml +
        '<div class="bp-desc"><strong>Visual &amp; Spatial Notes:</strong> ' + item.color_desc + '</div>' +
        '<div class="bp-mat"><strong>1:1 Blender Build Spec:</strong> ' + item.material + '</div>';
    }

    function renderBlueprint(z, jsonRelPath) {
      currentBp = z;
      selectedId = null;
      const w = z.width || 1000;
      const h = z.height || 800;
      canvasBoxEl.style.aspectRatio = w + '/' + h;
      svgEl.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
      imgEl.src = ASSET_BASE + '/' + z.source_image;

      const bakedUrl = ASSET_BASE + '/' + z.annotated_png;
      const jsonUrl = ASSET_BASE + '/' + jsonRelPath;
      const ext = z.annotated_png.endsWith('.jpg') ? '.jpg' : '.png';
      dlPng.href = bakedUrl;
      dlPng.download = SLOT_ID + '_' + z.zone_id + '_labeled' + ext;
      dlJson.href = jsonUrl;
      dlJson.download = SLOT_ID + '_' + z.zone_id + '_blueprint.json';
      viewBakedBtn.onclick = () => openLightbox(bakedUrl, z.title + ' — Baked 1:1 Blueprint Sheet', z.captured_date + '  ·  ' + z.item_count + ' Labeled Features', '');

      activeCats = new Set(Object.keys(z.categories || {}));
      layersEl.innerHTML = '';
      const presentCats = new Set((z.items || []).map(it => it.cat));
      Object.entries(z.categories || {}).forEach(([ck, cv]) => {
        if (!presentCats.has(ck)) return;
        const cnt = z.items.filter(it => it.cat === ck).length;
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = 'lchip on';
        chip.innerHTML = '<span class="ldot" style="background:' + cv.color + '"></span>' + cv.label + ' (' + cnt + ')';
        chip.onclick = () => {
          if (activeCats.has(ck)) activeCats.delete(ck); else activeCats.add(ck);
          renderOverlayAndTable();
          chip.classList.toggle('on', activeCats.has(ck));
        };
        layersEl.appendChild(chip);
      });

      renderOverlayAndTable();
      if (z.items && z.items.length) selectItem(z.items[0]);
    }

    function renderOverlayAndTable() {
      const z = currentBp;
      if (!z) return;
      const w = z.width || 1000;
      svgEl.innerHTML = '';
      svgEl.style.display = showLabels ? '' : 'none';
      tbodyEl.innerHTML = '';
      const visible = (z.items || []).filter(it => activeCats.has(it.cat));

      visible.forEach(it => {
        const g = svgNode('g', { class: 'bp-marker', 'data-id': it.id });
        if (it.poly && it.poly.length) {
          g.appendChild(svgNode('polygon', {
            points: it.poly.map(p => p.join(',')).join(' '),
            fill: it.cat_color, 'fill-opacity': '0.14',
            stroke: it.cat_color, 'stroke-width': '2.2'
          }));
        }
        if (it.line && it.line.length) {
          g.appendChild(svgNode('polyline', {
            points: it.line.map(p => p.join(',')).join(' '),
            fill: 'none', stroke: it.cat_color, 'stroke-width': '2.8', 'stroke-linecap': 'round'
          }));
        }
        if (it.points && it.points.length) {
          it.points.forEach(pt => {
            g.appendChild(svgNode('circle', { cx: pt[0], cy: pt[1], r: 3.4, fill: it.cat_color, stroke: '#000', 'stroke-width': '1' }));
          });
        }
        const [x, y] = it.xy;
        const swatches = [];
        (it.layers || []).slice(0, 2).forEach(ly => { if (ly.hex && !swatches.includes(ly.hex)) swatches.push(ly.hex); });
        if (!swatches.length) swatches.push(it.sampled_hex);
        const pillW = it.pill_box ? it.pill_box[2] : (swatches.length > 1 ? 54 : 43);
        const pillH = it.pill_box ? it.pill_box[3] : 18;
        let bx, by;
        if (it.pill_box) {
          bx = it.pill_box[0];
          by = it.pill_box[1];
          const dist = Math.hypot((bx + pillW * 0.5) - x, (by + pillH * 0.5) - y);
          if (dist > pillW * 0.65) {
            g.appendChild(svgNode('line', { x1: x, y1: y, x2: bx + pillW * 0.5, y2: by + pillH * 0.5, stroke: it.cat_color, 'stroke-opacity': '0.75', 'stroke-width': '1.2' }));
          }
        } else {
          bx = (it.pill_dir === 'left') ? (x - pillW - 7) : (x + 7);
          by = y - 15;
          if (bx + pillW > w - 4) bx = x - pillW - 7;
          if (bx < 4) bx = x + 7;
          if (by < 4) by = y + 5;
        }
        g.appendChild(svgNode('circle', { cx: x, cy: y, r: 4.5, fill: it.cat_color, stroke: '#000', 'stroke-width': '1.5' }));
        g.appendChild(svgNode('rect', { class: 'pill', x: bx, y: by, width: pillW, height: pillH, rx: 3.5, fill: 'rgba(9,14,18,0.92)', stroke: it.cat_color, 'stroke-width': '1.5' }));
        let sx = bx + 3.5;
        swatches.forEach(sh => {
          g.appendChild(svgNode('rect', { x: sx, y: by + 3.5, width: 9.5, height: 11, rx: 1.5, fill: sh, stroke: '#fff', 'stroke-width': '0.8' }));
          sx += 11;
        });
        const txt = svgNode('text', { x: sx + 2, y: by + 13, fill: '#fff', 'font-family': 'ui-monospace, monospace', 'font-size': '10.5', 'font-weight': '700' });
        txt.textContent = it.id;
        g.appendChild(txt);
        g.addEventListener('mouseenter', () => selectItem(it));
        g.addEventListener('click', () => selectItem(it));
        svgEl.appendChild(g);

        const tr = document.createElement('tr');
        tr.dataset.id = it.id;
        const bxy = it.blender_xy_m || [0, 0];
        const swHtml = swatches.map(sh => '<span class="sw" style="background:' + sh + '"></span>').join('');
        tr.innerHTML =
          '<td><strong style="color:' + it.cat_color + ';font-family:ui-monospace,monospace">' + it.id + '</strong></td>' +
          '<td style="white-space:nowrap;font-family:ui-monospace,monospace">' + swHtml + swatches[0] + '</td>' +
          '<td style="white-space:nowrap;font-family:ui-monospace,monospace;color:#7ce8c3">' + (bxy[0]>=0?'+':'') + bxy[0].toFixed(1) + ', ' + (bxy[1]>=0?'+':'') + bxy[1].toFixed(1) + 'm</td>' +
          '<td><div>' + it.name + '</div>' + (it.surface_kind ? '<div class="bp-subkind">' + it.surface_kind + '</div>' : '') + '</td>';
        tr.addEventListener('mouseenter', () => selectItem(it));
        tr.addEventListener('click', () => selectItem(it));
        tbodyEl.appendChild(tr);
      });
    }

    async function loadAtlasTile(idx) {
      if (!ATLAS || !ATLAS.tiles || !ATLAS.tiles.length) return;
      atlasIdx = (idx + ATLAS.tiles.length) % ATLAS.tiles.length;
      const meta = ATLAS.tiles[atlasIdx];
      if (atlasSelectEl) atlasSelectEl.value = String(atlasIdx);
      if (atlasGridEl) {
        atlasGridEl.querySelectorAll('.atlas-cell').forEach((c, i) => c.classList.toggle('active', i === atlasIdx));
      }
      if (atlasMetaEl) {
        atlasMetaEl.innerHTML =
          '<strong>Active Tile: ' + meta.tile_id + ' — ' + meta.short_label + ' (' + meta.item_count + ' Labeled Features)</strong>' +
          '<div class="bp-mono">Blender Bounds: E [' + meta.nu_bounds_m[0] + 'm .. ' + meta.nu_bounds_m[2] + 'm], N [' + meta.nu_bounds_m[1] + 'm .. ' + meta.nu_bounds_m[3] + 'm] &nbsp;|&nbsp; 960&times;960 px 6-in NYS GIS 2024</div>';
      }
      let bp = tileCache.get(meta.tile_id);
      if (!bp) {
        detailEl.innerHTML = '<div class="bp-mono">Loading 1:1 blueprint for ' + meta.tile_id + '...</div>';
        const resp = await fetch(ASSET_BASE + '/' + meta.blueprint_json);
        bp = await resp.json();
        tileCache.set(meta.tile_id, bp);
      }
      renderBlueprint(bp, meta.blueprint_json);
    }

    function renderHeroTabs() {
      tabsEl.innerHTML = '';
      BLUEPRINTS.forEach((bp, i) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'fbtn' + (i === heroIdx ? ' active' : '');
        b.textContent = (i === 0 ? 'Zone A: Two Courts & North Plaza' : 'Zone B: Courtyard, Playgrounds & Deck') + ' (' + bp.item_count + ')';
        b.onclick = () => { heroIdx = i; renderHeroTabs(); renderBlueprint(BLUEPRINTS[i], 'annotated/' + BLUEPRINTS[i].zone_id + '_blueprint.json'); };
        tabsEl.appendChild(b);
      });
    }

    function setMode(nextMode) {
      mode = nextMode;
      if (modeAtlasBtn) modeAtlasBtn.classList.toggle('active', mode === 'atlas');
      if (modeHeroBtn) modeHeroBtn.classList.toggle('active', mode === 'hero');
      if (atlasNavPanel) atlasNavPanel.style.display = (mode === 'atlas') ? '' : 'none';
      if (tabsEl) tabsEl.style.display = (mode === 'hero') ? '' : 'none';
      if (mode === 'atlas') {
        loadAtlasTile(atlasIdx);
      } else if (BLUEPRINTS.length) {
        renderHeroTabs();
        renderBlueprint(BLUEPRINTS[heroIdx], 'annotated/' + BLUEPRINTS[heroIdx].zone_id + '_blueprint.json');
      }
    }

    if (ATLAS && ATLAS.tiles && atlasGridEl && atlasSelectEl) {
      ATLAS.tiles.forEach((t, i) => {
        const cell = document.createElement('button');
        cell.type = 'button';
        cell.className = 'atlas-cell';
        cell.title = t.tile_id + ' · ' + t.short_label + ' (' + t.item_count + ' features)';
        cell.innerHTML = '<span>' + t.tile_id + '</span><span class="ac-cnt">' + t.item_count + '</span>';
        cell.onclick = () => loadAtlasTile(i);
        atlasGridEl.appendChild(cell);

        const opt = document.createElement('option');
        opt.value = String(i);
        opt.textContent = t.tile_id + ' — ' + t.short_label + ' (' + t.item_count + ' features)';
        atlasSelectEl.appendChild(opt);
      });
      atlasSelectEl.addEventListener('change', () => loadAtlasTile(Number(atlasSelectEl.value)));
      atlasPrevBtn.addEventListener('click', () => loadAtlasTile(atlasIdx - 1));
      atlasNextBtn.addEventListener('click', () => loadAtlasTile(atlasIdx + 1));
      document.querySelectorAll('#atlas-quick-jumps [data-jump]').forEach(btn => {
        btn.addEventListener('click', () => {
          const i = ATLAS.tiles.findIndex(t => t.tile_id === btn.dataset.jump);
          if (i >= 0) loadAtlasTile(i);
        });
      });
      document.querySelectorAll('.atlas-inspect-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const i = ATLAS.tiles.findIndex(t => t.tile_id === btn.dataset.tileId);
          if (i >= 0) {
            setMode('atlas');
            loadAtlasTile(i);
            const sec = document.getElementById('bp-studio-section');
            if (sec) sec.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }
        });
      });
      // Gallery filter buttons
      const gBtns = Array.from(document.querySelectorAll('#atlas-gallery-filters [data-gtag]'));
      const gCards = Array.from(document.querySelectorAll('#atlas-gallery-grid .atlas-card'));
      gBtns.forEach(b => b.addEventListener('click', () => {
        const tag = b.dataset.gtag;
        gBtns.forEach(x => x.classList.toggle('active', x === b));
        let shown = 0;
        gCards.forEach(c => {
          const ok = tag === 'all' || (c.dataset.tags || '').split(' ').includes(tag);
          c.style.display = ok ? '' : 'none';
          if (ok) shown++;
        });
        const cntEl = document.querySelector('section[data-group="atlas_gallery"] [data-cnt]');
        if (cntEl) cntEl.textContent = shown + ' baked 1:1 sheets';
      }));
    }

    if (modeAtlasBtn) modeAtlasBtn.addEventListener('click', () => setMode('atlas'));
    if (modeHeroBtn) modeHeroBtn.addEventListener('click', () => setMode('hero'));

    toggleBtn.addEventListener('click', () => {
      showLabels = !showLabels;
      toggleBtn.textContent = showLabels ? 'Labels: ON' : 'Labels: OFF (Raw)';
      toggleBtn.classList.toggle('active', showLabels);
      svgEl.style.display = showLabels ? '' : 'none';
    });

    setMode(mode);
  }
})();
</script>
</body>
</html>`;
}

function renderHousingProjectsGalleryHtml() {
  const indexPath = path.join(__dirname, 'builds', 'all_housing_projects_refs_index.json');
  if (!fs.existsSync(indexPath)) {
    return '<!doctype html><html><body style="background:#0c1216;color:#e8eff2;font:14px system-ui;padding:24px;"><h2>Housing project reference photos are still harvesting...</h2></body></html>';
  }
  const data = JSON.parse(fs.readFileSync(indexPath, 'utf8'));
  const summary = data.summary || {};
  const projects = data.projects || [];
  const waveLabels = {
    wave1: 'Wave 1 MLO',
    wave2: 'Wave 2 MLO',
    map_project: 'Map Housing Project',
  };

  const cardsHtml = projects.map((p) => {
    const waveLbl = waveLabels[p.wave] || p.wave;
    const photos = p.photos || [];
    const thumbsHtml = photos.map((ph) => {
      const url = '/housing-refs-assets/' + p.id + '/' + encodeURIComponent(ph.file);
      const isOrtho = ph.view_type === 'aerial_context';
      const badge = isOrtho ? '2024 6-in Ortho' : (ph.view_type === 'architectural_hero' ? 'Architectural Hero' : 'Street / Entrance');
      return `<button class="ph-btn${isOrtho ? ' ortho' : ''}" type="button"
        data-src="${escHtml(url)}"
        data-title="${escHtml(p.name)} — ${escHtml(ph.title)}"
        data-lic="${escHtml(ph.license)} · ${escHtml(ph.source)}"
        data-author="${escHtml(ph.author || '')}"
        data-date="${escHtml(ph.captured_date || '')}"
        data-cap="${escHtml(ph.caption || '')}"
        data-url="${escHtml(ph.source_url || '')}">
        <img src="${escHtml(url)}" alt="${escHtml(ph.title)}" loading="lazy">
        <span class="ph-tag">${escHtml(badge)}</span>
        <span class="ph-lic">${escHtml(ph.license)}</span>
      </button>`;
    }).join('');

    const slotLink = p.wave === 'wave1' && p.slot_id
      ? `<a class="fbtn" href="/qa-refs/?slot=${escHtml(p.slot_id)}" style="padding:4px 8px;font-size:11px;">Open 1:1 Atlas &rarr;</a>`
      : '';

    return `<article class="proj-card" data-boro="${escHtml(p.borough)}" data-wave="${escHtml(p.wave)}" data-search="${escHtml((p.name + ' ' + p.short + ' ' + p.id + ' ' + p.borough).toLowerCase())}">
      <div class="proj-head">
        <div>
          <div class="proj-title">${escHtml(p.name)} <span class="proj-id">${escHtml(p.id)}</span></div>
          <div class="proj-sub">${escHtml(p.borough)} &middot; <span class="wave-badge wave-${escHtml(p.wave)}">${escHtml(waveLbl)}</span> &middot; ${escHtml(p.archetype)} &middot; GPS ${Number(p.lat).toFixed(5)}, ${Number(p.lon).toFixed(5)}</div>
        </div>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
          <span class="cnt">${p.ground_photo_count} ground + ${p.has_ortho ? '1 ortho' : '0 ortho'}</span>
          ${slotLink}
        </div>
      </div>
      <div class="ph-strip">${thumbsHtml}</div>
    </article>`;
  }).join('');

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>All ${projects.length} NYC Housing Projects &amp; MLOs — Commercial-Free Street &amp; Entrance Photos</title>
<style>
  :root { --bg:#0c1216; --panel:#151e24; --panel2:#10181d; --rule:#263540; --ink:#e9f0f4; --muted:#8ea1ad; --accent:#38e0a8; --amber:#f0a443; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:14px/1.45 system-ui,-apple-system,sans-serif; padding:18px 22px 64px; }
  header { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-end; gap:12px; border-bottom:1px solid var(--rule); padding-bottom:14px; margin-bottom:16px; }
  h1 { margin:0; font-size:20px; }
  .sub { color:var(--muted); font-size:12.5px; margin-top:4px; max-width:920px; }
  .bar { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:16px; background:var(--panel); border:1px solid var(--rule); border-radius:10px; padding:10px 12px; }
  .fbtn { appearance:none; border:1px solid var(--rule); background:var(--panel2); color:var(--ink); padding:6px 10px; border-radius:6px; font:600 12px/1 system-ui; cursor:pointer; text-decoration:none; display:inline-flex; align-items:center; gap:5px; }
  .fbtn:hover { border-color:var(--accent); }
  .fbtn.active { background:var(--accent); color:#061a12; border-color:var(--accent); }
  .search { background:#0b1115; color:var(--ink); border:1px solid var(--rule); border-radius:6px; padding:6px 10px; font:13px system-ui; min-width:220px; }
  .cnt { font-size:12px; color:var(--accent); font-weight:600; }
  .policy { background:#111d24; border:1px solid #284654; border-left:3px solid var(--accent); border-radius:6px; padding:9px 12px; font-size:12px; color:#c8dae4; margin-bottom:16px; }
  .proj-list { display:flex; flex-direction:column; gap:14px; }
  .proj-card { background:var(--panel); border:1px solid var(--rule); border-radius:10px; padding:12px 14px; display:flex; flex-direction:column; gap:10px; }
  .proj-card.hidden { display:none; }
  .proj-head { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; }
  .proj-title { font-size:15px; font-weight:700; color:#f3f7fa; }
  .proj-id { font:600 11px ui-monospace,SFMono-Regular,Menlo,monospace; color:var(--muted); margin-left:6px; }
  .proj-sub { font-size:12px; color:var(--muted); margin-top:2px; }
  .wave-badge { font-weight:700; font-size:11px; padding:1px 6px; border-radius:4px; }
  .wave-wave1 { background:#10382c; color:#56f0bd; border:1px solid #268c6a; }
  .wave-wave2 { background:#2f2412; color:#f5bf6b; border:1px solid #8a6024; }
  .wave-map_project { background:#172736; color:#7cc6ff; border:1px solid #2f5e85; }
  .ph-strip { display:grid; grid-template-columns:repeat(auto-fill, minmax(210px, 1fr)); gap:10px; }
  .ph-btn { position:relative; appearance:none; border:1px solid var(--rule); border-radius:7px; overflow:hidden; padding:0; background:#090d10; cursor:zoom-in; aspect-ratio:4/3; display:block; width:100%; }
  .ph-btn img { width:100%; height:100%; object-fit:cover; display:block; transition:transform .16s ease; }
  .ph-btn:hover { border-color:var(--accent); }
  .ph-btn:hover img { transform:scale(1.03); }
  .ph-tag { position:absolute; top:6px; left:6px; background:rgba(8,14,19,.88); color:#e9f0f4; border:1px solid #355061; border-radius:4px; padding:2px 6px; font:700 10px/1.1 system-ui; }
  .ph-btn.ortho .ph-tag { color:#f5bf6b; border-color:#8a6024; }
  .ph-lic { position:absolute; bottom:6px; right:6px; background:rgba(10,36,28,.9); color:#56f0bd; border:1px solid #2ab586; border-radius:4px; padding:2px 6px; font:700 10px/1.1 ui-monospace,SFMono-Regular,Menlo,monospace; }
  .lb { position:fixed; inset:0; background:rgba(5,9,12,.92); display:none; align-items:center; justify-content:center; padding:18px; z-index:99; }
  .lb.open { display:flex; }
  .lb-card { background:var(--panel); border:1px solid var(--rule); border-radius:10px; max-width:94vw; max-height:94vh; padding:14px; display:flex; flex-direction:column; gap:10px; }
  .lb-head { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }
  .lb-card img { max-width:90vw; max-height:74vh; object-fit:contain; border-radius:6px; background:#090d10; }
</style>
</head>
<body>
<header>
  <div>
    <h1>All ${projects.length} NYC Housing Projects &amp; MLOs — Commercial-Free Street, Entrance &amp; Facade Reference</h1>
    <div class="sub">${summary.projects_with_ground_photos || projects.length}/${projects.length} projects with ground-level photos &middot; ${summary.total_ground_photos || 0} commercial-free ground photos (Wikimedia Commons, Panoramax, KartaView) + ${projects.length} Public Domain 2024 6-in NYS GIS campus orthos = ${summary.total_photos || 0} verified images.</div>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;">
    <a class="fbtn" href="/qa-refs/">&larr; Back to 18 MLO Atlases</a>
    <a class="fbtn active" href="/api/all-housing-projects-refs" download="all_housing_projects_refs_index.json">Download All ${projects.length} Projects Index (.json)</a>
  </div>
</header>

<div class="policy">
  <strong>100% Commercial-Safe Open Licenses ONLY:</strong> Public Domain, CC0, CC BY, CC BY-SA, and Etalab (zero NC/ND/All-Rights-Reserved). Saved locally under <code>builds/housing_project_refs/</code> as Layer 0 visual QA reference for building entrances, brick colors, lobby canopies, ramps, iron fences, and courtyard details. All real agency/project signs must use Clean-IP lore-safe names when modeled in Blender.
</div>

<div class="bar">
  <input class="search" id="proj-search" type="search" placeholder="Search housing project or MLO...">
  <span style="color:var(--muted);font-size:11px;font-weight:700;text-transform:uppercase;">Borough:</span>
  <button class="fbtn active" data-boro="all">All (${projects.length})</button>
  <button class="fbtn" data-boro="Bronx">Bronx</button>
  <button class="fbtn" data-boro="Manhattan">Manhattan</button>
  <button class="fbtn" data-boro="Brooklyn">Brooklyn</button>
  <button class="fbtn" data-boro="Queens">Queens</button>
  <button class="fbtn" data-boro="Staten Island">Staten Island</button>
  <span style="color:var(--muted);font-size:11px;font-weight:700;text-transform:uppercase;margin-left:6px;">Group:</span>
  <button class="fbtn active" data-wave="all">All</button>
  <button class="fbtn" data-wave="wave1">Wave 1 MLOs (${summary.wave1_mlos || 18})</button>
  <button class="fbtn" data-wave="wave2">Wave 2 MLOs (${summary.wave2_mlos || 16})</button>
  <button class="fbtn" data-wave="map_project">Map Projects (${summary.additional_map_projects || 18})</button>
  <span class="cnt" id="vis-cnt" style="margin-left:auto;">Showing ${projects.length} / ${projects.length}</span>
</div>

<section class="proj-list" id="proj-list">${cardsHtml}</section>

<div class="lb" id="lb">
  <div class="lb-card">
    <div class="lb-head">
      <div>
        <strong id="lb-title"></strong>
        <div class="proj-sub" id="lb-meta"></div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;">
        <a class="fbtn" id="lb-src" target="_blank" rel="noopener">Source &amp; License &#8599;</a>
        <a class="fbtn" id="lb-dl" download>Download JPG</a>
        <button class="fbtn" id="lb-close" type="button">Close</button>
      </div>
    </div>
    <img id="lb-img" alt="">
  </div>
</div>

<script>
(() => {
  let activeBoro = 'all';
  let activeWave = 'all';
  const searchEl = document.getElementById('proj-search');
  const cards = Array.from(document.querySelectorAll('.proj-card'));
  const visCnt = document.getElementById('vis-cnt');

  function applyFilters() {
    const q = (searchEl.value || '').trim().toLowerCase();
    let shown = 0;
    cards.forEach(c => {
      const okB = activeBoro === 'all' || c.dataset.boro === activeBoro;
      const okW = activeWave === 'all' || c.dataset.wave === activeWave;
      const okQ = !q || (c.dataset.search || '').includes(q);
      const vis = okB && okW && okQ;
      c.classList.toggle('hidden', !vis);
      if (vis) shown++;
    });
    visCnt.textContent = 'Showing ' + shown + ' / ' + cards.length;
  }

  document.querySelectorAll('[data-boro]').forEach(btn => btn.addEventListener('click', () => {
    activeBoro = btn.dataset.boro;
    document.querySelectorAll('[data-boro]').forEach(b => b.classList.toggle('active', b === btn));
    applyFilters();
  }));
  document.querySelectorAll('[data-wave]').forEach(btn => btn.addEventListener('click', () => {
    activeWave = btn.dataset.wave;
    document.querySelectorAll('[data-wave]').forEach(b => b.classList.toggle('active', b === btn));
    applyFilters();
  }));
  searchEl.addEventListener('input', applyFilters);

  const lb = document.getElementById('lb');
  const lbImg = document.getElementById('lb-img');
  const lbTitle = document.getElementById('lb-title');
  const lbMeta = document.getElementById('lb-meta');
  const lbSrc = document.getElementById('lb-src');
  const lbDl = document.getElementById('lb-dl');
  document.querySelectorAll('.ph-btn').forEach(btn => btn.addEventListener('click', () => {
    lbImg.src = btn.dataset.src;
    lbTitle.textContent = btn.dataset.title || '';
    lbMeta.textContent = [btn.dataset.lic, btn.dataset.author, btn.dataset.date, btn.dataset.cap].filter(Boolean).join(' · ');
    lbDl.href = btn.dataset.src;
    if (btn.dataset.url) { lbSrc.href = btn.dataset.url; lbSrc.style.display = ''; } else { lbSrc.style.display = 'none'; }
    lb.classList.add('open');
  }));
  document.getElementById('lb-close').addEventListener('click', () => lb.classList.remove('open'));
  lb.addEventListener('click', e => { if (e.target === lb) lb.classList.remove('open'); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') lb.classList.remove('open'); });
})();
</script>
</body>
</html>`;
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
  const pathname = decodeURIComponent(url.pathname);

  if (pathname === '/' || pathname === '/index.html') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(renderShellHtml());
    return;
  }

  if (pathname === '/compare') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(renderCompareHtml());
    return;
  }

  if (pathname === '/before-screenshot') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(renderSingleShotHtml('before'));
    return;
  }

  if (pathname === '/after-screenshot') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(renderSingleShotHtml('after'));
    return;
  }

  if (pathname === '/api/slots') {
    serveFile(res, path.join(__dirname, 'config', 'slots_manifest.json'));
    return;
  }

  if (pathname === '/api/master-ir/bx_rpt') {
    serveFile(res, path.join(__dirname, 'preview', 'master_ir', 'bx_rpt_slice', 'vertical_slice_summary.json'));
    return;
  }

  if (pathname === '/api/status') {
    const status = {
      beforeReady: fs.existsSync(path.join(__dirname, 'preview', 'before', 'city-base.json')),
      afterReady: fs.existsSync(path.join(__dirname, 'preview', 'after', 'city-base.json')),
      masterIrReady: fs.existsSync(path.join(__dirname, 'preview', 'master_ir', 'bx_rpt_slice', 'base_world', 'bx_rpt_base_hd.glb')),
      beforeScreenshot: fs.existsSync(path.join(__dirname, 'preview', 'screenshots', 'before_map.png')),
      afterScreenshot: fs.existsSync(path.join(__dirname, 'preview', 'screenshots', 'after_map.png')),
      slotsManifest: fs.existsSync(path.join(__dirname, 'config', 'slots_manifest.json')),
    };
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify(status));
    return;
  }

  if (pathname.startsWith('/screenshots/')) {
    const rel = path.basename(pathname);
    serveFile(res, path.join(__dirname, 'preview', 'screenshots', rel));
    return;
  }

  if (pathname === '/before' || pathname === '/before/' || pathname === '/before/index.html') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(loadPreviewHtml('before'));
    return;
  }

  if (pathname.startsWith('/before/')) {
    const rel = path.basename(pathname);
    serveFile(res, path.join(__dirname, 'preview', 'before', rel));
    return;
  }

  if (pathname === '/after' || pathname === '/after/' || pathname === '/after/index.html') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(loadPreviewHtml('after'));
    return;
  }

  if (pathname.startsWith('/after/')) {
    const rel = path.basename(pathname);
    serveFile(res, path.join(__dirname, 'preview', 'after', rel));
    return;
  }

  if (pathname === '/master-ir' || pathname === '/master-ir/' || pathname === '/master-ir/index.html') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(loadPreviewHtml('master-ir'));
    return;
  }

  if (pathname === '/api/all-18-mlos-index') {
    serveFile(res, path.join(__dirname, 'builds', 'all_18_mlos_atlas_index.json'));
    return;
  }

  if (pathname === '/api/all-18-mlos-building-colors') {
    serveFile(res, path.join(__dirname, 'builds', 'all_18_mlos_building_colors_master.json'));
    return;
  }

  if (pathname === '/api/all-housing-projects-refs') {
    serveFile(res, path.join(__dirname, 'builds', 'all_housing_projects_refs_index.json'));
    return;
  }

  if (pathname === '/housing-refs' || pathname === '/housing-refs/' || pathname === '/housing-refs/index.html') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(renderHousingProjectsGalleryHtml());
    return;
  }

  if (pathname.startsWith('/housing-refs-assets/')) {
    const rel = pathname.slice('/housing-refs-assets/'.length);
    const rootDir = path.resolve(__dirname, 'builds', 'housing_project_refs');
    const target = path.resolve(rootDir, rel);
    if (!target.startsWith(rootDir + path.sep)) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      return;
    }
    serveFile(res, target);
    return;
  }

  if (pathname === '/qa-refs' || pathname === '/qa-refs/' || pathname === '/qa-refs/index.html') {
    const slotParam = url.searchParams.get('slot') || 'bx_rpt';
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' });
    res.end(renderQaRefsGalleryHtml(slotParam));
    return;
  }

  if (pathname.startsWith('/qa-refs-assets/')) {
    const rel = pathname.slice('/qa-refs-assets/'.length);
    const parts = rel.split('/');
    let slotId = 'bx_rpt';
    let subRel = rel;
    if (parts.length > 1 && VALID_MLO_SLOTS.has(parts[0])) {
      slotId = parts[0];
      subRel = parts.slice(1).join('/');
    }
    const rootDir = path.resolve(__dirname, 'builds', slotId, 'qa_refs');
    const target = path.resolve(rootDir, subRel);
    if (!target.startsWith(rootDir + path.sep)) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      return;
    }
    serveFile(res, target);
    return;
  }

  if (pathname.startsWith('/master-ir-assets/')) {
    const rel = pathname.slice('/master-ir-assets/'.length);
    const rootDir = path.resolve(__dirname, 'preview', 'master_ir');
    const target = path.resolve(rootDir, rel);
    if (!target.startsWith(rootDir + path.sep)) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      return;
    }
    serveFile(res, target);
    return;
  }

  // Fallback for direct /city-*.json requests
  if (pathname.startsWith('/city-') && pathname.endsWith('.json')) {
    const rel = path.basename(pathname);
    const afterCandidate = path.join(__dirname, 'preview', 'after', rel);
    serveFile(res, fs.existsSync(afterCandidate) ? afterCandidate : path.join(__dirname, 'preview', rel));
    return;
  }

  res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
  res.end('Not found');
});

server.listen(PORT, HOST, () => {
  console.log(`NYC Map Preview server listening at http://${HOST}:${PORT}`);
});
