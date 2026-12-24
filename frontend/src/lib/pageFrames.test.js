// @vitest-environment node
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { afterAll, beforeAll, expect, it } from 'vitest'
import { preview } from 'vite'
import viteConfig from '../../vite.config.js'

// Another site must not be able to show the app in a frame and lead somebody to tap
// in it.
let server, root

beforeAll(async () => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'frames-'))
  fs.mkdirSync(path.join(root, 'dist'))
  fs.writeFileSync(path.join(root, 'dist', 'index.html'), '<title>app</title>')
  server = await preview({
    root, configFile: false, logLevel: 'silent',
    plugins: viteConfig.plugins.flat(Infinity).filter((plugin) => plugin.configurePreviewServer),
    preview: { host: '127.0.0.1', port: 0 },
  })
})

afterAll(async () => {
  await server?.close()
  fs.rmSync(root, { recursive: true, force: true })
})

it.each(['/', '/index.html', '/agents/0123456789ab', '/login?from=/tasks'])('%s only opens in frames of the app', async (url) => {
  const res = await fetch(new URL(url, server.resolvedUrls.local[0]), { headers: { accept: 'text/html' } })
  expect(await res.text()).toContain('<title>app</title>')
  expect(res.headers.get('content-security-policy')).toBe("frame-ancestors 'self'")
})
