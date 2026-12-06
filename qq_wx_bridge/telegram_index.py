"""Bounded, read-only parsers for Telegram Desktop's sticker/cache indexes.

Format references (independently implemented):
Telegram Desktop b6595496ca487b5ab480243de8b7589d26d3769e:
storage/storage_account.cpp, storage/serialize_document.cpp,
storage/serialize_peer.cpp, data/data_types.cpp.
Desktop App lib_storage 2711d80b90b662434be744017313ef3b9377f8b2:
storage/cache/storage_cache_types.h and storage_cache_database_object.cpp.
"""

import hashlib
import struct
from dataclasses import dataclass

MAX_INDEX_BYTES = 64 * 1024 * 1024
MAX_PACKS = 1000
MAX_DOCUMENTS = 100_000
_MAX_FIELD = 4 * 1024 * 1024


class IndexFormatError(ValueError):
    """Unknown, truncated or inconsistent storage format."""


class Reader:
    """Qt 5.1 QDataStream (big endian) with bounded byte arrays."""

    def __init__(self, data):
        self.data = memoryview(data)
        self.pos = 0

    @property
    def remaining(self):
        return len(self.data) - self.pos

    def take(self, length):
        if length < 0 or length > self.remaining:
            raise IndexFormatError("truncated index")
        start = self.pos
        self.pos += length
        return self.data[start:self.pos]

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def i32(self):
        return struct.unpack(">i", self.take(4))[0]

    def u64(self):
        return struct.unpack(">Q", self.take(8))[0]

    def blob(self):
        length = self.u32()
        if length == 0xFFFFFFFF:
            return self.take(0)
        if length > _MAX_FIELD:
            raise IndexFormatError("oversized field")
        return self.take(length)

    def string(self):
        try:
            return bytes(self.blob()).decode("utf-16-be")
        except UnicodeError as exc:
            raise IndexFormatError("invalid QString") from exc

    def count(self, maximum):
        result = self.u32()
        if result > maximum:
            raise IndexFormatError("oversized index count")
        return result

    def end(self):
        if self.remaining:
            raise IndexFormatError("unexpected trailing index data")


def file_part(value):
    """Qt Desktop's FileKey filename: least significant hex digit first."""
    return f"{value:016X}"[::-1]


def account_folder(data_name="data"):
    return file_part(int.from_bytes(hashlib.md5(data_name.encode()).digest()[:8], "little"))


def installed_stickers_key(data):
    """Read only the installed-set pointer, skipping other map fields."""
    r = Reader(data)
    installed = 0
    # Single FileKey entries and the fixed-size key groups.
    single = {4, 7, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18, 19, 20,
              24, 26, 27, 28, 30, 31, 32}
    while r.remaining:
        tag = r.u32()
        if tag in single:
            value = r.u64()
            if tag == 11:
                installed = value
        elif tag == 0x10:
            installed = r.u64()
            r.take(24)
        elif tag in (0x16, 0x17):
            r.take(24)
        elif tag in (1, 2, 0x1D):
            r.take(r.count(MAX_DOCUMENTS) * 16)
        elif tag in (3, 5, 6):
            r.take(r.count(MAX_DOCUMENTS) * 28)
        elif tag == 0x15:
            r.blob()
        elif tag == 0x19:
            r.blob()
            r.blob()
        elif tag == 0x21:
            for _ in range(r.count(MAX_DOCUMENTS)):
                r.u64()
                r.blob()
        else:
            raise IndexFormatError("unsupported account map record")
    return installed


STICKER_EXTENSIONS = {
    "image/webp": ".webp",
    "application/x-tgsticker": ".tgs",
    "video/webm": ".webm",
}


@dataclass(frozen=True)
class Document:
    id: int
    dc: int
    mime: str
    size: int
    position: int
    extension: str
    thumbnail_key: tuple[int, int] | None


@dataclass(frozen=True)
class Pack:
    id: int
    title: str
    documents: tuple
    total: int


def _image_location(r):
    # Modern image locations are length-prefixed.
    if r.u32() != 0x80000000:
        raise IndexFormatError("unsupported image location")
    return r.blob()


def _thumbnail_key(location, document_id, dc):
    # StorageFileLocation::cacheKey for a modern document thumbnail.
    # The location carries a size letter and must belong to this document.
    if len(location) < 52:
        return None
    location_dc, kind, size_letter, _, location_id = struct.unpack_from(">HBBIQ", location)
    if kind == 0x22 and location_dc == dc and location_id == document_id and size_letter:
        return ((size_letter << 16) | 0x500 | dc, document_id)
    return None


def _document(r, position):
    document_id = r.u64()
    r.take(12)  # unused access hash/date
    r.blob()    # unused file reference
    if r.u32() != 0x7FFFFFFF:
        raise IndexFormatError("unsupported document version")
    version = r.u32()
    if version not in (3, 4, 5, 6):
        raise IndexFormatError("unsupported document version")
    r.blob()    # filename
    mime = r.string()
    dc, size = r.i32(), r.u32()
    r.take(8)   # dimensions
    kind = r.i32()
    set_type = None
    if kind == 3:  # StickerDocument
        r.blob()  # alt emoji
        set_type = r.i32()
        if set_type not in (0, 1, 2, 3, 4):
            raise IndexFormatError("unsupported sticker type")
        r.take(8 if version == 6 else 4)  # duration
        if version >= 4:
            r.take(4)
        if version >= 5:
            r.take(4)
    else:
        r.take(8 if version == 6 else 4)
    thumbnail = _image_location(r)
    r.take(4)
    _image_location(r)
    r.take(8)
    r.blob()  # inline thumbnail
    if not document_id or not 0 <= dc <= 255 or size > 0x7FFFFFFF:
        raise IndexFormatError("invalid document")
    extension = ""
    if kind == 3 and dc > 0 and set_type in (0, 1, 2):
        extension = STICKER_EXTENSIONS.get(mime, "")
    return Document(document_id, dc, mime, size, position, extension,
                    _thumbnail_key(thumbnail, document_id, dc) if extension else None)


def installed_packs(data):
    """Return the explicit installed-set order, not serialization order."""
    r = Reader(data)
    if r.u32() != 0xFFFFFFFF or r.u32() != 4:
        raise IndexFormatError("unsupported sticker-set version")
    records = {}
    document_count = 0
    for _ in range(r.count(MAX_PACKS)):
        set_id = r.u64()
        r.take(16)  # access hash and hash (not exported)
        title = r.string()
        r.blob()    # short name
        count = r.i32()
        if set_id in records or abs(count) > MAX_DOCUMENTS - document_count:
            raise IndexFormatError("invalid sticker set")
        document_count += abs(count)
        r.take(20)  # flags, install date, thumbnail id and type
        _image_location(r)
        docs = []
        if count >= 0:
            for position in range(1, count + 1):
                docs.append(_document(r, position))
            dates = r.count(count)
            if dates not in (0, count):
                raise IndexFormatError("invalid sticker dates")
            r.take(dates * 4)
            for _ in range(r.count(MAX_DOCUMENTS)):
                r.blob()
                r.take(r.count(MAX_DOCUMENTS) * 8)
        records[set_id] = Pack(set_id, title, tuple(docs), abs(count))
    order = [r.u64() for _ in range(r.count(MAX_PACKS))]
    r.end()
    if len(order) != len(set(order)) or any(i not in records for i in order):
        raise IndexFormatError("invalid installed pack order")
    return [records[i] for i in order]


def document_key(doc):
    """Full document key; distinct from Telegram's thumbnail key."""
    return (0x100 | doc.dc, doc.id)


@dataclass(frozen=True)
class CacheEntry:
    place: bytes
    size: int
    checksum: int

    @property
    def parts(self):
        digits = "".join(f"{byte:02X}"[::-1] for byte in self.place)
        return digits[:2], digits[2:]


def cache_entries(data, wanted):
    """Replay the format-0 Windows little-endian log for requested keys only.

    Store records are 32 bytes (48 with estimated time). MultiStore and
    MultiRemove contain a 16-byte header followed by records/keys.
    Reject partial/unknown records: a stale mapping must not be exported.
    """
    r = Reader(data)
    header = r.take(16)
    flags = int.from_bytes(header[1:4], "little")
    if header[0] != 0 or flags & ~1:
        raise IndexFormatError("unsupported cache format")
    timed = bool(flags & 1)
    store_size = 48 if timed else 32
    result = {}

    def store(record):
        if record[0] != 1:
            raise IndexFormatError("invalid store record")
        size = int.from_bytes(record[2:5], "little")
        if not size:
            raise IndexFormatError("empty cache record")
        key = struct.unpack_from("<QQ", record, 16)
        if key in wanted:
            result[key] = CacheEntry(bytes(record[5:12]), size,
                                     struct.unpack_from("<I", record, 12)[0])

    while r.remaining:
        kind = r.data[r.pos]
        if kind == 1:
            store(r.take(store_size))
            continue
        if kind not in (2, 3, 4) or (kind == 4 and not timed):
            raise IndexFormatError("unsupported cache record")
        batch = r.take(16)
        count = int.from_bytes(batch[1:4], "little")
        if not count or count > MAX_DOCUMENTS:
            raise IndexFormatError("invalid cache batch")
        if kind == 2:
            for _ in range(count):
                store(r.take(store_size))
        elif kind == 3:
            for _ in range(count):
                result.pop(struct.unpack("<QQ", r.take(16)), None)
        else:
            r.take(count * 16)  # access times do not change the mapping
    return result


def xxh32(data):
    """XXH32 (seed 0), used for lib_storage's plaintext record checksum."""
    mask = 0xFFFFFFFF
    p1, p2, p3, p4, p5 = 2654435761, 2246822519, 3266489917, 668265263, 374761393

    def rot(v, n):
        v &= mask
        return ((v << n) | (v >> (32 - n))) & mask

    pos = 0
    n = len(data)
    if n >= 16:
        lanes = [(p1 + p2) & mask, p2, 0, (-p1) & mask]
        while pos <= n - 16:
            for i, word in enumerate(struct.unpack_from("<IIII", data, pos)):
                lanes[i] = (rot(lanes[i] + word * p2, 13) * p1) & mask
            pos += 16
        h = sum(rot(v, s) for v, s in zip(lanes, (1, 7, 12, 18)))
    else:
        h = p5
    h = (h + n) & mask
    while pos <= n - 4:
        h = (rot(h + struct.unpack_from("<I", data, pos)[0] * p3, 17) * p4) & mask
        pos += 4
    while pos < n:
        h = (rot(h + data[pos] * p5, 11) * p1) & mask
        pos += 1
    h = ((h ^ (h >> 15)) * p2) & mask
    h = ((h ^ (h >> 13)) * p3) & mask
    return h ^ (h >> 16)
