"""Check GitHub for a newer stable StickerCarry release."""

import json
import re
import webbrowser
from http.client import HTTPException
from urllib.request import Request, urlopen

from . import __version__

_REPOSITORY = "lyj00422/StickerCarry"
_LATEST = f"https://api.github.com/repos/{_REPOSITORY}/releases/latest"
_VERSION = re.compile(r"v?(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
_MAX_RESPONSE = 1024 * 1024


def _newer_release(tag):
    match = _VERSION.fullmatch(tag) if isinstance(tag, str) else None
    current = _VERSION.fullmatch(__version__)
    return bool(match and current and tuple(map(int, match.groups())) > tuple(map(int, current.groups())))


def check():
    request = Request(_LATEST, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "StickerCarry",
    })
    try:
        with urlopen(request, timeout=5) as response:
            payload = response.read(_MAX_RESPONSE + 1)
        if len(payload) > _MAX_RESPONSE:
            return None
        release = json.loads(payload)
    except (ValueError, OSError, HTTPException):
        return None
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None
    tag = release.get("tag_name")
    return {"current": __version__, "tag": tag} if _newer_release(tag) else None


def open_release(tag):
    if not _newer_release(tag):
        return False
    try:
        return webbrowser.open(f"https://github.com/{_REPOSITORY}/releases/tag/{tag}")
    except (OSError, webbrowser.Error):
        return False
