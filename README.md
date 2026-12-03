# QQ & WX · 表情互传

**给 QQ 和微信的表情搬个家，也给积了很久的收藏做次整理。**

- **表情搬家：** QQ ↔ 微信双向迁移。先预览、再挑选，可以批量导入收藏，也能从本地文件夹导入。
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

![启动页有「QQ → 微信」和「微信 → QQ」两个方向入口。](docs/images/direction-picker.png)

</details>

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
