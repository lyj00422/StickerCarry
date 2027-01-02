<div align="center">

<img src="docs/images/stickercarry.png" width="76" height="76" alt="StickerCarry logo: two overlapping stickers with motion lines">

# StickerCarry

![Stable release](https://img.shields.io/github/v/release/lyj00422/StickerCarry?style=flat-square&color=4c1)
![Windows 10 / 11 x64](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078d4?style=flat-square)
![Main application: Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-997000?style=flat-square)
![Native WeChat module: Rust 1.93.1](https://img.shields.io/badge/Rust-1.93.1-b64a1b?style=flat-square)
![QQ worker: Node.js 24.16.0](https://img.shields.io/badge/Node.js-24.16.0-3c803b?style=flat-square)
![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-8250a4?style=flat-square)

**Take your favorite stickers with you when you switch apps or accounts.**

Transfer stickers in batches, or reorder and bulk-delete your QQ and WeChat favorites.

[简体中文](README.md) · English

**[Download the portable Windows app](https://github.com/lyj00422/StickerCarry/releases/latest)** · Windows 10 / 11 x64

</div>

## Transfer Routes

In the app's route map, **solid red lines** indicate supported routes and **dashed gray lines** indicate routes that are not supported yet. Arrows point from the source to the destination.

![The app's transfer map for QQ, WeChat, Telegram, Xiaohongshu, and Douyin.](docs/images/direction-picker.png)

We haven't found a workable implementation for the gray routes yet. [Pull requests](https://github.com/lyj00422/StickerCarry/pulls) are welcome.

## Quick Start

1. Under **Assets** on the release page, download the portable Windows x64 ZIP, not the `Source code` archive. Extract the entire ZIP, run `StickerCarry.exe`, and keep the `runtime` folder beside it.
2. Choose a red route. For **QQ → WeChat**, sign in to QQ, then click **Export QQ favorites** (`导出 QQ 收藏`). Select the stickers to move and choose **Import selected** (`导入选中`). Follow the prompts to sign in to WeChat and confirm the import.

The desktop interface is currently in Simplified Chinese.

![QQ-to-WeChat workspace with three stickers selected and ready to import.](docs/images/sticker-selection.png)

<details>
<summary>More ways to use StickerCarry and common questions</summary>

- **Before scanning the QQ code:** If the account you want to use is signed in to the official QQ desktop app, right-click its system tray icon and choose **Exit** (`退出`). Then scan the code in StickerCarry.
- **Move favorites between accounts on the same platform:** Choose the account-transfer option on the home screen. Read the source account's collection first, then follow the prompts for the receiving account.
- **Use a local image folder:** Click `+` beside the folder list and choose a folder. StickerCarry remembers its path between launches and lists it separately from **Exports** (`导出`). It does not copy or delete the originals. **All Stickers** (`全部表情`) combines current exports and images in added folders. QQ and WeChat same-platform account transfers show only that platform's account exports.
- **Read Douyin or Telegram stickers:** Sign in to Douyin to read your favorites, or read sticker packs already cached by Telegram Desktop on this PC.
- **Import into Xiaohongshu or create a Telegram pack:** Xiaohongshu imports use the MuMu emulator. After creating a Telegram pack, open the generated link to add it. Follow the prompts in the app.
- **Update notifications:** On startup, the app checks GitHub for a newer stable release. It can open the release page, but does not download or install updates automatically.
- **Missing WebView2:** Follow the startup prompt to install it. You do not need to install Python or Node.js separately.
- **Keep exported originals:** The portable app exports next to the EXE in `导出`. If that folder already exists, the current session uses `导出\本次导出-<random suffix>` instead. Folders are created as needed:

  ```text
  <current session export folder>\
  ├── QQ\<QQ account number>\
  ├── 微信\<WeChat account identifier>\
  ├── Telegram\Telegram 已添加贴纸包\
  │   ├── packs.json
  │   └── pack-<sticker pack ID>\
  └── 抖音\账号-<Douyin account ID>\
  ```

  After exporting or reading stickers, the app opens the result folder automatically. You can then switch to another folder or **All Stickers**. On normal exit, the app only removes the current session's export folder. Copy anything you want to keep outside `导出` before closing.

</details>

## Manage Favorites

Open the QQ or WeChat favorites manager without starting a transfer. Drag to reorder stickers, use `Ctrl` to select individual items or `Shift` to select a range, then bulk-delete them. **Items marked for deletion are still a draft until you choose Apply Changes** (`应用修改`).

![WeChat favorites with three stickers selected and two pending deletion. Changes have not been applied.](docs/images/favorites-management.png)

*The sticker selection and favorites screenshots use offline demo data.*

## Sign-in Privacy

Sign-in runs on your device and connects directly to the relevant platform. StickerCarry does not relay or upload your sign-in information to project servers.

## Run From Source

- `stickercarry/` contains the desktop UI, CLI, and platform-specific sticker import and transfer modules.
- `qq_worker/` contains the QQ runtime, and `native/` contains the native WeChat extension.
- `scripts/` contains build and packaging scripts, and `tests/` contains the automated tests.

<details>
<summary>Development dependencies, tests, and Windows packaging</summary>

You need Windows x64, Python 3.11+, WebView2, Rust 1.93.1, Visual Studio C++ Build Tools, and Strawberry Perl. Put `perl.exe` on your `PATH`, then run these commands from the repository root:

```powershell
python -m pip install .\native
python -m pip install -e .
powershell -ExecutionPolicy Bypass -File .\qq_worker\build-runtime.ps1
python -m stickercarry
python -m unittest discover -s tests -v
```

Run `python -m stickercarry --help` for export and batch-processing commands.

To build the portable ZIP, install `pyinstaller==6.22.3`, get the Windows x64 ZIP from the [official Node.js 24.16.0 downloads](https://nodejs.org/dist/v24.16.0/), then run `python scripts/build-release.py <Node.js ZIP path>`. Output goes to `dist/`.

</details>

## License and Credits

StickerCarry is licensed under [GPL-3.0](LICENSE). Thanks to OhMyMeme, QQFavoriteExtract, agent-wechat, and Napuketto. See the [third-party notices](THIRD_PARTY_NOTICES.md) for details.

Please open an [issue](https://github.com/lyj00422/StickerCarry/issues) to report a problem. [Pull requests](https://github.com/lyj00422/StickerCarry/pulls) for fixes and new features are welcome.
