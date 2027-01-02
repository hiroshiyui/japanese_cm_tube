"""Tests for limits, errors, and interrupted runs. Nothing here contacts YouTube or the LLM."""

from datetime import datetime, timedelta, timezone
import io
import json
import logging
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

import httplib2
from googleapiclient.errors import HttpError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import helper_llm_filter
import helper_logger
import helper_state
import helper_youtube
import monthly_cm_pipeline as pipeline
import save_japanese_cm_videos as save_script

START = datetime(2026, 11, 30, 15, tzinfo=timezone.utc)
END = datetime(2026, 12, 31, 15, tzinfo=timezone.utc)
NO_LOG = logging.getLogger("test_pipeline_errors")
NO_LOG.addHandler(logging.NullHandler())
NO_LOG.propagate = False


def http_error(status: int, reason: str, message: str = "") -> HttpError:
    message = message or reason
    content = {
        "error": {
            "code": status,
            "message": message,
            "errors": [{"message": message, "domain": "global", "reason": reason}],
        }
    }
    headers = {"status": status, "content-type": "application/json"}
    uri = "https://youtube.googleapis.com/youtube/v3/search?q=CM&key=SECRET&alt=json"
    return HttpError(httplib2.Response(headers), json.dumps(content).encode(), uri=uri)


def per_minute() -> HttpError:
    return http_error(429, "rateLimitExceeded", "limit 'Search Queries per minute' of service")


def per_day() -> HttpError:
    return http_error(429, "rateLimitExceeded", "limit 'Search Queries per day' of service")


def quota() -> HttpError:
    return http_error(403, "quotaExceeded", "you have exceeded your quota")


class FakeYouTube:
    """Answers the calls used by the scripts; `errors` maps a call number to an error."""

    def __init__(self, pages=1, search_budget=10**9, errors=None, refused=None, playlists=None):
        self.pages = pages
        self.search_budget = search_budget
        self.errors = errors or {}
        self.refused = refused or {}  # video ID -> list of errors, one per attempt
        self.playlist_titles = {} if playlists is None else playlists  # ID -> title
        self.items: list[str] = []
        self.calls = self.searches = self.created = 0

    def __getattr__(self, resource):
        if resource.startswith("_"):
            raise AttributeError(resource)
        return lambda: FakeResource(self, resource)

    def answer(self, resource, method, kw):
        self.calls += 1
        if self.calls in self.errors:
            raise self.errors[self.calls]
        return getattr(self, f"_{resource}_{method}")(kw)

    def _search_list(self, kw):
        if self.searches >= self.search_budget:
            raise per_day()
        self.searches += 1
        page = int(kw["pageToken"] or 0)
        ids = [f"{kw['publishedAfter']}-{page}-{i}" for i in range(50)]
        answer = {"items": [{"id": {"videoId": vid}} for vid in ids]}
        if page + 1 < self.pages:
            answer["nextPageToken"] = str(page + 1)
        return answer

    def _videos_list(self, kw):
        return {
            "items": [
                {
                    "id": vid,
                    "snippet": {
                        "publishedAt": "2026-12-05T00:00:00Z",
                        "title": "新商品 TVCM",
                        "channelId": "UC1",
                    },
                    "contentDetails": {"duration": "PT30S"},
                }
                for vid in kw["id"].split(",")
            ]
        }

    def _channels_list(self, kw):
        return {
            "items": [
                {
                    "id": cid,
                    "snippet": {},
                    "contentDetails": {"relatedPlaylists": {"uploads": f"UU-{cid}"}},
                }
                for cid in kw["id"].split(",")
            ]
        }

    def _playlists_list(self, kw):
        found = self.playlist_titles.items()
        if "id" in kw:
            found = [(pid, title) for pid, title in found if pid == kw["id"]]
        return {"items": [{"id": pid, "snippet": {"title": title}} for pid, title in found]}

    def _playlists_insert(self, kw):
        self.created += 1
        self.playlist_titles["PL-new"] = kw["body"]["snippet"]["title"]
        self.privacy = kw["body"]["status"]["privacyStatus"]
        return {"id": "PL-new"}

    def _playlistItems_list(self, kw):
        if kw["playlistId"].startswith("UU-"):
            raise http_error(404, "playlistNotFound")
        return {"items": [{"snippet": {"resourceId": {"videoId": v}}} for v in self.items]}

    def _playlistItems_insert(self, kw):
        vid = kw["body"]["snippet"]["resourceId"]["videoId"]
        if self.refused.get(vid):
            raise self.refused[vid].pop(0)
        self.items.append(vid)
        return {}


class FakeResource:
    def __init__(self, youtube, name):
        self.youtube, self.name = youtube, name

    def __getattr__(self, method):
        def build_request(**kw):
            request = mock.Mock()
            request.execute = lambda: self.youtube.answer(self.name, method, kw)
            return request

        return build_request


class PipelineTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.db_path = os.path.join(self.folder, "state.db")
        patcher = mock.patch("time.sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)
        self.state = helper_state.PipelineState(self.db_path)
        self.addCleanup(self.state.close)

    def waits(self, seconds):
        return sum(call.args[0] == seconds for call in self.sleep.call_args_list)


class SearchTest(PipelineTestCase):
    def search(self, youtube, query="q", start=START, end=END, **options):
        options = {"window_days": 2, "logger": NO_LOG} | options
        found, truncated, unfinished = pipeline.fetch_search_candidates(
            youtube, query, start, end, self.state, **options
        )
        return len(found), truncated, unfinished

    def test_search_continues_on_the_next_day(self):
        first = FakeYouTube(pages=8, search_budget=100)
        self.assertEqual(self.search(first), (5000, 0, 4))
        second = FakeYouTube(pages=8, search_budget=100)
        self.assertEqual(self.search(second), (6400, 0, 0))
        self.assertEqual((first.searches, second.searches), (100, 32))
        third = FakeYouTube(pages=8)
        self.assertEqual(self.search(third), (6400, 0, 0))
        self.assertEqual(third.calls, 0)

    def test_searches_are_spaced_out(self):
        self.search(FakeYouTube(pages=3))
        self.assertEqual(self.waits(helper_youtube.SEARCH_INTERVAL_SECONDS), 48)

    def test_per_minute_limit_is_waited_out(self):
        youtube = FakeYouTube(pages=3, errors={5: per_minute()})
        self.assertEqual(self.search(youtube), (2400, 0, 0))
        self.assertEqual(self.waits(helper_youtube.RATE_LIMIT_WAIT_SECONDS), 1)

    def test_temporary_errors_are_retried(self):
        errors = {2: http_error(503, "backendError"), 3: TimeoutError(), 4: ConnectionResetError()}
        self.assertEqual(self.search(FakeYouTube(errors=errors)), (800, 0, 0))

    def test_lasting_errors_are_raised(self):
        for error in (http_error(400, "badRequest"), http_error(403, "forbidden")):
            with self.assertRaises(HttpError):
                self.search(FakeYouTube(errors={1: error}))

    def test_truncated_windows_are_repeated_only_with_a_higher_limit(self):
        self.assertEqual(self.search(FakeYouTube(pages=12))[1:], (16, 0))
        again = FakeYouTube(pages=12)
        self.assertEqual(self.search(again)[1:], (16, 0))
        self.assertEqual(again.calls, 0)
        self.assertEqual(self.search(FakeYouTube(pages=12), max_pages=12)[1:], (0, 0))

    def test_old_or_different_searches_are_not_reused(self):
        self.search(FakeYouTube())
        other = FakeYouTube()
        self.search(other, query="other")
        self.assertEqual(other.searches, 16)
        self.state.conn.execute("UPDATE search_windows SET fetched_at = '2020-01-01T00:00:00Z'")
        later = FakeYouTube()
        self.search(later)
        self.assertEqual(later.searches, 16)

    def test_window_that_has_not_ended_is_not_saved(self):
        now = datetime.now(timezone.utc)
        self.search(FakeYouTube(), start=now - timedelta(days=3), end=now + timedelta(days=1))
        saved = self.state.conn.execute("SELECT count(*) FROM search_windows").fetchone()[0]
        self.assertEqual(saved, 1)

    def test_allowlisted_channel_without_uploads_is_skipped(self):
        found = pipeline.fetch_allowlist_upload_candidates(FakeYouTube(), {"UC1"}, START)
        self.assertEqual(found, {})

    def test_standalone_script_stops_at_its_page_limit_and_at_the_quota(self):
        period = {"from": "a", "to": "b"}
        for youtube, pages in (
            (FakeYouTube(pages=99), save_script.MAX_SEARCH_PAGES),
            (FakeYouTube(pages=99, search_budget=3), 3),
            (FakeYouTube(pages=2), 2),
        ):
            videos = save_script.get_japanese_cm_videos(youtube, period, NO_LOG)
            self.assertEqual((youtube.searches, len(videos)), (pages, pages * 50))


class PlaylistTest(PipelineTestCase):
    def sync(self, youtube, count=10):
        rows = [{"id": f"v{i}", "title": "t", "decision": "approved"} for i in range(count)]
        for row in rows:
            if not self.state.get_video(row["id"]):
                self.state.upsert_video({"video_id": row["id"], **row})
        return pipeline.sync_private_playlist(youtube, rows, self.state, "T", logger=NO_LOG)

    def test_one_refused_video_does_not_stop_the_rest(self):
        for error in (
            http_error(409, "alreadyExists"),
            http_error(404, "videoNotFound"),
            http_error(503, "backendError"),
            TimeoutError(),
        ):
            with self.subTest(error=error):
                youtube = FakeYouTube(refused={"v1": [error]}, playlists={"PL1": "T"})
                result = self.sync(youtube)
                self.assertEqual((result.added, result.failed, result.left), (9, 1, 0))
                self.assertEqual(result.stopped, "")
                self.assertNotIn("v1", youtube.items)
                retry = self.sync(youtube)
                self.assertEqual((retry.added, retry.skipped), (1, 9))

    def test_quota_stops_adding_without_an_error(self):
        youtube = FakeYouTube(refused={"v3": [quota()]}, playlists={"PL1": "T"})
        result = self.sync(youtube)
        self.assertEqual((result.added, result.failed, result.left), (3, 0, 7))
        self.assertEqual(result.stopped, "daily quota reached")

    def test_quota_before_the_playlist_is_found(self):
        result = self.sync(FakeYouTube(errors={1: quota()}))
        self.assertEqual((result.playlist_id, result.left), ("", 10))

    def test_many_failures_in_a_row_stop_adding(self):
        refused = {f"v{i}": [http_error(403, "forbidden")] for i in range(10)}
        result = self.sync(FakeYouTube(refused=refused, playlists={"PL1": "T"}))
        self.assertEqual((result.added, result.failed, result.left), (0, 5, 5))

    def test_new_playlist_is_private_and_may_need_a_moment(self):
        refused = {"v0": [http_error(404, "playlistNotFound"), http_error(409, "alreadyExists")]}
        youtube = FakeYouTube(refused=refused)
        result = self.sync(youtube)
        self.assertEqual((result.added, result.failed, youtube.created), (10, 0, 1))
        self.assertEqual(youtube.privacy, "private")

    def test_renamed_playlist_is_still_used(self):
        youtube = FakeYouTube(playlists={"PL1": "T"})
        self.sync(youtube)
        youtube.playlist_titles["PL1"] = "a new name"
        result = self.sync(youtube)
        self.assertEqual((result.playlist_id, result.skipped, youtube.created), ("PL1", 10, 0))

    def test_deleted_playlist_is_created_again(self):
        self.state.save_playlist_id("T", "PL-deleted")
        youtube = FakeYouTube()
        self.assertEqual(self.sync(youtube).playlist_id, "PL-new")
        self.assertEqual(self.state.get_playlist_id("T"), "PL-new")

    def test_videos_already_in_the_playlist_are_recorded(self):
        youtube = FakeYouTube(playlists={"PL1": "T"})
        youtube.items = ["v0"]
        self.sync(youtube, count=1)
        self.assertEqual(self.state.get_video("v0")["playlist_id"], "PL1")


class JudgingTest(PipelineTestCase):
    def classify(self, failing, count=12):
        judged = []

        def classify_text(video):
            judged.append(video["id"])
            if video["id"] in failing:
                raise helper_llm_filter.LLMError("HTTP 400")
            return helper_llm_filter.TextClassification(
                is_jp_brand_official=True,
                is_reupload_or_compilation=False,
                confidence=1.0,
                reason="r",
            )

        videos = [{"id": f"v{i}", "channel_id": "UC1", "title": "TVCM"} for i in range(count)]
        _, stats = pipeline.classify_candidates(
            videos, self.state, set(), set(), mock.Mock(classify_text=classify_text), logger=NO_LOG
        )
        return stats, judged

    def test_one_failure_is_left_for_the_next_run(self):
        stats, _ = self.classify({"v1"})
        self.assertEqual((stats["approved"], stats["not_judged"]), (11, 1))
        self.assertIsNone(self.state.get_video("v1"))
        stats, judged = self.classify(set())
        self.assertEqual((stats["approved"], judged), (12, ["v1"]))

    def test_judging_stops_when_the_llm_is_down(self):
        stats, judged = self.classify({f"v{i}" for i in range(2, 12)})
        self.assertEqual((stats["approved"], stats["not_judged"], len(judged)), (2, 10, 7))

    def test_broken_answers_become_llm_errors(self):
        refused = urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b"too long"))
        for answer in (io.BytesIO(b'{"cut off'), io.BytesIO(b"{}"), refused):
            with self.subTest(answer=answer):
                with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: answer) as m:
                    if isinstance(answer, Exception):
                        m.side_effect = answer
                    with self.assertRaises(helper_llm_filter.LLMError):
                        helper_llm_filter.LocalCMClassifier().classify_text({"id": "v"})


class StateTest(PipelineTestCase):
    def test_second_run_is_refused_until_the_first_ends(self):
        with helper_state.single_run_lock(self.db_path):
            with self.assertRaises(helper_state.AlreadyRunningError):
                with helper_state.single_run_lock(self.db_path):
                    pass
        with helper_state.single_run_lock(self.db_path):
            pass

    def test_daily_backup_keeps_the_newest_copies(self):
        self.state.upsert_video({"video_id": "v", "decision": "approved"})
        folder = os.path.join(self.folder, "backups")
        os.makedirs(folder)
        for day in range(1, 10):
            open(os.path.join(folder, f"state-2020-01-0{day}.db"), "w").close()
        open(os.path.join(folder, "state-my-own-copy.db"), "w").close()
        path = helper_state.backup_state(self.db_path)
        self.assertEqual(helper_state.backup_state(self.db_path), "")
        copy = sqlite3.connect(path)
        self.addCleanup(copy.close)
        self.assertEqual(copy.execute("SELECT video_id FROM videos").fetchall(), [("v",)])
        names = os.listdir(folder)
        self.assertEqual(len(names), helper_state.BACKUPS_TO_KEEP + 1)
        self.assertIn("state-my-own-copy.db", names)
        self.assertNotIn("state-2020-01-03.db", names)

    def test_secrets_stay_out_of_the_log(self):
        try:
            raise per_day()
        except HttpError:
            record = logging.LogRecord("n", 40, "f", 1, "failed", None, sys.exc_info())
        text = helper_logger.RedactingFormatter("%(message)s").format(record)
        self.assertIn("key=REDACTED&alt=json", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("SECRET", helper_youtube.describe_error(per_day()))


class WholeRunTest(PipelineTestCase):
    def run_pipeline(self, youtube, *extra, login=None):
        config = os.path.join(self.folder, "config.toml")
        open(config, "w").close()
        argv = ["--config", config, "--month", "2026-12", "--state-db", self.db_path]
        argv += ["--output-dir", self.folder, "--window-days", "16", "--buffer-days", "0", *extra]
        verdict = helper_llm_filter.TextClassification(
            is_jp_brand_official=True, is_reupload_or_compilation=False, confidence=1.0, reason="r"
        )
        with (
            mock.patch.dict(os.environ, {"YT_API_KEY": "x"}),
            mock.patch.object(pipeline, "build", return_value=youtube),
            mock.patch.object(pipeline, "get_logger", return_value=NO_LOG),
            mock.patch.object(pipeline, "get_youtube_credentials", side_effect=login),
            mock.patch.object(pipeline.LocalCMClassifier, "classify_text", return_value=verdict),
            mock.patch("builtins.print") as output,
        ):
            code = pipeline.main(argv)
        return code, output.call_args.args[0]

    def test_run_that_reaches_both_limits_still_reports(self):
        youtube = FakeYouTube(pages=2, search_budget=3)
        youtube.refused = {f"{'2026-11-30T15:00:00Z'}-1-0": [quota()]}
        code, summary = self.run_pipeline(youtube)
        self.assertEqual(code, 0)
        for part in ("Unfinished windows: 1", "added=50", "left=100", "daily quota reached"):
            self.assertIn(part, summary)
        self.assertTrue(os.path.exists(os.path.join(self.folder, "japanese_cm_2026-12.md")))
        code, summary = self.run_pipeline(FakeYouTube(pages=2, playlists=youtube.playlist_titles))
        for part in ("Unfinished windows: 0", "left=0"):
            self.assertIn(part, summary)

    def test_expired_login_is_found_before_searching(self):
        youtube = FakeYouTube()
        with self.assertRaises(RuntimeError):
            self.run_pipeline(youtube, login=RuntimeError("expired"))
        self.assertEqual(youtube.calls, 0)

    def test_dry_run_does_not_touch_the_playlist(self):
        youtube = FakeYouTube()
        code, summary = self.run_pipeline(youtube, "--dry-run", login=RuntimeError("expired"))
        self.assertEqual((code, youtube.created, youtube.items), (0, 0, []))
        self.assertIn("Dry-run", summary)

    def test_second_run_uses_no_quota(self):
        youtube = FakeYouTube()
        with helper_state.single_run_lock(self.db_path):
            code, _ = self.run_pipeline(youtube)
        self.assertEqual((code, youtube.calls), (1, 0))


if __name__ == "__main__":
    unittest.main()
