// @vitest-environment node
import http from 'node:http'
import net from 'node:net'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { afterAll, beforeAll, expect, it } from 'vitest'
import { preview } from 'vite'
import { proxyBypass } from '../../proxy-bypass.js'

// The real preview server in front of a backend that notes every request it gets.
let backend, server, root
const seen = []

beforeAll(async () => {
  backend = http.createServer((req, res) => {
    seen.push(`${req.method} ${req.url}`)
    req.resume().on('end', () => res.end('ok'))
  })
  await new Promise((resolve) => backend.listen(0, '127.0.0.1', resolve))
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'preview-'))
  fs.mkdirSync(path.join(root, 'dist'))
  const target = `http://127.0.0.1:${backend.address().port}`
  server = await preview({
    root, configFile: false, logLevel: 'silent',
    preview: { host: '127.0.0.1', port: 0, proxy: { '/api': { target, ws: true, bypass: proxyBypass } } },
  })
})

afterAll(async () => {
  await server.close()
  backend.closeAllConnections()
  backend.close()
  fs.rmSync(root, { recursive: true })
})

/** What the server answers to these bytes, and what the backend got. */
async function send(text) {
  seen.length = 0
  const socket = net.connect(server.httpServer.address().port, '127.0.0.1')
  let answer = ''
  socket.on('data', (data) => { answer += data }).on('error', () => {})
  socket.write(text)
  await new Promise((resolve) => setTimeout(resolve, 300))
  socket.destroy()
  return { answer, seen: [...seen] }
}

const inner = 'POST /api/hooks/agent-session-start HTTP/1.1\r\nHost: localhost:8080\r\nContent-Length: 2\r\n\r\n{}'
const chunk = `${inner.length.toString(16)}\r\n${inner}\r\n0\r\n\r\n`

it('passes on an ordinary request', async () => {
  const { answer, seen } = await send('GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n')
  expect(answer).toContain('200 OK')
  expect(seen).toEqual(['GET /api/health'])
})

it.each(['DELETE', 'OPTIONS', 'GET', 'POST'])('does not pass on a second request hidden in a %s body', async (method) => {
  const { seen } = await send(
    `${method} /api/health HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive, upgrade\r\nTransfer-Encoding: chunked\r\n\r\n${chunk}`)
  expect(seen).toEqual([])
})
