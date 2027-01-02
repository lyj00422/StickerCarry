import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from stickercarry.cli import build_parser
from stickercarry.desktop import Desktop
from stickercarry.pipeline import Pipeline
from stickercarry.sticker_api import EmbeddedStickerApi, StickerApiError

try:
    import _qqwx_native
except ImportError:
    _qqwx_native = None


class ClientSelectionTests(unittest.TestCase):
    def test_desktop_uses_embedded_backend_by_default(self):
        args = build_parser().parse_args(["desktop"])
        self.assertNotIn("port", vars(args))
        self.assertNotIn("token_file", vars(args))
        self.assertEqual(args.account, "qq-wx-test")

    def test_login_failure_reports_only_step_and_numeric_service_code(self):
        client = Mock()
        client._request.side_effect = [
            {"authenticated": False},
            {"state": "failed", "result": {
                "code": "login_failed", "service": "account_authentication",
                "serviceCode": -1, "session": "sensitive", "database": "local-path",
            }},
        ]
        args = build_parser().parse_args(["desktop"])
        self.assertEqual(Desktop(args)._login_state(client, "attempt"), {
            "state": "failed", "code": "login_failed",
            "service": "account_authentication", "serviceCode": -1,
        })

    def test_503_keeps_stage_and_public_error_code(self):
        client = EmbeddedStickerApi.__new__(EmbeddedStickerApi)
        client._prefix = "/v1/accounts/test"
        client._backend = Mock()
        for payload, expected in (
            ({"error": {"code": "media_queue_full"}}, "http_503:jobs:media_queue_full"),
            ({"error": {"code": "private path or data"}}, "http_503:jobs"),
            ([], "http_503:jobs"),
        ):
            with self.subTest(payload=payload):
                client._backend.request.return_value = 503, json.dumps(payload).encode()
                with self.assertRaises(StickerApiError) as error:
                    client._request("GET", "/jobs/private_job_id")
                self.assertEqual(str(error.exception), expected)

    def test_failed_request_keeps_operation_but_omits_private_data(self):
        client = EmbeddedStickerApi.__new__(EmbeddedStickerApi)
        client._prefix = "/v1/accounts/private_account"
        client._backend = Mock()
        data = {"error": {"code": "invalid_request", "message": "sensitive"}}
        client._backend.request.return_value = 400, json.dumps(data).encode()
        with self.assertRaises(StickerApiError) as error:
            client._request("GET", "/jobs/private_id?token=secret")
        self.assertEqual(str(error.exception), "http_400:jobs:invalid_request")

    def test_saved_wechat_session_restores_without_starting_qr(self):
        with tempfile.TemporaryDirectory() as temporary:
            args = build_parser().parse_args(["desktop", "--work-dir", temporary])
            desktop = Desktop(args)
            client = Mock()
            desktop._client = client
            desktop._login_path = Path(temporary) / "login.json"

            client._request.return_value = {
                "authenticated": False,
                "connection": "reconnecting",
            }
            self.assertEqual(desktop.connection("wechat"), {"state": "reconnecting"})
            self.assertEqual(desktop.login(start=True), {"state": "reconnecting"})
            client._request.assert_called_with("GET", "")
            self.assertFalse(desktop._login_path.exists())

            client._request.return_value = {
                "authenticated": True,
                "connection": "online",
            }
            self.assertEqual(desktop.connection("wechat"), {"state": "succeeded"})
            self.assertEqual(desktop.login(start=True), {"state": "succeeded"})
            self.assertFalse(desktop._login_path.exists())

    def test_wechat_rechecks_live_session_after_login_finishes(self):
        client = Mock()
        client._request.side_effect = [
            {"authenticated": False},
            {"state": "succeeded"},
            {"authenticated": True},
        ]
        args = build_parser().parse_args(["desktop"])
        self.assertEqual(
            Desktop(args)._login_state(client, "attempt"), {"state": "succeeded"}
        )

    def test_retired_wechat_login_attempt_allows_a_new_qr(self):
        with tempfile.TemporaryDirectory() as temporary:
            args = build_parser().parse_args(["desktop", "--work-dir", temporary])
            desktop = Desktop(args)
            desktop._client = client = Mock()
            desktop._login_path = Path(temporary) / "login.json"
            desktop._save_login("old-key", "old-attempt")
            client._id.side_effect = lambda value: value["id"]
            client._request.side_effect = [
                {"authenticated": False},
                StickerApiError("http_410:login-attempts:operation_expired"),
                {"id": "new-attempt"},
            ]
            self.assertEqual(desktop.login(start=True), {"state": "starting"})
            self.assertEqual(client._request.call_args.args, ("POST", "/login-attempts"))
            self.assertNotEqual(client._request.call_args.kwargs["key"], "old-key")
            self.assertEqual(desktop._load_login(client)[1], "new-attempt")


@unittest.skipIf(_qqwx_native is None, "install the native wheel first")
class NativeStickerTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows inherited permissions")
    def test_default_store_refuses_unrecognized_existing_directory(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            os.environ, LOCALAPPDATA=temporary
        ):
            root = Path(temporary) / "QQ-WX-Bridge" / "wechat-embedded"
            root.mkdir(parents=True)
            unrelated = root / "notes.txt"
            unrelated.write_text("preserve")
            args = build_parser().parse_args(["desktop", "--work-dir", temporary])
            app = Desktop(args)
            self.assertEqual(app.connection("wechat")["code"], "native_store_unknown")
            self.assertTrue(app.login()["canSeparate"])
            self.assertEqual(app.login(separate=True), {"state": "idle"})
            del app
            self.assertEqual(Desktop(args).connection("wechat"), {"state": "idle"})
            separate = Path(temporary) / "StickerCarry" / "wechat-embedded"
            self.assertTrue((separate / "registry.sqlite").is_file())
            self.assertEqual(unrelated.read_text(), "preserve")
            self.assertEqual(list(root.iterdir()), [unrelated])

    @unittest.skipUnless(os.name == "nt", "Windows inherited permissions")
    def test_interrupted_first_launch_keeps_empty_lock_and_opens_store(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            os.environ, LOCALAPPDATA=temporary
        ):
            root = Path(temporary) / "QQ-WX-Bridge" / "wechat-embedded"
            root.mkdir(parents=True)
            lock = root / "owner.lock"
            lock.touch()
            original = lock.stat()
            args = build_parser().parse_args(["desktop", "--work-dir", temporary])
            self.assertEqual(Desktop(args).connection("wechat"), {"state": "idle"})
            self.assertTrue(os.path.samestat(original, lock.stat()))
            self.assertTrue((root / "registry.sqlite").is_file())

    def test_busy_store_never_switches_to_another_directory(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            os.environ, LOCALAPPDATA=temporary
        ):
            args = build_parser().parse_args(["desktop", "--work-dir", temporary])
            owner = Desktop(args)
            self.assertEqual(owner.connection("wechat"), {"state": "idle"})
            app = Desktop(args)
            for separate in (False, True):
                result = app.login(separate=separate)
                self.assertEqual(result["code"], "native_store_busy")
                self.assertEqual(result["step"], "store")
                self.assertNotIn("canSeparate", result)
            self.assertFalse((Path(temporary) / "StickerCarry").exists())
            del owner
            self.assertEqual(app.login(separate=True), {"state": "idle"})
            self.assertFalse(app._separate_store.exists())
            del app

    @unittest.skipUnless(os.name == "nt", "Windows read-only file errors")
    def test_read_only_store_reports_exact_file_stage_without_a_path(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            os.environ, LOCALAPPDATA=temporary
        ):
            args = build_parser().parse_args(["desktop", "--work-dir", temporary])
            self.assertEqual(Desktop(args).connection("wechat"), {"state": "idle"})
            root = Path(temporary) / "QQ-WX-Bridge" / "wechat-embedded"
            for name, code in (
                ("owner.lock", "native_store_lock:os_5"),
                ("registry.sqlite", "native_registry_access:os_5"),
            ):
                with self.subTest(name=name):
                    path = root / name
                    path.chmod(0o444)
                    try:
                        self.assertEqual(Desktop(args).login(), {
                            "state": "error", "step": "store", "code": code, "canSeparate": True,
                        })
                    finally:
                        path.chmod(0o600)

    @unittest.skipUnless(os.name == "nt", "Windows inherited permissions")
    def test_default_store_repairs_inherited_permissions_and_preserves_data(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            os.environ, LOCALAPPDATA=temporary
        ):
            root = Path(temporary) / "QQ-WX-Bridge" / "wechat-embedded"
            root.mkdir(parents=True)
            args = build_parser().parse_args(["desktop", "--work-dir", temporary])
            app = Desktop(args)
            self.assertEqual(app.connection("wechat"), {"state": "idle"})
            del app
            original = root.with_name("original")
            root.rename(original)
            shutil.copytree(original, root)
            app = Desktop(args)
            self.assertEqual(app.connection("wechat"), {"state": "idle"})
            del app
            for name in ("storage-key", "cursor-key"):
                self.assertEqual((original / name).read_bytes(), (root / name).read_bytes())

    def test_invalid_database_is_distinct_from_busy_storage(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary) / "private"
            owner = EmbeddedStickerApi("holder", profile)
            del owner
            database = profile / "registry.sqlite"
            self.assertTrue(database.is_file())
            database.write_bytes(b"not a database" * 100)
            with self.assertRaises(StickerApiError) as error:
                EmbeddedStickerApi("holder", profile)
            self.assertIn(str(error.exception), (
                "native_store_validation", "native_store_error:sqlite_26",
            ))

    def test_storage_lock_has_its_own_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary) / "private"
            owner = EmbeddedStickerApi("holder", profile)
            try:
                with self.assertRaises(StickerApiError) as error:
                    EmbeddedStickerApi("second", profile)
                self.assertEqual(str(error.exception), "native_store_busy")
            finally:
                del owner

    def test_prepare_offline_and_reopen_with_same_operation(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            profile = directory / "wechat"
            client = EmbeddedStickerApi("embedded-test", profile, wait=10)
            self.assertFalse(client._request("GET", "")["authenticated"])
            for route in ("/groups", "/messages", "/calls"):
                with self.subTest(route=route):
                    with self.assertRaisesRegex(StickerApiError, "http_404"):
                        client._request("GET", route)
            image = directory / "test.png"
            Image.new("RGBA", (24, 24), (25, 100, 175, 255)).save(image)
            data = image.read_bytes()
            source = client._upload(data, ".png")
            payload = {"sourceId": source, "fit": True}
            job = client._request(
                "POST", "/sticker-preparations", payload=payload, key="test-prepare"
            )
            preparation = f"/sticker-preparations/{job['id']}"
            completed = client._wait_job(preparation, lambda: False)
            self.assertEqual(completed["state"], "available")
            expected_namespace = client.journal_namespace
            del client

            client = EmbeddedStickerApi("embedded-test", profile, wait=10)
            self.assertEqual(client.journal_namespace, expected_namespace)
            self.assertEqual(client._request("GET", preparation)["state"], "available")
            repeated = client._request(
                "POST", "/sticker-preparations", payload=payload, key="test-prepare"
            )
            self.assertEqual(repeated["id"], job["id"])
            with self.assertRaisesRegex(StickerApiError, "http_404"):
                client._request("GET", "/login-attempts/missing-attempt")
            status, body = client._backend.request(
                "GET",
                "/v1/accounts/embedded-test/login-attempts/missing-attempt",
                b"",
                None,
                None,
                4096,
            )
            self.assertEqual(status, 404)
            self.assertIn("code", json.loads(body)["error"])
            for revision, code in ((None, "http_428"), ("bad-tag", "http_400")):
                with self.assertRaisesRegex(StickerApiError, code):
                    client._request(
                        "PATCH",
                        "/custom-stickers/" + "a" * 32,
                        payload={"position": {"afterId": None}},
                        key="test-placement",
                        if_match=revision,
                    )
            result = Pipeline(directory / "tasks").register_api(
                client,
                entries=[
                    {"path": str(image), "sha256": hashlib.sha256(data).hexdigest()}
                ],
            )
            self.assertEqual(result["done"], 0)
            self.assertEqual(result["status"], "paused")
            del client


if __name__ == "__main__":
    unittest.main()
