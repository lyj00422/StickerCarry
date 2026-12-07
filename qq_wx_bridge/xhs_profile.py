"""Xiaohongshu sticker panel and Android XML lookup helpers.

The selectors describe the official app's sticker panel and the system photo
picker.  Everything is located from the live XML hierarchy; no screen position
is treated as a stable identity.
"""

import re
from hashlib import sha256
from io import BytesIO
from xml.etree import ElementTree

from PIL import Image, ImageStat

from .sticker_api import StickerApiError

PACKAGE = "com.xingin.xhs"
MAX_XML_BYTES = 8 * 1024 * 1024

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# Selectors are matched against the attributes of every <node>.  A required
# selector must resolve to exactly one node; otherwise the page is rejected.
PANEL = (
    {"text": "已添加的表情"},
    {"text_contains": "已添加的表情"},
)
PLUS = (
    {"content_desc": "+"},
    {"text": "+"},
    {"content_desc_contains": "添加表情"},
)
ALBUM_MENU = (
    {"text": "从相册选择"},
    {"text": "从相册添加"},
)
ALBUM_DROPDOWN = (
    {"text": "相册"},
    {"text": "全部"},
    {"content_desc": "全部"},
    {"text_fullmatch": r"XHSImport_[a-f0-9_]+(?:…|\.\.\.)?"},
)
PREVIEW = (
    {"text": "表情预览"},
    {"text_contains": "表情预览"},
)
ADD = (
    {"text": "添加"},
    {"content_desc": "添加"},
)
IMAGE_TILE = (
    {"resource_id_contains": "thumbnail"},
    {"resource_id_contains": "image"},
)
ACCOUNT = (
    {"resource_id_contains": "user_nickname"},
    {"resource_id_contains": "nickname"},
    {"resource_id_contains": "user_name"},
    {"resource_id_contains": "account_name"},
)


def album(name):
    """Match the album created for this batch, including a count suffix."""
    label = rf"{re.escape(name)}(?:\s+\d+)?"
    return ({"text_fullmatch": label}, {"content_desc_fullmatch": label})


def image(filename):
    """Prefer an explicit filename match from the picker."""
    return (
        {"content_desc_contains": filename},
        {"text_contains": filename},
    )


def _normalize(value):
    return "" if value is None else str(value)


def _matches(node_value, selector, *, contains=False):
    value = _normalize(node_value)
    wanted = _normalize(selector)
    return wanted in value if contains else value == wanted


def _node_matches(item, selector):
    for name, wanted in selector.items():
        if name.endswith("_fullmatch"):
            attribute = name.removesuffix("_fullmatch").replace("_", "-")
            if not re.fullmatch(wanted, _normalize(item.get(attribute)).strip()):
                return False
            continue
        if name.endswith("_contains"):
            attribute = name[: -len("_contains")]
            if attribute == "resource_id":
                attribute = "resource-id"
            elif attribute == "content_desc":
                attribute = "content-desc"
            if not _matches(item.get(attribute), wanted, contains=True):
                return False
            continue
        attribute = {
            "resource_id": "resource-id",
            "content_desc": "content-desc",
        }.get(name, name)
        if attribute == "clickable":
            if (item.get("clickable") == "true") != bool(wanted):
                return False
            continue
        if not _matches(item.get(attribute), wanted):
            return False
    return True


class XmlPage:
    """A single uiautomator hierarchy dump."""

    def __init__(self, xml):
        if not isinstance(xml, str):
            raise StickerApiError("xhs_page_mismatch")
        if len(xml.encode("utf-8", "replace")) > MAX_XML_BYTES:
            raise StickerApiError("xhs_page_mismatch")
        try:
            root = ElementTree.fromstring(xml)
        except (ElementTree.ParseError, ValueError):
            raise StickerApiError("xhs_page_mismatch") from None
        self._nodes = []
        for index, element in enumerate(root.iter("node")):
            item = dict(element.attrib)
            item["_key"] = index
            self._nodes.append(item)

    @property
    def nodes(self):
        return list(self._nodes)

    def find(self, selectors):
        if isinstance(selectors, dict):
            selectors = (selectors,)
        seen = set()
        found = []
        for selector in selectors:
            for item in self._nodes:
                if item["_key"] in seen:
                    continue
                if _node_matches(item, selector):
                    seen.add(item["_key"])
                    found.append(item)
        return found

    def panel_plus(self):
        """Locate the first add tile in current chat-panel layouts with hidden labels."""
        panel = self.unique(PANEL)
        _, _, _, panel_bottom = bounds(panel)
        candidates = []
        for item in self._nodes:
            if item.get("clickable") != "true":
                continue
            try:
                left, top, right, bottom = bounds(item)
            except StickerApiError:
                continue
            if top < panel_bottom or right - left < 32 or bottom - top < 32:
                continue
            candidates.append((top, left, item))
        if not candidates:
            raise StickerApiError("xhs_page_mismatch")
        first_row = min(top for top, _, _ in candidates)
        row = [entry for entry in candidates if entry[0] <= first_row + 8]
        return min(row, key=lambda entry: entry[1])[2]

    def unique(self, selectors, error="xhs_page_mismatch"):
        found = self.find(selectors)
        if len(found) != 1:
            raise StickerApiError(error)
        return found[0]


def bounds(item):
    match = _BOUNDS.fullmatch(_normalize(item.get("bounds")))
    if match is None:
        raise StickerApiError("xhs_page_mismatch")
    left, top, right, bottom = (int(value) for value in match.groups())
    if right <= left or bottom <= top:
        raise StickerApiError("xhs_page_mismatch")
    return left, top, right, bottom


def click_point(item):
    left, top, right, bottom = bounds(item)
    return (left + right) // 2, (top + bottom) // 2


def require_profile(version, size, rotation=None):
    """Accept installed app builds and display orientations the UI can inspect."""
    try:
        width, height = (int(value) for value in size)
    except (TypeError, ValueError):
        raise StickerApiError("xhs_display_unknown") from None
    if width <= 0 or height <= 0:
        raise StickerApiError("xhs_display_unknown")


def _clean_label(label):
    if not isinstance(label, str):
        return ""
    label = label.strip()
    if not 0 < len(label) <= 64 or _CONTROL.search(label):
        return ""
    return label


def account_identity(xml, label="", *, device=""):
    """Return (identity, source, display label) for the current account.

    Use a recognizable profile node when available, then an explicit label.
    A device fallback identifies the connection and does not identify the account.
    """
    found = XmlPage(xml).find(ACCOUNT) if xml else []
    if len(found) == 1:
        shown = _normalize(found[0].get("text")) or _normalize(
            found[0].get("content-desc")
        )
        shown = shown.strip()
        if shown:
            return sha256(shown.encode("utf-8")).hexdigest()[:12], "xml", shown
    label = _clean_label(label)
    if label:
        return (
            sha256(("label:" + label).encode("utf-8")).hexdigest()[:12],
            "label",
            label,
        )
    if device:
        return (
            sha256(("device:" + device).encode("utf-8")).hexdigest()[:12],
            "device",
            "小红书账号",
        )
    raise StickerApiError("xhs_account_required")


def verify_plus_screenshot(screenshot, size, node):
    """Check that the captured screen is the expected panel and has contrast.

    This is deliberately conservative: it verifies the screenshot dimensions
    and that the plus-button region is not a blank or uniform image.
    """
    try:
        width, height = (int(value) for value in size)
    except (TypeError, ValueError):
        raise StickerApiError("xhs_plus_screenshot_invalid") from None
    try:
        with Image.open(BytesIO(screenshot)) as image:
            image.load()
            if (image.width, image.height) not in ((width, height), (height, width)):
                raise StickerApiError("xhs_plus_screenshot_invalid")
            left, top, right, bottom = bounds(node)
            left = max(0, min(left, image.width - 1))
            top = max(0, min(top, image.height - 1))
            right = max(left + 1, min(right, image.width))
            bottom = max(top + 1, min(bottom, image.height))
            crop = image.crop((left, top, right, bottom)).convert("RGB")
    except StickerApiError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError):
        raise StickerApiError("xhs_plus_screenshot_invalid") from None
    if crop.width < 4 or crop.height < 4:
        raise StickerApiError("xhs_plus_screenshot_invalid")
    deviation = sum(ImageStat.Stat(crop).stddev)
    if deviation < 3:
        raise StickerApiError("xhs_plus_screenshot_invalid")
    return {"ok": True, "size": [crop.width, crop.height], "deviation": deviation}
