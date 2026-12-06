"""Read public TikTok profile metadata. Inspired by jesodium/Trisulfide."""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


BASE_URL = "https://www.tiktok.com"
UNIVERSAL = "__UNIVERSAL_DATA_FOR_REHYDRATION__"
SIGI = "SIGI_STATE"
FRONTITY = "__FRONTITY_CONNECT_STATE__"
MAX_PAGE_BYTES = 16 * 1024 * 1024
PAGE_TIMEOUT = 7


class DataScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.data = {}
        self.script_id = None
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            script_id = dict(attrs).get("id")
            if script_id in (UNIVERSAL, SIGI, FRONTITY):
                self.script_id = script_id

    def handle_data(self, data):
        if self.script_id is not None:
            self.chunks.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.script_id is not None:
            try:
                self.data[self.script_id] = json.loads("".join(self.chunks))
            except (ValueError, RecursionError):
                pass
            self.script_id = None
            self.chunks.clear()


def _object_at(data, *keys):
    for key in keys:
        if not isinstance(data, dict):
            return {}
        data = data.get(key)
    return data if isinstance(data, dict) else {}


def _read_html(path):
    request = Request(BASE_URL + path, headers={"Accept": "text/html"})
    with urlopen(request, timeout=PAGE_TIMEOUT) as response:
        body = response.read(MAX_PAGE_BYTES + 1)
    if len(body) > MAX_PAGE_BYTES:
        raise OSError("page exceeds 16 MiB")
    return body.decode("utf-8-sig", errors="replace")


def _read_page(path):
    parser = DataScripts()
    parser.feed(_read_html(path))
    parser.close()
    return parser.data


def _matches_username(user, username):
    handle = user.get("uniqueId")
    return isinstance(handle, str) and handle.lower() == username.lower()


def _profile_data(scripts, username):
    info = _object_at(scripts, UNIVERSAL, "__DEFAULT_SCOPE__", "webapp.user-detail", "userInfo")
    if _matches_username(_object_at(info, "user"), username):
        return info

    module = _object_at(scripts, SIGI, "UserModule")
    for key, user in _object_at(module, "users").items():
        if _matches_username(_object_at(user), username):
            return {"user": user, "stats": _object_at(module, "stats", key)}
    return {}


def _embed_profile(page, username):
    info = _object_at(page, "userInfo")
    if not _matches_username(info, username):
        return {}
    user = {
        key: info[key]
        for key in ("id", "uniqueId", "nickname", "verified", "signature", "privateAccount", "language")
        if key in info
    }
    if info.get("avatarThumbUrl"):
        user["avatarThumb"] = info["avatarThumbUrl"]
    stats = {
        key: info[key]
        for key in ("followerCount", "followingCount", "heartCount", "videoCount")
        if key in info
    }
    return {"user": user, "stats": stats}


def _video_location(page, username):
    videos = page.get("videoList")
    if not isinstance(videos, list):
        return None
    for video in videos[:3]:
        video = _object_at(video)
        video_id = str(video.get("id", ""))
        if video.get("privateItem") is True or not re.fullmatch(r"[0-9]{1,24}", video_id):
            continue
        try:
            scripts = _read_page(f"/@{username}/video/{video_id}")
        except HTTPError as exc:
            if exc.code in (401, 403, 429):
                return None
            continue
        except (OSError, HTTPException):
            continue

        detail = _object_at(scripts, UNIVERSAL, "__DEFAULT_SCOPE__", "webapp.video-detail")
        item = _object_at(detail, "itemInfo", "itemStruct") or _object_at(scripts, SIGI, "ItemModule", video_id)
        author = _object_at(item, "author")
        if author and not _matches_username(author, username):
            continue
        country = item.get("locationCreated")
        if str(item.get("id")) == video_id and isinstance(country, str) and re.fullmatch(r"[A-Z]{2}", country):
            return {"videoId": video_id, "countryCode": country, "field": "locationCreated"}
    return None


def _request_error(exc):
    if isinstance(exc, HTTPError):
        return f"TikTok returned HTTP {exc.code}"
    if isinstance(exc, URLError):
        return f"TikTok request failed: {exc.reason}"
    return f"TikTok request failed: {exc}"


def fetch_profile(username: str) -> dict:
    """Return public profile data, or a dictionary with an error message."""
    if not isinstance(username, str):
        return {"error": "expected a TikTok username"}
    username = username.strip().removeprefix("@").lower()
    if not re.fullmatch(r"[a-z0-9_.]{1,24}", username) or username.endswith("."):
        return {"error": "invalid TikTok username"}

    profile = {}
    source = "profile"
    error = "TikTok returned no matching public profile data"
    try:
        profile = _profile_data(_read_page(f"/@{username}"), username)
    except (OSError, HTTPException) as exc:
        error = _request_error(exc)
        if isinstance(exc, HTTPError) and exc.code in (401, 403, 429):
            return {"error": error}

    embed = {}
    if _object_at(profile, "user").get("privateAccount") is not True:
        path = f"/embed/@{username}"
        try:
            embed = _object_at(_read_page(path), FRONTITY, "source", "data", path)
        except (OSError, HTTPException) as exc:
            error = _request_error(exc)

    if not profile:
        profile = _embed_profile(embed, username)
        source = "embed"
    if not profile:
        return {"error": error}

    user = {key: value for key, value in profile["user"].items() if key != "region"}
    result = {**profile, "user": user, "profileSource": source}
    if user.get("privateAccount") is not True and _matches_username(_object_at(embed, "userInfo"), username):
        location = _video_location(embed, username)
        if location:
            result["videoLocation"] = location
    return result


def _print_tree(data, indent=""):
    for key, value in data.items():
        if value is None or value == "" or value == [] or value == {}:
            continue
        if isinstance(value, dict):
            print(f"{indent}{key}")
            _print_tree(value, indent + "  ")
            continue

        display = json.dumps(value, ensure_ascii=False)
        if isinstance(value, str):
            display = display[1:-1]
        if key.lower().endswith("time") and type(value) in (int, float):
            try:
                date = datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                display = f"{display} ({date})"
            except (ValueError, OverflowError, OSError):
                pass
        print(f"{indent}{json.dumps(key, ensure_ascii=False)[1:-1]}: {display}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username", nargs="?", help="TikTok handle, with or without @")
    parser.add_argument("--format", choices=("json", "tree"))
    args = parser.parse_args()

    try:
        username = args.username if args.username is not None else input("username: ")
        output_format = args.format
        if output_format is None and args.username is None:
            choice = input("format (j = json, b = tree): ").strip().lower()
            output_format = "json" if choice in ("j", "json") else "tree"
        result = fetch_profile(username)
    except (EOFError, KeyboardInterrupt):
        print("cancelled", file=sys.stderr)
        return 1

    if "error" in result:
        print(f"error: {result['error']}", file=sys.stderr)
        return 1
    if output_format == "tree":
        _print_tree(result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
