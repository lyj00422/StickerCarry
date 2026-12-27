"""Write selected images into the signed-in Douyin custom sticker page.

Mirrors ``douyin_source``: same cookie session, same ``a_bogus`` signer, same
error vocabulary (``StickerApiError``). The two steps are identical to what the
mobile client does — upload the bytes, then register the returned resource in
the personal collection:

    image bytes --[upload]--> {uri, md5, width, height} --[collect]--> 收藏表情

The read side (``douyin_source._API_STICKER``) lives under
``/aweme/v1/web/im/resource/`` with ``scenes=CUSTOM_STICKER_PAGE``, so the write
side is expected in the same family. ``scripts/probe_douyin_write.py`` resolves
the exact paths against a real signed-in session; fill the two constants below
(or override them with ``DY_UPLOAD_ENDPOINT`` / ``DY_COLLECT_ENDPOINT``) once
the probe reports a hit.
"""

import hashlib
import os
import struct
import uuid
from pathlib import Path
from urllib.parse import quote, urlencode

from curl_cffi.requests.exceptions import RequestException

from ._douyin_abogus import ABogus
from .douyin_source import _session
from .sticker_api import StickerApiError

# ── endpoints ────────────────────────────────────────────────────────────────
# Resolved by scripts/probe_douyin_write.py; env override wins for testing.
_API_UPLOAD = os.environ.get("DY_UPLOAD_ENDPOINT", "")
_API_COLLECT = os.environ.get("DY_COLLECT_ENDPOINT", "")

# Upload response is expected to carry these; the collect call needs them.
_REQUIRED_UPLOAD_FIELDS = ("uri", "md5")

MAX_SOURCE_BYTES = 16 * 1024 * 1024
_MAX_STICKER_BYTES = 2 * 1024 * 1024

_IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

# Business parameters the web custom-sticker page sends alongside the call.
_BASE_PARAMS = {
    "device_platform": "webapp",
    "aid": "1128",
    "channel": "channel_pc_web",
    "version_code": "170400",
    "version_name": "17.4.0",
    "cookie_enabled": "true",
    "platform": "PC",
}


def _endpoint(name):
    url = {"upload": _API_UPLOAD, "collect": _API_COLLECT}[name]
    if not url:
        raise StickerApiError("douyin_target_unverified")
    if not url.startswith("https://www.douyin.com/"):
        raise StickerApiError("douyin_target_unverified")
    return url


def _signed_params(params, method):
    """Sign a parameter set exactly like the read path does."""
    params = {**params, "msToken": ""}
    return params, quote(ABogus().get_value(params, method), safe="")


def _post(session, endpoint, params, body, mime):
    params, signature = _signed_params(params, "POST")
    try:
        response = session.post(
            f"{endpoint}?{urlencode(params)}&a_bogus={signature}",
            data=body,
            headers={"Content-Type": mime},
            timeout=20,
            allow_redirects=False,
        )
        data = response.json()
    except (RequestException, ValueError):
        raise StickerApiError("douyin_target_unavailable") from None
    if response.status_code != 200 or not isinstance(data, dict):
        raise StickerApiError("douyin_target_unavailable")
    code = data.get("status_code")
    if code not in (0, "0"):
        raise StickerApiError(f"douyin_target_rejected:{code}")
    return data


# ── image inspection ─────────────────────────────────────────────────────────
def _image_format(head):
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if head[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return ""


def _image_size(data, extension):
    """Best-effort dimensions; the server recomputes them anyway."""
    try:
        if extension == ".png":
            return struct.unpack(">II", data[16:24])
        if extension == ".gif":
            return struct.unpack("<HH", data[6:10])
        if extension == ".webp":
            chunk = data[12:16]
            if chunk == b"VP8X":
                width = int.from_bytes(data[24:27], "little") + 1
                height = int.from_bytes(data[27:30], "little") + 1
                return width, height
            if chunk == b"VP8 ":
                width, height = struct.unpack("<HH", data[26:30])
                return width & 0x3FFF, height & 0x3FFF
            if chunk == b"VP8L":
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            return 0, 0
        if extension in (".jpg", ".jpeg"):
            index = 2
            while index + 9 < len(data):
                if data[index] != 0xFF:
                    index += 1
                    continue
                marker = data[index + 1]
                length = struct.unpack(">H", data[index + 2:index + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2):
                    height, width = struct.unpack(">HH", data[index + 5:index + 9])
                    return width, height
                index += 2 + length
    except (struct.error, IndexError):
        pass
    return 0, 0


def prepare_source(path):
    """Read one file and return the upload payload description."""
    path = Path(path)
    try:
        with path.open("rb") as source:
            data = source.read(MAX_SOURCE_BYTES + 1)
    except OSError as exc:
        raise StickerApiError("batch_file_changed") from exc
    if len(data) > MAX_SOURCE_BYTES:
        raise StickerApiError("image_source_too_large")
    extension = _image_format(data[:16])
    if extension not in _IMAGE_TYPES:
        raise StickerApiError("image_format_unsupported")
    if len(data) > _MAX_STICKER_BYTES:
        raise StickerApiError("sticker_source_size_limit")
    width, height = _image_size(data, extension)
    return {
        "name": path.name,
        "data": data,
        "extension": extension,
        "mime": _IMAGE_TYPES[extension],
        "md5": hashlib.md5(data).hexdigest(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "width": width,
        "height": height,
        "size": len(data),
    }


# ── two API steps ────────────────────────────────────────────────────────────
def upload(session, source):
    """Upload the bytes and return the resource descriptor the client echoes back."""
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; '
        f'filename="sticker{source["extension"]}"\r\n'
        f"Content-Type: {source['mime']}\r\n\r\n"
    ).encode()
    body = head + source["data"] + f"\r\n--{boundary}--\r\n".encode()
    data = _post(
        session,
        _endpoint("upload"),
        {**_BASE_PARAMS, "scene": "sticker", "type": "image"},
        body,
        f"multipart/form-data; boundary={boundary}",
    )
    resource = _find_resource(data)
    missing = [field for field in _REQUIRED_UPLOAD_FIELDS if not resource.get(field)]
    if missing:
        raise StickerApiError("douyin_upload_incomplete")
    return resource


_URI_ALIASES = ("uri", "tos_uri", "image_uri", "file_uri")
_MD5_ALIASES = ("md5", "file_md5")


def _first_str(payload, names):
    for name in names:
        value = payload.get(name)
        if isinstance(value, str) and value:
            return value
    return ""


def _find_resource(payload, depth=0):
    """Locate the uploaded resource inside the response envelope."""
    if depth > 4 or not isinstance(payload, (dict, list)):
        return {}
    if isinstance(payload, dict):
        uri = _first_str(payload, _URI_ALIASES)
        if uri:
            resource = dict(payload)
            resource["uri"] = uri
            md5 = _first_str(payload, _MD5_ALIASES)
            if md5:
                resource["md5"] = md5
            return resource
        for value in payload.values():
            found = _find_resource(value, depth + 1)
            if found:
                return found
    else:
        for item in payload:
            found = _find_resource(item, depth + 1)
            if found:
                return found
    return {}


def collect(session, source, resource):
    """Register the uploaded resource in the personal custom sticker page."""
    form = {
        "uri": resource["uri"],
        "md5": resource.get("md5") or source["md5"],
        "width": str(resource.get("width") or source["width"] or 0),
        "height": str(resource.get("height") or source["height"] or 0),
        "format": source["extension"].lstrip("."),
        "size": str(source["size"]),
        "sticker_type": "1",
        "scenes": "CUSTOM_STICKER_PAGE",
    }
    body = urlencode(form).encode()
    return _post(
        session,
        _endpoint("collect"),
        {**_BASE_PARAMS, "scenes": "CUSTOM_STICKER_PAGE"},
        body,
        "application/x-www-form-urlencoded",
    )


# ── adapter entry point ──────────────────────────────────────────────────────
def import_files(paths, *, cookie, should_stop, on_progress, on_item=None):
    """Import files one by one, reporting the same result shape as the pipeline."""
    items = []
    status = "done"
    interrupted = False
    with _session(cookie) as session:
        for index, path in enumerate(paths, 1):
            if should_stop():
                status = "cancelled"
                interrupted = True
                break
            item = {"name": Path(path).name, "ok": False}
            try:
                source = prepare_source(path)
                resource = upload(session, source)
                response = collect(session, source, resource)
                item.update(
                    ok=True,
                    uri=resource["uri"],
                    md5=source["md5"],
                    response_code=response.get("status_code"),
                )
                if on_item is not None:
                    on_item(source)
            except StickerApiError as error:
                item["error"] = str(error)
                status = "partial"
            except OSError:
                item["error"] = "work_dir_error"
                status = "partial"
            items.append(item)
            if on_progress is not None:
                done = sum(1 for entry in items if entry["ok"])
                on_progress(index, done, {**item, "confirmed_id": item.get("uri")})
    result = {"ok": status == "done", "status": status, "items": items}
    if interrupted:
        result["interrupted"] = True
    return result
