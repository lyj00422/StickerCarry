<div align="center">

<img src="docs/images/stickercarry.png" width="76" height="76" alt="表情随行图标：带移动轨迹的两张叠放贴纸">

# 表情随行 StickerCarry

![正式版本](https://img.shields.io/github/v/release/lyj00422/StickerCarry?style=flat-square&color=4c1)
![Windows 10 / 11 x64](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078d4?style=flat-square)
![主程序：Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-997000?style=flat-square)
![微信原生模块：Rust 1.93.1](https://img.shields.io/badge/Rust-1.93.1-b64a1b?style=flat-square)
![QQ 组件：Node.js 24.16.0](https://img.shields.io/badge/Node.js-24.16.0-3c803b?style=flat-square)
![许可证：GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-8250a4?style=flat-square)

**换平台或换账号，把收藏的表情一起带走。**

批量迁移表情，也能给 QQ 和微信收藏排序、批量删除。

简体中文 · [English](README.en.md)

**[下载 Windows 便携版](https://github.com/lyj00422/StickerCarry/releases/latest)** · Windows 10 / 11 x64

</div>

## 迁移方向

以应用首页的方向图为准：**红色实线**表示支持，**灰色虚线**表示暂不支持。箭头从来源指向目标。

![首页的五平台迁移方向图：QQ、微信、Telegram、小红书和抖音。](docs/images/direction-picker.png)

灰色虚线标出的路线暂未找到可行的实现方案，欢迎提交 [PR](https://github.com/lyj00422/StickerCarry/pulls) 补上这些路线。

## 快速开始

1. 在发布页的 **Assets** 下载 Windows x64 便携 ZIP，不要选 `Source code`。完整解压后双击 `StickerCarry.exe`，保留同目录的 `runtime` 文件夹。
2. 在首页点击一条红色路线。以「QQ → 微信」为例，先登录 QQ，再点击「导出 QQ 收藏」。勾选要搬的表情，点击「导入选中」，按提示登录微信并确认导入。

![QQ 到微信的选图界面：已勾选三张表情，等待导入。](docs/images/sticker-selection.png)

<details>
<summary>更多用法与常见问题</summary>

- **QQ 扫码前：** 如果要用的账号已登录官方电脑版 QQ，请右键系统托盘里的 QQ 图标，选择「退出」，再回到表情随行扫码。
- **换账号搬收藏：** 点击首页的「账号互传」。登录来源账号后手动点击「导出收藏」，再点左下角「切换到接收账号」。接收账号必须和来源账号不同。
- **用本地素材：** 在迁移工作区点击左侧文件夹旁的 `+`，选择本地图片文件夹。应用会记住路径，下次打开仍在「导出」之外单独显示，不会复制或清理原文件。「全部表情」汇总当前导出的表情和已添加文件夹里的图片。QQ、微信的同平台账号互传只显示该平台的账号导出。
- **从抖音或 Telegram 取素材：** 抖音登录后可读取收藏；Telegram 可以读取 Telegram Desktop 本机已缓存的贴纸包。
- **导入小红书或创建 Telegram 表情包：** 小红书通过 MuMu 模拟器导入；Telegram 建包成功后，打开生成的链接添加表情包。具体步骤按应用提示操作。
- **更新提醒：** 应用启动时会向 GitHub 检查正式版本。有新版时可打开发布页；不会自动下载或安装。
- **首次启动提示缺少 WebView2：** 按提示安装即可，无需另装 Python 或 Node.js。
- **想保留导出的原图：** Windows 便携版默认把临时文件放在应用 EXE 同级的 `导出` 文件夹。如果 `导出` 已经存在，本次文件会放在 `导出\本次导出-<随机后缀>` 下。以下目录按实际使用的来源生成：

  ```text
  <本次导出目录>\
  ├── QQ\<QQ 号>\
  ├── 微信\<微信账号标识>\
  ├── Telegram\Telegram 已添加贴纸包\
  │   ├── packs.json
  │   └── pack-<贴纸包 ID>\
  └── 抖音\账号-<抖音账号 ID>\
  ```

  导出或读取完成后，应用会自动选中结果目录，例如「导出 → 微信 → 账号」或「导出 → Telegram」。之后可手动切换到其他文件夹或「全部表情」。应用正常退出时只清理本次导出目录；要保留原图，请在关闭前复制到 `导出` 之外。

</details>

## 收藏管理

只想整理收藏，不用先做迁移。打开 QQ 或微信的收藏管理，拖动表情调整顺序，按 `Ctrl` 多选或 `Shift` 连选后可批量删除。**「待删除」只是草稿，点击「应用修改」后才会提交。**

![微信收藏管理界面：三张表情被选中，两张待删除，修改尚未应用。](docs/images/favorites-management.png)

*选图和收藏管理截图使用离线演示数据。*

## 登录隐私

登录在本机完成，直接连接对应平台，不经过项目中转服务器。登录信息不会上传给项目方。

## 从源码运行

- `stickercarry/`：桌面界面、命令行和各平台的表情导入与传输。
- `qq_worker/`：QQ 运行时，`native/`：微信原生扩展。
- `scripts/`：构建与打包脚本，`tests/`：自动化测试。

### Android 移动端

`android/` 目录包含 Kotlin Android 0.2。它实现了本地图片导入、素材库持久化、多选、长按删除、系统分享和外部分享接收，并提供更完整的移动端素材库界面。Windows 版的 QQNT 注入、Telegram Desktop 本地缓存读取和 MuMu 自动化没有直接迁移到 Android，详见 `android/README.md` 的迁移边界说明。

新版 Debug APK 位于 `android/apk/StickerCarry-0.2.0-debug.apk`。命令行构建使用 `android/gradlew.bat :app:assembleDebug`。

<details>
<summary>开发依赖、运行测试与打包命令</summary>

开发环境：Windows x64、Python 3.11+、WebView2、Rust 1.93.1、Visual Studio C++ 构建工具和 Strawberry Perl。先将 `perl.exe` 所在目录添加到 `PATH`，再在仓库根目录运行：

```powershell
python -m pip install .\native
python -m pip install -e .
powershell -ExecutionPolicy Bypass -File .\qq_worker\build-runtime.ps1
python -m stickercarry
python -m unittest discover -s tests -v
```

`python -m stickercarry --help` 可查看导出和批处理命令。

打包前安装 `pyinstaller==6.22.3`，从 [Node.js 官方下载目录](https://nodejs.org/dist/v24.16.0/) 获取 Windows x64 ZIP，然后运行 `python scripts/build-release.py <Node.js ZIP 路径>`。文件输出到 `dist/`。

</details>

## 许可证与致谢

项目使用 [GPL-3.0](LICENSE)。感谢 OhMyMeme、QQFavoriteExtract、agent-wechat 和 Napuketto；更多信息见[第三方声明](THIRD_PARTY_NOTICES.md)。

遇到问题欢迎提交 [Issue](https://github.com/lyj00422/StickerCarry/issues)，也欢迎通过 [PR](https://github.com/lyj00422/StickerCarry/pulls) 提交修复或新功能。
