"""Prepare original files for the official Douyin UI and check its readback."""

from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

from PIL import Image, ImageDraw, UnidentifiedImageError

from . import douyin_source, external_source
from .qq_source import image_format
from .sticker_api import StickerApiError


def _samples():
    label = uuid4().hex[:8].upper()
    for kind, background in (("PNG", "#075D54"), ("GIF", "#813B87")):
        frames = []
        for index in range(1 if kind == "PNG" else 2):
            frame = Image.new("RGB", (240, 240), background)
            draw = ImageDraw.Draw(frame)
            x = 35 + 115 * index
            draw.ellipse((x, 46, x + 55, 101), fill="white")
            draw.text((35, 136), f"TEST {label}", fill="white", font_size=21)
            draw.text((35, 179), f"{kind} {index + 1}", fill="white", font_size=24)
            frames.append(frame)
        with BytesIO() as output:
            frames[0].save(output, format=kind, save_all=kind == "GIF", append_images=frames[1:],
                           duration=650, loop=0)
            yield f"TEST-{label}.{kind.lower()}", output.getvalue()


def prepare(parent, paths, *, should_stop, on_progress):
    """Keep numbered originals in a dedicated, persistent folder."""
    folder = None
    entries = []
    seen = set()
    failed = []
    duplicates = 0
    inputs = _samples() if paths is None else ((path.name, path) for path in paths)
    for index, (name, source) in enumerate(inputs, 1):
        if should_stop():
            break
        try:
            if isinstance(source, Path):
                if source.resolve() != source or not source.is_file():
                    raise StickerApiError("batch_file_changed")
                with source.open("rb") as stream:
                    data = external_source._read_image(stream)
            else:
                data = source
            ext = image_format(data)
            if ext not in external_source.IMAGE_EXTENSIONS:
                raise StickerApiError("source_image_unsupported")
            digest = sha256(data).hexdigest()
            if digest in seen:
                duplicates += 1
            else:
                with Image.open(BytesIO(data)) as image:
                    frames = image.n_frames if getattr(image, "is_animated", False) else 1
                    image.verify()
                if folder is None:
                    folder = Path(mkdtemp(prefix="Douyin-", dir=parent))
                filename = f"{len(entries) + 1:04d}{ext}"
                destination = folder / filename
                temporary = destination.with_suffix(".tmp")
                try:
                    temporary.write_bytes(data)
                    temporary.replace(destination)
                finally:
                    temporary.unlink(missing_ok=True)
                entries.append({"name": filename, "source": name, "digest": digest, "frames": frames})
                seen.add(digest)
        except StickerApiError as error:
            failed.append({"index": index, "name": name, "error": str(error)})
        except (UnidentifiedImageError, Image.DecompressionBombError, SyntaxError, ValueError):
            failed.append({"index": index, "name": name, "error": "source_image_unsupported"})
        except OSError:
            failed.append({"index": index, "name": name, "error": "douyin_prepare_failed"})
        on_progress(index, len(entries), {})
    return {"ok": bool(entries), "folder": str(folder) if entries else None, "entries": entries,
            "done": len(entries), "failed": failed, "duplicates": duplicates, "cancelled": should_stop()}


def verify(cookie, baseline, entries, *, should_stop, on_progress):
    """Confirm only a unique new stable ID whose media exactly matches an input."""
    refs = list(douyin_source.collection_refs(cookie, should_stop=should_stop))
    stable_ids = Counter(identifier for identifier, _ in refs if identifier)
    candidates = [(identifier, url) for identifier, url in refs if identifier and identifier not in baseline]
    wanted = {entry["digest"] for entry in entries}
    matches = {}
    unavailable = 0
    for index, (identifier, url) in enumerate(candidates, 1):
        if should_stop():
            return {"ok": False, "cancelled": True}
        if not url:
            unavailable += 1
            continue
        try:
            digest = sha256(external_source._download_douyin_image(url)).hexdigest()
        except (StickerApiError, OSError, ValueError):
            unavailable += 1
        else:
            if digest in wanted:
                matches.setdefault(digest, []).append(identifier)
        on_progress(index, len(matches), {"total": len(candidates)})
    confirmed = []
    pending = []
    for entry in entries:
        ids = matches.get(entry["digest"], ())
        if not unavailable and len(ids) == 1 and stable_ids[ids[0]] == 1:
            confirmed.append({"name": entry["name"], "id": ids[0], "frames": entry["frames"]})
        else:
            pending.append(entry["name"])
    return {"ok": True, "confirmed": confirmed, "pending": pending, "candidates": len(candidates)}
