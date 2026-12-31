"""Prepare Windows prerequisites before importing the desktop renderer."""

import ctypes
import subprocess
import sys
from pathlib import Path

from . import __version__

WEBVIEW2_INSTALLER = "MicrosoftEdgeWebview2Setup.exe"
_WEBVIEW2_KEY = r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def webview2_installed():
    import winreg

    locations = (
        (winreg.HKEY_CURRENT_USER, winreg.KEY_READ),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_32KEY),
    )
    for hive, access in locations:
        try:
            with winreg.OpenKey(hive, _WEBVIEW2_KEY, 0, access) as key:
                value, kind = winreg.QueryValueEx(key, "pv")
            if kind == winreg.REG_SZ:
                parts = value.split(".")
                if len(parts) == 4 and all(part.isdecimal() for part in parts):
                    if any(int(part) for part in parts):
                        return True
        except OSError:
            continue
    return False


def _install_webview2(installer):
    # Windows child processes inherit PyInstaller's DLL search directory.
    set_dll_directory = ctypes.windll.kernel32.SetDllDirectoryW
    set_dll_directory(None)
    try:
        result = subprocess.run([str(installer), "/install"], timeout=600, check=False)
        return f"0x{result.returncode & 0xFFFFFFFF:08X}"
    except subprocess.TimeoutExpired:
        return "setup_timeout"
    except OSError as exc:
        return f"os_{exc.winerror}" if getattr(exc, "winerror", None) else "setup_failed"
    finally:
        set_dll_directory(str(installer.parent))


def _setup_error(message, code):
    ctypes.windll.user32.MessageBoxW(
        None, f"{message}\n\nv{__version__} · {code}", "StickerCarry", 0x10
    )
    return 1


def ensure_webview2():
    if webview2_installed():
        return True
    bundle = getattr(sys, "_MEIPASS", None)
    installer = Path(bundle) / WEBVIEW2_INSTALLER if bundle else None
    if not installer or not installer.is_file():
        _setup_error("缺少 WebView2 安装组件，请重新解压完整的 Windows 包。", "S10")
        return False
    result = _install_webview2(installer)
    if webview2_installed():
        return True
    code = {"setup_timeout": "S11", "os_5": "S12", "0x80004005": "S13", "0x00000000": "S14"}
    _setup_error("WebView2 安装未完成，请检查网络和安装权限。", code.get(result, "S15"))
    return False
