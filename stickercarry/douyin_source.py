"""Read personal sticker collections using the GPL-3.0 OhMyMeme downloader.

Request signing, collection parameters, pagination and the animated-original
selection are extracted from src/douyin.py. See THIRD_PARTY_NOTICES.md.
"""

import random
import string
import time
from contextlib import contextmanager
from urllib.parse import quote, urlencode

from curl_cffi import requests
from curl_cffi.requests.exceptions import RequestException

from ._douyin_abogus import ABogus
from .sticker_api import StickerApiError

_API_STICKER = "https://www.douyin.com/aweme/v1/web/im/resource/list/aggregation"
_API_SELF = "https://www.douyin.com/aweme/v1/web/user/profile/self/"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/90.0.4430.212 Safari/537.36"
)
_HEADERS = {
    "User-Agent": _UA,
    "Referer": "https://www.douyin.com/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_COLLECTION_PARAMS = {
    "device_platform": "webapp",
    "aid": "1128",
    "channel": "channel_pc_web",
    "scenes": "CUSTOM_STICKER_PAGE",
    "custom_page_size": "100",
    "version_code": "170400",
    "version_name": "17.4.0",
    "cookie_enabled": "true",
    "screen_width": "1536",
    "screen_height": "864",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "90.0.4430.212",
    "browser_online": "true",
    "engine_name": "Blink",
    "engine_version": "90.0.4430.212",
    "os_name": "Windows",
    "os_version": "10",
    "cpu_core_num": "12",
    "device_memory": "8",
    "platform": "PC",
}


def _verify_fp():
    alphabet = string.digits + string.ascii_uppercase + string.ascii_lowercase
    milliseconds = int(round(time.time() * 1000))
    base36 = ""
    while milliseconds:
        milliseconds, remainder = divmod(milliseconds, 36)
        base36 = alphabet[remainder].lower() + base36
    suffix = random.choices(alphabet, k=36)
    for index in (8, 13, 18, 23):
        suffix[index] = "_"
    suffix[14] = "4"
    suffix[19] = alphabet[(alphabet.index(suffix[19]) & 3) | 8]
    return "verify_" + base36 + "_" + "".join(suffix)


def _read_page(session, endpoint, params, error_code):
    # OhMyMeme signs this parameter set before submitting the collection request.
    params = {**params, "msToken": ""}
    signed = quote(ABogus().get_value(params, "GET"), safe="")
    try:
        response = session.get(
            f"{endpoint}?{urlencode(params)}&a_bogus={signed}",
            timeout=15,
            allow_redirects=False,
        )
        data = response.json()
    except (RequestException, ValueError):
        raise StickerApiError(error_code) from None
    if response.status_code != 200 or not isinstance(data, dict) or data.get("status_code") != 0:
        raise StickerApiError(error_code)
    return data


def _collection_pages(session, should_stop):
    cursor = 0
    visited = {cursor}
    while not should_stop():
        response = _read_page(
            session, _API_STICKER, {**_COLLECTION_PARAMS, "custom_cursor": str(cursor)},
            "douyin_collection_unavailable",
        )
        page = response.get("custom_sticker_page_list")
        if not isinstance(page, dict) or not isinstance(page.get("resources", []), list):
            raise StickerApiError("douyin_collection_unavailable")
        for resource in page.get("resources", []):
            if not isinstance(resource, dict) or not isinstance(resource.get("stickers", []), list):
                raise StickerApiError("douyin_collection_unavailable")
            for sticker in resource.get("stickers", []):
                if should_stop():
                    return
                if not isinstance(sticker, dict):
                    raise StickerApiError("douyin_collection_unavailable")
                asset = sticker.get("animate_url") or sticker.get("static_url") or {}
                urls = asset.get("url_list", []) if isinstance(asset, dict) else []
                if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
                    raise StickerApiError("douyin_collection_unavailable")
                identifier = sticker.get("id_str")
                if not isinstance(identifier, str) or not identifier.strip():
                    identifier = None
                original = next((url for url in urls if "origin" in url.lower()), urls[0]) if urls else None
                if identifier or original:
                    yield identifier, original
        if not page.get("has_more"):
            break
        cursor = page.get("next_cursor")
        if not isinstance(cursor, (int, str)) or cursor in visited or cursor == "0":
            raise StickerApiError("douyin_collection_unavailable")
        visited.add(cursor)


@contextmanager
def _session(cookie):
    cookies = {}
    for entry in cookie.split(";"):
        name, sep, value = entry.strip().partition("=")
        if sep and name and value:
            cookies[name] = value
    if not cookies:
        raise StickerApiError("douyin_login_required")
    cookies.setdefault("verifyFp", _verify_fp())
    cookies.setdefault("s_v_web_id", _verify_fp())
    cookies.setdefault("msToken", "".join(random.choices(string.ascii_letters + string.digits, k=126)) + "==")
    with requests.Session(impersonate="chrome124", headers=_HEADERS) as session:
        for name, value in cookies.items():
            session.cookies.set(name, value, domain=".douyin.com")
        yield session


def _self_profile(session):
    return _read_page(
        session, _API_SELF, {"device_platform": "webapp", "aid": "6383"},
        "douyin_login_required",
    )


def account_id(cookie):
    """Confirm the signed-in account before making its collection available."""
    with _session(cookie) as session:
        data = _self_profile(session)
    user = data.get("user")
    if not isinstance(user, dict):
        profile = data.get("data")
        user = profile.get("user") if isinstance(profile, dict) else None
    if isinstance(user, dict):
        for key in ("uid", "user_id", "sec_uid"):
            value = user.get(key)
            if isinstance(value, (str, int)) and str(value) not in ("", "0"):
                return str(value)
        for key in ("uid", "user_id"):
            value = data.get(key)
            if isinstance(value, (str, int)) and str(value) not in ("", "0"):
                return str(value)
    cookies = dict(
        entry.strip().partition("=")[::2]
        for entry in cookie.split(";")
        if "=" in entry
    )
    stable_id = cookies.get("uid_tt") or cookies.get("uid_tt_ss")
    if stable_id:
        return stable_id
    raise StickerApiError("douyin_login_required")


def collection(cookie, *, should_stop):
    """Yield media references from the separately authenticated Douyin session."""
    for identifier, url in collection_refs(cookie, should_stop=should_stop):
        if url:
            yield identifier or "表情", url


def collection_refs(cookie, *, should_stop):
    """Yield stable sticker IDs when present, including anonymous media for export."""
    with _session(cookie) as session:
        if should_stop():
            return
        _self_profile(session)
        yield from _collection_pages(session, should_stop)
