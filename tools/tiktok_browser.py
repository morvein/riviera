"""Temporary anonymous Chrome or Edge sessions for public TikTok pages."""

from contextlib import contextmanager, suppress
import json
import os
from urllib.parse import urlsplit


class BrowserUnavailable(ValueError):
    pass


@contextmanager
def open_browser():
    try:
        from selenium import webdriver
        from selenium.common.exceptions import WebDriverException
    except ImportError as exc:
        raise BrowserUnavailable("Install the dependencies with python -m pip install -r requirements.txt.") from exc

    os.environ.setdefault("SE_AVOID_STATS", "true")
    os.environ.setdefault("SE_AVOID_BROWSER_DOWNLOAD", "true")
    os.environ.setdefault("SE_TIMEOUT", "15")
    for start, make_options, log_capability in (
        (webdriver.Chrome, webdriver.ChromeOptions, "goog:loggingPrefs"),
        (webdriver.Edge, webdriver.EdgeOptions, "ms:loggingPrefs"),
    ):
        options = make_options()
        options.page_load_strategy = "eager"
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1360,900")
        options.set_capability(log_capability, {"performance": "ALL"})
        try:
            driver = start(options=options)
        except (OSError, WebDriverException):
            continue
        break
    else:
        raise BrowserUnavailable("Could not start Chrome or Edge. Check that the browser is installed and WebDriver is available.")

    try:
        driver.set_page_load_timeout(12)
        yield driver
    except WebDriverException as exc:
        raise BrowserUnavailable("Could not read the TikTok page in the browser.") from exc
    finally:
        with suppress(WebDriverException):
            driver.quit()


def navigate(driver, url):
    from selenium.common.exceptions import TimeoutException

    # Page content may still be readable after a navigation timeout.
    with suppress(TimeoutException):
        driver.get(url)


def wait_for(driver, predicate, seconds):
    from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
    from selenium.webdriver.support.ui import WebDriverWait

    try:
        return WebDriverWait(driver, seconds, ignored_exceptions=(StaleElementReferenceException,)).until(predicate)
    except TimeoutException:
        return None


class RateLimit:
    def __init__(self, path, api_prefix):
        self.path = path.rstrip("/")
        self.api_prefix = api_prefix
        self.detected = False

    def __call__(self, driver):
        from selenium.common.exceptions import WebDriverException

        if self.detected:
            return True
        try:
            logs = driver.get_log("performance")
        except WebDriverException:
            return False
        for entry in logs:
            message = json.loads(entry["message"])["message"]
            if message.get("method") != "Network.responseReceived":
                continue
            response = message.get("params", {}).get("response", {})
            if response.get("status") != 429 or not response.get("url"):
                continue
            url = urlsplit(response["url"])
            if url.scheme == "https" and url.netloc == "www.tiktok.com" and (
                url.path.rstrip("/") == self.path or url.path.startswith(self.api_prefix)
            ):
                self.detected = True
                break
        return self.detected
