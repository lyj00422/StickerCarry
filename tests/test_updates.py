import io
import json
import unittest
from unittest.mock import patch
from urllib.error import URLError

from qq_wx_bridge import updates


class UpdateTests(unittest.TestCase):
    def test_only_a_newer_stable_numeric_version_is_reported(self):
        with patch.object(updates, "__version__", "1.2.0"), patch.object(updates, "urlopen") as fetch:
            for release, expected in (
                ({"tag_name": "v1.10.0"}, {"current": "1.2.0", "tag": "v1.10.0"}),
                ({"tag_name": "v1.2.0"}, None),
                ({"tag_name": "v1.1.9"}, None),
                ({"tag_name": "v2.0.0", "draft": True}, None),
                ({"tag_name": "v2.0.0", "prerelease": True}, None),
                ({"tag_name": "v2.0.0-rc.1"}, None),
                ({"tag_name": "https://example.org/"}, None),
                ([], None),
            ):
                with self.subTest(release=release):
                    fetch.return_value = io.BytesIO(json.dumps(release).encode())
                    self.assertEqual(updates.check(), expected)
            request = fetch.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.github.com/repos/lyj00422/StickerCarry/releases/latest")
            self.assertEqual(fetch.call_args.kwargs, {"timeout": 5})

    def test_network_errors_and_invalid_bodies_do_not_prompt(self):
        with patch.object(updates, "urlopen", side_effect=URLError("offline")):
            self.assertIsNone(updates.check())
        for payload in (b"not json", b" " * (updates._MAX_RESPONSE + 1)):
            with patch.object(updates, "urlopen", return_value=io.BytesIO(payload)):
                self.assertIsNone(updates.check())

    def test_release_button_opens_only_the_project_release_page(self):
        with patch.object(updates, "__version__", "1.0.0"), patch.object(updates.webbrowser, "open", return_value=True) as open_url:
            self.assertFalse(updates.open_release("v2.0.0/../../../"))
            self.assertFalse(updates.open_release("v1.0.0"))
            open_url.assert_not_called()
            self.assertTrue(updates.open_release("v1.0.1"))
            open_url.assert_called_once_with("https://github.com/lyj00422/StickerCarry/releases/tag/v1.0.1")
