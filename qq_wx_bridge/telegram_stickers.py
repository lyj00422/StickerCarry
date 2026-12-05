"""Read Telegram sticker sets and publish a set owned by a Telegram account."""

import io
import json
import re
from contextlib import closing
from hashlib import sha256
from pathlib import PurePosixPath

from curl_cffi import CurlError, CurlMime
from curl_cffi.requests import Session
from PIL import Image, ImageOps

from .sticker_api import MAX_SOURCE_BYTES, StickerApiError

_API = "https://api.telegram.org"
_STATIC_LIMIT = 512 * 1024
MAX_SET_SIZE = 50


def pack_name(link):
    if isinstance(link, str):
        match = re.fullmatch(
            r"(?:https://)?(?:t\.me|telegram\.me)/(?:addstickers|addemoji)/"
            r"([A-Za-z][A-Za-z0-9_]{0,63})/?(?:\?[^\s#]*)?",
            link.strip(),
        )
        if match:
            return match[1]
    raise StickerApiError("telegram_pack_link_invalid")


def validate_token(token):
    if not isinstance(token, str) or not re.fullmatch(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,128}", token):
        raise StickerApiError("telegram_token_invalid")


class _Bot:
    def __init__(self, session, token):
        self.session = session
        self.token = token

    def call(self, method, *, optional=False, files=None, **params):
        url = f"{_API}/bot{self.token}/{method}"
        try:
            if files:
                with closing(CurlMime()) as form:
                    for key, value in params.items():
                        data = value if isinstance(value, str) else json.dumps(value)
                        form.addpart(key, data=data.encode("utf-8"))
                    for name, data in files.items():
                        form.addpart(name, filename=name, content_type="image/webp", data=data)
                    response = self.session.post(url, multipart=form, timeout=120, allow_redirects=False)
            else:
                response = self.session.post(url, json=params, timeout=20, allow_redirects=False)
            payload = response.json()
        except CurlError:
            raise StickerApiError("telegram_network_error") from None
        except ValueError:
            raise StickerApiError("telegram_response_invalid") from None
        if not isinstance(payload, dict):
            raise StickerApiError("telegram_response_invalid")
        if payload.get("ok") is True:
            if "result" not in payload:
                raise StickerApiError("telegram_response_invalid")
            return payload["result"]
        code = payload.get("error_code")
        detail = str(payload.get("description", "")).partition(": ")[2].strip().lower()
        if code == 400 and detail in {"stickerset_invalid", "sticker set not found"}:
            if optional:
                return None
            raise StickerApiError("telegram_pack_not_found")
        if code in (401, 404):
            raise StickerApiError("telegram_token_invalid")
        if code == 429:
            raise StickerApiError("telegram_rate_limited")
        if detail in {"user not found", "peer_id_invalid", "user_id_invalid", "chat not found"}:
            raise StickerApiError("telegram_owner_unavailable")
        raise StickerApiError("telegram_request_failed")

    def sticker_set(self, name, *, optional=False):
        result = self.call("getStickerSet", optional=optional, name=name)
        if result is None and optional:
            return None
        if (not isinstance(result, dict) or not isinstance(result.get("name"), str)
                or not isinstance(result.get("stickers"), list)):
            raise StickerApiError("telegram_response_invalid")
        return result

    def download_sticker(self, sticker):
        file_id = sticker.get("file_id")
        if not isinstance(file_id, str) or not file_id:
            raise StickerApiError("telegram_response_invalid")
        info = self.call("getFile", file_id=file_id)
        if not isinstance(info, dict):
            raise StickerApiError("telegram_response_invalid")
        path = info.get("file_path")
        if not isinstance(path, str) or not re.fullmatch(
            r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.(?:webp|png)", path
        ):
            raise StickerApiError("telegram_sticker_unsupported")
        size = info.get("file_size", 0)
        if not isinstance(size, int) or size < 0:
            raise StickerApiError("telegram_response_invalid")
        if size > MAX_SOURCE_BYTES:
            raise StickerApiError("image_source_too_large")
        url = f"{_API}/file/bot{self.token}/{path}"
        data = bytearray()
        try:
            with self.session.stream("GET", url, timeout=20, allow_redirects=False) as response:
                if response.status_code != 200:
                    raise StickerApiError("telegram_download_failed")
                for chunk in response.iter_content():
                    data.extend(chunk)
                    if len(data) > MAX_SOURCE_BYTES:
                        raise StickerApiError("image_source_too_large")
        except CurlError:
            raise StickerApiError("telegram_network_error") from None
        return PurePosixPath(path).suffix, bytes(data)


def pack_stickers(token, name, should_stop):
    """Adapt markeglseder/telegram-sticker-downloader's getStickerSet/getFile loop."""
    validate_token(token)
    with Session() as session:
        bot = _Bot(session, token)
        try:
            stickers = bot.sticker_set(name)["stickers"]
        except StickerApiError as error:
            yield name, None, str(error)
            return
        for index, sticker in enumerate(stickers, 1):
            if should_stop():
                return
            label = f"{name}-{index:03}"
            if not isinstance(sticker, dict):
                yield label, None, "telegram_response_invalid"
                continue
            if sticker.get("is_animated") or sticker.get("is_video"):
                yield label, None, "telegram_sticker_unsupported"
                continue
            try:
                extension, data = bot.download_sticker(sticker)
            except StickerApiError as error:
                yield label, None, str(error)
            else:
                yield label + extension, data, None


def _static_sticker(path):
    if path.resolve() != path:
        raise StickerApiError("batch_file_changed")
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise StickerApiError("image_source_too_large")
    with Image.open(path) as source:
        if getattr(source, "is_animated", False):
            raise StickerApiError("telegram_sticker_unsupported")
        if source.width * source.height > 16 * 1024 * 1024:
            raise StickerApiError("image_source_too_large")
        image = ImageOps.exif_transpose(source).convert("RGBA")
        width, height = image.size
        if max(width, height) != 512:
            scale = 512 / max(width, height)
            image = image.resize((max(1, round(width * scale)), max(1, round(height * scale))),
                                 Image.Resampling.LANCZOS)
        with io.BytesIO() as encoded:
            image.save(encoded, format="WEBP", lossless=True)
            if encoded.tell() > _STATIC_LIMIT:
                encoded.seek(0)
                encoded.truncate()
                image.save(encoded, format="WEBP", quality=85)
            if encoded.tell() > _STATIC_LIMIT:
                raise StickerApiError("telegram_sticker_too_large")
            return encoded.getvalue()


def create_pack(paths, token, owner, title, *, should_stop, on_progress):
    """Adapt go-telegram/bot's attached InputSticker and create/read-back flow."""
    validate_token(token)
    if not isinstance(owner, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", owner):
        raise StickerApiError("telegram_owner_invalid")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 64:
        raise StickerApiError("telegram_title_invalid")
    if not 1 <= len(paths) <= MAX_SET_SIZE:
        raise StickerApiError("telegram_selection_limit")
    title = title.strip()
    files = {}
    digests = set()
    failures = []
    for index, path in enumerate(paths, 1):
        if should_stop():
            return {"ok": False, "status": "cancelled"}
        try:
            data = _static_sticker(path)
        except StickerApiError as error:
            failures.append({"name": path.name, "error": str(error)})
        except (OSError, ValueError, Image.DecompressionBombError):
            failures.append({"name": path.name, "error": "source_read_failed"})
        else:
            digest = sha256(data).digest()
            if digest not in digests:
                digests.add(digest)
                files[f"sticker_{index}.webp"] = data
        on_progress(index, len(files), {})
    if should_stop():
        return {"ok": False, "status": "cancelled"}
    if not files:
        return {"ok": False, "error": "telegram_no_static_stickers", "failed": failures}

    # Keep the name stable if a successful request is retried after a lost response.
    identity = sha256(owner.encode() + b"\0" + title.encode())
    for data in files.values():
        identity.update(sha256(data).digest())
    with Session() as session:
        bot = _Bot(session, token)
        profile = bot.call("getMe")
        username = profile.get("username") if isinstance(profile, dict) else None
        if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", username):
            raise StickerApiError("telegram_response_invalid")
        if "__" in username:
            raise StickerApiError("telegram_bot_username_unsupported")
        name = f"bridge_{identity.hexdigest()[:20]}_by_{username.lower()}"
        existing = bot.sticker_set(name, optional=True)
        if existing is None:
            if should_stop():
                return {"ok": False, "status": "cancelled"}
            stickers = [
                {"sticker": f"attach://{filename}", "format": "static", "emoji_list": ["🙂"]}
                for filename in files
            ]
            created = bot.call("createNewStickerSet", files=files, user_id=int(owner), name=name,
                               title=title, stickers=stickers)
            if created is not True:
                raise StickerApiError("telegram_response_invalid")
            existing = bot.sticker_set(name)
        if (existing["name"].lower() != name or existing.get("title") != title
                or len(existing["stickers"]) != len(files)):
            raise StickerApiError("telegram_pack_mismatch")
    return {
        "ok": True, "url": f"https://t.me/addstickers/{name}", "done": len(files),
        "failed": failures, "duplicates": len(paths) - len(files) - len(failures),
    }
