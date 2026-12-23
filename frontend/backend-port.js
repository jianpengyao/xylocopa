import fs from 'node:fs'
import { parseEnv } from 'node:util'
import { APP_PORTS } from './src/lib/brand.js'

/** The backend's port: PORT in the .env that ecosystem.config.cjs and the backend read, too. */
export function backendPort(envFile) {
  const env = fs.existsSync(envFile) ? parseEnv(fs.readFileSync(envFile, 'utf8')) : {}
  return env.PORT || String(APP_PORTS.backend)
}
