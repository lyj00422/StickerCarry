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
const recipients = { wechat: null, qq: null };
const webSources = {
  douyin: { open: 'open_douyin_login', status: 'douyin_login_status', read: 'start_douyin_collection' },
};
const webSessions = { douyin: {state: 'idle'} };
let xhsState = {state: 'idle'};
let xhsRequest = null;
let xhsDetectionAttempted = false;

const platforms = {
  wechat: { short: 'WX', name: '微信', exportLabel: '导出微信收藏' },
  qq: { short: 'QQ', name: 'QQ', exportLabel: '导出 QQ 收藏' },
  telegram: { short: 'Telegram', name: 'Telegram' },
  douyin: { short: '抖音', name: '抖音' },
  xiaohongshu: { short: '小红书', name: '小红书' },
};
const routes = {
  wechat: { source: 'qq', target: 'wechat' },
  'to-qq': { source: 'wechat', target: 'qq' },
  'qq-to-qq': { source: 'qq', target: 'qq' },
  'wechat-to-wechat': { source: 'wechat', target: 'wechat' },
  'telegram-to-telegram': { source: 'telegram', target: 'telegram' },
  'qq-to-telegram': { source: 'qq', target: 'telegram' },
  'wechat-to-telegram': { source: 'wechat', target: 'telegram' },
  'telegram-to-qq': { source: 'telegram', target: 'qq' },
  'telegram-to-wechat': { source: 'telegram', target: 'wechat' },
  'douyin-to-xiaohongshu': { source: 'douyin', target: 'xiaohongshu' },
};
for (const target of ['qq', 'wechat', 'telegram']) {
  routes[`douyin-to-${target}`] = { source: 'douyin', target };
  routes[`${target}-to-xiaohongshu`] = { source: target, target: 'xiaohongshu' };
}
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
let activeOperation = '';
let loading = false;
let loadFailed = false;
let navigation = 0;
let libraryRequest = 0;
let previewGeneration = 0;
let loginGeneration = 0;
let loginIntent = null;
let webLoginGeneration = 0;
let switchingSource = false;
let qqLoginHintDismissed = false;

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
// Stable support codes. Only display the short code and approved text, never raw exceptions.
const errorMessages = {
  telegram_desktop_not_found: ['T01', '未找到已登录的 Telegram Desktop。'],
  telegram_local_data_locked: ['T02', '无法读取 Telegram 本机资料，请确认客户端已登录。'],
  telegram_cache_index_locked: ['T03', '无法读取 Telegram 缓存索引。请右键点击系统托盘中的 Telegram 图标，选择“退出 Telegram”，再重试按贴纸包读取。'],
  telegram_pack_index_unavailable: ['T04', '无法读取贴纸包索引或缓存索引。请稍等片刻后重试。'],
  telegram_installed_packs_empty: ['T05', '默认 Telegram 账户没有已添加的贴纸包，请先在客户端打开并加载贴纸。'],
  telegram_cache_file_invalid: ['T06', '缓存原图缺失以外的校验失败。'],
  telegram_source_write_failed: ['T07', '无法保存 Telegram 贴纸文件。'],
  task_failed: ['E01', '任务意外中断，请把此提示截图反馈。'],
  file_error: ['E02', '文件读写失败，请检查权限和可用空间'],
  source_account_unknown: ['E03', '暂时无法识别来源账号，请重新登录后导出。'],
  login_failed: ['L01', '微信登录未完成，请重新扫码'],
  login_state_invalid: ['L02', '本机登录记录无法读取，请重启后再试'],
  invalid_daemon_response: ['E04', '微信组件返回的数据不完整，请重试'],
  http_400: ['H400', '请求格式有误，请更新后重试'],
  http_401: ['H401', '微信授权已失效，请重新登录'],
  http_403: ['H403', '请求被拒绝，请检查账号权限'],
  http_404: ['H404', '找不到这条记录，请刷新后重试'],
  http_408: ['H408', '请求超时，请检查网络'],
  http_413: ['H413', '图片太大，请缩小后再试'],
  http_429: ['H429', '操作过于频繁，请稍后重试'],
  http_500: ['H500', '微信组件处理出错，请重试'],
  http_502: ['H502', '微信服务暂时无法连接，请稍后重试'],
  http_504: ['H504', '等待微信响应超时，请稍后重试'],
  job_failed: ['E05', '微信任务执行失败，请重试'],
  job_unavailable: ['E06', '微信任务暂不可用，请稍后重试'],
  job_unsupported: ['E07', '微信不支持这项操作'],
  login_poll_failed: ['L03', '查询扫码结果失败，请刷新二维码'],
  invalid_login_qr: ['E08', '微信二维码加载失败，请刷新'],
  auth_required: ['E09', '微信授权已失效，请重新扫码'],
  account_identity_mismatch: ['E10', '微信账号与本地记录不一致，请切换账号后重试'],
  account_database_password_mismatch: ['E11', '微信资料无法解锁，请重新登录'],
  account_device_mismatch: ['E12', '登录设备与本地记录不符，请重新扫码'],
  profile_keys_unavailable: ['E13', '微信资料暂时无法解锁，请重新登录'],
  profile_database_unavailable: ['E14', '微信资料库打不开，请重启表情随行'],
  profile_changed_during_login: ['E15', '扫码时微信资料发生了变化，请重新扫码'],
  profile_network_routing_unavailable: ['E16', '无法读取微信连接信息，请重试'],
  profile_resource_limit: ['E17', '微信资料过大，无法载入'],
  telegram_network_error: ['T08', '连接 Telegram 失败，请检查网络。'],
  telegram_rate_limited: ['T09', 'Telegram 请求过于频繁，请稍后重试。'],
  telegram_token_invalid: ['T10', 'Telegram Bot Token 无效。'],
  telegram_bot_username_unsupported: ['T11', 'Telegram 机器人用户名不受支持。'],
  telegram_owner_invalid: ['T12', 'Telegram 用户数字 ID 无效。'],
  telegram_owner_unavailable: ['T13', '无法找到 Telegram 目标用户，请先在目标账号启动机器人。'],
  telegram_title_invalid: ['T14', '表情包名称须为 1 至 64 个字符。'],
  telegram_selection_limit: ['T15', '每个 Telegram 表情包最多选择 50 张。'],
  telegram_pack_not_found: ['T16', '找不到 Telegram 表情包。'],
  telegram_pack_no_files: ['T17', '没有可保存的贴纸。'],
  telegram_zip_path_invalid: ['T18', '请选择应用临时目录以外的位置。'],
  telegram_sticker_unsupported: ['T19', '当前不支持此贴纸格式。'],
  telegram_sticker_too_large: ['T20', '贴纸超过 Telegram 的 512 KB 限制。'],
  telegram_no_static_stickers: ['T21', '没有可创建为贴纸的图片。'],
  telegram_response_invalid: ['T22', 'Telegram 返回了无法识别的响应。'],
  telegram_request_failed: ['T23', 'Telegram 拒绝了请求，请检查表情包信息。'],
  telegram_pack_mismatch: ['T24', 'Telegram 返回的表情包与本次选择不一致。'],
  native_backend_unavailable: ['W01', '微信组件加载失败，请重新解压新版压缩包'],
  native_store_error: ['W02', '打不开本机微信资料'],
  native_store_directory: ['W03', '无法创建或保护微信资料目录'],
  native_store_path: ['W12', '无法定位微信资料目录'],
  native_store_lock: ['W05', '打不开微信资料的锁文件'],
  native_registry_create: ['W06', '无法创建微信账号列表'],
  native_registry_write: ['W07', '微信账号列表无法写入磁盘'],
  native_registry_access: ['W08', '微信账号列表无法读写'],
  native_registry_files: ['W09', '微信资料文件或权限异常，已停止读取'],
  native_store_validation: ['W10', '微信资料库未通过检查，请保留原文件并反馈'],
  native_store_recovery: ['W11', '微信资料库无法恢复，请保留原文件'],
  native_store_busy: ['W04', '微信资料被占用，请退出其他表情随行再试'],
  native_store_permissions: ['W13', '当前用户无法读写微信资料目录'],
  native_store_repair: ['W14', '无法自动修复微信资料目录权限'],
  native_store_acl: ['W15', '原目录权限无法自动调整'],
  native_store_unknown: ['W16', '旧资料无法识别，已保留原文件'],
  native_store_unsafe: ['W17', '资料路径指向其他位置或不是文件夹，已停止读取'],
  native_registry_permissions: ['W18', '微信账号列表的文件权限异常'],
  native_registry_version: ['W19', '微信资料版本不兼容，请使用新版表情随行'],
  native_key_invalid: ['W20', '微信资料密钥文件异常，请保留原资料并反馈'],
  native_core_error: ['W21', '微信组件初始化失败'],
  native_accounts_error: ['W22', '无法读取本机微信账号列表'],
  native_account_error: ['W23', '无法初始化微信账号'],
  native_runtime_error: ['W24', '无法启动微信组件'],
  work_dir_error: ['E18', '无法读写应用工作目录'],
  qq_runtime_missing: ['Q01', '找不到 QQ 后台组件，请使用包含运行组件的版本'],
  qq_runtime_error: ['Q02', 'QQ 后台组件启动失败'], qq_disconnected: ['Q03', 'QQ 已断开，请重新登录'],
  qq_component_unavailable: ['Q04', '无法准备 QQ 登录组件，请检查网络后重试'],
  qq_download_http_403: ['Q04-HTTP403', 'QQ 组件下载被服务器拒绝，可重试或安装最新版电脑版 QQ。'],
  qq_download_http_404: ['Q04-HTTP404', 'QQ 组件下载地址暂不可用，可重试或更新电脑版 QQ。'],
  qq_download_network: ['Q04-NET', 'QQ 组件下载中断，请检查网络后重试。'],
  qq_component_hash_failed: ['Q04-HASH', 'QQ 组件校验失败，请重新准备组件。'],
  qq_component_unpack_failed: ['Q04-UNPACK', 'QQ 组件解包失败，请重试或更新电脑版 QQ。'],
  qq_component_load_failed: ['Q04-LOAD', 'QQ 组件无法加载，请更新电脑版 QQ 后重试。'],
  qq_worker_interrupted: ['Q03-WORKER', 'QQ 登录进程已中断，请重新连接。'],
  qq_host_interrupted: ['Q03-HOST', 'QQ 会话进程已中断，请重新连接。'],
  qq_scan_timeout: ['Q07-SCAN', '等待扫码超时，请刷新二维码后重试。'],
  qq_scan_unacknowledged: ['Q07-NO-SCAN', '电脑端暂未收到手机 QQ 的扫码结果。'],
  qq_confirm_timeout: ['Q07-CONFIRM', '已扫码但未收到登录确认，请在手机确认后重试。'],
  qq_login_failed: ['Q07-FAIL', 'QQ 登录失败，请重新连接。'],
  qq_session_activation_failed: ['Q07-ACT', 'QQ 会话启动失败，请重新连接。'],
  qq_session_activation_timeout: ['Q07-ACT-TIMEOUT', '手机已确认登录，但电脑端启动 QQ 会话超时，请重试。'],
  qq_service_not_ready: ['Q07-READY', 'QQ 收藏服务未就绪，请重新连接。'],
  qq_service_ready_timeout: ['Q07-READY-TIMEOUT', 'QQ 会话已启动，但收藏服务准备超时，请重试。'],
  qq_local_no_images: ['Q04-LOCAL-EMPTY', '本机 QQ 缓存中没有可用的收藏原图。'],
  qq_local_unavailable: ['Q04-LOCAL-IO', '本机 QQ 收藏目录无法读取，请检查目录权限。'],
  qq_favorites_unavailable: ['Q05', '当前 QQ 组件无法读写收藏表情'],
  qq_login_required: ['Q06', '请先登录目标 QQ'],
  wechat_login_required: ['E19', '请先登录目标微信'],
  target_account_changed: ['E20', '目标账号已变化，请确认目标账号后重试。'],
  source_export_not_found: ['E21', '请先导出来源账号的收藏。'],
  same_transfer_account: ['E22', '请登录与来源不同的目标账号。'],
  source_invalid: ['E23', '请选择有效的来源和读取方式。'],
  source_read_failed: ['E24', '无法读取来源文件。'],
  source_archive_invalid: ['E25', '无法打开这个 ZIP 文件。'],
  source_write_failed: ['E26', '无法保存图片到本次导入目录。'],
  source_image_unsupported: ['E27', '未读到支持的图片格式。'],
  douyin_login_required: ['D01', '未读取到抖音登录 Cookie。请在应用内的抖音窗口完成登录后重试。'],
  douyin_login_window_missing: ['D02', '请先打开抖音登录窗口。'],
  douyin_collection_unavailable: ['D03', '抖音暂未返回收藏表情列表，可改用已导出的文件。'],
  douyin_image_unavailable: ['D04', '抖音表情原件下载失败。'],
  xhs_adb_not_found: ['X01', '没有检测到 MuMu。请安装并启动 MuMu，再在模拟器中登录小红书；也可以在手动设置里指定 adb.exe。'],
  xhs_adb_failed: ['X02', 'adb 命令执行失败，请确认 adb 路径和 MuMu 连接。'],
  xhs_endpoint_invalid: ['X03', 'MuMu ADB 地址只接受本机 localhost:端口。'],
  xhs_device_required: ['X04', '请先在设备列表中选择一个 MuMu 设备。'],
  xhs_device_offline: ['X05', 'MuMu 设备离线或未授权，请启动模拟器并确认 adb 调试。'],
  xhs_app_not_installed: ['X06', '选中的设备没有安装小红书官方 App。'],
  xhs_app_not_running: ['X07', '请先把小红书切换到前台，并打开「已添加的表情」面板。'],
  xhs_version_unsupported: ['X08', '当前小红书版本尚未适配，仍可尝试自动导入。'],
  xhs_orientation_unsupported: ['X09', '无法读取模拟器方向，仍可尝试自动导入。'],
  xhs_aspect_unsupported: ['X10', '无法读取模拟器比例，仍可尝试自动导入。'],
  xhs_display_unknown: ['X11', '无法读取 MuMu 屏幕尺寸，请重新连接设备。'],
  xhs_page_mismatch: ['X12', '当前页面不符合预期。请确认小红书停在「已添加的表情」面板，然后重试。'],
  xhs_plus_screenshot_invalid: ['X13', '加号截图校验失败，请确认面板已完全加载。'],
  xhs_album_missing: ['X14', '相册列表中找不到本批专用相册。'],
  xhs_image_ambiguous: ['X15', '相册中有多张可选图片，无法确定唯一目标，任务已暂停。'],
  xhs_media_unconfirmed: ['X16', '图片尚未被系统媒体库确认可见，任务已暂停。'],
  xhs_submission_unconfirmed: ['X17', '已点击「添加」但无法确认是否成功，任务已暂停；请先在模拟器检查，不要直接重复提交。'],
  xhs_account_required: ['X18', '无法绑定小红书设备，请重新检测 MuMu。'],
  xhs_automation_unavailable: ['X19', '无法启动安卓 UI 自动化，请检查 uiautomator2/adb 连接。'],
  xhs_staging_invalid: ['X20', '小红书导入暂存路径不安全或格式无效。'],
  xhs_staging_exists: ['X21', '本次导入目录已存在，请重新开始。'],
  xhs_no_importable_files: ['X22', '没有可导入的图片文件。'],
  xhs_manifest_invalid: ['X23', '小红书导入清单无效。'],
  target_device_changed: ['E28', '目标设备已变化，任务已停止。'],
  xhs_window_unavailable: ['X24', '小红书设备连接暂时不可用，请重试。'],
  qq_add_rejected: ['Q08', 'QQ 拒绝收藏这张图片'], qq_add_unconfirmed: ['Q09', '收藏列表尚未确认写入，任务已暂停'],
  qq_list_failed: ['Q10', '读取 QQ 收藏列表失败'], qq_timeout: ['Q11', '等待 QQ 响应超时'],
  qq_export_image_unavailable: ['Q12', '下载 QQ 收藏原图失败，可以重新导出重试。'],
  qq_reorder_unavailable: ['Q13', '当前 QQ 组件或收藏列表不支持排序。'],
  qq_reorder_rejected: ['Q14', 'QQ 拒绝更新收藏顺序。'],
  qq_reorder_unconfirmed: ['Q15', 'QQ 尚未确认新顺序，请刷新收藏。'],
  qq_delete_unavailable: ['Q16', '当前 QQ 组件不支持删除收藏。'],
  qq_delete_rejected: ['Q17', 'QQ 拒绝删除这张收藏表情。'],
  favorite_delete_unconfirmed: ['E29', '尚未确认删除结果，请刷新收藏。'],
  favorites_changed: ['E30', '收藏顺序已变化，请重新排序。'],
  sticker_revision_mismatch: ['E31', '收藏顺序已变化，请重新排序。'],
  http_412: ['H412', '收藏顺序已变化，请重新排序。'],
  task_running: ['E32', '请等当前任务结束后再退出登录。'],
  cancelled: ['E33', '任务已停止。'],
  qq_image_unsupported: ['Q18', 'QQ 导入暂不支持该文件格式'],
  http_409: ['H409', '已有操作正在运行，稍后重试'],
  login_lan_challenge_failed: ['L04', '请将手机和电脑连接到同一个网络后重试'],
  login_required: ['L05', '微信已断开，重新扫码后即可继续'],
  image_format_unsupported: ['E34', '微信不支持该文件格式'], image_source_too_large: ['E35', '原图超过媒体大小限制'],
  batch_file_changed: ['E36', '文件已变化，请刷新列表后重试'],
  import_history_error: ['E37', '无法保存导入记录，请检查工作目录后重试'],
  qq_file_error: ['Q19', '无法读取原图或写入临时目录'],
  qq_staging_cleanup_failed: ['Q20', '无法清理 QQ 临时文件，导入已暂停'],
  sticker_input_unsupported: ['E38', '微信暂不支持该动画格式'],
  sticker_output_size_limit: ['E39', '生成的表情超过微信 1 MiB 限制'],
  sticker_adjustment_required: ['E40', '表情的尺寸、帧数或时长超过微信限制'],
  job_wait_timeout: ['E41', '等待确认超时，重试将查询原任务'], registration_unconfirmed: ['E42', '任务尚未得到微信确认'],
};
const wechatStages = {
  account: '检查微信登录', 'login-attempts': '微信扫码登录', uploads: '处理原图上传',
  'sticker-preparations': '准备微信表情', 'custom-stickers': '访问微信收藏',
  'sticker-downloads': '读取微信原图', 'sticker-syncs': '同步微信收藏',
  jobs: '查询微信任务', media: '读取表情文件',
};
const unavailableReasons = {
  media_queue_full: ['M01', '微信组件的媒体任务队列已满，稍后重试'],
  profile_io_failed: ['M02', '微信资料读写失败，请检查资料目录的权限和可用空间'],
  profile_cipher_unavailable: ['M03', '微信组件无法使用资料加密模块'],
  media_encoder_unavailable: ['M04', '微信组件缺少所需的媒体编码器'],
  pagination_capacity_exceeded: ['M05', '微信组件的查询容量已满，稍后重试'],
};
const terminalLoginStates = new Set(['expired', 'failed', 'rejected', 'cancelled', 'needs_login', 'error']);
const qqLoginFailuresWithExitHint = new Set([
  'qq_scan_timeout', 'qq_confirm_timeout', 'qq_login_failed', 'qq_session_activation_failed',
  'qq_service_not_ready', 'qq_disconnected', 'qq_session_activation_timeout', 'qq_service_ready_timeout',
]);
const qqSessionLabels = {
  activate: '手机已确认，正在启动 QQ 会话…',
  ready: 'QQ 会话已启动，正在准备收藏服务…',
};
const connectionLabels = {
  checking: '检查中', succeeded: '已连接', reconnecting: '恢复中', error: '连接异常',
  preparing: '准备中', starting: '连接中', queued: '连接中', resuming: '恢复中',
  awaiting_scan: '待扫码', awaiting_approval: '待确认', authenticating: '验证中',
};

const version = document.documentElement.dataset.version;
const loginServices = {
  heartbeat: ['A01', '微信连接中断，请重试'],
  automatic_authentication: ['A02', '恢复微信登录失败，请重新扫码'],
  saved_device_login: ['A03', '免扫码登录失败，请重新扫码'],
  qr_login: ['A04', '生成二维码失败，请重试'],
  login_poll: ['A05', '查询扫码结果失败，请重试'],
  account_authentication: ['A06', '微信账号认证未通过，请重新扫码'],
  native_envelope: ['A07', '微信登录响应无效，请重试'],
  other: ['A00', '微信登录未完成，请重试'],
};
const loginSteps = {
  store: 'R01', separate: 'R02', session: 'R03', start: 'R04',
  refresh: 'R05', qr: 'R06', load: 'R07', save: 'R08',
};
const loginOutcomes = {
  expired: 'C01', rejected: 'C02', cancelled: 'C03', needs_login: 'C04', failed: 'C05',
};
const systemHints = {
  os_2: ['F', '找不到文件'], os_3: ['D', '找不到目录'], os_5: ['P', '没有读写权限'],
  os_32: ['B', '文件被占用'], os_33: ['K', '文件已锁定'], os_112: ['S', '磁盘空间不足'],
  os_183: ['E', '已有同名文件'], os_267: ['I', '目录无效'], os_19: ['R', '磁盘写保护'],
  os_206: ['L', '路径过长'], os_225: ['V', '安全软件拦截'], os_126: ['M', '缺少组件'],
  os_193: ['A', '组件格式不兼容'], os_1314: ['U', '当前用户权限不足'], os_1336: ['C', '目录权限设置无效'],
  sqlite_5: ['DB', '资料库正忙'], sqlite_6: ['DK', '资料库已锁定'], sqlite_8: ['DR', '资料库只读'],
  sqlite_10: ['DI', '磁盘读写异常'], sqlite_11: ['DC', '资料库已损坏'],
  sqlite_13: ['DS', '磁盘空间不足'], sqlite_14: ['DO', '无法打开资料库'], sqlite_26: ['DF', '资料库格式异常'],
};

function diagnostic(code) {
  const [key, stage, reason] = typeof code === 'string' ? code.split(':') : [];
  let [tag, text] = Object.hasOwn(errorMessages, key) ? errorMessages[key] : ['U00', '操作未完成，请重试'];
  if (/^http_\d{3}$/.test(key) && stage) {
    const action = Object.hasOwn(wechatStages, stage) ? wechatStages[stage] : '微信请求';
    if (Object.hasOwn(unavailableReasons, reason)) return unavailableReasons[reason];
    if (Object.hasOwn(errorMessages, reason)) return errorMessages[reason];
    return [tag, tag === 'U00' ? action + '失败，请重试' : text];
  }
  const hint = /^sqlite_\d+$/.test(stage) ? 'sqlite_' + (Number(stage.slice(7)) & 255) : stage;
  if (Object.hasOwn(systemHints, hint)) {
    const [suffix, detail] = systemHints[hint];
    return [tag + suffix, text + '，' + detail];
  }
  return [tag, text];
}

function loginProblem(platform, status) {
  const {code, service, step, state} = status;
  let [tag, text] = diagnostic(code);
  if (platform === 'wechat' && tag === 'H500' && step === 'session') {
    const stage = code.split(':')[1];
    if (stage === 'account') {
      tag += '-A';
      text = '读取当前微信会话失败。若重试仍失败，请退出并重新打开表情随行。';
    } else if (stage === 'login-attempts') {
      tag += '-L';
      text = '读取上次微信扫码记录失败，请重试。';
    }
  }
  if (platform === 'wechat' && Object.hasOwn(loginServices, service)) {
    [tag, text] = loginServices[service];
  } else if (tag.startsWith('W')) {
    // N identifies the separate store, using the same numbers as the original.
    if (step === 'separate') tag = 'N' + tag.slice(1);
  } else {
    if (!code && Object.hasOwn(loginOutcomes, state)) {
      tag = loginOutcomes[state];
      text = loginMessages[state];
    }
    if (Object.hasOwn(loginSteps, step)) tag = loginSteps[step] + (tag === 'U00' ? '' : '-' + tag);
    else if (tag === 'U00') tag = platform === 'qq' ? 'Q00' : 'R00';
  }
  return `${text}\nv${version} · ${tag}`;
}

function describe(code) {
  const [tag, text] = diagnostic(code);
  return `${text}〔${tag}〕`;
}

function setText(id, text) {
  const node = el(id);
  if (node.textContent !== text) node.textContent = text;
}

function message(text, error = false, step = '') {
  const operation = step || activeOperation;
  const heading = error && operation ? `${operation} · v${version}\n` : '';
  setText('message', heading + text);
  el('message').classList.toggle('error', error);
  el('message').parentElement.dataset.tone = error ? 'error' : 'neutral';
}

function isAccountTransfer() {
  return routes[route].source === target && Object.hasOwn(sessions, target);
}

function isQqWechatTransfer() {
  return route === 'wechat' || route === 'to-qq';
}

function isExternal() {
  return !Object.hasOwn(sessions, routes[route].source);
}

function targetLogin() {
  const session = sessions[target];
  const account = session?.state === 'succeeded' ? session.account : null;
  return !isAccountTransfer() || recipients[target] === account ? account : null;
}

function sourceAccount() {
  return library.folders.find(item => item.path === folder)?.account;
}

function pendingImports() {
  const scoped = isAccountTransfer()
    || (folder && (isQqWechatTransfer() || isExternal() || ['telegram', 'xiaohongshu'].includes(target)));
  return library.items.filter(item => !item.imported && !item.archive_only && (!scoped || item.folders.includes(folder)));
}

function renderTargetConnection() {
  const button = el('target-connect');
  const session = sessions[target];
  button.hidden = !session;
  el('telegram-target-settings').hidden = target !== 'telegram';
  const xhs = el('xhs-target-settings');
  xhs.hidden = target !== 'xiaohongshu';
  xhs.disabled = busy;
  if (target === 'xiaohongshu') {
    const labels = {
      checking: '正在检测 MuMu…',
      ready: `小红书 · ${xhsState.version}`,
      background: '请在 MuMu 中打开小红书',
    };
    setText(xhs.id, labels[xhsState.state] || '连接 MuMu');
  }
  if (!session) return;
  const platform = platforms[target].name;
  const state = el('target-session');
  const accountTransfer = isAccountTransfer();
  const source = accountTransfer ? sourceAccount() : null;
  const connected = session.state === 'succeeded' && session.account;
  const recipient = targetLogin();
  const needsSwitch = Boolean(accountTransfer && source && connected && (!recipient || recipient === source));
  let status = connectionLabels[session.state] || '未连接';
  if (accountTransfer) {
    if (!source) status = '请先导出或选择来源';
    else if (needsSwitch) status = '切换到接收账号';
    else if (session.state === 'idle') status = '登录接收账号';
  }
  const account = recipient && (!accountTransfer || (source && !needsSwitch)) ? ` · ${recipient}` : '';
  setText('target-platform', platform);
  setText(state.id, status + account);
  state.dataset.state = accountTransfer && !source ? 'idle' : needsSwitch ? 'awaiting_approval' : session.state;
  button.disabled = busy || favoritesLoading || switchingSource || (accountTransfer && (!source || loading))
    || Boolean(loginIntent && !loginIntent.finished);
  const name = `导入 · ${platform} ${status}${account}`;
  button.title = session.code ? `${name}\n${loginProblem(target, session)}` : name;
  button.setAttribute('aria-label', name);
}

function renderXhsDevices(devices, serial) {
  const select = el('xhs-device');
  const previous = select.value;
  select.replaceChildren(new Option('选择要导入的设备', ''));
  for (const device of devices) {
    const option = new Option(`${device.serial} · ${device.state}${device.model ? ` · ${device.model}` : ''}`, device.serial);
    option.disabled = device.state !== 'device';
    select.append(option);
  }
  select.value = serial || previous;
  if (select.selectedOptions[0]?.disabled) select.value = '';
  el('xhs-device-picker').hidden = devices.length === 0;
}

function renderSourceActions() {
  const source = routes[route].source;
  const platform = platforms[source];
  const webSession = webSessions[source];
  const session = webSession || sessions[source];
  const ready = session?.state === (webSession ? 'ready' : 'succeeded') && Boolean(session?.account);
  const accountTransfer = isAccountTransfer();
  const switchingToSource = accountTransfer && ready && recipients[source] === session.account;
  let label = '读取 Telegram 贴纸';
  if (session) {
    const app = source === 'qq' ? ' QQ ' : platform.name;
    const exportLabel = platform.exportLabel || `读取${app}收藏`;
    label = ready ? `${exportLabel} · ${session.account}` : `登录${app}账号`;
    if (!ready && webSession?.state === 'waiting') label = `等待${app}登录…`;
    if (accountTransfer && !ready) label = `登录${app}来源账号`;
  }
  if (switchingToSource) label = '切换来源账号';
  setText('export', label);
  el('export').classList.toggle('source-ready', ready && !switchingToSource);
  const change = el('change-source-account');
  change.hidden = !ready || Boolean(switchingToSource);
  const local = el('read-local-qq');
  local.hidden = route !== 'wechat';
  local.disabled = busy || loading || switchingSource || managing || Boolean(loginIntent && !loginIntent.finished);
  change.disabled = switchingSource || busy || loading || managing;
  setText(change.id, accountTransfer ? '切换来源账号' : source === 'qq' ? '切换 QQ 账号' : `切换${platform.name}账号`);
}

function updateConnection(platform, status) {
  const previous = sessions[platform];
  if (status.state === 'succeeded' && status.account !== recipients[platform]) recipients[platform] = null;
  sessions[platform] = { state: status.state, code: status.code, account: status.account, service: status.service, step: status.step };
  renderTargetConnection();
  renderSourceActions();
  if (!el('workspace').hidden && (isAccountTransfer() || isExternal()) && platform === target) updateControls();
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
  ++webLoginGeneration;
  loginIntent = null;
  for (const session of Object.values(webSessions)) {
    if (session.state === 'waiting') session.state = 'idle';
  }
  el('telegram-target-token').value = '';
}

function openDirection(id, focus = el('folder-title')) {
  invalidateNavigation();
  clearFavoriteView();
  const { source, target: platform } = routes[id];
  route = id;
  target = platform;
  if (platform === 'xiaohongshu') xhsState = {state: 'idle'};
  setFilter('all');
  library = emptyLibrary();
  folder = null;
  page = 0;
  selection.clear();
  previewCache.clear();
  loadFailed = false;
  loading = true;

  const accountTransfer = isAccountTransfer();
  const external = isExternal();
  const publishing = platform === 'telegram';
  const emulator = platform === 'xiaohongshu';
  const sourceName = platforms[source].short;
  setText('route-source', sourceName);
  setText('route-target', platforms[platform].short);
  el('route-source').dataset.platform = source;
  el('route-target').dataset.platform = platform;
  const directionAction = accountTransfer || external || publishing || emulator ? '返回迁移方向' : '切换导入方向';
  el('direction-toggle').title = directionAction;
  el('direction-toggle').setAttribute('aria-label', `${sourceName} 到 ${platforms[platform].short}，${directionAction}`);
  renderSourceActions();
  el('add').hidden = accountTransfer;
  el('manage-favorites').hidden = publishing || emulator || accountTransfer || external;
  renderTargetConnection();
  el('import-filter').hidden = publishing;
  const selectLabel = publishing ? '全选当前文件夹表情' : '全选当前目录待导入表情';
  el('select-folder').setAttribute('aria-label', selectLabel);
  el('select-folder').title = selectLabel;
  el('telegram-pack-url').hidden = true;
  setText('register', publishing ? '用选中表情建包'
    : emulator ? '导入选中到小红书' : '导入选中');
  setText('register-all', publishing ? '用当前文件夹建包'
    : emulator ? '导入当前文件夹' : '导入剩余');
  setFavoriteMode();
  showErrors([]);
  message('');
  renderFolders();
  renderGrid();
  showScreen('workspace', focus);
  void loadLibrary();
  if (emulator) openXhsSetup();
  else if (source === 'telegram') openSourceDialog(source);
}

function showQr(visible) {
  el('qr').parentElement.hidden = !visible;
}

function returnFromLogin(focus) {
  ++loginGeneration;
  loginIntent = null;
  showQr(false);
  el('qr').removeAttribute('src');
  updateControls();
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

async function signIn(platform, onSuccess, trigger, refresh = false, separate = false) {
  const current = ++loginGeneration;
  loginIntent = { platform, onSuccess, trigger };
  updateControls();
  const app = platforms[platform].name;
  const sourceLogin = trigger === el('export') || trigger === el('change-source-account');
  const title = isAccountTransfer() ? `登录${app}${sourceLogin ? '来源' : '接收'}账号` : `连接${app}`;

  const loginTimeout = 5 * 60 * 1000;
  let deadline = Date.now() + loginTimeout;
  const preparationDeadline = Date.now() + 30 * 60 * 1000;
  const qqScanReminderDelay = 10000;
  let qqScanWaitingSince = null;
  let knownQr = null;
  let lastStage = 'scan';
  let start = true;
  let showedLogin = false;
  el('qq-login-hint').hidden = true;
  el('separate-store').hidden = true;
  if (!el('sign-in').hidden) {
    showQr(false);
    el('qr').removeAttribute('src');
    el('retry').hidden = true;
    setText('login-status', loginMessages.starting);
  }
  while (current === loginGeneration) {
    let status;
    try {
      status = await (platform === 'qq' ? api().login_qq(start, knownQr) : api().login(start, knownQr, refresh, separate));
    } catch (error) {
      status = { state: 'error', code: error.message };
    }
    if (current !== loginGeneration) return;
    if (platform === 'qq' && !start && status.state === 'idle') {
      status = {state: 'error', code: 'qq_worker_interrupted'};
    }
    refresh = false;
    separate = false;
    const now = Date.now();
    if (status.state === 'awaiting_scan') lastStage = 'scan';
    if (status.state === 'awaiting_approval' || status.state === 'authenticating' || status.scanned) lastStage = 'confirm';
    if (status.state === 'preparing' && now < preparationDeadline) deadline = now + loginTimeout;
    if (!terminalLoginStates.has(status.state) && status.state !== 'succeeded' && now > deadline) {
      status = platform === 'qq'
        ? { state: 'error', code: lastStage === 'confirm' ? 'qq_confirm_timeout' : 'qq_scan_timeout' }
        : { state: 'expired' };
    }
    const targetChanged = updateConnection(platform, status);
    if (status.state === 'succeeded') {
      if (!el('sign-in').hidden) returnFromLogin(onSuccess ? null : trigger);
      else {
        ++loginGeneration;
        loginIntent = null;
        updateControls();
      }
      if (targetChanged && !managing) {
        const currentDirection = navigation;
        await loadLibrary();
        if (currentDirection !== navigation || current + 1 !== loginGeneration) return;
      }
      if (onSuccess) await onSuccess();
      return;
    }
    if (!showedLogin) {
      showedLogin = true;
      setText('login-title', title);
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
    const qrVisible = awaitingScan && Boolean(knownQr) && status.qr === knownQr;
    showQr(qrVisible);
    const waitingForQqScan = platform === 'qq' && status.state === 'awaiting_scan' && qrVisible;
    qqScanWaitingSince = waitingForQqScan ? (qqScanWaitingSince ?? now) : null;
    const scanReminderIn = qqScanWaitingSince === null ? null : qqScanWaitingSince + qqScanReminderDelay - now;
    const scanUnacknowledged = scanReminderIn !== null && scanReminderIn <= 0;
    const terminal = terminalLoginStates.has(status.state);
    const qqSessionLabel = platform === 'qq' && status.state === 'authenticating' && qqSessionLabels[status.step];
    const label = scanUnacknowledged ? describe('qq_scan_unacknowledged')
      : qqSessionLabel || status.detail || (status.state === 'awaiting_scan' ? `请使用手机${app}扫码` : loginMessages[status.state]);
    const text = terminal
      ? loginProblem(platform, status) : label || '暂时无法连接，请重试。';
    setText('login-status', text);
    el('login-status').classList.toggle('error', terminal || scanUnacknowledged);
    el('qq-login-hint').hidden = qqLoginHintDismissed || !(platform === 'qq' && (waitingForQqScan
      || (terminal && qqLoginFailuresWithExitHint.has(status.code))));
    const canRefresh = status.state === 'awaiting_scan';
    setText('retry', canRefresh ? '刷新二维码' : '重试');
    el('retry').hidden = !canRefresh && !terminal;
    el('separate-store').hidden = !(platform === 'wechat' && terminal && status.canSeparate);
    if (terminal) {
      loginIntent.finished = true;
      return;
    }
    start = restoring || status.state === 'retrying_start';
    await wait(scanReminderIn > 0 ? Math.min(1300, scanReminderIn) : 1300);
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
    const available = new Set(library.items.filter(item => !item.imported && !item.archive_only).map(item => item.id));
    for (const id of selection) {
      if (!available.has(id)) selection.delete(id);
    }
    if (folder && !library.folders.some(item => item.path === folder)) folder = null;
    if (isAccountTransfer() && folder === null && library.folders.length === 1) {
      folder = library.folders[0].path;
    }
    renderFolders();
    renderGrid();
    return true;
  } catch (error) {
    if (current !== navigation || request !== libraryRequest) return;
    loadFailed = true;
    message(describe(error.message), true, '读取表情库');
  } finally {
    if (current === navigation && request === libraryRequest) {
      loading = false;
      updateControls();
      updateEmptyState();
    }
  }
}

function updateControls() {
  const locked = busy || loading || switchingSource || Boolean(loginIntent && !loginIntent.finished);
  const accountTransfer = isAccountTransfer();
  let canImport = true;
  if (accountTransfer || (isExternal() && Object.hasOwn(sessions, target))) {
    const source = sourceAccount();
    const destination = source || isExternal() ? targetLogin() : null;
    const onSource = Boolean(source && source === destination);
    canImport = Boolean(destination && !onSource && (source || isExternal()));
  }
  if (target === 'xiaohongshu') {
    canImport = xhsState.state === 'ready';
  }
  setText('selection', selection.size ? `已选 ${selection.size} 张` : '');
  el('register').disabled = locked || !canImport || !selection.size;
  el('register-all').disabled = locked || !canImport || folder === null || !pendingImports().length;
  el('select-folder').disabled = locked || !items.some(item => !item.imported && !item.archive_only);
  el('clear').disabled = !selection.size;
  el('export').disabled = locked || favoritesLoading || managing || switchingSource;
  renderSourceActions();
  updateXhsDialogControls();
  const pack = library.folders.find(item => item.path === folder && item.telegram_pack);
  el('save-telegram-pack').hidden = !pack?.count;
  el('save-telegram-pack').disabled = locked;
  el('manage-favorites').disabled = busy || favoritesLoading;
  renderTargetConnection();
  if (managing) renderFavoriteControls();
  for (const id of ['add', 'reload']) el(id).disabled = locked;
  for (const id of ['home', 'direction-toggle', 'telegram-target-token', 'telegram-token-info']) {
    el(id).disabled = busy || favoritesLoading;
  }
}

function updateEmptyState() {
  el('empty').hidden = items.length > 0;
  if (items.length) return;
  if (loading) {
    setText('empty-title', '正在读取表情库…');
  } else if (loadFailed) {
    setText('empty-title', '无法读取表情库');
  } else if (isAccountTransfer() && folder === null) {
    const hint = sessions[target].state === 'succeeded' ? '点击「导出收藏」保存来源账号的表情' : '请先登录来源账号';
    setText('empty-title', library.folders.length ? '请选择来源账号的导出目录' : hint);
  } else if (folder === null && webSessions[routes[route].source]) {
    const source = routes[route].source;
    const state = webSessions[source].state;
    const app = platforms[source].name;
    const title = state === 'ready' ? `尚未读取${app}收藏` : `登录${app}后读取收藏表情`;
    setText('empty-title', state === 'waiting' ? `等待${app}登录…` : title);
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
    name.textContent = item.pack_total == null ? item.name : `${item.name}（${item.count}/${item.pack_total}）`;
    button.append(icon, name);
    folderButtons.set(item.path, button);
    button.addEventListener('click', () => {
      if (managing && !leaveDraft()) return;
      clearFavoriteView();
      if (folder === item.path) { renderGrid(); return; }
      if (isAccountTransfer() || isExternal()) selection.clear();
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
  const button = document.createElement(item.imported || item.archive_only ? 'div' : 'button');
  const preview = document.createElement('span');
  const mark = document.createElement('span');
  const archiveLabel = item.preview_only ? '仅预览' :
    item.name.endsWith('.tgs') ? 'TGS 动画' : 'WebM 视频';
  const label = item.archive_only ? `${item.name} · ${item.preview_only ? archiveLabel : '随贴纸包保存为 ZIP'}` :
    item.imported ? `${item.name} · 已导入` : item.name;
  button.className = 'card';
  button.title = label;
  button.setAttribute('aria-label', label);
  preview.className = 'preview';
  preview.setAttribute('aria-hidden', 'true');
  mark.className = 'card-mark';
  mark.textContent = '✓';
  mark.setAttribute('aria-hidden', 'true');
  button.append(preview, mark);
  if (item.archive_only) {
    button.setAttribute('role', 'img');
    const badge = document.createElement('span');
    badge.className = 'preview-badge';
    badge.setAttribute('aria-hidden', 'true');
    badge.textContent = archiveLabel;
    button.append(badge);
    return { id: item.id, button, preview };
  }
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
  items = folderItems.filter(item => filter === 'all' || (!item.archive_only && Boolean(item.imported) === (filter === 'imported')));
  const folderTitle = activeFolder?.pack_total != null
    ? `${activeFolder.name}（已缓存 ${activeFolder.count}/${activeFolder.pack_total}）`
    : activeFolder?.name || (folder === null ? '选择文件夹' : '全部表情');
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
    if (current === navigation) message(describe(error.message), true, '选择文件夹');
  }
}

function refreshLibrary() {
  message('');
  return loadLibrary();
}

// Only locally formatted messages may bypass the error-code formatter.
class TaskProblem extends Error {}

async function run(kind, input, preparedStart = null, confirmedAccount = null) {
  if (busy) return;
  const current = navigation;
  const readingTelegram = kind === 'external' && input?.[1] === 'desktop_packs';
  let unlockError;
  const registerArgs = [input, target];
  if (kind === 'register' && isAccountTransfer()) {
    const source = sourceAccount();
    const destination = confirmedAccount || targetLogin();
    if (!source || !destination || source === destination) return;
    registerArgs.push(source, destination);
  } else if (kind === 'register' && (confirmedAccount || isExternal())) {
    const destination = confirmedAccount || targetLogin();
    if (!destination) return;
    registerArgs.push(null, destination);
  }
  activeOperation = {
    export: '导出 QQ 收藏', export_wechat: '导出微信收藏', local_qq: '读取本机 QQ 收藏',
    register: `导入${platforms[target].name}收藏`, favorites: `修改${platforms[target].name}收藏`,
    external: `读取${platforms[routes[route].source].name}图片`,
    telegram_pack: '创建 Telegram 表情包', save_telegram_pack: '保存 Telegram 表情包',
    xhs_import: '导入小红书',
  }[kind] || '迁移表情';
  busy = true;
  updateControls();
  showErrors([]);
  el('telegram-pack-url').hidden = true;
  el('stop').hidden = false;
  el('stop').disabled = false;
  const progress = el('progress');
  progress.hidden = false;
  progress.removeAttribute('value');
  message(readingTelegram ? '正在读取 Telegram 贴纸… 如需本地锁定密码，将在此窗口询问。' : ({
    register: '正在添加到收藏…',
    favorites: '正在应用收藏修改…',
    external: '正在读取来源图片…',
    save_telegram_pack: '正在保存 Telegram 表情包…',
    xhs_import: '正在推送到 MuMu 小红书…',
  }[kind] || '正在导出原图…'));
  try {
    let start = preparedStart ? await preparedStart : null;
    if (!start && kind === 'export') start = await api().export_qq();
    else if (!start && kind === 'favorites') start = await api().apply_favorite_changes(target, savedFavorites.revision, favoriteDraft.map(item => item.id));
    else if (!start && kind === 'export_wechat') start = await api().export_wechat();
    else if (!start && kind === 'local_qq') start = await api().read_local_qq(input);
    else if (!start && kind === 'external') start = await api().import_external(...input);
    else if (!start && kind === 'telegram_pack') start = await api().create_telegram_pack(...input);
    else if (!start && kind === 'save_telegram_pack') start = await api().save_telegram_pack(input);
    else if (!start && kind === 'xhs_import') start = await api().import_xhs(input);
    else if (!start) start = await api().register(...registerArgs);
    if (start.cancelled) { message(''); return; }
    if (!start.ok) {
      if (start.error === 'douyin_login_required') webSessions.douyin = {state: 'idle'};
      throw new TaskProblem(describe(start.error));
    }
    while (true) {
      const task = await api().task();
      if (!task.running) {
        const error = task.result?.error;
        if (readingTelegram && ['telegram_local_password_required', 'telegram_local_password_retry'].includes(error)) {
          if (el('stop').disabled) message('已停止');
          else unlockError = error;
        } else {
          await finishTask(kind, task);
        }
        break;
      }
      if (task.total) {
        progress.max = task.total;
        progress.value = task.processed;
        if (kind === 'telegram_pack' && task.processed === task.total) {
          message(`已准备 ${task.done} 张 · 正在向 Telegram 提交或确认…`);
        } else {
          message((['register', 'xhs_import'].includes(kind) ? '已确认 ' + task.done : '已处理 ' + task.processed) + ' / ' + task.total + ' 张');
        }
      } else if (kind === 'external' && task.processed) {
        message(`已读取 ${task.done} 张图片`);
      }
      await wait(450);
    }
  } catch (error) {
    message(error instanceof TaskProblem ? error.message : describe(error.message), true);
  } finally {
    activeOperation = '';
    busy = false;
    progress.hidden = true;
    el('stop').hidden = true;
    updateControls();
    void drainFavoritePreviews();
  }
  if (unlockError && current === navigation && !el('workspace').hidden) {
    openTelegramUnlock(unlockError === 'telegram_local_password_retry');
  }
}

function openResultFolder(path) {
  if (folder !== path) selection.clear();
  folder = path;
  page = 0;
  setFilter('all');
  return loadLibrary();
}

async function finishTask(kind, task) {
  const result = task.result;
  if (kind === 'xhs_import') {
    const done = result.done ?? task.done ?? 0;
    const total = result.total ?? task.total ?? 0;
    if (result.ok) {
      message(`已确认导入 ${done} / ${total} 张。${result.animation_note || ''}`);
    } else if (result.status === 'cancelled') {
      message(`已停止 · 已确认 ${done} / ${total} 张`);
    } else {
      const pending = Array.isArray(result.pending) && result.pending.length
        ? ` · 待核对 ${result.pending.join('、')}` : '';
      message(`${describe(result.error || result.status)} · 已确认 ${done} / ${total} 张${pending}`, true);
    }
    showErrors(result.failed || []);
    if (['xhs_device_offline', 'xhs_app_not_running', 'target_device_changed'].includes(result.error)) {
      xhsState = {state: 'idle'};
    }
    return;
  }
  if (kind === 'telegram_pack') {
    showErrors(result.failed || []);
    if (!result.ok) {
      message(result.status === 'cancelled' ? '已停止' : describe(result.error || result.status), result.status !== 'cancelled');
      return;
    }
    const link = el('telegram-pack-url');
    link.value = result.url;
    link.hidden = false;
    const skipped = result.failed.length ? ` · 跳过 ${result.failed.length} 张` : '';
    const duplicates = result.duplicates ? ` · 合并 ${result.duplicates} 张重复表情` : '';
    message(`表情包已创建 · ${result.done} 张${skipped}${duplicates} · 复制链接到 Telegram 添加`);
    return;
  }
  if (kind === 'save_telegram_pack') {
    if (result.ok) message(`已保存 ${result.done} 张 · ${result.path}`);
    else if (result.status === 'cancelled') message('已停止');
    else message(describe(result.error || result.status), true);
    return;
  }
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
    const error = result.error || failures.find(item => item.error)?.error || result.failed?.[0]?.error;
    const prefix = error ? describe(error) : ended[result.status] || describe(result.status);
    const skippedHint = skipped ? ` · 跳过 ${skipped} 张已有表情` : '';
    const refreshHint = loadFailed ? ' · 表情库刷新失败，请重试' : '';
    message(`${prefix} · 已确认 ${done} / ${total} 张${skippedHint}${refreshHint}`, !result.ok || loadFailed);
    showErrors(failures);
    return;
  }
  if (kind === 'external') {
    if (result.error) {
      const details = [];
      if (result.client === 'sdk') details.push('设备端自动化');
      if (Number.isInteger(result.http_status)) details.push(`HTTP ${result.http_status}`);
      throw new TaskProblem([describe(result.error), ...details].join(' · '));
    }
    const failures = Array.isArray(result.failed) ? result.failed : [];
    if (result.folder) await openResultFolder(result.folder);
    const previewSummary = result.previews_only ? ` · 仅预览 ${result.previews_only} 张` : '';
    const summary = result.pack_count != null
      ? `已读取 ${result.pack_count} 个贴纸包 · 已缓存原件 ${result.added + result.reused}/${result.total} 张${previewSummary} · 缺失原件 ${result.missing} · 不支持 ${result.unsupported} · 校验失败 ${result.invalid}`
      : result.ok
        ? `已添加 ${result.added ?? 0} 张，复用 ${result.reused ?? 0} 张，失败 ${failures.length} 项`
        : '这次未添加图片';
    message((result.cancelled ? '已停止 · ' : '') + summary, loadFailed || failures.length > 0);
    showErrors(failures);
    return;
  }
  if (result.folder) {
    if (isAccountTransfer() && !result.account) {
      throw new TaskProblem(describe('source_account_unknown'));
    }
    await openResultFolder(result.folder);
  } else {
    await loadLibrary();
  }
  const stopped = result.cancelled ? '已停止 · ' : '';
  const refreshHint = loadFailed ? ' · 表情库刷新失败，请重试' : '';
  if (kind === 'export' || kind === 'local_qq') {
    if (typeof result.copied !== 'number') throw new TaskProblem(describe(result.error || result.status));
    const summary = kind === 'local_qq'
      ? `已读取本机缓存 ${result.copied} 张，复用 ${result.reused} 张，跳过 ${result.skipped} 张`
      : `导出 ${result.copied} 张，复用 ${result.reused} 张，失败 ${result.failed.length} 张`;
    message(stopped + summary + refreshHint, loadFailed || Boolean(result.failed?.length) || Boolean(result.skipped));
    showErrors(result.failed || []);
  } else {
    if (typeof result.exported !== 'number') throw new TaskProblem(describe(result.error || result.status));
    const summary = `已导出 ${result.exported} / ${result.total} 张，跳过 ${result.skipped.length} 张`;
    message(stopped + summary + refreshHint, loadFailed || result.skipped.length > 0);
    showErrors(result.skipped.map(item => ({ ...item, error: item.reason })));
  }
}

function showErrors(items) {
  const list = el('error-list');
  list.replaceChildren();
  const first = items[0]?.error;
  if (first && !el('message').textContent.includes(describe(first))) {
    const summary = el('message').textContent;
    const failure = describe(first);
    message(`${summary.split('\n').at(-1)} · ${failure}`, true);
  }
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
    if (request === favoritesRequest) message(describe(error.message), true, '读取收藏');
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
el('target-connect').addEventListener('click', event => {
  const trigger = event.currentTarget;
  if (!isAccountTransfer()) {
    openAccount(target, trigger);
    return;
  }
  const source = sourceAccount();
  const connected = sessions[target].state === 'succeeded' && sessions[target].account;
  if (!source) return;
  if (targetLogin() && connected !== source) {
    openAccount(target, trigger);
    return;
  }
  const checkRecipient = async () => {
    const recipient = sessions[target].account;
    if (!recipient) message(describe(`${target}_login_required`), true);
    else if (recipient === source) message(describe('same_transfer_account'), true);
    else {
      recipients[target] = recipient;
      await refreshLibrary();
    }
  };
  if (connected) void switchAccount(target, trigger, checkRecipient, '切换接收账号');
  else void signIn(target, checkRecipient, trigger);
});
el('logout').addEventListener('click', async event => {
  const platform = accountDialogPlatform;
  const button = event.currentTarget;
  button.disabled = true;
  ++loginGeneration;
  try {
    const result = await api().logout(platform);
    if (!result.ok) throw new Error(result.error);
    recipients[platform] = null;
    ++loginGeneration;
    updateConnection(platform, { state: 'idle' });
    if (platform === target) {
      clearFavoriteView();
      if (!isAccountTransfer() && !isExternal()) selection.clear();
      await loadLibrary();
    }
    el('account-dialog').close();
    message('已退出' + platforms[platform].name + '登录。');
  } catch (error) {
    setText('account-dialog-status', `退出${platforms[platform].name} · v${version}\n${describe(error.message)}`);
  } finally {
    button.disabled = false;
  }
});

function renderRouteMap() {
  const nodes = {
    douyin: [245, 74], xiaohongshu: [575, 74],
    qq: [122, 239], wechat: [698, 239], telegram: [410, 389],
  };
  const diagram = el('route-diagram');
  const lines = diagram.querySelector('.route-lines');
  const { width, height } = lines.viewBox.baseVal;
  const arrows = el('route-arrows');
  const svg = (tag, attrs) => {
    const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, value);
    return element;
  };
  const place = (element, [x, y]) => {
    element.style.left = `${100 * x / width}%`;
    element.style.top = `${100 * y / height}%`;
  };
  for (const [platform, nodeValue] of Object.entries(nodes)) {
    const point = nodeValue;
    const node = document.createElement('div');
    node.className = 'route-node';
    node.dataset.platform = platform;
    place(node, point);
    const icon = document.createElement('span');
    icon.className = 'route-node-icon';
    const mark = svg('svg', { 'aria-hidden': 'true' });
    mark.append(svg('use', { href: `#icon-${platform}` }));
    icon.append(mark);
    const label = document.createElement('small');
    label.textContent = platforms[platform].name;
    if (routes[`${platform}-to-${platform}`]) {
      const launch = document.createElement('button');
      launch.id = `${platform}-node`;
      launch.type = 'button';
      launch.className = 'platform-node-hit';
      launch.disabled = true;
      launch.setAttribute('aria-label', `${platforms[platform].name}账号互传`);
      const action = document.createElement('span');
      action.className = 'platform-node-action';
      action.textContent = '账号互传';
      label.append(action);
      launch.append(icon, label);
      launch.addEventListener('click', () => openDirection(`${platform}-to-${platform}`));
      node.append(launch);
    } else {
      node.append(icon, label);
    }
    el('route-nodes').append(node);
  }

  const routeByPair = new Map(Object.entries(routes).map(([id, { source, target }]) => [`${source}/${target}`, id]));
  const traces = new Map();
  const hits = [];
  const unavailable = svg('g', { class: 'route-unavailable' });
  for (const [source, start] of Object.entries(nodes)) {
    for (const [target, end] of Object.entries(nodes)) {
      if (source === target) continue;
      const pair = `${source}/${target}`;
      const id = routeByPair.get(pair);
      const dx = end[0] - start[0];
      const dy = end[1] - start[1];
      const distance = Math.hypot(dx, dy);
      const ux = dx / distance;
      const uy = dy / distance;
      const reverseId = routeByPair.get(`${target}/${source}`);
      const separation = id && reverseId ? -2.4 : -8;
      const perpendicular = [uy * separation, -ux * separation];
      const inset = 25;
      const x1 = start[0] + ux * inset + perpendicular[0];
      const y1 = start[1] + uy * inset + perpendicular[1];
      const x2 = end[0] - ux * inset + perpendicular[0];
      const y2 = end[1] - uy * inset + perpendicular[1];
      const segment = `M ${x1} ${y1} L ${x2} ${y2}`;
      const full = `M ${start[0] + perpendicular[0]} ${start[1] + perpendicular[1]} L ${end[0] + perpendicular[0]} ${end[1] + perpendicular[1]}`;
      const angle = Math.atan2(dy, dx) * 180 / Math.PI;
      const midpoint = .44;
      const arrowPoint = [start[0] + dx * midpoint + perpendicular[0], start[1] + dy * midpoint + perpendicular[1]];
      if (!id) {
        unavailable.append(
          svg('path', { d: segment, class: 'route-stroke unavailable', 'data-direction': pair }),
          svg('path', {
            d: 'M -3 -4 L 3 0 L -3 4', class: 'route-muted-arrow',
            transform: `translate(${arrowPoint.join(' ')}) rotate(${angle})`,
          }),
        );
        continue;
      }
      traces.set(id, { segment, full });
      lines.append(svg('path', { d: segment, class: 'route-stroke' }));
      hits.push(svg('path', { d: segment, class: 'route-hit', 'data-route': id }));
      const button = document.createElement('button');
      button.id = id;
      button.type = 'button';
      button.disabled = true;
      button.className = 'route-arrow';
      button.dataset.route = id;
      button.setAttribute('aria-label', `${platforms[source].name} 到 ${platforms[target].name}`);
      button.style.setProperty('--angle', `${angle}deg`);
      place(button, arrowPoint);
      const arrow = svg('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true' });
      arrow.append(svg('path', { d: 'M 5 8 H 11 M 8 5 L 11 8 L 8 11' }));
      button.append(arrow);
      button.addEventListener('click', () => openDirection(id));
      arrows.append(button);
    }
  }
  const guide = svg('path', { class: 'route-guide' });
  const trace = svg('path', { class: 'route-trace' });
  lines.prepend(unavailable, guide);
  lines.append(trace, ...hits);
  let hovered;
  let focused;
  function previewRoute() {
    const id = hovered || focused;
    const pair = routes[id];
    diagram.querySelectorAll('[data-highlight]').forEach(node => node.removeAttribute('data-highlight'));
    const preview = el('route-preview');
    if (!pair) {
      guide.removeAttribute('d');
      trace.removeAttribute('d');
      preview.textContent = '';
      return;
    }
    const { full, segment } = traces.get(id);
    guide.setAttribute('d', full);
    trace.setAttribute('d', segment);
    el(id).setAttribute('data-highlight', '');
    for (const platform of [pair.source, pair.target]) {
      diagram.querySelector(`.route-node[data-platform="${platform}"]`)?.setAttribute('data-highlight', '');
    }
    preview.textContent = `${platforms[pair.source].name} → ${platforms[pair.target].name}`;
  }
  diagram.addEventListener('pointermove', event => {
    const id = event.target.closest('[data-route]')?.dataset.route;
    if (hovered === id) return;
    hovered = id;
    previewRoute();
  });
  diagram.addEventListener('pointerleave', () => { hovered = undefined; previewRoute(); });
  diagram.addEventListener('focusin', event => { focused = event.target.dataset.route; previewRoute(); });
  diagram.addEventListener('focusout', () => { focused = undefined; previewRoute(); });
  lines.addEventListener('click', event => {
    const id = event.target.closest('[data-route]')?.dataset.route;
    if (id) el(id)?.click();
  });
}

renderRouteMap();
el('dismiss-qq-login-hint').addEventListener('click', () => {
  qqLoginHintDismissed = true;
  el('qq-login-hint').hidden = true;
  el('retry').focus();
});
el('retry').addEventListener('click', () => {
  if (loginIntent) signIn(loginIntent.platform, loginIntent.onSuccess, loginIntent.trigger, !loginIntent.finished);
});
el('separate-store').addEventListener('click', () => {
  if (loginIntent?.platform === 'wechat') signIn('wechat', loginIntent.onSuccess, loginIntent.trigger, false, true);
});
el('back').addEventListener('click', () => returnFromLogin(loginIntent?.trigger));
el('home').addEventListener('click', () => {
  if (managing && !leaveDraft()) return;
  clearFavoriteView();
  invalidateNavigation();
  showScreen('welcome', el(route) || el(`${routes[route].source}-node`));
});
el('direction-toggle').addEventListener('click', event => {
  if (isAccountTransfer() || isExternal() || ['telegram', 'xiaohongshu'].includes(target)) el('home').click();
  else if (!managing || leaveDraft()) openDirection(target === 'wechat' ? 'to-qq' : 'wechat', event.currentTarget);
});
el('add').addEventListener('click', pick);
el('reload').addEventListener('click', () => {
  if (!managing) void refreshLibrary();
  else if (!busy && leaveDraft()) void loadFavorites(target);
});
function openSourceDialog(preset) {
  const source = el('external-source');
  for (const option of source.options) {
    if (option.value === 'qq' || option.value === 'wechat') option.hidden = target !== 'telegram';
  }
  source.hidden = el('external-source-label').hidden = Boolean(preset);
  source.value = preset || 'local';
  setText('source-dialog-title', preset ? el('export').textContent : '添加表情来源');
  updateSourceDialog();
  el('source-dialog').showModal();
}
el('export').addEventListener('click', event => {
  const source = routes[route].source;
  const web = webSources[source];
  if (web) {
    if (webSessions[source].state === 'ready') void run('external', null, api()[web.read]());
    else void connectWebSource(source);
    return;
  }
  if (source === 'telegram') {
    openSourceDialog(source);
  } else {
    const exportKind = source === 'qq' ? 'export' : 'export_wechat';
    const account = sessions[source].state === 'succeeded' && sessions[source].account;
    if (account && isAccountTransfer() && recipients[source] === account) {
      void switchAccount(source, event.currentTarget, null, '切换来源账号');
    } else if (account) {
      void run(exportKind);
    } else {
      if (isAccountTransfer()) recipients[source] = null;
      void signIn(source, null, event.currentTarget);
    }
  }
});
el('read-local-qq').addEventListener('click', async () => {
  const current = navigation;
  switchingSource = true;
  updateControls();
  try {
    const result = await api().qq_local_accounts();
    if (current !== navigation) return;
    if (!result.ok) throw new Error(result.error);
    if (!result.accounts.length) {
      message('未找到本机 QQ 收藏缓存。请检查 QQ 是否在这台电脑上登录过。', true);
      return;
    }
    const choices = result.accounts.map((item, index) => `${index + 1}. QQ ${item.qq}（${item.count} 个文件）`).join('\n');
    const answer = window.prompt(`只读取这台电脑上已有的原图，数量可能少于手机收藏。请选择账号编号：\n${choices}`);
    if (answer === null) return;
    const selected = result.accounts[Number(answer) - 1];
    if (!selected) {
      message('账号编号无效，请重新选择。', true);
      return;
    }
    await run('local_qq', selected.qq);
  } catch (error) {
    if (current === navigation) message(describe(error.message), true, '读取本机 QQ');
  } finally {
    switchingSource = false;
    updateControls();
  }
});

async function switchAccount(platform, trigger, onSuccess, action) {
  if (switchingSource || busy || loading || managing) return;
  const current = navigation;
  switchingSource = true;
  ++loginGeneration;
  updateControls();
  try {
    const result = await api().logout(platform);
    if (!result.ok) throw new Error(result.error);
    recipients[platform] = null;
    ++loginGeneration;
    updateConnection(platform, {state: 'idle'});
    if (current === navigation) void signIn(platform, onSuccess, trigger);
  } catch (error) {
    if (current === navigation) message(describe(error.message), true, action);
  } finally {
    switchingSource = false;
    updateControls();
  }
}

el('change-source-account').addEventListener('click', () => {
  if (switchingSource || busy || managing) return;
  const source = routes[route].source;
  if (webSources[source]) void connectWebSource(source, true);
  else void switchAccount(source, el('export'), null, '切换来源账号');
});
async function connectWebSource(source, switchAccount = false) {
  const config = webSources[source];
  const generation = ++webLoginGeneration;
  webSessions[source] = {state: 'waiting'};
  switchingSource = true;
  updateControls();
  updateEmptyState();
  message('');
  try {
    const result = await api()[config.open](switchAccount);
    if (!result.ok) throw new Error(result.error);
  } catch (error) {
    if (generation === webLoginGeneration) {
      webSessions[source] = {state: 'idle'};
      message(describe(error.message), true, `连接${platforms[source].name}`);
    }
    return;
  } finally {
    switchingSource = false;
    updateControls();
  }
  while (generation === webLoginGeneration) {
    try {
      const status = await api()[config.status]();
      if (generation !== webLoginGeneration) return;
      if (status.state === 'ready' || status.state === 'idle') {
        webSessions[source] = status;
        renderSourceActions();
        updateEmptyState();
        return;
      }
    } catch {
      if (generation !== webLoginGeneration) return;
    }
    await wait(900);
  }
}
el('save-telegram-pack').addEventListener('click', () => void run('save_telegram_pack', folder));
function updateSourceDialog() {
  const source = el('external-source').value;
  const account = source === 'qq' || source === 'wechat';
  el('source-telegram-fields').hidden = source !== 'telegram';
  el('export-source-account').hidden = !account;
  if (account) setText('export-source-account', sessions[source].state === 'succeeded' ? '导出当前账号收藏' : '登录来源账号');
  el('source-local-actions').hidden = account || source === 'telegram';
}
el('external-source').addEventListener('change', updateSourceDialog);
for (const [id, mode] of [['read-source-files', 'files'], ['read-source-folder', 'folder']]) {
  el(id).addEventListener('click', () => {
    const source = el('external-source').value;
    el('source-dialog').close();
    void run('external', [source, mode, '']);
  });
}
el('export-source-account').addEventListener('click', () => {
  const source = el('external-source').value;
  el('source-dialog').close();
  if (sessions[source].state === 'succeeded' && sessions[source].account) {
    void run(source === 'qq' ? 'export' : 'export_wechat');
  } else {
    void signIn(source, () => openSourceDialog(source), el('export'));
  }
});
el('read-source-pack').addEventListener('click', () => {
  el('source-dialog').close();
  void run('external', ['telegram', 'desktop_packs', '']);
});

const telegramUnlock = el('telegram-unlock-dialog');
const telegramPasscode = el('telegram-source-token');
function openTelegramUnlock(retry) {
  telegramUnlock.returnValue = '';
  telegramPasscode.value = '';
  el('telegram-unlock-error').hidden = !retry;
  message('等待输入 Telegram Desktop 本地锁定密码');
  telegramUnlock.showModal();
}
el('telegram-unlock-cancel').addEventListener('click', () => telegramUnlock.close());
telegramUnlock.addEventListener('close', () => {
  if (telegramUnlock.open || telegramUnlock.returnValue === 'continue') return;
  telegramPasscode.value = '';
  message('');
  el('export').focus();
});
el('telegram-unlock-form').addEventListener('submit', event => {
  event.preventDefault();
  const passcode = telegramPasscode.value;
  telegramPasscode.value = '';
  telegramUnlock.close('continue');
  void run('external', ['telegram', 'desktop_packs', passcode]);
});

const telegramToken = el('telegram-target-token');
el('telegram-token-info').addEventListener('click', () => el('telegram-token-dialog').showModal());

let telegramSelection = [];
function openTelegramDialog(ids) {
  if (!ids.length || ids.length > 50) {
    message(describe('telegram_selection_limit'), true);
    return;
  }
  if (!telegramToken.value.trim()) {
    message('请先填写 Bot Token。', true);
    telegramToken.focus();
    return;
  }
  telegramSelection = ids;
  setText('telegram-selection', `已选 ${ids.length} 张。仅提交静态贴纸。`);
  message('');
  el('telegram-dialog').showModal();
}
el('telegram-create-cancel').addEventListener('click', () => el('telegram-dialog').close());
el('telegram-create-form').addEventListener('submit', event => {
  event.preventDefault();
  el('telegram-dialog').close();
  void run('telegram_pack', [telegramSelection, telegramToken.value.trim(), el('telegram-owner').value, el('telegram-title').value]);
});
el('telegram-pack-url').addEventListener('click', event => event.currentTarget.select());
el('telegram-pack-url').addEventListener('focus', event => event.currentTarget.select());
const xhsDialog = el('xhs-device-dialog');
const xhsManualDialog = el('xhs-manual-dialog');

function describeXhsDeviceStatus(status) {
  if (!status.ok) return describe(status.error);
  if (status.selected?.serial) return '请在 MuMu 中打开并登录小红书，然后重新检测。';
  const online = (status.devices || []).filter(device => device.state === 'device');
  if (online.length > 1) return `检测到 ${online.length} 台在线设备。请点「手动导入」选择 MuMu。`;
  if (status.adb) return '已找到 ADB，但没有在线设备。请启动 MuMu 后再查找，或填写 MuMu ADB 地址。';
  if (status.error === 'xhs_adb_not_found') return '自动查找不到 ADB。请点「手动导入」填写 MuMu 的 adb.exe 路径。';
  return describe(status.error);
}

function updateXhsDialogControls() {
  const locked = busy || Boolean(xhsRequest);
  for (const id of ['xhs-discover', 'xhs-open-manual', 'xhs-back-to-setup', 'xhs-adb-path', 'xhs-endpoint', 'xhs-device']) {
    el(id).disabled = locked;
  }
  el('xhs-find-devices').disabled = locked || !el('xhs-adb-path').value.trim();
  el('xhs-select-device').disabled = locked || !el('xhs-adb-path').value.trim() || !el('xhs-device').value;
}

function openXhsSetup(reset = true) {
  if (reset) {
    xhsDetectionAttempted = false;
    setText('xhs-device-status', '');
    setText('xhs-discover', '检测 MuMu');
    el('xhs-open-manual').hidden = true;
    el('xhs-device-status').classList.remove('error');
  }
  xhsDialog.showModal();
}

function refreshXhsStatus(dialog, feedback, fetchStatus, listOnly = false) {
  if (xhsRequest) return;
  const current = navigation;
  const statusId = dialog === xhsDialog ? 'xhs-device-status' : 'xhs-manual-status';
  xhsState = {state: 'checking'};
  setText(statusId, feedback);
  el(statusId).classList.remove('error');
  xhsRequest = Promise.resolve().then(fetchStatus).catch(error => ({
    ok: false, error: error.message || 'xhs_window_unavailable',
  })).then(status => {
    if (current !== navigation) return;
    const selected = !listOnly && status.ok ? status.selected : null;
    const ready = selected?.serial && selected.version && selected.foreground_package === 'com.xingin.xhs';
    xhsState = ready ? {...selected, state: 'ready'} : {state: selected ? 'background' : 'idle'};
    if (status.config) {
      el('xhs-adb-path').value = status.config.adb_path || '';
      el('xhs-endpoint').value = status.config.endpoint || '';
    }
    if (dialog === xhsDialog || status.devices || listOnly) {
      renderXhsDevices(status.devices || [], selected?.serial);
    }
    if (ready) {
      if (dialog.open) {
        dialog.close();
        message('MuMu 已连接。导入前，请在小红书聊天中打开「已添加的表情」面板。');
        if (routes[route].source === 'telegram' && folder === null) openSourceDialog('telegram');
      }
      return;
    }
    if (listOnly && status.ok) {
      const online = status.devices.filter(device => device.state === 'device');
      setText(statusId, online.length ? '请选择要连接的设备。' : '未检测到设备。请确认 MuMu 已启动，并检查 adb.exe 路径；ADB 地址不知道时可留空。');
    } else {
      el(statusId).classList.add('error');
      setText(statusId, describeXhsDeviceStatus(status));
    }
    if (dialog === xhsDialog) {
      setText('xhs-discover', '重新检测');
      el('xhs-open-manual').hidden = false;
    }
  }).finally(() => {
    xhsRequest = null;
    updateControls();
  });
  updateControls();
}

el('xhs-target-settings').addEventListener('click', () => openXhsSetup());
const xhsHelpDialog = el('xhs-help-dialog');
document.querySelectorAll('[data-help-title]').forEach(button => {
  button.addEventListener('click', () => {
    setText('xhs-help-title', button.dataset.helpTitle);
    setText('xhs-help-text', button.dataset.help);
    xhsHelpDialog.showModal();
  });
});
el('xhs-discover').addEventListener('click', () => {
  const retry = xhsDetectionAttempted;
  xhsDetectionAttempted = true;
  refreshXhsStatus(xhsDialog, '正在检测 MuMu…', async () => {
    if (retry) {
      const result = await api().xhs_discover_devices(el('xhs-adb-path').value.trim(), el('xhs-endpoint').value.trim());
      if (!result.ok) return result;
    }
    return api().xhs_device_status();
  });
});
el('xhs-open-manual').addEventListener('click', () => {
  xhsDialog.close();
  el('xhs-adb-path').value = '';
  setText('xhs-manual-status', '');
  renderXhsDevices([], '');
  xhsManualDialog.showModal();
  el('xhs-adb-path').focus();
});
el('xhs-back-to-setup').addEventListener('click', () => {
  xhsManualDialog.close();
  openXhsSetup(false);
});
el('xhs-find-devices').addEventListener('click', () => {
  const adb = el('xhs-adb-path').value.trim();
  if (!adb) {
    setText('xhs-manual-status', '请先填写 MuMu 的 adb.exe 完整路径。');
    el('xhs-manual-status').classList.add('error');
    el('xhs-adb-path').focus();
    return;
  }
  const endpoint = el('xhs-endpoint').value.trim();
  refreshXhsStatus(xhsManualDialog, '正在使用指定的 adb.exe 查找设备…', () => api().xhs_discover_devices(adb, endpoint), true);
});
el('xhs-adb-path').addEventListener('input', () => {
  if (el('xhs-adb-path').value.trim()) {
    el('xhs-manual-status').classList.remove('error');
    if (el('xhs-manual-status').textContent.startsWith('请先填写')) {
      setText('xhs-manual-status', '');
    }
  }
  updateXhsDialogControls();
});
el('xhs-device').addEventListener('change', updateXhsDialogControls);
el('xhs-select-device').addEventListener('click', () => {
  const serial = el('xhs-device').value;
  const adb = el('xhs-adb-path').value.trim();
  if (!adb) {
    setText('xhs-manual-status', '请先填写 MuMu 的 adb.exe 完整路径。');
    el('xhs-manual-status').classList.add('error');
    el('xhs-adb-path').focus();
    return;
  }
  const endpoint = el('xhs-endpoint').value.trim();
  refreshXhsStatus(xhsManualDialog, '正在连接设备…', () => api().xhs_select_device(serial, adb, endpoint));
});
function submitTransfer(ids, trigger) {
  const current = navigation;
  const requested = new Set(ids);
  const source = isAccountTransfer() ? sourceAccount() : null;
  const submit = async () => {
    const destination = targetLogin();
    if (!destination) {
      message(describe(`${target}_login_required`), true);
      return;
    }
    if (source === destination) {
      message(describe('same_transfer_account'), true);
      return;
    }
    const refreshed = await loadLibrary();
    if (current !== navigation) return;
    if (targetLogin() !== destination) {
      message(describe('target_account_changed'), true);
      return;
    }
    if (!refreshed) return;
    if (source && sourceAccount() !== source) {
      message('来源账号已变化，请重新选择表情。', true);
      return;
    }
    const candidates = library.items.filter(item => requested.has(item.id) && !item.imported && !item.archive_only);
    const unsupported = item => target === 'qq' && /\.wxgf$/i.test(item.name);
    const available = candidates.filter(item => !unsupported(item));
    const skipped = candidates.length - available.length;
    if (!available.length) {
      if (skipped) message(`QQ 不支持 wxgf，已跳过 ${skipped} 张。原文件保留。`, true);
      else message('当前选择中没有待导入的表情。');
      return;
    }
    const masked = destination.length > 4 ? `••••${destination.slice(-4)}` : '••••';
    const skippedHint = skipped ? `（跳过 ${skipped} 张 QQ 不支持的 wxgf）` : '';
    const prompt = `确认导入 ${available.length} 张表情到${platforms[target].name}账号 ${masked}${skippedHint}？`;
    if (!window.confirm(prompt)) return;
    await run('register', available.map(item => item.id), null, destination);
  };
  if (!targetLogin()) void signIn(target, submit, trigger);
  else void submit();
}

el('register').addEventListener('click', event => {
  if (!selection.size) return;
  if (target === 'xiaohongshu') void run('xhs_import', [...selection]);
  else if (target === 'telegram') openTelegramDialog([...selection]);
  else {
    const ids = routes[route].source === 'telegram'
      ? library.items.filter(item => selection.has(item.id)).map(item => item.id)
      : [...selection];
    submitTransfer(ids, event.currentTarget);
  }
});
el('register-all').addEventListener('click', event => {
  const pending = pendingImports().map(item => item.id);
  if (target === 'xiaohongshu') {
    if (pending.length) void run('xhs_import', pending);
    return;
  }
  if (target === 'telegram') {
    if (pending.length) openTelegramDialog(pending);
    return;
  }
  if (pending.length) submitTransfer(pending, event.currentTarget);
});
el('stop').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await api().stop();
  } catch (error) {
    if (!button.hidden) button.disabled = false;
    message(describe(error.message), true, '停止任务');
  }
});
el('prev').addEventListener('click', () => { page--; renderGrid(); });
el('next').addEventListener('click', () => { page++; renderGrid(); });
el('select-folder').addEventListener('click', () => {
  for (const item of items) {
    if (!item.imported && !item.archive_only) selection.add(item.id);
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
async function notifyUpdate() {
  let release;
  try {
    release = await api().check_for_update();
  } catch {
    return;
  }
  if (!release) return;
  while (busy || document.querySelector('dialog[open]') || !el('sign-in').hidden) await wait(500);
  const dialog = el('update-dialog');
  const button = el('update-open');
  setText('update-version', `当前版本 ${release.current}，新版本 ${release.tag}。`);
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      if (await api().open_release(release.tag)) {
        dialog.close();
        return;
      }
    } catch {
      // Leave the prompt open so the user can retry.
    } finally {
      button.disabled = false;
    }
    el('update-error').hidden = false;
  });
  dialog.showModal();
}

window.addEventListener('pywebviewready', () => {
  document.querySelectorAll('.platform-node-hit, .route-arrow').forEach(button => { button.disabled = false; });
  updateSourceDialog();
  setText('bridge-status', '');
  for (const platform of Object.keys(sessions)) void watchConnection(platform);
  void notifyUpdate();
}, { once: true });
