import hashlib
import json
import os
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image, ImageDraw

from qq_wx_bridge import external_source, xhs_device, xhs_import, xhs_profile
from qq_wx_bridge.cli import build_parser
from qq_wx_bridge.desktop import Desktop
from qq_wx_bridge.sticker_api import StickerApiError


def sample(path, *, animated=False):
    first = Image.new("RGBA", (24, 24), (255, 0, 0, 255))
    if animated:
        second = Image.new("RGBA", (24, 24), (0, 0, 255, 255))
        first.save(path, save_all=True, append_images=[second], duration=100, loop=0)
    else:
        first.save(path)
    return path.read_bytes()


def page(*nodes):
    body = "".join(
        "<node "
        + " ".join(f'{name}="{value}"' for name, value in sorted(node.items()))
        + " />"
        for node in nodes
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="1">{body}</hierarchy>'


def node(text="", desc="", resource="", klass="", clickable="false", bounds="[0,0][10,10]"):
    return {
        "text": text,
        "content-desc": desc,
        "resource-id": resource,
        "class": klass,
        "clickable": clickable,
        "bounds": bounds,
    }


class FakeTransport:
    def __init__(self, *, fail_second=False, filenames=("0001.png", "0002.gif")):
        self.fail_second = fail_second
        self.filenames = filenames
        self.state = "panel"
        self.item = 0
        self.clicks = []
        self.pushes = []
        self.scans = []
        self.closed = False
        self.albums = []

    def dump_xml(self):
        width = 1920
        height = 1080
        plus = node("+", "添加", "com.xingin.xhs:id/add", "android.widget.ImageView",
                    "true", f"[1500,700][1800,1000]")
        if self.state == "panel":
            return page(node("已添加的表情", "", "com.xingin.xhs:id/title", "",
                             "false", "[0,0][400,80]"), plus)
        if self.state == "menu":
            return page(node("全部", "", "com.xingin.xhs:id/album", "",
                             "true", "[400,400][800,500]"))
        if self.state == "album":
            return page(*(node(album, "", "com.android.documentsui:id/title", "",
                              "true", "[0,0][500,100]") for album in self.albums))
        if self.state == "grid":
            return page(node("", self.filenames[self.item],
                             "com.android.documentsui:id/thumbnail",
                             "android.widget.ImageView", "true", "[100,100][700,700]"))
        if self.state == "preview":
            return page(node("表情预览", "", "com.xingin.xhs:id/preview", "",
                             "false", "[0,0][400,80]"),
                        node("添加", "", "com.xingin.xhs:id/add", "",
                             "true", "[1600,900][1800,1000]"))
        if self.state == "unknown":
            return page(node("其他页面", "", "com.xingin.xhs:id/other", "",
                             "false", "[0,0][400,80]"))
        if self.state == "confirmed":
            return page(node("已添加的表情", "", "com.xingin.xhs:id/title", "",
                             "false", "[0,0][400,80]"), plus)
        raise AssertionError(self.state)

    def screenshot(self):
        image = Image.new("RGB", (1920, 1080), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((1500, 700, 1620, 1000), fill=(220, 30, 30))
        with BytesIO() as output:
            image.save(output, format="PNG")
            return output.getvalue()

    def click(self, target):
        label = target.get("text") or target.get("content-desc")
        self.clicks.append(label)
        if self.state == "panel" and label in {"+", "添加"}:
            self.state = "menu"
        elif self.state == "menu" and label == "全部":
            self.state = "album"
        elif self.state == "album" and label == self.albums[self.item]:
            self.state = "grid"
        elif self.state == "grid" and label == self.filenames[self.item]:
            self.state = "preview"
        elif self.state == "preview" and label == "添加":
            self.item += 1
            self.state = "unknown" if self.fail_second and self.item == 2 else "panel"
        else:
            raise AssertionError((self.state, label))

    def push(self, local, remote):
        self.albums.append(remote.rsplit("/", 2)[-2])
        self.pushes.append((Path(local), remote))

    def scan(self, paths):
        self.scans.append(tuple(paths))

    def confirm_visible(self, paths):
        return set(paths)

    def close(self):
        self.closed = True


class DeviceParsingTests(unittest.TestCase):
    def test_adb_device_output_keeps_states_and_attributes(self):
        output = """List of devices attached
127.0.0.1:16384\tdevice product:MuMu model:MuMu12 device:x86_64 transport_id:1
emulator-5554\toffline transport_id:2
abc123\tunauthorized usb:1-1
* daemon started successfully
"""
        devices = xhs_device.parse_devices(output)
        self.assertEqual([item["serial"] for item in devices],
                         ["127.0.0.1:16384", "emulator-5554", "abc123"])
        self.assertEqual([item["state"] for item in devices],
                         ["device", "offline", "unauthorized"])
        self.assertEqual(devices[0]["model"], "MuMu12")
        self.assertEqual(devices[0]["transport_id"], "1")
        self.assertEqual(devices[2]["usb"], "1-1")

    def test_package_foreground_and_display_output_are_parsed(self):
        version = xhs_device.parse_package_version(
            "Packages:\n  Package [com.xingin.xhs] (abc):\n"
            "    versionCode=93304 minSdk=21 targetSdk=34\n"
            "    versionName=9.33.4\n"
        )
        self.assertEqual(version, "9.33.4")
        foreground = xhs_device.parse_foreground(
            "mResumedActivity: ActivityRecord{123 u0 com.xingin.xhs/.MainActivity t1}"
        )
        self.assertEqual(foreground, {"package": "com.xingin.xhs",
                                      "activity": ".MainActivity"})
        self.assertEqual(xhs_device.parse_wm_size(
            "Physical size: 1920x1080\nOverride size: 1600x900\n"), (1600, 900))
        self.assertEqual(xhs_device.parse_rotation("SurfaceOrientation: 1"), 1)

    def test_endpoint_and_adb_validation_reject_unsafe_values(self):
        self.assertEqual(xhs_device.validate_endpoint("127.0.0.1:16384"),
                         "127.0.0.1:16384")
        self.assertEqual(xhs_device.validate_endpoint(""), "")
        for value in ("example.com:5555", "127.0.0.1:99999", "127.0.0.1",
                      "127.0.0.1:0", "a:b"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(StickerApiError, "xhs_endpoint_invalid"):
                    xhs_device.validate_endpoint(value)
        with self.assertRaisesRegex(StickerApiError, "xhs_device_required"):
            xhs_device.validate_serial("bad serial; rm -rf")


class ProfileTests(unittest.TestCase):
    def test_profile_accepts_portrait_and_rejects_invalid_dimensions(self):
        xhs_profile.require_profile("9.33.4", (1920, 1080), 1)
        xhs_profile.require_profile("9.31.2", (900, 1600), 0)
        xhs_profile.require_profile("9.33.4", (1920, 1200), 1)
        for size in ((0, 1600), (900, None), (900,)):
            with self.subTest(size=size):
                with self.assertRaisesRegex(StickerApiError, "xhs_display_unknown"):
                    xhs_profile.require_profile("9.31.2", size, 0)

    def test_xml_selectors_must_be_unique(self):
        allowed = page(
            node("已添加的表情", "", "com.xingin.xhs:id/title", "", "false", "[0,0][400,80]"),
            node("+", "添加", "com.xingin.xhs:id/add", "", "true", "[900,600][1000,700]"),
        )
        parsed = xhs_profile.XmlPage(allowed)
        self.assertEqual(parsed.unique(xhs_profile.PANEL)["text"], "已添加的表情")
        self.assertEqual(xhs_profile.click_point(parsed.unique(xhs_profile.PLUS)),
                         (950, 650))
        duplicate = page(
            node("已添加的表情", "", "com.xingin.xhs:id/title", "", "false", "[0,0][400,80]"),
            node("+", "添加", "com.xingin.xhs:id/add", "", "true", "[900,600][1000,700]"),
            node("+", "添加", "com.xingin.xhs:id/add", "", "true", "[1100,600][1200,700]"),
        )
        with self.assertRaisesRegex(StickerApiError, "xhs_page_mismatch"):
            xhs_profile.XmlPage(duplicate).unique(xhs_profile.PLUS)

    def test_account_identity_prefers_the_profile_node_and_falls_back_to_label(self):
        xml = page(
            node("fixture account", "", "com.xingin.xhs:id/user_nickname", "", "false", "[0,0][200,40]")
        )
        identity, source, shown = xhs_profile.account_identity(xml, "fallback")
        self.assertEqual(source, "xml")
        self.assertEqual(shown, "fixture account")
        self.assertEqual(identity, hashlib.sha256(b"fixture account").hexdigest()[:12])
        identity, source, shown = xhs_profile.account_identity(page(), "fallback")
        self.assertEqual((source, shown), ("label", "fallback"))
        self.assertEqual(identity, hashlib.sha256(b"label:fallback").hexdigest()[:12])
        with self.assertRaisesRegex(StickerApiError, "xhs_account_required"):
            xhs_profile.account_identity(page(), "")


class StagingTests(unittest.TestCase):
    def test_remote_paths_stay_inside_the_unique_import_directory(self):
        directory = xhs_import.remote_directory("abcd1234efab")
        self.assertEqual(directory, "/sdcard/Pictures/XHSImport_abcd1234efab")
        self.assertEqual(xhs_import.remote_file(directory, "0001.png"),
                         f"{directory}/0001.png")
        for token in ("../escape", "abc", "abcd1234/..", ""):
            with self.subTest(token=token):
                with self.assertRaisesRegex(StickerApiError, "xhs_staging_invalid"):
                    xhs_import.remote_directory(token)
        for name in ("../0001.png", "0001/../x.png", "a b.png", "0001.exe"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(StickerApiError, "xhs_staging_invalid"):
                    xhs_import.remote_file(directory, name)

    def test_originals_are_written_atomically_with_a_manifest(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            png = root / "one.png"
            gif = root / "two.gif"
            png_data = sample(png)
            gif_data = sample(gif, animated=True)
            result = xhs_import.prepare_originals(
                root / "xhs-imports", [png, gif], account_label="account",
                account_identity="abc123", serial="127.0.0.1:16384",
                app_version="9.33.4", should_stop=lambda: False,
                on_progress=lambda *_: None,
            )
            self.assertTrue(result["ok"])
            folder = Path(result["folder"])
            self.assertEqual(xhs_import.remote_directory(result["token"]),
                             f"/sdcard/Pictures/XHSImport_{result['token']}")
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual([item["name"] for item in manifest["items"]],
                             ["0001.png", "0002.gif"])
            self.assertEqual([item["format"] for item in manifest["items"]], ["png", "gif"])
            self.assertEqual([item["frames"] for item in manifest["items"]], [1, 2])
            self.assertEqual([item["sha256"] for item in manifest["items"]],
                             [hashlib.sha256(png_data).hexdigest(),
                              hashlib.sha256(gif_data).hexdigest()])
            self.assertEqual((folder / "originals" / "0001.png").read_bytes(), png_data)
            self.assertEqual((folder / "originals" / "0002.gif").read_bytes(), gif_data)
            self.assertFalse(any(path.suffix == ".tmp" for path in folder.rglob("*")))

    def test_unsupported_source_is_reported_without_creating_remote_entries(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            broken = root / "broken.png"
            broken.write_bytes(b"not an image")
            result = xhs_import.prepare_originals(
                root / "xhs-imports", [broken], account_label="account",
                account_identity="abc123", serial="serial", app_version="9.33.4",
                should_stop=lambda: False, on_progress=lambda *_: None,
            )
            self.assertFalse(result["ok"])
            self.assertEqual(result["entries"], [])
            self.assertEqual(result["failures"][0]["error"], "source_image_unsupported")


class ImportFlowTests(unittest.TestCase):
    def test_successful_png_and_gif_flow_records_frames_and_returns_to_panel(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            png = root / "one.png"
            gif = root / "two.gif"
            sample(png)
            sample(gif, animated=True)
            transport = FakeTransport()
            result = xhs_import.import_files(
                transport, [png, gif], parent=root / "xhs-imports",
                account_label="account", account_identity="abc123",
                serial="127.0.0.1:16384", app_version="9.33.4",
                device_status={"version": "9.33.4", "width": 1920, "height": 1080},
                should_stop=lambda: False, on_progress=lambda *_: None,
                ui_timeout=0.05, poll_interval=0, confirm_timeout=0.05,
            )
            self.assertEqual(result["status"], "confirmed")
            self.assertEqual(result["done"], 2)
            self.assertEqual([item["frames"] for item in result["items"]], [1, 2])
            self.assertEqual([item["submitted"] for item in result["items"]], [True, True])
            self.assertEqual([item["animation"] for item in result["items"]],
                             ["not_verified", "not_verified"])
            manifest = json.loads(
                (Path(result["folder"]) / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual([item["status"] for item in manifest["items"]],
                             ["confirmed", "confirmed"])
            self.assertEqual(len(transport.pushes), 2)
            self.assertEqual(transport.pushes[0][1],
                             f"/sdcard/Pictures/XHSImport_{result['token']}_0001/0001.png")
            self.assertEqual(transport.pushes[1][1],
                             f"/sdcard/Pictures/XHSImport_{result['token']}_0002/0002.gif")

    def test_unknown_submission_pauses_without_repeating_the_batch(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            first = root / "one.png"
            second = root / "two.png"
            sample(first)
            sample(second, animated=True)
            transport = FakeTransport(fail_second=True)
            result = xhs_import.import_files(
                transport, [first, second], parent=root / "xhs-imports",
                account_label="account", account_identity="abc123",
                serial="127.0.0.1:16384", app_version="9.33.4",
                device_status={"version": "9.33.4", "width": 1920, "height": 1080},
                should_stop=lambda: False, on_progress=lambda *_: None,
                ui_timeout=0.05, poll_interval=0, confirm_timeout=0.05,
            )
            self.assertEqual(result["status"], "paused")
            self.assertEqual(result["error"], "xhs_submission_unconfirmed")
            self.assertTrue(result["submitted"])
            self.assertEqual(result["done"], 1)
            self.assertEqual(result["pending"], ["0002.png"])
            self.assertEqual(transport.clicks.count("添加"), 2)
            manifest = json.loads(
                (Path(result["folder"]) / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["items"][1]["status"], "pending")
            self.assertTrue(manifest["items"][1]["submitted"])

    def test_page_mismatch_pauses_before_submitting(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            first = root / "one.png"
            sample(first)
            transport = FakeTransport()
            transport.state = "unknown"
            result = xhs_import.import_files(
                transport, [first], parent=root / "xhs-imports",
                account_label="account", account_identity="abc123",
                serial="127.0.0.1:16384", app_version="9.33.4",
                device_status={"version": "9.33.4", "width": 1920, "height": 1080},
                should_stop=lambda: False, on_progress=lambda *_: None,
                ui_timeout=0.05, poll_interval=0, confirm_timeout=0.05,
            )
            self.assertEqual(result["status"], "paused")
            self.assertEqual(result["error"], "xhs_page_mismatch")
            self.assertFalse(result["submitted"])
            self.assertEqual(result["done"], 0)
            self.assertEqual(transport.clicks, [])

    def test_device_or_account_change_stops_before_the_next_submission(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            first = root / "one.png"
            second = root / "two.png"
            sample(first)
            sample(second, animated=True)
            transport = FakeTransport()
            calls = []

            def binding_check():
                calls.append(True)
                if len(calls) == 2:
                    raise StickerApiError("target_device_changed")

            result = xhs_import.import_files(
                transport, [first, second], parent=root / "xhs-imports",
                account_label="account", account_identity="abc123",
                serial="127.0.0.1:16384", app_version="9.33.4",
                device_status={"version": "9.33.4", "width": 1920, "height": 1080},
                should_stop=lambda: False, on_progress=lambda *_: None,
                binding_check=binding_check, ui_timeout=0.05, poll_interval=0,
                confirm_timeout=0.05,
            )
            self.assertEqual(result["status"], "paused")
            self.assertEqual(result["error"], "target_device_changed")
            self.assertEqual(result["done"], 1)
            self.assertEqual(result["pending"], ["0002.png"])


class ExportManifestTests(unittest.TestCase):
    def test_device_saved_export_writes_originals_and_manifest_to_user_selected_zip(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            work = root / "work"
            work.mkdir()
            output = root / "device-export.zip"
            data = sample(root / "sticker.png")
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(work), "--exports", str(root / "exports"),
            ]))
            desktop._window = Mock()
            desktop._window.create_file_dialog.return_value = [str(output)]
            desktop._xhs_target = {"serial": "127.0.0.1:16384"}
            desktop._xhs_export_state = {
                "serial": "127.0.0.1:16384", "adb_path": "adb.exe",
                "account_identity": "account-hash", "before": set(),
            }
            remote = "/sdcard/Pictures/sticker.png"

            def pull(_adb, _serial, _remote, destination):
                Path(destination).write_bytes(data)
                return Path(destination)

            with patch.dict(sys.modules, {"webview": Mock(FileDialog=Mock(SAVE=1))}), \
                    patch.object(xhs_device, "indexed_media", return_value={remote}), \
                    patch.object(xhs_device, "pull_media", side_effect=pull):
                self.assertTrue(desktop.export_xhs_saved()["ok"])
                desktop._worker.join(5)
            result = desktop.task()["result"]
            self.assertTrue(result["ok"])
            with ZipFile(output) as archive:
                self.assertEqual(archive.read("0001.png"), data)
                manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["kind"], "device_saved_media")
            self.assertEqual(manifest["items"][0]["sha256"], hashlib.sha256(data).hexdigest())
            desktop._qq_bridge.close()

    def test_originals_zip_contains_images_manifest_and_can_be_reused_as_a_local_source(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            work = root / "work"
            work.mkdir()
            source = root / "one.png"
            data = sample(source)
            staged = xhs_import.prepare_originals(
                work / "xhs-imports", [source], account_label="account",
                account_identity="abc123", serial="serial", app_version="9.33.4",
                should_stop=lambda: False, on_progress=lambda *_: None,
            )
            manifest_path = Path(staged["folder"]) / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["items"][0]["status"] = "confirmed"
            manifest["items"][0]["submitted"] = True
            xhs_import.write_manifest(Path(staged["folder"]), manifest)

            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(work), "--exports", str(root / "exports"),
            ]))
            zip_path = root / "originals.zip"
            desktop._window = Mock()
            desktop._window.create_file_dialog.return_value = [str(zip_path)]
            self.assertTrue(desktop.save_xhs_originals()["ok"])
            desktop._worker.join(5)
            self.assertTrue(desktop.task()["result"]["ok"])
            with ZipFile(zip_path) as archive:
                names = archive.namelist()
                self.assertTrue(any(name.endswith("manifest.json") for name in names))
                image_name = next(name for name in names if name.endswith(".png"))
                self.assertEqual(archive.read(image_name), data)
                saved_manifest = json.loads(
                    archive.read(next(name for name in names if name.endswith("manifest.json")))
                )
                self.assertEqual(saved_manifest["items"][0]["sha256"],
                                 hashlib.sha256(data).hexdigest())
            result = external_source.collect(
                "local", root / "reused", paths=(zip_path,),
                should_stop=lambda: False, on_progress=Mock(),
            )
            self.assertEqual(result["added"], 1)
            self.assertEqual((root / "reused" / next((root / "reused").iterdir()).name).read_bytes(),
                             data)
            desktop._qq_bridge.close()


class DesktopDeviceTests(unittest.TestCase):
    def test_import_xhs_requires_a_bound_device_and_reuses_the_task_slot(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            work = root / "work"
            work.mkdir()
            source = root / "one.png"
            sample(source)
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(work), "--exports", str(root / "exports"),
            ]))
            self.addCleanup(desktop._qq_bridge.close)
            desktop._files["xiaohongshu"] = {
                source.as_uri(): {"path": source, "folders": []},
            }
            self.assertEqual(desktop.import_xhs([source.as_uri()])["error"],
                             "xhs_device_required")
            desktop._xhs_target = {
                "serial": "127.0.0.1:16384", "adb_path": "adb.exe",
                "endpoint": "127.0.0.1:16384", "account_label": "account",
                "account_identity": hashlib.sha256(b"fixture account").hexdigest()[:12],
                "account_source": "xml",
            }
            status = {"version": "9.31.2", "width": 900, "height": 1600,
                      "rotation": 0, "foreground_package": "com.xingin.xhs"}
            transport = Mock()
            transport.dump_xml.return_value = page(
                node("已添加的表情", "", "com.xingin.xhs:id/title", "", "false", "[0,0][400,80]"),
                node("fixture account", "", "com.xingin.xhs:id/user_nickname", "",
                     "false", "[0,0][200,40]"),
            )
            transport.close = Mock()
            expected = {"ok": True, "status": "confirmed", "done": 1, "total": 1,
                        "items": [], "pending": [], "failed": []}
            with patch.object(xhs_device, "inspect_device", return_value=status), \
                    patch.object(xhs_device, "XhsTransport", return_value=transport), \
                    patch.object(xhs_import, "import_files", return_value=expected) as run:
                self.assertTrue(desktop.import_xhs([source.as_uri()])["ok"])
                desktop._worker.join(5)
            self.assertEqual(desktop.task()["result"], expected)
            self.assertTrue(run.called)
            self.assertEqual(run.call_args.kwargs["serial"], "127.0.0.1:16384")
            self.assertEqual(run.call_args.kwargs["app_version"], "9.31.2")
            transport.close.assert_called_once()

    def test_status_binds_a_single_device_then_reports_disconnect(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(root / "work"), "--exports", str(root / "exports"),
            ]))
            self.addCleanup(desktop._qq_bridge.close)
            device = {"serial": "emulator-5556", "state": "device"}
            selected = {**device, "version": "9.31.2", "foreground_package": xhs_profile.PACKAGE}
            with patch.object(xhs_device, "find_adb", return_value="adb.exe"), \
                    patch.object(xhs_device, "discover_devices", return_value=([device], "")), \
                    patch.object(xhs_device, "inspect_device", return_value=selected) as inspect, \
                    patch.object(xhs_device, "dump_hierarchy", return_value=page()):
                status = desktop.xhs_device_status()
                self.assertTrue(status["ok"])
                self.assertEqual(status["selected"]["account_source"], "device")
                inspect.assert_called_once()
                inspect.side_effect = StickerApiError("xhs_device_offline")
                status = desktop.xhs_device_status()
                self.assertFalse(status["ok"])
                self.assertEqual(status["error"], "xhs_device_offline")
                self.assertIsNone(status["selected"])
                self.assertTrue(desktop.xhs_discover_devices()["ok"])
                self.assertIsNone(desktop._xhs_target_snapshot())

    def test_status_does_not_select_a_device_when_several_are_present(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(root / "work"), "--exports", str(root / "exports"),
            ]))
            self.addCleanup(desktop._qq_bridge.close)
            devices = [
                {"serial": "one", "state": "device", "model": "MuMu"},
                {"serial": "two", "state": "device", "model": "MuMu"},
            ]
            with patch.object(xhs_device, "find_adb", return_value="adb.exe"), \
                    patch.object(xhs_device, "list_devices", return_value=devices):
                status = desktop.xhs_device_status()
            self.assertTrue(status["ok"])
            self.assertIsNone(status["selected"])
            self.assertEqual([item["serial"] for item in status["devices"]], ["one", "two"])


if __name__ == "__main__":
    unittest.main()
