# QQ & WX · 表情互传

在 Windows 上把 QQ 收藏表情搬到微信「我的表情」，也可以把微信收藏或本地图片导入 QQ。先预览，再选几张试试，或者一次导入选中的一批。

[下载 Windows 版](https://github.com/lyj00422/WeChat-QQ-sticker/releases/latest)

## 下载后怎么用

1. 下载 `WeChat-QQ-Sticker-v0.2.4-win-x64.zip`，解压整个文件夹，双击 `WeChat-QQ-Sticker.exe`。保留同目录下的 `runtime` 文件夹。
2. 在首页选择「QQ → 微信」或「微信 → QQ」。登录来源账号后点击「导出收藏」，也可以从左侧选择已有文件夹。切换方向后，页面会清空文件夹选择，QQ 和微信的连接仍可继续使用。
3. 登录目标账号后，选中表情并点击「导入选中」。如果一批表情只导入了一部分，目标平台已确认的表情会标为「已导入」，可以在「待导入」里继续处理剩余表情。
4. 点击「管理微信收藏」或「管理 QQ 收藏」。可以拖动排序，用 Ctrl 点击多选、Shift 点击连选，再右键选择「删除所选」。排序和删除共用一份草稿，点击「应用修改」提交到当前账号。

通过左下角的 QQ 和微信入口分别登录、退出或切换账号。等待扫码时可以手动刷新二维码。已有微信授权正在恢复时，应用会等待连接恢复。

## 导出与本地文件夹

- 导出的原图临时保存在程序目录下。左侧按「导出 / QQ / QQ 号」或「导出 / 微信 / 微信账号」显示。正常关闭程序后会清理本次导出。
- 通过左侧「添加文件夹」选中的本地目录会在下次启动时显示，可直接从中选图导入。需要使用旧版已导出的图片时，可以手动添加它们所在的目录。

支持 Windows 10 / 11 64 位。下载包自带 Python、Node.js 和微信组件，不用手动安装或配置 PATH。首次启动如检测不到 WebView2，会打开包内的微软安装程序，联网安装完成后继续启动。

## 当前版本的使用范围

- QQ 导出使用应用内登录的账号获取收藏列表并下载原图。同一次运行中重新导出时，会复用已下载的图片。
- QQ 登录依赖随包提供。若本机缺少兼容的 QQ 运行文件，首次连接 QQ 时会自动下载约 300 MB 的运行文件。下载失败时可以检查网络后重试，或安装、更新电脑版 QQ 后再试。 [电脑版 QQ](https://im.qq.com/pcqq/)
- QQ 导入时保留 PNG、GIF、JPEG、WebP 的原文件。微信的 WXGF 文件会保留原件，当前版本无法将它导入 QQ。

## 登录与隐私

QQ 和微信都在你自己的电脑上发起登录，用手机扫码确认，不用在这个工具里输入账号密码。**登录状态保存在本机**，默认在 `%LOCALAPPDATA%\QQ-WX-Bridge` 下。这个项目没有自建服务器来中转登录或保存你的登录状态。

扫码和同步表情仍需要连接腾讯的服务。点「导入」后，你选中的图片会提交给目标平台，存入你的收藏。这个工具不是腾讯官方客户端；如果担心账号风险，建议先用测试账号。不要把登录二维码或本地账号资料目录发给别人。

如果遇到问题，可以在 Issues 里说明 Windows 版本、迁移方向和界面上的错误提示。截图前请遮住二维码和账号信息。 [反馈问题](https://github.com/lyj00422/WeChat-QQ-sticker/issues)

## 从源码运行

<details>
<summary>开发环境和构建命令</summary>

使用 Windows x64、Python 3.11+、WebView2、Rust 1.93.1、Visual Studio C++ 构建工具和 Strawberry Perl。将 `perl.exe` 所在目录加入 `PATH`。

```powershell
python -m pip install .\native
python -m pip install -e .
powershell -ExecutionPolicy Bypass -File .\qq_worker\build-runtime.ps1
python -m qq_wx_bridge
python -m unittest discover -s tests -v
```

`python -m qq_wx_bridge --help` 可以查看导出及批处理命令。要打包 Windows ZIP，可安装 `pyinstaller==6.22.3`，下载官方 Node.js 24.16.0 Windows x64 ZIP，然后运行 `python scripts/build-release.py <Node.js ZIP 路径>`。构建脚本校验 Node.js ZIP、下载并验证微软 WebView2 安装程序签名，并从仓库内的 TypeScript 构建 QQ 登录和收藏组件。Windows 兼容 DLL 和 7-Zip 单独提取并校验。成品输出到 `dist/`。 [Node.js 下载目录](https://nodejs.org/dist/v24.16.0/)

</details>

项目使用 GPL-3.0。感谢 OhMyMeme、QQFavoriteExtract、agent-wechat 和 Napuketto。 [项目许可](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
