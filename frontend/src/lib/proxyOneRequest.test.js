// @vitest-environment node
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import http from 'node:http'
import http2 from 'node:http2'
import os from 'node:os'
import path from 'node:path'
import tls from 'node:tls'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { preview } from 'vite'
import viteConfig from '../../vite.config.js'

// One request to the page server is never more than one request to the backend: a
// second one would not have been checked by proxyBypass. The page server runs as in
// production here: our own proxy entries and plugins, and a certificate, with which
// Vite speaks HTTP/2, too.
let backend, server, root, cert
const seen = []

beforeAll(async () => {
  backend = http.createServer((req, res) => {
    seen.push(`${req.method} ${req.url} ${req.headers.connection}`)
    req.resume().on('end', () => res.end('ok'))
  })
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve))
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'preview-'))
  fs.mkdirSync(path.join(root, 'dist'))
  const keyFile = path.join(root, 'key'), certFile = path.join(root, 'cert')
  execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=localhost',
    '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', keyFile, '-out', certFile], { stdio: 'ignore' })
  cert = fs.readFileSync(certFile)
  const proxy = Object.fromEntries(Object.entries(viteConfig.preview.proxy).map(([key, entry]) =>
    [key, { ...entry, target: entry.target.replace(/\d+$/, backend.address().port) }]))
  server = await preview({
    root, configFile: false, logLevel: 'silent',
    plugins: viteConfig.plugins.flat(Infinity).filter((plugin) => plugin.configurePreviewServer),
    preview: { ...viteConfig.preview, host: '127.0.0.1', port: 0, https: { key: fs.readFileSync(keyFile), cert }, proxy },
  })
})

afterAll(async () => {
  await server?.close()
  backend.closeAllConnections()
  backend.close()
  fs.rmSync(root, { recursive: true })
})

const port = () => server.httpServer.address().port
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
/** Until there is an answer, which can take a while on a busy computer, and then a little longer for what must not follow. */
const settle = async (answered) => { await Promise.race([answered, sleep(3000)]); await sleep(300) }

/** The answer to these bytes over HTTP/1.1, and what the backend got. */
async function sendHttp1(text) {
  seen.length = 0
  const socket = tls.connect({ host: '127.0.0.1', port: port(), ca: cert, ALPNProtocols: ['http/1.1'] })
  let answer = ''
  socket.on('data', (data) => { answer += data }).on('error', () => {})
  socket.write(text)
  await settle(new Promise((resolve) => { socket.once('data', resolve).once('close', resolve) }))
  socket.destroy()
  return { answer, seen: [...seen] }
}

/** The same for a request over HTTP/2, whose body needs no content-length. */
async function sendHttp2(method, body) {
  seen.length = 0
  const session = http2.connect(`https://127.0.0.1:${port()}`, { ca: cert }).on('error', () => {})
  const stream = session.request({ ':method': method, ':path': '/api/health' }, { endStream: !body })
  let status
  stream.on('response', (headers) => { status = headers[':status'] }).on('error', () => {}).resume()
  if (body) stream.end(body)
  await settle(new Promise((resolve) => { stream.once('response', resolve).once('close', resolve) }))
  session.destroy()
  return { status, seen: [...seen] }
}

const inner = 'POST /api/hooks/agent-session-start HTTP/1.1\r\nHost: localhost:8440\r\nContent-Length: 2\r\n\r\n{}'
const chunk = `${inner.length.toString(16)}\r\n${inner}\r\n0\r\n\r\n`
const methods = ['GET', 'HEAD', 'DELETE', 'OPTIONS', 'POST', 'PUT', 'PATCH']

describe('over HTTP/1.1', () => {
  const start = (method) => `${method} /api/health HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive, upgrade\r\n`

  it('passes on an ordinary request', async () => {
    const { answer, seen } = await sendHttp1('GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n')
    expect(answer).toContain('200 OK')
    expect(seen).toEqual(['GET /api/health close'])
  })

  it.each(methods)('passes on a %s with a body of a known length as one request', async (method) => {
    const { seen } = await sendHttp1(`${start(method)}Content-Length: ${inner.length}\r\n\r\n${inner}`)
    expect(seen).toEqual([expect.stringMatching(`^${method} /api/health `)])
  })

  it.each(methods)('refuses a %s with a chunked body', async (method) => {
    const { answer, seen } = await sendHttp1(`${start(method)}Transfer-Encoding: chunked\r\n\r\n${chunk}`)
    expect(answer).toContain('404 Not Found')
    expect(seen).toEqual([])
  })

  // Node shows us only the first 1000 headers, but finds the end of the body by all of them.
  describe.each([['chunked', `Transfer-Encoding: chunked\r\n\r\n${chunk}`],
    ['of a known length', `Content-Length: ${inner.length}\r\n\r\n${inner}`]])('more than 1000 headers, a body %s', (_, end) => {
    it.each(methods)('makes no second request of the body of a %s', async (method) => {
      const { seen } = await sendHttp1(start(method) + 'a:\r\n'.repeat(1000) + end)
      expect(seen.filter((request) => !request.startsWith(`${method} /api/health `))).toEqual([])
    })
  })

  it.each(['/api/health', '/ws/status'])('passes on nothing behind a WebSocket handshake to %s that is refused', async (url) => {
    const { answer, seen } = await sendHttp1(`GET ${url} HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive, Upgrade\r\n` +
      `Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: MDEyMzQ1Njc4OWFiY2RlZg==\r\n\r\n${inner}`)
    expect(answer).toContain('200 OK')
    expect(seen).toEqual([`GET ${url} keep-alive, Upgrade`])
  })
})

describe('over HTTP/2', () => {
  it('passes on an ordinary request', async () => {
    expect(await sendHttp2('GET')).toEqual({ status: 200, seen: ['GET /api/health close'] })
  })

  // The bytes do get to the backend, for four of the methods without a length. It
  // ignores them because of "Connection: close" (tests/test_one_request.py).
  it.each(methods)('makes no second request of the body of a %s without a length', async (method) => {
    const { seen } = await sendHttp2(method, inner)
    expect(seen).toEqual([`${method} /api/health close`])
  })
})
