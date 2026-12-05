"""Read only native large expressions from xhs-dm-exporter backups.

The message and attachment selection follows Takami-You/xhs-dm-exporter.
See THIRD_PARTY_NOTICES.md for the source revision and license.
"""

import json
import re
from zipfile import BadZipFile, ZipFile

from .sticker_api import MAX_SOURCE_BYTES, StickerApiError

_METADATA_LIMIT = 64 * 1024 * 1024
_MEDIA_PATH = re.compile(r"images/[^/\\:]+")


def _read_file(directory, name):
    path = directory / name
    if path.resolve() != path:
        raise OSError("unsafe backup path")
    return path.open("rb")


def _load_json(open_file, name):
    with open_file(name) as stream:
        content = stream.read(_METADATA_LIMIT + 1)
    if len(content) > _METADATA_LIMIT:
        raise StickerApiError("xhs_backup_invalid")
    return json.loads(content)


def _expressions(open_file, *, zipped, should_stop):
    data = _load_json(open_file, "messages.json")
    if (
        data.get("schemaVersion") != 1
        or not data.get("exporter", "").startswith("XHS_DM_EXPORT_ASSISTANT ")
    ):
        raise StickerApiError("xhs_backup_invalid")
    if zipped:
        records = _load_json(open_file, "media-results.json")["resources"]
        catalog = {record["url"]: record for record in records}
    else:
        catalog = _load_json(open_file, "media-catalog.json")
    seen = set()
    for message in data["messages"]:
        if should_stop():
            return
        if message.get("kind") != "large-expression":
            continue
        for item in message.get("emojis", []):
            url = item.get("url")
            if item.get("role") != "expression" or not url or url in seen:
                continue
            seen.add(url)
            name = item.get("alt") or "小红书表情"
            record = catalog.get(url, {})
            path = record.get("path", "")
            if record.get("status") != "success" or not _MEDIA_PATH.fullmatch(path):
                yield name, None, "xhs_sticker_not_saved"
                continue
            try:
                with open_file(path) as stream:
                    content = stream.read(MAX_SOURCE_BYTES + 1)
            except (OSError, KeyError, BadZipFile, RuntimeError):
                yield name, None, "xhs_sticker_not_saved"
                continue
            if len(content) > MAX_SOURCE_BYTES:
                yield name, None, "image_source_too_large"
            else:
                yield name, content, None


def backup_stickers(paths, should_stop):
    for path in paths:
        if should_stop():
            break
        try:
            if path.is_dir():
                yield from _expressions(
                    lambda name: _read_file(path, name), zipped=False, should_stop=should_stop
                )
            else:
                with ZipFile(path) as archive:
                    yield from _expressions(archive.open, zipped=True, should_stop=should_stop)
        except (OSError, BadZipFile, ValueError, TypeError, AttributeError, KeyError, RuntimeError):
            yield path.name, None, "xhs_backup_invalid"
