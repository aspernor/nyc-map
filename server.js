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
      <button class="tab" role="tab" data-tab="before-3d" aria-selected="${hasAfter ? 'false' : 'true'}">1. Before (Original 3D)</button>
      <button class="tab" role="tab" data-tab="before-shot" aria-selected="false">2. Before Screenshot${hasBeforePng ? '' : ' (pending)'}</button>
      <button class="tab after-tab" role="tab" data-tab="after-3d" aria-selected="${hasAfter ? 'true' : 'false'}">3. After (v2 Compressed + Slots 3D)</button>
      <button class="tab after-tab" role="tab" data-tab="after-shot" aria-selected="false">4. After Screenshot${hasAfterPng ? '' : ' (pending)'}</button>
      <button class="tab after-tab" role="tab" data-tab="master-ir-3d" aria-selected="false">5. 1:1 Master IR (.glb) Slice</button>
    </div>
    <div class="actions">
      <button class="btn" id="btn-snap" type="button">Capture 3D View</button>
      <a class="btn" href="/before/" target="_blank" rel="noopener">Open Before Tab &#8599;</a>
      <a class="btn" href="/after/" target="_blank" rel="noopener">Open After Tab &#8599;</a>
      <a class="btn" href="/master-ir/" target="_blank" rel="noopener">Open .glb Slice &#8599;</a>
      <a class="btn" href="/compare" target="_blank" rel="noopener">Side-by-Side Shots &#8599;</a>
    </div>
  </div>
  <div class="stage">
    <div class="pane ${hasAfter ? '' : 'active'}" id="pane-before-3d">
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
    <div class="pane ${hasAfter ? 'active' : ''}" id="pane-after-3d">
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
  let activeTab = '${hasAfter ? 'after-3d' : 'before-3d'}';
  const tabs = Array.from(document.querySelectorAll('.tab'));
  const panes = {
    'before-3d': document.getElementById('pane-before-3d'),
    'before-shot': document.getElementById('pane-before-shot'),
    'after-3d': document.getElementById('pane-after-3d'),
    'after-shot': document.getElementById('pane-after-shot'),
    'master-ir-3d': document.getElementById('pane-master-ir-3d'),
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
