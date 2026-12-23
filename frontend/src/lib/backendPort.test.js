import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { backendPort } from '../../backend-port.js'

describe('backendPort', () => {
  let dir
  beforeEach(() => { dir = fs.mkdtempSync(path.join(os.tmpdir(), 'env-')) })
  afterEach(() => fs.rmSync(dir, { recursive: true }))

  it.each([
    ['PORT=8090\nFRONTEND_PORT=3000\n', '8090'],
    ['# PORT=1\nFRONTEND_PORT=3001\nPORT="8091" # backend\n', '8091'],
    ['FRONTEND_PORT=3001\n', '8080'],
    ['PORT=\n', '8080'],
  ])('reads %j', (content, port) => {
    fs.writeFileSync(path.join(dir, '.env'), content)
    expect(backendPort(path.join(dir, '.env'))).toBe(port)
  })

  it('has a default without .env', () => {
    expect(backendPort(path.join(dir, '.env'))).toBe('8080')
  })
})
