"""Stage Xiaohongshu originals, drive the Android UI and record a manifest.

The import engine is deliberately pause-first: after a tap on "添加" the
result is treated as unknown until the sticker panel is visible again.  It
never retries a submission automatically.
"""

import json
import re
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

from . import xhs_device, xhs_profile
from .external_source import IMAGE_EXTENSIONS
from .qq_source import image_format
from .sticker_api import MAX_SOURCE_BYTES, StickerApiError

SCHEMA_VERSION = 1
_TOKEN = re.compile(r"^[a-f0-9]{8,32}$")
_REMOTE_DIRECTORY = re.compile(r"^/sdcard/Pictures/XHSImport_[a-f0-9]{8,32}(?:_[0-9]{4})?$")
_REMOTE_NAME = re.compile(r"^[0-9]{4}\.(?:png|jpe?g|gif|webp)$")
_IMAGE_AREA = 0.01


def remote_directory(token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise StickerApiError("xhs_staging_invalid")
    return f"/sdcard/Pictures/XHSImport_{token}"


def remote_file(directory, name):
    if not isinstance(directory, str) or not _REMOTE_DIRECTORY.fullmatch(directory):
        raise StickerApiError("xhs_staging_invalid")
    if not isinstance(name, str) or not _REMOTE_NAME.fullmatch(name):
        raise StickerApiError("xhs_staging_invalid")
    return f"{directory}/{name}"


def _now():
    return datetime.now(timezone.utc).isoformat()


def write_manifest(folder, manifest):
    folder = Path(folder)
    if folder.resolve() != folder or not folder.is_dir():
        raise StickerApiError("xhs_staging_invalid")
    temporary = folder / "manifest.json.tmp"
    try:
        temporary.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(folder / "manifest.json")
    finally:
        temporary.unlink(missing_ok=True)


def read_manifest(folder):
    folder = Path(folder)
    if folder.resolve() != folder:
        raise StickerApiError("xhs_manifest_invalid")
    try:
        data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise StickerApiError("xhs_manifest_invalid") from None
    if (
        not isinstance(data, dict)
        or data.get("schemaVersion") != SCHEMA_VERSION
        or data.get("platform") != "xiaohongshu"
        or not isinstance(data.get("items"), list)
    ):
        raise StickerApiError("xhs_manifest_invalid")
    return data


def _image_frames(data):
    with Image.open(BytesIO(data)) as image:
        if getattr(image, "is_animated", False):
            frames = image.n_frames
        else:
            frames = 1
        image.verify()
    return frames


def prepare_originals(
    parent, paths, *, account_label, account_identity, serial, app_version,
    token=None, should_stop=lambda: False, on_progress=lambda *_: None,
):
    """Keep originals in a persistent directory and write the first manifest."""
    parent = Path(parent)
    if parent.resolve() != parent:
        raise StickerApiError("xhs_staging_invalid")
    parent.mkdir(parents=True, exist_ok=True)
    token = token or uuid4().hex[:12]
    remote = remote_directory(token)
    folder = parent / f"XHSImport_{token}"
    try:
        folder.mkdir()
    except FileExistsError:
        raise StickerApiError("xhs_staging_exists") from None
    originals = folder / "originals"
    originals.mkdir()

    entries = []
    failures = []
    duplicates = 0
    seen = set()
    inputs = list(paths)
    for index, source in enumerate(inputs, 1):
        if should_stop():
            break
        name = getattr(source, "name", f"第 {index} 张")
        try:
            source = Path(source)
            if source.resolve() != source or not source.is_file():
                raise StickerApiError("batch_file_changed")
            with source.open("rb") as stream:
                data = stream.read(MAX_SOURCE_BYTES + 1)
            if len(data) > MAX_SOURCE_BYTES:
                raise StickerApiError("image_source_too_large")
            extension = image_format(data[:16])
            if extension not in IMAGE_EXTENSIONS:
                raise StickerApiError("source_image_unsupported")
            frames = _image_frames(data)
            digest = sha256(data).hexdigest()
            if digest in seen:
                duplicates += 1
            else:
                seen.add(digest)
                filename = f"{len(entries) + 1:04d}{extension}"
                destination = originals / filename
                temporary = destination.with_suffix(".tmp")
                try:
                    temporary.write_bytes(data)
                    temporary.replace(destination)
                finally:
                    temporary.unlink(missing_ok=True)
                entries.append({
                    "order": len(entries) + 1,
                    "name": filename,
                    "source": name,
                    "sha256": digest,
                    "format": extension.lstrip("."),
                    "frames": frames,
                    "size": len(data),
                    "remotePath": remote_file(f"{remote}_{len(entries) + 1:04d}", filename),
                    "status": "prepared",
                    "submitted": False,
                })
        except StickerApiError as error:
            failures.append({"index": index, "name": name, "error": str(error)})
        except (UnidentifiedImageError, Image.DecompressionBombError, SyntaxError, ValueError):
            failures.append({"index": index, "name": name,
                             "error": "source_image_unsupported"})
        except OSError:
            failures.append({"index": index, "name": name, "error": "source_read_failed"})
        on_progress(index, len(entries), {"total": len(inputs)})

    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "platform": "xiaohongshu",
        "kind": "device_import",
        "token": token,
        "remoteDirectory": remote,
        "accountLabel": account_label,
        "accountIdentity": account_identity,
        "serial": serial,
        "appVersion": app_version,
        "createdAt": _now(),
        "status": "prepared" if entries else "empty",
        "items": entries,
        "failures": failures,
        "duplicates": duplicates,
    }
    write_manifest(folder, manifest)
    return {
        "ok": bool(entries),
        "token": token,
        "folder": str(folder),
        "originals": str(originals),
        "manifest": str(folder / "manifest.json"),
        "entries": entries,
        "failures": failures,
        "duplicates": duplicates,
        "cancelled": should_stop(),
    }


def stage_media(transport, folder, manifest, *, should_stop=lambda: False,
                on_progress=lambda *_: None, confirm_timeout=30,
                poll_interval=0.5):
    """Push every original and wait until MediaStore indexes each path."""
    folder = Path(folder)
    remote_paths = []
    for index, item in enumerate(manifest["items"], 1):
        if should_stop():
            return False
        local = folder / "originals" / item["name"]
        transport.push(local, item["remotePath"])
        remote_paths.append(item["remotePath"])
        on_progress(index, len(remote_paths), {"total": len(manifest["items"])})
    transport.scan(remote_paths)
    deadline = monotonic() + confirm_timeout
    while True:
        if should_stop():
            return False
        visible = transport.confirm_visible(remote_paths)
        if isinstance(visible, bool):
            confirmed = visible
        else:
            confirmed = set(remote_paths) <= set(visible)
        if confirmed:
            manifest["status"] = "staged"
            write_manifest(folder, manifest)
            return True
        if monotonic() >= deadline:
            raise StickerApiError("xhs_media_unconfirmed")
        if poll_interval:
            sleep(poll_interval)


def _page(transport):
    return xhs_profile.XmlPage(transport.dump_xml())


def _try_unique(page, selectors):
    found = page.find(selectors)
    if not found:
        return None
    if len(found) != 1:
        raise StickerApiError("xhs_page_mismatch")
    return found[0]


def _wait_unique(transport, selectors, *, timeout, poll_interval, error):
    deadline = monotonic() + timeout
    while True:
        page = _page(transport)
        try:
            return page.unique(selectors)
        except StickerApiError as failure:
            if str(failure) != "xhs_page_mismatch":
                raise
        if monotonic() >= deadline:
            raise StickerApiError(error)
        if poll_interval:
            sleep(poll_interval)


def _wait_album(transport, album, *, timeout, poll_interval):
    deadline = monotonic() + timeout
    opened_picker = False
    opened_dropdown = False
    while True:
        page = _page(transport)
        current = _try_unique(page, xhs_profile.album(album))
        if current is not None:
            return current
        menu = None if opened_picker else _try_unique(page, xhs_profile.ALBUM_MENU)
        if menu is not None:
            transport.click(menu)
            opened_picker = True
            deadline = monotonic() + timeout
        elif not opened_dropdown:
            dropdown = _try_unique(page, xhs_profile.ALBUM_DROPDOWN)
            if dropdown is not None:
                transport.click(dropdown)
                opened_dropdown = True
                deadline = monotonic() + timeout
        if monotonic() >= deadline:
            raise StickerApiError("xhs_album_missing")
        if poll_interval:
            sleep(poll_interval)


def _wait_image(transport, filename, status, *, timeout, poll_interval):
    deadline = monotonic() + timeout
    width = max(1, int(status.get("width") or 0))
    height = max(1, int(status.get("height") or 0))
    threshold = width * height * _IMAGE_AREA
    while True:
        page = _page(transport)
        found = page.find(xhs_profile.image(filename))
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise StickerApiError("xhs_image_ambiguous")
        tiles = []
        for item in page.nodes:
            if item.get("clickable") != "true":
                continue
            klass = item.get("class", "")
            if "ImageView" not in klass and "thumbnail" not in item.get("resource-id", ""):
                continue
            try:
                left, top, right, bottom = xhs_profile.bounds(item)
            except StickerApiError:
                continue
            if (right - left) * (bottom - top) >= threshold:
                tiles.append(item)
        if len(tiles) == 1:
            return tiles[0]
        if len(tiles) > 1:
            raise StickerApiError("xhs_image_ambiguous")
        if monotonic() >= deadline:
            raise StickerApiError("xhs_page_mismatch")
        if poll_interval:
            sleep(poll_interval)


def _import_one(transport, item, album, status, *, timeout, poll_interval,
                submitted, should_stop):
    """Drive one sticker from the panel back to the panel."""
    page = _page(transport)
    page.unique(xhs_profile.PANEL)
    plus = page.find(xhs_profile.PLUS)
    if len(plus) > 1:
        raise StickerApiError("xhs_page_mismatch")
    plus = plus[0] if plus else page.panel_plus()
    xhs_profile.verify_plus_screenshot(
        transport.screenshot(),
        (status.get("width"), status.get("height")),
        plus,
    )
    transport.click(plus)
    album_node = _wait_album(transport, album, timeout=timeout,
                             poll_interval=poll_interval)
    transport.click(album_node)
    image_node = _wait_image(transport, item["name"], status,
                             timeout=timeout, poll_interval=poll_interval)
    transport.click(image_node)
    _wait_unique(transport, xhs_profile.PREVIEW, timeout=timeout,
                 poll_interval=poll_interval, error="xhs_page_mismatch")
    preview = _page(transport)
    add = preview.unique(xhs_profile.ADD)
    if should_stop():
        raise StickerApiError("cancelled")
    submitted["value"] = True
    transport.click(add)
    _wait_unique(transport, xhs_profile.PANEL, timeout=timeout,
                 poll_interval=poll_interval, error="xhs_submission_unconfirmed")


def run_flow(transport, entries, status, *, should_stop=lambda: False,
             on_progress=lambda *_: None, binding_check=None,
             timeout=12, poll_interval=0.5):
    """Run the batch; pause at the first mismatch or unknown submission."""
    total = len(entries)
    on_progress(0, 0, {"total": total})
    for index, item in enumerate(entries, 1):
        if should_stop():
            item["status"] = "pending"
            item["submitted"] = False
            return {
                "ok": False, "status": "cancelled", "error": "cancelled",
                "done": index - 1, "total": total, "pending": [
                    entry["name"] for entry in entries[index - 1:]
                ], "submitted": False, "items": entries,
            }
        try:
            if binding_check is not None:
                binding_check()
        except StickerApiError as error:
            for entry in entries[index - 1:]:
                entry["status"] = "pending"
                entry["submitted"] = False
            return {
                "ok": False, "status": "paused", "error": str(error),
                "done": index - 1, "total": total, "pending": [
                    entry["name"] for entry in entries[index - 1:]
                ], "submitted": False, "items": entries,
            }
        submitted = {"value": False}
        try:
            album = Path(item["remotePath"]).parent.name
            _import_one(transport, item, album, status, timeout=timeout,
                        poll_interval=poll_interval, submitted=submitted,
                        should_stop=should_stop)
        except StickerApiError as error:
            item["submitted"] = submitted["value"]
            item["status"] = "pending" if submitted["value"] else "failed"
            item["error"] = (
                "xhs_submission_unconfirmed"
                if submitted["value"] and not should_stop()
                else str(error)
            )
            for entry in entries[index:]:
                entry["status"] = "pending"
                entry["submitted"] = False
            on_progress(index, index - 1, {"total": total})
            return {
                "ok": False,
                "status": "cancelled" if should_stop() else "paused",
                "error": item["error"],
                "done": index - 1,
                "total": total,
                "pending": [entry["name"] for entry in entries[index - 1:]],
                "submitted": submitted["value"],
                "items": entries,
            }
        item["status"] = "confirmed"
        item["submitted"] = True
        item["animation"] = "not_verified"
        item["confirmedAt"] = _now()
        on_progress(index, index, {"total": total})
    return {
        "ok": True, "status": "confirmed", "error": None,
        "done": total, "total": total, "pending": [], "submitted": True,
        "items": entries,
    }


def import_files(
    transport, paths, *, parent, account_label, account_identity, serial,
    app_version, device_status, should_stop=lambda: False,
    on_progress=lambda *_: None, binding_check=None, ui_timeout=12,
    poll_interval=0.5, confirm_timeout=30, token=None,
):
    """Prepare originals, stage them, then run the UI batch."""
    prepared = prepare_originals(
        parent, paths, account_label=account_label,
        account_identity=account_identity, serial=serial,
        app_version=app_version, token=token, should_stop=should_stop,
        on_progress=on_progress,
    )
    if not prepared["entries"]:
        return {
            **prepared,
            "status": "failed",
            "error": prepared["failures"][0]["error"] if prepared["failures"]
            else "xhs_no_importable_files",
            "done": 0,
            "total": 0,
            "pending": [],
            "submitted": False,
        }
    folder = Path(prepared["folder"])
    manifest = read_manifest(folder)
    try:
        if not stage_media(
            transport, folder, manifest, should_stop=should_stop,
            on_progress=on_progress, confirm_timeout=confirm_timeout,
            poll_interval=poll_interval,
        ):
            manifest["status"] = "cancelled"
            write_manifest(folder, manifest)
            return {
                "ok": False, "status": "cancelled", "error": "cancelled",
                "done": 0, "total": len(manifest["items"]), "pending": [
                    item["name"] for item in manifest["items"]
                ], "submitted": False, "folder": str(folder),
                "token": prepared["token"], "manifest": str(folder / "manifest.json"),
                "items": manifest["items"], "failed": manifest["failures"],
            }
    except StickerApiError as error:
        manifest["status"] = "failed"
        manifest["error"] = str(error)
        write_manifest(folder, manifest)
        return {
            "ok": False, "status": "failed", "error": str(error),
            "done": 0, "total": len(manifest["items"]), "pending": [
                item["name"] for item in manifest["items"]
            ], "submitted": False, "folder": str(folder),
            "token": prepared["token"], "manifest": str(folder / "manifest.json"),
            "items": manifest["items"], "failed": manifest["failures"],
        }

    result = run_flow(
        transport, manifest["items"], device_status,
        should_stop=should_stop, on_progress=on_progress,
        binding_check=binding_check, timeout=ui_timeout,
        poll_interval=poll_interval,
    )
    manifest["status"] = result["status"]
    manifest["completedAt"] = _now()
    if result.get("error"):
        manifest["error"] = result["error"]
    write_manifest(folder, manifest)
    return {
        **result,
        "folder": str(folder),
        "token": prepared["token"],
        "manifest": str(folder / "manifest.json"),
        "failed": manifest["failures"],
        "animation_note": (
            "原始动图帧数已记录，请在小红书中检查是否保留动画。"
            if any(item["frames"] > 1 for item in manifest["items"]) else ""
        ),
    }


def load_confirmed_originals(parent):
    """Collect confirmed originals from every persistent import manifest."""
    parent = Path(parent)
    if parent.resolve() != parent and parent.exists():
        raise StickerApiError("xhs_staging_invalid")
    if not parent.is_dir():
        return []
    found = []
    for folder in sorted(parent.iterdir()):
        if not folder.is_dir() or not folder.name.startswith("XHSImport_"):
            continue
        if folder.resolve() != folder:
            continue
        try:
            manifest = read_manifest(folder)
        except StickerApiError:
            continue
        token = manifest.get("token")
        if token != folder.name[len("XHSImport_"):]:
            continue
        for item in manifest.get("items", []):
            if item.get("status") != "confirmed":
                continue
            try:
                remote_file(manifest.get("remoteDirectory", ""), item.get("name"))
            except StickerApiError:
                continue
            path = folder / "originals" / item["name"]
            if path.resolve() != path or not path.is_file():
                continue
            found.append({
                "path": path,
                "name": item["name"],
                "token": token,
                "accountLabel": manifest.get("accountLabel", ""),
                "accountIdentity": manifest.get("accountIdentity", ""),
                "serial": manifest.get("serial", ""),
                "sha256": item.get("sha256", ""),
                "format": item.get("format", ""),
                "frames": item.get("frames", 1),
                "status": item["status"],
            })
    return found
