# StickerCarry 改成安卓项目、出 APK：可行性判断

> 结论口径：**能做，但不是"把现有工程换个打包器"**。现有工程 60% 的价值（前端界面、微信协议核心、表情处理逻辑）在 Android 上仍然成立；30% 是 Windows 专属的数据源（QQ 的 Napuketto、Telegram Desktop 的 tdata、MuMu+adb），必须重写或砍掉；剩下的桌面壳（pywebview/WebView2/文件对话框）直接作废。

## 一、结论摘要

| 问题 | 判断 |
| --- | --- |
| 技术上能不能出 APK | 能。arm64 单 ABI，自签侧载或 GitHub Release 分发 |
| 是不是简单打包 | 不是。PyInstaller 路线在 Android 完全不适用，需要新建 Android 工程 |
| 前端要重写吗 | 不用。`desktop.html/css/js` 只依赖 `window.pywebview.api`（20 个方法 / 28 处调用），加一层 shim 即可复用 |
| 微信这条线 | 可以搬。`native/` 是纯 Rust 的独立协议实现 + axum HTTP 路由，无 Windows 依赖，交叉编译到 `aarch64-linux-android` 可行 |
| QQ 这条线 | 硬阻塞。Napuketto 要求 Windows x64 QQNT 客户端 + 兼容 DLL，Android 上无对应实现 |
| 工作量 | 可交付 MVP（微信导出/导入 + 本地素材 + 小红书导入）约 4–6 周；与 Windows 版全功能对齐 3 个月以上 |

## 二、现状架构（实测，不是猜）

```
desktop.html/css/js  (前端, 280 + 1924 行)
        │  window.pywebview.api.*  → Promise
        ▼
desktop.py (1447 行, 40 个 API 方法)
        │
        ├── 微信  → native/  (Rust, 9 个 crate: wechat-core/protocol/api/media/store…)
        │            进程内 axum Router，lib.rs 里用 tower::oneshot 直调
        ├── QQ    → qq_worker/ (Node 24 + Napuketto, 拉起 Windows QQNT + 兼容 DLL)
        ├── Telegram → 直接解析 Telegram Desktop 的 tdata（Windows 路径 + 桌面缓存格式）
        ├── 抖音  → curl_cffi (curl-impersonate TLS 指纹) + _douyin_abogus.py
        └── 小红书 → MuMu 模拟器 + adb + uiautomator2（Windows 路径硬编码）
```

打包：`scripts/build-release.py` = PyInstaller + 内嵌 Node runtime + WebView2 引导器 → 只对 Windows x64 有意义。

## 三、逐模块 Android 可行性

| 模块 | 现状 | Android 上 | 复用度 |
| --- | --- | --- | --- |
| 前端 HTML/CSS/JS | pywebview 桥 | WebView + JS shim，同签名同语义 | 90%（需移动端响应式 CSS） |
| `desktop.py` 业务逻辑 | 桌面壳 + 平台编排 | 逻辑可照搬，壳要重写 | 60% |
| 微信 Rust 核心 | pyo3 扩展 `_qqwx_native` | cargo-ndk 交叉编译，或 Kotlin/JNI 直调 | 85% |
| QQ / Napuketto | Windows QQNT hook | **无对应实现** | 0% |
| Telegram | 读 tdata 解密索引 | Android 版是 cache4.db + 明文文件，另写读取器 | 30% |
| 抖音 | curl_cffi + a_bogus | a_bogus 纯 Python 可搬；TLS 指纹层要换（OkHttp+自定义 BoringSSL / Android 版 curl-impersonate） | 50% |
| 小红书 | adb 驱动 MuMu | 真机上换无障碍服务 / MediaStore / 分享 Intent，反而更自然 | 20%（逻辑参考） |
| 打包分发 | PyInstaller | Gradle + AGP + 签名 + CI | 全新 |

关键有利事实：`wechat-core` 里 `#[cfg(windows)]` 只出现在 `wechat-platform` 的 `windows-sys` 依赖，其余全是 `libc`/纯 Rust；`openssl` 是 `vendored`，`rusqlite` 是 `bundled-sqlcipher-vendored-openssl`，`opusic-c` 是 C 源码编译 —— 这三样都能用 NDK clang 编出来，只是要一个个踩。

## 四、三种落地架构

### A. Chaquopy：整套 Python 塞进 APK
Python 3.11 运行时 + Pillow + `desktop.py` 原样跑，WebView 加载 `desktop.html`。

- 优点：改动最小，逻辑几乎零重写，1–2 周能看到能跑的样子
- 缺点：`curl_cffi`、`tgcrypto`、`pywebview`、`qq_worker` 全部不可用；pyo3 的 `.so` 也要自编成 android abi；包体 +40MB 起；Python 在 Android 的后台/常驻/冷启动都难看
- 定位：验证用，不是终态

### B. Kotlin 壳 + Rust 核心 + WebView 前端（推荐）
Rust 侧把 `wechat-api` 的 axum Router 直接跑在 `127.0.0.1:随机端口`，Kotlin 用前台 Service 拉起；WebView 加载 `assets/desktop.html`，用 shim 把 `window.pywebview.api` 映射到本地 HTTP。Python 层只留作逻辑参考，逐步用 Kotlin/Rust 重写。

- 优点：微信协议这块本来就是 HTTP API，几乎零改造；前端零改造；无 Python 运行时，体积和启动都可控；后续接无障碍做小红书很顺
- 缺点：`desktop.py` 里 40 个方法的编排逻辑要在 Kotlin 侧重写一遍（约 1200 行等价工作）
- 工期：MVP 4–6 周

### C. 纯 Kotlin 重写
体验最好，但要把表情格式转换（wxgf/gif/webp 帧处理）、任务日志、幂等键、revision 校验全部重写，等于重开一个项目。

| | A Chaquopy | B Kotlin+Rust | C 纯 Kotlin |
| --- | --- | --- | --- |
| MVP 工期 | 1–2 周 | 4–6 周 | 8 周+ |
| APK 体积（arm64） | 60–100MB | 35–60MB | 15–30MB |
| 冷启动 | 2–4s | <1s | <1s |
| 长期维护 | 差（双运行时） | 好 | 最好 |
| 风险 | 依赖链断裂 | 交叉编译踩坑 | 工期 |

## 五、方案 B 的开工骨架

### 1) Rust 侧：交叉编译 + 起本地服务

```bash
rustup target add aarch64-linux-android
export ANDROID_NDK_HOME=$HOME/Android/Sdk/ndk/27.2.12479018
# 需要先给 native/ 加一个不依赖 pyo3 的 cdylib 产物
cargo ndk -t arm64-v8a -o app/src/main/jniLibs build --release -p stickercarry-core
```

在 `native/` 新增 C ABI 入口（与现有 pyo3 `lib.rs` 并列，不要动它）：

```rust
// native/src/android.rs
use std::ffi::{c_char, CStr};
use std::sync::Arc;

static mut SERVER: Option<tokio::runtime::Runtime> = None;

#[no_mangle]
pub extern "C" fn sc_start(data_dir: *const c_char, account: *const c_char, port: u16) -> i32 {
    let data_dir = unsafe { CStr::from_ptr(data_dir) }.to_string_lossy().into_owned();
    let account = unsafe { CStr::from_ptr(account) }.to_string_lossy().into_owned();
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2).enable_all().build().unwrap();
    runtime.block_on(async move {
        let store = Arc::new(wechat_core::Store::open(std::path::Path::new(&data_dir)).unwrap());
        let core = wechat_core::Core::new(store, None).unwrap();
        core.start_workers().unwrap();
        let app = wechat_api::router(core);
        let listener = tokio::net::TcpListener::bind(("127.0.0.1", port)).await.unwrap();
        axum::serve(listener, app).await.unwrap();
    });
    0
}
```

注意 `wechat-api` 目前挂在 `native/wechat` 的 workspace 里，`native/Cargo.toml` 是独立 crate；要先决定是把它并入 `native/wechat` workspace 成员，还是加 `path` 依赖（现在是后者，能直接复用）。

### 2) Kotlin 侧：前台 Service + WebView

```kotlin
class CoreService : Service() {
    external fun start(dataDir: String, account: String, port: Int): Int
    override fun onStartCommand(i: Intent?, f: Int, id: Int): Int {
        startForeground(1, notification("表情随行", "微信协议运行中"))
        Thread { start(filesDir.absolutePath, "default", 8731) }.start()
        return START_STICKY
    }
    companion object { init { System.loadLibrary("stickercarry_core") } }
}
```

```xml
<!-- AndroidManifest.xml 关键项 -->
<uses-permission android:name="android.permission.INTERNET"/>
<uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_DATA_SYNC"/>
<application android:usesCleartextTraffic="true" ...>
  <service android:name=".CoreService" android:foregroundServiceType="dataSync"/>
</application>
```

WebView 侧：`settings.javaScriptEnabled = true`、`loadUrl("file:///android_asset/desktop.html")`，`addJavascriptInterface` 用于文件选择/保存（替代 `webview.FileDialog`）。

### 3) 前端 shim（`assets/bridge.js`，在 `desktop.js` 之前加载）

```js
(function () {
  const BASE = 'http://127.0.0.1:8731/api/';
  const methods = [
    'login','check_for_update','open_release','choose_folder','open_douyin_login','cancel_douyin_login',
    'douyin_login_status','start_douyin_collection','import_douyin','xhs_device_status','xhs_discover_devices',
    'xhs_select_device','xhs_identity','import_xhs','export_xhs_collection','import_external',
    'save_telegram_pack','login_qq','connection','logout','export_wechat','library','thumbnail',
    'favorites','favorite_thumbnail','apply_favorite_changes','export_qq','register',
    'create_telegram_pack','task','stop'
  ];
  const api = {};
  for (const name of methods) {
    api[name] = (...args) => fetch(BASE + name, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ args })
    }).then(r => r.json()).then(j => { if (j.error) throw new Error(j.error); return j.result; });
  }
  window.pywebview = { api };
  // desktop.js 监听的就是这个事件
  window.dispatchEvent(new Event('pywebviewready'));
})();
```

`desktop.js` 第 4 行 `const api = () => window.pywebview.api;`、第 1918 行监听 `pywebviewready` —— 这两处就是全部耦合，shim 覆盖后前端一行不用改。

## 六、硬阻塞与必须处理的事

1. **QQ 路线在 Android 上是空白**。Napuketto 依赖 Windows x64 QQNT 客户端本体和兼容 DLL（见 `qq_worker/napuketto/UPSTREAM.md`），Android 上没有等价物。MVP 阶段直接从首页方向图里拿掉 QQ 相关路线，否则整个工期被卡死。
2. **扫码登录 UX 变了**。微信登录返回二维码，桌面上用手机扫；手机端只能"把二维码存进相册 → 微信扫一扫 → 相册识别"。这是能走通但要多一步的路径，需要真机验证微信各版本对相册二维码的识别率。
3. **`curl_cffi` 无 Android 产物**。抖音线要么丢掉 TLS 指纹（大概率 4xx/风控），要么自编 Android 版 curl-impersonate（NDK 编 curl + BoringSSL，工作量 1–2 周）。
4. **Telegram 读不了**。Android 版 Telegram 数据是 `cache4.db` + 明文媒体文件，桌面 `tdata` 的解密索引逻辑全部作废，需要另写 SQLite 读取器（3–5 天）。
5. **小红书从"驱动模拟器"变成"驱动本机"**。`adb + uiautomator2` 在真机上等于自己驱动自己，必须换成无障碍服务或直接 `MediaStore` 插入 + 分享 Intent。这块反而是 Android 端的体验升级，但代码要重写。
6. **体积与 ABI**。`openssl(vendored) + sqlcipher + opus + image` 全链路的 release `.so` 预计 20–40MB/ABI。只出 `arm64-v8a`，`armeabi-v7a` 放弃。
7. **分发**。GPL-3.0 要求随包提供源码（GitHub 已有仓库，合规）。Google Play 对"第三方平台账号自动化/抓取"类应用审核不通过，走自签 APK + GitHub Release。
8. **权限**。导出目录用 `MediaStore` 或 SAF 选目录；`MANAGE_EXTERNAL_STORAGE` 只在侧载时可用且要引导用户手动授权；前台服务必须声明类型，Android 14+ 还有 `dataSync` 的时长限制。

## 七、里程碑（单人估算）

| 阶段 | 内容 | 工期 |
| --- | --- | --- |
| M0 | Android 工程骨架 + WebView 载入现有前端 + shim 打通空接口 | 3–5 天 |
| M1 | Rust 交叉编译跑通，微信登录/导出/收藏管理接上 | 2 周 |
| M2 | 本机素材导入/导出（MediaStore + SAF）+ 任务进度 | 1 周 |
| M3 | 小红书走无障碍/分享 Intent | 1–1.5 周 |
| M4 | 移动端 CSS 适配、图标、签名、Release CI | 1 周 |
| M5（可选） | 抖音 TLS 指纹、Telegram 读取 | 3 周 |
| M6（阻塞） | QQ 路线 | 需先有 Android 版 NTQQ 协议方案 |

**MVP = M0–M4，约 4–6 周**，交付一个能装、能登录微信、能导出/导入表情、能发小红书的 arm64 APK。

## 八、需要拍板的三件事

1. 走方案 A 先出一版可跑的验证包，还是直接上方案 B？建议 B，A 只会多花两周再推翻。
2. QQ 路线接受在 Android 上从首页移除吗？不接受的话，整个 Android 化要先解决 NTQQ 协议在移动端的可行方案。
3. 抖音/Telegram 是否进 MVP？建议放 M5。
