#!/usr/bin/env node
/**
 * Tidier: interactive installer (Linux + macOS)
 *
 * Usage:
 *   npx create-tidier             gets the code, then installs
 *   node install.js               inside a clone
 *   curl ... | bash (setup.sh)    gets the code, then runs this script
 *
 * TIDIER_PROJECTS_DIR and TIDIER_ADDRESS answer the two questions that matter.
 * Without a keyboard (</dev/null) every other one gets its default.
 */

const { execSync, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const os = require('os');
const readline = require('readline');
const brand = require('./brand.json');

// ── Styling ─────────────────────────────────────────────────────────

const B = '\x1b[1m';
const DIM = '\x1b[2m';
const GREEN = '\x1b[32m';
const YELLOW = '\x1b[33m';
const RED = '\x1b[31m';
const CYAN = '\x1b[36m';
const R = '\x1b[0m';

const info  = (m) => console.log(`  ${GREEN}+${R} ${m}`);
const warn  = (m) => console.log(`  ${YELLOW}!${R} ${m}`);
const fail  = (m) => { console.error(`\n  ${RED}x ${m}${R}\n`); process.exit(1); };
const step  = (n, m) => console.log(`\n  ${CYAN}[${n}]${R} ${B}${m}${R}`);

function run(cmd, opts = {}) {
  try {
    return execSync(cmd, {
      stdio: opts.quiet ? 'pipe' : 'inherit',
      encoding: 'utf8',
      timeout: opts.timeout || 300_000,
      ...opts,
    });
  } catch (e) {
    if (opts.allowFail) return null;
    fail(`Command failed: ${cmd}\n    ${e.message.split('\n')[0]}`);
  }
}

function which(cmd) {
  try { return execSync(`which ${cmd} 2>/dev/null`, { encoding: 'utf8' }).trim(); }
  catch { return null; }
}

let nobody = false;  // the input has ended: every question gets its default

function ask(question, defaultVal) {
  const hint = defaultVal ? ` ${DIM}(${defaultVal})${R}` : '';
  if (nobody) {
    console.log(`  ${B}>${R} ${question}${hint}`);
    return Promise.resolve(defaultVal || '');
  }
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  return new Promise(resolve => {
    rl.question(`  ${B}>${R} ${question}${hint}: `, answer => {
      resolve(answer.trim() || defaultVal || '');
      rl.close();
    });
    rl.on('SIGINT', () => process.exit(130));
    rl.on('close', () => {
      if (process.stdin.readableEnded && !nobody) console.log();
      nobody = process.stdin.readableEnded;
      resolve(defaultVal || '');
    });
  });
}

function confirm(question, defaultYes = true) {
  const hint = defaultYes ? 'Y/n' : 'y/N';
  return ask(`${question} [${hint}]`, defaultYes ? 'y' : 'n')
    .then(a => a.toLowerCase().startsWith('y'));
}

// Like ask(), but nothing typed is echoed (passwords).
function askSecret(question) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: true });
  let muted = false;
  rl._writeToOutput = (s) => { if (!muted) rl.output.write(s); };
  return new Promise(resolve => {
    rl.question(`  ${B}>${R} ${question}: `, answer => {
      rl.close();
      process.stdout.write('\n');
      resolve(answer);
    });
    muted = true;  // the prompt above is already written
  });
}

// ── Web UI password ─────────────────────────────────────────────────

// Same minimum as the server (orchestrator/routers/auth.py).
const MIN_PASSWORD_LENGTH = 8;

async function backendPost(port, urlPath, body, token) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`http://127.0.0.1:${port}${urlPath}`, {
    method: 'POST', headers, body: JSON.stringify(body || {}),
  });
  const data = await res.json().catch(() => ({}));
  return { ok: res.ok, status: res.status, data };
}

// Password protection is on by default (DISABLE_AUTH=0), but until a
// password exists the server lets every request through and the first
// browser to open the web UI picks the password. Set it here, right after
// the first start, so the server is never reachable without one.
async function setWebPassword(port, fport) {
  let check;
  try {
    check = (await backendPost(port, '/api/auth/check')).data;
  } catch {
    check = null;
  }
  if (!check || typeof check.needs_setup !== 'boolean') {
    warn(`Tidier doesn't answer yet. Open https://localhost:${fport} and set a password there`);
    return;
  }
  if (check.auth_disabled) {
    warn('There is no password (DISABLE_AUTH=1 in .env). Turn it on in Monitor & Settings > Security');
    return;
  }
  if (!check.needs_setup) {
    info('You have set a password already');
    return;
  }

  const openWarning = () => {
    warn('No password yet. Until you set one, anyone who can reach this computer');
    warn(`can use Tidier. Open https://localhost:${fport} now and set it there.`);
  };
  if (!process.stdin.isTTY) {
    openWarning();
    return;
  }
  console.log(`  ${DIM}You sign in with it on your phone and in every browser.${R}`);
  for (let attempt = 0; attempt < 3; attempt++) {
    const password = await askSecret(`Pick a password (at least ${MIN_PASSWORD_LENGTH} characters)`);
    if (!password) {
      if (await confirm('Go on without a password?', false)) break;
      continue;
    }
    if (password.length < MIN_PASSWORD_LENGTH) {
      warn(`At least ${MIN_PASSWORD_LENGTH} characters, please`);
      continue;
    }
    if (await askSecret('Once more') !== password) {
      warn("They don't match");
      continue;
    }
    let r;
    try {
      r = await backendPost(port, '/api/auth/set-password', { password, device_label: 'Installer' });
    } catch (e) {
      warn(`Tidier doesn't answer: ${e.message}`);
      break;
    }
    if (!r.ok) {
      warn(`Could not set the password: ${r.data.detail || `HTTP ${r.status}`}`);
      if (r.data.detail === 'Password already set') return;
      continue;
    }
    // set-password also signs the caller in; the installer has no use
    // for that session, so it does not show up under signed-in devices.
    if (r.data.token) {
      await backendPost(port, '/api/auth/logout', {}, r.data.token).catch(() => {});
    }
    info('Password set. You can change it in Monitor & Settings > Security');
    return;
  }
  openWarning();
}

const PLATFORM = os.platform();

// ── Package manager detection + install hints ───────────────────────

// Per-dep package names across package managers. Python is the only one
// that varies meaningfully — tmux/openssl/git have consistent names.
const DEP_PKGS = {
  python3: { apt: 'python3 python3-pip python3-venv', dnf: 'python3 python3-pip', pacman: 'python python-pip', zypper: 'python3 python3-pip', apk: 'python3 py3-pip', brew: 'python@3.12' },
  tmux:    { apt: 'tmux', dnf: 'tmux', pacman: 'tmux', zypper: 'tmux', apk: 'tmux', brew: 'tmux' },
  openssl: { apt: 'openssl', dnf: 'openssl', pacman: 'openssl', zypper: 'openssl', apk: 'openssl', brew: 'openssl' },
  git:     { apt: 'git', dnf: 'git', pacman: 'git', zypper: 'git', apk: 'git', brew: 'git' },
};

const PKG_MGRS = [
  { key: 'brew',   install: 'brew install',                   platform: 'darwin' },
  { key: 'apt',    install: 'sudo apt-get install -y',        platform: 'linux'  },
  { key: 'dnf',    install: 'sudo dnf install -y',            platform: 'linux'  },
  { key: 'pacman', install: 'sudo pacman -S --noconfirm',     platform: 'linux'  },
  { key: 'zypper', install: 'sudo zypper install -y',         platform: 'linux'  },
  { key: 'apk',    install: 'sudo apk add',                   platform: 'linux'  },
];

function detectPkgMgr() {
  for (const m of PKG_MGRS) {
    if (m.platform !== PLATFORM) continue;
    if (which(m.key)) return m;
  }
  return null;
}

// Print install instructions for the given missing deps and exit.
function failWithInstallHint(missingCmds) {
  console.log(`\n  ${YELLOW}Missing:${R} ${missingCmds.join(', ')}\n`);
  const mgr = detectPkgMgr();
  if (mgr) {
    const pkgs = missingCmds.map(c => DEP_PKGS[c][mgr.key]).filter(Boolean).join(' ');
    console.log(`  To install, run:\n`);
    console.log(`    ${B}${mgr.install} ${pkgs}${R}\n`);
    console.log(`  Then re-run this installer.\n`);
  } else if (PLATFORM === 'darwin') {
    console.log(`  Homebrew is not installed. Install it first:\n`);
    console.log(`    ${B}/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"${R}\n`);
    const pkgs = missingCmds.map(c => DEP_PKGS[c].brew).filter(Boolean).join(' ');
    console.log(`  Then install the missing packages:\n`);
    console.log(`    ${B}brew install ${pkgs}${R}\n`);
    console.log(`  Then re-run this installer.\n`);
  } else {
    console.log(`  Could not detect your package manager (checked: apt, dnf, pacman, zypper, apk).`);
    console.log(`  Please install the missing commands manually, then re-run.\n`);
  }
  process.exit(1);
}

// ── Python ──────────────────────────────────────────────────────────

// The server needs 3.11 or newer. python3 may be older, with a newer one beside it.
function findPython() {
  let old = '';
  for (const cmd of ['python3', 'python3.14', 'python3.13', 'python3.12', 'python3.11']) {
    if (!which(cmd)) continue;
    const version = (run(`${cmd} -c "import sys; print('%d.%d' % sys.version_info[:2])"`, { quiet: true, allowFail: true }) || '').trim();
    if (!version || Number(version.split('.')[1]) >= 11) return { cmd, version };
    old = old || version;
  }
  return { version: old };
}

// The command that can make the virtual environment. Without one, what to install.
function needPython() {
  const { cmd, version } = findPython();
  const mgr = detectPkgMgr();
  if (!cmd) {
    // Ubuntu 22.04 has 3.10 as python3, and a package with 3.11.
    const has = v => run(`apt-cache show python${v}`, { quiet: true, allowFail: true });
    const next = mgr && mgr.key === 'apt' && ['3.13', '3.12', '3.11'].find(has);
    const pkgs = next ? `python${next} python${next}-venv` : mgr && { brew: 'python@3.12', dnf: 'python3.12' }[mgr.key];
    fail(`Tidier needs Python 3.11 or newer. This computer has ${version}.\n    `
      + (pkgs ? `Run this: ${mgr.install} ${pkgs}` : 'Get it from https://www.python.org/downloads')
      + '\n    Then run the setup again.');
  }
  // Debian and Ubuntu keep this part in a package of its own.
  if (run(`${cmd} -c "import ensurepip, venv"`, { quiet: true, allowFail: true }) === null) {
    fail(`Python ${version} can't make a virtual environment here.\n    `
      + (mgr && mgr.key === 'apt' ? `Run this: ${mgr.install} python${version}-venv` : 'Install its modules "venv" and "ensurepip".')
      + '\n    Then run the setup again.');
  }
  return cmd;
}

// ── This computer ───────────────────────────────────────────────────

const isApp = (dir) => fs.existsSync(path.join(dir, 'orchestrator', 'main.py'));

function isTidier(dir) {
  try { return JSON.parse(fs.readFileSync(path.join(dir, 'brand.json'), 'utf8')).name === brand.name; }
  catch { return false; }
}

const former = brand.previous[0];

// The folder of the app under its former name, or undefined.
function findFormer() {
  const dirs = [former.slug, `${former.slug}-main`].map(name => path.join(os.homedir(), name));
  if (which('pm2')) {
    try {
      const list = JSON.parse(execSync('pm2 jlist 2>/dev/null', { encoding: 'utf8', timeout: 20_000 }));
      dirs.unshift(...list.filter(p => p.name === `${former.slug}-backend`).map(p => path.dirname(p.pm2_env.pm_cwd)));
    } catch { /* pm2 has no list yet */ }
  }
  return dirs.find(dir => isApp(dir) && !isTidier(dir));
}

function setting(root, name, fallback) {
  try {
    const m = fs.readFileSync(path.join(root, '.env'), 'utf8').match(new RegExp(`^${name}=(.+)$`, 'm'));
    return m ? m[1].trim().replace(/^(["'])(.*)\1$/, '$2') : fallback;
  } catch { return fallback; }
}

// As a value in .env, which bash reads, too: a folder like "My Projects" needs quotes.
const quoted = (value) => /^[\w@%+=:,./-]*$/.test(value) ? value : value.includes("'") ? `"${value}"` : `'${value}'`;

// The first address of this computer in the local network.
function lanAddress() {
  if (PLATFORM === 'linux') {
    const r = spawnSync('hostname', ['-I'], { encoding: 'utf8' });
    return (r.status === 0 && r.stdout.trim().split(/\s+/)[0]) || '127.0.0.1';
  }
  for (const iface of ['en0', 'en1']) {  // some Macs use en1 for Wi-Fi
    const r = spawnSync('ipconfig', ['getifaddr', iface], { encoding: 'utf8' });
    if (r.status === 0 && r.stdout.trim()) return r.stdout.trim();
  }
  return '127.0.0.1';
}

// Which program has this port ("Port 8440 is in use by ..."), or '' if it is free.
const portTaken = (root, port) =>
  spawnSync('bash', [path.join(root, 'tools', 'ports.sh'), String(port)], { encoding: 'utf8' }).stdout.trim();

// ── Main ────────────────────────────────────────────────────────────

async function main() {
  const [major, minor] = process.versions.node.split('.').map(Number);
  if (major < 22 || (major === 22 && minor < 12)) {
    fail(`Tidier needs Node.js 22.12 or newer. This is ${process.version}.\n    Get a newer one from https://nodejs.org, then run this again.`);
  }

  console.log(`
  ${B}==========================================${R}
  ${B}             Install Tidier${R}
  ${B}==========================================${R}
  Platform: ${PLATFORM === 'darwin' ? 'macOS' : 'Linux'}
  Node:     ${process.version}
  `);

  // ─────────────────────────────────────────────────────────────────
  // Step 0: Determine install directory (npx vs local)
  // ─────────────────────────────────────────────────────────────────
  let ROOT = process.cwd();

  if (isTidier(ROOT) && isApp(ROOT)) {
    info(`Installing in ${ROOT}`);
  } else {
    if (isApp(ROOT)) info(`${ROOT} holds ${former.name}. It stays as it is.`);
    step(0, 'Folder');
    ROOT = path.resolve(await ask('Where should Tidier go?', path.join(os.homedir(), brand.slug)));

    if (isTidier(ROOT) && isApp(ROOT)) {
      info(`Tidier is already in ${ROOT}`);
    } else {
      if (fs.existsSync(ROOT) && fs.readdirSync(ROOT).length) {
        fail(`${ROOT} holds something else. Run this again and pick another folder.`);
      }
      if (!which('git')) {
        warn('git is needed to get the code, but it is not installed');
        failWithInstallHint(['git']);
      }
      info(`Getting Tidier into ${ROOT}...`);
      run(`git clone --branch "${brand.branch}" https://github.com/${brand.repo}.git "${ROOT}"`);
      if (!isTidier(ROOT)) {
        fail(`The branch ${brand.branch} of github.com/${brand.repo} is not Tidier. Nothing was installed.\n    You can delete ${ROOT}.`);
      }
      info('Got it');
    }
  }

  const formerRoot = findFormer();
  if (formerRoot) {
    console.log(`\n  ${former.name} is in ${formerRoot}. Both can run beside each other: Tidier has its own ports, projects and data.`);
    console.log(`  ${B}cd ${ROOT} && ./tidier move check${R} shows what would move to Tidier. It changes nothing.`);
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 1: System dependencies
  // ─────────────────────────────────────────────────────────────────
  step(1, 'What Tidier needs');

  const depCmds = ['python3', 'tmux', 'openssl', 'git'];
  const missing = depCmds.filter(cmd => !which(cmd));

  if (missing.length) {
    failWithInstallHint(missing);
  } else {
    info('python3, tmux, openssl and git are there');
  }
  const venvDir = path.join(ROOT, '.venv');
  const pip = path.join(venvDir, 'bin', 'pip');
  const python = fs.existsSync(pip) ? null : needPython();

  // Ports. Those in an .env that is there are checked by run.sh, once our own processes have ended.
  const ports = { FRONTEND_PORT: brand.ports.page, PORT: brand.ports.backend };
  if (!fs.existsSync(path.join(ROOT, '.env'))) {
    for (const [name, what] of [['FRONTEND_PORT', 'the page'], ['PORT', 'the server behind it']]) {
      for (let taken; (taken = portTaken(ROOT, ports[name]));) {
        warn(taken);
        let free = brand.ports.remote + 1;
        while (portTaken(ROOT, free) || Object.values(ports).includes(free)) free++;
        ports[name] = Number(await ask(`Another port for ${what}`, String(free))) || free;
      }
    }
    const remote = portTaken(ROOT, brand.ports.remote);
    if (remote) warn(`${remote} Tidier needs that port only for Claude Duet; TIDIER_REMOTE_MCP_PORT in .env changes it.`);
    info(`Ports: ${ports.FRONTEND_PORT} for the page, ${ports.PORT} for the server behind it`);
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 2: Claude Code CLI
  // ─────────────────────────────────────────────────────────────────
  step(2, 'Claude Code');

  if (which('claude')) {
    const ver = run('claude --version 2>/dev/null || echo unknown', { quiet: true });
    info(`Claude Code ${(ver || '').trim()}`);
  } else {
    warn('Claude Code is not installed');
    if (await confirm('Install it now? (npm install -g @anthropic-ai/claude-code)')) {
      run('npm install -g @anthropic-ai/claude-code');
      info('Claude Code installed');
    } else {
      warn('Skipped. Later: npm install -g @anthropic-ai/claude-code');
    }
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 3: pm2 (process manager)
  // ─────────────────────────────────────────────────────────────────
  step(3, 'pm2, which keeps Tidier running');

  if (which('pm2')) {
    info('pm2 is there');
  } else {
    info('Installing pm2…');
    run('npm install -g pm2');
    info('pm2 installed');
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 4: Python virtual environment + dependencies
  // ─────────────────────────────────────────────────────────────────
  step(4, 'Python packages');

  if (python) run(`${python} -m venv "${venvDir}"`);

  info('Installing…');
  run(`"${pip}" install --upgrade pip -q`, { quiet: true });
  run(`"${pip}" install -q -r "${path.join(ROOT, 'orchestrator', 'requirements.txt')}"`);
  info('Python packages installed');

  // ─────────────────────────────────────────────────────────────────
  // Step 5: Frontend dependencies
  // ─────────────────────────────────────────────────────────────────
  step(5, 'The app');

  info('Installing its packages…');
  // Without --no-save a newer npm rewrites the lock file, and then git can't get the next version.
  run('npm install --no-save', { cwd: path.join(ROOT, 'frontend') });
  info('Packages installed');

  // ─────────────────────────────────────────────────────────────────
  // Step 6: Configuration (.env)
  // ─────────────────────────────────────────────────────────────────
  step(6, 'Settings');

  const envFile = path.join(ROOT, '.env');
  const envExample = path.join(ROOT, '.env.example');

  if (fs.existsSync(envFile)) {
    info('.env is there and stays as it is');
  } else {
    let envContent = fs.readFileSync(envExample, 'utf8');

    // Projects directory
    const defaultProjectsDir = process.env.TIDIER_PROJECTS_DIR || path.join(os.homedir(), `${brand.slug}-projects`);
    let projectsDir;
    for (;;) {
      projectsDir = path.resolve((await ask('Where do you keep your projects?', defaultProjectsDir)).replace(/^~(?=\/|$)/, os.homedir()));
      const theirs = formerRoot && setting(formerRoot, 'HOST_PROJECTS_DIR', path.join(os.homedir(), `${former.slug}-projects`));
      if (!theirs || !`${projectsDir}/`.startsWith(`${path.resolve(theirs)}/`)) break;
      const taken = `${former.name} uses that folder. Pick another one, or take its projects over later with ./tidier move.`;
      if (nobody) fail(taken);
      warn(taken);
    }
    envContent = envContent.replace(/^HOST_PROJECTS_DIR=.*$/m, () => `HOST_PROJECTS_DIR=${quoted(projectsDir)}`);
    fs.mkdirSync(projectsDir, { recursive: true });
    info(`Projects: ${projectsDir}`);

    const openaiKey = await ask('OpenAI key for voice input (Enter to skip)', '');
    if (openaiKey) envContent = envContent.replace(/^OPENAI_API_KEY=.*$/m, () => `OPENAI_API_KEY=${openaiKey}`);
    info(openaiKey ? 'Voice input is on' : 'No voice input. You can add OPENAI_API_KEY to .env later');

    for (const [name, port] of Object.entries(ports)) {
      envContent = envContent.replace(new RegExp(`^${name}=.*$`, 'm'), `${name}=${port}`);
    }
    envContent = envContent.replace(/^(CORS_ORIGINS=https:\/\/localhost:).*$/m, `$1${ports.FRONTEND_PORT}`);
    fs.writeFileSync(envFile, envContent, { mode: 0o600 });
    info(`Settings are in ${envFile}`);
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 7: Required directories
  // ─────────────────────────────────────────────────────────────────
  for (const dir of ['data', 'logs', 'backups', 'project-configs']) {
    fs.mkdirSync(path.join(ROOT, dir), { recursive: true });
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 8: SSL certificates
  // ─────────────────────────────────────────────────────────────────
  step(7, 'Certificate');

  const certsDir = path.join(ROOT, 'certs');
  let address = process.env.TIDIER_ADDRESS || lanAddress();
  if (fs.existsSync(path.join(certsDir, 'selfsigned.crt'))) {
    info('There is one already');
  } else {
    console.log(`  ${DIM}Your phone needs a secure connection. I'm making a certificate for it.${R}`);
    address = await ask("This computer's address in your network", address);
    fs.mkdirSync(certsDir, { recursive: true });

    run(
      `openssl req -x509 -nodes -days 365 -newkey rsa:2048 ` +
      `-keyout "${path.join(certsDir, 'selfsigned.key')}" ` +
      `-out "${path.join(certsDir, 'selfsigned.crt')}" ` +
      `-subj "/CN=${brand.slug}" ` +
      `-addext "subjectAltName=DNS:${brand.slug},DNS:localhost,IP:127.0.0.1,IP:${address}"`,
      { quiet: true }
    );
    info('Certificate made');

    // Trust certificate
    if (!nobody && await confirm('Trust the certificate on this computer? (asks for your sudo password)')) {
      const cert = path.join(certsDir, 'selfsigned.crt');
      const trusted = PLATFORM === 'darwin'
        ? run(`sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain "${cert}"`, { allowFail: true }) !== null
        : fs.existsSync('/usr/local/share/ca-certificates')
          && run(`sudo cp "${cert}" /usr/local/share/ca-certificates/${brand.slug}.crt`, { allowFail: true }) !== null
          && run('sudo update-ca-certificates 2>/dev/null', { allowFail: true, quiet: true }) !== null;
      if (trusted) info('This computer trusts it');
      else warn("That didn't work. The browser will warn you at the first visit.");
    } else {
      warn('Skipped. The browser will warn you at the first visit.');
      if (PLATFORM === 'darwin') {
        console.log(`  ${DIM}Later: sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain certs/selfsigned.crt${R}`);
      }
    }
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 9: Project registry
  // ─────────────────────────────────────────────────────────────────
  const registryFile = path.join(ROOT, 'project-configs', 'registry.yaml');
  const registryExample = path.join(ROOT, 'project-configs', 'registry.yaml.example');
  if (!fs.existsSync(registryFile) && fs.existsSync(registryExample)) {
    fs.copyFileSync(registryExample, registryFile);
  }

  // ─────────────────────────────────────────────────────────────────
  // Step 10: Claude CLI auth check
  // ─────────────────────────────────────────────────────────────────
  step(8, 'Sign in to Claude Code');

  const credFile = path.join(os.homedir(), '.claude', '.credentials.json');
  if (!fs.existsSync(credFile)) {
    // A Mac keeps the login in its keychain, so there it may be fine without the file.
    if (PLATFORM !== 'darwin') warn("You're not signed in to Claude Code.");
    await ask(`${PLATFORM === 'darwin' ? 'If you have not signed in yet: open' : 'Open'} a second terminal, run claude, sign in, then press Enter here`, '');
  }
  if (fs.existsSync(credFile)) info('Signed in');
  else if (PLATFORM !== 'darwin') warn('Skipped. Run claude once and sign in before you start Tidier.');

  // ─────────────────────────────────────────────────────────────────
  // Step 11: Start
  // ─────────────────────────────────────────────────────────────────
  const port = setting(ROOT, 'PORT', brand.ports.backend);
  const fport = setting(ROOT, 'FRONTEND_PORT', brand.ports.page);
  const page = `https://${address}:${fport}`;

  step(9, 'Start');
  const startNow = await confirm('Start Tidier now?');
  if (startNow) {
    process.chdir(ROOT);
    run(`bash "${path.join(ROOT, 'run.sh')}" start`);

    step(10, 'Password');
    await setWebPassword(port, fport);
  }

  // Start with the computer. Asked even if Tidier wasn't started now.
  //
  // More than convenience: pm2 startup moves the pm2 daemon into a systemd
  // service (Linux) or launchd agent (macOS), out of the terminal it was
  // started in. On Linux systemd-oomd can end that terminal's whole cgroup when
  // memory runs short, and the server and the page with it.
  console.log();
  if (await confirm('Start Tidier when this computer starts?')) {
    if (startNow) run(`bash "${path.join(ROOT, 'run.sh')}" startup`, { allowFail: true });
    else info(`After the first start, run: cd ${ROOT} && ./tidier startup`);
  }

  // pm2's unit comes with OOMPolicy=stop: one agent process that runs out of
  // memory ends the whole unit, and all agents if tmux was started from it.
  const pm2Unit = `pm2-${os.userInfo().username}.service`;
  const policy = spawnSync('systemctl', ['show', pm2Unit, '-p', 'OOMPolicy', '--value'], { encoding: 'utf8' }).stdout;
  if ((policy || '').trim() === 'stop') {
    console.log(`
  ${DIM}If one agent runs out of memory, Linux may end all of them. To prevent that, run once:${R}

    ${B}sudo install -d /etc/systemd/system/${pm2Unit}.d${R}
    ${B}echo -e '[Service]\\nOOMPolicy=continue' | sudo tee /etc/systemd/system/${pm2Unit}.d/override.conf${R}
    ${B}sudo systemctl daemon-reload${R}`);
  }

  if (startNow) {
    console.log(`\n  ${GREEN}${B}Done.${R} Open ${B}${page}${R} on your phone and sign in.`);
  } else {
    console.log(`
  ${GREEN}${B}Done.${R} Start Tidier with ${B}cd ${ROOT} && ./tidier start${R}
  Then open ${B}${page}${R} right away and set a password:
  until you do, anyone who can reach this computer can use it.`);
  }
  console.log(`  ${DIM}./tidier in ${ROOT} shows all commands.${R}\n`);
}

main().catch(e => { fail(e.message); });
