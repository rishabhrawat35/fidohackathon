// _bridge.mjs — the real headless-Chrome seam behind renderer.py's Page protocol.
//
// A persistent node process driven line-by-line over stdin/stdout so Python's drive() loop can
// step one frame at a time (load → ready → dur → render(t) → capture, per the STYLE_ENGINE_CONTRACT
// §1 render loop). Reuses the hard-won upstream knowledge (serve.mjs security + mime, browser.mjs
// GPU args + GL-lost watch) inline so the only runtime dependency is `playwright-core` + system
// Chrome — no dependency on the lemo clone's core/render toolkit at render time.
//
//   stdin : one JSON command per line  {op, ...}
//   stdout: one JSON response per line {ok, ...}   (all human logs go to stderr)
//
// ops: load {root, rel, q, gpu, w, h} → launch+serve+goto+await READY, returns {ok, dur}
//      render {t}                     → await window.render(t)        returns {ok}
//      capture {path}                 → png screenshot of the viewport returns {ok}
//      close {}                       → tear down                     returns {ok}
import http from 'http'; import fs from 'fs'; import path from 'path'; import readline from 'readline';
import { createRequire } from 'module';
// ESM `import` ignores NODE_PATH; resolve playwright-core by absolute path (EDIT_STUDIO_NM = the
// node_modules dir renderer picked). createRequire handles the CJS package's own entry resolution.
const { chromium } = createRequire(import.meta.url)(path.join(process.env.EDIT_STUDIO_NM, 'playwright-core'));

// ---- static server (from core/render/serve.mjs: 127.0.0.1 only, requests must stay inside root) --
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
  '.webp': 'image/webp', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.woff': 'font/woff',
  '.ttf': 'font/ttf', '.otf': 'font/otf', '.wav': 'audio/wav', '.mp4': 'video/mp4',
  '.bin': 'application/octet-stream', '.wasm': 'application/wasm', '.map': 'application/json' };
function serve(root) {
  return new Promise(res => {
    const s = http.createServer((q, r) => {
      const send = (c, b) => { r.writeHead(c, { 'Content-Type': 'text/plain' }); r.end(b); };
      if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(q.headers.host || '')) return send(403, 'bad host');
      let u; try { u = decodeURIComponent(q.url.split('?')[0].split('#')[0]); } catch { return send(400, 'bad'); }
      if (u.includes('\0')) return send(400, 'bad');
      const p = path.resolve(root, '.' + path.sep + u.replace(/^\/+/, ''));
      if (p !== root && !p.startsWith(root + path.sep)) return send(403, 'outside root');
      fs.readFile(p, (e, d) => e ? send(404, 'not found')
        : (r.writeHead(200, { 'Content-Type': MIME[path.extname(p).toLowerCase()] || 'application/octet-stream' }), r.end(d)));
    });
    s.listen(0, '127.0.0.1', () => res({ server: s, port: s.address().port }));
  });
}

// ---- GPU args + GL-lost watcher (from core/render/browser.mjs) ----------------------------------
function gpuArgs(gpu) {   // gpu ∈ {metal, swiftshader, none}; 'none' forces no --use-angle
  const base = ['--no-sandbox', '--disable-dev-shm-usage', '--font-render-hinting=none', '--force-color-profile=srgb'];
  if (gpu && gpu !== 'none')   // webgl styles: real GPU/ANGLE backend (Metal fast, swiftshader CPU fallback)
    return [`--use-angle=${gpu}`, '--enable-gpu', '--ignore-gpu-blocklist', ...base];
  // pure canvas2d: GPU-accelerated 2D raster is NOT bit-stable for transformed/rotated geometry
  // (Skia Ganesh tile scheduling differs run-to-run). Force CPU rasterization so re-renders are
  // deterministic (contract §1). Measured: flips swiss-motion from 27 drifting frames → identical.
  return ['--disable-gpu-rasterization', '--disable-accelerated-2d-canvas', '--disable-gpu', ...base];
}
const WATCH_GL_LOST = `(() => { const own=new WeakSet(), lost=new Set(), nm=c=>c&&c.id?'canvas#'+c.id:'canvas';
  for (const C of [self.WebGLRenderingContext, self.WebGL2RenderingContext]) if (C) { const g=C.prototype.getExtension;
    C.prototype.getExtension=function(n){ const x=g.apply(this,arguments), cv=this.canvas;
      if (x && /^webgl_lose_context$/i.test(n)) { const l=x.loseContext; x.loseContext=function(){own.add(cv);return l.apply(this,arguments);}; } return x; }; }
  addEventListener('webglcontextlost', e=>{ if(own.has(e.target))return; lost.add(e.target); window.__glLost=nm(e.target); }, true);
  addEventListener('webglcontextrestored', e=>{ own.delete(e.target); lost.delete(e.target); window.__glLost=lost.size?nm([...lost][0]):null; }, true);
})();`;

let srv = null, browser = null, page = null;
async function doLoad({ root, rel, q, gpu, w = 1920, h = 1080 }) {
  root = path.resolve(root);
  srv = await serve(root);
  browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROME || undefined, args: gpuArgs(gpu) });
  page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
  await page.addInitScript(WATCH_GL_LOST);
  page.on('pageerror', e => process.stderr.write(`[pageerror] ${e.message}\n`));
  page.on('console', m => { if (m.type() === 'error') process.stderr.write(`[page] ${m.text().slice(0, 300)}\n`); });
  page.on('response', r => { if (r.status() >= 400) process.stderr.write(`[http ${r.status()}] ${r.url()}\n`); });
  const relUrl = rel.split(path.sep).map(encodeURIComponent).join('/');
  await page.goto(`http://127.0.0.1:${srv.port}/${relUrl}` + (q ? (q.startsWith('?') ? q : '?' + q) : ''));
  await page.waitForFunction(() => window.READY === true, null, { timeout: 180000 });
  const lost = await page.evaluate(() => window.__glLost || null);
  if (lost) throw new Error(`WebGL context (${lost}) lost before first frame — blank frames. Try gpu=swiftshader.`);
  const dur = await page.evaluate(() => (typeof window.DUR === 'number' ? window.DUR : null));
  return { ok: true, dur };
}

const ops = {
  load: doLoad,
  render: async ({ t }) => { await page.evaluate(x => window.render(x), t); return { ok: true }; },
  capture: async ({ path: p }) => { await page.screenshot({ path: p, type: 'png' }); return { ok: true }; },
  close: async () => { try { await browser?.close(); } catch {} try { srv?.server.close(); } catch {} return { ok: true }; },
};

const rl = readline.createInterface({ input: process.stdin });
for await (const line of rl) {
  const s = line.trim(); if (!s) continue;
  let cmd; try { cmd = JSON.parse(s); } catch { process.stdout.write(JSON.stringify({ ok: false, error: 'bad json' }) + '\n'); continue; }
  try { const out = await (ops[cmd.op] || (() => { throw new Error('unknown op ' + cmd.op); }))(cmd); process.stdout.write(JSON.stringify(out) + '\n'); }
  catch (e) { process.stdout.write(JSON.stringify({ ok: false, error: String(e && e.message || e).split('\n')[0] }) + '\n'); }
  if (cmd.op === 'close') break;
}
process.exit(0);
