'use strict';

const el = id => document.getElementById(id);
const api = () => window.pywebview.api;
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const pageSize = 54;
const previewWorkers = 4;
const selection = new Set();
const previewCache = new Map();
const folderButtons = new Map();
const cardButtons = new Map();
const sessions = { wechat: { state: 'checking' }, qq: { state: 'checking' } };

const platforms = {
  wechat: { short: 'WX', name: '微信', exportLabel: '导出微信收藏' },
  qq: { short: 'QQ', name: 'QQ', exportLabel: '导出 QQ 收藏' },
};
const routes = {
  wechat: { source: 'qq', target: 'wechat' },
  'to-qq': { source: 'wechat', target: 'qq' },
  'qq-to-qq': { source: 'qq', target: 'qq' },
  'wechat-to-wechat': { source: 'wechat', target: 'wechat' },
};
const emptyLibrary = () => ({ folders: [], items: [] });
let library = emptyLibrary();
let items = [];
let folder = null;
let page = 0;
let route = 'wechat';
let target = 'wechat';
let filter = 'all';
let managing = false;
let accountDialogPlatform;
let favoritesPlatform = 'qq';
let savedFavorites = null;
let favoriteDraft = [];
const selectedFavorites = new Set();
let favoriteAnchor = null;
let draggedFavorite = null;
let favoritesRequest = 0;
let favoritesLoading = false;
const favoritePreviews = new Map();
let busy = false;
let loading = false;
let loadFailed = false;
let navigation = 0;
let libraryRequest = 0;
let previewGeneration = 0;
let loginGeneration = 0;
let loginIntent = null;

const loginMessages = {
  idle: '等待登录', preparing: '正在准备 QQ 运行文件，首次使用可能需要下载…',
  starting: '正在生成二维码…', queued: '正在生成二维码…', resuming: '正在恢复登录…',
  retrying_start: '正在生成二维码…',
  reconnecting: '正在恢复已有微信授权…',
  awaiting_approval: '请在手机上确认登录',
  authenticating: '正在完成登录…', succeeded: '正在确认登录状态…',
  expired: '二维码已过期', failed: '登录失败', rejected: '手机端拒绝了此次登录',
  cancelled: '登录已取消', needs_login: '需要扫码登录',
};
const errorMessages = {
  native_backend_unavailable: '微信组件未安装，请按项目说明安装后重试',
  native_store_error: '无法打开微信资料，请检查资料目录或关闭正在使用它的应用',
  native_account_error: '无法初始化微信账号',
  native_runtime_error: '无法启动微信组件',
  work_dir_error: '无法读写应用工作目录',
  qq_runtime_missing: '找不到 QQ 后台组件，请使用包含运行组件的版本',
  qq_runtime_error: 'QQ 后台组件启动失败', qq_disconnected: 'QQ 已断开，请重新登录',
  qq_component_unavailable: '无法准备 QQ 登录组件，请检查网络后重试',
  qq_favorites_unavailable: '当前 QQ 组件无法读写收藏表情',
  qq_login_required: '请先登录目标 QQ', qq_login_failed: 'QQ 登录失败，请重新连接',
  wechat_login_required: '请先登录目标微信',
  target_account_changed: '目标账号已变化，请确认目标账号后重试。',
  source_export_not_found: '请先导出来源账号的收藏。',
  same_transfer_account: '请登录与来源不同的目标账号。',
  qq_add_rejected: 'QQ 拒绝收藏这张图片', qq_add_unconfirmed: '收藏列表尚未确认写入，任务已暂停',
  qq_list_failed: '读取 QQ 收藏列表失败', qq_timeout: '等待 QQ 响应超时',
  qq_export_image_unavailable: '下载 QQ 收藏原图失败，可以重新导出重试。',
  qq_reorder_unavailable: '当前 QQ 组件或收藏列表不支持排序。',
  qq_reorder_rejected: 'QQ 拒绝更新收藏顺序。',
  qq_reorder_unconfirmed: 'QQ 尚未确认新顺序，请刷新收藏。',
  qq_delete_unavailable: '当前 QQ 组件不支持删除收藏。',
  qq_delete_rejected: 'QQ 拒绝删除这张收藏表情。',
  favorite_delete_unconfirmed: '尚未确认删除结果，请刷新收藏。',
  favorites_changed: '收藏顺序已变化，请重新排序。',
  sticker_revision_mismatch: '收藏顺序已变化，请重新排序。',
  http_412: '收藏顺序已变化，请重新排序。',
  task_running: '请等当前任务结束后再退出登录。',
  cancelled: '任务已停止。',
  qq_image_unsupported: 'QQ 导入暂不支持该文件格式',
  http_409: '已有操作正在运行，稍后重试',
  login_lan_challenge_failed: '请将手机和电脑连接到同一个网络后重试',
  login_required: '微信已断开，重新扫码后即可继续',
  image_format_unsupported: '微信不支持该文件格式', image_source_too_large: '原图超过媒体大小限制',
  batch_file_changed: '文件已变化，请刷新列表后重试',
  import_history_error: '无法保存导入记录，请检查工作目录后重试',
  qq_file_error: '无法读取原图或写入临时目录',
  qq_staging_cleanup_failed: '无法清理 QQ 临时文件，导入已暂停',
  sticker_input_unsupported: '微信暂不支持该动画格式',
  sticker_output_size_limit: '生成的表情超过微信 1 MiB 限制',
  sticker_adjustment_required: '表情的尺寸、帧数或时长超过微信限制',
  job_wait_timeout: '等待确认超时，重试将查询原任务', registration_unconfirmed: '任务尚未得到微信确认',
};
const wechatStages = {
  account: '检查微信登录', 'login-attempts': '微信扫码登录', uploads: '处理原图上传',
  'sticker-preparations': '准备微信表情', 'custom-stickers': '访问微信收藏',
  'sticker-downloads': '读取微信原图', 'sticker-syncs': '同步微信收藏',
  jobs: '查询微信任务', media: '读取表情文件',
};
const unavailableReasons = {
  media_queue_full: '微信组件的媒体任务队列已满，稍后重试',
  profile_io_failed: '微信资料读写失败，请检查资料目录的权限和可用空间',
  profile_cipher_unavailable: '微信组件无法使用资料加密模块',
  media_encoder_unavailable: '微信组件缺少所需的媒体编码器',
  pagination_capacity_exceeded: '微信组件的查询容量已满，稍后重试',
};
const terminalLoginStates = new Set(['expired', 'failed', 'rejected', 'cancelled', 'needs_login', 'error']);
const connectionLabels = {
  checking: '检查中', succeeded: '已连接', reconnecting: '恢复中', error: '连接异常',
  preparing: '准备中', starting: '连接中', queued: '连接中', resuming: '恢复中',
  awaiting_scan: '待扫码', awaiting_approval: '待确认', authenticating: '验证中',
};

function knownError(code) {
  const key = typeof code === 'string' ? code.split(':').at(-1) : null;
  return Object.hasOwn(errorMessages, key) ? errorMessages[key] : null;
}

function describe(code) {
  if (typeof code === 'string' && (code === 'http_503' || code.startsWith('http_503:'))) {
    const [, stage, reason] = code.split(':');
    const action = wechatStages[stage] || '微信组件请求';
    const detail = unavailableReasons[reason] || '服务暂时无法处理请求，可稍后重试';
    return action + '失败。' + detail;
  }
  return knownError(code) || '暂时无法完成操作，请重试。';
}

function setText(id, text) {
  const node = el(id);
  if (node.textContent !== text) node.textContent = text;
}

function message(text, error = false) {
  setText('message', text);
  el('message').classList.toggle('error', error);
  el('message').parentElement.dataset.tone = error ? 'error' : 'neutral';
}

function isAccountTransfer() {
  return routes[route].source === target;
}

function targetLogin() {
  const session = sessions[target];
  return session.state === 'succeeded' ? session.account : null;
}

function sourceAccount() {
  return library.folders.find(item => item.path === folder)?.account;
}

function pendingImports() {
  return library.items.filter(item => !item.imported && (!isAccountTransfer() || item.folders.includes(folder)));
}

function renderConnection(platform) {
  const session = sessions[platform];
  const app = platforms[platform].short;
  const label = connectionLabels[session.state] || '未连接';
  const account = session.state === 'succeeded' ? session.account : '';
  if (platform === 'qq') setText('qq-account', 'QQ ' + (account || label));
  const button = el(`${platform}-connect`);
  const state = el(`${platform}-session`);
  setText(state.id, label);
  state.dataset.state = session.state;
  const name = `${app} ${label}${account ? ` · ${account}` : ''}`;
  button.setAttribute('aria-label', name);
  button.title = session.code ? `${name}\n${describe(session.code)}` : name;
}

function updateConnection(platform, status) {
  const previous = sessions[platform];
  sessions[platform] = { state: status.state, code: status.code, account: status.account };
  renderConnection(platform);
  if (!el('workspace').hidden && isAccountTransfer() && platform === target) updateControls();
  return platform === target && previous.account !== status.account;
}

async function watchConnection(platform) {
  while (true) {
    if (loginIntent?.platform !== platform || loginIntent.finished) {
      const current = loginGeneration;
      let status;
      try {
        status = await api().connection(platform);
      } catch (error) {
        status = { state: 'error', code: error.message };
      }
      if (loginGeneration === current && updateConnection(platform, status)
          && !el('workspace').hidden && !busy) {
        if (managing) {
          clearFavoriteView();
          message('目标账号已变化，请重新打开收藏管理。', true);
        }
        void loadLibrary();
      }
    }
    await wait(2000);
  }
}

function showScreen(screen, focus) {
  for (const id of ['welcome', 'workspace', 'sign-in']) el(id).hidden = id !== screen;
  if (focus) focus.focus({ preventScroll: true });
}

function invalidateNavigation() {
  ++navigation;
  ++previewGeneration;
  ++loginGeneration;
  loginIntent = null;
}

function openDirection(id, focus = el('folder-title')) {
  invalidateNavigation();
  clearFavoriteView();
  const { source, target: platform } = routes[id];
  route = id;
  target = platform;
  setFilter('all');
  library = emptyLibrary();
  folder = null;
  page = 0;
  selection.clear();
  previewCache.clear();
  loadFailed = false;
  loading = true;

  const accountTransfer = isAccountTransfer();
  setText('route-source', platforms[source].short);
  setText('route-target', platforms[platform].short);
  el('route-source').dataset.platform = source;
  el('route-target').dataset.platform = platform;
  const directionAction = accountTransfer ? '选择迁移方向' : '切换导入方向';
  el('direction-toggle').title = directionAction;
  el('direction-toggle').setAttribute('aria-label', `${platforms[source].short} 到 ${platforms[platform].short}，${directionAction}`);
  setText('export', accountTransfer ? '导出当前账号收藏' : platforms[source].exportLabel);
  el('transfer-accounts').hidden = !accountTransfer;
  el('add').hidden = accountTransfer;
  el('manage-favorites').hidden = accountTransfer;
  el('qq-account').hidden = accountTransfer;
  for (const key of Object.keys(platforms)) el(`${key}-connect`).hidden = accountTransfer && key !== platform;
  setFavoriteMode();
  showErrors([]);
  message('');
  renderFolders();
  renderGrid();
  showScreen('workspace', focus);
  void loadLibrary();
}

function showQr(visible) {
  el('qr').parentElement.hidden = !visible;
}

function returnFromLogin(focus) {
  ++loginGeneration;
  loginIntent = null;
  showQr(false);
  el('qr').removeAttribute('src');
  showWorkspaceFocus(focus);
}

function showWorkspaceFocus(focus) {
  showScreen('workspace', focus && !focus.disabled ? focus : el('folder-title'));
}

function openAccount(platform, trigger) {
  const session = sessions[platform];
  if (session.state !== 'succeeded' && session.state !== 'reconnecting') {
    void signIn(platform, null, trigger);
    return;
  }
  accountDialogPlatform = platform;
  setText('account-dialog-title', platforms[platform].name + '账号');
  setText('account-dialog-status', session.account || connectionLabels[session.state]);
  el('account-dialog').showModal();
}

async function signIn(platform, onSuccess, trigger, refresh = false) {
  const current = ++loginGeneration;
  loginIntent = { platform, onSuccess, trigger };
  const app = platforms[platform].name;

  const loginTimeout = 5 * 60 * 1000;
  let deadline = Date.now() + loginTimeout;
  const preparationDeadline = Date.now() + 30 * 60 * 1000;
  let knownQr = null;
  let start = true;
  let showedLogin = false;
  if (!el('sign-in').hidden) {
    showQr(false);
    el('qr').removeAttribute('src');
    el('retry').hidden = true;
    setText('login-status', loginMessages.starting);
  }
  while (current === loginGeneration) {
    let status;
    try {
      status = await (platform === 'qq' ? api().login_qq(start, knownQr) : api().login(start, knownQr, refresh));
    } catch (error) {
      status = { state: 'error', code: error.message };
    }
    if (current !== loginGeneration) return;
    refresh = false;
    const now = Date.now();
    if (status.state === 'preparing' && now < preparationDeadline) deadline = now + loginTimeout;
    if (status.state !== 'succeeded' && now > deadline) status = { state: 'expired' };
    const qqChanged = updateConnection(platform, status);
    if (status.state === 'succeeded') {
      if (!el('sign-in').hidden) returnFromLogin(onSuccess ? null : trigger);
      else {
        ++loginGeneration;
        loginIntent = null;
      }
      if (qqChanged && !managing) {
        const currentDirection = navigation;
        await loadLibrary();
        if (currentDirection !== navigation || current + 1 !== loginGeneration) return;
      }
      if (onSuccess) await onSuccess();
      return;
    }
    if (!showedLogin) {
      showedLogin = true;
      setText('login-title', `连接${app}`);
      el('qr').alt = `${app}登录二维码`;
      el('retry').hidden = true;
      el('qr').removeAttribute('src');
      showScreen('sign-in', el('login-title'));
    }
    const restoring = status.state === 'reconnecting';
    if (status.image && status.qr !== knownQr) {
      el('qr').src = status.image;
      knownQr = status.qr;
    }
    const awaitingScan = status.state === 'awaiting_scan' || status.state === 'awaiting_approval';
    showQr(awaitingScan && Boolean(knownQr) && status.qr === knownQr);
    const terminal = terminalLoginStates.has(status.state);
    const label = status.state === 'awaiting_scan' ? `请使用手机${app}扫码` : loginMessages[status.state];
    const text = status.code ? describe(status.code) : label || '暂时无法连接，请重试。';
    setText('login-status', text);
    el('login-status').classList.toggle('error', terminal);
    const canRefresh = status.state === 'awaiting_scan';
    setText('retry', canRefresh ? '刷新二维码' : '重试');
    el('retry').hidden = !canRefresh && !terminal;
    if (terminal) {
      loginIntent.finished = true;
      return;
    }
    start = restoring || status.state === 'retrying_start';
    await wait(1300);
  }
}

async function loadLibrary() {
  const current = navigation;
  const request = ++libraryRequest;
  loading = true;
  loadFailed = false;
  updateControls();
  updateEmptyState();
  try {
    const next = await api().library(target);
    if (current !== navigation || request !== libraryRequest) return;
    if (isAccountTransfer()) {
      const folders = next.folders.filter(item => item.platform === target && item.account);
      const accounts = new Map(folders.map(item => [item.path, item.account]));
      const destination = targetLogin();
      const stickers = [];
      for (const item of next.items) {
        const source = item.folders.find(path => accounts.has(path));
        if (source) stickers.push({ ...item, imported: Boolean(
          destination && destination !== accounts.get(source) && item.imported
        ) });
      }
      library = { folders, items: stickers };
    } else {
      library = next;
    }
    previewCache.clear();
    const available = new Set(library.items.filter(item => !item.imported).map(item => item.id));
    for (const id of selection) {
      if (!available.has(id)) selection.delete(id);
    }
    if (folder && !library.folders.some(item => item.path === folder)) folder = null;
    renderFolders();
    renderGrid();
  } catch (error) {
    if (current !== navigation || request !== libraryRequest) return;
    loadFailed = true;
    message(`无法读取表情库 · ${describe(error.message)}`, true);
  } finally {
    if (current === navigation && request === libraryRequest) {
      loading = false;
      updateControls();
      updateEmptyState();
    }
  }
}

function updateControls() {
  const locked = busy || loading;
  const accountTransfer = isAccountTransfer();
  let canImport = true;
  if (accountTransfer) {
    const source = sourceAccount();
    const destination = source ? targetLogin() : null;
    const onSource = Boolean(source && source === destination);
    canImport = Boolean(source && destination && !onSource);
    setText('transfer-source', `来源账号 · ${source || '待导出'}`);
    setText('transfer-target', `目标账号 · ${onSource ? '待切换' : destination || '待登录'}`);
    setText('switch-target', destination ? '切换目标账号' : '登录目标账号');
    el('switch-target').disabled = locked || !source;
  }
  setText('selection', selection.size ? `已选 ${selection.size} 张` : '');
  el('register').disabled = locked || !canImport || !selection.size;
  el('register-all').disabled = locked || !canImport || folder === null || !pendingImports().length;
  el('select-folder').disabled = locked || !items.some(item => !item.imported);
  el('clear').disabled = !selection.size;
  el('export').disabled = locked || favoritesLoading || managing;
  el('manage-favorites').disabled = busy || favoritesLoading;
  el('qq-account').disabled = busy || favoritesLoading;
  if (managing) renderFavoriteControls();
  for (const id of ['add', 'reload']) el(id).disabled = locked;
  for (const id of ['home', 'direction-toggle', 'qq-connect', 'wechat-connect']) el(id).disabled = busy || favoritesLoading;
}

function updateEmptyState() {
  el('empty').hidden = items.length > 0;
  if (items.length) return;
  if (loading) {
    setText('empty-title', '正在读取表情库…');
  } else if (loadFailed) {
    setText('empty-title', '无法读取表情库');
  } else if (folder === null) {
    setText('empty-title', isAccountTransfer()
      ? '先导出来源账号的收藏，再登录另一个账号导入。'
      : '可直接导出收藏，或从左侧选择文件夹。');
  } else if (filter !== 'all') {
    setText('empty-title', filter === 'imported' ? '暂无已导入表情' : '暂无待导入表情');
  } else {
    setText('empty-title', '暂无表情');
  }
}

function renderFolders() {
  const folders = isAccountTransfer() ? library.folders : [{ path: '', name: '全部表情' }, ...library.folders];
  folderButtons.clear();
  const buttons = folders.map(item => {
    const button = document.createElement('button');
    const icon = document.createElement('span');
    const name = document.createElement('span');
    button.className = 'folder';
    button.dataset.depth = item.depth || 0;
    button.type = 'button';
    button.title = item.path || item.name;
    button.setAttribute('aria-current', String(item.path === folder));
    icon.className = 'folder-icon';
    icon.setAttribute('aria-hidden', 'true');
    name.className = 'ellipsis';
    name.textContent = item.name;
    button.append(icon, name);
    folderButtons.set(item.path, button);
    button.addEventListener('click', () => {
      if (managing && !leaveDraft()) return;
      clearFavoriteView();
      if (folder === item.path) { renderGrid(); return; }
      if (isAccountTransfer()) selection.clear();
      folderButtons.get(folder)?.setAttribute('aria-current', 'false');
      folder = item.path;
      page = 0;
      button.setAttribute('aria-current', 'true');
      renderGrid();
    });
    return button;
  });
  el('folders').replaceChildren(...buttons);
}

function updateSelection() {
  for (const [id, button] of cardButtons) {
    button.setAttribute('aria-pressed', String(selection.has(id)));
  }
  updateControls();
}

function createCard(item) {
  const button = document.createElement(item.imported ? 'div' : 'button');
  const preview = document.createElement('span');
  const mark = document.createElement('span');
  const label = item.imported ? `${item.name} · 已导入` : item.name;
  button.className = 'card';
  button.title = label;
  button.setAttribute('aria-label', label);
  preview.className = 'preview';
  preview.setAttribute('aria-hidden', 'true');
  mark.className = 'card-mark';
  mark.textContent = '✓';
  mark.setAttribute('aria-hidden', 'true');
  button.append(preview, mark);
  if (item.imported) {
    button.classList.add('imported');
    button.setAttribute('role', 'img');
    return { id: item.id, button, preview };
  }
  button.type = 'button';
  button.setAttribute('aria-pressed', String(selection.has(item.id)));
  button.addEventListener('click', () => {
    if (selection.has(item.id)) selection.delete(item.id);
    else selection.add(item.id);
    button.setAttribute('aria-pressed', String(selection.has(item.id)));
    updateControls();
  });
  cardButtons.set(item.id, button);
  return { id: item.id, button, preview };
}

function renderGrid() {
  const activeFolder = library.folders.find(item => item.path === folder);
  const folderItems = folder === null ? [] :
    activeFolder ? library.items.filter(item => item.folders.includes(folder)) : library.items;
  items = folderItems.filter(item => filter === 'all' || Boolean(item.imported) === (filter === 'imported'));
  const folderTitle = activeFolder?.name || (folder === null ? '选择文件夹' : '全部表情');
  setText('folder-title', folderTitle);
  el('folder-title').title = folderTitle;
  const pages = Math.max(1, Math.ceil(items.length / pageSize));
  page = Math.min(page, pages - 1);
  setText('page', `${page + 1} / ${pages}`);
  el('prev').disabled = page === 0;
  el('next').disabled = page + 1 >= pages;
  el('page').parentElement.hidden = pages === 1;
  updateEmptyState();

  cardButtons.clear();
  const current = ++previewGeneration;
  const cards = items.slice(page * pageSize, (page + 1) * pageSize).map(createCard);
  el('grid').replaceChildren(...cards.map(card => card.button));
  el('grid-wrap').scrollTop = 0;
  for (let index = 0; index < Math.min(previewWorkers, cards.length); index++) {
    void fillPreviews(cards, index, current, target);
  }
  updateControls();
}

function setFilter(value) {
  filter = value;
  for (const button of el('import-filter').querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.filter === filter));
  }
}

async function fillPreviews(cards, index, current, platform) {
  for (; index < cards.length && current === previewGeneration; index += previewWorkers) {
    const { id, preview } = cards[index];
    let src = previewCache.get(id);
    if (src === undefined) {
      try {
        src = await api().thumbnail(id, platform);
      } catch {
        src = null;
      }
      if (current !== previewGeneration) return;
      if (previewCache.size >= pageSize * 4) previewCache.delete(previewCache.keys().next().value);
      previewCache.set(id, src);
    }
    if (src) {
      const image = document.createElement('img');
      image.alt = '';
      image.decoding = 'async';
      image.src = src;
      preview.append(image);
    } else {
      preview.append('预览不可用');
    }
  }
}

async function pick() {
  const current = navigation;
  try {
    const result = await api().choose_folder();
    if (result.ok && current === navigation) {
      folder = result.path;
      page = 0;
      await refreshLibrary();
    }
  } catch (error) {
    if (current === navigation) message(describe(error.message), true);
  }
}

function refreshLibrary() {
  message('');
  return loadLibrary();
}

async function run(kind, ids) {
  if (busy) return;
  const registerArgs = [ids, target];
  if (kind === 'register' && isAccountTransfer()) {
    const source = sourceAccount();
    const destination = targetLogin();
    if (!source || !destination || source === destination) return;
    registerArgs.push(source, destination);
  }
  busy = true;
  updateControls();
  showErrors([]);
  el('stop').hidden = false;
  el('stop').disabled = false;
  const progress = el('progress');
  progress.hidden = false;
  progress.removeAttribute('value');
  message({
    register: '正在添加到收藏…',
    favorites: '正在应用收藏修改…',
  }[kind] || '正在导出原图…');
  try {
    let start;
    if (kind === 'export') start = await api().export_qq();
    else if (kind === 'favorites') start = await api().apply_favorite_changes(target, savedFavorites.revision, favoriteDraft.map(item => item.id));
    else if (kind === 'export_wechat') start = await api().export_wechat();
    else start = await api().register(...registerArgs);
    if (!start.ok) throw new Error(describe(start.error));
    while (true) {
      const task = await api().task();
      if (!task.running) {
        await finishTask(kind, task);
        break;
      }
      if (task.total) {
        progress.max = task.total;
        progress.value = task.processed;
        message((kind === 'register' ? '已确认 ' + task.done : '已处理 ' + task.processed) + ' / ' + task.total + ' 张');
      }
      await wait(450);
    }
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    progress.hidden = true;
    el('stop').hidden = true;
    updateControls();
    void drainFavoritePreviews();
  }
}

async function finishTask(kind, task) {
  const result = task.result;
  if (kind === 'favorites') {
    if (!result.ok) {
      await loadFavorites(target);
      message(describe(result.error || result.status), true);
      return;
    }
    useFavoriteCollection(result.collection);
    renderFavorites();
    message('收藏修改已应用。');
    return;
  }
  if (kind === 'register') {
    await loadLibrary();
    const confirmed = new Set(task.confirmed_ids || []);
    for (const id of confirmed) selection.delete(id);
    if (confirmed.size) {
      for (const item of library.items) {
        if (confirmed.has(item.id)) item.imported = true;
      }
      renderGrid();
    }
    const total = result.total ?? task.total;
    const done = result.done ?? task.done ?? 0;
    const skipped = (result.results || []).filter(item => item.status === 'already_exists').length;
    const failures = (result.results || []).filter(item => !item.ok);
    const ended = { done: '完成', partial: '处理完成', paused: '已暂停', cancelled: '已停止' };
    const error = result.error || failures.find(item => item.error?.startsWith('http_503'))?.error;
    const prefix = error ? describe(error) : ended[result.status] || describe(result.status);
    const skippedHint = skipped ? ` · 跳过 ${skipped} 张已有表情` : '';
    const refreshHint = loadFailed ? ' · 表情库刷新失败，请重试' : '';
    message(`${prefix} · 已确认 ${done} / ${total} 张${skippedHint}${refreshHint}`, !result.ok || loadFailed);
    showErrors(failures);
    return;
  }
  if (result.folder) {
    if (isAccountTransfer() && !result.account) {
      throw new Error('暂时无法识别来源账号，请重新登录后导出。');
    }
    if (isAccountTransfer() && folder !== result.folder) selection.clear();
    folder = result.folder;
    page = 0;
  }
  await loadLibrary();
  const stopped = result.cancelled ? '已停止 · ' : '';
  const refreshHint = loadFailed ? ' · 表情库刷新失败，请重试' : '';
  if (kind === 'export') {
    if (typeof result.copied !== 'number') throw new Error(describe(result.error || result.status));
    const summary = `导出 ${result.copied} 张，复用 ${result.reused} 张，失败 ${result.failed.length} 张`;
    message(stopped + summary + refreshHint, loadFailed || result.failed.length > 0);
    showErrors(result.failed);
  } else {
    if (typeof result.exported !== 'number') throw new Error(describe(result.error || result.status));
    const summary = `已导出 ${result.exported} / ${result.total} 张，跳过 ${result.skipped.length} 张`;
    message(stopped + summary + refreshHint, loadFailed || result.skipped.length > 0);
    showErrors(result.skipped.map(item => ({ ...item, error: item.reason })));
  }
}

function showErrors(items) {
  const list = el('error-list');
  list.replaceChildren();
  for (const item of items) {
    const li = document.createElement('li');
    li.textContent = `${item.name || `第 ${item.index} 张`} · ${describe(item.error)}`;
    list.append(li);
  }
  el('errors').open = false;
  el('errors').hidden = !list.childElementCount;
}

function favoritesDirty() {
  return savedFavorites && (favoriteDraft.length !== savedFavorites.items.length ||
    favoriteDraft.some((item, index) => item.id !== savedFavorites.items[index].id));
}

function leaveDraft() {
  return !favoritesDirty() || window.confirm('放弃尚未应用的收藏修改？');
}

function favoriteStatus(text, error = false) {
  message(text, error);
}

function renderFavoriteControls() {
  const locked = busy || favoritesLoading;
  const editable = Boolean(savedFavorites?.canReorder && favoriteDraft.length > 1 && !locked);
  const selected = editable && selectedFavorites.size === 1;
  const dirty = favoritesDirty();
  const removed = savedFavorites ? savedFavorites.items.length - favoriteDraft.length : 0;
  const counts = savedFavorites ? [`${favoriteDraft.length} 张收藏表情`] : [];
  if (selectedFavorites.size) counts.push(`已选 ${selectedFavorites.size} 张`);
  if (removed) counts.push(`待删除 ${removed} 张`);
  setText('favorites-count', counts.join(' · '));
  el('favorites-position').disabled = !selected;
  el('favorites-position').max = favoriteDraft.length;
  el('favorites-move').disabled = !selected;
  el('favorites-delete').disabled = locked || !savedFavorites?.canDelete || !selectedFavorites.size;
  el('favorites-delete').title = savedFavorites && !savedFavorites.canDelete
    ? describe('qq_delete_unavailable') : '从修改草稿中移除所选表情';
  el('favorites-context-delete').disabled = el('favorites-delete').disabled;
  el('favorites-reset').disabled = locked || !dirty;
  el('favorites-apply').disabled = locked || !dirty;
  el('home').disabled = locked;
  el('manage-favorites').disabled = locked;
  el('reload').disabled = locked;
  el('favorites-grid').setAttribute('aria-busy', String(locked));
  for (const button of el('favorites-grid').querySelectorAll('button')) {
    button.disabled = locked;
    button.draggable = editable;
    button.setAttribute('aria-pressed', String(selectedFavorites.has(button.dataset.id)));
  }
}

function clearFavoriteView() {
  if (!managing) return;
  managing = false;
  ++favoritesRequest;
  favoritesLoading = false;
  savedFavorites = null;
  favoriteDraft = [];
  selectedFavorites.clear();
  favoriteAnchor = null;
  el('favorites-context-delete').hidden = true;
  draggedFavorite = null;
  favoriteObserver.disconnect();
  favoritePreviews.clear();
  setFavoriteMode();
}

function setFavoriteMode() {
  el('grid-wrap').hidden = managing;
  el('favorites-wrap').hidden = !managing;
  el('favorites-actions').hidden = !managing;
  el('import-filter').parentElement.hidden = managing;
  el('selection').closest('.library-actions').hidden = managing;
  setText('manage-favorites', managing ? '返回表情库' : target === 'qq' ? '管理 QQ 收藏' : '管理微信收藏');
  el('reload').title = managing ? '刷新收藏' : '刷新表情库';
}

const favoriteObserver = new IntersectionObserver(entries => {
  for (const { target: tile, isIntersecting } of entries) {
    if (!isIntersecting) continue;
    favoriteObserver.unobserve(tile);
    const { id, platform } = tile.dataset;
    if (!favoritePreviews.has(id)) {
      const generation = favoritesRequest;
      favoritePreviews.set(id, new Promise(resolve => {
        favoritePreviewQueue.push(async () => {
          if (generation !== favoritesRequest) return resolve(null);
          try {
            resolve(await api().favorite_thumbnail(platform, id, savedFavorites.revision));
          } catch {
            resolve(null);
          }
        });
        void drainFavoritePreviews();
      }));
    }
    const pending = favoritePreviews.get(id);
    void pending.then(src => {
      if (!tile.isConnected) return;
      if (!src) {
        if (favoritePreviews.get(id) === pending) favoritePreviews.delete(id);
        tile.querySelector('.favorite-image').textContent = '无预览';
        return;
      }
      const image = document.createElement('img');
      image.src = src;
      image.alt = '';
      image.draggable = false;
      tile.querySelector('.favorite-image').replaceChildren(image);
    });
  }
}, { root: el('favorites-grid').parentElement });

const favoritePreviewQueue = [];
let activeFavoritePreviews = 0;
async function drainFavoritePreviews() {
  while (!busy && favoritePreviewQueue.length && activeFavoritePreviews < previewWorkers) {
    activeFavoritePreviews++;
    void favoritePreviewQueue.shift()().finally(() => {
      activeFavoritePreviews--;
      void drainFavoritePreviews();
    });
  }
}

function selectFavorite(id, { ctrlKey = false, shiftKey = false } = {}) {
  const index = favoriteDraft.findIndex(item => item.id === id);
  const anchor = favoriteDraft.findIndex(item => item.id === favoriteAnchor);
  if (shiftKey && anchor >= 0) {
    if (!ctrlKey) selectedFavorites.clear();
    for (const item of favoriteDraft.slice(Math.min(index, anchor), Math.max(index, anchor) + 1)) {
      selectedFavorites.add(item.id);
    }
  } else {
    if (!ctrlKey) selectedFavorites.clear();
    if (selectedFavorites.has(id)) selectedFavorites.delete(id);
    else selectedFavorites.add(id);
    favoriteAnchor = id;
  }
  updateFavoriteSelection();
}

function updateFavoriteSelection() {
  const [id] = selectedFavorites;
  el('favorites-position').value = selectedFavorites.size === 1
    ? favoriteDraft.findIndex(item => item.id === id) + 1 : '';
  renderFavoriteControls();
}

function removeSelectedFavorites() {
  el('favorites-context-delete').hidden = true;
  if (el('favorites-delete').disabled || !managing) return;
  favoriteDraft = favoriteDraft.filter(item => !selectedFavorites.has(item.id));
  selectedFavorites.clear();
  favoriteAnchor = null;
  renderFavorites();
  favoriteStatus('收藏修改尚未应用。');
}

function moveFavorite(id, index) {
  const from = favoriteDraft.findIndex(item => item.id === id);
  if (!savedFavorites?.canReorder || busy || favoritesLoading || from < 0 ||
      !Number.isInteger(index) || index < 0 || index >= favoriteDraft.length) return;
  const [item] = favoriteDraft.splice(from, 1);
  favoriteDraft.splice(index, 0, item);
  selectedFavorites.clear();
  selectedFavorites.add(id);
  favoriteAnchor = id;
  renderFavorites(id);
  favoriteStatus(favoritesDirty() ? '收藏修改尚未应用。' : '');
}

function renderFavorites(focusId) {
  favoriteObserver.disconnect();
  el('favorites-context-delete').hidden = true;
  const platform = favoritesPlatform;
  const app = platforms[platform].name;
  setText('folder-title', `${app}收藏管理`);
  setText('favorites-apply', `应用修改到 ${app}`);
  const tiles = favoriteDraft.map((item, index) => {
    const li = document.createElement('li');
    const button = document.createElement('button');
    const image = document.createElement('span');
    const rank = document.createElement('span');
    button.className = 'favorite-tile';
    button.type = 'button';
    Object.assign(button.dataset, { id: item.id, platform, revision: savedFavorites.revision });
    button.setAttribute('aria-label', item.label ? `第 ${index + 1} 张，${item.label}` : `第 ${index + 1} 张表情`);
    image.className = 'favorite-image';
    image.textContent = '…';
    image.setAttribute('aria-hidden', 'true');
    rank.className = 'favorite-rank';
    rank.textContent = index + 1;
    rank.setAttribute('aria-hidden', 'true');
    button.append(image, rank);
    button.addEventListener('click', event => selectFavorite(item.id, event));
    button.addEventListener('contextmenu', event => {
      event.preventDefault();
      if (button.disabled) return;
      if (!selectedFavorites.has(item.id)) selectFavorite(item.id);
      const menu = el('favorites-context-delete');
      menu.hidden = false;
      const tileBounds = button.getBoundingClientRect();
      const x = event.clientX || tileBounds.left;
      const y = event.clientY || tileBounds.bottom;
      menu.style.left = `${Math.min(x, innerWidth - menu.offsetWidth - 4)}px`;
      menu.style.top = `${Math.min(y, innerHeight - menu.offsetHeight - 4)}px`;
      if (!menu.disabled) menu.focus();
    });
    button.addEventListener('dragstart', event => {
      draggedFavorite = item.id;
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', item.id);
    });
    button.addEventListener('dragover', event => {
      if (draggedFavorite === null || draggedFavorite === item.id) return;
      event.preventDefault();
      button.classList.add('drop-target');
    });
    button.addEventListener('dragleave', () => button.classList.remove('drop-target'));
    button.addEventListener('drop', event => {
      event.preventDefault();
      moveFavorite(draggedFavorite, index);
      draggedFavorite = null;
    });
    button.addEventListener('dragend', () => {
      draggedFavorite = null;
      el('favorites-grid').querySelectorAll('.drop-target').forEach(tile => tile.classList.remove('drop-target'));
    });
    li.append(button);
    return li;
  });
  el('favorites-grid').replaceChildren(...tiles);
  const empty = el('favorites-empty');
  empty.hidden = tiles.length > 0;
  empty.textContent = favoritesLoading ? '正在同步收藏…' : savedFavorites ? '暂无收藏表情' : '';
  for (const li of tiles) favoriteObserver.observe(li.firstElementChild);
  updateFavoriteSelection();
  if (focusId) tiles.find(li => li.firstElementChild.dataset.id === focusId)?.firstElementChild.focus();
}

function useFavoriteCollection(collection) {
  savedFavorites = collection;
  favoriteDraft = [...collection.items];
  selectedFavorites.clear();
  favoriteAnchor = null;
  el('favorites-position').value = '';
}

async function loadFavorites(platform) {
  const request = ++favoritesRequest;
  favoritesPlatform = platform;
  favoritesLoading = true;
  savedFavorites = null;
  favoriteDraft = [];
  selectedFavorites.clear();
  favoriteAnchor = null;
  favoritePreviews.clear();
  renderFavorites();
  favoriteStatus('');
  try {
    const result = await api().favorites(platform);
    if (request !== favoritesRequest) return;
    if (!result.ok) throw new Error(result.error);
    useFavoriteCollection(result.collection);
    if (!savedFavorites.canReorder) favoriteStatus(describe('qq_reorder_unavailable'), true);
  } catch (error) {
    if (request === favoritesRequest) favoriteStatus(describe(error.message), true);
  } finally {
    if (request === favoritesRequest) {
      favoritesLoading = false;
      renderFavorites();
      updateControls();
    }
  }
}


el('manage-favorites').addEventListener('click', event => {
  if (managing) {
    if (!leaveDraft()) return;
    clearFavoriteView();
    message('');
    renderGrid();
    return;
  }
  const platform = target;
  void signIn(platform, async () => {
    managing = true;
    setFavoriteMode();
    showErrors([]);
    await loadFavorites(platform);
  }, event.currentTarget);
});
el('favorites-apply').addEventListener('click', () => {
  if (!managing || !favoritesDirty()) return;
  const removed = savedFavorites.items.length - favoriteDraft.length;
  if (removed && !window.confirm(`应用修改并从当前${platforms[target].name}账号删除 ${removed} 张收藏表情？`)) return;
  void run('favorites');
});
el('favorites-delete').addEventListener('click', removeSelectedFavorites);
el('favorites-context-delete').addEventListener('click', removeSelectedFavorites);
document.addEventListener('pointerdown', event => {
  if (event.target !== el('favorites-context-delete')) el('favorites-context-delete').hidden = true;
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !el('favorites-context-delete').hidden) {
    el('favorites-context-delete').hidden = true;
    const id = favoriteAnchor;
    [...el('favorites-grid').querySelectorAll('button')].find(button => button.dataset.id === id)?.focus();
  }
});
el('favorites-wrap').addEventListener('scroll', () => { el('favorites-context-delete').hidden = true; });
el('favorites-reset').addEventListener('click', () => {
  useFavoriteCollection(savedFavorites);
  message('已撤销未应用的收藏修改。');
  renderFavorites();
});
el('favorites-move').addEventListener('click', () => {
  const [id] = selectedFavorites;
  moveFavorite(id, el('favorites-position').valueAsNumber - 1);
});
el('favorites-position').addEventListener('keydown', event => {
  if (event.key === 'Enter') el('favorites-move').click();
});
el('qq-account').addEventListener('click', event => openAccount('qq', event.currentTarget));
el('switch-target').addEventListener('click', event => openAccount(target, event.currentTarget));
el('logout').addEventListener('click', async event => {
  const platform = accountDialogPlatform;
  const button = event.currentTarget;
  button.disabled = true;
  ++loginGeneration;
  try {
    const result = await api().logout(platform);
    if (!result.ok) throw new Error(result.error);
    ++loginGeneration;
    updateConnection(platform, { state: 'idle' });
    if (platform === target) {
      clearFavoriteView();
      if (!isAccountTransfer()) selection.clear();
      await loadLibrary();
    }
    el('account-dialog').close();
    message('已退出' + platforms[platform].name + '登录。');
  } catch (error) {
    setText('account-dialog-status', describe(error.message));
  } finally {
    button.disabled = false;
  }
});

for (const id of Object.keys(routes)) el(id).addEventListener('click', () => openDirection(id));
for (const platform of Object.keys(sessions)) {
  el(`${platform}-connect`).addEventListener('click', event => openAccount(platform, event.currentTarget));
}
el('retry').addEventListener('click', () => {
  if (loginIntent) signIn(loginIntent.platform, loginIntent.onSuccess, loginIntent.trigger, !loginIntent.finished);
});
el('back').addEventListener('click', () => returnFromLogin(loginIntent?.trigger));
el('home').addEventListener('click', () => {
  if (managing && !leaveDraft()) return;
  clearFavoriteView();
  invalidateNavigation();
  showScreen('welcome', el(route));
});
el('direction-toggle').addEventListener('click', event => {
  if (isAccountTransfer()) el('home').click();
  else if (!managing || leaveDraft()) openDirection(target === 'wechat' ? 'to-qq' : 'wechat', event.currentTarget);
});
el('add').addEventListener('click', pick);
el('reload').addEventListener('click', () => {
  if (!managing) void refreshLibrary();
  else if (!busy && leaveDraft()) void loadFavorites(target);
});
el('export').addEventListener('click', event => {
  const source = routes[route].source;
  signIn(source, () => run(source === 'qq' ? 'export' : 'export_wechat'), event.currentTarget);
});
el('register').addEventListener('click', () => {
  if (selection.size) void run('register', [...selection]);
});
el('register-all').addEventListener('click', () => {
  const pending = pendingImports().map(item => item.id);
  const accountTransfer = isAccountTransfer();
  const scope = accountTransfer ? '来源账号中' : '库中';
  const app = platforms[target].name;
  const destination = accountTransfer ? `${app}账号 ${targetLogin()}` : app;
  if (pending.length && window.confirm(`将${scope}待导入的 ${pending.length} 张表情导入${destination}？`)) {
    void run('register', pending);
  }
});
el('stop').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await api().stop();
  } catch (error) {
    if (!button.hidden) button.disabled = false;
    message(describe(error.message), true);
  }
});
el('prev').addEventListener('click', () => { page--; renderGrid(); });
el('next').addEventListener('click', () => { page++; renderGrid(); });
el('select-folder').addEventListener('click', () => {
  for (const item of items) {
    if (!item.imported) selection.add(item.id);
  }
  updateSelection();
});
el('import-filter').addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button || button.dataset.filter === filter) return;
  setFilter(button.dataset.filter);
  page = 0;
  renderGrid();
});
el('clear').addEventListener('click', () => {
  selection.clear();
  const moveFocus = el('clear') === document.activeElement;
  updateSelection();
  if (moveFocus) (el('select-folder').disabled ? el('grid-wrap') : el('select-folder')).focus();
});
window.addEventListener('pywebviewready', () => {
  for (const id of Object.keys(routes)) el(id).disabled = false;
  setText('bridge-status', '');
  for (const platform of Object.keys(sessions)) void watchConnection(platform);
}, { once: true });
