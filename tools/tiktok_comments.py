"""Read public TikTok comments and search by author username."""

import argparse
from collections import Counter
from contextlib import suppress
import json
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlsplit

from . import tiktok_browser as browser
from .tiktok_profile import _print_tree
from .trisulfide import BASE_URL


POST_PATH = re.compile(r"/@[a-z0-9_.]{1,24}/(?:video|photo)/([0-9]{1,20})/?", re.IGNORECASE)
AUTHOR_PATH = re.compile(r"/@([a-z0-9_.]{1,24})/?", re.IGNORECASE)
COMMENT_ROW = '[data-e2e="comment-level-1"]'
EMPTY_TEXT = ("no comments yet", "comments are turned off", "пока нет комментариев", "комментарии отключены")
LETTERS = "abcdefghijklmnopqrstuvwxyzабвгдеёжзийклмнопрстуфхцчшщъыьэюя"
LOWER_TEXT = f"translate(normalize-space(.), '{LETTERS.upper()}.!', '{LETTERS}')"
EMPTY_MARKER = "//*[" + " or ".join(f"{LOWER_TEXT}='{phrase}'" for phrase in EMPTY_TEXT) + "]"
MESSAGES = {
    "empty": "TikTok showed an empty comment list or indicated that comments are disabled.",
    "unavailable": "TikTok did not show public comments in the anonymous session.",
    "rate_limited": "TikTok rate-limited the request (HTTP 429).",
    "skipped": "Skipped after TikTok rate-limited an earlier request.",
}


def comments_url(value):
    try:
        url = urlsplit(value.strip())
        if (url.scheme == "https" and url.netloc.lower() in {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}
                and POST_PATH.fullmatch(url.path)):
            return BASE_URL + url.path.rstrip("/")
    except ValueError:
        pass
    raise ValueError("Enter the full URL of a TikTok video or photo post.")


def _comment_username(href):
    try:
        url = urlsplit(urljoin(BASE_URL, href or ""))
    except ValueError:
        return None
    match = AUTHOR_PATH.fullmatch(url.path)
    return match[1] if url.scheme == "https" and url.netloc == "www.tiktok.com" and match else None


def _comment_text(node):
    if node is None:
        return None
    lines = (" ".join(line.split()) for line in node.get_text().splitlines())
    return "\n".join(line for line in lines if line) or None


def _comments_from_markup(markup):
    try:
        from bs4 import BeautifulSoup
    except ImportError as exc:
        raise ValueError("Install the dependencies with python -m pip install -r requirements.txt.") from exc

    page = BeautifulSoup(markup, "html.parser")
    for line_break in page.find_all("br"):
        line_break.replace_with("\n")
    for element in page.select('template, [hidden], [aria-hidden="true"], [style]'):
        if element.parent is not None and (
            element.name == "template" or element.has_attr("hidden") or element.get("aria-hidden") == "true"
            or re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", element.get("style", ""), re.I)
        ):
            element.decompose()

    comments = []
    for element in page.select(COMMENT_ROW):
        text = _comment_text(element)
        if not text:
            continue
        card = element.parent
        author = card.select_one('[data-e2e="comment-username-1"]')
        anchor = None
        if author is not None and author.name == "a" and author.has_attr("href"):
            anchor = author
        elif author is not None:
            anchor = author.select_one("a[href]") or author.find_parent("a", href=True)
        if anchor is None:
            anchor = card.select_one('[class*="DivCommentHeaderWrapper"] a[href^="/@"]')
        comments.append({
            "username": _comment_username(anchor.get("href") if anchor else None),
            "display_name": _comment_text(author),
            "text": text,
            "date_display": _comment_text(card.select_one('time, [class*="DivCommentSubContentWrapper"] > span')),
            "likes_display": _comment_text(card.select_one('[class*="DivLikeContainer"]')),
        })
    return comments


def _visible_elements(driver, by, selector):
    from selenium.common.exceptions import StaleElementReferenceException

    visible = []
    for element in driver.find_elements(by, selector):
        with suppress(StaleElementReferenceException):
            if element.is_displayed():
                visible.append(element)
    return visible


def _browser_comments(url, limit):
    path = urlsplit(url).path
    post_id = POST_PATH.fullmatch(path)[1]
    limited = browser.RateLimit(path, "/api/comment/")
    with browser.open_browser() as driver:
        from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.actions.wheel_input import ScrollOrigin
        from selenium.webdriver.common.by import By

        def on_target(current):
            address = urlsplit(current.current_url)
            match = POST_PATH.fullmatch(address.path)
            return address.scheme == "https" and address.netloc == "www.tiktok.com" and bool(match and match[1] == post_id)

        def visible_rows():
            return _visible_elements(driver, By.CSS_SELECTOR, COMMENT_ROW)

        def empty():
            return bool(_visible_elements(driver, By.XPATH, EMPTY_MARKER))

        def comment_button():
            buttons = _visible_elements(driver, By.CSS_SELECTOR, '[data-e2e="comment-icon"]')
            return buttons[0] if buttons else None

        def done(current):
            return limited(current) or not on_target(current)

        panel_opened = False

        def comments_ready(current):
            nonlocal panel_opened
            if done(current) or visible_rows() or empty():
                return True
            if not panel_opened:
                button = comment_button()
                if button is not None:
                    with suppress(WebDriverException):
                        actions = button.find_elements(By.XPATH, "./ancestor-or-self::*[self::button or @role='button'][1]")
                        (actions[0] if actions else button).click()
                        panel_opened = True
            return False

        browser.navigate(driver, url)
        browser.wait_for(driver, comments_ready, 32)

        comments_by_key = {}
        for step in range(9):
            if done(driver):
                break
            rows = visible_rows()
            if not rows:
                break
            cards = []
            for row in rows:
                with suppress(StaleElementReferenceException):
                    cards.append(row.find_element(By.XPATH, "..").get_property("outerHTML"))
            comments = _comments_from_markup("".join(cards))
            occurrences = Counter()
            for comment in comments:
                key = tuple(comment[field] for field in ("username", "display_name", "text", "date_display"))
                occurrences[key] += 1
                comments_by_key[(key, occurrences[key])] = comment
            if len(comments_by_key) >= limit or step == 8:
                break
            try:
                last = rows[-1]
                last_text = last.text
                ActionChains(driver).scroll_from_origin(ScrollOrigin.from_element(last), 0, 750).perform()
            except WebDriverException:
                break
            def list_changed(current):
                if done(current):
                    return True
                refreshed = visible_rows()
                return refreshed != rows or refreshed[-1].text != last_text

            if not browser.wait_for(driver, list_changed, 3.5):
                break

        comments = list(comments_by_key.values())[:limit]
        if limited(driver):
            return comments, "rate_limited"
        if not on_target(driver):
            return [], "unavailable"
        return comments, "ok" if comments else "empty" if empty() else "unavailable"


def read_comments(url, limit, html=None):
    if limit < 1:
        raise ValueError("The limit must be a positive number.")
    if url is None and html is None:
        raise ValueError("Enter a TikTok post URL or pass a saved page with --html.")
    url = comments_url(url) if url is not None else None
    if html is not None:
        try:
            markup = html.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            raise ValueError("Could not read the saved HTML page.") from exc
        comments = _comments_from_markup(markup)[:limit]
        status = "ok" if comments else "unavailable"
    else:
        comments, status = _browser_comments(url, limit)
    return {"url": url, "source": "saved_html" if html is not None else "browser",
            "status": status, "collected": len(comments), "comments": comments}


def _comment_rows(comments):
    rows = []
    for comment in comments:
        author = f"@{comment['username']}" if comment["username"] else "Comment"
        fields = [("Display name", comment["display_name"]), ("Text", comment["text"]),
                  ("Date", comment["date_display"]), ("Likes", comment["likes_display"])]
        rows.append((author, [(label, value) for label, value in fields if value is not None]))
    return rows


def _status_message(report):
    if report["status"] == "unavailable" and report["source"] == "saved_html":
        return "No loaded comments were found in the saved page."
    return report.get("error") or MESSAGES.get(report["status"])


def print_comments(report):
    print(f"Comments · {report['collected']}")
    _print_tree(_comment_rows(report["comments"]))
    message = _status_message(report)
    if message:
        print(message)


def _search_sources(urls, html_files):
    urls = list(dict.fromkeys(comments_url(url) for url in urls))
    html_files = list(dict.fromkeys(path.resolve() for path in html_files))
    if len(urls) == len(html_files) == 1:
        return [(urls[0], html_files[0])]
    return [(url, None) for url in urls] + [(None, path) for path in html_files]


def search_comments(sources, limit, author):
    reports = []
    rate_limited = False
    for url, html in sources:
        base = {"url": url, "source": "saved_html" if html is not None else "browser",
                "comments": [], "collected": 0}
        if rate_limited and html is None:
            report = {**base, "status": "skipped"}
        else:
            try:
                report = read_comments(url, limit, html)
            except ValueError as exc:
                report = {**base, "status": "error", "error": str(exc)}
        rate_limited |= report["status"] == "rate_limited"
        if html is not None:
            report["file"] = str(html)
        report["scanned"] = report["collected"]
        if author is not None:
            report["comments"] = [comment for comment in report["comments"]
                                  if (comment.get("username") or "").casefold() == author]
            report["collected"] = len(report["comments"])
        reports.append(report)

    readable = sum(report["status"] in {"ok", "empty"} for report in reports)
    scanned = sum(report["scanned"] for report in reports)
    status = "ok" if readable == len(reports) else "partial" if readable or scanned else "unavailable"
    return {"author": author, "status": status, "scanned": scanned,
            "collected": sum(report["collected"] for report in reports), "sources": reports}


def print_search(report):
    author = report["author"]
    title = f"Comments by @{author}" if author else "Comments"
    print(f"{title} · {report['collected']} matches out of {report['scanned']} comments scanned")
    rows = []
    for source in report["sources"]:
        fields = [("Scanned", source["scanned"]), ("Matched", source["collected"])]
        message = _status_message(source)
        if message:
            fields.append(("Status", message))
        fields.extend(_comment_rows(source["comments"]))
        rows.append((source["url"] or Path(source["file"]).name, fields))
    _print_tree(rows)


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(prog="riviera.py comments", description=__doc__)
    parser.add_argument("urls", nargs="*", metavar="URL", help="TikTok post URLs")
    parser.add_argument("--html", type=Path, action="append", default=[], help="saved page with comments open (repeatable)")
    parser.add_argument("--author", metavar="USERNAME", help="filter by exact author username")
    parser.add_argument("--limit", type=int, default=20, help="maximum comments to read per page (default: 20)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_intermixed_args(argv)

    try:
        author = args.author.strip().removeprefix("@").casefold() if args.author is not None else None
        if author is not None and (not re.fullmatch(r"[a-z0-9_.]{1,24}", author) or author.endswith(".")):
            raise ValueError("Enter a TikTok author username, such as @example.")
        sources = _search_sources(args.urls, args.html)
        if not sources:
            raise ValueError("Enter TikTok post URLs or pass saved pages with --html.")
        if args.limit < 1:
            raise ValueError("The limit must be a positive number.")
        search = author is not None or len(sources) > 1
        if search:
            report = search_comments(sources, args.limit, author)
        else:
            url, html = sources[0]
            report = read_comments(url, args.limit, html)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Collection canceled.", file=sys.stderr)
        return 130
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif search:
        print_search(report)
    else:
        print_comments(report)
    if search:
        return 2 if report["status"] == "unavailable" else 0
    return 2 if not report["comments"] and report["status"] in {"unavailable", "rate_limited"} else 0
