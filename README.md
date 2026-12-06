# QQ & WX · 表情互传

**给 QQ 和微信的表情搬个家，也给积了很久的收藏做次整理。**

- **表情搬家：** QQ ↔ 微信双向迁移，也支持同平台两个账号之间复制收藏。先预览、再挑选，可以批量导入收藏。
- **外部表情：** 从抖音收藏、小红书私信表情备份、Telegram 表情包、本地图片或 ZIP 添加表情，再导入 QQ 或微信。也可以用这些图片或 QQ、微信收藏创建 Telegram 表情包。
- **表情整理：** 直接拖动表情调整顺序，多选后一批删除。把常用的放前面、清掉重复或不常用的，不必逐张处理，也不用先搬家。

**[下载 Windows 版](https://github.com/lyj00422/WeChat-QQ-sticker/releases/latest)** · Windows 10 / 11 x64

![微信收藏管理界面：表情按顺序编号，已选中三张、待删除两张，修改尚未应用。](docs/images/favorites-management.png)

*截图使用离线演示数据。「待删除」是未提交的修改，不代表账号里的表情已经删除。*

## 下载并启动

在发布页的 **Assets** 下载文件名以 `-win-x64.zip` 结尾的压缩包，不要选 `Source code`。解压整个文件夹，双击 `WeChat-QQ-Sticker.exe`，保留同目录的 `runtime` 文件夹。

## 表情搬家：QQ ↔ 微信

1. 在首页选「QQ → 微信」或「微信 → QQ」。登录来源账号后，点「导出 QQ 收藏」或「导出微信收藏」。如果手头已有图片，点左侧文件夹区的 `+` 添加目录，再选中它。
2. 第一次先勾一张，点「导入选中」，按提示登录目标账号。目标平台确认收到后，这张图会标为「已导入」。
3. 试成功后再批量导入。有没成功的图片，可以用「待导入」筛选后继续处理。

![QQ 到微信的选图界面：三张表情被勾选，右下角显示「已选 3 张」和「导入选中」。](docs/images/sticker-selection.png)

*选图界面使用离线演示表情，未执行导入或同步。*

<details>
<summary>查看启动页：选择迁移方向</summary>

![启动页用红色实线和灰色虚线标注五个平台之间的迁移方向。](docs/images/direction-picker.png)

</details>

## 外部表情导入 QQ 或微信

在首页点击指向 QQ 或微信的红色箭头。抖音、小红书和 Telegram 的箭头会打开对应的读取界面。进入工作区后，点击文件夹旁的 `+` 可添加本地文件夹。

- **抖音收藏表情**点击左上角「登录抖音账号」，在单独打开的抖音窗口扫码。应用确认登录后会自动关闭该窗口，左上按钮变绿；点击绿色按钮读取收藏。要读取其他账号，点「切换抖音账号」后重新扫码。收藏按账号分开保存。
- **小红书私信表情**请先用[小红书私信导出助手](https://github.com/Takami-You/xhs-dm-exporter)备份一段会话，再选择它生成的 ZIP 或完整备份文件夹。应用只读取备份标记为原生大表情的本地附件。
- **Telegram Desktop 贴纸（实验性）**请先在电脑上的 Telegram Desktop 登录并添加目标贴纸包，打开贴纸包等待贴纸加载，再点「按贴纸包读取（无需联网）」。程序使用默认账户的本地贴纸包索引和有效缓存索引，按原始包顺序及包内顺序导出已缓存的静态 WebP 原图；缺失的原图不会联网下载。可选单包另存 ZIP。当前仅验证了合成数据，真实客户端版本仍需验证；多账户中的其他账户、动画、视频和自定义 Emoji 暂不支持。如果索引不兼容或正在被写入，请退出 Telegram 后重试；也可手动选择「扫描默认账户全部缓存（不分包）」，该模式可能混入非贴纸 WebP。
- **本地表情**可多选 PNG、JPEG、GIF、WebP 图片和 ZIP，也可以选择图片文件夹。ZIP 可以包含子目录。

添加后可切换来源文件夹，也可在「全部表情」里跨来源选图。登录目标账号后，点「导入选中」或「导入剩余」。原件暂存在应用本次的导出目录。微信对动画 WebP 的导入有限制，此类动图可以选择导出工具生成的 GIF。

## 创建 Telegram 表情包

1. 在 Telegram 中通过 `@BotFather` 创建机器人并获取 Bot Token，再用目标账号打开这个机器人，发送 `/start`。
2. 在首页点击指向 Telegram 的红色箭头。导出来源表情，或点击文件夹旁的 `+` 添加图片文件夹。选中 1 至 50 张图片，再点「用选中表情建包」。
3. 填写目标 Telegram 账号的数字用户 ID、表情包名称和 Bot Token。创建成功后，复制界面中的链接，在 Telegram 中打开并添加表情包。

创建功能只支持静态贴纸，会将图片转换成 Telegram 所需的 WebP，并跳过动画和视频贴纸。创建贴纸包需要连接 Telegram Bot API；从 Telegram Desktop 读取贴纸使用的是本地数据，不访问 Telegram 网络服务。

## 表情整理：拖动排序、批量删除

只想清理现有收藏？选择以微信或 QQ 为目标的方向，点「管理微信收藏」或「管理 QQ 收藏」，登录要整理的账号即可。无需导出或导入。

- **拖动排序：** 把表情拖到想放的位置，让常用表情排在前面。
- **批量删除：** 按住 `Ctrl` 多选，或用 `Shift` 连选一段，再点「删除所选」。
- **确认后再提交：** 排序和删除先保存在当前草稿里，可以「撤销修改」。检查账号和待删除数量后，再点「应用修改」。如果当前 QQ 组件或收藏列表不支持某项操作，界面会提示。

## 导出原图与本地文件夹

本次导出的图片临时保存在程序目录下，左侧按平台和账号分组。正常关闭应用时会清理本次导出；想留一份原图，请先复制到自己的文件夹。手动添加的目录会保留在列表里，下次还能直接选用。

## 启动与导入限制

- **不用单独安装 Python 或 Node.js。** 下载包已包含运行组件。首次启动缺少 WebView2 时，应用会打开包内的微软安装程序，需要联网完成安装。
- **首次连接 QQ 可能有额外下载。** 若本机没有兼容的 QQ 运行文件，应用会下载约 300 MB。下载失败时，可检查网络重试，或安装、更新 [电脑版 QQ](https://im.qq.com/pcqq/) 后再试。
- **导入 QQ 时注意图片格式。** PNG、GIF、JPEG 和 WebP 会保留原文件；微信的 WXGF 原件可以导出，但目前不能直接导入 QQ。

## 登录与隐私

QQ 和微信都在本机发起登录，由你用手机扫码确认。左下角可分别登录、退出或切换账号。登录状态默认存在 `%LOCALAPPDATA%\QQ-WX-Bridge`，项目没有自建服务器来中转登录或保存登录状态。

Telegram 贴纸仅从 Telegram Desktop 默认账户的本地贴纸包元数据和缓存读取，不连接 Telegram 服务、不读取或复用网络登录凭据。应用不会修改 Telegram 资料。索引不兼容时可手动选择未分类扫描。

登录、读取收藏和导入仍需连接腾讯服务。点击导入后，选中的图片会提交给目标平台。这个工具不是腾讯官方客户端；在意账号风险时，先用测试账号试一张。不要分享登录二维码或本地账号资料目录。

遇到问题可在 [Issues](https://github.com/lyj00422/WeChat-QQ-sticker/issues) 提供 **应用版本、Windows 版本、迁移方向和错误提示**。发截图前，请遮住账号和二维码。

## 从源码运行

<details>
<summary>开发依赖、运行测试与打包命令</summary>

开发环境：Windows x64、Python 3.11+、WebView2、Rust 1.93.1、Visual Studio C++ 构建工具和 Strawberry Perl。先将 `perl.exe` 所在目录添加到 `PATH`。

```powershell
python -m pip install .\native
python -m pip install -e .
powershell -ExecutionPolicy Bypass -File .\qq_worker\build-runtime.ps1
python -m qq_wx_bridge
python -m unittest discover -s tests -v
```

`python -m qq_wx_bridge --help` 可查看导出和批处理命令。

打包前安装 `pyinstaller==6.22.3`，从 [Node.js 官方下载目录](https://nodejs.org/dist/v24.16.0/) 获取 Windows x64 ZIP，然后运行 `python scripts/build-release.py <Node.js ZIP 路径>`。文件输出到 `dist/`。

</details>

## 许可证与致谢

项目使用 [GPL-3.0](LICENSE)。感谢 OhMyMeme、QQFavoriteExtract、agent-wechat 和 Napuketto；更多信息见[第三方声明](THIRD_PARTY_NOTICES.md)。
