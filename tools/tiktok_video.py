"""Public TikTok video metadata, timestamp decoding and batch reports."""
import csv
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import tiktok_browser as browser
from . import trisulfide as web
from .tiktok_profile import VIDEO_COUNTS, _count, _id_time, _iso_time, _stats, _unix_time

HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}
POST_PATH = re.compile(r"/@([a-z0-9_.]{1,24})/(video|photo)/([0-9]{1,20})/?", re.I)
NOTICE = "ID time may differ from publication time. Neither timestamp establishes when the video was filmed or the author's time zone."


def valid_url(value):
    if any(char.isspace() for char in value) or "\\" in value:
        raise ValueError("Enter a TikTok post URL or video ID.")
    url = urlsplit(value)
    if (url.scheme != "https" or url.hostname not in HOSTS or url.username is not None
            or url.password is not None or url.port not in (None, 443)):
        raise ValueError("Use an HTTPS TikTok link: tiktok.com, vm.tiktok.com or vt.tiktok.com.")
    return urlunsplit(("https", url.netloc, url.path, url.query, ""))


def post_id(value):
    if re.fullmatch(r"[0-9]{1,20}", value):
        identifier = value
    else:
        match = POST_PATH.fullmatch(urlsplit(valid_url(value)).path)
        identifier = match[3] if match else None
    if identifier is not None and (not 0 < int(identifier) < 2**64 or _id_time(identifier) is None):
        raise ValueError("Invalid video ID or timestamp.")
    return identifier


def selected_zone(value):
    if value.lower() == "local":
        return None
    if value.upper() == "UTC":
        return timezone.utc
    match = re.fullmatch(r"([+-])([0-9]{2}):([0-9]{2})", value)
    if match:
        sign, hours, minutes = match.groups()
        if int(hours) > 23 or int(minutes) > 59:
            raise ValueError("Invalid UTC offset; use a value such as +06:00.")
        delta = timedelta(hours=int(hours), minutes=int(minutes))
        return timezone(delta if sign == "+" else -delta)
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Unknown time zone. Use local, UTC, +06:00 or an IANA name. "
                         "Install requirements.txt for IANA support on Windows.") from None


def page_item(html, identifier):
    parser = web.DataScripts()
    parser.feed(html)
    parser.close()
    for item in (
        web._object_at(parser.data, web.UNIVERSAL, "__DEFAULT_SCOPE__", "webapp.video-detail", "itemInfo", "itemStruct"),
        web._object_at(parser.data, web.SIGI, "ItemModule", identifier),
    ):
        if str(item.get("id")) == identifier and item.get("privateItem") is not True:
            return item
    return {}


class TikTokRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        valid_url(urljoin(request.full_url, new_url))
        return super().redirect_request(request, response, code, message, headers, new_url)


def request_page(value):
    request = Request(valid_url(value), headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0"})
    with build_opener(TikTokRedirect()).open(request, timeout=web.PAGE_TIMEOUT) as response:
        resolved = valid_url(response.geturl())
        content = response.read(web.MAX_PAGE_BYTES + 1)
    if len(content) > web.MAX_PAGE_BYTES:
        raise ValueError("TikTok page exceeds 16 MiB.")
    return resolved, content.decode("utf-8-sig", errors="replace")


def checked_target(original_id, url):
    identifier = post_id(url)
    if original_id and identifier and original_id != identifier:
        raise ValueError("TikTok redirected to another video.")
    return identifier or original_id


def browser_page(value, identifier):
    with browser.open_browser() as driver:
        browser.navigate(driver, value)

        def ready(current):
            url = valid_url(current.current_url)
            resolved_id = checked_target(identifier, url)
            if resolved_id:
                item = page_item(current.page_source, resolved_id)
                if item:
                    return url, resolved_id, item
            return None

        result = browser.wait_for(driver, ready, 8)
        if result:
            return result
        url = valid_url(driver.current_url)
        return url, checked_target(identifier, url), {}


def read_post(value, offline=False):
    value = value.strip()
    identifier = post_id(value)
    if value.isdigit():
        return identifier, None, {}, None
    original_url = valid_url(value)
    if offline:
        if not identifier:
            raise ValueError("Offline mode needs a full /video/ or /photo/ link, or a video ID.")
        return identifier, original_url, {}, None
    resolved_url, item, warning = original_url, {}, None
    rate_limited = False
    try:
        resolved_url, html = request_page(original_url)
        identifier = checked_target(identifier, resolved_url)
        item = page_item(html, identifier) if identifier else {}
    except (ValueError, OSError, HTTPException) as error:
        rate_limited = isinstance(error, HTTPError) and error.code == 429
        warning = "TikTok rate-limited the request (HTTP 429)." if rate_limited else str(error)
        # A full link must never silently change to another video.
        if isinstance(error, ValueError) and str(error) == "TikTok redirected to another video.":
            raise
    if not item and not rate_limited:
        try:
            browser_url, browser_id, item = browser_page(original_url, identifier)
            if browser_id:
                identifier, resolved_url = browser_id, browser_url
            warning = None
        except (ValueError, OSError, HTTPException) as error:
            warning = str(error)
    if identifier is None:
        raise ValueError("Could not resolve the share link. Paste the full /video/ URL.")
    if not item:
        warning = warning or "TikTok did not expose this video's metadata."
    # Strip tracking query parameters from the reported URL.
    url = urlsplit(resolved_url)
    return identifier, urlunsplit((url.scheme, url.netloc, url.path, "", "")), item, warning


def extract_video(value, zone="local", offline=False, info=False):
    tz = selected_zone(zone)
    if info and value.strip().isdigit():
        raise ValueError("Video info needs a TikTok video URL or short share link.")
    identifier, url, item, warning = read_post(value, offline=offline)
    published = _unix_time(item.get("createTime"))
    id_timestamp = _id_time(identifier)
    seconds = published if published is not None else id_timestamp
    date = datetime.fromtimestamp(seconds, timezone.utc)
    result = {
        "id": identifier, "url": url,
        "timestamp_source": "createTime" if published is not None else "video_id",
        "publication_time_available": published is not None,
        "unix_timestamp": seconds, "time_utc": _iso_time(seconds),
        "time_display": date.astimezone(tz).isoformat(timespec="seconds"), "timezone": zone,
        "id_created_at_utc": _iso_time(id_timestamp), "notice": NOTICE, "warning": warning,
    }
    if info:
        author, video = web._object_at(item, "author"), web._object_at(item, "video")
        description = item.get("desc") if isinstance(item.get("desc"), str) else None
        tags = []
        extras = item.get("textExtra")
        for extra in extras if isinstance(extras, list) else []:
            tag = extra.get("hashtagName") if isinstance(extra, dict) else None
            if isinstance(tag, str) and tag and tag not in tags:
                tags.append(tag)
        result.update({
            "metadata_available": bool(item),
            "author": {"username": author.get("uniqueId"), "display_name": author.get("nickname")},
            "description": description,
            "hashtags": tags or list(dict.fromkeys(re.findall(r"(?<!\w)#(\w+)", description or ""))),
            "duration_seconds": _count(video.get("duration")),
            "width": _count(video.get("width")), "height": _count(video.get("height")),
            "statistics": _stats(item, VIDEO_COUNTS),
        })
    return result


def batch_time(lines, zone="local", offline=False):
    selected_zone(zone)
    results = []
    for number, line in enumerate(lines, 1):
        value = line.strip().lstrip("\ufeff")
        if not value or value.startswith("#"):
            continue
        try:
            result = {"line": number, "input": value, **extract_video(value, zone=zone, offline=offline)}
        except (ValueError, OSError, HTTPException) as error:
            result = {"line": number, "input": value, "error": str(error)}
        results.append(result)
    if not results:
        raise ValueError("The list is empty. Add one TikTok URL or ID per line.")
    failed = sum("error" in row for row in results)
    return {"total": len(results), "succeeded": len(results) - failed, "failed": failed, "results": results}


def write_batch(report, filename):
    path = Path(filename)
    if path.suffix.lower() == ".json":
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif path.suffix.lower() == ".csv":
        fields = ("line", "input", "id", "timestamp_source", "publication_time_available", "time_utc",
                  "time_display", "timezone", "id_created_at_utc", "warning", "error")
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for row in report["results"]:
                writer.writerow({key: "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@"))
                                 else value for key, value in row.items()})
    else:
        raise ValueError("Output filename must end in .json or .csv.")
