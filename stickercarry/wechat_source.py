"""Download the signed-in WeChat account's favorite stickers as original files."""

import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from .qq_source import copy_original
from .sticker_api import MAX_SOURCE_BYTES, StickerApiError


def _detect_image_ext(data):
    # Adapted from OhMyMeme src/wechat_probe.py (GPL-3.0).
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"BM"):
        return ".bmp"
    if data.startswith(b"wxgf"):
        return ".wxgf"
    return ""


def _sync_favorites(client, should_stop):
    if should_stop():
        raise StickerApiError("cancelled")
    job = client._request(
        "POST",
        "/sticker-syncs",
        payload={"scope": "saved"},
        key=f"qqwx-sync-{uuid.uuid4()}",
    )
    client._wait_job(f"/jobs/{client._id(job)}", should_stop)


def favorite_list(client, *, refresh=False):
    if refresh:
        if client._request("GET", "").get("authenticated") is not True:
            raise StickerApiError("login_required")
        _sync_favorites(client, lambda: False)
    saved = client._request("GET", "/custom-stickers")
    return {
        "items": [
            {"id": client._id(item), "label": item.get("caption")}
            for item in saved["items"]
        ],
        "revision": saved["revision"],
        "canReorder": True,
        "canDelete": True,
    }


def favorite_image(client, sticker_id):
    return client._request(
        "GET", f"/custom-stickers/{sticker_id}/preview", max_bytes=MAX_SOURCE_BYTES
    )


def reorder_favorites(
    client, revision, original, order, *, should_stop, on_progress, removed=()
):
    if client._request("GET", "").get("authenticated") is not True:
        raise StickerApiError("wechat_login_required")
    saved = favorite_list(client)
    current = [item["id"] for item in saved["items"]]
    if saved["revision"] != revision or current != original:
        raise StickerApiError("favorites_changed")
    total = len(removed) + len(order)
    for index, identity in enumerate(removed, 1):
        if should_stop():
            return {"ok": False, "status": "cancelled", "collection": saved}
        job = client._request(
            "DELETE",
            f"/custom-stickers/{identity}",
            key=f"qqwx-delete-{uuid.uuid4()}",
            if_match=f'"{saved["revision"]}"',
        )
        completed = client._wait_job(f"/jobs/{client._id(job)}", lambda: False)
        saved = favorite_list(client)
        current.remove(identity)
        if (
            saved["revision"] != completed.get("result", {}).get("revision")
            or [item["id"] for item in saved["items"]] != current
        ):
            raise StickerApiError("favorites_changed")
        on_progress(index, index, {"total": total})
    for index, identity in enumerate(order):
        if should_stop():
            return {"ok": False, "status": "cancelled", "collection": saved}
        if current[index] != identity:
            job = client._request(
                "PATCH",
                f"/custom-stickers/{identity}",
                payload={"position": {"afterId": order[index - 1] if index else None}},
                key=f"qqwx-order-{uuid.uuid4()}",
                if_match=f'"{saved["revision"]}"',
            )
            completed = client._wait_job(f"/jobs/{client._id(job)}", lambda: False)
            current.remove(identity)
            current.insert(index, identity)
            saved = favorite_list(client)
            if (
                saved["revision"] != completed.get("result", {}).get("revision")
                or [item["id"] for item in saved["items"]] != current
            ):
                raise StickerApiError("favorites_changed")
        position = len(removed) + index + 1
        on_progress(position, position, {"total": total})
    return {"ok": True, "collection": saved}


def export_saved(client, output_dir, *, refresh=False, should_stop=None, on_progress=None):
    """Save original media without transcoding and retain downloaded files on cancellation."""
    should_stop = should_stop or (lambda: False)
    if client._request("GET", "").get("authenticated") is not True:
        raise StickerApiError("login_required")
    if refresh:
        try:
            _sync_favorites(client, should_stop)
        except StickerApiError as error:
            if str(error) != "cancelled":
                raise
            return {"ok": False, "cancelled": True, "total": 0, "exported": 0, "files": [], "skipped": []}
    items = client._request("GET", "/custom-stickers").get("items")
    if not isinstance(items, list):
        raise StickerApiError("invalid_wechat_response")
    output = Path(output_dir).resolve()
    files, skipped = [], []
    cancelled = False
    with TemporaryDirectory() as temporary:
        source = Path(temporary) / "sticker"
        for index, item in enumerate(items, 1):
            if should_stop():
                cancelled = True
                break
            sticker_id = None
            try:
                if not isinstance(item, dict):
                    raise StickerApiError("invalid_wechat_response")
                sticker_id = client._id(item)
                asset = item.get("original")
                if not isinstance(asset, dict) or not asset.get("id"):
                    job = client._request(
                        "POST",
                        "/sticker-downloads",
                        payload={"stickerId": sticker_id},
                        key=f"qqwx-download-{uuid.uuid4()}",
                    )
                    client._wait_job(f"/jobs/{client._id(job)}", should_stop)
                    sticker = client._request("GET", f"/custom-stickers/{sticker_id}")
                    asset = sticker.get("original")
                if should_stop():
                    cancelled = True
                    break
                asset_id = client._id(asset if isinstance(asset, dict) else {})
                data = client._request(
                    "GET", f"/media/{asset_id}/content", max_bytes=MAX_SOURCE_BYTES
                )
                extension = _detect_image_ext(data)
                if not extension:
                    raise StickerApiError("image_format_unsupported")
                source.write_bytes(data)
                output.mkdir(parents=True, exist_ok=True)
                path, _ = copy_original(source, output / f"{sticker_id}{extension}")
                files.append(str(path))
            except StickerApiError as error:
                if should_stop():
                    cancelled = True
                    break
                skipped.append({"id": sticker_id, "index": index, "reason": str(error)})
            if on_progress:
                on_progress(index, len(files), {"total": len(items)})
    return {
        "ok": not skipped and not cancelled,
        "cancelled": cancelled,
        "total": len(items),
        "exported": len(files),
        "files": files,
        "skipped": skipped,
    }
