"""Windows 桌面窗口与 Python 桥接。"""

import base64
import io
import json
import os
import re
import shutil
import sys
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from time import monotonic
from urllib.parse import urlsplit
from zipfile import ZipFile

from PIL import Image, ImageOps

from . import (
    douyin_import, douyin_source, external_source, media, qq_bridge, qq_source, telegram_source,
    telegram_stickers, wechat_source, xhs_device, xhs_import, xhs_profile,
)
from .qq_bridge import QQBridge
from .pipeline import Pipeline
from .sticker_api import (
    MAX_SOURCE_BYTES,
    StickerApiError,
    make_client,
    registration_lock,
)
from .windows_setup import ensure_webview2

_ACTIVE_LOGIN = {
    "starting",
    "queued",
    "resuming",
    "awaiting_scan",
    "awaiting_approval",
    "authenticating",
    "reconnecting",
}
_EXPORT_PLATFORMS = {"qq": "QQ", "wechat": "微信"}
_EXTERNAL_DIR = "外部来源"


class Desktop:
    def __init__(self, args):
        """读取本机目录和任务配置。"""
        self._args = args
        self._pipeline = Pipeline(Path(args.work_dir).resolve())
        self._settings = self._pipeline.work_dir / "library.json"
        exports = Path(args.exports)
        self._default = exports.parent.resolve() / exports.name
        self._export_root = None
        self._export_accounts = {}
        self._wechat_slot = self._pipeline.work_dir / "wechat-account.json"
        self._folders = []
        legacy_default = (
            Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
            / "QQ-WX-Bridge"
            / "导出"
        ).resolve()
        try:
            saved = json.loads(self._settings.read_text(encoding="utf-8"))
            legacy = "local_folders" not in saved
            for item in saved.get("local_folders", saved.get("folders", [])):
                path = Path(item)
                if path.is_absolute():
                    path = path.resolve()
                    if legacy and path in (self._default, legacy_default):
                        continue
                    if path not in self._folders:
                        self._folders.append(path)
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        self._client = None
        self._login_path = None
        self._client_lock = threading.Lock()
        self._window = None
        self._douyin_window = None
        self._douyin_lock = threading.Lock()
        self._douyin_cookie = ""
        self._douyin_account = ""
        self._douyin_import_window = None
        self._douyin_batch = []
        self._douyin_baseline = None
        self._xhs_device_lock = threading.Lock()
        self._xhs_device_settings = self._pipeline.work_dir / "xhs-device.json"
        self._xhs_config = {
            "adb_path": "", "endpoint": "", "serial": "", "account_label": "",
        }
        self._xhs_target = None
        self._xhs_export_state = None
        self._load_xhs_config()
        state = (
            Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
            / "QQ-WX-Bridge"
            / "qq-embedded"
        )
        app_dir = (
            Path(sys.executable).parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent.parent
        )
        runtime = args.qq_runtime_dir or app_dir / "runtime" / "qq"
        self._qq_bridge = QQBridge(runtime, state)
        self._files = {
            "wechat": {}, "qq": {}, "telegram": {}, "douyin": {},
            "xiaohongshu": {},
        }
        self._favorites = {}
        self._favorite_previews = {}
        self._lock = threading.Lock()
        self._login_lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._active = None
        self._worker = None
        self._closing = False
        self._status = {"running": False}
        self._stop = threading.Event()

    @contextmanager
    def _export_session(self):
        """清理本次运行创建的导出区，保留同名目录中的旧数据。"""
        try:
            self._default.mkdir(parents=True)
            root = self._default
        except FileExistsError:
            if self._default.resolve() != self._default or not self._default.is_dir():
                raise OSError(f"无法创建导出目录：{self._default}") from None
            root = Path(mkdtemp(prefix="本次导出-", dir=self._default))
        identity = root.stat()
        self._export_root = root
        try:
            yield
        finally:
            with self._lock:
                self._closing = True
                self._stop.set()
                worker = self._worker
            if worker is not None:
                worker.join()
            with self._scan_lock:
                self._export_root = None
                if (
                    root.exists()
                    and root.resolve() == root
                    and os.path.samestat(identity, root.stat())
                ):
                    shutil.rmtree(root)

    def _get_client(self):
        """在桌面会话中复用同一个微信核心。"""
        with self._client_lock:
            if self._client is None:
                args = self._args
                if self._wechat_slot.is_file():
                    account = json.loads(self._wechat_slot.read_text(encoding="utf-8"))
                    args = type(args)(**{**vars(args), "account": account})
                client = make_client(args)
                namespace = sha256(client.journal_namespace.encode()).hexdigest()
                name = f"login-embedded-{namespace}.json"
                self._login_path = self._pipeline.work_dir / name
                self._client = client
            return self._client

    def _load_login(self, client):
        """读取上次的登录操作，便于窗口重开后继续扫码。"""
        try:
            data = json.loads(self._login_path.read_text(encoding="utf-8"))
            key = client._id({"id": data["key"]})
            attempt = (
                client._id({"id": data["attempt"]}) if data.get("attempt") else None
            )
            return key, attempt
        except (OSError, ValueError, KeyError, TypeError, StickerApiError):
            return None, None

    def _save_login(self, key, attempt=None):
        """只保存操作编号和幂等键。"""
        temporary = self._login_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"key": key, "attempt": attempt}), encoding="utf-8"
        )
        temporary.replace(self._login_path)

    @staticmethod
    def _wechat_connection(client):
        account = client._request("GET", "")
        if account.get("authenticated") is True:
            username = account.get("ownUsername")
            return (
                {"state": "succeeded", "account": username}
                if username
                else {"state": "succeeded"}
            )
        if account.get("connection") == "reconnecting":
            return {"state": "reconnecting"}
        return {"state": "idle"}

    def _login_state(self, client, attempt):
        """返回实时连接状态，或活动登录操作的进度。"""
        session = self._wechat_connection(client)
        if session["state"] != "idle" or not attempt:
            return session
        try:
            operation = client._request("GET", f"/login-attempts/{attempt}")
        except StickerApiError as error:
            if str(error) == "http_404":
                return {"state": "expired"}
            raise
        result = operation.get("result") or {}
        generation = result.get("qrGeneration")
        state = {"state": operation.get("state"), "code": result.get("code")}
        if state["state"] == "succeeded":
            session = self._wechat_connection(client)
            if session["state"] == "idle":
                return {"state": "needs_login"}
            return session
        if result.get("qrAvailable") and type(generation) is int:
            state["qr"] = generation
        return state

    def login(self, start=False, known_qr=None, refresh=False):
        """串行处理微信登录和二维码读取。"""
        with self._login_lock:
            return self._poll_login(start, known_qr, refresh)

    def _poll_login(self, start, known_qr, refresh):
        """开始新登录操作，或轮询已有登录。"""
        try:
            client = self._get_client()
            key, attempt = self._load_login(client)
            state = self._login_state(client, attempt)
            if refresh and state["state"] == "awaiting_scan":
                cancelled = client._request("DELETE", f"/login-attempts/{attempt}")
                state = {"state": cancelled["state"]}
            if start and state["state"] not in _ACTIVE_LOGIN | {"succeeded"}:
                if attempt or not key:
                    key = f"qqwx-desktop-{uuid.uuid4()}"
                    self._save_login(key)
                operation = client._request(
                    "POST",
                    "/login-attempts",
                    payload={"strategy": "qr", "timeoutSeconds": 900},
                    key=key,
                )
                self._save_login(key, client._id(operation))
                return {"state": "starting"}
            generation = state.get("qr")
            if generation is not None and state["state"] in {
                "awaiting_scan",
                "awaiting_approval",
            }:
                version = f"{attempt}/{generation}"
                state["qr"] = version
                if version != known_qr:
                    try:
                        png = client._request(
                            "GET",
                            f"/login-attempts/{attempt}/qr?generation={generation}",
                            max_bytes=1024 * 1024,
                        )
                    except StickerApiError as error:
                        if str(error) == "http_409":
                            return {"state": "starting"}
                        raise
                    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                        raise StickerApiError("invalid_login_qr")
                    state["image"] = "data:image/png;base64," + base64.b64encode(
                        png
                    ).decode("ascii")
            return state
        except StickerApiError as error:
            if str(error) == "operation_in_progress":
                return {"state": "retrying_start"}
            return {"state": "error", "code": str(error)}
        except OSError:
            return {"state": "error", "code": "work_dir_error"}

    def _save_folders(self):
        """只持久化用户添加的本地目录。"""
        self._settings.parent.mkdir(parents=True, exist_ok=True)
        data = {"local_folders": [str(path) for path in self._folders]}
        temp = self._settings.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temp.replace(self._settings)

    def _load_xhs_config(self):
        """Remember the chosen adb/endpoint without binding a device at boot."""
        try:
            saved = json.loads(
                self._xhs_device_settings.read_text(encoding="utf-8")
            )
        except (OSError, ValueError, AttributeError, TypeError):
            return
        if not isinstance(saved, dict):
            return
        for key in self._xhs_config:
            value = saved.get(key)
            if isinstance(value, str) and len(value) <= 4096:
                self._xhs_config[key] = value

    def _save_xhs_config(self):
        self._xhs_device_settings.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._xhs_device_settings.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self._xhs_config, ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(self._xhs_device_settings)

    def _xhs_target_snapshot(self):
        with self._xhs_device_lock:
            return dict(self._xhs_target) if self._xhs_target else None

    def choose_folder(self):
        """通过原生窗口添加本地图片目录。"""
        import webview

        selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not selected:
            return {"cancelled": True}
        path = Path(selected[0]).resolve()
        with self._lock:
            if self._export_root is not None and path.is_relative_to(self._export_root):
                return {"ok": True, "path": str(path)}
            if path not in self._folders:
                self._folders.append(path)
            self._save_folders()
        return {"ok": True, "path": str(path)}

    def open_douyin_login(self, switch_account=False):
        """打开抖音登录窗口；切换账号时清除本地抖音登录 Cookie。"""
        import webview

        with self._douyin_lock:
            window = self._douyin_window
            if window is not None and not window.events.closed.is_set():
                if switch_account:
                    self._douyin_cookie = self._douyin_account = ""
                    window.clear_cookies()
                    window.load_url("https://www.douyin.com/")
                window.show()
                return {"ok": True}
            self._douyin_window = None
            self._douyin_cookie = self._douyin_account = ""
            self._douyin_window = webview.create_window(
                "登录抖音 · www.douyin.com",
                url="https://www.douyin.com/",
                width=980,
                height=760,
                min_size=(720, 560),
            )
            if self._douyin_window is None:
                return {"ok": False, "error": "douyin_login_window_missing"}
            return {"ok": True}

    def _close_douyin_window(self, *, clear_cookies=False):
        window = self._douyin_window
        if window is None or window.events.closed.is_set():
            self._douyin_window = None
            return
        try:
            if clear_cookies:
                window.clear_cookies()
        except Exception:
            pass
        try:
            window.destroy()
        except Exception:
            pass

    def cancel_douyin_login(self):
        """关闭当前登录页，保留已确认的导出会话。"""
        with self._douyin_lock:
            self._close_douyin_window(clear_cookies=True)
            if self._douyin_window is not None:
                try:
                    self._douyin_window.hide()
                except Exception:
                    pass

    @staticmethod
    def _douyin_window_cookie(window):
        if window is None or window.events.closed.is_set() or not window.events.loaded.is_set():
            return ""
        try:
            url = urlsplit(str(window.get_current_url() or ""))
            if url.scheme != "https" or url.hostname != "www.douyin.com" or url.port not in (None, 443):
                return ""
            cookies = window.get_cookies() or []
        except Exception:
            return ""
        values = {}
        for cookie in cookies:
            for name, morsel in cookie.items():
                domain = morsel["domain"].lstrip(".").lower()
                if domain in {"douyin.com", "www.douyin.com"}:
                    values[name] = morsel.coded_value
        if not (values.get("sessionid") or values.get("sessionid_ss")):
            return ""
        return "; ".join(f"{name}={value}" for name, value in values.items())

    def douyin_login_status(self):
        """确认网页登录成功后关闭窗口，只向前端返回状态。"""
        with self._douyin_lock:
            if self._douyin_cookie:
                return {"state": "ready", "account": self._douyin_account}
            window = self._douyin_window
            if window is None or window.events.closed.is_set():
                self._douyin_window = None
                return {"state": "idle"}
            cookie_header = self._douyin_window_cookie(window)
        if not cookie_header:
            return {"state": "waiting"}
        try:
            account_id = douyin_source.account_id(cookie_header)
        except StickerApiError:
            return {"state": "waiting"}
        with self._douyin_lock:
            if window is not self._douyin_window or window.events.closed.is_set():
                return {"state": "idle"}
            try:
                window.clear_cookies()
                window.hide()
            except Exception:
                pass
            self._douyin_cookie = cookie_header
            self._douyin_account = sha256(account_id.encode()).hexdigest()[:12]
            return {"state": "ready", "account": self._douyin_account}

    def start_douyin_collection(self):
        """使用已确认的本机抖音会话启动收藏导出。"""
        with self._douyin_lock:
            cookie = self._douyin_cookie
            account = self._douyin_account
        if not cookie:
            return {"ok": False, "error": "douyin_login_required"}
        return self._import_external("douyin", "collection", cookie, account=account)

    def open_douyin_import(self):
        """Keep the official sign-in window available for collection verification."""
        import webview

        with self._douyin_lock:
            window = self._douyin_import_window
            if window is not None and not window.events.closed.is_set():
                window.show()
            else:
                self._douyin_import_window = webview.create_window(
                    "抖音 · 登录以核验收藏", url="https://www.douyin.com/",
                    width=1050, height=780, min_size=(720, 560),
                )
            if self._douyin_import_window is None:
                return {"ok": False, "error": "douyin_login_window_missing"}
        return {"ok": True}

    def prepare_douyin_import(self, ids):
        """Copy selected originals to a user-owned folder. None generates test media."""
        import webview

        paths = None
        if ids is not None:
            if not isinstance(ids, list) or not ids or any(not isinstance(key, str) for key in ids):
                return {"ok": False, "error": "请重新选择表情"}
            with self._lock:
                files = self._files["douyin"]
                if any(key not in files for key in ids):
                    return {"ok": False, "error": "请重新选择表情"}
                if any(files[key].get("archive_only") for key in ids):
                    return {"ok": False, "error": "telegram_sticker_unsupported"}
                paths = [files[key]["path"] for key in dict.fromkeys(ids)]
        selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not selected:
            return {"cancelled": True}
        parent = Path(selected[0]).resolve()
        if (not parent.is_dir() or (self._export_root is not None and parent.is_relative_to(self._export_root))
                or parent.is_relative_to(self._pipeline.work_dir)):
            return {"ok": False, "error": "douyin_prepare_folder_invalid"}

        def run():
            result = douyin_import.prepare(
                parent, paths, should_stop=self._stop.is_set, on_progress=self._progress,
            )
            with self._douyin_lock:
                if result["ok"]:
                    self._douyin_batch = result["entries"]
                    self._douyin_baseline = None
            return result

        return self._start("douyin_prepare", len(paths) if paths is not None else 2, run)

    def check_douyin_import(self, before):
        """Read the personal sticker panel before and after the user's addition."""
        if type(before) is not bool:
            return {"ok": False, "error": "source_invalid"}

        def read_account():
            with self._douyin_lock:
                cookie = self._douyin_window_cookie(self._douyin_import_window)
            if not cookie:
                raise StickerApiError("douyin_login_required")
            identity = douyin_source.account_id(cookie)
            return cookie, sha256(identity.encode()).hexdigest()[:12]

        def run():
            with self._douyin_lock:
                entries = self._douyin_batch
                baseline = self._douyin_baseline
            if not entries or (not before and baseline is None):
                raise StickerApiError("douyin_baseline_required")
            cookie, account = read_account()
            if before:
                refs = douyin_source.collection_refs(cookie, should_stop=self._stop.is_set)
                known = {identifier for identifier, _ in refs if identifier}
                result = {"ok": True, "account": account}
            else:
                baseline_account, known = baseline
                if baseline_account != account:
                    raise StickerApiError("target_account_changed")
                result = douyin_import.verify(
                    cookie, known, entries, should_stop=self._stop.is_set, on_progress=self._progress,
                )
            if self._stop.is_set():
                return {"ok": False, "cancelled": True}
            if read_account()[1] != account:
                raise StickerApiError("target_account_changed")
            if before:
                with self._douyin_lock:
                    self._douyin_baseline = (account, known)
            return result

        return self._start("douyin_baseline" if before else "douyin_verify", 0, run)

    def xhs_device_status(self):
        """Detect MuMu, restoring a saved choice or binding the sole online device."""
        with self._xhs_device_lock:
            config = dict(self._xhs_config)
            selected = dict(self._xhs_target) if self._xhs_target else None
        result = {"ok": True, "config": config, "selected": None, "devices": []}
        try:
            adb = xhs_device.find_adb(config["adb_path"] or None)
            result["adb"] = adb
            devices, endpoint = xhs_device.discover_devices(adb, config["endpoint"])
            result["devices"] = devices
            online = [item["serial"] for item in devices if item["state"] == "device"]
            if selected is not None:
                status = xhs_device.inspect_device(adb, selected["serial"], selected["endpoint"])
                result["selected"] = {**selected, **status}
            else:
                saved = config["serial"]
                serial = saved if saved in online else online[0] if len(online) == 1 else ""
                if serial:
                    label = config["account_label"] if serial == saved else ""
                    bound = self.xhs_select_device(serial, adb, endpoint, label)
                    if not bound["ok"]:
                        raise StickerApiError(bound["error"])
                    result.update(config=bound["config"], selected=bound["selected"])
        except StickerApiError as error:
            result.update(ok=False, error=str(error))
        return result

    def xhs_discover_devices(self, adb_path="", endpoint=""):
        """Auto-detect adb.exe and optionally connect a local TCP endpoint."""
        if not isinstance(adb_path, str) or not isinstance(endpoint, str):
            return {"ok": False, "error": "xhs_endpoint_invalid"}
        try:
            adb = xhs_device.find_adb(adb_path or None)
            endpoint = xhs_device.validate_endpoint(endpoint)
            devices, used = xhs_device.discover_devices(adb, endpoint)
        except StickerApiError as error:
            return {"ok": False, "error": str(error)}
        with self._xhs_device_lock:
            if (adb, used or endpoint) != (self._xhs_config["adb_path"], self._xhs_config["endpoint"]):
                self._xhs_config.update(serial="", account_label="")
            self._xhs_config.update(adb_path=adb, endpoint=used or endpoint)
            self._xhs_target = None
            self._xhs_export_state = None
            self._save_xhs_config()
            config = dict(self._xhs_config)
        return {
            "ok": True,
            "adb": adb,
            "endpoint": used or endpoint,
            "devices": devices,
            "config": config,
            "selected": None,
        }

    def xhs_select_device(self, serial, adb_path="", endpoint="", account_label=""):
        """Bind one explicitly selected serial to the current import target."""
        if not isinstance(serial, str) or not isinstance(account_label, str):
            return {"ok": False, "error": "xhs_device_required"}
        if len(account_label) > 64:
            return {"ok": False, "error": "xhs_account_required"}
        with self._xhs_device_lock:
            config = dict(self._xhs_config)
        try:
            xhs_device.validate_serial(serial)
            adb = xhs_device.find_adb(adb_path or config["adb_path"] or None)
            endpoint = xhs_device.validate_endpoint(endpoint)
            if not endpoint:
                try:
                    endpoint = xhs_device.validate_endpoint(serial)
                except StickerApiError:
                    endpoint = ""
            if endpoint:
                xhs_device.connect_endpoint(adb, endpoint)
            devices, _ = xhs_device.discover_devices(
                adb, endpoint, connect_common=False
            )
            match = [item for item in devices if item["serial"] == serial]
            if not match:
                raise StickerApiError("xhs_device_offline")
            if match[0]["state"] != "device":
                raise StickerApiError("xhs_device_offline")
            status = xhs_device.inspect_device(adb, serial, endpoint)
        except StickerApiError as error:
            return {"ok": False, "error": str(error)}

        try:
            xml = ""
            if status["foreground_package"] == xhs_profile.PACKAGE:
                try:
                    xml = xhs_device.dump_hierarchy(adb, serial)
                except StickerApiError:
                    pass
            identity, source, shown = xhs_profile.account_identity(xml, account_label, device=serial)
        except StickerApiError as error:
            return {"ok": False, "error": str(error)}
        target = {
            **status,
            "adb_path": adb,
            "endpoint": endpoint,
            "account_label": account_label.strip(),
            "account_identity": identity,
            "account_source": source,
            "account_shown": shown,
        }
        with self._xhs_device_lock:
            if (self._xhs_target is None or any(
                target.get(key) != self._xhs_target.get(key)
                for key in ("serial", "adb_path", "endpoint", "account_identity")
            )):
                self._xhs_export_state = None
            self._xhs_target = target
            self._xhs_config.update(
                adb_path=adb, endpoint=endpoint, serial=serial,
                account_label=account_label.strip(),
            )
            self._save_xhs_config()
            config = dict(self._xhs_config)
        return {"ok": True, "selected": target, "devices": devices, "config": config}

    def xhs_identity(self):
        """Read the selected device's app version, foreground package and account."""
        target = self._xhs_target_snapshot()
        if target is None:
            return {"ok": False, "error": "xhs_device_required"}
        try:
            adb = target.get("adb_path") or xhs_device.find_adb()
            status = xhs_device.inspect_device(
                adb, target["serial"], target.get("endpoint", "")
            )
            xml = xhs_device.dump_hierarchy(adb, target["serial"])
            identity, source, shown = xhs_profile.account_identity(
                xml, target.get("account_label", ""), device=target["serial"]
            )
        except StickerApiError as error:
            return {"ok": False, "error": str(error)}
        return {
            "ok": True,
            **status,
            "account": shown,
            "account_identity": identity,
            "account_source": source,
            "account_matches": identity == target.get("account_identity"),
            "app_running": status.get("foreground_package") == xhs_profile.PACKAGE,
        }

    def import_xhs(self, ids):
        """Import selected library items into the bound MuMu Xiaohongshu app."""
        with self._lock:
            files = self._files["xiaohongshu"]
            if not isinstance(ids, list) or not ids or any(
                not isinstance(key, str) for key in ids
            ):
                return {"ok": False, "error": "请重新选择表情"}
            keys = list(dict.fromkeys(ids))
            if any(key not in files for key in keys):
                return {"ok": False, "error": "请重新选择表情"}
            if any(files[key].get("archive_only") for key in keys):
                return {"ok": False, "error": "telegram_sticker_unsupported"}
            paths = [files[key]["path"] for key in keys]
        target = self._xhs_target_snapshot()
        if target is None or not target.get("serial"):
            return {"ok": False, "error": "xhs_device_required"}
        if not target.get("account_identity"):
            return {"ok": False, "error": "xhs_account_required"}
        snapshot = {
            "serial": target["serial"],
            "adb_path": target.get("adb_path", ""),
            "endpoint": target.get("endpoint", ""),
            "account_label": target.get("account_label", ""),
            "account_identity": target.get("account_identity"),
            "account_source": target.get("account_source"),
        }

        def run():
            def require_binding():
                current = self._xhs_target_snapshot()
                if current is None or any(current.get(key) != value for key, value in snapshot.items()):
                    raise StickerApiError("target_device_changed")

            require_binding()
            adb = snapshot["adb_path"] or xhs_device.find_adb()
            status = xhs_device.inspect_device(
                adb, snapshot["serial"], snapshot["endpoint"]
            )
            xhs_profile.require_profile(
                status["version"], (status["width"], status["height"]),
                status.get("rotation"),
            )
            if status.get("foreground_package") != xhs_profile.PACKAGE:
                raise StickerApiError("xhs_app_not_running")
            transport = xhs_device.XhsTransport(adb, snapshot["serial"])
            try:
                expected_account = snapshot["account_identity"] if snapshot["account_source"] == "xml" else None

                def check_account(xml):
                    nonlocal expected_account
                    identity, source, _ = xhs_profile.account_identity(
                        xml, snapshot["account_label"], device=snapshot["serial"]
                    )
                    if source == "xml":
                        if expected_account and identity != expected_account:
                            raise StickerApiError("target_account_changed")
                        expected_account = identity

                check_account(transport.dump_xml())

                def binding_check():
                    require_binding()
                    xhs_device.check_runtime(
                        adb, snapshot["serial"], endpoint=snapshot["endpoint"]
                    )
                    check_account(transport.dump_xml())

                return xhs_import.import_files(
                    transport, paths,
                    parent=self._pipeline.work_dir / "xhs-imports",
                    account_label=snapshot["account_label"],
                    account_identity=expected_account or snapshot["account_identity"],
                    serial=snapshot["serial"],
                    app_version=status["version"],
                    device_status=status,
                    should_stop=self._stop.is_set,
                    on_progress=self._progress,
                    binding_check=binding_check,
                )
            finally:
                transport.close()

        return self._start("xhs_import", len(paths), run)

    def save_xhs_originals(self):
        """Export only files this tool confirmed importing, with a manifest."""
        import webview

        parent = self._pipeline.work_dir / "xhs-imports"
        items = xhs_import.load_confirmed_originals(parent)
        if not items:
            return {"ok": False, "error": "xhs_originals_empty"}
        selected = self._window.create_file_dialog(
            webview.FileDialog.SAVE,
            save_filename="小红书已导入原件.zip",
            file_types=("ZIP 压缩包 (*.zip)",),
        )
        if not selected:
            return {"cancelled": True}
        output = Path(selected[0]).resolve()
        if (
            output.suffix.lower() != ".zip"
            or output.is_relative_to(self._pipeline.work_dir)
            or (self._export_root is not None and output.is_relative_to(self._export_root))
        ):
            return {"ok": False, "error": "xhs_zip_path_invalid"}

        def run():
            with TemporaryDirectory(prefix="xhs-originals-", dir=output.parent) as directory:
                temporary = Path(directory) / "originals.zip"
                with ZipFile(temporary, "w") as archive:
                    manifest = {
                        "schemaVersion": 1,
                        "platform": "xiaohongshu",
                        "kind": "imported_originals",
                        "createdAt": datetime.now(timezone.utc).isoformat(),
                        "items": [],
                    }
                    for item in items:
                        if self._stop.is_set():
                            return {"ok": False, "status": "cancelled"}
                        if item["path"].resolve() != item["path"] or not item["path"].is_file():
                            raise StickerApiError("batch_file_changed")
                        member = f"{item['token']}/{item['name']}"
                        archive.write(item["path"], member)
                        manifest["items"].append({
                            "name": member,
                            "sha256": item["sha256"],
                            "format": item["format"],
                            "frames": item["frames"],
                            "accountLabel": item["accountLabel"],
                            "accountIdentity": item["accountIdentity"],
                            "serial": item["serial"],
                            "status": item["status"],
                        })
                    archive.writestr(
                        "manifest.json",
                        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
                    )
                temporary.replace(output)
            return {"ok": True, "done": len(items), "path": str(output)}

        return self._start("xhs_originals", 0, run)

    def xhs_export_baseline(self):
        """Capture MediaStore before saving stickers from the Android app."""
        target = self._xhs_target_snapshot()
        if target is None:
            return {"ok": False, "error": "xhs_device_required"}
        try:
            adb = target.get("adb_path") or xhs_device.find_adb()
            status = xhs_device.inspect_device(adb, target["serial"], target.get("endpoint", ""))
            xhs_profile.require_profile(status["version"], (status["width"], status["height"]), status.get("rotation"))
            if status.get("foreground_package") != xhs_profile.PACKAGE:
                raise StickerApiError("xhs_app_not_running")
            xhs_profile.XmlPage(xhs_device.dump_hierarchy(adb, target["serial"])).unique(xhs_profile.PANEL)
            before = xhs_device.indexed_media(adb, target["serial"])
        except StickerApiError as error:
            return {"ok": False, "error": str(error)}
        with self._xhs_device_lock:
            self._xhs_export_state = {"serial": target["serial"], "account_identity": target.get("account_identity"),
                "before": before, "adb_path": adb, "endpoint": target.get("endpoint", "")}
        return {"ok": True, "existing": len(before), "account": target.get("account_shown", "")}

    def export_xhs_saved(self):
        """Collect files newly saved to the selected device and write a ZIP."""
        import webview

        with self._xhs_device_lock:
            baseline = getattr(self, "_xhs_export_state", None)
        target = self._xhs_target_snapshot()
        if not baseline or not target:
            return {"ok": False, "error": "xhs_export_baseline_required"}
        if target["serial"] != baseline["serial"]:
            return {"ok": False, "error": "target_device_changed"}
        selected = self._window.create_file_dialog(
            webview.FileDialog.SAVE,
            save_filename="小红书设备表情.zip",
            file_types=("ZIP 压缩包 (*.zip)",),
        )
        if not selected:
            return {"cancelled": True}
        output = Path(selected[0]).resolve()
        if (
            output.suffix.lower() != ".zip"
            or output.is_relative_to(self._pipeline.work_dir)
            or (self._export_root is not None and output.is_relative_to(self._export_root))
        ):
            return {"ok": False, "error": "xhs_zip_path_invalid"}
        try:
            current = xhs_device.indexed_media(baseline["adb_path"], target["serial"])
        except StickerApiError as error:
            return {"ok": False, "error": str(error)}
        candidates = sorted(path for path in current - baseline["before"]
                            if path.startswith(("/sdcard/DCIM/", "/sdcard/Pictures/")))
        if not candidates:
            return {"ok": False, "error": "xhs_export_no_new_media"}
        serial, adb = target["serial"], baseline["adb_path"]

        def run():
            entries, failures, seen = [], [], set()
            with TemporaryDirectory(prefix="xhs-device-", dir=output.parent) as temporary:
                folder = Path(temporary) / "files"
                folder.mkdir()
                for index, remote in enumerate(candidates, 1):
                    if self._stop.is_set():
                        break
                    staging = Path(temporary) / f"{index:04d}.bin"
                    try:
                        xhs_device.pull_media(adb, serial, remote, staging)
                        data = staging.read_bytes()
                        extension = qq_source.image_format(data[:16])
                        if extension not in external_source.IMAGE_EXTENSIONS:
                            raise StickerApiError("source_image_unsupported")
                        digest = sha256(data).hexdigest()
                        if digest in seen:
                            continue
                        seen.add(digest)
                        with Image.open(io.BytesIO(data)) as image:
                            frames = image.n_frames if getattr(image, "is_animated", False) else 1
                            image.verify()
                        name = f"{len(entries) + 1:04d}{extension}"
                        (folder / name).write_bytes(data)
                        entries.append({"order": len(entries) + 1, "name": name, "sourcePath": remote,
                            "sha256": digest, "format": extension[1:], "frames": frames, "size": len(data)})
                    except (OSError, ValueError, Image.DecompressionBombError, StickerApiError) as error:
                        failures.append({"index": index, "sourcePath": remote, "error": str(error)})
                    self._progress(index, len(entries), {"total": len(candidates)})
                manifest = {"schemaVersion": 1, "platform": "xiaohongshu", "kind": "device_saved_media",
                    "serial": serial, "accountIdentity": baseline["account_identity"],
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                    "coverage": "仅含本轮保存到设备相册的新文件，不代表全部收藏",
                    "items": entries, "failures": failures}
                (folder / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                if not entries:
                    raise StickerApiError("xhs_export_no_new_media")
                temporary_zip = Path(temporary) / "export.zip"
                with ZipFile(temporary_zip, "w") as archive:
                    for item in sorted(folder.iterdir()):
                        archive.write(item, item.name)
                temporary_zip.replace(output)
            with self._xhs_device_lock:
                if self._xhs_export_state is baseline:
                    self._xhs_export_state = None
            return {"ok": True, "done": len(entries), "failed": failures, "path": str(output)}

        return self._start("xhs_export", len(candidates), run)

    def import_external(self, source, mode, secret=""):
        """读取外部表情并加入临时表情库。"""
        return self._import_external(source, mode, secret)

    def _import_external(self, source, mode, secret="", *, account=""):
        if (source not in external_source.NAMES
                or mode not in {"files", "folder", "collection", "desktop_packs"}
                or (source == "telegram") != (mode == "desktop_packs")):
            return {"ok": False, "error": "source_invalid"}
        paths = ()
        cookie = ""
        if mode == "collection":
            if source != "douyin" or not isinstance(secret, str) or not secret.strip():
                return {"ok": False, "error": "douyin_login_required"}
            if "\r" in secret or "\n" in secret:
                return {"ok": False, "error": "douyin_login_required"}
            cookie = secret
        elif mode == "desktop_packs":
            if not isinstance(secret, str) or len(secret) > 256:
                return {"ok": False, "error": "telegram_local_data_locked"}
        else:
            import webview

            if mode == "folder":
                selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
            else:
                file_type = "图片和 ZIP (*.png;*.jpg;*.jpeg;*.gif;*.webp;*.zip)"
                selected = self._window.create_file_dialog(
                    webview.FileDialog.OPEN, allow_multiple=True,
                    file_types=(file_type,),
                )
            if not selected:
                return {"cancelled": True}
            paths = tuple(Path(path).resolve() for path in selected)

        return self._collect_external(
            source, paths=paths, cookie=cookie, account=account,
            passcode=secret if mode == "desktop_packs" else "",
        )

    def _collect_external(self, source, *, paths=(), cookie="", account="", passcode=""):
        def run():
            output = self._export_root / _EXTERNAL_DIR / source
            if account and source == "douyin" and cookie:
                output /= f"账号-{account}"
            if source == "telegram":
                output = telegram_source.ordered_destination(output)
            if output.resolve() != output:
                raise StickerApiError("source_write_failed")
            if source == "telegram":
                with self._scan_lock:
                    return telegram_source.export_installed_packs(
                        output, passcode=passcode, should_stop=self._stop.is_set,
                        on_progress=self._progress,
                    )
            result = external_source.collect(
                source, output, paths=paths, cookie=cookie,
                should_stop=self._stop.is_set, on_progress=self._progress,
            )
            return {**result, "folder": str(output)} if result["ok"] else result

        return self._start("external", 0, run)

    def save_telegram_pack(self, folder):
        """将已读取的 Telegram 贴纸另存为 ZIP。"""
        root = self._export_root
        if root is None or not isinstance(folder, str):
            return {"ok": False, "error": "telegram_pack_not_found"}
        source = Path(folder)
        telegram_root = root / _EXTERNAL_DIR / "telegram"
        if source.resolve() != source or not source.is_dir():
            return {"ok": False, "error": "telegram_pack_not_found"}
        if source.parent != telegram_source.ordered_destination(telegram_root):
            return {"ok": False, "error": "telegram_pack_not_found"}
        ordered = next((pack for pack in telegram_source.read_exported_packs(telegram_root)
                        if pack["path"] == source), None)
        if ordered is None:
            return {"ok": False, "error": "telegram_pack_not_found"}

        members = [(path, f"{ordered['positions'][path.name]:05}-{path.name}")
                   for path in ordered["images"]]
        if not members:
            return {"ok": False, "error": "telegram_pack_no_files"}
        return self._save_sticker_zip("save_telegram_pack", f"{source.name}.zip", members,
                                      "telegram_zip_path_invalid")

    def _save_sticker_zip(self, kind, filename, members, invalid_path):
        import webview

        selected = self._window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=filename,
            file_types=("ZIP 压缩包 (*.zip)",),
        )
        if not selected:
            return {"cancelled": True}
        output = Path(selected[0]).resolve()
        if output.suffix.lower() != ".zip" or output.is_relative_to(self._export_root):
            return {"ok": False, "error": invalid_path}

        def run():
            with TemporaryDirectory(prefix="stickers-", dir=output.parent) as directory:
                temporary = Path(directory) / "pack.zip"
                with ZipFile(temporary, "w") as archive:
                    for member, name in members:
                        if self._stop.is_set():
                            return {"ok": False, "status": "cancelled"}
                        if member.resolve() != member or not member.is_file():
                            raise StickerApiError("batch_file_changed")
                        archive.write(member, name)
                temporary.replace(output)
            return {"ok": True, "done": len(members), "path": str(output)}

        return self._start(kind, 0, run)

    def login_qq(self, start=False, known_qr=None):
        try:
            return self._qq_bridge.login(start, known_qr)
        except (OSError, StickerApiError) as error:
            code = (
                str(error) if isinstance(error, StickerApiError) else "qq_runtime_error"
            )
            return {"state": "error", "code": code}

    def connection(self, platform):
        """读取会话状态，后台轮询不启动扫码也不返回二维码。"""
        if platform not in _EXPORT_PLATFORMS:
            raise ValueError("invalid_target")
        try:
            if platform == "qq":
                return self._qq_bridge.connection()
            return self._wechat_connection(self._get_client())
        except StickerApiError as error:
            return {"state": "error", "code": str(error)}
        except OSError:
            code = "qq_runtime_error" if platform == "qq" else "work_dir_error"
            return {"state": "error", "code": code}

    def logout(self, platform):
        if platform not in _EXPORT_PLATFORMS:
            raise ValueError("invalid_target")
        try:
            with self._lock:
                if self._active:
                    raise StickerApiError("task_running")
                if platform == "qq":
                    self._qq_bridge.logout()
                else:
                    with self._login_lock:
                        client = self._get_client()
                        client._request("POST", "/auth/logout-local")
                        # A profile remains bound to its original WeChat identity.
                        temporary = self._wechat_slot.with_suffix(".tmp")
                        temporary.write_text(
                            json.dumps(f"wechat-{uuid.uuid4().hex}"), encoding="utf-8"
                        )
                        temporary.replace(self._wechat_slot)
                        with self._client_lock:
                            self._client = None
                            self._login_path = None
                        del client
                self._favorites.pop(platform, None)
            return {"ok": True}
        except (OSError, StickerApiError, ValueError) as error:
            return {"ok": False, "error": str(error)}

    def _export_path(self, platform, folder):
        path = self._export_root / _EXPORT_PLATFORMS[platform] / folder
        if path.resolve() != path:
            raise OSError(f"无法写入导出目录：{path}")
        return path

    def _export_result(self, result, path, account, paths_key):
        if not result[paths_key]:
            return result
        with self._lock:
            self._export_accounts[path] = account
        return {**result, "folder": str(path), "account": account}

    def _qq_account(self):
        session = self._qq_bridge.connection()
        account = session.get("account")
        if (
            session.get("state") != "succeeded"
            or not isinstance(account, str)
            or not account.isascii()
            or not account.isdecimal()
        ):
            raise StickerApiError("qq_login_required")
        return account

    def _qq_history(self, account=None):
        return self._pipeline.work_dir / "qq-imports" / (account or self._qq_account())

    def _imported_paths(self, target, files):
        if target in {"telegram", "douyin"}:
            return set()
        try:
            if target == "qq":
                history = self._qq_history()

                def confirmed(digest):
                    return (history / digest).is_file()
            else:
                history = self._pipeline.work_dir / "sticker-api"
                if not history.is_dir():
                    return set()
                client = self._get_client()

                def confirmed(digest):
                    return client.imported(history, digest)
        except (OSError, StickerApiError):
            return set()

        imported = set()
        if history.is_dir():
            for key, item in files.items():
                if item.get("archive_only"):
                    continue
                path = item["path"]
                try:
                    if path.stat().st_size <= MAX_SOURCE_BYTES and confirmed(
                        qq_source.sha256_file(path)
                    ):
                        imported.add(key)
                except OSError:
                    continue
        return imported

    def export_wechat(self):
        def run():
            client = self._get_client()
            session = self._wechat_connection(client)
            if session["state"] != "succeeded":
                raise StickerApiError("login_required")
            username = session.get("account")
            account = (
                username
                if username and re.fullmatch(r"wxid_[a-z0-9_]{1,80}", username)
                else "微信-" + sha256(
                    (username or client.journal_namespace).encode()
                ).hexdigest()[:16]
            )
            path = self._export_path("wechat", account)
            result = wechat_source.export_saved(
                client,
                path,
                should_stop=self._stop.is_set,
                on_progress=self._progress,
            )
            return self._export_result(result, path, username, "files")

        return self._start("export_wechat", 0, run)

    def library(self, target="wechat"):
        """汇总所有目录，重叠目录的同一路径只显示一次。"""
        if target not in self._files:
            raise ValueError("invalid_target")
        with self._scan_lock:
            with self._lock:
                local_folders = list(self._folders)
                export_accounts = self._export_accounts.copy()
            root = self._export_root
            sections = {}
            scan_folders = []
            telegram_ordered = {}
            if root is not None:
                for platform, name in _EXPORT_PLATFORMS.items():
                    parent = root / name
                    for folder, account in export_accounts.items():
                        if folder.parent == parent and folder.is_dir():
                            sections.setdefault(root, {"path": str(root), "name": "导出", "depth": 0, "count": 0})
                            sections.setdefault(parent, {"path": str(parent), "name": name, "depth": 1, "count": 0})
                            sections[folder] = {
                                "path": str(folder), "name": account or folder.name,
                                "depth": 2, "count": 0, "platform": platform,
                                "account": account,
                            }
                            scan_folders.append((folder, (root, parent, folder)))
                for source, name in external_source.NAMES.items():
                    folder = root / _EXTERNAL_DIR / source
                    if folder.is_dir() and folder.resolve() == folder:
                        sections[folder] = {
                            "path": str(folder), "name": name, "count": 0,
                            "external": True, "source": source,
                        }
                        scan_folders.append((folder, (folder,)))
                        if source == "telegram":
                            ordered = telegram_source.ordered_destination(folder)
                            packs = telegram_source.read_exported_packs(folder)
                            telegram_ordered[folder] = packs
                            if packs:
                                sections[ordered] = {
                                    "path": str(ordered), "name": ordered.name, "count": 0,
                                    "external": True, "source": source, "depth": 1,
                                    "pack_total": sum(pack["total"] for pack in packs),
                                }
                                for pack in packs:
                                    path = pack["path"]
                                    sections[path] = {
                                        "path": str(path), "name": pack["title"], "count": 0,
                                        "external": True, "source": source, "depth": 2,
                                        "telegram_pack": True, "pack_total": pack["total"],
                                    }
                        elif source == "douyin":
                            for account_folder in sorted(folder.iterdir()):
                                if account_folder.is_dir() and account_folder.resolve() == account_folder:
                                    sections[account_folder] = {
                                        "path": str(account_folder), "name": account_folder.name, "count": 0,
                                        "external": True, "source": source, "depth": 1,
                                    }
            for folder in local_folders:
                if root is not None and folder.is_relative_to(root):
                    continue
                sections[folder] = {
                    "path": str(folder), "name": folder.name or str(folder),
                    "depth": 0, "count": 0,
                }
                scan_folders.append((folder, (folder,)))
            files = {}
            for folder, ancestors in scan_folders:
                if folder in telegram_ordered:
                    cards = ((original, preview, pack["path"]) for pack in telegram_ordered[folder]
                             for original, preview in pack["cards"])
                else:
                    cards = ((path, None, path.parent) for path in media.scan_images(
                        folder, include_wxgf=target == "qq"))
                for original, preview, parent in cards:
                    path = original or preview
                    if folder in local_folders and root is not None and path.is_relative_to(root):
                        continue
                    item_id = path.as_uri()
                    entry = files.setdefault(item_id, {"path": path, "folders": []})
                    if folder in telegram_ordered:
                        entry["archive_only"] = original is None or path.suffix in {".tgs", ".webm"}
                        entry["preview_only"] = original is None
                        entry["preview"] = preview
                    for ancestor in ancestors:
                        entry["folders"].append(str(ancestor))
                        sections[ancestor]["count"] += original is not None
                    if parent != folder and parent in sections and sections[parent].get("external"):
                        entry["folders"].append(str(parent))
                        sections[parent]["count"] += original is not None
                        if sections[parent].get("telegram_pack") and parent.parent in sections:
                            entry["folders"].append(str(parent.parent))
                            sections[parent.parent]["count"] += original is not None
            with self._lock:
                self._files[target] = files
            imported = self._imported_paths(target, files)
            return {
                "folders": list(sections.values()),
                "items": [
                    {
                        "id": key,
                        "name": item["path"].name,
                        "folders": item["folders"],
                        "imported": key in imported,
                        **({"archive_only": True} if item.get("archive_only") else {}),
                        **({"preview_only": True} if item.get("preview_only") else {}),
                    }
                    for key, item in files.items()
                ],
            }

    def thumbnail(self, item_id, target="wechat"):
        """只为已列出的图片生成有界缩略图。"""
        with self._lock:
            item = self._files.get(target, {}).get(item_id)
        if not item:
            return None
        try:
            path = item.get("preview") or item["path"]
            if path.resolve() != path or path.stat().st_size > 16 * 1024 * 1024:
                return None
            return self._thumbnail(path)
        except (OSError, ValueError, Image.DecompressionBombError):
            return None

    @staticmethod
    def _thumbnail(source):
        with Image.open(source) as image:
            if image.width * image.height > 16 * 1024 * 1024:
                return None
            image.thumbnail((168, 136))
            preview = ImageOps.exif_transpose(image).convert("RGBA")
            with io.BytesIO() as stream:
                preview.save(stream, format="WEBP", quality=82)
                return "data:image/webp;base64," + base64.b64encode(
                    stream.getvalue()
                ).decode("ascii")

    def _remember_favorites(self, platform, collection):
        with self._lock:
            self._favorites[platform] = (
                collection,
                {item["id"] for item in collection["items"]},
            )
        return collection

    def favorites(self, platform):
        try:
            if platform == "qq":
                saved = qq_bridge.favorite_list(self._qq_bridge)
            elif platform == "wechat":
                saved = wechat_source.favorite_list(self._get_client(), refresh=True)
            else:
                raise ValueError("invalid_platform")
            return {"ok": True, "collection": self._remember_favorites(platform, saved)}
        except (OSError, StickerApiError, ValueError) as error:
            return {"ok": False, "error": str(error)}

    def favorite_thumbnail(self, platform, identity, revision):
        with self._lock:
            snapshot = self._favorites.get(platform)
            if (
                not snapshot
                or snapshot[0]["revision"] != revision
                or identity not in snapshot[1]
            ):
                return None
        try:
            client = self._get_client() if platform == "wechat" else None
            account = client.journal_namespace if client is not None else revision
            key = (platform, account, identity)
            with self._lock:
                if self._favorites.get(platform) is not snapshot:
                    return None
                cached = self._favorite_previews.get(key)
            if cached is not None:
                return cached
            image = (
                wechat_source.favorite_image(client, identity)
                if client is not None
                else qq_bridge.favorite_image(account, identity)
            )
            if image:
                preview = self._thumbnail(io.BytesIO(image))
                with self._lock:
                    self._favorite_previews[key] = preview
                return preview
        except (OSError, ValueError, StickerApiError, Image.DecompressionBombError):
            return None

    def apply_favorite_changes(self, platform, revision, order):
        with self._lock:
            snapshot = self._favorites.get(platform)
        if not snapshot or snapshot[0]["revision"] != revision:
            return {"ok": False, "error": "favorites_changed"}
        saved, identities = snapshot
        if (
            not isinstance(order, list)
            or not all(isinstance(item, str) for item in order)
            or len(set(order)) != len(order)
            or not set(order).issubset(identities)
        ):
            return {"ok": False, "error": "invalid_favorites_order"}
        original = [item["id"] for item in saved["items"]]
        retained = set(order)
        removed = [item for item in original if item not in retained]
        if removed and not saved["canDelete"]:
            return {"ok": False, "error": "qq_delete_unavailable"}
        if order != [item for item in original if item in retained] and not saved["canReorder"]:
            return {"ok": False, "error": "qq_reorder_unavailable"}

        def run():
            with self._lock:
                if self._favorites.get(platform) is not snapshot:
                    raise StickerApiError("favorites_changed")
            if platform == "qq":
                if self._stop.is_set():
                    return {"ok": False, "status": "cancelled"}
                confirmed = saved
                if removed:
                    confirmed = qq_bridge.delete_favorites(
                        self._qq_bridge, revision, original, removed
                    )
                observed = [item["id"] for item in confirmed["items"]]
                if observed != order:
                    if self._stop.is_set():
                        return {"ok": False, "status": "cancelled"}
                    confirmed = qq_bridge.reorder_favorites(
                        self._qq_bridge, revision, observed, order
                    )
                result = {"ok": True, "collection": confirmed}
            else:
                result = wechat_source.reorder_favorites(
                    self._get_client(),
                    revision,
                    original,
                    order,
                    should_stop=self._stop.is_set,
                    on_progress=self._progress,
                    removed=removed,
                )
            if "collection" in result:
                self._remember_favorites(platform, result["collection"])
            return result

        return self._start("apply_favorite_changes", len(original), run)

    def _start(self, kind, total, action):
        """同步占据任务槽位，在后台执行导出或注册。"""

        def run():
            result = {"ok": False, "status": "error"}
            try:
                result = action()
            except (OSError, StickerApiError, ValueError) as error:
                result["error"] = str(error)
            except Exception:
                result["error"] = "task_failed"
            finally:
                with self._lock:
                    self._status.update(running=False, result=result)
                    self._active = None

        with self._lock:
            if self._closing:
                return {"ok": False, "error": "程序正在关闭"}
            if self._active:
                return {"ok": False, "error": "已有任务正在运行"}
            self._stop.clear()
            self._active = kind
            self._status = {
                "running": True,
                "kind": kind,
                "total": total,
                "processed": 0,
                "done": 0,
                "confirmed_ids": [],
            }
            self._worker = threading.Thread(target=run, daemon=True)
            self._worker.start()
        return {"ok": True}

    def _progress(self, index, done, _item):
        """更新桌面窗口的任务进度。"""
        with self._lock:
            self._status.update(processed=index, done=done)
            if _item.get("confirmed_id") is not None:
                self._status["confirmed_ids"].append(_item["confirmed_id"])
            if "total" in _item:
                self._status["total"] = _item["total"]

    def export_qq(self):
        """按当前在线 QQ 账号导出到账号子目录。"""

        def run():
            account = self._qq_account()
            output = self._export_path("qq", account)
            result = qq_bridge.export_favorites(
                self._qq_bridge,
                account,
                output,
                should_stop=self._stop.is_set,
                on_progress=self._progress,
            )
            return self._export_result(result, output, account, "paths")

        return self._start("export", 0, run)

    def register(self, ids, target="wechat", source_account=None, target_account=None):
        """导入 library(target) 列出的条目。

        同平台迁移时先导出来源账号，再切换到目标账号。两个账号均使用
        后端返回的账号 ID。ids 为 None 时导入来源账号目录下的全部条目。
        外部来源可只传目标账号，以防止写入其他登录账号。
        """
        if target not in _EXPORT_PLATFORMS:
            return {"ok": False, "error": "invalid_target"}
        account_transfer = source_account is not None
        if target_account is not None and not (isinstance(target_account, str) and target_account):
            return {"ok": False, "error": "invalid_transfer_accounts"}
        if account_transfer:
            if not all(
                isinstance(account, str) and account
                for account in (source_account, target_account)
            ):
                return {"ok": False, "error": "invalid_transfer_accounts"}
            if source_account == target_account:
                return {"ok": False, "error": "same_transfer_account"}

        with self._lock:
            files = self._files[target]
            if account_transfer:
                root = self._export_root
                if root is None:
                    return {"ok": False, "error": "source_export_not_found"}
                parent = root / _EXPORT_PLATFORMS[target]
                source = next(
                    (
                        str(folder)
                        for folder, account in self._export_accounts.items()
                        if account == source_account and folder.parent == parent
                    ),
                    None,
                )
                if source is None:
                    return {"ok": False, "error": "source_export_not_found"}
                files = {
                    key: item for key, item in files.items()
                    if source in item["folders"]
                }
            keys = ([key for key, item in files.items() if not item.get("archive_only")]
                    if ids is None else list(dict.fromkeys(ids)))
            if not keys or any(key not in files for key in keys):
                return {"ok": False, "error": "请重新选择表情"}
            if any(files[key].get("archive_only") for key in keys):
                return {"ok": False, "error": "telegram_sticker_unsupported"}
            paths = [files[key]["path"] for key in keys]

        def progress(index, done, item):
            if item["ok"]:
                item = {**item, "confirmed_id": keys[index - 1]}
            self._progress(index, done, item)

        if target == "qq":
            def run_qq():
                account = self._qq_account()
                if target_account is not None and account != target_account:
                    raise StickerApiError("target_account_changed")
                return self._qq_bridge.import_images(
                    paths,
                    should_stop=self._stop.is_set,
                    on_progress=progress,
                    history=self._qq_history(account),
                    expected_account=target_account,
                )

            return self._start("register_qq", len(paths), run_qq)

        def run():
            client = self._get_client()
            session = self._wechat_connection(client)
            if session["state"] != "succeeded":
                return {"ok": False, "error": "wechat_login_required"}
            if target_account is not None and session.get("account") != target_account:
                raise StickerApiError("target_account_changed")
            entries = []
            for path in paths:
                if self._stop.is_set():
                    return {"ok": False, "status": "cancelled"}
                if path.resolve() != path:
                    return {"ok": False, "status": "batch_file_changed"}
                entries.append(media.make_entry(path))
            return self._pipeline.register_api(
                client,
                entries=entries,
                on_progress=progress,
                should_stop=self._stop.is_set,
            )

        return self._start("register", len(paths), run)

    def create_telegram_pack(self, ids, token, owner, title):
        """Create a Telegram pack from selected library items."""
        if not isinstance(ids, list) or not 1 <= len(ids) <= telegram_stickers.MAX_SET_SIZE:
            return {"ok": False, "error": "telegram_selection_limit"}
        with self._lock:
            files = self._files["telegram"]
            if any(not isinstance(key, str) or key not in files for key in ids):
                return {"ok": False, "error": "请重新选择表情"}
            if any(files[key].get("archive_only") for key in ids):
                return {"ok": False, "error": "telegram_sticker_unsupported"}
            paths = [files[key]["path"] for key in dict.fromkeys(ids)]

        def run():
            return telegram_stickers.create_pack(
                paths, token, owner, title,
                should_stop=self._stop.is_set, on_progress=self._progress,
            )

        return self._start("telegram_pack", len(paths), run)

    def task(self):
        """返回后台任务状态。"""
        with self._lock:
            return {**self._status, "confirmed_ids": list(self._status.get("confirmed_ids", ()))}

    def stop(self):
        """停止提交后续表情。"""
        self._stop.set()

    def _close(self):
        self.stop()
        self.cancel_douyin_login()
        with self._douyin_lock:
            window, self._douyin_import_window = self._douyin_import_window, None
        if window is not None and not window.events.closed.is_set():
            window.destroy()


def _desktop_html():
    template = Path(__file__).with_name("desktop.html").read_text(encoding="utf-8")
    # Inline the bundled assets so the WebView can use the same CSP and HTML entry point.
    for name in ("desktop.css", "desktop.js"):
        asset = Path(__file__).with_name(name).read_text(encoding="utf-8")
        template = template.replace(f"/* {name} */", asset, 1)
    icons = Path(__file__).with_name("platform-icons.svg").read_text(encoding="utf-8")
    template = template.replace("<!-- platform-icons.svg -->", icons, 1)
    guide = Path(__file__).with_name("telegram-stickers-guide.png").read_bytes()
    return template.replace("<!-- telegram-stickers-guide.png -->", base64.b64encode(guide).decode("ascii"), 1)


def launch(args):
    """使用 WebView2 打开应用，不监听额外 HTTP 端口。"""
    if os.name != "nt":
        print("桌面版需要 Windows 与 Microsoft Edge WebView2 Runtime")
        return 1
    api = Desktop(args)
    api._pipeline.work_dir.mkdir(parents=True, exist_ok=True)
    try:
        with registration_lock(api._pipeline.work_dir / "desktop.lock"):
            if not ensure_webview2():
                return 1
            import webview

            with api._export_session():
                api._window = webview.create_window(
                    "QQ & WX · 表情互传",
                    html=_desktop_html(),
                    js_api=api,
                    width=1100,
                    height=740,
                    min_size=(800, 540),
                    background_color="#fafafb",
                )
                api._window.events.closed += api._close
                webview.start(
                    gui="edgechromium", private_mode=True,
                    icon=str(Path(__file__).with_name("app-icon.ico")),
                )
    except StickerApiError:
        print("桌面应用已运行")
        return 1
    finally:
        api._qq_bridge.close()
    return 0
