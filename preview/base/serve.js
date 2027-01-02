'use strict';
// Preview front door (port 8080). Serves the app's built web files and passes
// everything else, including WebSocket upgrades, to the app's own server on
// BACKEND_PORT. No dependencies: runs on the bare Node runtime.
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const STATIC_DIR = process.env.ASF_STATIC_DIR || '';
const BACKEND_PORT = Number(process.env.ASF_BACKEND_PORT || 0);
const SPA = process.env.ASF_SPA !== '0';
const API_PREFIXES = (process.env.ASF_API_PREFIXES || '/api,/auth,/graphql,/socket.io,/ws,/uploads,/health')
  .split(',').filter(Boolean);
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css',
  '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp', '.ico': 'image/x-icon', '.txt': 'text/plain',
  '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.map': 'application/json', '.wasm': 'application/wasm',
};
const root = STATIC_DIR ? path.resolve(STATIC_DIR) : '';

function staticFile(urlPath) {
  if (!root) return null;
  let rel;
  try { rel = decodeURIComponent(urlPath.split('?')[0]); } catch { return null; }
  const full = path.resolve(root, '.' + rel);
  if (full !== root && !full.startsWith(root + path.sep)) return null;
  for (const cand of [full, path.join(full, 'index.html')]) {
    try { if (fs.statSync(cand).isFile()) return cand; } catch { /* not there */ }
  }
  return null;
}

function sendFile(res, file, status = 200) {
  res.writeHead(status, { 'content-type': TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream',
    'cache-control': 'no-cache' });
  fs.createReadStream(file).pipe(res);
}

function isApi(urlPath) {
  return API_PREFIXES.some((p) => urlPath === p || urlPath.startsWith(p + '/') || urlPath.startsWith(p + '?'));
}

function proxy(req, res) {
  const up = http.request({ host: '127.0.0.1', port: BACKEND_PORT, method: req.method, path: req.url,
    headers: { ...req.headers, 'x-forwarded-proto': 'https' } }, (r) => {
    res.writeHead(r.statusCode || 502, r.headers);
    r.pipe(res);
  });
  up.on('error', () => {
    if (!res.headersSent) res.writeHead(502, { 'content-type': 'text/plain' });
    res.end('The app\'s server is not responding. Check the preview log on the platform.');
  });
  req.pipe(up);
}

const server = http.createServer((req, res) => {
  const urlPath = (req.url || '/').split('?')[0];
  if (req.method === 'GET' || req.method === 'HEAD') {
    const file = staticFile(urlPath);
    if (file) return sendFile(res, file);
    const wantsHtml = (req.headers.accept || '').includes('text/html');
    const index = root && SPA ? staticFile('/index.html') : null;
    if (index && wantsHtml && (!BACKEND_PORT || !isApi(urlPath))) return sendFile(res, index);
  }
  if (BACKEND_PORT) return proxy(req, res);
  res.writeHead(404, { 'content-type': 'text/plain' });
  res.end('Not found');
});

server.on('upgrade', (req, socket, head) => {
  if (!BACKEND_PORT) return socket.destroy();
  const net = require('node:net');
  const up = net.connect(BACKEND_PORT, '127.0.0.1', () => {
    const lines = [`${req.method} ${req.url} HTTP/${req.httpVersion}`];
    for (let i = 0; i < req.rawHeaders.length; i += 2) lines.push(`${req.rawHeaders[i]}: ${req.rawHeaders[i + 1]}`);
    up.write(lines.join('\r\n') + '\r\n\r\n');
    if (head && head.length) up.write(head);
    socket.pipe(up).pipe(socket);
  });
  up.on('error', () => socket.destroy());
  socket.on('error', () => up.destroy());
});

server.listen(8080, '0.0.0.0', () => console.log('[asf-preview] front door on 8080' +
  (root ? ` serving ${root}` : '') + (BACKEND_PORT ? ` -> app server on ${BACKEND_PORT}` : '')));
