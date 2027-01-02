import tempfile
import unittest
from pathlib import Path

from stickercarry import __version__
from stickercarry.desktop import _desktop_html

try:
    from playwright.sync_api import Error, expect, sync_playwright
except ImportError:
    sync_playwright = None


BRIDGE = """
const stickers = ['☕', '🍓', '😎', '🪴', '🌙', '🎈', '🐧', '✨', '🎧', '🦊', '🥐', '😊'];
const mock = window.mock = {
  calls: [], previews: [], imported: new Set([2, 5]),
  sessions: { wechat: { state: 'reconnecting' }, qq: { state: 'idle' } },
};
window.pywebview = { api: {
  connection: async platform => mock.sessions[platform],
  check_for_update: async () => new URLSearchParams(location.search).has('new-release')
    ? { current: '1.0.0', tag: 'v1.1.0' } : null,
  open_release: async tag => { mock.calls.push(['open_release', tag]); return true; },
  login: async () => mock.sessions.wechat,
  login_qq: async () => mock.sessions.qq,
  logout: async platform => {
    mock.calls.push(['logout', platform]);
    mock.sessions[platform] = { state: 'idle' };
    return { ok: true };
  },
  library: async platform => ({
    folders: [
      { path: 'exports', name: '导出', count: 12 },
      { path: 'exports/QQ', name: 'QQ', count: 12, depth: 1 },
      { path: 'exports/QQ/123456789', name: '123456789', count: 6, depth: 2 },
      { path: 'exports/QQ/987654321', name: '987654321', count: 6, depth: 2 },
      { path: 'exports/wechat', name: '微信', count: 0, depth: 1 },
      { path: 'daily', name: '日常收藏', count: 12 },
    ],
    items: Array.from({ length: 58 }, (_, id) => ({
      id, name: `表情 ${String(id + 1).padStart(2, '0')}.png`,
      folders: id < 12 ? ['daily', 'exports', 'exports/QQ',
        id < 6 ? 'exports/QQ/123456789' : 'exports/QQ/987654321'] : [],
      imported: platform === 'wechat' && mock.imported.has(id),
    })),
  }),
  thumbnail: async id => 'data:image/svg+xml,' + encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="84" height="78"><text x="42" y="54" text-anchor="middle" font-size="46" font-family="Segoe UI Emoji">' + stickers[id % stickers.length] + '</text></svg>'),
  choose_folder: async () => {
    mock.calls.push(['choose_folder']);
    return { ok: true, path: 'daily' };
  },
  export_qq: async (...args) => {
    mock.calls.push(['export_qq', ...args]);
    mock.task = { running: false, result: { copied: 6, reused: 0, failed: [], folder: 'exports/QQ/123456789' } };
    return { ok: true };
  },
  export_wechat: async () => {
    mock.calls.push(['export_wechat']);
    mock.task = { running: false, result: { exported: 0, total: 0, skipped: [] } };
    return { ok: true };
  },
  favorites: async platform => ({ ok: true, collection: {
    revision: platform, canReorder: true, canDelete: true, items: (mock.favoriteIds || [0, 1, 2]).map(id => ({ id: String(id) })),
  } }),
  favorite_thumbnail: async (platform, id) => {
    mock.previews.push([platform, id]);
    return pywebview.api.thumbnail(Number(id));
  },
  apply_favorite_changes: async (platform, revision, order) => {
    mock.calls.push(['favorites', platform, order]);
    mock.task = { running: false, result: { ok: true, collection: {
      revision, canReorder: true, canDelete: true, items: order.map(id => ({ id })),
    } } };
    return { ok: true };
  },
  register: async (ids, platform) => {
    if (mock.sessions[platform].state !== 'succeeded') {
      return { ok: false, error: platform + '_login_required' };
    }
    mock.calls.push(['register', ids, platform]);
    mock.imported.add(ids[0]);
    mock.task = { running: false, total: ids.length, result: {
      ok: false, status: 'paused', done: 1,
      results: [{ ok: false, name: '表情 02.png', error: 'http_503:custom-stickers:media_queue_full' }],
    } };
    return { ok: true };
  },
  task: async () => mock.task,
} };
window.addEventListener('DOMContentLoaded', () => window.dispatchEvent(new Event('pywebviewready')));
"""


@unittest.skipUnless(sync_playwright, "install Playwright for desktop UI checks")
class DesktopUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        try:
            cls.browser = playwright.chromium.launch(channel="msedge")
        except Error as error:
            if "distribution 'msedge' is not found" not in str(error):
                raise
            raise unittest.SkipTest("install Microsoft Edge for desktop UI checks") from error
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        html = Path(temp.name, "desktop.html")
        html.write_text(_desktop_html(), encoding="utf-8")
        self.page = self.browser.new_page(viewport={"width": 1100, "height": 740})
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.add_init_script(BRIDGE)
        self.page.goto(html.as_uri())

    def enter(self, route):
        expect(self.page.locator(route)).to_be_enabled(timeout=2000)
        self.page.locator(route).click()
        expect(self.page.locator("#workspace")).to_be_visible()

    def test_startup_notifies_about_a_new_release_and_opens_its_page(self):
        page = self.page
        expect(page.locator('#wechat')).to_be_enabled()
        expect(page.get_by_role('dialog', name='发现新版本')).to_be_hidden()
        page.goto(page.url + '?new-release')
        update = page.get_by_role('dialog', name='发现新版本')
        expect(update).to_be_visible()
        expect(update).to_contain_text('当前版本 1.0.0，新版本 v1.1.0。')
        update.get_by_role('button', name='查看发布页').click()
        expect(update).to_be_hidden()
        self.assertEqual(page.evaluate('mock.calls'), [['open_release', 'v1.1.0']])
        self.assertEqual(self.errors, [])

    def test_login_diagnostic_shows_step_version_and_rejection(self):
        self.enter("#to-qq")
        page = self.page
        page.evaluate("""mock.sessions.wechat = {
            state: 'failed', code: 'login_failed', service: 'account_authentication',
            serviceCode: -1, privateData: 'DO_NOT_DISPLAY'
        }""")
        page.locator("#export").click()
        status = page.locator("#login-status")
        expect(status).to_contain_text("账号认证")
        expect(status).to_contain_text("A06")
        expect(status).not_to_contain_text("-1")
        expect(status).to_contain_text(f"v{__version__}")
        expect(status).not_to_contain_text("DO_NOT_DISPLAY")
        expect(page.locator("#qr")).to_be_hidden()
        page.evaluate("mock.sessions.wechat = {state:'error', code:'native_store_busy', step:'store'}")
        page.locator("#retry").click()
        expect(status).to_contain_text("占用")
        expect(status).to_contain_text("W04")
        expect(status).not_to_contain_text("native_store_busy")
        separate = page.locator("#separate-store")
        expect(separate).to_be_hidden()
        page.evaluate("""mock.sessions.wechat = {
            state:'error', code:'native_store_acl', step:'store', canSeparate:true
        }""")
        page.locator("#retry").click()
        expect(separate).to_be_visible()
        page.evaluate("""window.pywebview.api.login = async (...args) => {
            mock.calls.push(args);
            return {state:'error', code:'native_store_error:os_5', step:'separate'};
        }""")
        separate.click()
        expect(status).to_contain_text("N02P")
        expect(status).to_contain_text("没有读写权限")
        expect(separate).to_be_hidden()
        self.assertEqual(page.evaluate("mock.calls.at(-1)"), [True, None, False, True])
        self.assertEqual(self.errors, [])

    def test_wechat_queries_report_distinct_500_codes_and_retry_can_recover(self):
        self.enter("#wechat")
        page = self.page
        page.evaluate("""() => {
            mock.sessions.wechat = {state: 'idle'};
            pywebview.api.login = async () => mock.loginResult;
            mock.loginResult = {state: 'error', step: 'session', code: 'http_500:account:operation_failed'};
        }""")
        expect(page.locator("#target-session")).to_have_attribute("data-state", "idle")
        page.locator("#target-connect").click()
        status = page.locator("#login-status")
        expect(status).to_contain_text("R03-H500-A")
        expect(page.locator("#qq-login-hint")).to_be_hidden()
        page.evaluate("mock.loginResult.code = 'http_500:login-attempts:operation_failed'")
        page.locator("#retry").click()
        expect(status).to_contain_text("R03-H500-L")
        page.evaluate("mock.loginResult = mock.sessions.wechat = {state: 'succeeded', account: 'wechat-target'}")
        page.locator("#retry").click()
        expect(page.locator("#workspace")).to_be_visible()
        expect(page.locator("#target-session")).to_contain_text("wechat-target")

    def test_qq_interrupted_login_reports_immediately_and_retries(self):
        self.enter("#wechat")
        page = self.page
        page.evaluate("""() => {
            mock.startCount = 0;
            pywebview.api.login_qq = async start => {
                if (!start) return {state: 'idle'};
                return {state: 'awaiting_scan', qr: String(++mock.startCount), image: 'data:image/png;base64,AA'};
            };
        }""")
        page.locator("#export").click()
        expect(page.locator(".qr-frame")).to_be_visible()
        hint = page.locator("#qq-login-hint")
        expect(hint).to_be_visible()
        expect(page.locator("#login-status")).to_contain_text("Q03-WORKER", timeout=3500)
        expect(page.locator(".qr-frame")).to_be_hidden()
        expect(hint).to_be_hidden()
        page.locator("#retry").click()
        expect(page.locator(".qr-frame")).to_be_visible()
        self.assertEqual(page.evaluate("mock.startCount"), 2)
        self.assertEqual(page.evaluate("mock.calls"), [])
        self.assertEqual(self.errors, [])

    def test_qq_same_account_hint_is_visible_before_scanning_and_can_be_dismissed(self):
        self.enter("#wechat")
        page = self.page
        page.evaluate("""() => {
            const qr = {state: 'awaiting_scan', qr: 'fixture', image: 'data:image/png;base64,AA'};
            pywebview.api.login_qq = async start => start ? qr : mock.loginResult;
            mock.loginResult = qr;
        }""")
        hint = page.locator('#qq-login-hint')
        status = page.locator('#login-status')
        page.locator('#export').click()
        expect(page.locator('.qr-frame')).to_be_visible()
        expect(hint).to_be_visible()
        expect(hint).to_contain_text('选择「退出」')
        page.evaluate("mock.loginResult = {state: 'error', code: 'qq_scan_timeout', scanned: false}")
        expect(status).to_contain_text('Q07-SCAN')
        expect(hint).to_be_visible()
        expect(page.locator('.qr-frame')).to_be_hidden()

        page.locator('#retry').click()
        expect(page.locator('.qr-frame')).to_be_visible()
        page.evaluate("mock.loginResult = {state: 'awaiting_approval', qr: 'fixture'}")
        expect(status).to_have_text('请在手机上确认登录')
        expect(hint).to_be_hidden()
        page.evaluate("mock.loginResult = {state: 'error', code: 'qq_login_failed', scanned: true}")
        expect(status).to_contain_text('Q07-FAIL')
        expect(hint).to_be_visible()
        expect(page.locator('#retry')).to_be_visible()
        page.locator('#retry').click()
        expect(hint).to_be_visible()
        page.get_by_role('button', name='关闭 QQ 扫码提示').click()
        expect(hint).to_be_hidden()
        page.evaluate("mock.loginResult = {state: 'error', code: 'qq_scan_timeout', scanned: false}")
        expect(status).to_contain_text('Q07-SCAN')
        expect(hint).to_be_hidden()
        page.locator('#retry').click()
        expect(page.locator('.qr-frame')).to_be_visible()
        expect(hint).to_be_hidden()

    def test_qq_automatically_reports_missing_scan_response_and_recovers(self):
        self.enter('#wechat')
        page = self.page
        page.evaluate("""() => {
            mock.now = Date.now();
            Date.now = () => mock.now;
            mock.loginResult = {state: 'preparing'};
            mock.polls = 0;
            pywebview.api.login_qq = async () => {
                document.body.dataset.loginPoll = String(++mock.polls);
                return mock.loginResult;
            };
        }""")
        page.locator('#export').click()
        status = page.locator('#login-status')
        hint = page.locator('#qq-login-hint')
        expect(status).to_contain_text('正在准备 QQ')
        expect(hint).to_be_hidden()
        page.evaluate("mock.now += 20000; mock.loginResult = {state: 'awaiting_scan', qr: 'first', image: 'data:image/png;base64,AA'}")
        expect(page.locator('.qr-frame')).to_be_visible()
        expect(status).to_have_text('请使用手机QQ扫码')
        expect(hint).to_be_visible()

        next_poll = page.evaluate('() => { mock.now += 9900; return String(mock.polls + 1); }')
        expect(page.locator('body')).to_have_attribute('data-login-poll', next_poll)
        expect(status).to_have_text('请使用手机QQ扫码')
        page.evaluate('mock.now += 100')
        expect(status).to_contain_text('Q07-NO-SCAN')
        expect(hint).to_be_visible()
        expect(page.locator('.qr-frame')).to_be_visible()
        expect(page.get_by_role('button', name='刷新二维码')).to_be_visible()

        page.locator('#retry').click()
        expect(status).to_have_text('请使用手机QQ扫码')
        expect(hint).to_be_visible()
        page.evaluate('mock.now += 10000')
        expect(status).to_contain_text('Q07-NO-SCAN')
        page.evaluate("mock.loginResult = {state: 'awaiting_approval', qr: 'first'}")
        expect(status).to_have_text('请在手机上确认登录')
        expect(hint).to_be_hidden()
        self.assertEqual(self.errors, [])

    def test_qq_reports_post_scan_stages_and_offers_retry_on_timeout(self):
        self.enter('#wechat')
        page = self.page
        page.evaluate("""() => {
            mock.loginResult = {state: 'authenticating', step: 'activate'};
            pywebview.api.login_qq = async () => mock.loginResult;
        }""")
        page.locator('#export').click()
        status = page.locator('#login-status')
        expect(status).to_have_text('手机已确认，正在启动 QQ 会话…')
        page.evaluate("mock.loginResult.step = 'ready'")
        expect(status).to_have_text('QQ 会话已启动，正在准备收藏服务…')
        page.evaluate("mock.loginResult = {state: 'error', code: 'qq_service_ready_timeout', step: 'ready'}")
        expect(status).to_contain_text('Q07-READY-TIMEOUT')
        expect(page.get_by_role('button', name='重试', exact=True)).to_be_visible()

    def test_qq_refresh_hides_old_code_until_new_code_arrives(self):
        self.enter("#to-qq")
        page = self.page
        page.evaluate("""() => {
            mock.sessions.qq = {
                state: 'awaiting_scan', qr: 'first', image: 'data:image/png;base64,AA'
            };
            let starts = 0;
            pywebview.api.login_qq = async start => {
                if (start && ++starts === 2) {
                    await new Promise(resolve => { mock.finishRefresh = resolve; });
                }
                return mock.sessions.qq;
            };
        }""")
        page.locator('#target-connect').click()
        expect(page.locator(".qr-frame")).to_be_visible()
        expect(page.locator("#qq-login-hint")).to_be_visible()
        page.get_by_role("button", name="刷新二维码").click(timeout=3000)
        expect(page.locator(".qr-frame")).to_be_hidden()
        expect(page.locator("#qr")).not_to_have_attribute("src", "data:image/png;base64,AA")
        page.evaluate("""() => {
            mock.sessions.qq = {
                state: 'awaiting_scan', qr: 'second', image: 'data:image/png;base64,AQ'
            };
            mock.finishRefresh();
        }""")
        expect(page.locator(".qr-frame")).to_be_visible()
        expect(page.locator("#qr")).to_have_attribute("src", "data:image/png;base64,AQ")
        self.assertEqual(self.errors, [])

    def test_partial_import_removes_confirmed_items_from_pending_selection(self):
        self.enter("#to-qq")
        page = self.page
        page.get_by_role("button", name="全部表情", exact=True).click()
        page.evaluate("""() => {
            pywebview.api.register = async (ids, platform) => {
                mock.calls.push(['register', ids, platform]);
                mock.task = {
                    running: false, total: ids.length, done: 1, confirmed_ids: [ids[0]],
                    result: {ok: false, status: 'error', error: 'qq_staging_cleanup_failed'},
                };
                return { ok: true };
            };
        }""")
        page.get_by_role("button", name="待导入", exact=True).click()
        for name in ("表情 01.png", "表情 02.png"):
            page.get_by_role("button", name=name, exact=True).click()
        page.evaluate("mock.sessions.qq = { state: 'succeeded', account: '67890' }")
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#register").click()
        expect(page.locator("#message")).to_contain_text("已确认 1 / 2 张")
        expect(page.get_by_role("button", name="表情 01.png", exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name="表情 02.png", pressed=True)).to_be_visible()
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#register").click()
        expect(page.locator("#message")).to_contain_text("已确认 1 / 1 张")
        self.assertEqual(page.evaluate("mock.calls"), [
            ["register", [0, 1], "qq"], ["register", [1], "qq"],
        ])

    def test_browse_and_import_with_feedback(self):
        self.enter("#wechat")
        page = self.page
        page.get_by_role("button", name="全部表情", exact=True).click()
        expect(page.locator(".card")).to_have_count(54)
        expect(page.locator(".preview img").first).to_be_visible()
        page.locator("#next").click()
        expect(page.locator(".card")).to_have_count(4)
        page.get_by_role("button", name="日常收藏", exact=True).click()
        expect(page.locator(".card")).to_have_count(12)
        expect(page.get_by_role("navigation", name="图片分页")).to_be_hidden()
        page.get_by_role("button", name="已导入", exact=True).click()
        expect(page.locator(".card")).to_have_count(2)
        expect(page.locator("#select-folder")).to_be_disabled()
        page.get_by_role("button", name="待导入", exact=True).click()
        page.get_by_role("button", name="表情 01.png", exact=True).click()
        expect(page.get_by_role("button", name="表情 01.png", pressed=True)).to_be_visible()
        page.get_by_role("button", name="清空选择").click()
        page.locator("#select-folder").click()
        expect(page.locator("#selection")).to_have_text("已选 10 张")
        page.evaluate("mock.sessions.wechat = { state: 'succeeded', account: 'wxid_test' }")
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#register").click()
        expect(page.locator("#message")).to_contain_text("媒体任务队列已满")
        expect(page.locator("#message")).to_contain_text("M01")
        expect(page.locator("#message")).not_to_contain_text("http_503")
        expect(page.locator("#selection")).to_have_text("已选 9 张")
        page.locator("#errors summary").click()
        expect(page.locator("#error-list")).to_contain_text("表情 02.png")
        self.assertEqual(page.evaluate("mock.calls[0]"), ["register", [0, 1, 3, 4, 6, 7, 8, 9, 10, 11], "wechat"])
        self.assertEqual(self.errors, [])

    def test_xhs_setup_waits_for_detection_and_switches_to_manual_connection(self):
        page = self.page
        page.evaluate("""() => {
            const devices = [{serial: 'mumu', state: 'device'}, {serial: 'second', state: 'device'}];
            const selected = {serial: 'mumu', version: '9.31.2', foreground_package: 'com.xingin.xhs'};
            mock.xhsStatus = {ok: true, devices: devices.slice(0, 1), selected};
            mock.xhsCalls = [];
            const api = pywebview.api;
            api.xhs_device_status = async () => {
                mock.xhsCalls.push('detect');
                return mock.xhsStatus;
            };
            api.xhs_discover_devices = async (adb, endpoint) => {
                mock.xhsCalls.push(['discover', adb, endpoint]);
                return {ok: true, devices, selected: null};
            };
            api.xhs_select_device = async (serial, adb, endpoint) => {
                mock.xhsCalls.push(['connect', serial, adb, endpoint]);
                return {ok: true, devices, selected: {...selected, serial}};
            };
        }""")
        setup = page.locator("#xhs-device-dialog")
        manual = page.locator("#xhs-manual-dialog")
        page.get_by_role("button", name="QQ 到 小红书", exact=True).click()
        expect(setup).to_be_visible()
        expect(setup).to_contain_text("下载安装并启动 MuMu")
        expect(page.locator("#xhs-open-manual")).to_be_hidden()
        expect(page.locator("#xhs-target-settings")).to_be_visible()
        self.assertEqual(page.evaluate("mock.xhsCalls"), [])
        page.locator("#xhs-discover").click()
        expect(setup).to_be_hidden()
        expect(page.locator("#xhs-target-settings")).to_have_text("小红书 · 9.31.2")
        page.get_by_role("button", name="日常收藏", exact=True).click()
        page.locator("#select-folder").click()
        expect(page.locator("#register")).to_be_enabled()
        page.evaluate("mock.xhsStatus = {ok: false, error: 'xhs_device_offline'}")
        page.locator("#xhs-target-settings").click()
        expect(setup).to_be_visible()
        self.assertEqual(page.evaluate("mock.xhsCalls"), ["detect"])
        page.locator("#xhs-discover").click()
        expect(page.locator("#xhs-device-status")).to_contain_text("设备离线")
        expect(page.locator("#xhs-discover")).to_have_text("重新检测")
        expect(page.locator("#register")).to_be_disabled()
        page.locator("#xhs-open-manual").click()
        expect(setup).to_be_hidden()
        expect(manual).to_be_visible()
        expect(page.locator("#xhs-select-device")).to_be_disabled()
        expect(page.locator("#xhs-find-devices")).to_be_disabled()
        adb = r"C:\MuMu\shell\adb.exe"
        page.locator("#xhs-adb-path").fill(adb)
        page.locator("#xhs-endpoint").fill("127.0.0.1:16384")
        page.locator("#xhs-find-devices").click()
        expect(page.locator("#xhs-manual-status")).to_contain_text("请选择要连接的设备")
        page.locator("#xhs-device").select_option("second")
        page.locator("#xhs-select-device").click()
        expect(manual).to_be_hidden()
        expect(page.locator("#register")).to_be_enabled()
        self.assertEqual(page.evaluate("mock.xhsCalls.slice(2)"), [
            ["discover", adb, "127.0.0.1:16384"], ["connect", "second", adb, "127.0.0.1:16384"],
        ])
        self.assertEqual(self.errors, [])

    def test_direction_source_controls_and_window_layout(self):
        page = self.page
        expect(page.get_by_role("banner")).to_have_count(0)
        welcome = page.locator("#welcome")
        expect(welcome.get_by_role("button")).to_have_count(16)
        expect(welcome.get_by_role("heading", name="选择迁移方向")).to_be_visible()
        expect(welcome.locator(".route-node small")).to_have_text([
            "抖音", "小红书", "QQ账号互传", "微信账号互传", "Telegram账号互传",
        ])
        expect(welcome.locator(".route-stroke:not(.unavailable)")).to_have_count(13)
        expect(welcome.locator(".route-arrow")).to_have_count(13)
        expect(welcome.locator(".route-muted-arrow")).to_have_count(7)
        unavailable = welcome.locator(".route-stroke.unavailable")
        self.assertEqual(set(unavailable.evaluate_all("lines => lines.map(line => line.dataset.direction)")), {
            "qq/douyin", "wechat/douyin", "telegram/douyin", "xiaohongshu/douyin",
            "xiaohongshu/qq", "xiaohongshu/wechat", "xiaohongshu/telegram",
        })
        expect(welcome.locator(".legend-unavailable")).to_have_text("暂不支持")
        expect(unavailable.first).to_have_css("pointer-events", "none")
        for platform in ("QQ", "微信", "Telegram"):
            expect(welcome.get_by_role("button", name=f"{platform}账号互传")).to_be_visible()
        for platform in ("QQ", "微信", "Telegram", "小红书"):
            expect(welcome.get_by_role("button", name=f"抖音 到 {platform}", exact=True)).to_be_visible()
        expect(welcome.locator('[data-route$="-to-douyin"]')).to_have_count(0)
        expect(welcome.locator('[data-route^="xiaohongshu-to-"]')).to_have_count(0)
        for selector in ('#douyin-import-dialog', '#xhs-export-dialog', '#source-xhs-fields'):
            expect(page.locator(selector)).to_have_count(0)
        for size in ({"width": 800, "height": 540}, {"width": 390, "height": 844}):
            page.set_viewport_size(size)
            expect(welcome.locator(".route-map")).to_be_in_viewport(ratio=.9)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
            self.assertTrue(welcome.locator(".route-arrow").evaluate_all("""arrows => arrows.every(arrow => {
                const {x, y, width, height} = arrow.getBoundingClientRect();
                const point = [x + width / 2, y + height / 2];
                const map = arrow.closest('.route-map').getBoundingClientRect();
                if (point[0] <= map.left || point[0] >= map.right) return true;
                return arrow.contains(document.elementFromPoint(...point));
            })"""))
        page.set_viewport_size({"width": 1100, "height": 740})
        graph = welcome.locator(".route-diagram").bounding_box()
        self.assertGreater(graph["height"] / graph["width"], .55)
        qq_to_wechat = welcome.get_by_role("button", name="QQ 到 微信", exact=True)
        qq_to_wechat.hover()
        expect(welcome.locator("#route-preview")).to_have_text("QQ → 微信")
        qq_to_wechat.click()
        expect(page.locator("#workspace")).to_be_visible()
        expect(page.get_by_role("banner")).to_have_count(0)
        expect(page.locator("#workspace")).to_have_css("background-image", "none")
        expect(page.locator("#folders [aria-current=true]")).to_have_count(0)
        expect(page.locator("#folder-title")).to_have_text("选择文件夹")
        expect(page.locator("#register-all")).to_be_disabled()
        expect(page.locator("#folders button")).to_have_text(
            ["全部表情", "导出", "QQ", "123456789", "987654321", "微信", "日常收藏"]
        )
        page.locator("#add").click()
        expect(page.locator("#folder-title")).to_have_text("日常收藏")
        page.evaluate("mock.sessions.qq = { state: 'succeeded', account: '123456789' }")
        expect(page.locator('#export')).to_have_class('source-ready')
        page.locator("#export").click()
        expect(page.locator("#message")).to_contain_text("6 张")
        expect(page.locator("#folder-title")).to_have_text("123456789")
        expect(page.locator(".card")).to_have_count(6)
        page.get_by_role("button", name="导出", exact=True).click()
        expect(page.locator("#folder-title")).to_have_text("导出")
        expect(page.locator(".card")).to_have_count(12)
        account = page.get_by_role("button", name="987654321", exact=True)
        expect(account).to_have_attribute("data-depth", "2")
        account.click()
        expect(page.locator(".card")).to_have_count(6)
        self.assertEqual(page.evaluate("mock.calls"), [["choose_folder"], ["export_qq"]])

        for size in ({"width": 800, "height": 540}, {"width": 390, "height": 844}):
            page.set_viewport_size(size)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
            expect(page.locator("#register")).to_be_in_viewport()
            self.assertGreater(page.locator("#grid-wrap").bounding_box()["height"], 160)

        direction = page.locator("#direction-toggle")
        expect(direction).to_have_text("QQ → WX")
        direction.get_by_text("QQ", exact=True).click()
        expect(page.locator("#welcome")).to_be_hidden()
        expect(page.locator("select:visible")).to_have_count(0)
        expect(page.locator("#manage-favorites")).to_have_text("管理 QQ 收藏")
        expect(direction).to_have_text("WX → QQ")
        expect(direction).to_be_focused()
        expect(page.locator("#folders [aria-current=true]")).to_have_count(0)
        expect(page.locator(".card")).to_have_count(0)
        page.evaluate("mock.sessions.wechat = { state: 'succeeded', account: 'wxid_example' }")
        expect(page.locator('#export')).to_have_class('source-ready')
        page.locator("#export").click()
        expect(page.locator("#folder-title")).to_have_text("选择文件夹")
        expect(page.locator("#message")).to_contain_text("已导出 0 / 0 张")
        page.get_by_role("button", name="全部表情", exact=True).click()
        expect(page.locator(".card.imported")).to_have_count(0)
        direction.get_by_text("WX", exact=True).click()
        expect(direction).to_have_text("QQ → WX")
        expect(page.locator("#folders [aria-current=true]")).to_have_count(0)
        expect(page.locator(".card")).to_have_count(0)
        page.get_by_role("button", name="全部表情", exact=True).click()
        expect(page.locator(".card.imported")).to_have_count(2)
        expect(page.locator("#manage-favorites")).to_have_text("管理微信收藏")
        page.locator("#export").click()
        expect(page.locator("#folder-title")).to_have_text("123456789")
        expect(page.locator("#message")).to_contain_text("导出 6 张")
        self.assertEqual(page.evaluate("mock.calls"), [
            ["choose_folder"], ["export_qq"], ["export_wechat"], ["export_qq"],
        ])

        page.locator("#home").click()
        expect(page.locator("#wechat")).to_be_focused()
        self.enter("#to-qq")
        expect(page.locator("select:visible")).to_have_count(0)
        page.evaluate("""async () => {
            mock.sessions.qq = {
                state: 'awaiting_scan', qr: 'test-qr', image: await pywebview.api.thumbnail(0)
            };
        }""")
        expect(page.locator('#target-session')).to_have_text('待扫码')
        page.locator('#target-connect').click()
        expect(page.get_by_role("img", name="QQ登录二维码")).to_be_visible()
        page.evaluate("mock.sessions.qq = { state: 'expired' }")
        expect(page.locator("#retry")).to_have_text("重试")
        expect(page.locator(".qr-frame")).to_be_hidden()
        page.locator("#back").click()
        expect(page.locator('#target-connect')).to_be_focused()
        self.assertEqual(self.errors, [])

    def test_cross_platform_transfer_exports_only_after_click_and_resumes_import(self):
        page = self.page
        for route, source, destination, batch in (
            ("#wechat", "qq", "wechat", False), ("#to-qq", "wechat", "qq", True),
        ):
            with self.subTest(route=route):
                page.reload()
                page.evaluate("""source => {
                    const bridge = pywebview.api;
                    mock.calls = [];
                    mock.sessions = {qq: {state: 'idle'}, wechat: {state: 'idle'}};
                    let exported = false;
                    let imported = false;
                    mock.confirmations = [];
                    window.confirm = text => { mock.confirmations.push(text); return true; };
                    const connect = (platform, start) => {
                        if (start) mock.calls.push(['login', platform]);
                        if (mock.sessions[platform].state === 'idle') {
                            mock.sessions[platform] = {state: 'awaiting_scan'};
                        }
                        return mock.sessions[platform];
                    };
                    bridge.login = async start => connect('wechat', start);
                    bridge.login_qq = async start => connect('qq', start);
                    bridge.library = async () => ({
                        folders: exported ? [{path: 'exported', name: '刚导出的表情'}, {path: 'other', name: '其他素材'}] : [],
                        items: exported ? [
                            ...[1, 2, 3].map(id => ({
                                id, name: (id === 3 ? '仅预览' : '表情 ' + id) + '.png', folders: ['exported'],
                                imported: imported && id === 1, archive_only: id === 3,
                            })),
                            {id: 4, name: '其他素材.png', folders: ['other']},
                        ] : [],
                    });
                    bridge['export_' + source] = async () => {
                        mock.calls.push(['export', source]);
                        exported = true;
                        mock.task = {running: false, result: {
                            folder: 'exported', copied: 2, reused: 0, failed: [], exported: 2, total: 2, skipped: [],
                        }};
                        return {ok: true};
                    };
                    bridge.register = async (...args) => {
                        mock.calls.push(['register', ...args]);
                        imported = true;
                        mock.task = {running: false, confirmed_ids: [1], result: {
                            ok: false, status: 'paused', total: 2, done: 1, results: [],
                        }};
                        return {ok: true};
                    };
                }""", source)
                self.enter(route)
                expect(page.locator("#export")).to_be_enabled()
                page.locator("#export").evaluate("button => { button.click(); button.click(); }")
                expect(page.locator("#sign-in")).to_be_visible()
                page.evaluate("platform => mock.sessions[platform] = {state: 'succeeded', account: 'source1234'}", source)
                expect(page.locator('#export')).to_contain_text('source1234')
                self.assertEqual(page.evaluate('mock.calls'), [['login', source]])
                page.locator('#export').click()
                expect(page.locator("#folder-title")).to_have_text("刚导出的表情")
                page.get_by_role("button", name="表情 1.png").click()
                page.get_by_role("button", name="表情 2.png").click()
                button = page.locator("#register-all" if batch else "#register")
                button.click()
                expect(page.locator("#sign-in")).to_be_visible()
                page.locator("#back").click()
                expect(page.locator("#selection")).to_have_text("已选 2 张")
                self.assertEqual(page.evaluate("mock.confirmations"), [])
                button.click()
                expect(page.locator("#sign-in")).to_be_visible()
                page.evaluate("platform => mock.sessions[platform] = {state: 'succeeded', account: 'private5678'}", destination)
                expect(page.locator("#message")).to_contain_text("已确认 1 / 2 张")
                expect(page.locator("#selection")).to_have_text("已选 1 张")
                confirmations = page.evaluate("mock.confirmations")
                self.assertEqual(len(confirmations), 1)
                self.assertIn("5678", confirmations[0])
                self.assertNotIn("private5678", confirmations[0])
                self.assertEqual(page.evaluate("mock.calls"), [
                    ["login", source], ["export", source], ["login", destination], ["login", destination],
                    ["register", [1, 2], destination, None, "private5678"],
                ])
        self.assertEqual(self.errors, [])

    def test_cross_platform_transfer_stops_if_refresh_fails_or_destination_changes(self):
        page = self.page
        page.evaluate("""() => {
            const bridge = pywebview.api;
            mock.sessions.wechat = {state: 'succeeded', account: 'account1234'};
            const library = bridge.library;
            bridge.library = async platform => {
                if (mock.failRefresh) throw new Error('work_dir_error');
                const items = await library(platform);
                if (mock.switchAccount) {
                    mock.switchAccount = false;
                    mock.sessions.wechat = {state: 'succeeded', account: 'other5678'};
                    await new Promise(resolve => mock.finishRefresh = resolve);
                }
                return items;
            };
            window.confirm = () => { mock.calls.push(['confirm']); return true; };
        }""")
        self.enter("#wechat")
        expect(page.locator("#target-session")).to_have_attribute("data-state", "succeeded")
        page.get_by_role("button", name="全部表情", exact=True).click()
        page.get_by_role("button", name="表情 01.png").click()
        page.evaluate("mock.failRefresh = true")
        page.locator("#register").click()
        expect(page.locator("#message")).to_contain_text("读取表情库")
        self.assertEqual(page.evaluate("mock.calls"), [])

        page.evaluate("mock.failRefresh = false; mock.switchAccount = true")
        page.locator("#register").click()
        expect(page.locator("#target-session")).to_contain_text("other5678")
        page.evaluate("mock.finishRefresh()")
        expect(page.locator("#message")).to_contain_text("目标账号已变化")
        self.assertEqual(page.evaluate("mock.calls"), [])

    def test_batch_edit_with_ctrl_shift_and_context_menu_keeps_previews(self):
        self.enter("#to-qq")
        page = self.page
        page.evaluate("""() => {
            mock.sessions.qq = { state: 'succeeded', account: '123' };
            mock.favoriteIds = [0, 1, 2, 3, 4, 5];
        }""")
        page.locator("#manage-favorites").click()
        expect(page.locator(".favorite-image img")).to_have_count(6)
        tiles = page.locator(".favorite-tile")
        tiles.last.click()
        page.locator("#favorites-delete").click()
        expect(page.locator("#favorites-apply")).to_be_enabled()
        page.locator("#favorites-reset").click()
        expect(tiles).to_have_count(6)
        tiles.nth(5).drag_to(tiles.nth(0))
        tiles.nth(2).click()
        tiles.nth(4).click(modifiers=["Control"])
        expect(page.locator('.favorite-tile[aria-pressed="true"]')).to_have_count(2)
        tiles.nth(2).click(modifiers=["Shift"])
        expect(page.locator('.favorite-tile[aria-pressed="true"]')).to_have_count(3)
        tiles.nth(3).click(button="right")
        expect(page.locator("#favorites-context-delete")).to_be_enabled()
        page.locator("#favorites-context-delete").click()
        expect(tiles).to_have_count(3)
        expect(page.locator("#favorites-count")).to_contain_text("待删除 3 张")
        self.assertEqual(page.evaluate("mock.calls"), [])
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#favorites-apply").click()
        expect(page.locator("#message")).to_have_text("收藏修改已应用。")
        expect(page.locator(".favorite-image img")).to_have_count(3)
        self.assertEqual(page.evaluate("mock.previews.length"), 6)
        self.assertEqual(page.evaluate("mock.calls"), [["favorites", "qq", ["5", "0", "4"]]])
        self.assertEqual(self.errors, [])

    def test_switch_accounts_and_manage_destination_only(self):
        self.enter("#wechat")
        page = self.page
        page.evaluate("""() => {
          mock.sessions.qq = { state: 'succeeded', account: '123456789' };
          mock.sessions.wechat = { state: 'succeeded', account: 'wechat-one' };
        }""")
        expect(page.locator('#export')).to_have_text('导出 QQ 收藏 · 123456789')
        page.locator('#change-source-account').click()
        expect(page.locator('#sign-in')).to_be_visible()
        page.evaluate("mock.sessions.qq = { state: 'succeeded', account: '987654321' }")
        expect(page.locator('#export')).to_have_text('导出 QQ 收藏 · 987654321')
        page.locator('#target-connect').click()
        page.locator('#logout').click()
        expect(page.locator('#target-session')).to_have_text('未连接')
        page.evaluate("mock.sessions.wechat = { state: 'succeeded', account: 'wechat-two' }")
        page.locator("#manage-favorites").click()
        expect(page.locator("#favorites-grid img")).to_have_count(3)
        tiles = page.locator(".favorite-tile")
        tiles.nth(2).drag_to(tiles.nth(0))
        page.locator("#favorites-apply").click()
        expect(page.locator("#message")).to_have_text("收藏修改已应用。")
        self.assertEqual(page.evaluate("mock.calls.at(-1)"), ["favorites", "wechat", ["2", "0", "1"]])
        page.locator("#direction-toggle").click()
        page.locator("#manage-favorites").click()
        expect(page.locator("#folder-title")).to_have_text("QQ收藏管理")
        self.assertEqual(self.errors, [])

    def test_same_platform_routes_keep_source_selection_after_target_login(self):
        page = self.page
        for platform, account_from, account_to, short in (
            ("qq", "12345", "67890", "QQ"),
            ("wechat", "wxid_source", "wxid_target", "WX"),
        ):
            with self.subTest(platform=platform):
                page.reload()
                page.evaluate("""([platform, source]) => {
                    const bridge = pywebview.api;
                    const path = 'exports/source';
                    const another = 'exports/another';
                    let exported = false;
                    let confirmed = [];
                    mock.calls = [];
                    mock.sessions[platform] = { state: 'idle' };
                    bridge[platform === 'qq' ? 'login_qq' : 'login'] = async start => {
                        if (start && mock.sessions[platform].state === 'idle') {
                            mock.calls.push(['login', platform]);
                            mock.sessions[platform] = {state: 'awaiting_scan'};
                        }
                        return mock.sessions[platform];
                    };
                    bridge.library = async () => ({
                        folders: [
                            ...(exported ? [{ path, name: source, account: source, platform }] : []),
                            ...(mock.showAnother ? [{ path: another, name: '另一个来源', account: 'another', platform }] : []),
                            { path: 'daily', name: '本地文件夹' },
                        ],
                        items: [
                            ...(exported ? [1, 2].map(id => ({
                                id, name: `来源表情 ${id}.png`, folders: [path],
                                imported: mock.sessions[platform].account === source || confirmed.includes(id),
                            })) : []),
                            ...(mock.showAnother ? [{ id: 3, name: '其他账号表情.png', folders: [another] }] : []),
                            { id: 4, name: '本地表情.png', folders: ['daily'] },
                        ],
                    });
                    bridge['export_' + platform] = async () => {
                        mock.calls.push(['export', platform]);
                        exported = true;
                        mock.task = { running: false, result: {
                            account: source, folder: path, copied: 2, reused: 0, failed: [],
                            exported: 2, total: 2, skipped: [],
                        } };
                        return { ok: true };
                    };
                    bridge.register = async (...args) => {
                        mock.calls.push(['register', ...args]);
                        const [ids] = args;
                        confirmed = ids;
                        mock.task = { running: false, confirmed_ids: ids, result: {
                            ok: true, status: 'done', total: ids.length, done: ids.length, results: [],
                        } };
                        return { ok: true };
                    };
                }""", [platform, account_from])
                page.locator(f"#{platform}-node").click()
                expect(page.locator("#workspace")).to_be_visible()
                expect(page.locator("#direction-toggle")).to_have_text(f"{short} → {short}")
                expect(page.locator("#manage-favorites")).to_be_hidden()
                expect(page.locator("#add")).to_be_hidden()
                expect(page.locator("#register")).to_be_disabled()
                expect(page.locator('#target-connect')).to_be_disabled()
                page.locator("#export").click()
                expect(page.locator("#login-title")).to_contain_text("来源账号")
                page.evaluate("([platform, account]) => mock.sessions[platform] = {state: 'succeeded', account}", [platform, account_from])
                expect(page.locator('#export')).to_contain_text(account_from)
                self.assertEqual(page.evaluate('mock.calls'), [['login', platform]])
                expect(page.locator('#target-connect')).to_be_disabled()
                page.locator('#export').click()
                expect(page.locator('#target-session')).to_have_text('切换到接收账号')
                expect(page.locator("#grid .card")).to_have_count(2)
                expect(page.locator("#folders button")).to_have_text([account_from])
                page.evaluate("mock.showAnother = true")
                page.locator('#reload').click()
                expect(page.locator("#folders button")).to_have_text([account_from, '另一个来源'])
                page.get_by_role('button', name='另一个来源', exact=True).click()
                page.get_by_role('button', name='其他账号表情.png').click()
                expect(page.locator('#register')).to_be_disabled()
                page.get_by_role('button', name=account_from, exact=True).click()
                page.get_by_role("button", name="来源表情 1.png").click()
                expect(page.locator("#register")).to_be_disabled()
                expect(page.locator("#register-all")).to_be_disabled()

                page.locator('#target-connect').click()
                expect(page.locator("#login-title")).to_contain_text("接收账号")
                page.evaluate("([platform, account]) => mock.sessions[platform] = {state: 'succeeded', account}", [platform, account_from])
                expect(page.locator('#message')).to_contain_text('与来源不同')
                expect(page.locator('#register')).to_be_disabled()
                expect(page.locator('#target-session')).to_have_text('切换到接收账号')
                page.locator('#target-connect').click()
                expect(page.locator("#sign-in")).to_be_visible()
                page.evaluate("""([platform, account]) => {
                    mock.sessions[platform] = { state: 'succeeded', account };
                }""", [platform, account_to])
                expect(page.locator('#target-session')).to_contain_text(account_to)
                expect(page.locator("#selection")).to_have_text("已选 1 张")
                expect(page.locator('#export')).to_have_text('切换来源账号')
                if platform == "qq":
                    page.once("dialog", lambda dialog: dialog.accept())
                    page.locator("#register").click()
                    expected_ids = [1]
                else:
                    page.once("dialog", lambda dialog: dialog.accept())
                    page.locator("#register-all").click()
                    expected_ids = [1, 2]
                count = len(expected_ids)
                expect(page.locator("#message")).to_contain_text(f"已确认 {count} / {count} 张")
                self.assertEqual(page.evaluate("mock.calls"), [
                    ["login", platform], ["export", platform],
                    ["logout", platform], ["login", platform],
                    ["logout", platform], ["login", platform],
                    ["register", expected_ids, platform, account_from, account_to],
                ])
                page.evaluate("mock.showAnother = false")
                page.locator("#home").click()
                expect(page.locator(f"#{platform}-node")).to_be_focused()
                page.locator(f"#{platform}-node").click()
                expect(page.locator("#folder-title")).to_have_text(account_from)
                expect(page.locator("#grid .card")).to_have_count(2)
                expect(page.locator('#target-session')).to_contain_text(account_to)
                page.locator('#export').click()
                expect(page.locator('#login-title')).to_contain_text('来源账号')
                page.evaluate("([platform, account]) => mock.sessions[platform] = {state: 'succeeded', account}", [platform, account_from])
                expect(page.locator('#export')).to_contain_text(account_from)
                expect(page.locator("#folder-title")).to_have_text(account_from)
                self.assertEqual(page.evaluate("mock.calls.filter(call => call[0] === 'export').length"), 1)
                page.locator('#change-source-account').click()
                expect(page.locator('#login-title')).to_contain_text('来源账号')
                page.evaluate("([platform, account]) => mock.sessions[platform] = {state: 'succeeded', account}", [platform, account_from])
                expect(page.locator('#export')).to_contain_text(account_from)
                self.assertEqual(page.evaluate("mock.calls.filter(call => call[0] === 'export').length"), 1)
                page.locator('#export').click()
                expect(page.locator('#message')).to_contain_text('导出 2 张' if platform == 'qq' else '已导出 2 / 2 张')
                self.assertEqual(page.evaluate("mock.calls.filter(call => call[0] === 'export').length"), 2)
        self.assertEqual(self.errors, [])

    def test_wechat_and_douyin_exports_open_the_result_then_allow_folder_switching(self):
        page = self.page
        page.evaluate("""() => {
            const api = pywebview.api;
            const root = 'exports';
            const wechat = root + '/微信';
            const douyin = root + '/抖音';
            const local = {path: 'daily', name: '日常收藏', depth: 0, count: 1};
            const folders = [{path: root, name: '导出', depth: 0, count: 0}];
            const items = [{id: 0, name: 'local.png', folders: ['daily']}];
            api.library = async () => ({folders: [...folders, local], items});
            function exported(parent, account, label, id, result) {
                const path = parent + '/' + account;
                folders.push({path: parent, name: label, depth: 1, count: 1},
                             {path, name: account, depth: 2, count: 1});
                items.push({id, name: label + '.png', folders: [root, parent, path]});
                mock.task = {running: false, result: {...result, folder: path}};
                return {ok: true};
            }
            mock.sessions.wechat = {state: 'succeeded', account: 'wxid_test'};
            api.export_wechat = async () => exported(wechat, 'wxid_test', '微信', 1,
                {exported: 1, total: 1, skipped: []});
            api.open_douyin_login = async () => ({ok: true});
            api.douyin_login_status = async () => ({state: 'ready', account: '12345'});
            api.start_douyin_collection = async () => exported(douyin, '账号-12345', '抖音', 2,
                {ok: true, added: 1, reused: 0, failed: []});
        }""")
        self.enter('#to-qq')
        expect(page.locator('#export')).to_have_class('source-ready')
        page.locator('#export').click()
        expect(page.locator('#folder-title')).to_have_text('wxid_test')
        expect(page.locator('#grid .card')).to_have_count(1)
        page.locator('#home').click()
        self.enter('#douyin-to-wechat')
        page.locator('#export').click()
        expect(page.locator('#export')).to_have_class('source-ready')
        page.locator('#export').click()
        expect(page.locator('#folder-title')).to_have_text('账号-12345')
        expect(page.locator('#folders [aria-current=true]')).to_have_attribute('data-depth', '2')
        page.get_by_role('button', name='wxid_test', exact=True).click()
        expect(page.locator('#folder-title')).to_have_text('wxid_test')
        page.get_by_role('button', name='导出', exact=True).click()
        expect(page.locator('#grid .card')).to_have_count(2)
        page.get_by_role('button', name='全部表情', exact=True).click()
        expect(page.locator('#grid .card')).to_have_count(3)
        self.assertEqual(self.errors, [])

    def test_telegram_desktop_guide_is_visible_in_source_dialog(self):
        page = self.page
        page.set_viewport_size({"width": 800, "height": 540})
        self.enter("#telegram-to-wechat")
        source = page.get_by_role("dialog", name="读取 Telegram 贴纸")
        screenshot = source.get_by_role("img", name="Telegram Desktop 截图。", exact=False)
        expect(screenshot).to_be_in_viewport(ratio=1)
        screenshot.evaluate("image => image.decode()")
        expect(source).to_contain_text("随便打开一个聊天")
        expect(source).to_contain_text("等已添加的贴纸预览都显示出来")
        expect(page.locator("#read-source-pack")).to_be_in_viewport()
        self.assertEqual(page.evaluate("mock.calls"), [])
        self.assertEqual(self.errors, [])

    def test_telegram_pack_source_and_publish_link(self):
        page = self.page
        page.evaluate("""() => {
            const api = pywebview.api;
            const root = 'exports';
            const group = root + '/Telegram';
            const pack = group + '/ordered/sample_pack';
            api.choose_folder = async () => ({ok: true, path: 'local'});
            api.library = async () => ({
                folders: [
                    {path: root, name: '导出', depth: 0, count: 1},
                    {path: root + '/QQ', name: 'QQ', depth: 1, count: 1},
                    ...(mock.packLoaded ? [
                        {path: group, name: 'Telegram', depth: 1, count: 2},
                        {path: pack, name: 'sample_pack', depth: 2, count: 2, pack_total: 3, telegram_pack: true},
                    ] : []),
                    {path: 'local', name: '日常收藏', depth: 0, count: 1},
                ],
                items: [
                    {id: 'qq', name: 'qq.webp', folders: [root, root + '/QQ']},
                    ...(mock.packLoaded ? [
                        {id: 'sticker', name: 'sample.webp', folders: [root, group, pack]},
                        {id: 'animation', name: 'sample.tgs', folders: [root, group, pack], archive_only: true},
                        {id: 'preview', name: 'missing.webp', folders: [root, group, pack], archive_only: true, preview_only: true},
                    ] : []),
                    {id: 'local', name: 'local.webp', folders: ['local']},
                ],
            });
            api.import_external = async (...args) => {
                mock.calls.push(args);
                mock.packLoaded = true;
                mock.task = { running: false, result: {
                    ok: true, added: 2, reused: 0, failed: [], folder: group,
                    pack_count: 1, total: 3, missing: 1, unsupported: 0, invalid: 0, previews_only: 1
                } };
                return { ok: true };
            };
            api.save_telegram_pack = async folder => {
                mock.calls.push(['save', folder]);
                mock.task = { running: false, result: { ok: true, done: 1, path: 'sample_pack.zip' } };
                return { ok: true };
            };
            api.create_telegram_pack = async (...args) => {
                mock.calls.push(args);
                mock.task = { running: false, result: {
                    ok: true, done: 1, failed: [], duplicates: 0, url: 'https://t.me/addstickers/bridge_by_fixture_bot',
                } };
                return { ok: true };
            };
        }""")
        self.enter("#telegram-to-wechat")
        expect(page.locator("#source-dialog-title")).to_have_text("读取 Telegram 贴纸")
        expect(page.locator("#read-source-pack")).to_be_enabled()
        expect(page.locator("#read-source-cache")).to_have_count(0)
        expect(page.locator("#telegram-unlock-dialog")).to_be_hidden()
        expect(page.locator("#source-telegram-fields")).to_contain_text("读取时会在此窗口询问")
        page.locator("#read-source-pack").click()
        expect(page.locator("#folder-title")).to_have_text("Telegram")
        expect(page.locator("#message")).to_contain_text("仅预览 1 张")
        expect(page.locator("#folders [aria-current=true]")).to_have_attribute("data-depth", "1")
        page.locator("#add").click()
        expect(page.locator("#folder-title")).to_have_text("日常收藏")
        expect(page.locator(".card")).to_have_count(1)
        page.get_by_role("button", name="导出", exact=True).click()
        expect(page.locator(".card")).to_have_count(4)
        page.get_by_role("button", name="全部表情", exact=True).click()
        expect(page.locator(".card")).to_have_count(5)
        page.get_by_role("button", name="sample_pack（2/3）", exact=True).click()
        expect(page.locator("#folder-title")).to_have_text("sample_pack（已缓存 2/3）")
        animation = page.get_by_role("img", name="sample.tgs · 随贴纸包保存为 ZIP")
        expect(animation.locator("img")).to_be_visible()
        preview = page.get_by_role("img", name="missing.webp · 仅预览")
        expect(preview.locator("img")).to_be_visible()
        page.locator("#select-folder").click()
        expect(page.locator("#selection")).to_have_text("已选 1 张")
        page.locator("#save-telegram-pack").click()
        expect(page.locator("#message")).to_contain_text("已保存 1 张")
        page.locator("#home").click()
        self.enter("#qq-to-telegram")
        expect(page.locator("#export")).to_have_text("登录 QQ 账号")
        page.locator('#home').click()
        page.get_by_role('button', name='Telegram账号互传').click()
        expect(page.locator('#direction-toggle')).to_have_text('Telegram → Telegram')
        for size in ({'width': 1100, 'height': 740}, {'width': 800, 'height': 540}):
            page.set_viewport_size(size)
            self.assertTrue(page.evaluate('''() => {
                const bounds = selector => document.querySelector(selector).getBoundingClientRect();
                const sidebar = bounds('.sidebar');
                const direction = bounds('#direction-toggle');
                const label = bounds('#route-target');
                const [button, token] = ['#export', '#telegram-target-settings'].map(bounds);
                return label.right <= direction.right && direction.right <= button.right
                    && token.right <= sidebar.right && Math.abs(token.width - button.width) < 1;
            }'''))
        expect(page.locator('#source-dialog')).to_be_visible()
        page.locator('#read-source-pack').click()
        expect(page.locator('#folder-title')).to_have_text('Telegram')
        expect(page.get_by_role('button', name='日常收藏')).to_be_visible()
        expect(page.locator("#import-filter")).to_be_hidden()
        page.set_viewport_size({"width": 800, "height": 540})
        token = page.get_by_label("Bot Token", exact=True)
        expect(token).to_be_in_viewport()
        expect(token).to_have_attribute("type", "password")
        page.get_by_role("button", name="如何获取 Bot Token").click()
        token_help = page.get_by_role("dialog", name="如何获取 Bot Token")
        expect(token_help.locator("strong").filter(has_text="@BotFather")).to_be_visible()
        expect(token_help).to_contain_text("/newbot")
        expect(token_help).to_contain_text("/mybots")
        expect(token_help).to_contain_text("/start")
        token_help.get_by_role("button", name="关闭").click()
        page.get_by_role("button", name="sample_pack（2/3）", exact=True).click()
        page.locator("#register-all").click()
        expect(token).to_be_focused()
        expect(page.locator("#message")).to_have_text("请先填写 Bot Token。")
        token.fill("fixture-token")
        page.locator("#register-all").click()
        expect(page.locator("#telegram-dialog")).to_be_visible()
        expect(page.locator("#telegram-selection")).to_contain_text("已选 1 张")
        page.get_by_text("怎么找到自己的数字 ID？", exact=True).click()
        expect(page.get_by_text("from_id", exact=True)).to_be_visible()
        page.locator("#telegram-owner").fill("123456")
        page.locator("#telegram-title").fill("试用")
        page.get_by_role("button", name="创建并获取链接").click()
        expect(page.locator("#telegram-pack-url")).to_be_visible()
        expect(page.locator("#telegram-pack-url")).to_have_value("https://t.me/addstickers/bridge_by_fixture_bot")
        expect(token).to_have_value("fixture-token")
        page.locator("#home").click()
        expect(page.locator("#telegram-target-token")).to_have_value("")
        self.assertEqual(page.evaluate("mock.calls"), [
            ["telegram", "desktop_packs", ""],
            ["save", "exports/Telegram/ordered/sample_pack"],
            ["telegram", "desktop_packs", ""],
            [["sticker"], "fixture-token", "123456", "试用"],
        ])
        self.assertEqual(self.errors, [])

    def test_telegram_local_password_is_requested_retried_and_cancelled(self):
        page = self.page
        page.evaluate("""() => {
            const api = pywebview.api;
            api.import_external = async (...args) => {
                mock.calls.push(args);
                const passcode = args[2];
                const errors = {
                    '': 'telegram_local_password_required',
                    wrong: 'telegram_local_password_retry',
                    damaged: 'telegram_local_data_locked',
                };
                const error = errors[passcode];
                const result = error ? {error} : {
                    ok: true, added: 1, reused: 0, total: 1, pack_count: 1,
                    failed: [], missing: 0, unsupported: 0, invalid: 0,
                };
                mock.task = {running: false, result};
                return {ok: true};
            };
        }""")
        self.enter("#telegram-to-wechat")
        dialog = page.get_by_role("dialog", name="解锁 Telegram 本机贴纸")
        passcode = page.get_by_label("Telegram Desktop 本地锁定密码", exact=True)
        expect(passcode).to_be_hidden()
        page.locator("#read-source-pack").click()
        expect(dialog).to_be_visible()
        expect(passcode).to_be_focused()
        expect(dialog).to_contain_text("两步验证密码")
        passcode.press("Enter")
        expect(dialog).to_be_visible()
        passcode.fill("wrong")
        passcode.press("Enter")
        expect(dialog.get_by_role("alert")).to_be_visible()
        expect(passcode).to_have_value("")
        passcode.fill("  correct  ")
        passcode.press("Enter")
        expect(dialog).to_be_hidden()
        expect(page.locator("#message")).to_contain_text("已读取 1 个贴纸包")

        page.locator("#export").click()
        page.locator("#read-source-pack").click()
        expect(dialog).to_be_visible()
        passcode.fill("discarded")
        passcode.press("Escape")
        expect(dialog).to_be_hidden()
        expect(passcode).to_have_value("")
        expect(page.locator("#message")).to_have_text("")
        page.locator("#export").click()
        page.locator("#read-source-pack").click()
        passcode.fill("damaged")
        passcode.press("Enter")
        expect(page.locator("#message")).to_contain_text("无法读取 Telegram 本机资料")
        expect(dialog).to_be_hidden()
        self.assertEqual(page.evaluate("mock.calls.map(args => args[2])"),
                         ["", "wrong", "  correct  ", "", "", "damaged"])
        self.assertEqual(self.errors, [])

    def test_account_status_stays_visible_in_the_workspace(self):
        self.enter("#to-qq")
        page = self.page
        statuses = page.get_by_role('group', name='迁移账号')
        target = statuses.locator('#target-connect')
        expect(statuses.get_by_role('button')).to_have_count(1)
        expect(target).to_be_in_viewport()
        for size in ({'width': 800, 'height': 540}, {'width': 390, 'height': 844}):
            with self.subTest(size=size):
                page.set_viewport_size(size)
                expect(target).to_be_in_viewport(ratio=1)

        expect(page.locator('#export')).to_have_text('登录微信账号')
        expect(target.get_by_role('status')).to_have_text('导入 QQ 未连接')
        target_state = target.locator('#target-session')
        idle_color = target_state.evaluate('el => getComputedStyle(el).color')
        page.evaluate("mock.sessions.qq = { state: 'succeeded', account: '123456789' }")
        expect(target.get_by_role('status')).to_have_text('导入 QQ 已连接 · 123456789')
        expect(target_state).not_to_have_css('color', idle_color)
        expect(target).to_have_accessible_name('导入 · QQ 已连接 · 123456789')

        page.evaluate("mock.sessions.wechat = { state: 'error', code: 'native_runtime_error' }")
        page.locator('#direction-toggle').click()
        expect(page.locator('#export')).to_have_text('导出 QQ 收藏 · 123456789')
        expect(target.get_by_role('status')).to_have_text('导入 微信 连接异常')
        page.locator('#home').click()
        expect(statuses).to_be_hidden()
        self.assertEqual(self.errors, [])
