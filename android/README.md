# StickerCarry Android 0.2

这个目录是移动端重构的第一阶段，使用 Kotlin 和 Android SDK，不依赖 Python、pywebview、QQNT 或 MuMu。

当前版本可以完成以下流程

- 使用系统文件选择器批量导入本地图片
- 在应用目录中持久化素材，并以三列网格显示缩略图
- 多选、全选、长按删除和重新打开后恢复素材库
- 通过 Android 系统分享面板把选中图片发送到微信、QQ、Telegram、小红书或其他应用
- 接收其他应用分享进来的单张或多张图片，并加入素材库
- 以本地素材库、系统文件选择器和 Android 分享契约组成可替换的后端边界

移动端把“导入收藏”落成系统分享流程。目标应用收到图片后，用户在目标应用内完成收藏动作。Windows 版中的 QQNT 注入、Telegram Desktop `tdata` 读取、MuMu ADB 自动化和 WebView2 桌面桥接没有带入 APK。

## 构建

使用 Android Studio 打开 `android/`，等待 Gradle 同步后运行 `app`。工程没有 native ABI 依赖，可以先用 Android Studio 的默认设备运行。

命令行构建使用工程自带的 Gradle Wrapper。

```bash
cd android
./gradlew :app:assembleDebug
```

Windows 也可以执行 `gradlew.bat :app:assembleDebug`。如果本机还没有 SDK，先在 Android Studio 的 SDK Manager 安装 Android 35，并让 Android Studio 自动生成 `local.properties`。不要把 `local.properties` 提交到仓库。

本次已生成 Debug APK，文件在 `android/apk/StickerCarry-0.2.0-debug.apk`。它使用 Android 默认调试签名，适合直接侧载测试。

## 后续接入点

`MainActivity` 里的 `copyUri()`、`saveLibrary()` 和 `shareSelected()` 是迁移目标的三个统一入口。后续可以把它们替换成 Room 或 Rust/JNI 后端，同时保持当前界面和选择状态不变。Android 已完成的迁移方向是本地素材库、SAF 批量导入、FileProvider 安全导出、系统分享和外部分享接收。QQNT 注入、Telegram Desktop `tdata` 读取、MuMu ADB 自动化和 Windows WebView2 仍然不能直接迁移到 Android，需要各自的 Android 公开接口或独立协议实现。
