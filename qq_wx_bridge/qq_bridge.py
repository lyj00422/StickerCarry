"""Talk to the local QQ protocol process and confirm favorites by rereading the list."""

import hashlib
import io
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from urllib.request import urlopen

from PIL import Image

from .qq_source import image_format
from .sticker_api import MAX_SOURCE_BYTES, StickerApiError


class QQBridge:
    def __init__(self, runtime, state):
        self.runtime = Path(runtime).resolve()
        self.state = Path(state).resolve()
        self._lock = threading.Lock()
        self._process = None
        self._replies = None
        self._number = 0
        self._closed = False
        self._import_staging = None

    @staticmethod
    def _read(process, replies):
        try:
            while line := process.stdout.readline(4 * 1024 * 1024 + 1):
                if len(line) > 4 * 1024 * 1024 or not line.endswith(b"\n"):
                    break
                replies.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            replies.put(None)

    def _start(self):
        node = self.runtime / ("node.exe" if os.name == "nt" else "node")
        worker = self.runtime / "worker.cjs"
        if not node.is_file() or not worker.is_file():
            raise StickerApiError("qq_runtime_missing")
        env = os.environ.copy()
        env.pop("AUTH_TOKEN", None)
        env.pop("NODE_OPTIONS", None)
        env.pop("NODE_PATH", None)
        env["QQWX_QQ_STATE_DIR"] = str(self.state)
        self._process = subprocess.Popen(
            [str(node), str(worker)],
            cwd=self.runtime,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        self._replies = queue.SimpleQueue()
        threading.Thread(
            target=self._read, args=(self._process, self._replies), daemon=True
        ).start()

    def _shutdown(self):
        process, self._process = self._process, None
        if process is None:
            return
        try:
            process.stdin.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            process.stdout.close()

    def close(self):
        self._closed = True
        # Closing the input also stops the worker while a reply is pending.
        process = self._process
        if process is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        with self._lock:
            self._shutdown()
            self._cleanup_import_staging()

    def logout(self):
        with self._lock:
            self._shutdown()
            self._cleanup_import_staging()

    def _cleanup_import_staging(self):
        if self._import_staging is not None:
            self._import_staging.cleanup()
            self._import_staging = None

    def import_images(self, paths, **options):
        with self._lock:
            if self._closed:
                raise StickerApiError("qq_disconnected")
            if self._import_staging is None:
                self._import_staging = tempfile.TemporaryDirectory(prefix="qqwx-favorites-")
            staging_dir = self._import_staging.name
        return import_images(self, paths, staging_dir=staging_dir, **options)

    def request(self, method, params=None, timeout=25):
        with self._lock:
            if self._closed:
                raise StickerApiError("qq_disconnected")
            if self._process is None or self._process.poll() is not None:
                self._shutdown()
                self._start()
            self._number += 1
            request = {"id": self._number, "method": method, "params": params or {}}
            try:
                self._process.stdin.write(json.dumps(request).encode("ascii") + b"\n")
                self._process.stdin.flush()
                reply = self._replies.get(timeout=timeout)
            except (OSError, ValueError, queue.Empty) as error:
                self._shutdown()
                code = (
                    "qq_timeout"
                    if isinstance(error, queue.Empty)
                    else "qq_disconnected"
                )
                raise StickerApiError(code) from None
            if not isinstance(reply, dict) or reply.get("id") != self._number:
                self._shutdown()
                raise StickerApiError("qq_disconnected")
            result = reply.get("result")
            if isinstance(result, dict):
                return result
            error = reply.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            raise StickerApiError(
                code if isinstance(code, str) else "qq_invalid_response"
            )

    def login(self, start=False, known_qr=None):
        if not start and self._process is None:
            return {"state": "idle"}
        return self.request("login", {"start": bool(start), "knownQr": known_qr})

    def connection(self):
        if self._process is None:
            return {"state": "idle"}
        status = self.request("login", {"statusOnly": True})
        return {
            key: status[key] for key in ("state", "code", "account") if key in status
        }


def _collection(client, expected_account):
    snapshot = client.request("list")
    if expected_account is not None and snapshot.get("account") != expected_account:
        raise StickerApiError("target_account_changed")
    items = snapshot.get("items")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise StickerApiError("qq_invalid_response")
    digests = {
        item["md5"].lower()
        for item in items
        if isinstance(item.get("md5"), str)
        and re.fullmatch(r"[0-9a-fA-F]{32}", item["md5"])
    }
    ids = {
        item["emojiId"]
        for item in items
        if isinstance(item.get("emojiId"), str) and item["emojiId"]
    }
    return digests, ids


def favorite_list(client):
    snapshot = client.request("list")
    account = snapshot.get("account")
    if not isinstance(account, str) or not account.isascii() or not account.isdigit():
        raise StickerApiError("qq_invalid_response")
    items = []
    for item in snapshot["items"]:
        identity = item["emojiId"]
        if not isinstance(identity, str) or not identity:
            raise StickerApiError("qq_invalid_response")
        items.append({"id": identity})
    if len({item["id"] for item in items}) != len(items):
        raise StickerApiError("qq_invalid_response")
    return {
        "items": items,
        "revision": account,
        "canReorder": snapshot.get("canReorder") is True,
        "canDelete": snapshot.get("canDelete") is True,
    }


def reorder_favorites(client, account, original, order, delays=(0, 0.8, 1.6)):
    client.request(
        "reorder",
        {"account": account, "original": original, "order": order},
        timeout=60,
    )
    for delay in delays:
        time.sleep(delay)
        saved = favorite_list(client)
        if saved["revision"] != account:
            raise StickerApiError("favorites_changed")
        observed = [item["id"] for item in saved["items"]]
        if observed == order:
            return saved
        if observed != original:
            raise StickerApiError("qq_reorder_unconfirmed")
    raise StickerApiError("qq_reorder_unconfirmed")


def delete_favorites(client, account, original, ids, delays=(0, 0.8, 1.6)):
    reply = client.request(
        "delete", {"account": account, "original": original, "ids": ids}, timeout=60
    )
    if reply.get("ok") is not True:
        raise StickerApiError("favorite_delete_unconfirmed")
    expected = set(original).difference(ids)
    for delay in delays:
        time.sleep(delay)
        saved = favorite_list(client)
        if saved["revision"] != account:
            raise StickerApiError("favorites_changed")
        if {item["id"] for item in saved["items"]} == expected:
            return saved
    raise StickerApiError("favorite_delete_unconfirmed")


def favorite_image(account, identity):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identity):
        return None
    with urlopen(
        f"https://p.qpic.cn/qq_expression/{account}/{identity}/0", timeout=8
    ) as response:
        data = response.read(MAX_SOURCE_BYTES + 1)
    return data if len(data) <= MAX_SOURCE_BYTES else None


def export_favorites(client, account, output, *, should_stop, on_progress):
    """Download the signed-in account's favorites and reuse files from this run."""
    collection = favorite_list(client)
    if collection["revision"] != account:
        raise StickerApiError("favorites_changed")
    items = collection["items"]
    cached = {
        path.stem: path
        for path in output.iterdir()
        if path.is_file() and path.suffix != ".tmp"
    } if output.is_dir() else {}
    copied = reused = 0
    paths, failed = [], []
    for index, item in enumerate(items, 1):
        if should_stop():
            break
        identity = item["id"]
        name = hashlib.sha256(identity.encode()).hexdigest()
        path = cached.get(name)
        if path is not None:
            reused += 1
            paths.append(str(path))
        else:
            try:
                data = favorite_image(account, identity)
            except OSError:
                data = None
            extension = image_format(data) if data else None
            if extension:
                path = output / (name + extension)
                temporary = path.with_suffix(".tmp")
                try:
                    output.mkdir(parents=True, exist_ok=True)
                    temporary.write_bytes(data)
                    temporary.replace(path)
                except OSError:
                    failed.append({"index": index, "error": "qq_file_error"})
                else:
                    copied += 1
                    paths.append(str(path))
                finally:
                    temporary.unlink(missing_ok=True)
            else:
                failed.append({"index": index, "error": "qq_export_image_unavailable"})
        on_progress(index, copied + reused, {"total": len(items)})
    return {
        "total": len(items),
        "copied": copied,
        "reused": reused,
        "paths": paths,
        "failed": failed,
        "cancelled": should_stop(),
    }


def _stage(path, directory):
    if path.resolve(strict=True) != path or not path.is_file():
        raise StickerApiError("batch_file_changed")
    with path.open("rb") as file:
        data = file.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise StickerApiError("image_source_too_large")
    if data.startswith(b"wxgf"):
        raise StickerApiError("qq_image_unsupported")
    extension = {"PNG": ".png", "GIF": ".gif", "JPEG": ".jpg", "WEBP": ".webp"}
    try:
        with Image.open(io.BytesIO(data)) as image:
            suffix = extension.get(image.format)
            if not suffix:
                raise StickerApiError("qq_image_unsupported")
            image.verify()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise StickerApiError("qq_image_unsupported") from None
    staged = Path(directory) / f"{uuid.uuid4().hex}{suffix}"
    staged.write_bytes(data)
    return (
        staged,
        hashlib.md5(data).hexdigest(),
        hashlib.sha256(data).hexdigest(),
    )


def import_images(
    client, paths, *, should_stop, on_progress, history=None, delays=(0, 0.8, 1.6),
    staging_dir=None, expected_account=None,
):
    """Submit original bytes in sequence and pause when a write cannot be confirmed."""
    if should_stop():
        return {
            "ok": False,
            "status": "cancelled",
            "total": len(paths),
            "done": 0,
            "results": [],
        }
    try:
        digests, known_ids = _collection(client, expected_account)
    except StickerApiError as error:
        return {
            "ok": False,
            "status": "paused",
            "error": str(error),
            "total": len(paths),
            "done": 0,
            "results": [],
        }
    done = 0
    results = []
    status = "done"
    batch_error = None
    account_params = {"account": expected_account} if expected_account is not None else {}
    staging = (
        nullcontext(staging_dir)
        if staging_dir is not None
        else tempfile.TemporaryDirectory(prefix="qqwx-favorites-")
    )
    with staging as directory:
        for index, path in enumerate(paths, 1):
            if should_stop():
                status = "cancelled"
                break
            item = {"index": index, "name": path.name, "ok": False}
            staged = None
            receipt = None
            submitted = False
            try:
                staged, digest, content_hash = _stage(path, directory)
                receipt = history / content_hash if history is not None else None
                if digest in digests or (receipt is not None and receipt.is_file()):
                    item.update(ok=True, status="already_exists")
                elif should_stop():
                    status = "cancelled"
                else:
                    submitted = True
                    reply = client.request(
                        "add", {"path": str(staged), **account_params}, timeout=90
                    )
                    if reply.get("ok") is not True:
                        raise StickerApiError("qq_add_unconfirmed")
                    for delay in delays:
                        time.sleep(delay)
                        observed, ids = _collection(client, expected_account)
                        emoji_id = reply.get("emojiId")
                        if digest in observed or (
                            isinstance(emoji_id, str) and emoji_id in ids
                        ):
                            status_code = (
                                "already_exists" if emoji_id in known_ids else "added"
                            )
                            known_ids.update(ids)
                            digests.update(observed)
                            digests.add(digest)
                            item.update(ok=True, status=status_code)
                            break
                    if not item["ok"]:
                        raise StickerApiError("qq_add_unconfirmed")
            except (OSError, StickerApiError) as error:
                code = (
                    str(error)
                    if isinstance(error, StickerApiError)
                    else "qq_file_error"
                )
                if code == "target_account_changed":
                    batch_error = code
                    status = "paused"
                elif submitted and code != "qq_add_rejected":
                    code = "qq_add_unconfirmed"
                    status = "paused"
                item["error"] = code
            if item["ok"] and receipt is not None:
                try:
                    if not receipt.is_file():
                        receipt.parent.mkdir(parents=True, exist_ok=True)
                        receipt.touch(exist_ok=True)
                except OSError:
                    batch_error = "import_history_error"
                    status = "paused"
            if staged is not None:
                try:
                    staged.unlink(missing_ok=True)
                except OSError as error:
                    # QQ can keep the staged copy open until its process exits.
                    if staging_dir is None or getattr(error, "winerror", None) != 32:
                        batch_error = batch_error or "qq_staging_cleanup_failed"
                        status = "paused"
            if status == "cancelled":
                break
            done += item["ok"]
            results.append(item)
            on_progress(index, done, item)
            if status == "paused":
                break
    if status == "done" and done != len(paths):
        status = "partial"
    return {
        "ok": status == "done",
        "status": status,
        "total": len(paths),
        "done": done,
        "results": results,
        **({"error": batch_error} if batch_error else {}),
    }
