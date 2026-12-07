"""Synthetic binary fixtures based on the pinned upstream storage formats."""
import gzip
import hashlib
import importlib.util
import io
import json
import struct
import sys
import threading
import types
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PIL import Image

from qq_wx_bridge import telegram_index as index, telegram_source as source
from qq_wx_bridge.sticker_api import StickerApiError


def u32(value):
    return struct.pack(">I", value)


def i32(value):
    return struct.pack(">i", value)


def u64(value):
    return struct.pack(">Q", value)


def blob(data):
    return u32(len(data)) + data


def string(value):
    return blob(value.encode("utf-16-be"))


def location(payload=b""):
    return u32(0x80000000) + blob(payload)


def thumbnail_location(identifier, dc=2):
    return location(struct.pack(">HBBIQ", dc, 0x22, ord("m"), 0, identifier)
                    + bytes(24) + blob(b"") + i32(128) + i32(128))


def document(identifier, size, *, version=6, mime="image/webp", dc=2, thumbnail=False):
    return b"".join((
        u64(identifier), u64(0), i32(0), blob(b""), u32(0x7FFFFFFF), u32(version),
        string("sticker.webp"), string(mime), i32(dc), u32(size),
        i32(512), i32(512), i32(3), string("🙂"), i32(1),
        struct.pack(">q", -1) if version == 6 else i32(-1),
        i32(0) if version >= 4 else b"",
        i32(0) if version >= 5 else b"",
        thumbnail_location(identifier, dc) if thumbnail else location(),
        i32(0), location(), i32(0), i32(0), blob(b""),
    ))


def sticker_set(identifier, title, docs, *, declared=None):
    return b"".join((
        u64(identifier), u64(0), u64(0), string(title), string("sample"),
        i32(len(docs) if declared is None else -declared), i32(0), i32(0),
        u64(0), i32(0), location(),
        b"".join(docs) + u32(0) + u32(0) if declared is None else b"",
    ))


def sets(records, order):
    return u32(0xFFFFFFFF) + u32(4) + u32(len(records)) + b"".join(records) + u32(len(order)) + b"".join(map(u64, order))


def header(*, timed=True):
    return bytes((0, int(timed))) + bytes(14)


def store(identifier, place, data, *, timed=True, dc=2, checksum=None, thumb=False, high=None):
    checksum = index.xxh32(data) if checksum is None else checksum
    if high is None:
        high = (0x200 if thumb else 0x100) | dc
    return (bytes((1, 2)) + len(data).to_bytes(3, "little") + place
            + struct.pack("<IQQ", checksum, high, identifier)
            + (bytes(16) if timed else b""))


def batch(kind, *records):
    return bytes((kind,)) + len(records).to_bytes(3, "little") + bytes(12) + b"".join(records)


def tdf(path, payload):
    version = struct.pack("<I", 7005001)
    checksum = hashlib.md5(payload + struct.pack("<I", len(payload)) + version + b"TDF$").digest()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"TDF$" + version + payload + checksum)


def tdef(path, key, data):
    """Real encrypted TDEF fixture, including block padding and header."""
    salt = bytes(range(64))
    header_bytes = bytes(16)
    checksum = hashlib.sha256(key + salt + header_bytes).digest()
    aes_key = hashlib.sha256(key[:128] + salt[:32]).digest()
    iv = hashlib.sha256(key[128:] + salt[32:]).digest()[:16]
    encryptor = Cipher(algorithms.AES(aes_key), modes.CTR(iv)).encryptor()
    padding = b"\xC1" * (-len(data) % 16)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"TDEF" + salt + encryptor.update(header_bytes + checksum + data + padding))


def webp(color):
    output = io.BytesIO()
    Image.new("RGBA", (12, 12), color).save(output, format="WEBP", lossless=True)
    return output.getvalue()


def encrypted_local(key, payload):
    """Independent synthetic AES-IGE writer for the existing local decoder."""
    plaintext = struct.pack("<I", len(payload) + 4) + payload
    plaintext += b"\x42" * (-len(plaintext) % 16)
    msg_key = hashlib.sha1(plaintext).digest()[:16]
    aes_key, iv = source._aes_key_iv(key, msg_key)
    encrypt = Cipher(algorithms.AES(aes_key), modes.ECB()).encryptor()
    prev_cipher, prev_plain = iv[:16], iv[16:]
    ciphertext = []
    xor = lambda left, right: bytes(a ^ b for a, b in zip(left, right))
    for offset in range(0, len(plaintext), 16):
        block = plaintext[offset:offset + 16]
        cipher = xor(encrypt.update(xor(block, prev_cipher)), prev_plain)
        ciphertext.append(cipher)
        prev_cipher, prev_plain = cipher, block
    return msg_key + b"".join(ciphertext)


class IndexTests(unittest.TestCase):
    def test_file_key_and_map(self):
        self.assertEqual(index.account_folder(), "D877F783D5D3EF8C")
        data = (u32(0x15) + blob(b"ignored") + u32(1) + u32(1) + bytes(16)
                + u32(0x10) + u64(0x0123456789ABCDEF) + bytes(24)
                + u32(0x19) + blob(b"") + blob(b""))
        self.assertEqual(index.installed_stickers_key(data), 0x0123456789ABCDEF)
        self.assertEqual(index.file_part(0x0123456789ABCDEF), "FEDCBA9876543210")
        with self.assertRaises(index.IndexFormatError):
            index.installed_stickers_key(data[:-1])
        with self.assertRaises(index.IndexFormatError):
            index.installed_stickers_key(u32(0xFFFFFFFF))

    def test_explicit_pack_order_document_order_and_types(self):
        first = sticker_set(10, "猫🙂", [document(2**63+5, 12), document(2, 20, version=5),
                                            document(3, 50, mime="video/webm")])
        second = sticker_set(11, "狗", [document(7, 12, version=3)])
        unloaded = sticker_set(12, "未加载", [], declared=3)
        special = sticker_set(0, "特殊", [document(5, 9, dc=0)])
        parsed = index.installed_packs(sets([first, second, unloaded, special], [11, 10, 12]))
        self.assertEqual([p.id for p in parsed], [11, 10, 12])
        self.assertEqual(parsed[1].title, "猫🙂")
        self.assertEqual([d.id for d in parsed[1].documents], [2**63+5, 2, 3])
        self.assertEqual([d.position for d in parsed[1].documents], [1, 2, 3])
        self.assertEqual([d.extension for d in parsed[1].documents], [".webp", ".webp", ".webm"])
        self.assertEqual(parsed[2].total, 3)
        self.assertEqual(parsed[2].documents, ())
        self.assertEqual(index.document_key(parsed[1].documents[0]), (0x102, 2**63+5))
        for data in (sets([first], [10])[:-1], sets([first], [99]),
                     sets([first], [10, 10]), u32(0xFFFFFFFF) + u32(99)):
            with self.subTest(data=data[-12:]):
                with self.assertRaises(index.IndexFormatError):
                    index.installed_packs(data)

    def test_binlog_store_overwrite_remove_and_thumbnail(self):
        a, b = b"1234567", b"abcdefg"
        wanted = {(0x102, 1), (0x102, 2)}
        for timed in (True, False):
            first = store(1, a, b"old", timed=timed)
            second = store(2, b, b"removed", timed=timed)
            newest = store(1, b, b"latest", timed=timed)
            thumb = store(1, a, b"thumb", timed=timed, thumb=True)
            log = header(timed=timed) + first + batch(2, second, newest, thumb)
            log += batch(3, struct.pack("<QQ", 0x102, 2))
            if timed:
                log += batch(4, struct.pack("<QQ", 0x102, 1))
            entries = index.cache_entries(log, wanted)
            self.assertEqual(set(entries), {(0x102, 1)})
            entry = entries[0x102, 1]
            self.assertEqual(entry.place, b)
            self.assertEqual(entry.parts, ("16", "263646566676"))
            self.assertEqual(entry.size, 6)
            with self.assertRaises(index.IndexFormatError):
                index.cache_entries(log[:-1], wanted)
        with self.assertRaises(index.IndexFormatError):
            index.cache_entries(header() + bytes(16), wanted)

    @unittest.skipUnless(importlib.util.find_spec("tgcrypto"), "tgcrypto is not installed")
    def test_real_tdf_envelope_with_synthetic_key(self):
        key = bytes(range(256))
        salt = bytes(reversed(range(32)))
        passcode = "fixture-only"
        hashed = hashlib.sha512(salt + passcode.encode() + salt).digest()
        pass_key = hashlib.pbkdf2_hmac("sha512", hashed, salt, 100_000, 256)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tdf(root / "key_datas", blob(salt) + blob(encrypted_local(pass_key, key)) + blob(b""))
            self.assertEqual(source._local_key(root / "key_datas", passcode), key)
            payload = sets([sticker_set(5, "测试", [document(42, 12)])], [5])
            tdf(root / "stickers", blob(encrypted_local(key, payload)))
            self.assertEqual(index.installed_packs(source._decrypt_tdf(root / "stickers", key))[0].id, 5)
            with self.assertRaises(ValueError):
                source._local_key(root / "key_datas", "wrong")

    @unittest.skipUnless(importlib.util.find_spec("tgcrypto"), "tgcrypto is not installed")
    def test_local_password_errors_are_distinct_from_damaged_key_data(self):
        salt = bytes(range(32))
        passcode = "fixture-only"
        hashed = hashlib.sha512(salt + passcode.encode() + salt).digest()
        pass_key = hashlib.pbkdf2_hmac("sha512", hashed, salt, 100_000, 256)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            key_path = root / "key_datas"
            output = source.ordered_destination(root / "telegram")
            tdf(key_path, blob(salt) + blob(encrypted_local(pass_key, bytes(256))) + blob(b""))
            with patch.object(source, "find_tdata_path", return_value=root):
                for entered, error in (("", "telegram_local_password_required"),
                                       ("wrong", "telegram_local_password_retry")):
                    with self.subTest(error=error), self.assertRaisesRegex(StickerApiError, error):
                        source.export_installed_packs(output, passcode=entered,
                                                      should_stop=lambda: False, on_progress=Mock())
                tdf(key_path, blob(salt) + blob(bytes(32)) + blob(b""))
                with self.assertRaisesRegex(StickerApiError, "telegram_local_data_locked"):
                    source.export_installed_packs(output, should_stop=lambda: False, on_progress=Mock())
                key_path.write_bytes(b"TDF$" + bytes(32))
                with self.assertRaisesRegex(StickerApiError, "telegram_local_data_locked"):
                    source.export_installed_packs(output, should_stop=lambda: False, on_progress=Mock())

    def test_xxh32_known_vectors(self):
        self.assertEqual(index.xxh32(b""), 0x02CC5D05)
        self.assertEqual(index.xxh32(b"a"), 0x550D7456)
        self.assertEqual(index.xxh32(b"abc"), 0x32D153FF)
        self.assertEqual(index.xxh32(bytes(range(32))), 0x830741C1)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name).resolve()
        self.tdata = root / "tdata"
        self.tdata.mkdir()
        self.output = source.ordered_destination(root / "telegram")
        self.key = bytes(range(256))
        self.key_path = self.tdata / "key_datas"
        self.key_path.touch()
        self.account = self.tdata / index.account_folder()
        self.metadata = self.account / (index.file_part(0x1234) + "s")
        self.cache = self.tdata / "user_data/cache/3"
        self.cache.mkdir(parents=True)
        (self.cache.parent / "version").write_bytes(struct.pack("<i", 3))
        tdf(self.account / "maps", blob(b"") + blob(b"") + blob(u32(0x10) + u64(0x1234) + bytes(24)))
        self.red = webp("red")
        self.blue = webp("blue")
        self.green = webp("green")
        self.records = [
            sticker_set(100, "猫", [
                document(99, len(self.red)), document(80, len(self.red), thumbnail=True), document(2, len(self.blue)),
                document(3, 123, mime="image/png"),
            ]),
            sticker_set(200, "狗", [document(99, len(self.red)), document(10, len(self.green))]),
            sticker_set(300, "未加载", [], declared=2),
        ]
        self.write_metadata([200, 100, 300])
        log = header() + store(99, b"1234567", self.red)
        log += store(2, b"abcdefg", self.blue)
        log += store(80, b"qwertyu", self.red)
        log += batch(3, struct.pack("<QQ", 0x102, 80))
        log += store(10, b"zyxwvut", self.green, checksum=0)
        # These must never be mistaken for the missing original.
        log += store(80, b"7654321", self.red, high=0x6D0502)
        log += store(123, b"9999999", self.red)
        tdef(self.cache / "binlog", self.key, log)
        for place, image in [(b"1234567", self.red), (b"abcdefg", self.blue),
                             (b"qwertyu", self.red), (b"zyxwvut", self.green),
                             (b"7654321", self.red), (b"9999999", self.red)]:
            entry = index.CacheEntry(place, len(image), index.xxh32(image))
            tdef(self.cache.joinpath(*entry.parts), self.key, image)
        # TDF/Ige dependency is external. This integration fixture substitutes
        # only the decrypted local metadata/key; it exercises real TDF envelope
        # checks, parsing, encrypted TDEF reads, cache checksums and export.
        self.addCleanup(patch.stopall)
        patch.object(source, "find_tdata_path", return_value=self.tdata).start()
        patch.object(source, "_local_key", return_value=self.key).start()
        patch.object(source, "_decrypt_local", side_effect=lambda encrypted, key: encrypted).start()

    def write_metadata(self, order):
        tdf(self.metadata, blob(sets(self.records, order)))

    def run_export(self, should_stop=lambda: False):
        return source.export_installed_packs(self.output, should_stop=should_stop,
                                             on_progress=lambda *args: None)

    def test_export_order_original_bytes_missing_and_reuse(self):
        before = {p.relative_to(self.tdata): p.read_bytes() for p in self.tdata.rglob("*") if p.is_file()}
        result = self.run_export()
        self.assertTrue(result["ok"])
        self.assertEqual((result["pack_count"], result["total"], result["added"],
                          result["missing"], result["unsupported"], result["invalid"]), (3, 8, 3, 3, 1, 1))
        packs = source.read_exported_packs(self.output.parent)
        self.assertEqual([p["title"] for p in packs], ["狗", "猫", "未加载"])
        self.assertEqual([p.name for p in packs[1]["images"]], ["99.webp", "2.webp"])
        self.assertEqual(packs[1]["positions"], {"99.webp": 1, "2.webp": 3})
        self.assertEqual(packs[0]["images"][0].read_bytes(), self.red)
        self.assertEqual(packs[1]["images"][1].read_bytes(), self.blue)
        self.assertFalse((self.output / "pack-100/80.webp").exists())
        self.assertFalse((self.output / "pack-200/10.webp").exists())
        self.assertEqual(result["previews_only"], 1)
        self.assertEqual([(original and original.name, preview and preview.name)
                          for original, preview in packs[1]["cards"]],
                         [("99.webp", None), (None, "80.webp"), ("2.webp", None)])
        self.assertEqual(before, {p.relative_to(self.tdata): p.read_bytes() for p in self.tdata.rglob("*") if p.is_file()})
        self.write_metadata([100, 200, 300])
        result = self.run_export()
        self.assertEqual((result["added"], result["reused"]), (0, 3))
        self.assertEqual([p["title"] for p in source.read_exported_packs(self.output.parent)], ["猫", "狗", "未加载"])

    def test_cancellation_and_bad_log_preserve_previous_export(self):
        self.run_export()
        manifest = self.output / "packs.json"
        before = manifest.read_bytes()
        self.assertTrue(self.run_export(should_stop=lambda: True)["cancelled"])
        self.assertEqual(manifest.read_bytes(), before)
        tdef(self.cache / "binlog", self.key, header() + bytes(16))
        with self.assertRaisesRegex(StickerApiError, "telegram_pack_index_unavailable"):
            self.run_export()
        self.assertEqual(manifest.read_bytes(), before)

    def test_desktop_library_and_zip_preserve_order(self):
        try:
            from qq_wx_bridge.desktop import Desktop
        except ModuleNotFoundError as exc:
            self.skipTest(f"Desktop dependency missing: {exc.name}")
        root = self.tdata.parent / "exports"
        telegram = root / "Telegram"
        self.output = source.ordered_destination(telegram)
        self.run_export()
        # A stray file from an older run must not bypass the manifest.
        stale = self.output / "pack-100/777.webp"
        stale.write_bytes(self.red)
        legacy = self.output.parent / "Telegram legacy cache"
        legacy.mkdir()
        (legacy / "unrelated.webp").write_bytes(self.red)
        desktop = object.__new__(Desktop)
        desktop._export_root = root
        desktop._export_accounts = {}
        desktop._folders = []
        desktop._lock = threading.Lock()
        desktop._scan_lock = threading.Lock()
        desktop._files = {"wechat": {}, "qq": {}, "telegram": {}}
        desktop._imported_paths = Mock(return_value=set())
        desktop._stop = threading.Event()
        desktop._status = {}
        desktop._start = lambda kind, total, run: run()
        result = desktop.import_external("telegram", "desktop_packs")
        self.assertEqual(result["folder"], str(telegram))
        library = desktop.library("qq")
        self.assertEqual([(folder["name"], folder["depth"], folder["count"])
                         for folder in library["folders"][:2]],
                         [("导出", 0, 3), ("Telegram", 1, 3)])
        packs = [folder for folder in library["folders"] if folder.get("telegram_pack")]
        self.assertEqual([(pack["name"], pack["count"], pack["pack_total"]) for pack in packs],
                         [("狗", 1, 2), ("猫", 2, 4), ("未加载", 0, 2)])
        self.assertEqual([Path(item["id"]).name for item in library["items"]],
                         ["99.webp", "99.webp", "80.webp", "2.webp"])
        preview = library["items"][2]
        self.assertTrue(preview["archive_only"] and preview["preview_only"])
        self.assertTrue(desktop.thumbnail(preview["id"], "qq").startswith("data:image/webp;"))
        self.assertEqual(desktop.register([preview["id"]], "qq")["error"], "telegram_sticker_unsupported")
        self.assertEqual(library["items"][1]["folders"], [
            str(root), str(telegram), str(self.output / "pack-100"),
        ])
        destination = self.tdata.parent / "cat.zip"
        desktop._window = Mock()
        desktop._window.create_file_dialog.return_value = [str(destination)]
        webview = types.SimpleNamespace(FileDialog=types.SimpleNamespace(SAVE="save"))
        with patch.dict(sys.modules, {"webview": webview}):
            result = desktop.save_telegram_pack(str(self.output / "pack-100"))
        self.assertTrue(result["ok"])
        with ZipFile(destination) as archive:
            self.assertEqual(archive.namelist(), ["00001-99.webp", "00003-2.webp"])
            self.assertEqual(archive.read("00003-2.webp"), self.blue)
        self.assertFalse(desktop.save_telegram_pack(str(self.output))["ok"])
        self.assertFalse(desktop.save_telegram_pack(str(legacy))["ok"])
        self.assertNotIn(str(legacy), [folder["path"] for folder in library["folders"]])
        for mode in ("desktop", "files", "folder"):
            self.assertFalse(desktop.import_external("telegram", mode)["ok"])

    def test_exports_animation_and_video_only_from_installed_sets(self):
        tgs = gzip.compress(b'{"v":"5.5.2","layers":[]}')
        webm = b"\x1a\x45\xdf\xa3\x87\x42\x82\x84webm"
        fixtures = [(41, b"tgsdata", tgs, "application/x-tgsticker"),
                    (12, b"webmdat", webm, "video/webm"),
                    (17, b"uninstl", tgs, "application/x-tgsticker")]
        documents = [document(doc_id, len(data), mime=mime) for doc_id, _, data, mime in fixtures]
        self.records = [sticker_set(100, "Animations and video", documents[:2]),
                        sticker_set(200, "Uninstalled", documents[2:])]
        self.write_metadata([100])
        log = header()
        for doc_id, place, data, _ in fixtures:
            log += store(doc_id, place, data)
            entry = index.CacheEntry(place, len(data), index.xxh32(data))
            tdef(self.cache.joinpath(*entry.parts), self.key, data)
        tdef(self.cache / "binlog", self.key, log)

        result = self.run_export()
        self.assertEqual((result["pack_count"], result["added"], result["invalid"]), (1, 2, 0))
        pack, = source.read_exported_packs(self.output.parent)
        self.assertEqual([p.name for p in pack["images"]], ["41.tgs", "12.webm"])
        self.assertEqual([p.read_bytes() for p in pack["images"]], [tgs, webm])
        self.assertEqual(pack["positions"], {"41.tgs": 1, "12.webm": 2})

    @unittest.skipUnless(sys.platform == "win32", "Windows cache lock")
    def test_read_only_binlog_mapping_while_windows_byte_range_is_locked(self):
        import msvcrt

        binlog = self.cache / "binlog"
        with binlog.open("r+b", buffering=0) as writer:
            msvcrt.locking(writer.fileno(), msvcrt.LK_NBLCK, 4)
            try:
                with self.assertRaises(PermissionError):
                    binlog.read_bytes()
                self.assertEqual(self.run_export()["added"], 3)
            finally:
                msvcrt.locking(writer.fileno(), msvcrt.LK_UNLCK, 4)

    def test_manifest_rejects_path_escape(self):
        self.run_export()
        path = self.output / "packs.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["packs"][0]["files"] = ["../outside.webp"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(source.read_exported_packs(self.output.parent), [])

    def test_locked_cache_index_preserves_previous_export(self):
        self.run_export()
        manifest = self.output / "packs.json"
        before = manifest.read_bytes()
        with patch.object(source, "_decrypt_tdef", side_effect=PermissionError):
            with self.assertRaisesRegex(StickerApiError, "telegram_cache_index_locked"):
                self.run_export()
        self.assertEqual(manifest.read_bytes(), before)

    def test_no_binlog_reports_missing_without_scanning(self):
        (self.cache / "binlog").unlink()
        result = self.run_export()
        self.assertFalse(result["ok"])
        self.assertEqual((result["missing"], result["unsupported"]), (7, 1))
        self.assertEqual(len(source.read_exported_packs(self.output.parent)), 3)


if __name__ == "__main__":
    unittest.main()
