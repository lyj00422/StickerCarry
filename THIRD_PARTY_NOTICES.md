# 第三方组件

- QQNT 原图读取和微信原图格式识别改编自 OhMyMeme 的 `src/qqnt_extract.py` 和 `src/wechat_probe.py`。QQ 提取逻辑的上游为 QQFavoriteExtract。 [OhMyMeme（GPL-3.0）](https://github.com/OhMyMeme/OhMyMeme) · [QQFavoriteExtract](https://github.com/VanillaNahida/QQFavoriteExtract)
- 抖音收藏读取从 OhMyMeme 的 `src/douyin.py` 提取。保留原下载器的请求参数、分页和动图优先逻辑，接入本项目的会话、任务和文件校验。签名源码源自 JoeanAmier/TikTokDownloader，由 Evil0ctal 和 tool-douyin-emoji 等修改，保留了原作者和 GPL-3.0 声明。这里以 Python 的 SM3 实现替代 gmssl。 [OhMyMeme 固定源码版本](https://github.com/OhMyMeme/OhMyMeme/tree/e18b4f82b362feb85300a1d28b720d3d8d96a6e3/src)
- 迁移关系图的平台标识来自 [Simple Icons](https://github.com/simple-icons/simple-icons)（CC0-1.0）。品牌标识归各自权利人所有。

- 小红书私信表情读取复用 xhs-dm-exporter 的 `large-expression` 分类和已保存附件映射。项目只接入备份读取，表情识别及备份由上游浏览器脚本完成。 [xhs-dm-exporter 固定源码版本（GPL-3.0）](https://github.com/Takami-You/xhs-dm-exporter/blob/2c953dda09c86af2a57ec52b66edd5435669b23e/xhs-dm-exporter.user.js)
- 抖音来源使用 curl_cffi，Windows 包会附上其安装元数据中的许可声明。 [curl_cffi](https://github.com/lexiforest/curl_cffi)
- 微信扩展使用 agent-wechat v3.8.0。本仓库在 `native/wechat` 内维护所需 Rust 源码，附上游提交、原始路径和本地改动说明。扩展的许可和第三方声明随 wheel 安装，Windows 包中的 `licenses/python/qqwx_native-*.dist-info/licenses/` 提供同样的声明。 [微信源码说明](native/wechat/UPSTREAM.md) · [agent-wechat 源码（MIT）](https://github.com/thisnick/agent-wechat/tree/d407cde70538183df5bae6b0c23381e4570235c3)
- QQ 登录使用 Napuketto 0.20.0。构建使用仓库内的 TypeScript 源码和锁定的通用 npm 依赖。运行时附带上游预编译 Windows 兼容 DLL、7-Zip 及原许可。QQ 运行文件来自本机 QQ 或腾讯。 [QQ 源码说明](qq_worker/napuketto/UPSTREAM.md) · [Napuketto 源码（MIT）](https://github.com/NapukettoDev/Napuketto/tree/02160100825ebfdca03347fa4635641733d3cfe3)
- Windows 包包含 Python、Node.js、Pillow、pywebview 和它们使用的组件。包内含微软签名的 WebView2 Evergreen Bootstrapper，仅在本机缺少 WebView2 时运行。Python 许可放在 `LICENSE.Python.txt`，Node.js 许可放在 `runtime/qq/LICENSE.node`，npm 许可保留在其运行目录中，Python 依赖的许可随安装元数据放在 `licenses/python/`。Windows 可执行文件由 PyInstaller 生成，其运行引导程序适用 PyInstaller 的打包例外条款。 [Python](https://www.python.org/downloads/) · [Node.js](https://nodejs.org/dist/v24.16.0/) · [PyInstaller](https://github.com/pyinstaller/pyinstaller/tree/v6.22.3)
