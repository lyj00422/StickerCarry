'use strict';

const { mkdir } = require('node:fs/promises');
const { isAbsolute, join } = require('node:path');
const { createInterface } = require('node:readline');

let child;
let launch;
let number = 0;
let loginStatus = { state: 'idle' };
let loginStarted = false;
const pending = new Map();
const failure = code => Object.assign(new Error(code), { code });
const sessionDeadlines = {
  activate: { timeout: 25_000, code: 'qq_session_activation_timeout' },
  ready: { timeout: 35_000, code: 'qq_service_ready_timeout' },
};

async function startHost() {
  const root = process.env.QQWX_QQ_STATE_DIR;
  if (!root || !isAbsolute(root)) throw failure('qq_invalid_state_dir');
  const dataRoot = join(root, 'napuketto');
  loginStatus = { state: 'preparing' };
  await mkdir(dataRoot, { recursive: true });
  process.env.NAPUKETTO_SANDBOX_ROOT = dataRoot;
  const { resolveQqFiles, ensureQqFiles, launchSelfHost } = await import('./napuketto/loader/index.mjs');
  let qq;
  const onStage = detail => { loginStatus = { state: 'preparing', detail }; };
  try {
    const local = await resolveQqFiles({ dataRoot, autoDownload: false });
    const build = Number(local.version.split('-').at(-1));
    if (local.source === 'cached' || build >= 51802) qq = local;
  } catch {
    // Try cached/downloaded sources if the installed client is incomplete.
  }
  if (!qq) {
    try {
      qq = await ensureQqFiles({ dataRoot, onStage });
    } catch (error) {
      const message = String(error?.message || '');
      const code = /HTTP 403/i.test(message) ? 'qq_download_http_403'
        : /HTTP 404/i.test(message) ? 'qq_download_http_404'
        : /sha256|校验失败/i.test(message) ? 'qq_component_hash_failed'
          : /7z|解包|提取/i.test(message) ? 'qq_component_unpack_failed'
            : /ECONN|network|socket|timeout|下载/i.test(message) ? 'qq_download_network'
              : 'qq_component_unavailable';
      throw failure(code);
    }
  }
  loginStatus = {
    state: 'starting',
    detail: `QQ 组件已就绪：${qq.version} · ${qq.source === 'local' ? '本机安装' : '本机缓存'}`,
  };
  const host = await launchSelfHost({
    qq,
    kernelEntry: join(__dirname, 'napuketto', 'kernel', 'index.mjs'),
    cfgDir: join(dataRoot, 'account'),
    cwd: dataRoot,
    selfHost: true,
    selfHostEntry: join(__dirname, 'host.cjs'),
    diagnostics: false,
    nativeMediaPatch: false,
    extraEnv: { NAPUKETTO_DATA_ROOT: dataRoot },
    stdio: ['pipe', 'pipe', 'ignore'],
  });
  const running = host.child;
  child = running;
  let sessionTimer;
  let sessionTimedOut = false;
  running.stdin.on('error', () => {});
  running.once('close', () => {
    clearTimeout(sessionTimer);
    child = undefined;
    if (loginStatus.state !== 'error') {
      loginStatus = { state: 'error', code: 'qq_host_interrupted' };
    }
    for (const { reject } of pending.values()) reject(failure('qq_disconnected'));
    pending.clear();
  });
  createInterface({ input: running.stdout }).on('line', line => {
    if (!line.startsWith('QQWX ')) return;
    let message;
    try {
      message = JSON.parse(line.slice(5));
    } catch {
      return;
    }
    if (message.status) {
      if (sessionTimedOut) return;
      const next = message.status;
      if (next.state !== loginStatus.state || next.step !== loginStatus.step) {
        clearTimeout(sessionTimer);
        const deadline = next.state === 'authenticating' && sessionDeadlines[next.step];
        if (deadline) {
          sessionTimer = setTimeout(() => {
            sessionTimedOut = true;
            loginStatus = { state: 'error', code: deadline.code, step: next.step, scanned: true };
            running.kill();
          }, deadline.timeout);
        }
      }
      loginStatus = next;
      return;
    }
    const request = pending.get(message.id);
    if (!request) return;
    pending.delete(message.id);
    if (message.error) request.reject(failure(message.error));
    else request.resolve(message.result);
  });
}

function stopHost(running) {
  return new Promise(resolve => {
    const timer = setTimeout(() => running.kill(), 2000);
    running.once('close', () => {
      clearTimeout(timer);
      resolve();
    });
    running.stdin.end();
  });
}

async function login({ start, knownQr, statusOnly }) {
  if (statusOnly) {
    if (loginStarted && loginStatus.state === 'idle') {
      loginStatus = { state: 'error', code: 'qq_worker_interrupted' };
    }
    const { state, code, account, step } = loginStatus;
    return { state, code, account, step };
  }
  if (start) loginStarted = true;
  if (start && child && loginStatus.state === 'error') await stopHost(child);
  if (start && !child && !launch) {
    launch = startHost().catch(error => {
      loginStatus = {
        state: 'error',
        code: typeof error?.code === 'string' ? error.code : 'qq_component_unavailable',
      };
    }).finally(() => {
      launch = undefined;
    });
  } else if (start && child && loginStatus.state === 'awaiting_scan') {
    await requestHost('refresh', {});
  }
  if (loginStatus.qr && loginStatus.qr === knownQr) {
    return { state: loginStatus.state, qr: loginStatus.qr };
  }
  return loginStatus;
}

function requestHost(method, params) {
  const running = child;
  if (!running?.stdin.writable) throw failure('qq_disconnected');
  return new Promise((resolve, reject) => {
    const id = ++number;
    pending.set(id, { resolve, reject });
    running.stdin.write(`${JSON.stringify({ id, method, params })}\n`, error => {
      if (error && pending.delete(id)) reject(failure('qq_disconnected'));
    });
  });
}

async function handle({ method, params }) {
  if (method === 'login') return login(params);
  if (!['list', 'add', 'reorder', 'delete'].includes(method)) throw failure('qq_unknown_method');
  if (loginStatus.state !== 'succeeded') throw failure('qq_login_required');
  return requestHost(method, params);
}

const input = createInterface({ input: process.stdin });
input.on('close', async () => {
  if (child) await stopHost(child);
  process.exit(0);
});
void awaitRequests();
async function awaitRequests() {
  for await (const line of input) {
    let request;
    try {
      request = JSON.parse(line);
      const result = await handle(request);
      process.stdout.write(`${JSON.stringify({ id: request.id, result })}\n`);
    } catch (error) {
      process.stdout.write(`${JSON.stringify({ id: request?.id, error: { code: error.code ?? 'qq_runtime_error' } })}\n`);
    }
  }
}
