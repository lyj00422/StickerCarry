"""Build the Windows x64 portable ZIP from a Windows Python with the native wheel installed."""

import argparse
import hashlib
import importlib.metadata
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

from build_qq_runtime import stage_qq_runtime, verify_node_zip

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "StickerCarry"
WEBVIEW2_INSTALLER = "MicrosoftEdgeWebview2Setup.exe"
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
PYTHON_METADATA = {
    "Pillow": False,
    "curl_cffi": True,
    "tgcrypto": False,
    "pywebview": True,
    "qqwx_native": False,
    "uiautomator2": False,
    "adbutils": False,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "node_zip", type=Path, help="Official Node.js 24.16.0 Windows x64 ZIP"
    )
    parser.add_argument(
        "--webview2-installer", type=Path, help="Use a local Microsoft WebView2 bootstrapper"
    )
    args = parser.parse_args()
    node_zip = args.node_zip
    try:
        verify_node_zip(node_zip)
    except ValueError as error:
        parser.error(str(error))
    version = importlib.metadata.version("qq-wx-bridge")
    dist = ROOT / "dist"
    work = ROOT / "build"
    work.mkdir(exist_ok=True)
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="release-", dir=work) as temporary:
        staging = Path(temporary)
        installer = stage_webview2(staging, args.webview2_installer)
        archive = build_release(node_zip, installer, staging, version)
        archive = archive.replace(dist / archive.name)
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="ascii"
    )
    print(archive)


def stage_webview2(staging, local_installer):
    installer = staging / WEBVIEW2_INSTALLER
    if local_installer:
        shutil.copy2(local_installer, installer)
    else:
        with urlopen(WEBVIEW2_URL, timeout=60) as source, installer.open("wb") as dest:
            shutil.copyfileobj(source, dest)
    subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            f"$sig = Get-AuthenticodeSignature -LiteralPath ./{installer.name}; "
            "if ($sig.Status -ne 'Valid' -or "
            "$sig.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'Microsoft Corporation') "
            "{ throw 'Microsoft WebView2 bootstrapper signature check failed' }",
        ],
        cwd=staging,
        check=True,
    )
    return installer


def build_release(node_zip, installer, staging, version):
    app = staging / APP_NAME
    # .NET Framework may reject loose managed DLLs marked as Internet downloads.
    # Onefile extracts these dependencies locally at startup without that mark.
    metadata_args = [
        arg
        for name, recursive in PYTHON_METADATA.items()
        for arg in ("--recursive-copy-metadata" if recursive else "--copy-metadata", name)
    ]
    desktop_assets = [
        arg
        for name in (
            "desktop.html", "desktop.css", "desktop.js", "platform-icons.svg",
            "app-icon.svg", "app-icon.ico", "telegram-stickers-guide.png",
        )
        for arg in ("--add-data", f"{ROOT / 'qq_wx_bridge' / name};qq_wx_bridge")
    ]
    android_assets = [
        arg
        for source, destination in collect_data_files("uiautomator2", includes=["assets/u2.apk"])
        for arg in ("--add-data", f"{source};{destination}")
    ]
    if not android_assets:
        raise RuntimeError("uiautomator2 Android runtime APK not found")
    # WebView2 is the only UI backend, and MuMu captures PIL images, not OpenCV frames.
    excluded_modules = [
        arg
        for name in ("cv2", "numpy", "PyQt5", "PyQt6", "PySide2", "PySide6")
        for arg in ("--exclude-module", name)
    ]
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--onefile",
            "--windowed",
            "--icon",
            str(ROOT / "qq_wx_bridge" / "app-icon.ico"),
            "--name",
            APP_NAME,
            "--distpath",
            str(app),
            "--workpath",
            str(staging / "work"),
            "--specpath",
            str(staging),
            "--paths",
            str(ROOT),
            *desktop_assets,
            "--add-data",
            f"{installer};.",
            "--add-binary",
            f"{Path(sys.base_prefix) / 'python3.dll'};.",
            "--collect-all",
            "webview",
            "--collect-all",
            "_qqwx_native",
            "--collect-all",
            "curl_cffi",
            *android_assets,
            *excluded_modules,
            "--collect-all",
            "adbutils",
            "--hidden-import",
            "webview.platforms.winforms",
            "--hidden-import",
            "webview.platforms.edgechromium",
            *metadata_args,
            str(ROOT / "qq_wx_bridge" / "__main__.py"),
        ],
        cwd=ROOT,
        check=True,
    )
    stage_qq_runtime(node_zip, app / "runtime" / "qq", staging / "node-tools")
    for name in ("README.md", "README.en.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, app / name)
    images = app / "docs" / "images"
    images.mkdir(parents=True)
    for name in ("stickercarry.png", "direction-picker.png", "sticker-selection.png", "favorites-management.png"):
        shutil.copy2(ROOT / "docs" / "images" / name, images / name)
    for name in ("LICENSE_PYTHON.txt", "LICENSE.txt", "LICENSE"):
        source = Path(sys.base_prefix) / name
        if source.is_file():
            shutil.copy2(source, app / "LICENSE.Python.txt")
            break
    for name, recursive in PYTHON_METADATA.items():
        for source, destination in copy_metadata(name, recursive=recursive):
            shutil.copytree(
                source, app / "licenses" / "python" / destination, dirs_exist_ok=True
            )
    zip_name = f"{APP_NAME}-v{version}-win-x64"
    return Path(shutil.make_archive(str(staging / zip_name), "zip", staging, APP_NAME))


if __name__ == "__main__":
    main()
