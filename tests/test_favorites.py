import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from stickercarry import qq_bridge, wechat_source
from stickercarry.cli import build_parser
from stickercarry.desktop import Desktop
from stickercarry.sticker_api import StickerApiError, _StickerOperations


class WeChat(_StickerOperations):
    def __init__(self):
        self.order = list("abcd")
        self.revision = 0
        self.moves = []
        self.wait = 1

    def _request(self, method, route, **params):
        if route == "":
            return {"authenticated": True}
        if route == "/sticker-syncs":
            return {"id": "sync"}
        if route.startswith("/jobs/"):
            return {"state": "available", "result": {"revision": str(self.revision)}}
        if route == "/custom-stickers":
            return {
                "items": [{"id": item} for item in self.order],
                "revision": str(self.revision),
            }
        if method == "PATCH":
            item = route.rsplit("/", 1)[1]
            anchor = params["payload"]["position"]["afterId"]
            assert params["if_match"] == f'"{self.revision}"'
            assert params["key"]
            self.order.remove(item)
            self.order.insert(
                0 if anchor is None else self.order.index(anchor) + 1, item
            )
            self.revision += 1
            self.moves.append((item, anchor))
            return {"id": "move"}
        if method == "DELETE":
            assert params["if_match"] == f'"{self.revision}"'
            assert params["key"]
            self.order.remove(route.rsplit("/", 1)[1])
            self.revision += 1
            return {"id": "delete"}
        raise AssertionError(route)


class QQ:
    def __init__(self, confirms):
        self.order = list("abc")
        self.confirms = confirms
        self.writes = []

    def request(self, method, params=None, **options):
        if method == "reorder":
            self.writes.append(params)
            if self.confirms:
                self.order = params["order"]
            return {"ok": True}
        assert method == "list"
        return {
            "account": "123",
            "items": [{"emojiId": item} for item in self.order],
            "canReorder": True,
        }


class FavoriteTests(unittest.TestCase):
    def test_favorites_preview_is_reused_after_collection_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            desktop = Desktop(build_parser().parse_args(["desktop", "--work-dir", directory]))
            client = Mock(journal_namespace="wechat-account")
            desktop._client = client
            for platform, downloader in (("qq", "qq_bridge"), ("wechat", "wechat_source")):
                with self.subTest(platform=platform):
                    with patch(f"stickercarry.desktop.{downloader}.favorite_image", return_value=b"image") as fetch, patch.object(
                        desktop, "_thumbnail", return_value="data:image/webp;base64,AA"
                    ):
                        desktop._remember_favorites(platform, {"revision": "one", "items": [{"id": "a"}]})
                        first = desktop.favorite_thumbnail(platform, "a", "one")
                        revision = "one" if platform == "qq" else "two"
                        desktop._remember_favorites(platform, {"revision": revision, "items": [{"id": "a"}]})
                        self.assertEqual(desktop.favorite_thumbnail(platform, "a", revision), first)
                        fetch.assert_called_once()

    def test_batch_edit_checks_revision_and_confirms_removal(self):
        wechat = WeChat()
        def apply(revision):
            return wechat_source.reorder_favorites(
                wechat, revision, list("abcd"), list("da"),
                should_stop=lambda: False, on_progress=lambda *_: None, removed=["b", "c"],
            )
        with self.assertRaisesRegex(StickerApiError, "favorites_changed"):
            apply("stale")
        self.assertEqual(wechat.order, list("abcd"))
        result = apply("0")
        self.assertEqual([item["id"] for item in result["collection"]["items"]], list("da"))
        self.assertEqual(wechat.revision, 3)

        qq = Mock()
        qq.request.side_effect = [
            {"ok": True},
            {"account": "123", "items": [{"emojiId": key} for key in "abc"]},
            {"account": "123", "items": [{"emojiId": "a"}]},
        ]
        collection = qq_bridge.delete_favorites(qq, "123", list("abc"), list("bc"), (0, 0))
        self.assertEqual(collection["items"], [{"id": "a"}])
        qq.request.assert_any_call(
            "delete", {"account": "123", "original": list("abc"), "ids": list("bc")}, timeout=60
        )
        self.assertEqual([call.args[0] for call in qq.request.call_args_list], ["delete", "list", "list"])

    def test_import_requires_only_the_destination_session(self):
        with tempfile.TemporaryDirectory() as directory:
            desktop = Desktop(build_parser().parse_args(["desktop", "--work-dir", directory]))
            path = Path(directory, "sticker.png").resolve()
            Image.new("RGB", (12, 12)).save(path)
            client = Mock()
            desktop._client = client
            desktop._qq_bridge = Mock()
            desktop._pipeline.register_api = Mock(return_value={"ok": True})
            desktop._qq_bridge.import_images.return_value = {"ok": True}
            for target, error in (("qq", "qq_login_required"), ("wechat", "wechat_login_required")):
                desktop._files[target]["x"] = {"path": path}
                client._request.return_value = {"authenticated": False}
                desktop._qq_bridge.connection.return_value = {"state": "idle"}
                self.assertTrue(desktop.register(["x"], target)["ok"])
                deadline = time.monotonic() + 3
                while desktop.task()["running"] and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(desktop.task()["result"]["error"], error)
            client._request.return_value = {"authenticated": True}
            self.assertTrue(desktop.register(["x"], "wechat")["ok"])
            deadline = time.monotonic() + 3
            while desktop.task()["running"] and time.monotonic() < deadline:
                time.sleep(0.01)
            desktop._pipeline.register_api.assert_called_once()

    def test_qq_switch_exports_separate_accounts_without_desktop_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "导出"
            args = build_parser().parse_args(
                [
                    "desktop",
                    "--work-dir",
                    str(root / "work"),
                    "--exports",
                    str(output),
                    "--userdata",
                    str(root / "qq"),
                ]
            )
            desktop = Desktop(args)
            bridge = Mock()
            desktop._qq_bridge = bridge
            with desktop._export_session(), patch.object(qq_bridge, "favorite_image") as fetch:
                self.assertTrue(output.is_dir())
                self.assertEqual(desktop.library()["folders"], [])
                self.assertEqual(list(output.iterdir()), [])
                for account, color in (("123456789", "red"), ("987654321", "blue")):
                    image = io.BytesIO()
                    Image.new("RGB", (12, 12), color).save(image, "PNG")
                    fetch.return_value = image.getvalue()
                    bridge.connection.return_value = {
                        "state": "succeeded",
                        "account": account,
                    }
                    bridge.request.return_value = {
                        "account": account, "items": [{"emojiId": "same"}],
                    }
                    self.assertTrue(desktop.export_qq()["ok"])
                    desktop._worker.join(timeout=5)
                    result = desktop.task()["result"]
                    self.assertEqual(result["copied"], 1)
                    account_folder = output / "QQ" / account
                    self.assertEqual(Path(result["folder"]), account_folder)
                    self.assertEqual(Path(result["paths"][0]).read_bytes(), image.getvalue())
                    fetch.assert_called_with(account, "same")
                    fetch.reset_mock()
                    self.assertTrue(desktop.export_qq()["ok"])
                    desktop._worker.join(timeout=5)
                    self.assertEqual(desktop.task()["result"]["reused"], 1)
                    fetch.assert_not_called()
                    self.assertTrue(desktop.logout("qq")["ok"])

                client = Mock()
                client._request.side_effect = lambda method, route: (
                    {"items": []} if route else {"authenticated": True, "ownUsername": "wxid_example"}
                )
                desktop._client = client
                self.assertTrue(desktop.export_wechat()["ok"])
                desktop._worker.join(timeout=5)
                self.assertFalse((output / "微信").exists())
                for target in ("wechat", "qq"):
                    library = desktop.library(target)
                    self.assertEqual(
                        [(item["name"], item["depth"], item["count"]) for item in library["folders"]],
                        [
                            ("导出", 0, 2), ("QQ", 1, 2), ("123456789", 2, 1),
                            ("987654321", 2, 1),
                        ],
                    )
            self.assertFalse(output.exists())

    def test_local_qq_source_lists_accounts_on_demand_and_copies_only_selected_account(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = build_parser().parse_args([
                "desktop", "--work-dir", str(root / "work"),
                "--exports", str(root / "exports"),
            ])
            desktop = Desktop(args)
            self.addCleanup(desktop._qq_bridge.close)
            accounts = [
                {"qq": "12345", "count": 2, "path": "private-one"},
                {"qq": "67890", "count": 1, "path": "private-two"},
            ]
            with patch("stickercarry.desktop.qq_source.list_accounts", return_value=accounts):
                listed = desktop.qq_local_accounts()
            self.assertEqual(listed, {"ok": True, "accounts": [
                {"qq": "12345", "count": 2}, {"qq": "67890", "count": 1},
            ]})

            def extract(account, output, **_options):
                output = Path(output)
                output.mkdir(parents=True)
                image = output / "local.png"
                Image.new("RGB", (12, 12), "red" if account == "12345" else "blue").save(image)
                return {"copied": 1, "reused": 0, "skipped": 0, "failed": [],
                        "paths": [str(image)], "total": 1, "cancelled": False}

            with patch("stickercarry.desktop.qq_source.extract_files", side_effect=extract):
                with desktop._export_session():
                    self.assertTrue(desktop.read_local_qq("12345")["ok"])
                    desktop._worker.join(timeout=5)
                    result = desktop.task()["result"]
                    self.assertEqual(result["source_kind"], "local_cache")
                    self.assertEqual(result["account"], "本机缓存 · 12345")
                    self.assertTrue(Path(result["folder"]).is_relative_to(desktop._export_root))
                    self.assertEqual(Path(result["folder"]).parts[-2:], ("本机缓存", "12345"))
                    self.assertEqual(desktop._export_accounts[Path(result["folder"])], "本机缓存 · 12345")
                    library = desktop.library("wechat")
                    folder = next(item for item in library["folders"] if item["path"] == result["folder"])
                    self.assertEqual(folder["name"], "12345")
                    self.assertNotIn("account", folder)
                    self.assertEqual([item["name"] for item in library["items"]], ["local.png"])

    def test_qq_export_retries_only_missing_images(self):
        bridge = Mock()
        bridge.request.return_value = {
            "account": "12345", "items": [{"emojiId": "first"}, {"emojiId": "second"}],
        }
        image = io.BytesIO()
        Image.new("RGB", (12, 12)).save(image, "PNG")
        data = image.getvalue()
        options = {"should_stop": lambda: False, "on_progress": Mock()}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            with patch.object(qq_bridge, "favorite_image", side_effect=[data, OSError()]):
                result = qq_bridge.export_favorites(bridge, "12345", output, **options)
            self.assertEqual(result["copied"], 1)
            self.assertEqual(result["failed"], [
                {"index": 2, "error": "qq_export_image_unavailable"},
            ])
            with patch.object(qq_bridge, "favorite_image", return_value=data) as fetch:
                result = qq_bridge.export_favorites(bridge, "12345", output, **options)
                fetch.assert_called_once_with("12345", "second")
            self.assertEqual((result["copied"], result["reused"], result["failed"]), (1, 1, []))

    def test_library_keeps_user_folders_and_preserves_existing_exports(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            output = root / "导出"
            old = root / "exports"
            local = root / "日常"
            work = root / "work"
            for folder in (output, old, local, work):
                folder.mkdir()
            for folder in (output, old, local):
                Image.new("RGB", (12, 12)).save(folder / "same.png")
            settings = work / "library.json"
            settings.write_text(
                json.dumps({"folders": [str(output)], "output": str(output)}),
                encoding="utf-8",
            )
            args = build_parser().parse_args([
                "desktop", "--work-dir", str(work), "--exports", str(output),
            ])
            desktop = Desktop(args)
            with desktop._export_session():
                session = desktop._export_root
                self.assertEqual(session.parent, output)
                self.assertEqual(desktop.library()["items"], [])
                desktop._window = Mock()
                desktop._window.create_file_dialog.return_value = [str(local)]
                self.assertEqual(desktop.choose_folder()["path"], str(local))
                exported = desktop._export_path("qq", "12345")
                exported.mkdir(parents=True)
                image = exported / "exported.png"
                Image.new("RGB", (12, 12)).save(image)
                desktop._export_result({"paths": [str(image)]}, exported, "12345", "paths")
                library = desktop.library()
                self.assertEqual([f["name"] for f in library["folders"]], ["导出", "QQ", "12345", "日常"])
                self.assertEqual([item["folders"] for item in library["items"]], [
                    [str(session), str(exported.parent), str(exported)], [str(local)],
                ])
                desktop._window.create_file_dialog.return_value = [str(session / "QQ")]
                desktop.choose_folder()
                self.assertEqual(
                    json.loads(settings.read_text(encoding="utf-8")), {"local_folders": [str(local)]}
                )
            self.assertFalse(session.exists())
            self.assertTrue((output / "same.png").is_file())
            self.assertTrue((old / "same.png").is_file())
            reopened = Desktop(args)
            with reopened._export_session():
                items = reopened.library()["items"]
                self.assertEqual([item["folders"] for item in items], [[str(local)]])

    def test_wechat_logout_opens_a_new_profile_slot_across_restarts(self):
        with tempfile.TemporaryDirectory() as temp:
            args = build_parser().parse_args(
                ["desktop", "--work-dir", temp, "--exports", temp]
            )
            original = Mock(journal_namespace="original")
            next_client = Mock(journal_namespace="next")
            with patch(
                "stickercarry.desktop.make_client", side_effect=[original, next_client]
            ) as make:
                desktop = Desktop(args)
                self.assertIs(desktop._get_client(), original)
                self.assertTrue(desktop.logout("wechat")["ok"])
                original._request.assert_called_once_with("POST", "/auth/logout-local")
                self.assertIs(Desktop(args)._get_client(), next_client)
                self.assertNotEqual(make.call_args.args[0].account, args.account)

    def wechat_reorder(self, client, revision, target, stop=lambda: False):
        return wechat_source.reorder_favorites(
            client,
            revision,
            list("abcd"),
            list(target),
            should_stop=stop,
            on_progress=lambda *_: None,
        )

    def test_wechat_waits_for_each_move_and_uses_fresh_revision(self):
        client = WeChat()
        self.assertTrue(self.wechat_reorder(client, "0", "bdac")["ok"])
        self.assertEqual(client.moves, [("b", None), ("d", "b")])
        self.assertEqual(client.order, list("bdac"))

    def test_wechat_rejects_stale_snapshot_before_writing(self):
        client = WeChat()
        with self.assertRaisesRegex(StickerApiError, "favorites_changed"):
            self.wechat_reorder(client, "stale", "bdac")
        self.assertEqual(client.moves, [])

    def test_wechat_stop_returns_last_confirmed_order(self):
        client = WeChat()
        result = self.wechat_reorder(
            client, "0", "bdac", stop=lambda: bool(client.moves)
        )
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(
            [item["id"] for item in result["collection"]["items"]], list("bacd")
        )

    def test_qq_submits_once_and_confirms_exact_order(self):
        client = QQ(confirms=True)
        result = qq_bridge.reorder_favorites(
            client, "123", list("abc"), list("cab"), (0,)
        )
        self.assertEqual([item["id"] for item in result["items"]], list("cab"))
        self.assertEqual(
            client.writes,
            [{"account": "123", "original": list("abc"), "order": list("cab")}],
        )

    def test_qq_does_not_repeat_unconfirmed_write(self):
        client = QQ(confirms=False)
        with self.assertRaisesRegex(StickerApiError, "qq_reorder_unconfirmed"):
            qq_bridge.reorder_favorites(client, "123", list("abc"), list("cab"), (0, 0))
        self.assertEqual(len(client.writes), 1)
