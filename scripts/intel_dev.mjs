// Local development server: serves site/ static files AND routes /api/* to the
// Netlify Function in in-memory mode (no Netlify account needed).
//
// Usage:  node scripts/intel_dev.mjs            (default port 8899)
//         PORT=9000 node scripts/intel_dev.mjs
// Env:    INTEL_ADMIN_USER (default admin), INTEL_ADMIN_PASSWORD (default intel-dev-pass)
// This is for local testing ONLY; production auth/storage runs on Netlify.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

process.env.INTEL_MEMORY_STORE = '1';
if (!process.env.INTEL_ADMIN_PASSWORD) {
  process.env.INTEL_ADMIN_PASSWORD = 'intel-dev-pass';
}
process.env.INTEL_ADMIN_USER = process.env.INTEL_ADMIN_USER || 'admin';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const PORT = Number(process.env.PORT || 8899);
const { handleRoute } = await import('../netlify/lib/intel-api.mjs');
const API_ROUTES = { login: 'login', logout: 'logout', me: 'me', password: 'password', users: 'users', intel: 'intel' };

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.csv': 'text/csv; charset=utf-8',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
};

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, `http://127.0.0.1:${PORT}`);
    if (url.pathname === '/api' || url.pathname.startsWith('/api/')) {
      const chunks = [];
      for await (const c of req) chunks.push(c);
      const body = chunks.length ? Buffer.concat(chunks) : undefined;
      const headers = new Headers();
      for (const [k, v] of Object.entries(req.headers)) {
        if (v == null) continue;
        headers.set(k, Array.isArray(v) ? v.join(', ') : v);
      }
      const init = { method: req.method, headers };
      if (req.method !== 'GET' && req.method !== 'HEAD' && body) init.body = body;
      const request = new Request(url.toString(), init);
      const route = API_ROUTES[url.pathname.replace(/^\/api\/?/, '').replace(/\/+$/, '')];
      const resp = route
        ? await handleRoute(route, request)
        : new Response(JSON.stringify({ error: '接口不存在' }), { status: 404, headers: { 'content-type': 'application/json; charset=utf-8' } });
      res.writeHead(resp.status, Object.fromEntries(resp.headers.entries()));
      res.end(Buffer.from(await resp.arrayBuffer()));
      return;
    }
    let p = decodeURIComponent(url.pathname);
    if (p === '/') p = '/index.html';
    const file = path.resolve(ROOT, '.' + p);
    if (!file.startsWith(ROOT)) { res.writeHead(403); res.end('forbidden'); return; }
    if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) { res.writeHead(404); res.end('not found'); return; }
    const data = fs.readFileSync(file);
    res.writeHead(200, {
      'content-type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
      'cache-control': 'no-cache',
    });
    res.end(data);
  } catch (e) {
    console.error('[intel_dev] error', e);
    res.writeHead(500, { 'content-type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: String((e && e.message) || e) }));
  }
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`[intel_dev] http://127.0.0.1:${PORT}/ · memory store`);
  console.log(`[intel_dev] admin login: ${process.env.INTEL_ADMIN_USER} / ${process.env.INTEL_ADMIN_PASSWORD}`);
});
