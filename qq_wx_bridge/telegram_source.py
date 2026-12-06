"""Read Telegram Desktop sticker packs from local data without networking."""

import hashlib
import io
import json
import mmap
import os
import re
import struct
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from . import telegram_index as index

from .qq_source import image_format
from .sticker_api import StickerApiError

ORDERED_FOLDER = "Telegram 已添加贴纸包"
_PACK_MANIFEST = "packs.json"
_PREVIEW_DIR = ".previews"


def _running_telegram_dirs():
    """Return install directories for running Telegram Desktop processes on Windows."""
    if os.name != "nt":
        return ()
    try:
        import ctypes
        from ctypes import wintypes

        class ProcessEntry32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snapshot_fn = kernel32.CreateToolhelp32Snapshot
        snapshot_fn.argtypes = [wintypes.DWORD, wintypes.DWORD]
        snapshot_fn.restype = wintypes.HANDLE
        first = kernel32.Process32FirstW
        first.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
        first.restype = wintypes.BOOL
        next_process = kernel32.Process32NextW
        next_process.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
        next_process.restype = wintypes.BOOL
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        query_path = kernel32.QueryFullProcessImageNameW
        query_path.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        query_path.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        snapshot = snapshot_fn(0x00000002, 0)
        if snapshot == wintypes.HANDLE(-1).value:
            return ()
        directories = []
        try:
            entry = ProcessEntry32W()
            entry.dwSize = ctypes.sizeof(entry)
            found = first(snapshot, ctypes.byref(entry))
            while found:
                if entry.szExeFile.casefold() in {"telegram.exe", "telegramdesktop.exe"}:
                    process = open_process(0x1000, False, entry.th32ProcessID)
                    if process:
                        try:
                            buffer = ctypes.create_unicode_buffer(32768)
                            size = wintypes.DWORD(len(buffer))
                            if query_path(process, 0, buffer, ctypes.byref(size)):
                                directories.append(Path(buffer.value).parent)
                        finally:
                            kernel32.CloseHandle(process)
                found = next_process(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return tuple(directories)
    except (AttributeError, OSError, TypeError, ValueError):
        return ()


def find_tdata_path():
    """Find tdata in the standard location or beside a running portable client."""
    candidates = [directory / "tdata" for directory in _running_telegram_dirs()]
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.extend((
            Path(appdata) / "Telegram Desktop" / "tdata",
            Path(appdata) / "Telegram Desktop Beta" / "tdata",
        ))
    for path in candidates:
        if is_tdata(path):
            return path
    return None


def is_tdata(path):
    path = Path(path)
    return path.is_dir() and any((path / name).is_file() for name in ("key_datas", "key_data"))


def _tdf_payload(path):
    with Path(path).open("rb") as stream:
        if stream.read(4) != b"TDF$":
            raise ValueError("invalid Telegram cache file")
        version = stream.read(4)
        data = stream.read(index.MAX_INDEX_BYTES + 1)
    if len(version) != 4 or len(data) > index.MAX_INDEX_BYTES or len(data) < 16:
        raise ValueError("truncated Telegram cache file")
    payload, checksum = data[:-16], data[-16:]
    md5 = hashlib.md5(payload + len(payload).to_bytes(4, "little") + version + b"TDF$").digest()
    if md5 != checksum:
        raise ValueError("Telegram cache checksum mismatch")
    return payload


def _aes_key_iv(key, msg_key):
    sha_a = hashlib.sha1(msg_key[:16] + key[8:40]).digest()
    sha_b = hashlib.sha1(key[40:56] + msg_key[:16] + key[56:72]).digest()
    sha_c = hashlib.sha1(key[72:104] + msg_key[:16]).digest()
    sha_d = hashlib.sha1(msg_key[:16] + key[104:136]).digest()
    return (sha_a[:8] + sha_b[8:20] + sha_c[4:16],
            sha_a[8:20] + sha_b[:8] + sha_c[16:20] + sha_d[:8])


class _LocalKeyMismatch(ValueError):
    """The decrypted Telegram data did not match its verification digest."""


def _decrypt_local(encrypted, pass_key):
    import tgcrypto

    if len(encrypted) < 32 or len(encrypted) % 16 or len(pass_key) != 256:
        raise ValueError("invalid Telegram encrypted data")
    msg_key = encrypted[:16]
    decrypted = bytearray(tgcrypto.ige256_decrypt(encrypted[16:], *_aes_key_iv(pass_key, msg_key)))
    if hashlib.sha1(decrypted).digest()[:16] != msg_key:
        raise _LocalKeyMismatch("Telegram local password is incorrect or cache is invalid")
    size = struct.unpack_from("<I", decrypted)[0]
    if size < 4 or size > len(decrypted):
        raise ValueError("invalid Telegram key data")
    return bytes(decrypted[4:size])


def _local_key(path, passcode):
    stream = memoryview(_tdf_payload(path))
    offset = 0

    def read_byte_array():
        nonlocal offset
        size = struct.unpack_from(">I", stream, offset)[0]
        offset += 4
        value = bytes(stream[offset:offset + size])
        offset += size
        if len(value) != size:
            raise ValueError("truncated Telegram key data")
        return value

    salt = read_byte_array()
    encrypted_key = read_byte_array()
    read_byte_array()
    if len(salt) != 32 or len(encrypted_key) != 288:
        raise ValueError("invalid Telegram local key envelope")
    key = hashlib.sha512(salt + passcode.encode("utf-8") + salt).digest()
    pass_key = hashlib.pbkdf2_hmac("sha512", key, salt, 100_000 if passcode else 1, 256)
    return _decrypt_local(encrypted_key, pass_key)


def _decrypt_tdf(path, key):
    payload = _tdf_payload(path)
    size = struct.unpack_from(">I", payload, 0)[0]
    if size > len(payload) - 4:
        raise ValueError("invalid Telegram cache payload")
    return _decrypt_local(payload[4:4 + size], key)


def _decrypt_tdef(path, key, *, live_index=False):
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    with Path(path).open("rb") as file:
        stream = nullcontext(file)
        if live_index and os.name == "nt":
            # Telegram's Windows byte-range lock prevents stream reads. A
            # read-only mapping can coexist with it. Snapshot checks still apply.
            size = os.fstat(file.fileno()).st_size
            if not 116 <= size <= index.MAX_INDEX_BYTES + 116:
                raise index.IndexFormatError("invalid cache index size")
            stream = mmap.mmap(file.fileno(), size, access=mmap.ACCESS_READ)
        with stream as data:
            if data.read(4) != b"TDEF":
                raise ValueError("invalid Telegram cache file")
            salt = data.read(64)
            encrypted_header = data.read(48)
            body = data.read(index.MAX_INDEX_BYTES + 1)
    if len(body) > index.MAX_INDEX_BYTES or len(salt) != 64 or len(encrypted_header) != 48:
        raise ValueError("truncated Telegram cache file")
    real_key = hashlib.sha256(key[:len(key) // 2] + salt[:32]).digest()
    iv = hashlib.sha256(key[len(key) // 2:] + salt[32:]).digest()[:16]

    def decrypt(data, block_index=0):
        counter = (int.from_bytes(iv, "big") + block_index).to_bytes(16, "big")
        cipher = Cipher(algorithms.AES(real_key), modes.CTR(counter), backend=default_backend())
        return cipher.decryptor().update(data)

    header = decrypt(encrypted_header)
    if header[0] != 0 or hashlib.sha256(key + salt + header[:16]).digest() != header[16:]:
        raise ValueError("Telegram local password is incorrect or cache is invalid")
    return decrypt(body, len(encrypted_header) // 16)


def _safe_file(path):
    return path.is_file() and not path.is_symlink() and path.resolve() == path


def _snapshot_read(path, read, snapshots):
    """Read a bounded file without modifying it; detect concurrent changes."""
    if not _safe_file(path):
        raise FileNotFoundError(path.name)
    before = path.stat()
    if before.st_size > index.MAX_INDEX_BYTES + 116:
        raise index.IndexFormatError("oversized index")
    value = read(path)
    after = path.stat()
    signature = lambda stat: (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    if signature(before) != signature(after):
        raise index.IndexFormatError("index changed during read")
    snapshots[path] = signature(after)
    return value


def _tdf_file(parent, name):
    # Telegram prefers its safe-write file; legacy 0/1 alternates are
    # considered only when that file doesn't exist.
    safe = parent / (name + "s")
    if safe.exists():
        return safe
    candidates = [parent / (name + suffix) for suffix in ("0", "1")]
    candidates = [path for path in candidates if _safe_file(path)]
    if not candidates:
        raise FileNotFoundError(name)
    return max(candidates, key=lambda path: path.stat().st_mtime_ns)


def _read_packs(tdata, key, snapshots):
    """Only access the default account's map and installed-set index."""
    account = tdata / index.account_folder()
    map_file = _tdf_file(account, "map")
    payload = _snapshot_read(map_file, _tdf_payload, snapshots)
    reader = index.Reader(payload)
    reader.blob()  # legacy salt
    reader.blob()  # legacy encrypted key
    encrypted_map = bytes(reader.blob())
    reader.end()
    installed = index.installed_stickers_key(_decrypt_local(encrypted_map, key))
    if not installed:
        return []
    file = _tdf_file(account, index.file_part(installed))
    data = _snapshot_read(file, lambda path: _decrypt_tdf(path, key), snapshots)
    return index.installed_packs(data)


def _read_cache_index(tdata, key, wanted, snapshots):
    # Sticker documents use the ordinary cache database. Never use another account's cache.
    cache = tdata / "user_data" / "cache"
    if not cache.exists():
        return cache, {}, [cache]
    version = cache / "version"
    has_version = version.exists()
    if has_version:
        contents = _snapshot_read(version, Path.read_bytes, snapshots)
        if len(contents) != 4:
            raise index.IndexFormatError("invalid cache generation")
        generation = struct.unpack("<i", contents)[0]
        if generation < 0:
            raise index.IndexFormatError("invalid cache generation")
    else:
        generation = 0
    absent = [] if has_version else [version]
    root = cache / str(generation)
    ready = root / "binlog-ready"
    if ready.exists():
        raise index.IndexFormatError("cache compaction in progress")
    binlog = root / "binlog"
    if not binlog.exists():
        return root, {}, absent + [ready, binlog]
    try:
        data = _snapshot_read(binlog, lambda path: _decrypt_tdef(path, key, live_index=True), snapshots)
    except PermissionError as exc:
        raise StickerApiError("telegram_cache_index_locked") from exc
    return root, index.cache_entries(data, wanted), absent + [ready]


def _validate_snapshot(snapshots, absent):
    if any(path.exists() for path in absent):
        raise index.IndexFormatError("cache changed during read")
    for path, before in snapshots.items():
        if not _safe_file(path):
            raise index.IndexFormatError("index changed during export")
        stat = path.stat()
        if (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns) != before:
            raise index.IndexFormatError("index changed during export")


def _read_cache_value(root, entry, key):
    path = root.joinpath(*entry.parts)
    if not _safe_file(path):
        raise FileNotFoundError("cache value")
    # TDEF stores a block-padded value. The index supplies its logical size.
    if path.stat().st_size != 116 + ((entry.size + 15) // 16) * 16:
        raise ValueError("invalid cache value length")
    data = _decrypt_tdef(path, key)[:entry.size]
    if len(data) != entry.size or index.xxh32(data) != entry.checksum:
        raise ValueError("cache value checksum mismatch")
    return data


def _read_sticker(root, entry, doc, key):
    if doc.size and doc.size != entry.size:
        raise ValueError("cached document size mismatch")
    data = _read_cache_value(root, entry, key)
    if doc.extension == ".tgs":
        if not data.startswith(b"\x1f\x8b\x08"):
            raise ValueError("invalid TGS sticker")
    elif doc.extension == ".webm":
        if not data.startswith(b"\x1a\x45\xdf\xa3") or b"\x42\x82\x84webm" not in data[:64]:
            raise ValueError("invalid WebM sticker")
    else:
        if image_format(data) != ".webp":
            raise ValueError("not a WebP sticker")
        with Image.open(io.BytesIO(data)) as image:
            if (image.format != "WEBP" or getattr(image, "is_animated", False)
                    or image.width * image.height > 16 * 1024 * 1024):
                raise ValueError("unsupported cached sticker")
            image.verify()
    return data


def _read_preview(root, entry, key):
    if entry.size > 512 * 1024:
        return None
    try:
        data = _read_cache_value(root, entry, key)
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in {"WEBP", "PNG", "JPEG"} or max(image.size) > 1024:
                return None
            image.thumbnail((168, 136))
            with io.BytesIO() as stream:
                image.convert("RGBA").save(stream, format="WEBP", quality=82)
                return stream.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def ordered_destination(folder):
    return Path(folder) / ORDERED_FOLDER


def read_exported_packs(folder):
    """Read our own generated manifest, validating every relative path."""
    root = ordered_destination(folder)
    manifest = root / _PACK_MANIFEST
    if not _safe_file(manifest):
        return []
    try:
        if manifest.stat().st_size > index.MAX_INDEX_BYTES:
            return []
        raw = json.loads(manifest.read_text(encoding="utf-8"))
        if (raw["version"] != 1 or not isinstance(raw["packs"], list)
                or len(raw["packs"]) > index.MAX_PACKS):
            return []
        result = []
        ids = set()
        document_count = 0
        for pack in raw["packs"]:
            name = pack["folder"]
            if (not isinstance(name, str) or not re.fullmatch(r"pack-[0-9]{1,20}", name)
                    or name in ids or not isinstance(pack["title"], str)):
                return []
            ids.add(name)
            path = root / name
            if not path.is_dir() or path.resolve() != path:
                return []
            if not isinstance(pack["files"], list) or not isinstance(pack["members"], list):
                return []
            images = []
            filenames = {}
            for item in pack["files"]:
                if not isinstance(item, str):
                    return []
                match = re.fullmatch(r"([0-9]{1,20})\.(webp|tgs|webm)", item)
                if not match or match[1] in filenames:
                    return []
                filenames[match[1]] = item
                file = path / item
                if _safe_file(file):
                    images.append(file)
            total = pack["total"]
            if (type(total) is not int or not len(images) <= total <= index.MAX_DOCUMENTS
                    or len(pack["members"]) > total):
                return []
            document_count += total
            if document_count > index.MAX_DOCUMENTS:
                return []
            positions = {}
            cards = []
            original_files = set(images)
            last = 0
            for member in pack["members"]:
                position = member["position"]
                doc_id = member["id"]
                if (type(position) is not int or not last < position <= total
                        or not isinstance(doc_id, str) or not re.fullmatch(r"[0-9]{1,20}", doc_id)):
                    return []
                last = position
                original = None
                if member["status"] == "cached":
                    filename = filenames.get(doc_id)
                    if filename is None or filename in positions:
                        return []
                    positions[filename] = position
                    if path / filename in original_files:
                        original = path / filename
                preview = None
                if member.get("preview") is True:
                    candidate = root / _PREVIEW_DIR / name / f"{doc_id}.webp"
                    if _safe_file(candidate):
                        preview = candidate
                if original or preview:
                    cards.append((original, preview))
            if list(positions) != pack["files"]:
                return []
            result.append({"path": path, "title": pack["title"], "total": total,
                           "images": images, "positions": positions, "cards": cards})
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _publish_ordered(output, staged, temp):
    # Keep the previous complete export if publishing fails.
    backup = temp / "previous"
    if output.exists():
        if not output.is_dir() or output.resolve() != output:
            raise OSError("unsafe Telegram export directory")
        output.replace(backup)
    try:
        staged.replace(output)
    except OSError:
        if backup.exists():
            backup.replace(output)
        raise


def export_installed_packs(output, *, passcode="", should_stop, on_progress):
    """Export the default account's installed sticker packs in stored order.

    No network, session import, arbitrary cache scan, or write to tdata.
    The previous complete export is preserved if cancelled.
    """
    tdata = find_tdata_path()
    if tdata is None:
        raise StickerApiError("telegram_desktop_not_found")
    tdata = tdata.resolve()
    key_path = next((tdata / name for name in ("key_datas", "key_data")
                     if _safe_file(tdata / name)), None)
    snapshots = {}
    try:
        if key_path is None:
            raise ValueError("missing key")
        key = _snapshot_read(key_path, lambda path: _local_key(path, passcode), snapshots)
        if len(key) != 256:
            raise ValueError("invalid local key")
    except _LocalKeyMismatch:
        error = "telegram_local_password_retry" if passcode else "telegram_local_password_required"
        raise StickerApiError(error) from None
    except (OSError, ValueError, IndexError, struct.error):
        raise StickerApiError("telegram_local_data_locked") from None
    try:
        packs = _read_packs(tdata, key, snapshots)
        wanted = {index.document_key(doc) for pack in packs for doc in pack.documents if doc.extension}
        wanted.update(doc.thumbnail_key for pack in packs for doc in pack.documents if doc.thumbnail_key)
        root, entries, absent = _read_cache_index(tdata, key, wanted, snapshots)
    except (OSError, ValueError, IndexError, struct.error):
        raise StickerApiError("telegram_pack_index_unavailable") from None
    if not packs:
        raise StickerApiError("telegram_installed_packs_empty")

    output = Path(output)
    if output.resolve() != output:
        raise StickerApiError("telegram_source_write_failed")
    output.parent.mkdir(parents=True, exist_ok=True)
    total = sum(pack.total for pack in packs)
    added = reused = missing = unsupported = invalid = processed = previews_only = 0
    manifest = []
    failed = []
    with TemporaryDirectory(prefix="telegram-ordered-", dir=output.parent.parent) as directory:
        temp = Path(directory)
        staged = temp / "ordered"
        staged.mkdir()
        for pack in packs:
            if should_stop():
                return {"ok": False, "cancelled": True, "added": 0, "reused": 0, "failed": []}
            name = f"pack-{pack.id}"
            folder = staged / name
            folder.mkdir()
            files = []
            positions = []
            missing += pack.total - len(pack.documents)
            processed += pack.total - len(pack.documents)
            on_progress(processed, added + reused, {"total": total})
            seen = set()
            for doc in pack.documents:
                if should_stop():
                    return {"ok": False, "cancelled": True, "added": 0, "reused": 0, "failed": []}
                status = "missing"
                if doc.id in seen:
                    invalid += 1
                    status = "invalid"
                elif not doc.extension:
                    unsupported += 1
                    status = "unsupported"
                elif (entry := entries.get(index.document_key(doc))) is None:
                    missing += 1
                else:
                    try:
                        data = _read_sticker(root, entry, doc, key)
                    except FileNotFoundError:
                        missing += 1
                    except (OSError, ValueError, Image.DecompressionBombError):
                        invalid += 1
                        status = "invalid"
                        failed.append({"name": f"{pack.title} #{doc.position}",
                                       "error": "telegram_cache_file_invalid"})
                    else:
                        filename = f"{doc.id}{doc.extension}"
                        old = output / name / filename
                        if (_safe_file(old) and old.stat().st_size == len(data)
                                and old.read_bytes() == data):
                            reused += 1
                        else:
                            added += 1
                        (folder / filename).write_bytes(data)
                        files.append(filename)
                        status = "cached"
                member = {"id": str(doc.id), "position": doc.position, "status": status}
                if (doc.id not in seen and (status != "cached" or doc.extension != ".webp")
                        and (thumbnail := entries.get(doc.thumbnail_key)) is not None):
                    preview = _read_preview(root, thumbnail, key)
                    if preview is not None:
                        preview_dir = staged / _PREVIEW_DIR / name
                        preview_dir.mkdir(parents=True, exist_ok=True)
                        (preview_dir / f"{doc.id}.webp").write_bytes(preview)
                        member["preview"] = True
                        previews_only += status != "cached"
                seen.add(doc.id)
                positions.append(member)
                processed += 1
                on_progress(processed, added + reused, {"total": total})
            manifest.append({"folder": name, "title": pack.title or name, "total": pack.total,
                             "files": files, "members": positions})
        if should_stop():
            return {"ok": False, "cancelled": True, "added": 0, "reused": 0, "failed": []}
        try:
            _validate_snapshot(snapshots, absent)
        except (OSError, ValueError):
            raise StickerApiError("telegram_pack_index_unavailable") from None
        (staged / _PACK_MANIFEST).write_text(
            json.dumps({"version": 1, "packs": manifest}, ensure_ascii=False), encoding="utf-8")
        _publish_ordered(output, staged, temp)
    return {"ok": bool(added or reused), "added": added, "reused": reused,
            "failed": failed, "cancelled": False, "folder": str(output),
            "pack_count": len(packs), "total": total, "missing": missing,
            "unsupported": unsupported, "invalid": invalid, "previews_only": previews_only}
