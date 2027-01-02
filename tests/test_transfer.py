import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image

from stickercarry import douyin_source, external_source
from stickercarry.cli import build_parser
from stickercarry.desktop import Desktop
from stickercarry.qq_bridge import QQBridge, import_images
from stickercarry.sticker_api import StickerApiError, _StickerOperations
from stickercarry.wechat_source import export_saved


def sample(path):
    first = Image.new("RGBA", (12, 12), (255, 0, 0, 0))
    if path.suffix == ".gif":
        second = Image.new("RGBA", (12, 12), (0, 0, 255, 255))
        first.save(path, save_all=True, append_images=[second], duration=100, loop=0)
    else:
        first.save(path)
    return path.read_bytes()


class FakeWechat(_StickerOperations):
    def __init__(self, images, account=None):
        self.images = images
        self.journal_namespace = account
        self.wait = 1

    def _request(self, method, route, **options):
        if route == "":
            return {"authenticated": True, "ownUsername": self.journal_namespace}
        if route == "/auth/logout-local":
            return {"ok": True}
        if route == "/custom-stickers":
            return {"items": [{"id": item} for item in self.images]}
        if (method, route) == ("POST", "/sticker-syncs"):
            return {"id": "sync"}
        if route == "/jobs/sync":
            return {"state": "available"}
        if method == "POST" and route == "/sticker-downloads":
            return {"id": "download"}
        if route == "/jobs/download":
            return {"state": "available"}
        if route.startswith("/custom-stickers/"):
            return {"original": {"id": route.rsplit("/", 1)[-1]}}
        if route.startswith("/media/"):
            return self.images[route.split("/")[2]]
        raise AssertionError(route)


class FakeQQ:
    def __init__(self, *, confirm=True, initial=(), account=None):
        self.confirm = confirm
        self.account = account
        self.items = [{"md5": digest} for digest in initial]
        self.writes = []

    def request(self, method, params=None, **kwargs):
        if method == "list":
            return {"account": self.account, "items": self.items}
        image = Path(params["path"]).read_bytes()
        self.writes.append(image)
        if self.confirm:
            self.items.append({"emojiId": "confirmed-id"})
        return {"ok": True, "emojiId": "confirmed-id"}


class FakeWechatRegistration(_StickerOperations):
    def __init__(self, namespace, *, complete=True):
        self.journal_namespace = namespace
        self.wait = 1
        self.complete = complete
        self.requests = []

    def _request(self, method, route, **options):
        self.requests.append((method, route))
        if route == "":
            return {"authenticated": True, "ownUsername": self.journal_namespace}
        if method == "DELETE":
            raise StickerApiError("http_503:uploads")
        if route == "/jobs/register":
            return {"state": "available", "result": {
                "profileWriteback": "complete" if self.complete else "pending",
                "serverAcceptance": "accepted",
            }}
        return {"id": "register", "state": "available"}


class TransferTests(unittest.TestCase):
    def test_douyin_export_reads_only_the_signed_in_collection_and_prefers_original(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            gif = sample(root / "sample.gif")
            image = sample(root / "sample.png")
            cdn = "https://p3.douyinpic.com/"
            first = {"resources": [{"stickers": [{
                "id_str": "gif", "animate_url": {"url_list": [cdn + "thumb", cdn + "origin"]},
                "static_url": {"url_list": [cdn + "poster"]},
            }]}], "has_more": True, "next_cursor": 2}
            second = {"resources": [{"stickers": [{
                "id_str": "image", "static_url": {"url_list": [cdn + "still"]},
            }]}], "has_more": False}
            replies = [
                {"status_code": 0}, *[
                    {"status_code": 0, "custom_sticker_page_list": page}
                    for page in (first, second)
                ],
            ]
            with patch.object(douyin_source.requests, "Session") as session, patch.object(
                external_source, "_download_douyin_image", side_effect=[gif, image]
            ) as download:
                client = session.return_value.__enter__.return_value
                client.get.side_effect = [
                    Mock(status_code=200, **{"json.return_value": payload}) for payload in replies
                ]
                result = external_source.collect(
                    "douyin", root / "export", cookie="sessionid=fixture",
                    should_stop=lambda: False, on_progress=Mock(),
                )
            self.assertEqual((result["added"], result["failed"]), (2, []))
            self.assertEqual({p.read_bytes() for p in (root / "export").iterdir()}, {gif, image})
            self.assertEqual([call.args[0] for call in download.call_args_list], [cdn + "origin", cdn + "still"])
            queries = [call.args[0] for call in client.get.call_args_list]
            self.assertIn("profile/self/", queries[0])
            self.assertIn("scenes=CUSTOM_STICKER_PAGE", queries[1])
            self.assertIn("custom_cursor=2", queries[2])
            client.cookies.set.assert_any_call("sessionid", "fixture", domain=".douyin.com")

    def test_pending_adapters_do_not_start_tasks_or_expose_legacy_sources(self):
        desktop = Desktop(build_parser().parse_args(["desktop"]))
        unavailable = {"ok": False, "error": "route_unavailable"}
        # 抖音目标适配器已接上：空选择在启动任务前就被拒绝。
        self.assertEqual(desktop.import_douyin([]),
                         {"ok": False, "error": "请重新选择表情"})
        self.assertEqual(desktop.export_xhs_collection(), unavailable)
        self.assertEqual(desktop.import_external("xiaohongshu", "files"),
                         {"ok": False, "error": "source_invalid"})
        self.assertFalse(desktop.task()["running"])
        self.assertEqual(desktop.library("douyin")["items"], [])

    def test_external_zip_stickers_are_selectable_for_both_destination_accounts(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            gif = sample(root / "source.gif")
            source_zip = root / "stickers.zip"
            with ZipFile(source_zip, "w") as archive:
                archive.writestr("../escaped.gif", gif)
                archive.writestr("duplicate/image.gif", gif)
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(root / "work"),
                "--exports", str(root / "exports"),
            ]))
            desktop._window = Mock()
            desktop._window.create_file_dialog.return_value = [str(source_zip)]
            qq = FakeQQ(account="67890")
            desktop._qq_bridge.connection = Mock(return_value={"state": "succeeded", "account": qq.account})
            desktop._qq_bridge.request = qq.request
            self.addCleanup(desktop._qq_bridge.close)
            wx = FakeWechatRegistration("wxid_target")
            desktop._client = wx
            with desktop._export_session():
                self.assertTrue(desktop.import_external("local", "files")["ok"])
                desktop._worker.join(5)
                result = desktop.task()["result"]
                self.assertEqual((result["added"], result["reused"]), (1, 1))
                self.assertFalse((Path(result["folder"]).parent / "escaped.gif").exists())
                for target, account in (("qq", qq.account), ("wechat", "wxid_target")):
                    with self.subTest(target=target):
                        library = desktop.library(target)
                        entry, = library["folders"]
                        self.assertEqual((entry["name"], entry["depth"], entry["path"]),
                                         ("本地表情", 0, result["folder"]))
                        self.assertEqual(len(library["items"]), 1)
                        self.assertTrue(desktop.register(
                            [library["items"][0]["id"]], target, target_account=account
                        )["ok"])
                        desktop._worker.join(5)
                        self.assertTrue(desktop.task()["result"]["ok"])
                self.assertEqual(qq.writes, [gif])
                self.assertIn(("POST", "/custom-stickers"), wx.requests)

    def test_douyin_collections_are_grouped_by_account_under_exports(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(root / "work"),
                "--exports", str(root / "导出"),
            ]))

            def collect(source, output, **kwargs):
                self.assertEqual(source, "douyin")
                output.mkdir(parents=True)
                sample(output / "sticker.gif")
                return {"ok": True, "added": 1}

            with desktop._export_session(), patch.object(external_source, "collect", side_effect=collect):
                for account in ("12345", "67890"):
                    desktop._douyin_cookie = "fixture"
                    desktop._douyin_account = account
                    self.assertTrue(desktop.start_douyin_collection()["ok"])
                    desktop._worker.join(5)
                    result = desktop.task()["result"]
                    self.assertEqual(Path(result["folder"]), root / "导出" / "抖音" / f"账号-{account}")
                library = desktop.library("wechat")
                self.assertEqual([(f["name"], f["depth"], f["count"]) for f in library["folders"]], [
                    ("导出", 0, 2), ("抖音", 1, 2), ("账号-12345", 2, 1), ("账号-67890", 2, 1),
                ])
                self.assertEqual(len(library["items"]), 2)
                self.assertEqual(library["items"][1]["folders"], [f["path"] for f in (
                    library["folders"][0], library["folders"][1], library["folders"][3]
                )])
            self.assertFalse((root / "导出").exists())

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_qq_import_continues_when_qq_holds_staged_images_open(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root).resolve()
            paths = [directory / "first.gif", directory / "second.gif"]
            originals = [sample(paths[0])]
            Image.new("RGB", (12, 12), "green").save(paths[1])
            originals.append(paths[1].read_bytes())
            bridge = QQBridge(directory, directory)
            fake = FakeQQ()
            held = {}

            def request(method, params=None, **options):
                if method == "add":
                    staged = Path(params["path"])
                    held[staged] = staged.open("rb")
                return fake.request(method, params, **options)

            bridge.request = request
            try:
                result = bridge.import_images(
                    paths, should_stop=lambda: False, on_progress=lambda *_: None,
                    history=directory / "history", delays=(0,),
                )
                self.assertEqual(result["done"], 2)
                self.assertEqual(len(held), 2)
                self.assertTrue(all(path.is_file() for path in held))
                self.assertEqual(fake.writes, originals)
            finally:
                for file in held.values():
                    file.close()
                bridge.close()
            self.assertFalse(any(path.exists() for path in held))
            self.assertEqual([path.read_bytes() for path in paths], originals)

    def test_wechat_originals_keep_png_alpha_and_gif_frames(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            images = {
                "still": sample(directory / "input.png"),
                "motion": sample(directory / "input.gif"),
            }
            result = export_saved(FakeWechat(images), directory / "exported")
            self.assertTrue(result["ok"])
            paths = [Path(value) for value in result["files"]]
            self.assertEqual(
                [path.read_bytes() for path in paths], list(images.values())
            )
            with Image.open(paths[0]) as png, Image.open(paths[1]) as gif:
                self.assertEqual(png.getpixel((0, 0))[3], 0)
                self.assertEqual(gif.n_frames, 2)

    def test_cancelled_export_keeps_the_first_original(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            data = sample(directory / "input.png")
            progress = []
            result = export_saved(
                FakeWechat({"first": data, "second": data}),
                directory / "exported",
                should_stop=lambda: bool(progress),
                on_progress=lambda *event: progress.append(event),
            )
            self.assertTrue(result["cancelled"])
            self.assertEqual(result["exported"], 1)
            self.assertEqual(Path(result["files"][0]).read_bytes(), data)

    def test_wechat_export_waits_for_sync_and_can_stop_before_reading_the_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            data = sample(directory / "input.png")
            client = FakeWechat({"first": data})
            output = directory / "exported"
            with patch.object(client, "_request", wraps=client._request) as request:
                result = export_saved(client, output, refresh=True)
                self.assertEqual(result["exported"], 1)
                self.assertEqual([call.args for call in request.call_args_list[:4]], [
                    ("GET", ""), ("POST", "/sticker-syncs"), ("GET", "/jobs/sync"),
                    ("GET", "/custom-stickers"),
                ])
                request.reset_mock()
                with patch.object(client, "_wait_job", side_effect=StickerApiError("cancelled")):
                    result = export_saved(client, output, refresh=True)
                self.assertTrue(result["cancelled"])
                self.assertEqual([call.args for call in request.call_args_list], [
                    ("GET", ""), ("POST", "/sticker-syncs"),
                ])

    def test_import_checks_duplicates_and_confirms_an_opaque_emoji_id(self):
        with tempfile.TemporaryDirectory() as root:
            paths = [(Path(root) / name).resolve() for name in ("a.png", "b.gif")]
            data = [sample(path) for path in paths]
            client = FakeQQ(initial=[hashlib.md5(data[0]).hexdigest()])
            result = import_images(
                client,
                paths,
                should_stop=lambda: False,
                on_progress=lambda *_: None,
                delays=(0,),
            )
            self.assertEqual(
                [item["status"] for item in result["results"]],
                ["already_exists", "added"],
            )
            self.assertEqual(client.writes, [data[1]])

    def test_upload_reply_without_readback_pauses_the_batch(self):
        with tempfile.TemporaryDirectory() as root:
            path = (Path(root) / "a.png").resolve()
            sample(path)
            client = FakeQQ(confirm=False)
            history = Path(root) / "history"
            result = import_images(
                client,
                [path, path],
                should_stop=lambda: False,
                on_progress=lambda *_: None,
                history=history,
                delays=(0,),
            )
            self.assertEqual(result["status"], "paused")
            self.assertEqual(result["done"], 0)
            self.assertEqual(len(client.writes), 1)
            self.assertEqual(result["results"][0]["error"], "qq_add_unconfirmed")
            self.assertFalse(history.exists())

    def test_retry_skips_previous_confirmations_even_after_partial_failure(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root).resolve()
            paths = [directory / "first.png", directory / "second.png"]
            first = sample(paths[0])
            Image.new("RGB", (12, 12), "green").save(paths[1])
            second = paths[1].read_bytes()
            client = FakeQQ()
            request = client.request

            def fail_on_second(method, params=None, **options):
                if method == "add" and Path(params["path"]).read_bytes() == second:
                    raise StickerApiError("qq_timeout")
                return request(method, params, **options)

            client.request = fail_on_second
            options = dict(history=directory / "history", delays=(0,),
                           should_stop=lambda: False, on_progress=lambda *_: None)
            result = import_images(client, paths, **options)
            self.assertEqual((result["status"], result["done"]), ("paused", 1))
            self.assertTrue((options["history"] / hashlib.sha256(first).hexdigest()).is_file())
            self.assertFalse((options["history"] / hashlib.sha256(second).hexdigest()).exists())

            reopened = FakeQQ()
            result = import_images(reopened, paths, **options)
            self.assertEqual(result["done"], 2)
            self.assertEqual(result["results"][0]["status"], "already_exists")
            self.assertEqual(reopened.writes, [second])

    def test_qq_history_follows_bytes_across_sessions_and_is_scoped_to_account(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root).resolve()
            path = directory / "a.png"
            data = sample(path)
            exports = directory / "library"
            exports.mkdir()
            renamed = exports / "renamed.png"
            renamed.write_bytes(data)
            args = build_parser().parse_args([
                "desktop", "--work-dir", root, "--exports", str(directory / "default"),
            ])
            desktop = Desktop(args)
            desktop._folders.append(exports)
            account = "12345"
            desktop._qq_bridge.connection = lambda: {"state": "succeeded", "account": account}
            options = {"should_stop": lambda: False, "on_progress": lambda *_: None, "delays": (0,)}
            result = import_images(FakeQQ(), [path], history=desktop._qq_history(), **options)
            self.assertTrue(result["ok"])
            self.assertTrue(desktop.library("qq")["items"][0]["imported"])

            reopened = FakeQQ()
            result = import_images(reopened, [renamed], history=desktop._qq_history(), **options)
            self.assertEqual(result["results"][0]["status"], "already_exists")
            self.assertEqual(reopened.writes, [])
            account = "54321"
            self.assertFalse(desktop.library("qq")["items"][0]["imported"])
            result = import_images(reopened, [renamed], history=desktop._qq_history(), **options)
            self.assertTrue(result["ok"])
            self.assertEqual(reopened.writes, [data])

    def test_qq_account_transfer_limits_selection_and_checks_the_target(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root).resolve()
            local = directory / "local"
            local.mkdir()
            data = sample(local / "source.gif")
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(directory / "work"),
                "--exports", str(directory / "exports"),
            ]))
            desktop._folders.append(local)
            bridge = desktop._qq_bridge
            self.addCleanup(bridge.close)
            source = FakeQQ(account="12345")
            source.items = [{"emojiId": "original"}]
            bridge.connection = Mock(return_value={"state": "succeeded", "account": "12345"})
            bridge.request = Mock(side_effect=source.request)

            with desktop._export_session(), patch(
                "stickercarry.qq_bridge.favorite_image", return_value=data
            ):
                self.assertTrue(desktop.export_qq()["ok"])
                desktop._worker.join(5)
                exported = desktop.task()["result"]
                self.assertEqual(exported["account"], "12345")
                library = desktop.library("qq")
                folder = next(folder for folder in library["folders"] if folder["depth"] == 2)
                self.assertEqual((folder["platform"], folder["account"]), ("qq", "12345"))

                self.assertEqual(
                    desktop.register(None, "qq", "12345", "12345")["error"],
                    "same_transfer_account",
                )
                self.assertFalse(desktop.register(
                    [(local / "source.gif").as_uri()], "qq", "12345", "67890"
                )["ok"])
                self.assertTrue(desktop.register(None, "qq", "12345", "67890")["ok"])
                desktop._worker.join(5)
                self.assertEqual(desktop.task()["result"]["error"], "target_account_changed")
                self.assertEqual(source.writes, [])

                self.assertTrue(desktop.logout("qq")["ok"])
                bridge.connection.return_value = {"state": "succeeded", "account": "67890"}
                self.assertTrue(desktop.register(None, "qq", "12345", "67890")["ok"])
                desktop._worker.join(5)
                self.assertEqual(desktop.task()["result"]["error"], "target_account_changed")
                self.assertEqual(source.writes, [])

                target = FakeQQ(account="67890")
                bridge.request.side_effect = target.request
                self.assertTrue(desktop.register(None, "qq", "12345", "67890")["ok"])
                desktop._worker.join(5)
                self.assertTrue(desktop.task()["result"]["ok"])
                self.assertEqual(target.writes, [data])
                add = next(call for call in bridge.request.call_args_list if call.args[0] == "add")
                self.assertEqual(add.args[1]["account"], "67890")
                self.assertEqual(
                    desktop.task()["confirmed_ids"],
                    [Path(exported["paths"][0]).as_uri()],
                )

    def test_wechat_account_transfer_reuses_exports_after_switching_profiles(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root).resolve()
            (directory / "work").mkdir()
            data = sample(directory / "original.png")
            desktop = Desktop(build_parser().parse_args([
                "desktop", "--work-dir", str(directory / "work"),
                "--exports", str(directory / "exports"),
            ]))
            source = FakeWechat({"original": data}, "wxid_source")
            target = FakeWechatRegistration("wxid_target")
            with desktop._export_session(), patch(
                "stickercarry.desktop.make_client", side_effect=[source, target]
            ):
                self.assertTrue(desktop.export_wechat()["ok"])
                desktop._worker.join(5)
                exported = desktop.task()["result"]
                self.assertEqual(exported["account"], "wxid_source")
                self.assertTrue(desktop.logout("wechat")["ok"])
                self.assertEqual(desktop.connection("wechat")["account"], "wxid_target")
                item = desktop.library("wechat")["items"][0]
                self.assertFalse(item["imported"])
                self.assertTrue(desktop.register(
                    [item["id"]], "wechat", "wxid_source", "wxid_other"
                )["ok"])
                desktop._worker.join(5)
                self.assertEqual(desktop.task()["result"]["error"], "target_account_changed")
                self.assertNotIn(("POST", "/uploads"), target.requests)

                self.assertTrue(desktop.register(
                    [item["id"]], "wechat", "wxid_source", "wxid_target"
                )["ok"])
                desktop._worker.join(5)
                self.assertTrue(desktop.task()["result"]["ok"])
                self.assertIn(("POST", "/custom-stickers"), target.requests)
                self.assertTrue(desktop.library("wechat")["items"][0]["imported"])
                self.assertFalse(source.imported(
                    desktop._pipeline.work_dir / "sticker-api",
                    hashlib.sha256(data).hexdigest(),
                ))

    def test_wechat_checkpoints_only_confirmed_imports_and_reads_legacy_history(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            path = directory / "image.png"
            digest = hashlib.sha256(sample(path)).hexdigest()
            client = FakeWechatRegistration("wechat-one", complete=False)
            with self.assertRaisesRegex(StickerApiError, "registration_unconfirmed"):
                client.register_image(path, digest, directory, lambda: False)
            self.assertFalse(client.imported(directory, digest))
            client.complete = True
            record = client.register_image(path, digest, directory, lambda: False)
            self.assertEqual(record["cleanup_error"], "http_503:uploads")
            self.assertTrue(client.imported(directory, digest))

            reopened = FakeWechatRegistration("wechat-one")
            self.assertTrue(reopened.imported(directory, digest))
            self.assertEqual(reopened.register_image(path, digest, directory, lambda: False)["status"], "already_exists")
            self.assertEqual(reopened.requests, [])
            self.assertFalse(FakeWechatRegistration("wechat-two").imported(directory, digest))

            old_journal = directory / f"{client._journal_key(digest)}.json"
            old_journal.write_text(json.dumps({"job_id": "register", "upload_released": True}))
            self.assertTrue(reopened.imported(directory, digest))
