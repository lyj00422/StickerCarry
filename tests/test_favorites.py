import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from qq_wx_bridge import qq_bridge, qq_source, wechat_source
from qq_wx_bridge.cli import build_parser
from qq_wx_bridge.desktop import Desktop
from qq_wx_bridge.sticker_api import StickerApiError, _StickerOperations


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
    def test_qq_switch_exports_separate_accounts_under_one_library_folder(self):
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
            for account, color in (("123456789", "red"), ("987654321", "blue")):
                source = qq_source.emoji_dir(root / "qq", account)
                source.mkdir(parents=True)
                Image.new("RGB", (12, 12), color).save(source / "same.png")
                bridge.connection.return_value = {
                    "state": "succeeded",
                    "account": account,
                }
                self.assertTrue(desktop.export_qq()["ok"])
                deadline = time.monotonic() + 5
                while desktop.task()["running"] and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(desktop.task()["result"]["copied"], 1)
                self.assertTrue((output / account / "same.png").is_file())
                self.assertTrue(desktop.logout("qq")["ok"])
            library = desktop.library("wechat")
            self.assertEqual([item["count"] for item in library["folders"]], [2, 1, 1])
            self.assertEqual(
                {item["parent"] for item in library["folders"][1:]}, {str(output)}
            )

    def test_wechat_logout_opens_a_new_profile_slot_across_restarts(self):
        with tempfile.TemporaryDirectory() as temp:
            args = build_parser().parse_args(
                ["desktop", "--work-dir", temp, "--exports", temp]
            )
            original = Mock(journal_namespace="original")
            next_client = Mock(journal_namespace="next")
            with patch(
                "qq_wx_bridge.desktop.make_client", side_effect=[original, next_client]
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
