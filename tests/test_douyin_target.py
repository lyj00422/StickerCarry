"""抖音目标适配器：上传 + 收藏两步链路的单元测试（全部走 mock，不触网）。"""

import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from stickercarry import douyin_target
from stickercarry.sticker_api import StickerApiError

_UPLOAD = "https://www.douyin.com/aweme/v1/web/im/resource/upload/"
_COLLECT = "https://www.douyin.com/aweme/v1/web/im/resource/collect/"


def _png(path, size=(240, 240), color=(255, 0, 0, 255)):
    image = Image.new("RGBA", size, color)
    image.save(path, format="PNG")
    return path


class PrepareSourceTests(unittest.TestCase):
    def test_reads_png_and_reports_digests_and_size(self):
        with TemporaryDirectory() as folder:
            path = _png(Path(folder) / "a.png", (240, 180))
            source = douyin_target.prepare_source(path)
        self.assertEqual(source["extension"], ".png")
        self.assertEqual(source["mime"], "image/png")
        self.assertEqual((source["width"], source["height"]), (240, 180))
        self.assertEqual(len(source["md5"]), 32)
        self.assertEqual(len(source["sha256"]), 64)

    def test_rejects_unknown_payload(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "a.txt"
            path.write_bytes(b"not an image at all")
            with self.assertRaises(StickerApiError) as caught:
                douyin_target.prepare_source(path)
        self.assertEqual(str(caught.exception), "image_format_unsupported")

    def test_missing_file_maps_to_batch_file_changed(self):
        with self.assertRaises(StickerApiError) as caught:
            douyin_target.prepare_source("/nonexistent/sticker.png")
        self.assertEqual(str(caught.exception), "batch_file_changed")


class EndpointGateTests(unittest.TestCase):
    def test_unresolved_endpoint_refuses_to_guess(self):
        with patch.object(douyin_target, "_API_UPLOAD", ""), patch.object(
            douyin_target, "_API_COLLECT", ""
        ):
            with self.assertRaises(StickerApiError) as caught:
                douyin_target._endpoint("upload")
        self.assertEqual(str(caught.exception), "douyin_target_unverified")

    def test_foreign_host_is_rejected(self):
        with patch.object(douyin_target, "_API_UPLOAD", "https://example.com/upload/"):
            with self.assertRaises(StickerApiError) as caught:
                douyin_target._endpoint("upload")
        self.assertEqual(str(caught.exception), "douyin_target_unverified")


class FindResourceTests(unittest.TestCase):
    def test_locates_nested_upload_result_and_aliases(self):
        payload = {
            "status_code": 0,
            "data": {"image": {"tos_uri": "tos-cn-i-0813/abc", "file_md5": "deadbeef"}},
        }
        resource = douyin_target._find_resource(payload)
        self.assertEqual(resource["uri"], "tos-cn-i-0813/abc")
        self.assertEqual(resource["md5"], "deadbeef")

    def test_returns_empty_when_absent(self):
        self.assertEqual(douyin_target._find_resource({"status_code": 0}), {})


class ImportFilesTests(unittest.TestCase):
    def _run(self, paths, responses, should_stop=lambda: False):
        seen = []

        def fake_post(session, endpoint, params, body, mime):
            seen.append((endpoint, mime))
            result = responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with patch.object(douyin_target, "_API_UPLOAD", _UPLOAD), patch.object(
            douyin_target, "_API_COLLECT", _COLLECT
        ), patch.object(douyin_target, "_post", fake_post), patch.object(
            douyin_target, "_session", lambda cookie: FakeSession()
        ):
            result = douyin_target.import_files(
                paths, cookie="sessionid=fixture", should_stop=should_stop,
                on_progress=None,
            )
        return result, seen

    def test_two_step_success_reports_uri_per_item(self):
        with TemporaryDirectory() as folder:
            paths = [_png(Path(folder) / "a.png", (240, 240)),
                     _png(Path(folder) / "b.png", (64, 64))]
            responses = [
                {"status_code": 0, "data": {"uri": "tos/aaa", "md5": "aa"}},
                {"status_code": 0},
                {"status_code": 0, "data": {"uri": "tos/bbb", "md5": "bb"}},
                {"status_code": 0},
            ]
            result, seen = self._run(paths, responses)

        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "done")
        self.assertEqual([item["uri"] for item in result["items"]], ["tos/aaa", "tos/bbb"])
        self.assertTrue(all(item["ok"] for item in result["items"]))
        self.assertEqual(len(seen), 4)
        self.assertTrue(seen[0][1].startswith("multipart/form-data; boundary="))
        self.assertEqual(seen[1][1], "application/x-www-form-urlencoded")

    def test_rejected_collect_marks_partial_with_code(self):
        with TemporaryDirectory() as folder:
            paths = [_png(Path(folder) / "a.png")]
            responses = [
                {"status_code": 0, "data": {"uri": "tos/aaa", "md5": "aa"}},
                StickerApiError("douyin_target_rejected:2154"),
            ]
            result, _ = self._run(paths, responses)

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["items"][0]["error"], "douyin_target_rejected:2154")

    def test_missing_md5_in_upload_response_stops_before_collect(self):
        with TemporaryDirectory() as folder:
            paths = [_png(Path(folder) / "a.png")]
            result, seen = self._run(paths, [{"status_code": 0, "data": {"uri": "tos/aaa"}}])

        self.assertEqual(len(seen), 1)
        self.assertEqual(result["items"][0]["error"], "douyin_upload_incomplete")

    def test_stop_request_short_circuits_with_cancelled(self):
        with TemporaryDirectory() as folder:
            paths = [_png(Path(folder) / "a.png")]
            result, seen = self._run(paths, [], should_stop=lambda: True)

        self.assertEqual(seen, [])
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
