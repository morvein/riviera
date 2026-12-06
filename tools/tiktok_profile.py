"""Show a public TikTok profile and its earliest and latest posts."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime, timezone
from functools import partial
from http.client import HTTPException
import json
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit

if __package__:
    from . import tiktok_browser as browser
    from . import trisulfide as web
else:
    import tiktok_browser as browser
    import trisulfide as web


PROFILE_COUNTS = {
    "followers": "followerCount",
    "following": "followingCount",
    "friends": "friendCount",
    "likes": "heartCount",
    "posts": "videoCount",
}
VIDEO_COUNTS = {
    "views": "playCount",
    "likes": "diggCount",
    "comments": "commentCount",
    "shares": "shareCount",
    "saves": "collectCount",
}
VIDEO_ID = re.compile(r"[0-9]{1,20}")
EARLIEST_TIKTOK_TIME = 1388534400  # 2014-01-01 UTC
EMBED_PROFILE_FIELDS = (
    "id", "display_name", "verified", "bio", "private", "language", "avatar_url",
    "followers", "following", "likes", "posts",
)


def _count(value):
    if isinstance(value, str) and VIDEO_ID.fullmatch(value):
        value = int(value)
    return value if type(value) is int and value >= 0 else None


def _unix_time(value):
    seconds = _count(value)
    if seconds is not None and EARLIEST_TIKTOK_TIME <= seconds <= datetime.now(timezone.utc).timestamp() + 86400:
        return seconds
    return None


def _iso_time(seconds):
    if seconds is None:
        return None
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _id_time(video_id):
    # Bellingcat reads the high bits of a TikTok post ID as Unix seconds.
    return _unix_time(int(video_id) >> 32)


def _stats(data, fields, base="stats"):
    exact = web._object_at(data, base + "V2")
    rounded = web._object_at(data, base)
    result = {}
    for label, key in fields.items():
        value = _count(exact.get(key))
        result[label] = value if value is not None else _count(rounded.get(key))
    return result


def _country_code(value):
    if isinstance(value, str):
        code = value.strip()
        if re.fullmatch(r"[A-Za-z]{2}", code) and code.upper() not in {"XX", "ZZ"}:
            return code.upper()
    return None


def _profile(info, date_source, *, from_profile_page=False):
    user = web._object_at(info, "user")
    created = _iso_time(_unix_time(user.get("createTime")))
    language = user.get("language")
    region = _country_code(user.get("region")) if from_profile_page else None
    return {
        "id": str(user["id"]) if user.get("id") else None,
        "username": user.get("uniqueId"),
        "display_name": user.get("nickname"),
        "username_changed_at": _iso_time(_unix_time(user.get("uniqueIdModifyTime"))),
        "display_name_changed_at": _iso_time(_unix_time(user.get("nickNameModifyTime"))),
        "avatar_url": user.get("avatarLarger") or user.get("avatarMedium") or user.get("avatarThumb"),
        "bio": user.get("signature"),
        "language": (language.strip() or None) if isinstance(language, str) else None,
        "region": region,
        "region_source": "user.region" if region is not None else None,
        "created_at": created,
        "created_source": date_source if created else None,
        "private": user.get("privateAccount"),
        "verified": user.get("verified"),
        **_stats(info, PROFILE_COUNTS),
    }


def _merge_missing(primary, fallback):
    return {key: value if value is not None else fallback.get(key) for key, value in primary.items()}


class ProfilePage(web.DataScripts):
    def __init__(self, username):
        super().__init__()
        self.post_ids = set()
        self.post_path = re.compile(rf"/@{re.escape(username)}/(?:video|photo)/([0-9]{{1,20}})/?", re.I)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag != "a":
            return
        try:
            url = urlsplit(dict(attrs).get("href") or "")
            if url.netloc and url.hostname not in ("tiktok.com", "www.tiktok.com"):
                return
        except ValueError:
            return
        match = self.post_path.fullmatch(url.path)
        if match:
            self.post_ids.add(match[1])


def _belongs_to(post, username):
    author = post.get("author")
    if isinstance(author, dict):
        return web._matches_username(author, username)
    return isinstance(author, str) and author.lower() == username


def _collect_items(page, embed, username):
    items = {post_id: {} for post_id in page.post_ids}
    embedded = embed.get("videoList")
    if isinstance(embedded, list):
        for post in embedded:
            post = web._object_at(post)
            post_id = str(post.get("id", ""))
            owner = post.get("authorUniqueId")
            if VIDEO_ID.fullmatch(post_id) and post.get("privateItem") is not True:
                if not owner or str(owner).lower() == username:
                    items[post_id] = post

    legacy = web._object_at(page.data, web.SIGI, "ItemModule")
    for post_id, post in legacy.items():
        post = web._object_at(post)
        if VIDEO_ID.fullmatch(post_id) and post.get("privateItem") is not True and _belongs_to(post, username):
            items[post_id] = {**items.get(post_id, {}), **post}
    return items


def _read_detail(username, post_id):
    try:
        scripts = web._read_page(f"/@{username}/video/{post_id}")
    except (OSError, HTTPException) as exc:
        return {}, exc.code if isinstance(exc, HTTPError) else None

    post = web._object_at(scripts, web.UNIVERSAL, "__DEFAULT_SCOPE__", "webapp.video-detail", "itemInfo", "itemStruct")
    if not post:
        post = web._object_at(scripts, web.SIGI, "ItemModule", post_id)
    if str(post.get("id")) != post_id or not _belongs_to(post, username) or post.get("privateItem") is True:
        return {}, None
    return post, None


def _post_record(username, post_id, preview, detail):
    post = {**preview, **detail}
    timestamp = _unix_time(post.get("createTime"))
    source = "createTime" if timestamp is not None else "video_id"
    if timestamp is None:
        timestamp = _id_time(post_id)
    kind = "photo" if post.get("imagePost") else "video" if post.get("video") else None
    counts = _stats(post, VIDEO_COUNTS)
    if counts["views"] is None:
        counts["views"] = _count(preview.get("playCount"))
    return {
        "id": post_id,
        "url": f"{web.BASE_URL}/@{username}/{kind or 'video'}/{post_id}",
        "type": kind,
        "published_at": _iso_time(timestamp),
        "timestamp_source": source if timestamp is not None else None,
        "country": _country_code(post.get("locationCreated")),
        "caption": post.get("desc"),
        "duration_seconds": _count(web._object_at(post, "video").get("duration")) if kind == "video" else None,
        **counts,
    }


def _loaded_profile(driver, username):
    page = ProfilePage(username)
    page.feed(driver.page_source)
    page.close()
    return page


def _browser_profile(username, find_boundaries=False):
    path = f"/@{username}"
    limited = browser.RateLimit(path, "/api/post/item_list/")
    with browser.open_browser() as driver:
        from selenium.common.exceptions import ElementNotInteractableException, StaleElementReferenceException
        from selenium.webdriver.common.by import By

        browser.navigate(driver, web.BASE_URL + path)

        def profile_ready(current):
            if limited(current):
                return ({}, set())
            page = _loaded_profile(current, username)
            info = web._profile_data(page.data, username)
            return (info, page.post_ids) if info else None

        info, latest = browser.wait_for(driver, profile_ready, 6) or ({}, set())
        if not info or not find_boundaries or info["user"].get("privateAccount") is True:
            return info, limited(driver)
        if _stats(info, PROFILE_COUNTS)["posts"] == 0 or limited(driver):
            return info, limited.detected

        def post_ids(current):
            if limited(current):
                return None
            return _loaded_profile(current, username).post_ids

        latest = latest or browser.wait_for(driver, lambda current: post_ids(current) or limited.detected, 10)
        if not latest or limited.detected:
            return info, limited.detected
        result = {**info, "latestPostIds": sorted(latest, key=int)}
        oldest_buttons = driver.find_elements(By.XPATH, "//*[self::button or @role='button']"
                                              "[normalize-space(.)='Oldest' or normalize-space(.)='Старое']")
        with suppress(ElementNotInteractableException, StaleElementReferenceException):
            oldest_button = next((button for button in oldest_buttons if button.is_displayed()), None)
            if oldest_button is not None:
                oldest_button.click()

                def oldest_ready(current):
                    ids = post_ids(current)
                    return ids if ids and ids - latest else limited.detected

                oldest = browser.wait_for(driver, oldest_ready, 8)
                if oldest and not limited.detected:
                    result["oldestPostIds"] = sorted(oldest, key=int)
        return result, limited(driver)


def _profile_username(value):
    value = value.strip().rstrip("/\\")
    if value.lower().startswith(("http://", "https://")):
        url = urlsplit(value)
        if url.netloc.lower() in {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}:
            value = url.path.rstrip("/").removeprefix("/") if url.path.startswith("/@") else value
    username = value.removeprefix("@").lower()
    if not re.fullmatch(r"[a-z0-9_.]{1,24}", username) or username.endswith("."):
        raise ValueError("Enter a TikTok username or profile URL, such as @chipotle.")
    return username


def analyze_profile(username, limit=None):
    username = _profile_username(username)
    if limit is not None and limit < 1:
        raise ValueError("The limit must be a positive number.")

    path = f"/@{username}"
    page = ProfilePage(username)
    try:
        page.feed(web._read_html(path))
        page.close()
    except (OSError, HTTPException) as exc:
        if isinstance(exc, HTTPError) and exc.code == 429:
            raise ValueError("TikTok rate-limited the request (HTTP 429).") from exc
    info = web._profile_data(page.data, username)
    profile = _profile(info, "user.createTime", from_profile_page=True)

    items = {} if profile["private"] is True else _collect_items(page, {}, username)
    embed_profile = {}
    rate_limited = False
    needs_embed = profile["posts"] != len(items) or any(profile[key] is None for key in EMBED_PROFILE_FIELDS)
    if profile["private"] is not True and needs_embed:
        embed_path = f"/embed{path}"
        try:
            embed = web._object_at(web._read_page(embed_path), web.FRONTITY, "source", "data", embed_path)
            embed_info = web._embed_profile(embed, username)
            if embed_info:
                embed_profile = _profile(embed_info, "userInfo.createTime")
                items = _collect_items(page, embed, username)
        except (OSError, HTTPException) as exc:
            rate_limited = isinstance(exc, HTTPError) and exc.code == 429

    private = profile["private"] is True or embed_profile.get("private") is True
    if private:
        items = {}
    reported_count = profile["posts"] if profile["posts"] is not None else embed_profile.get("posts")
    need_boundaries = not private and limit != 1 and reported_count != len(items)
    need_profile = not info or (profile["language"] is None and embed_profile.get("language") is None)
    oldest_ids = []
    browser_error = None
    if not rate_limited and (need_boundaries or need_profile):
        try:
            browser_info, rate_limited = _browser_profile(username, need_boundaries)
        except browser.BrowserUnavailable as exc:
            browser_info = {}
            browser_error = str(exc)
        browser_profile = _profile(browser_info, "user.createTime", from_profile_page=True)
        known_id = profile["id"] or embed_profile.get("id")
        if known_id is None or browser_profile["id"] == known_id:
            profile = _merge_missing(profile, browser_profile)
            if profile["private"] is not True and not private:
                for post_id in browser_info.get("latestPostIds", []):
                    if isinstance(post_id, str) and VIDEO_ID.fullmatch(post_id):
                        items.setdefault(post_id, {})
                oldest_ids = [post_id for post_id in browser_info.get("oldestPostIds", [])
                              if isinstance(post_id, str) and VIDEO_ID.fullmatch(post_id)]
    if profile["private"] is True:
        items = {}

    def preview_order(post_id):
        timestamp = _unix_time(items[post_id].get("createTime")) or _id_time(post_id)
        return (timestamp or 0, int(post_id))

    sample = sorted(items, key=preview_order, reverse=True)[:limit]
    dated_sample = [post_id for post_id in sample if preview_order(post_id)[0]]
    ordered = dated_sample or sample
    oldest = min(oldest_ids, key=int, default=None)
    if oldest is not None and ordered and int(oldest) > min(map(int, ordered)):
        oldest = None
    if oldest is not None:
        items.setdefault(oldest, {})
    if ordered:
        selected = list(dict.fromkeys((ordered[0], oldest or ordered[-1])))
    else:
        selected = [oldest] if oldest is not None else []
    details = {}
    if selected and not rate_limited:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for post_id, (detail, status) in zip(selected, pool.map(partial(_read_detail, username), selected)):
                if detail:
                    details[post_id] = detail
                rate_limited |= status == 429

    # Public post pages can carry the verified author's own metadata and exact counters.
    for detail in details.values():
        author = web._object_at(detail, "author")
        known_id = profile["id"] or embed_profile.get("id")
        if not author or (known_id and str(author.get("id")) != known_id):
            continue
        profile = _merge_missing(profile, _profile({
            "user": author, "stats": detail.get("authorStats"), "statsV2": detail.get("authorStatsV2"),
        }, "author.createTime"))
    profile = _merge_missing(profile, embed_profile)
    if profile["username"] is None:
        if rate_limited:
            raise ValueError("TikTok rate-limited the request (HTTP 429).")
        raise ValueError(browser_error or "Public profile data is unavailable.")
    posts = [_post_record(username, post_id, items[post_id], details.get(post_id, {})) for post_id in selected]
    posts.sort(key=lambda post: (post["published_at"] or "", int(post["id"])), reverse=True)
    complete = (profile["private"] is not True and profile["posts"] == len(sample)
                and len(dated_sample) == len(sample) and not rate_limited)
    from_oldest_sort = bool(posts and oldest == posts[-1]["id"])
    first_source = "profile.oldest" if from_oldest_sort else "all_listed" if complete else "sample"
    warnings = []
    if browser_error:
        warnings.append(browser_error)
    if profile["private"] is True:
        warnings.append("This account is private. Public posts are unavailable.")
    elif first_source == "sample":
        warnings.append("The earliest post shown is from the available sample. Older posts may not have loaded.")
    if rate_limited:
        warnings.append("TikTok rate-limited the request (HTTP 429). Collection stopped.")
    if len(details) < len(selected):
        warnings.append("Some post pages were unavailable. Dates derived from post IDs are marked as estimates.")

    def seen(post):
        return {key: post[key] for key in ("id", "published_at", "timestamp_source")} if post else None

    return {
        "profile": profile,
        "timeline": {
            "last_seen": seen(posts[0] if posts else None),
            "first_seen": seen(posts[-1] if posts else None),
            "first_seen_source": first_source if posts else None,
            "collected": len(set(sample) | set(selected)),
            "with_details": len(details),
            "matches_profile_post_count": complete,
            "posts": posts,
        },
        "warnings": warnings,
    }


def _display(value):
    if value is None or value == "":
        return "—"
    if type(value) is int:
        return f"{value:,}".replace(",", " ")
    return "".join(char if char.isprintable() else " " for char in str(value))


def _local_datetime(value):
    if value is None:
        return None
    date = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
    return date.isoformat(sep=" ", timespec="seconds")


def _display_date(record):
    if not record or not record["published_at"]:
        return "—"
    date = _local_datetime(record["published_at"])
    return f"~{date} (from post ID)" if record["timestamp_source"] == "video_id" else date


def _print_tree(rows, prefix=""):
    for index, (label, value) in enumerate(rows):
        last = index == len(rows) - 1
        branch = "└─ " if last else "├─ "
        if isinstance(value, list):
            print(f"{prefix}{branch}{label}")
            _print_tree(value, prefix + ("   " if last else "│  "))
        else:
            print(f"{prefix}{branch}{label}: {_display(value)}")


def print_report(report):
    profile = report["profile"]
    print(f"Profile @{_display(profile['username'])}")
    _print_tree([
        ("Display name", profile["display_name"]),
        ("Display name last changed", _local_datetime(profile.get("display_name_changed_at"))),
        ("Username last changed", _local_datetime(profile.get("username_changed_at"))),
        ("Account language", profile["language"]),
        ("Profile region", profile["region"]),
        ("Avatar", profile["avatar_url"]),
        ("Bio", profile["bio"]),
        ("Account created", _local_datetime(profile["created_at"])),
        ("Followers", profile["followers"]),
        ("Following", profile["following"]),
        ("Friends", profile["friends"]),
        ("Posts", profile["posts"]),
        ("Likes", profile["likes"]),
    ])

    timeline = report["timeline"]
    posts = {post["id"]: post for post in timeline["posts"]}
    first = timeline["first_seen"]
    last = timeline["last_seen"]
    first_label = "Earliest in sample" if timeline["first_seen_source"] == "sample" else "Earliest"
    edges = [(first_label, first), ("Latest", last)]
    if first and last and first["id"] == last["id"]:
        label = "Earliest and latest in sample" if timeline["first_seen_source"] == "sample" else "Earliest and latest"
        edges = [(label, first)]

    rows = []
    for label, edge in edges:
        if edge is None:
            rows.append((label, None))
            continue
        post = posts[edge["id"]]
        details = [("Date", _display_date(post)), ("URL", post["url"]), ("Post country", post["country"])]
        if post["caption"]:
            details.append(("Caption", _display(post["caption"])[:120]))
        for metric_label, key in (("Views", "views"), ("Likes", "likes"), ("Comments", "comments"),
                                  ("Shares", "shares"), ("Saves", "saves"), ("Duration (seconds)", "duration_seconds")):
            if post[key] is not None:
                details.append((metric_label, post[key]))
        rows.append((label, details))
    print("\nTimeline")
    _print_tree(rows)
    if report["warnings"]:
        print("\nNotes")
        _print_tree([(warning, []) for warning in report["warnings"]])


def main(argv=None):
    # The Windows console and redirected reports both need to handle TikTok's Unicode text.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="Run riviera.py comments --help to read or search comments.",
    )
    parser.add_argument("username", nargs="?", help="TikTok username or profile URL")
    parser.add_argument("--limit", type=int, help="maximum number of posts to consider in the sample")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    try:
        username = args.username
        if username is None:
            print("TikTok username or profile URL: ", end="", file=sys.stderr, flush=True)
            username = input()
        report = analyze_profile(username, args.limit)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("Collection canceled.", file=sys.stderr)
        return 130
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
