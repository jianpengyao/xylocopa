// Tidier's processes in pm2
// Usage:  pm2 start ecosystem.config.cjs
//         pm2 stop   ecosystem.config.cjs
//         pm2 logs

const path = require('path');
const fs = require('fs');
const brand = require('./brand.json');

const ROOT = __dirname;
// Use the venv's python directly with `-m uvicorn` instead of the `uvicorn`
// console-script. pip-installed scripts have hardcoded absolute-path shebangs
// that break when the project directory is moved; `.venv/bin/python` is a
// symlink and doesn't have that problem.
const VENV_PYTHON = path.join(ROOT, '.venv', 'bin', 'python');
const ENV_FILE = path.join(ROOT, '.env');

// Load .env into a plain object for pm2 env injection
function loadDotenv(filePath) {
  const env = {};
  if (!fs.existsSync(filePath)) return env;
  for (const line of fs.readFileSync(filePath, 'utf8').split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const eq = trimmed.indexOf('=');
    if (eq < 1) continue;
    const key = trimmed.slice(0, eq).trim();
    let val = trimmed.slice(eq + 1).trim();
    // Strip surrounding quotes
    if ((val.startsWith('"') && val.endsWith('"')) ||
        (val.startsWith("'") && val.endsWith("'"))) {
      val = val.slice(1, -1);
    }
    env[key] = val;
  }
  return env;
}

const dotenv = loadDotenv(ENV_FILE);

// pm2 hands on the environment of the shell it runs in. In a tmux pane that can be
// the one of another installation, so settings come from .env alone. The list of
// places stands in orchestrator/own_env.py, too.
const PLACES = ['PORT', 'FRONTEND_PORT', 'BACKEND_HOST', 'CORS_ORIGINS',
  'DB_PATH', 'LOG_DIR', 'BACKUP_DIR', 'PROJECTS_DIR', 'HOST_PROJECTS_DIR',
  'PROJECT_CONFIGS_PATH', 'DISPLAY_DIR', 'UPLOADS_DIR', 'DROPBOX_SYNC_DIR'];
const PREFIXES = [brand, ...brand.previous].flatMap(b => b.env).map(prefix => `${prefix}_`);
for (const name of Object.keys(process.env)) {
  if (!PLACES.includes(name) && !PREFIXES.some(prefix => name.startsWith(prefix))) continue;
  if (name in dotenv) process.env[name] = dotenv[name];
  else delete process.env[name];
}
const port = dotenv.PORT || String(brand.ports.backend);
const frontendPort = dotenv.FRONTEND_PORT || brand.ports.page;
// Plain-HTTP API on loopback only: browsers reach it through the HTTPS
// frontend proxy, agents/hooks/MCP call http://localhost:PORT directly.
const backendHost = dotenv.BACKEND_HOST || '127.0.0.1';

module.exports = {
  apps: [
    {
      name: `${brand.slug}-backend`,
      cwd: path.join(ROOT, 'orchestrator'),
      script: VENV_PYTHON,
      args: `-m uvicorn main:app --host ${backendHost} --port ${port}`,
      interpreter: 'none',
      env: {
        ...dotenv,
        PORT: port,
        PROJECTS_DIR: dotenv.HOST_PROJECTS_DIR || path.join(require('os').homedir(), `${brand.slug}-projects`),
        DB_PATH: path.join(ROOT, 'data', 'orchestrator.db'),
        LOG_DIR: path.join(ROOT, 'logs'),
        BACKUP_DIR: path.join(ROOT, 'backups'),
        PROJECT_CONFIGS_PATH: path.join(ROOT, 'project-configs'),
        // uvicorn RSS grew to ~900 MB although a gc.collect()+malloc_trim(0)
        // brought it back to ~250 MB: glibc per-thread malloc arenas holding
        // freed memory, not a leak. Two arenas keep the process compact.
        MALLOC_ARENA_MAX: '2',
      },
      autorestart: true,
      max_restarts: 10,
      restart_delay: 3000,
      // Safety net: if RSS grows past 8GB, pm2 graceful-restarts before
      // the kernel OOM-kills the whole user.slice (which previously took
      // down every tmux session on the host). Real steady-state is ~200MB,
      // so 8GB is comfortably above any normal usage spike.
      max_memory_restart: '8G',
      log_file: path.join(ROOT, 'logs', 'backend-pm2.log'),
      error_file: path.join(ROOT, 'logs', 'backend-pm2-error.log'),
      merge_logs: true,
      max_size: '50M',
    },
    {
      name: `${brand.slug}-frontend`,
      cwd: path.join(ROOT, 'frontend'),
      script: 'npx',
      args: `vite preview --host 0.0.0.0 --port ${frontendPort}`,
      interpreter: 'none',
      autorestart: true,
      max_restarts: 10,
      restart_delay: 3000,
      log_file: path.join(ROOT, 'logs', 'frontend-pm2.log'),
      error_file: path.join(ROOT, 'logs', 'frontend-pm2-error.log'),
      merge_logs: true,
      max_size: '50M',
    },
  ],
};

// Remote MCP endpoint (docs/remote-mcp.md): off unless .env has its public host.
// A setting that isn't in .env is passed on as an empty value: on a restart from
// the web UI the backend's own environment, with the former value, comes first.
const remoteMcp = Object.fromEntries(['PUBLIC_HOST', 'TIER', 'PORT', 'ALLOW_CIDRS'].map(name => {
  const key = `TIDIER_REMOTE_MCP_${name}`;
  return [key, (dotenv[key] || '').replace(/(^|\s)\s*#.*$/, '').trim()];  // without a comment behind the value
}));
if (remoteMcp.TIDIER_REMOTE_MCP_PUBLIC_HOST) {
  module.exports.apps.push({
    name: `${brand.slug}-remote-mcp`,
    cwd: path.join(ROOT, 'orchestrator'),
    script: VENV_PYTHON,
    args: 'mcp_remote.py serve',
    interpreter: 'none',
    env: { PORT: port, ...remoteMcp },
    autorestart: true,
    max_restarts: 10,
    restart_delay: 3000,
    error_file: path.join(ROOT, 'logs', 'mcp-remote-error.log'),  // beside its own mcp-remote.log
    merge_logs: true,
  });
}
