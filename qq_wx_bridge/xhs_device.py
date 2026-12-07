"""MuMu ADB discovery, device checks and Android UI transport.

All ADB calls take a structured argument list; no shell string is assembled.
The UI hierarchy is read through uiautomator2 when available and through
``adb shell uiautomator dump`` as a fallback.
"""

import os
import re
import shutil
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path

from . import xhs_profile
from .sticker_api import StickerApiError

PACKAGE = xhs_profile.PACKAGE
ADB_TIMEOUT = 20
UI_TIMEOUT = 12
POLL_INTERVAL = 0.5
REMOTE_DUMP = "/sdcard/window_dump.xml"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_SERIAL = re.compile(r"^[A-Za-z0-9._:\\-]{1,128}$")
_REMOTE_IMPORT_FILE = re.compile(
    r"^(/sdcard/Pictures/XHSImport_[a-f0-9]{8,32}(?:_[0-9]{4})?)/([0-9]{4}\.(?:png|jpe?g|gif|webp))$"
)
_ENDPOINT = re.compile(r"^(localhost|127\.0\.0\.1|\[::1\]):(\d{1,5})$")
_DATA_LINE = re.compile(r"(?:^|\s)_data=(.*?)(?:\s+\w+=|$)")
_VERSION = re.compile(r"\bversionName=([^\s]+)")
_FOREGROUND = re.compile(
    r"(?:mResumedActivity|topResumedActivity|mCurrentFocus|mFocusedApp)"
    r"[^\n]*?\s([A-Za-z][\w.]*)/([\w.$]+)"
)
_SIZE = re.compile(r"\b(?:Override|Physical) size:\s*(\d+)x(\d+)")
_ROTATION = (
    re.compile(r"SurfaceOrientation:\s*(\d)"),
    re.compile(r"mRotation=ROTATION_(\d+)"),
    re.compile(r"\brotation=(\d)\b"),
)
_COMMON_ENDPOINTS = (
    "127.0.0.1:16384",
    "127.0.0.1:7555",
    "127.0.0.1:21503",
    "127.0.0.1:5555",
)


def _running_mumu_adb_candidates():
    """Find ADB beside a running MuMu process without asking for its path."""
    if os.name != "nt":
        return
    command = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.Name -in @('MuMuNxDevice.exe','MuMuNxMain.exe','MuMuPlayer.exe') } | "
        "ForEach-Object { $_.ExecutablePath }"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", command],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=5, creationflags=CREATE_NO_WINDOW, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return
    for raw in result.stdout.splitlines():
        executable = Path(raw.strip())
        if not raw.strip():
            continue
        parent = executable.parent
        candidates = (
            parent / "shell" / "adb.exe",
            parent.parent / "shell" / "adb.exe",
            parent.parent / "nx_device" / parent.name / "shell" / "adb.exe",
            parent.parent / "nx_main" / "adb.exe",
        )
        for candidate in candidates:
            yield candidate


def _windows_candidates():
    roots = []
    for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA", "PROGRAMDATA"):
        value = os.environ.get(name)
        if value:
            roots.append(Path(value))
    relative = (
        ("Netease", "MuMuPlayer-12.0", "shell", "adb.exe"),
        ("Netease", "MuMuPlayer-12.0", "nx_device", "12.0", "shell", "adb.exe"),
        ("Netease", "MuMuPlayerGlobal-12.0", "shell", "adb.exe"),
        ("Netease", "MuMuPlayer", "shell", "adb.exe"),
        ("Netease", "MuMu Player 6", "shell", "adb.exe"),
        ("MuMuPlayer-12.0", "shell", "adb.exe"),
    )
    for root in roots:
        for parts in relative:
            yield root.joinpath(*parts)


def find_adb(explicit=None):
    """Return an explicit adb.exe or the first common MuMu/PATH candidate."""
    if explicit is not None and explicit != "":
        if not isinstance(explicit, str) or len(explicit) > 4096:
            raise StickerApiError("xhs_adb_not_found")
        path = Path(explicit).expanduser().resolve()
        if not path.is_file():
            raise StickerApiError("xhs_adb_not_found")
        return str(path)
    found = shutil.which("adb")
    if found:
        path = Path(found).resolve()
        if path.is_file():
            return str(path)
    if os.name == "nt":
        for path in (*_windows_candidates(), *_running_mumu_adb_candidates()):
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if resolved.is_file():
                return str(resolved)
    raise StickerApiError("xhs_adb_not_found")


def validate_serial(serial):
    if not isinstance(serial, str) or not _SERIAL.fullmatch(serial):
        raise StickerApiError("xhs_device_required")
    return serial


def validate_endpoint(endpoint):
    """Only a local TCP endpoint is accepted; never a remote host."""
    if endpoint is None:
        return ""
    if not isinstance(endpoint, str) or len(endpoint) > 128:
        raise StickerApiError("xhs_endpoint_invalid")
    endpoint = endpoint.strip()
    if not endpoint:
        return ""
    match = _ENDPOINT.fullmatch(endpoint)
    if match is None:
        raise StickerApiError("xhs_endpoint_invalid")
    port = int(match.group(2))
    if not 1 <= port <= 65535:
        raise StickerApiError("xhs_endpoint_invalid")
    return f"{match.group(1)}:{port}"


def _run(adb_path, args, *, serial=None, timeout=ADB_TIMEOUT, allow_failure=False):
    command = [str(adb_path)]
    if serial is not None:
        command.extend(("-s", validate_serial(serial)))
    command.extend(str(arg) for arg in args)
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise StickerApiError("xhs_adb_failed") from None
    if result.returncode != 0 and not allow_failure:
        raise StickerApiError("xhs_adb_failed")
    return result.stdout


def _run_bytes(adb_path, args, *, serial=None, timeout=ADB_TIMEOUT):
    command = [str(adb_path)]
    if serial is not None:
        command.extend(("-s", validate_serial(serial)))
    command.extend(str(arg) for arg in args)
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise StickerApiError("xhs_adb_failed") from None
    if result.returncode != 0:
        raise StickerApiError("xhs_adb_failed")
    return result.stdout


def parse_devices(output):
    """Parse ``adb devices -l`` without losing offline/unauthorized devices."""
    devices = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        if not _SERIAL.fullmatch(serial):
            continue
        rest = parts[1:]
        if len(rest) >= 2 and rest[0] == "no" and rest[1] == "permissions":
            state = "no permissions"
            rest = rest[2:]
        else:
            state = rest[0]
            rest = rest[1:]
        item = {"serial": serial, "state": state}
        for token in rest:
            if ":" not in token:
                continue
            name, value = token.split(":", 1)
            if name:
                item[name] = value
        devices.append(item)
    return devices


def list_devices(adb_path):
    return parse_devices(_run(adb_path, ("devices", "-l")))


def connect_endpoint(adb_path, endpoint):
    endpoint = validate_endpoint(endpoint)
    if not endpoint:
        return ""
    _run(adb_path, ("connect", endpoint))
    return endpoint


def discover_devices(adb_path, endpoint="", *, connect_common=True):
    """List devices; optionally probe common MuMu localhost endpoints."""
    endpoint = validate_endpoint(endpoint)
    used = ""
    if endpoint:
        try:
            used = connect_endpoint(adb_path, endpoint)
        except StickerApiError:
            raise StickerApiError("xhs_device_offline") from None
        return list_devices(adb_path), used
    devices = list_devices(adb_path)
    if devices or not connect_common:
        return devices, used
    for candidate in _COMMON_ENDPOINTS:
        try:
            connect_endpoint(adb_path, candidate)
        except StickerApiError:
            continue
        devices = list_devices(adb_path)
        if devices:
            return devices, candidate
    return devices, used


def parse_package_version(output):
    match = _VERSION.search(output)
    return match.group(1) if match else None


def parse_foreground(output):
    if not isinstance(output, str):
        return None
    match = _FOREGROUND.search(output)
    if match is None:
        return None
    return {"package": match.group(1), "activity": match.group(2)}


def parse_wm_size(output):
    """Prefer an explicit override size over the physical panel size."""
    override = None
    physical = None
    for match in _SIZE.finditer(output):
        size = (int(match.group(1)), int(match.group(2)))
        if match.group(0).lstrip().startswith("Override"):
            override = size
        else:
            physical = size
    return override or physical


def parse_rotation(output):
    if not isinstance(output, str):
        return None
    for pattern in _ROTATION:
        match = pattern.search(output)
        if match:
            return int(match.group(1))
    return None


def _device_or_fail(adb_path, serial, endpoint=""):
    validate_serial(serial)
    devices, _ = discover_devices(adb_path, endpoint, connect_common=False)
    for item in devices:
        if item["serial"] == serial:
            if item["state"] != "device":
                raise StickerApiError("xhs_device_offline")
            return item
    raise StickerApiError("xhs_device_offline")


def inspect_device(adb_path, serial, endpoint=""):
    """Read package version, foreground activity and display geometry."""
    device = _device_or_fail(adb_path, serial, endpoint)
    package = _run(adb_path, ("shell", "dumpsys", "package", PACKAGE), serial=serial)
    if "Unable to find package" in package or "Package [" not in package:
        raise StickerApiError("xhs_app_not_installed")
    version = parse_package_version(package)
    if not version:
        raise StickerApiError("xhs_app_not_installed")
    activity = parse_foreground(
        _run(adb_path, ("shell", "dumpsys", "activity", "activities"),
             serial=serial, allow_failure=True)
    )
    size = parse_wm_size(_run(adb_path, ("shell", "wm", "size"), serial=serial))
    if size is None:
        raise StickerApiError("xhs_display_unknown")
    rotation = parse_rotation(
        _run(adb_path, ("shell", "dumpsys", "input"),
             serial=serial, allow_failure=True)
    )
    width, height = size
    return {
        "serial": serial,
        "state": device["state"],
        "model": device.get("model", ""),
        "product": device.get("product", ""),
        "transport_id": device.get("transport_id", ""),
        "package": PACKAGE,
        "version": version,
        "foreground_package": activity["package"] if activity else "",
        "foreground_activity": activity["activity"] if activity else "",
        "width": width,
        "height": height,
        "rotation": rotation,
        "landscape": width > height and rotation not in (0, 2),
    }


def require_runtime(status, *, require_foreground=True):
    """Reject a device whose app/version/orientation cannot be automated."""
    xhs_profile.require_profile(
        status.get("version"), (status.get("width"), status.get("height")),
        status.get("rotation"),
    )
    if require_foreground and status.get("foreground_package") != PACKAGE:
        raise StickerApiError("xhs_app_not_running")
    return status


def check_runtime(adb_path, serial, *, endpoint="", require_foreground=True):
    """Cheap binding check used between items."""
    device = _device_or_fail(adb_path, serial, endpoint)
    activity = parse_foreground(
        _run(adb_path, ("shell", "dumpsys", "activity", "activities"),
             serial=serial, allow_failure=True)
    )
    if require_foreground and (
        activity is None or activity["package"] != PACKAGE
    ):
        raise StickerApiError("xhs_app_not_running")
    return {
        "serial": device["serial"],
        "state": device["state"],
        "foreground_package": activity["package"] if activity else "",
        "foreground_activity": activity["activity"] if activity else "",
    }


def dump_hierarchy(adb_path, serial, *, timeout=UI_TIMEOUT):
    _run(adb_path, ("shell", "uiautomator", "dump", REMOTE_DUMP),
         serial=serial, timeout=timeout)
    xml = _run(adb_path, ("exec-out", "cat", REMOTE_DUMP),
               serial=serial, timeout=timeout)
    if "<hierarchy" not in xml:
        raise StickerApiError("xhs_page_mismatch")
    return xml


def screencap(adb_path, serial, *, timeout=UI_TIMEOUT):
    data = _run_bytes(adb_path, ("exec-out", "screencap", "-p"),
                      serial=serial, timeout=timeout)
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise StickerApiError("xhs_plus_screenshot_invalid")
    return data


def push(adb_path, serial, local, remote):
    local = Path(local)
    match = _REMOTE_IMPORT_FILE.fullmatch(remote) if isinstance(remote, str) else None
    if match is None:
        raise StickerApiError("xhs_staging_invalid")
    if local.resolve() != local or not local.is_file():
        raise StickerApiError("batch_file_changed")
    _run(adb_path, ("shell", "mkdir", "-p", match.group(1)), serial=serial)
    _run(adb_path, ("push", str(local), remote), serial=serial)


def scan_media(adb_path, serial, remote_paths):
    for path in remote_paths:
        match = _REMOTE_IMPORT_FILE.fullmatch(path) if isinstance(path, str) else None
        if match is None:
            raise StickerApiError("xhs_staging_invalid")
        _run(
            adb_path,
            (
                "shell", "am", "broadcast",
                "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
                "-d", f"file://{path}",
            ),
            serial=serial,
            allow_failure=True,
        )
    missing = set(remote_paths) - indexed_media(adb_path, serial)
    for path in sorted(missing):
        name = Path(path).name
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".gif": "image/gif", ".webp": "image/webp"}[Path(name).suffix.lower()]
        normalized = "/storage/emulated/0" + path.removeprefix("/sdcard")
        _run(
            adb_path,
            ("shell", "content", "insert", "--uri", "content://media/external/images/media",
             "--bind", f"_data:s:{normalized}", "--bind", f"mime_type:s:{mime}",
             "--bind", f"_display_name:s:{name}"),
            serial=serial,
            allow_failure=True,
        )


def _normalize_media_path(value):
    value = value.strip().strip('"')
    if value.startswith("file://"):
        value = value[7:]
    for prefix in ("/storage/emulated/0", "/storage/self/primary", "/sdcard"):
        if value == prefix or value.startswith(prefix + "/"):
            return "/sdcard" + value[len(prefix):]
    return value


def parse_media_paths(output):
    paths = set()
    for raw in output.splitlines():
        match = _DATA_LINE.search(raw)
        if match:
            paths.add(_normalize_media_path(match.group(1)))
        elif "_data=" in raw:
            value = raw.split("_data=", 1)[1].split()[0]
            paths.add(_normalize_media_path(value))
    return paths


def indexed_media(adb_path, serial):
    """Return shared-storage image paths visible through Android MediaStore."""
    output = _run(
        adb_path,
        ("shell", "content", "query", "--uri", "content://media/external/images/media",
         "--projection", "_id:_data"),
        serial=serial,
        allow_failure=True,
    )
    return parse_media_paths(output)


def pull_media(adb_path, serial, remote, local):
    """Copy one shared-storage image to a caller-owned local path."""
    normalized = _normalize_media_path(remote)
    if not (normalized.startswith("/sdcard/DCIM/") or normalized.startswith("/sdcard/Pictures/")):
        raise StickerApiError("xhs_export_path_invalid")
    destination = Path(local).resolve()
    if destination.exists() or destination.parent.resolve() != destination.parent:
        raise StickerApiError("xhs_export_path_invalid")
    _run(adb_path, ("pull", normalized, str(destination)), serial=serial, timeout=90)
    if not destination.is_file() or destination.stat().st_size > 20 * 1024 * 1024:
        destination.unlink(missing_ok=True)
        raise StickerApiError("xhs_sticker_unavailable")
    return destination


def visible_media(adb_path, serial, remote_paths):
    """Ask the MediaStore provider which staged paths are indexed."""
    wanted = {_normalize_media_path(path) for path in remote_paths}
    found = set()
    for uri in (
        "content://media/external/images/media",
        "content://media/external/file",
    ):
        output = _run(
            adb_path,
            ("shell", "content", "query", "--uri", uri, "--projection", "_data"),
            serial=serial,
            allow_failure=True,
        )
        found.update(parse_media_paths(output))
        if wanted <= found:
            break
    return wanted <= found


class XhsTransport:
    """Device operations used by the import engine.

    uiautomator2 provides the hierarchy and taps; direct ADB keeps staging and
    MediaStore checks possible when the agent is unavailable.
    """

    def __init__(self, adb_path, serial, *, automator=None):
        self.adb_path = str(adb_path)
        self.serial = validate_serial(serial)
        self._automator = automator

    def _automation(self):
        if self._automator is None:
            os.environ.setdefault("ADBUTILS_ADB_PATH", self.adb_path)
            try:
                import uiautomator2
            except ImportError:
                raise StickerApiError("xhs_automation_unavailable") from None
            try:
                self._automator = uiautomator2.connect(self.serial)
            except Exception:
                raise StickerApiError("xhs_automation_unavailable") from None
        return self._automator

    def dump_xml(self):
        try:
            xml = self._automation().dump_hierarchy()
        except Exception:
            xml = ""
        if isinstance(xml, str) and "<hierarchy" in xml:
            return xml
        return dump_hierarchy(self.adb_path, self.serial)

    def screenshot(self):
        try:
            image = self._automation().screenshot()
            with BytesIO() as output:
                image.save(output, format="PNG")
                return output.getvalue()
        except Exception:
            return screencap(self.adb_path, self.serial)

    def click(self, item):
        # A literal tap is sent once.  Falling back after an exception could
        # submit the same button twice, so a failed tap is reported as unknown.
        x, y = xhs_profile.click_point(item)
        try:
            _run(self.adb_path, ("shell", "input", "tap", str(x), str(y)),
                 serial=self.serial)
        except StickerApiError:
            raise StickerApiError("xhs_page_mismatch") from None

    def push(self, local, remote):
        push(self.adb_path, self.serial, local, remote)

    def scan(self, remote_paths):
        scan_media(self.adb_path, self.serial, remote_paths)

    def confirm_visible(self, remote_paths):
        return visible_media(self.adb_path, self.serial, remote_paths)

    def collect(self, paths):
        return visible_media(self.adb_path, self.serial, paths)

    def close(self):
        self._automator = None
