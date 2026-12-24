// Serve one production build on the fixed UI port, with the API on the same
// origin (#1226).
//
// The release bundle carries a window CSP of `default-src 'self'` and the app
// reaches its backend with `fetch`, so a page served from :4173 cannot talk to
// a backend on another port. Instead of loosening the policy (it must stay the
// thing the shipped build ships with), this server answers `/api/*` and
// `/health` itself by proxying to the isolated backend, and serves everything
// else from the build directory with the usual SPA index fallback. The page is
// therefore measured exactly as a packaged build behaves: one origin, no
// connect-src exception, no HMR channel.
import { createReadStream, existsSync, statSync } from 'node:fs'
import { createServer, request as httpRequest } from 'node:http'
import { extname, join, normalize } from 'node:path'
import { parseArgs } from 'node:util'

const { values } = parseArgs({
  options: {
    dist: { type: 'string' },
    port: { type: 'string' },
    'api-port': { type: 'string' },
  },
})

const dist = values.dist
const port = Number(values.port ?? 4173)
const apiPort = Number(values['api-port'] ?? 3187)
if (!dist || !existsSync(join(dist, 'index.html'))) {
  console.error(`USAGE: serve.mjs --dist <build-with-index.html> [--port 4173] [--api-port 3187]`)
  process.exit(2)
}

const CONTENT_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.wasm': 'application/wasm',
  '.ico': 'image/x-icon',
}

const PROXY_PREFIXES = ['/api/', '/health']

function proxy(req, res) {
  const upstream = httpRequest(
    { host: '127.0.0.1', port: apiPort, path: req.url, method: req.method, headers: { ...req.headers, host: `127.0.0.1:${apiPort}` } },
    (upstreamResponse) => {
      res.writeHead(upstreamResponse.statusCode ?? 502, upstreamResponse.headers)
      upstreamResponse.pipe(res)
    },
  )
  upstream.on('error', () => {
    res.writeHead(502, { 'content-type': 'application/json; charset=utf-8' })
    res.end('{"detail":"backend unreachable"}')
  })
  req.pipe(upstream)
}

function sendFile(res, path) {
  res.writeHead(200, { 'content-type': CONTENT_TYPES[extname(path)] ?? 'application/octet-stream' })
  createReadStream(path).pipe(res)
}

createServer((req, res) => {
  const url = new URL(req.url ?? '/', `http://127.0.0.1:${port}`)
  if (PROXY_PREFIXES.some((prefix) => url.pathname === '/health' ? url.pathname === '/health' : url.pathname.startsWith(prefix))) {
    proxy(req, res)
    return
  }
  const relative = normalize(decodeURIComponent(url.pathname)).replace(/^([/\\])+/, '')
  const candidate = join(dist, relative)
  if (!candidate.startsWith(dist)) {
    res.writeHead(403).end()
    return
  }
  if (existsSync(candidate) && statSync(candidate).isFile()) {
    sendFile(res, candidate)
    return
  }
  sendFile(res, join(dist, 'index.html'))
}).listen(port, '127.0.0.1', () => {
  console.error(`serve: ${dist} on http://127.0.0.1:${port}/ proxying /api,/health to ${apiPort}`)
})
