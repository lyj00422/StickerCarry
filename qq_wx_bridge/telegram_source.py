"""Read installed Telegram Desktop sticker packs using its local session."""

import hashlib
import os
import struct
from pathlib import Path

from .qq_source import image_format
from .sticker_api import StickerApiError

_CACHE_DIRS = (Path("user_data/cache"), Path("user_data/media_cache"))
_MAX_CACHE_FILES = 100_000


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
        data = stream.read()
    if len(data) < 16:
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


def _decrypt_local(encrypted, pass_key):
    import tgcrypto

    msg_key = encrypted[:16]
    decrypted = bytearray(tgcrypto.ige256_decrypt(encrypted[16:], *_aes_key_iv(pass_key, msg_key)))
    if hashlib.sha1(decrypted).digest()[:16] != msg_key:
        raise ValueError("Telegram local password is incorrect or cache is invalid")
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
    key = hashlib.sha512(salt + passcode.encode("utf-8") + salt).digest()
    pass_key = hashlib.pbkdf2_hmac("sha512", key, salt, 100_000 if passcode else 1, 256)
    return _decrypt_local(encrypted_key, pass_key)


def _decrypt_tdf(path, key):
    payload = _tdf_payload(path)
    size = struct.unpack_from(">I", payload, 0)[0]
    if size > len(payload) - 4:
        raise ValueError("invalid Telegram cache payload")
    return _decrypt_local(payload[4:4 + size], key)


def _decrypt_tdef(path, key):
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    with Path(path).open("rb") as stream:
        if stream.read(4) != b"TDEF":
            raise ValueError("invalid Telegram cache file")
        salt = stream.read(64)
        encrypted_header = stream.read(48)
        body = stream.read()
    if len(salt) != 64 or len(encrypted_header) != 48:
        raise ValueError("truncated Telegram cache file")
    real_key = hashlib.sha256(key[:len(key) // 2] + salt[:32]).digest()
    iv = hashlib.sha256(key[len(key) // 2:] + salt[32:]).digest()[:16]

    def decrypt(data, block_index=0):
        counter = (int.from_bytes(iv, "big") + block_index).to_bytes(16, "big")
        cipher = Cipher(algorithms.AES(real_key), modes.CTR(counter), backend=default_backend())
        return cipher.decryptor().update(data)

    header = decrypt(encrypted_header)
    if hashlib.sha256(key + salt + header[:16]).digest() != header[16:]:
        raise ValueError("Telegram local password is incorrect or cache is invalid")
    return decrypt(body, len(encrypted_header) // 16)


def _cache_files(tdata):
    for relative in _CACHE_DIRS:
        root = tdata / relative
        if not root.is_dir() or root.is_symlink():
            continue
        for current, directories, files in os.walk(root, followlinks=False):
            base = Path(current)
            directories[:] = [name for name in directories if not (base / name).is_symlink()]
            for name in files:
                path = base / name
                if not path.is_symlink() and path.is_file() and name not in {"version", "binlog", "maps", "maps0", "maps1"}:
                    yield path


def export_cache(output, *, passcode="", should_stop, on_progress):
    """Extract cached WebP stickers locally, without contacting Telegram."""
    tdata = find_tdata_path()
    if tdata is None:
        raise StickerApiError("telegram_desktop_not_found")
    key_path = next((tdata / name for name in ("key_datas", "key_data") if (tdata / name).is_file()), None)
    try:
        key = _local_key(key_path, passcode)
    except (OSError, ValueError, IndexError, struct.error):
        raise StickerApiError("telegram_local_data_locked") from None
    files = list(_cache_files(tdata))
    if len(files) > _MAX_CACHE_FILES:
        raise StickerApiError("telegram_cache_too_large")
    if not files:
        raise StickerApiError("telegram_stickers_not_cached")

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    existing = {path.stem.rsplit("-", 1)[-1] for path in output.glob("*.webp")
                if path.is_file() and not path.is_symlink()}
    exported = reused = skipped = 0
    failed = []
    total = len(files)
    for index, path in enumerate(files, 1):
        if should_stop():
            break
        try:
            if path.stat().st_size > 20 * 1024 * 1024:
                skipped += 1
                continue
            with path.open("rb") as stream:
                magic = stream.read(4)
            data = _decrypt_tdef(path, key) if magic == b"TDEF" else _decrypt_tdf(path, key) if magic == b"TDF$" else None
            if not data or image_format(data) != ".webp":
                skipped += 1
                continue
            digest = hashlib.sha256(data).hexdigest()
            if digest in existing:
                reused += 1
            else:
                destination = output / f"telegram-{index:05}-{digest}.webp"
                temporary = destination.with_suffix(".tmp")
                temporary.write_bytes(data)
                temporary.replace(destination)
                existing.add(digest)
                exported += 1
        except (OSError, ValueError, IndexError, struct.error):
            failed.append({"index": index, "name": path.name, "error": "telegram_cache_file_invalid"})
        finally:
            on_progress(index, exported + reused, {"total": total})
    return {
        "ok": bool(exported or reused), "added": exported, "reused": reused,
        "skipped": [{"name": "Telegram 缓存中非静态贴纸", "reason": "telegram_cache_item_skipped", "count": skipped}] if skipped else [],
        "failed": failed, "cancelled": should_stop(), "folder": str(output),
    }
