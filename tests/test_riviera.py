import contextlib
import csv
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from rich.console import Console

import riviera
from tools import terminal_ui as ui
from tools import tiktok_video as video

ID = "6718335390845095173"
URL = "https://www.tiktok.com/@example/video/" + ID


def html(item):
    payload = {"__DEFAULT_SCOPE__": {"webapp.video-detail": {"itemInfo": {"itemStruct": item}}}}
    return '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">' + json.dumps(payload) + '</script>'


class VideoTests(unittest.TestCase):
    def setUp(self):
        fallback = patch.object(video, "browser_page", side_effect=ValueError("No browser in offline tests"))
        fallback.start()
        self.addCleanup(fallback.stop)

    def test_known_id_and_offset_without_network(self):
        with patch.object(video, "request_page") as request, patch.object(video, "browser_page") as browser:
            result = video.extract_video(URL, zone="+06:00", offline=True)
        request.assert_not_called()
        browser.assert_not_called()
        self.assertEqual(result["time_utc"], "2019-07-27T13:32:33Z")
        self.assertEqual(result["time_display"], "2019-07-27T19:32:33+06:00")
        self.assertFalse(result["publication_time_available"])

    def test_numeric_id_does_not_contact_tiktok(self):
        with patch.object(video, "request_page") as request:
            result = video.extract_video(ID, zone="UTC")
        request.assert_not_called()
        self.assertEqual(result["timestamp_source"], "video_id")

    def test_matching_metadata_and_zero_counts(self):
        item = {"id": ID, "createTime": 1564234360, "desc": "Пример #тест #test",
                "author": {"uniqueId": "example", "nickname": "Example"},
                "video": {"duration": 12, "width": 1080, "height": 1920},
                "stats": {"playCount": 123, "diggCount": 0, "commentCount": "4"}}
        with patch.object(video, "request_page", return_value=(URL, html(item))):
            result = video.extract_video(URL, zone="UTC", info=True)
        self.assertEqual(result["time_utc"], "2019-07-27T13:32:40Z")
        self.assertTrue(result["publication_time_available"])
        self.assertEqual(result["author"]["username"], "example")
        self.assertEqual(result["hashtags"], ["тест", "test"])
        self.assertEqual(result["statistics"]["likes"], 0)
        self.assertIsNone(result["statistics"]["saves"])
        self.assertEqual(result["duration_seconds"], 12)

    def test_legacy_script_and_unrelated_item(self):
        markup = '<script id="SIGI_STATE">' + json.dumps({"ItemModule": {ID: {"id": ID, "createTime": 1564234360}}}) + '</script>'
        self.assertEqual(video.page_item(markup, ID)["createTime"], 1564234360)
        self.assertEqual(video.page_item(html({"id": "6718335390845095174"}), ID), {})
        self.assertEqual(video.page_item(html({"id": ID, "privateItem": True}), ID), {})

    def test_short_link_resolves_to_matching_post(self):
        with patch.object(video, "request_page", return_value=(URL + "?tracking=1", html({"id": ID, "createTime": 1564234360}))):
            result = video.extract_video("https://vm.tiktok.com/abc/", zone="UTC")
        self.assertEqual(result["id"], ID)
        self.assertEqual(result["url"], URL)
        self.assertTrue(result["publication_time_available"])

    def test_short_link_is_rejected_in_offline_mode(self):
        with self.assertRaisesRegex(ValueError, "Offline mode"):
            video.extract_video("https://vm.tiktok.com/abc/", offline=True)

    def test_empty_page_can_use_existing_browser_fallback(self):
        item = {"id": ID, "createTime": 1564234360}
        with patch.object(video, "request_page", return_value=(URL, "")), \
                patch.object(video, "browser_page", return_value=(URL, ID, item)):
            result = video.extract_video(URL)
        self.assertTrue(result["publication_time_available"])

    def test_rate_limit_does_not_launch_fallback(self):
        error = HTTPError(URL, 429, "rate limited", {}, None)
        with patch.object(video, "request_page", side_effect=error), patch.object(video, "browser_page") as browser:
            result = video.extract_video(URL)
        browser.assert_not_called()
        self.assertFalse(result["publication_time_available"])
        self.assertIn("429", result["warning"])

    def test_unavailable_info_keeps_unknown_fields(self):
        with patch.object(video, "request_page", return_value=(URL, "")):
            result = video.extract_video(URL, info=True)
        self.assertFalse(result["metadata_available"])
        self.assertIsNone(result["description"])
        self.assertTrue(all(value is None for value in result["statistics"].values()))

    def test_redirect_cannot_replace_video(self):
        with patch.object(video, "request_page", return_value=(URL.replace(ID, "6718335390845095174"), "")), self.assertRaisesRegex(ValueError, "another video"):
            video.extract_video(URL)

    def test_invalid_targets_and_time_zones(self):
        for value in ("https://tiktok.com.evil.test/@example/video/" + ID,
                      "https://user@www.tiktok.com/@example/video/" + ID,
                      "http://www.tiktok.com/@example/video/" + ID, "18446744073709551616"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                video.extract_video(value, offline=True)
        for zone in ("+24:00", "+06:60", "Unknown/Zone"):
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                video.extract_video(ID, zone=zone)

    def test_info_requires_url(self):
        with self.assertRaisesRegex(ValueError, "needs a TikTok video URL"):
            video.extract_video(ID, info=True)


class BatchTests(unittest.TestCase):
    def test_mixed_list_keeps_order_and_line_numbers(self):
        report = video.batch_time(["\ufeff# header", "", ID, "invalid", URL, ID], zone="UTC", offline=True)
        self.assertEqual((report["total"], report["succeeded"], report["failed"]), (4, 3, 1))
        self.assertEqual([row["line"] for row in report["results"]], [3, 4, 5, 6])
        self.assertIn("error", report["results"][1])
        self.assertEqual(report["results"][2]["id"], ID)

    def test_empty_list_fails(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            video.batch_time(["", "# header"])

    def test_json_and_csv_round_trip_and_formula_text(self):
        report = video.batch_time([ID, "=SUM(1,2)", "не ссылка"], offline=True)
        with tempfile.TemporaryDirectory() as directory:
            json_file, csv_file = Path(directory) / "times.json", Path(directory) / "times.csv"
            video.write_batch(report, json_file)
            video.write_batch(report, csv_file)
            self.assertEqual(json.loads(json_file.read_text(encoding="utf-8")), report)
            with csv_file.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[1]["input"], "'=SUM(1,2)")
            self.assertEqual(rows[2]["input"], "не ссылка")


class EntryPointTests(unittest.TestCase):
    def test_old_profile_and_comments_dispatch(self):
        with patch("tools.tiktok_profile.main", return_value=0) as profile:
            self.assertEqual(riviera.main(["@example", "--limit", "1", "--json"]), 0)
        profile.assert_called_once_with(["@example", "--limit", "1", "--json"])
        with patch("tools.tiktok_comments.main", return_value=0) as comments:
            self.assertEqual(riviera.main(["comments", URL, "--author", "example"]), 0)
        comments.assert_called_once_with([URL, "--author", "example"])

    def test_original_profile_report_remains_json(self):
        report = {"profile": {"username": "example"}, "timeline": {}, "warnings": []}
        with patch("tools.tiktok_profile.analyze_profile", return_value=report), contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(riviera.main(["profile", "@example", "--json"]), 0)
        self.assertEqual(json.loads(stream.getvalue()), report)

    def test_existing_saved_html_comment_search_still_works(self):
        markup = '<div><a data-e2e="comment-username-1" href="/@alice">Alice</a><p data-e2e="comment-level-1">Привет</p><time>Yesterday</time></div>'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "comments.html"
            path.write_text(markup, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(riviera.main(["comments", "--html", str(path), "--author", "alice", "--json"]), 0)
            report = json.loads(stream.getvalue())
        self.assertEqual(report["collected"], 1)
        self.assertEqual(report["sources"][0]["comments"][0]["text"], "Привет")

    def test_time_json_has_no_menu_or_decoration(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(riviera.main(["time", ID, "--offline", "--json"]), 0)
        self.assertEqual(json.loads(stream.getvalue())["id"], ID)

    def test_batch_stdin_partial_failure_and_input_protection(self):
        with patch("sys.stdin", io.StringIO(ID + "\ninvalid\n")), contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(riviera.main(["batch-time", "-", "--offline", "--json"]), 1)
        self.assertEqual(json.loads(stream.getvalue())["failed"], 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "links.json"
            path.write_text(ID, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(riviera.main(["batch-time", str(path), "--output", str(path), "--json"]), 1)
            self.assertEqual(path.read_text(), ID)

    def test_menu_calls_existing_profile_analyzer(self):
        output, runner = Console(file=io.StringIO(), width=88), Mock(return_value=0)
        with patch.object(ui, "console", output), patch("builtins.input", side_effect=["1", "@example", "", "0"]):
            self.assertEqual(ui.menu(runner), 0)
        runner.assert_called_once_with(["profile", "@example", "--limit", "1"])

    def test_menu_offline_time_accepts_negative_offset(self):
        output, runner = Console(file=io.StringIO(), width=88), Mock(return_value=0)
        with patch.object(ui, "console", output), patch("builtins.input", side_effect=["4", ID, "-05:00", "y", "", "0"]):
            self.assertEqual(ui.menu(runner), 0)
        runner.assert_called_once_with(["time", ID, "--timezone=-05:00", "--offline"])

    def test_menu_cancel_does_not_run(self):
        output, runner = Console(file=io.StringIO(), width=88), Mock(return_value=0)
        with patch.object(ui, "console", output), patch("builtins.input", side_effect=["2", "/back", "0"]):
            self.assertEqual(ui.menu(runner), 0)
        runner.assert_not_called()


class StartupTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows console process regression")
    def test_base_python_waits_until_virtualenv_menu_exits(self):
        project = Path(riviera.__file__).resolve().parent
        if not (project / ".venv/Scripts/python.exe").is_file():
            self.skipTest("A project virtual environment is required")
        base_python = Path(sys.base_prefix) / "python.exe"
        with subprocess.Popen([str(base_python), "-B", "-X", "utf8", str(project / "riviera.py")],
                              cwd=str(project), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8") as process:
            time.sleep(1)
            exited_before_selection = process.poll()
            output, _ = process.communicate("0\n", timeout=15)
        self.assertIn("Select option:", output)
        self.assertIsNone(exited_before_selection, "CMD would regain control before the menu receives a selection")
        self.assertEqual(process.returncode, 0)


class MenuLaunchTests(unittest.TestCase):
    def run_menu(self, replies):
        stream = io.StringIO()
        output = Console(file=stream, width=88, color_system=None)
        with patch.object(ui, "console", output), patch("builtins.input", side_effect=replies), \
                contextlib.redirect_stdout(stream):
            self.assertEqual(ui.menu(riviera.main), 0)
        return stream.getvalue()

    def test_profile_search_and_analysis_launch_original_analyzer(self):
        from tools import tiktok_profile as profile
        result = {
            "profile": profile._profile({"user": {"uniqueId": "example", "nickname": "Example"}}, "user.createTime"),
            "timeline": {"posts": [], "first_seen": None, "last_seen": None, "first_seen_source": None},
            "warnings": [],
        }
        for replies, expected_limit in ((["1", "@example", "", "0"], 1),
                                         (["2", "@example", "5", "", "0"], 5)):
            with self.subTest(option=replies[0]), patch.object(profile, "analyze_profile", return_value=result) as analyze:
                text = self.run_menu(replies)
            analyze.assert_called_once_with("@example", expected_limit)
            self.assertIn("Profile @example", text)
            self.assertIn("Timeline", text)

    def test_comments_launch_and_read_actual_saved_html(self):
        markup = '<div><a data-e2e="comment-username-1" href="/@alice">Alice</a><p data-e2e="comment-level-1">Menu comment</p></div>'
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "comments.html"
            source.write_text(markup, encoding="utf-8")
            text = self.run_menu(["3", "", str(source), "alice", "20", "", "0"])
        self.assertIn("Menu comment", text)
        self.assertIn("1 matches out of 1", text)

    def test_video_time_launches_actual_offline_decoder(self):
        with patch.object(video, "request_page") as request, patch.object(video, "browser_page") as browser:
            text = self.run_menu(["4", ID, "UTC", "y", "", "0"])
        request.assert_not_called()
        browser.assert_not_called()
        self.assertIn("2019-07-27T13:32:33Z", text)
        self.assertIn("publication unverified", text)

    def test_video_info_launches_actual_metadata_parser(self):
        item = {"id": ID, "createTime": 1564234360, "desc": "Menu video metadata",
                "author": {"uniqueId": "example", "nickname": "Example"},
                "video": {"duration": 12}, "stats": {"playCount": 10}}
        with patch.object(video, "request_page", return_value=(URL, html(item))) as request:
            text = self.run_menu(["5", URL, "UTC", "", "0"])
        request.assert_called_once_with(URL)
        self.assertIn("Menu video metadata", text)
        self.assertIn("STATISTICS", text)
        self.assertIn("2019-07-27T13:32:40Z", text)

    def test_batch_time_launches_and_creates_actual_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / "links.txt", Path(directory) / "dates.csv"
            source.write_text(ID + "\ninvalid\n", encoding="utf-8")
            text = self.run_menu(["6", str(source), "UTC", "y", str(target), "", "0"])
            with target.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
        self.assertEqual(rows[0]["id"], ID)
        self.assertTrue(rows[1]["error"])
        self.assertIn("Total 2", text)
        self.assertIn("Saved:", text)


if __name__ == "__main__":
    unittest.main()
