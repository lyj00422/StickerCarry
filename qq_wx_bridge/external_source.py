"""Stage external sticker sources for the destination adapters."""

import hashlib
import re
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile

from . import media, telegram_stickers, xiaohongshu_source
from .qq_source import image_format
from .sticker_api import MAX_SOURCE_BYTES, StickerApiError

NAMES = {
    "douyin": "抖音表情",
    "xiaohongshu": "小红书私信表情",
    "telegram": "Telegram 表情",
    "local": "本地表情",
}
IMAGE_EXTENSIONS = {".jpg", ".png", ".gif", ".webp"}
DOUYIN_CDN = ("douyinpic.com", "douyinstatic.com", "byteimg.com", "bytecdn.cn", "douyincdn.com")


def _check_douyin_media_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme != "https" or parts.username is not None or parts.port is not None
        or not any(host == domain or host.endswith("." + domain) for domain in DOUYIN_CDN)
    ):
        raise StickerApiError("douyin_image_unavailable")


class _DouyinRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        _check_douyin_media_url(newurl)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def _download_douyin_image(url):
    _check_douyin_media_url(url)
    request = Request(url, headers={"Referer": "https://www.douyin.com/"})
    try:
        with build_opener(_DouyinRedirects()).open(request, timeout=15) as response:
            return _read_image(response)
    except (URLError, TimeoutError, ValueError):
        raise StickerApiError("douyin_image_unavailable") from None


def _read_image(stream):
    data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise StickerApiError("image_source_too_large")
    return data


def _archive_images(path, should_stop):
    with ZipFile(path) as archive:
        for item in archive.infolist():
            if should_stop():
                break
            name = Path(item.filename.replace("\\", "/")).name
            if item.is_dir() or Path(name).suffix.lower() not in IMAGE_EXTENSIONS | {".jpeg"}:
                continue
            try:
                with archive.open(item) as stream:
                    yield name, _read_image(stream), None
            except StickerApiError as error:
                yield name, None, str(error)
            except (OSError, BadZipFile, RuntimeError):
                yield name, None, "source_read_failed"


def _local_images(paths, should_stop):
    for path in paths:
        if should_stop():
            return
        if path.suffix.lower() == ".zip" and not path.is_dir():
            try:
                yield from _archive_images(path, should_stop)
            except (BadZipFile, OSError):
                yield path.name, None, "source_archive_invalid"
            continue
        images = media.scan_images(path) if path.is_dir() else (path,)
        for image in images:
            if should_stop():
                return
            try:
                with image.open("rb") as stream:
                    yield image.name, _read_image(stream), None
            except StickerApiError as error:
                yield image.name, None, str(error)
            except OSError:
                yield image.name, None, "source_read_failed"


def _douyin_images(cookie, should_stop):
    from . import douyin_source

    try:
        for name, url in douyin_source.collection(cookie, should_stop=should_stop):
            if should_stop():
                return
            try:
                yield name, _download_douyin_image(url), None
            except StickerApiError as error:
                yield name, None, str(error)
            except (OSError, ValueError):
                yield name, None, "douyin_image_unavailable"
    except StickerApiError as error:
        yield "抖音收藏列表", None, str(error)


def collect(source, output, *, paths=(), cookie="", token="", pack="", should_stop, on_progress):
    """Preserve original bytes, deduplicate each source on disk, and report failures."""
    output.mkdir(parents=True, exist_ok=True)
    added = reused = 0
    failed = []
    existing = {
        path.stem.rsplit("-", 1)[-1]
        for path in output.iterdir() if path.suffix in IMAGE_EXTENSIONS and path.is_file()
    }
    if pack:
        images = telegram_stickers.pack_stickers(token, pack, should_stop)
    elif cookie:
        images = _douyin_images(cookie, should_stop)
    elif source == "xiaohongshu":
        images = xiaohongshu_source.backup_stickers(paths, should_stop)
    else:
        images = _local_images(paths, should_stop)
    for index, (name, data, error) in enumerate(images, 1):
        extension = image_format(data) if data else None
        if error or extension not in IMAGE_EXTENSIONS:
            failed.append({"index": index, "name": name, "error": error or "source_image_unsupported"})
        else:
            digest = hashlib.sha256(data).hexdigest()
            if digest in existing:
                reused += 1
            else:
                stem = re.sub(r"[^\w .()-]", "_", Path(name).stem)[:48].strip(" .") or "表情"
                destination = output / f"{stem}-{digest}{extension}"
                temporary = destination.with_suffix(".tmp")
                try:
                    temporary.write_bytes(data)
                    temporary.replace(destination)
                except OSError:
                    failed.append({"index": index, "name": name, "error": "source_write_failed"})
                else:
                    existing.add(digest)
                    added += 1
                finally:
                    temporary.unlink(missing_ok=True)
        on_progress(index, added + reused, {})
    return {
        "ok": bool(added or reused),
        "added": added,
        "reused": reused,
        "failed": failed,
        "cancelled": should_stop(),
    }
