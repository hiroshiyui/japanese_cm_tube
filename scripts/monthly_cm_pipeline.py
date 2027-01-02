#!/usr/bin/env python3
"""Monthly pipeline to collect official Japanese CMs and add them to a private YouTube playlist.

Pipeline stages (aligned with docs/notes.md):
  1. Coarse fetch via YouTube Data API v3 search.list (+ allowlisted channels' uploads).
  2. Batch enrichment (videos.list & channels.list), exact-month filtering,
     incremental SQLite deduplication, allowlist/denylist & heuristic pre-filtering.
  3. Fine filtering via local LLM structured JSON text classification.
  4. Export monthly Markdown/CSV reports and idempotently import approved
     videos into a private playlist.
"""

import argparse
import calendar
import csv
from datetime import datetime, timedelta, timezone
import logging
import os
import re
import time
import tomllib
import unicodedata
from typing import Any

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

try:
    from .helper_auth import DEFAULT_TOKEN_PATH, get_youtube_credentials
    from .helper_llm_filter import (
        MAX_NON_JAPANESE_SHARE,
        LocalCMClassifier,
        decide_classification,
    )
    from .helper_logger import get_logger
    from .helper_markdown import EMBED_STYLES, write_videos_markdown
    from .helper_state import (
        DEFAULT_ALLOWLIST_PATH,
        DEFAULT_DENYLIST_PATH,
        DEFAULT_STATE_DB,
        PipelineState,
        append_channel_list_entry,
        load_channel_list,
    )
except ImportError:
    from helper_auth import DEFAULT_TOKEN_PATH, get_youtube_credentials
    from helper_llm_filter import (
        MAX_NON_JAPANESE_SHARE,
        LocalCMClassifier,
        decide_classification,
    )
    from helper_logger import get_logger
    from helper_markdown import EMBED_STYLES, write_videos_markdown
    from helper_state import (
        DEFAULT_ALLOWLIST_PATH,
        DEFAULT_DENYLIST_PATH,
        DEFAULT_STATE_DB,
        PipelineState,
        append_channel_list_entry,
        load_channel_list,
    )

JST = timezone(timedelta(hours=9))
DEFAULT_QUERY = "CM|TVCM|WebCM -総集編 -まとめ -CM集"
DEFAULT_OUTPUT_DIR = "outputs"
DEFAULT_CONFIG_PATH = "config.toml"
DEFAULT_PLAYLIST_PREFIX = "日本の公式CM集"
# About 100 searches within 35 seconds were refused, so send at most one per second.
SEARCH_INTERVAL_SECONDS = 1.0
SEARCH_RATE_LIMIT_WAIT_SECONDS = 65
SEARCH_RATE_LIMIT_RETRIES = 2
# How long saved search results are used instead of searching again.
SEARCH_REUSE_DAYS = 7
# Options that only make sense for a single run, so the config file may not set them.
CLI_ONLY_OPTIONS = {"help", "config", "month", "dry_run", "interactive_auth", "playlist_title"}
YEAR_MONTH_PATTERN = re.compile(r"^(?P<year>\d{4})-(?P<month>\d{1,2})$")
ISO_DURATION_PATTERN = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)

# A lowercase "cm" after a number (not a year such as 2026cm), 何, or 数.
CENTIMETRE_PATTERN = re.compile(r"(?:(?<!\d)(?!(?:19|20)\d\dcm)\d[\d.,]*[)\]]?|何|数)\s*cm(?![A-Za-z])")
COMMERCIAL_WORDS = ("広告", "コマーシャル")
REUPLOAD_KEYWORDS = (
    "総集編",
    "まとめ",
    "cm集",
    "完全保存版",
    "保存版",
    "切り抜き",
    "翻拍",
    "テレビ録画",
    "懐かしcm",
    "懐かしのcm",
)

CSV_HEADERS = [
    "id",
    "title",
    "published_at",
    "url",
    "description",
    "view_count",
    "like_count",
    "channel_id",
    "channel_title",
    "channel_url",
    "channel_description",
    "be_excluded",
    "duration_seconds",
    "decision",
    "confidence",
    "source",
    "is_jp_brand_official",
    "is_reupload_or_compilation",
    "reason",
]


def _to_rfc3339(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _format_published_at(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_iso8601_duration(value: str) -> int:
    """Convert an ISO 8601 duration string (e.g. PT1M15S) to total seconds."""
    if not value:
        return 0
    match = ISO_DURATION_PATTERN.match(value)
    if not match:
        return 0
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def _chunks(items: list[str], size: int = 50):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def resolve_target_month(
    month_arg: str | None = None,
    now: datetime | None = None,
    tz: timezone = JST,
) -> tuple[str, datetime, datetime]:
    """Return (YYYY-MM label, inclusive start UTC, exclusive end UTC)."""
    if month_arg:
        match = YEAR_MONTH_PATTERN.match(month_arg.strip())
        if not match:
            raise ValueError(f"Invalid --month value {month_arg!r}. Expected YYYY-MM.")
        year = int(match.group("year"))
        month = int(match.group("month"))
        if not 1 <= month <= 12:
            raise ValueError(f"Month must be between 1 and 12, got {month}.")
    else:
        ref = (now or datetime.now(timezone.utc)).astimezone(tz)
        if ref.month == 1:
            year, month = ref.year - 1, 12
        else:
            year, month = ref.year, ref.month - 1

    last_day = calendar.monthrange(year, month)[1]
    start_local = datetime(year, month, 1, 0, 0, 0, tzinfo=tz)
    end_local = datetime(year, month, last_day, 23, 59, 59, tzinfo=tz) + timedelta(
        seconds=1
    )
    label = f"{year:04d}-{month:02d}"
    return label, start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def format_month_ja(year_month: str) -> str:
    """Convert a YYYY-MM label to Japanese style, e.g. 2026-11 to 2026年11月."""
    year, month = year_month.split("-")
    return f"{year}年{int(month)}月"


def format_season_ja(year_month: str) -> tuple[str, str]:
    """Return (season label, month range) for a YYYY-MM label, in Japanese.

    Spring is Mar-May, summer Jun-Aug, autumn Sep-Nov. Winter runs from December
    to February, so it carries both years, e.g. 2026〜2027年冬.
    """
    year, month = (int(part) for part in year_month.split("-"))
    if month in (12, 1, 2):
        first = year if month == 12 else year - 1
        return f"{first}〜{first + 1}年冬", f"{first}年12月〜{first + 1}年2月"
    name, start = {1: ("春", 3), 2: ("夏", 6), 3: ("秋", 9)}[month // 3]
    return f"{year}年{name}", f"{year}年{start}月〜{start + 2}月"


def has_reupload_keyword(title: str) -> str | None:
    """Return the matched compilation/reupload keyword in title, if any."""
    lowered = title.lower()
    for keyword in REUPLOAD_KEYWORDS:
        if keyword in lowered:
            return keyword
    return None


def is_centimetre_only_title(title: str) -> bool:
    """Return True if every "cm" in title is a length (6.5cm, 何cm), not a commercial.

    YouTube search ignores case, so searching for "CM" also returns centimetres.
    """
    title = unicodedata.normalize("NFKC", title)  # full-width letters and the ㎝ sign
    if any(word in title for word in COMMERCIAL_WORDS):
        return False
    remaining, lengths = CENTIMETRE_PATTERN.subn(" ", title)
    return lengths > 0 and "cm" not in remaining.lower()


def match_title_rule(title: str) -> tuple[str, int] | None:
    """Return (reason, is_reupload_or_compilation) if a title rule rejects the video."""
    if keyword := has_reupload_keyword(title):
        return f"Title matched reupload/compilation keyword: {keyword}", 1
    if is_centimetre_only_title(title):
        return "Title uses cm only as centimetres.", 0
    return None


def split_window(
    window_start: datetime, window_end: datetime, days: int
) -> list[tuple[datetime, datetime]]:
    """Split a time range into consecutive (start, end) windows of at most `days` days."""
    if days < 1:
        raise ValueError(f"--window-days must be at least 1, got {days}.")
    windows: list[tuple[datetime, datetime]] = []
    start = window_start
    while start < window_end:
        end = min(start + timedelta(days=days), window_end)
        windows.append((start, end))
        start = end
    return windows


def is_quota_error(exc: HttpError) -> bool:
    """Return True if YouTube refused a request because a quota or rate limit was reached."""
    return exc.resp.status in (403, 429) and any(
        reason in str(exc) for reason in ("quotaExceeded", "rateLimitExceeded", "dailyLimitExceeded")
    )


def execute_search(request, logger=None) -> dict[str, Any]:
    """Run one search.list request, staying under the limit of searches per minute."""
    for attempt in range(SEARCH_RATE_LIMIT_RETRIES + 1):
        time.sleep(SEARCH_INTERVAL_SECONDS)
        try:
            return request.execute()
        except HttpError as exc:
            per_minute = is_quota_error(exc) and "per minute" in str(exc)
            if not per_minute or attempt == SEARCH_RATE_LIMIT_RETRIES:
                raise
            if logger:
                logger.warning(
                    "Too many searches per minute; trying again in %d seconds.",
                    SEARCH_RATE_LIMIT_WAIT_SECONDS,
                )
            time.sleep(SEARCH_RATE_LIMIT_WAIT_SECONDS)
    raise AssertionError("unreachable")


def fetch_search_candidates(
    youtube,
    query: str,
    window_start: datetime,
    window_end: datetime,
    state: PipelineState,
    max_pages: int = 10,
    window_days: int = 4,
    logger=None,
) -> tuple[dict[str, str], int, int]:
    """Fetch candidate video IDs from search.list, one short time window at a time.

    Results are newest first, so a single search over a busy month runs out of
    pages before reaching its first days.

    A busy month can need more searches than one day allows. Each finished window is
    saved, and when the quota runs out the search stops with what it has, so running
    the same month again on the next day continues with the remaining windows.

    Returns ({video_id: 'search'}, number of windows that still had results left
    after max_pages, number of windows not finished because of the quota).
    """
    candidates: dict[str, str] = {}
    truncated = 0
    unfinished = 0
    now = datetime.now(timezone.utc)
    fetched_since = _to_rfc3339(now - timedelta(days=SEARCH_REUSE_DAYS))

    for start, end in split_window(window_start, window_end, window_days):
        window = (_to_rfc3339(start), _to_rfc3339(end))
        saved = state.get_search_window(query, *window, max_pages, fetched_since)
        if saved:
            video_ids, cut_off = saved
            outcome = "saved results" + (" (page limit reached, older videos missed)" if cut_off else "")
        elif unfinished:
            unfinished += 1
            continue
        else:
            video_ids = []
            cut_off = False
            page_token: str | None = None
            pages = 0
            try:
                while pages < max_pages:
                    response = execute_search(
                        youtube.search().list(
                            part="snippet",
                            type="video",
                            q=query,
                            relevanceLanguage="ja",
                            regionCode="JP",
                            videoDuration="short",
                            order="date",
                            publishedAfter=window[0],
                            publishedBefore=window[1],
                            maxResults=50,
                            pageToken=page_token,
                        ),
                        logger=logger,
                    )
                    pages += 1
                    for item in response.get("items", []):
                        vid = item.get("id", {}).get("videoId")
                        if vid:
                            video_ids.append(vid)
                    page_token = response.get("nextPageToken")
                    if not page_token:
                        break
                cut_off = bool(page_token)
                outcome = f"{pages} page(s)" + (
                    " (page limit reached, older videos missed)" if cut_off else ""
                )
                # New videos can still appear in a window that has not ended yet.
                if end <= now:
                    state.save_search_window(query, *window, max_pages, cut_off, video_ids)
            except HttpError as exc:
                if not is_quota_error(exc):
                    raise
                unfinished += 1
                outcome = f"{pages} page(s) (search quota used up, window not finished)"

        for vid in video_ids:
            candidates.setdefault(vid, "search")
        truncated += cut_off
        if logger:
            logger.log(
                logging.WARNING if cut_off or "not finished" in outcome else logging.INFO,
                "Search window %s .. %s: %s, %d candidates so far.",
                *window,
                outcome,
                len(candidates),
            )
    if unfinished and logger:
        logger.warning(
            "Search quota used up: %d window(s) not finished. Continuing with the videos found;"
            " run the same month again after the quota resets to search the rest.",
            unfinished,
        )
    return candidates, truncated, unfinished


def fetch_allowlist_upload_candidates(
    youtube,
    allowlist_ids: set[str],
    window_start: datetime,
    max_pages_per_channel: int = 2,
) -> dict[str, str]:
    """Fetch recent uploads from allowlisted channels using low-quota playlistItems.list."""
    if not allowlist_ids:
        return {}

    candidates: dict[str, str] = {}
    uploads_playlists: list[str] = []
    for batch in _chunks(sorted(allowlist_ids), 50):
        resp = (
            youtube.channels()
            .list(part="contentDetails", id=",".join(batch))
            .execute()
        )
        for ch in resp.get("items", []):
            uploads_id = (
                ch.get("contentDetails", {})
                .get("relatedPlaylists", {})
                .get("uploads")
            )
            if uploads_id:
                uploads_playlists.append(uploads_id)

    for playlist_id in uploads_playlists:
        page_token: str | None = None
        for _ in range(max_pages_per_channel):
            resp = (
                youtube.playlistItems()
                .list(
                    part="contentDetails",
                    playlistId=playlist_id,
                    maxResults=50,
                    pageToken=page_token,
                )
                .execute()
            )
            stop_channel = False
            for item in resp.get("items", []):
                details = item.get("contentDetails", {})
                vid = details.get("videoId")
                pub_str = details.get("videoPublishedAt")
                if not vid:
                    continue
                if pub_str and _parse_iso_datetime(pub_str) < window_start:
                    stop_channel = True
                    break
                candidates.setdefault(vid, "allowlist_uploads")
            if stop_channel:
                break
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
    return candidates


def enrich_candidates(
    youtube,
    candidate_sources: dict[str, str],
    target_start: datetime,
    target_end: datetime,
    min_duration: int = 5,
    max_duration: int = 240,
) -> list[dict[str, Any]]:
    """Batch-fetch video and channel metadata and filter to exact target month & duration."""
    if not candidate_sources:
        return []

    raw_videos: list[dict[str, Any]] = []
    for batch in _chunks(list(candidate_sources.keys()), 50):
        resp = (
            youtube.videos()
            .list(part="snippet,statistics,contentDetails", id=",".join(batch))
            .execute()
        )
        raw_videos.extend(resp.get("items", []))

    in_range_videos: list[dict[str, Any]] = []
    channel_ids: set[str] = set()
    for v in raw_videos:
        snippet = v.get("snippet", {})
        pub_str = snippet.get("publishedAt")
        if not pub_str:
            continue
        pub_dt = _parse_iso_datetime(pub_str)
        if not (target_start <= pub_dt < target_end):
            continue

        duration_seconds = parse_iso8601_duration(
            v.get("contentDetails", {}).get("duration", "")
        )
        if duration_seconds < min_duration or duration_seconds > max_duration:
            continue

        ch_id = snippet.get("channelId", "")
        if ch_id:
            channel_ids.add(ch_id)

        stats = v.get("statistics", {})
        vid = v["id"]
        in_range_videos.append(
            {
                "id": vid,
                "title": snippet.get("title", ""),
                "published_at": _format_published_at(pub_dt),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "description": snippet.get("description", ""),
                "view_count": stats.get("viewCount", ""),
                "like_count": stats.get("likeCount", ""),
                "channel_id": ch_id,
                "channel_title": snippet.get("channelTitle", ""),
                "channel_url": f"https://www.youtube.com/channel/{ch_id}" if ch_id else "",
                "duration_seconds": duration_seconds,
                "candidate_source": candidate_sources.get(vid, "search"),
            }
        )

    channel_map: dict[str, dict[str, str]] = {}
    for batch in _chunks(sorted(channel_ids), 50):
        resp = (
            youtube.channels()
            .list(part="snippet", id=",".join(batch))
            .execute()
        )
        for ch in resp.get("items", []):
            ch_snippet = ch.get("snippet", {})
            channel_map[ch["id"]] = {
                "channel_description": ch_snippet.get("description", ""),
                "channel_custom_url": ch_snippet.get("customUrl", ""),
                "channel_country": ch_snippet.get("country", ""),
            }

    for video in in_range_videos:
        ch_meta = channel_map.get(video["channel_id"], {})
        video["channel_description"] = ch_meta.get("channel_description", "")
        video["channel_custom_url"] = ch_meta.get("channel_custom_url", "")
        video["channel_country"] = ch_meta.get("channel_country", "")

    in_range_videos.sort(key=lambda item: item["published_at"])
    return in_range_videos


def classify_candidates(
    candidates: list[dict[str, Any]],
    state: PipelineState,
    allowlist_ids: set[str],
    denylist_ids: set[str],
    classifier: LocalCMClassifier | None,
    *,
    approve_threshold: float = 0.7,
    max_ai_calls: int = 3000,
    auto_allowlist: bool = False,
    allowlist_path: str = DEFAULT_ALLOWLIST_PATH,
    logger=None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Run incremental dedup, allow/denylist, heuristic filter, and local LLM text classification."""
    stats = {
        "cached": 0,
        "allowlisted": 0,
        "denylisted": 0,
        "heuristic_rejected": 0,
        "ai_text_calls": 0,
        "ai_cap_deferred": 0,
        "approved": 0,
        "review": 0,
        "rejected": 0,
    }
    results: list[dict[str, Any]] = []

    for video in candidates:
        vid = video["id"]
        ch_id = video["channel_id"]
        row = dict(video)

        cached = state.get_video(vid)
        if cached and cached.get("decision"):
            stats["cached"] += 1
            row.update(
                {
                    "decision": cached["decision"],
                    "confidence": cached["confidence"],
                    "source": cached["source"] or "cache",
                    "is_jp_brand_official": cached["is_jp_brand_official"],
                    "is_reupload_or_compilation": cached["is_reupload_or_compilation"],
                    "reason": cached["reason"] or "",
                }
            )
        elif ch_id in denylist_ids:
            stats["denylisted"] += 1
            row.update(
                {
                    "decision": "rejected",
                    "confidence": 1.0,
                    "source": "denylist",
                    "is_jp_brand_official": 0,
                    "is_reupload_or_compilation": 1,
                    "reason": "Channel is in denylist.",
                }
            )
            state.upsert_video({"video_id": vid, **row})
        elif ch_id in allowlist_ids:
            stats["allowlisted"] += 1
            row.update(
                {
                    "decision": "approved",
                    "confidence": 1.0,
                    "source": "allowlist",
                    "is_jp_brand_official": 1,
                    "is_reupload_or_compilation": 0,
                    "reason": "Channel is in official allowlist.",
                }
            )
            state.upsert_video({"video_id": vid, **row})
        elif title_rule := match_title_rule(video["title"]):
            stats["heuristic_rejected"] += 1
            row.update(
                {
                    "decision": "rejected",
                    "confidence": 0.9,
                    "source": "heuristic",
                    "is_jp_brand_official": 0,
                    "is_reupload_or_compilation": title_rule[1],
                    "reason": title_rule[0],
                }
            )
            state.upsert_video({"video_id": vid, **row})
        elif classifier is None:
            row.update(
                {
                    "decision": "review",
                    "confidence": 0.0,
                    "source": "no_ai",
                    "is_jp_brand_official": "",
                    "is_reupload_or_compilation": "",
                    "reason": "AI classification skipped.",
                }
            )
        elif stats["ai_text_calls"] >= max_ai_calls:
            stats["ai_cap_deferred"] += 1
            row.update(
                {
                    "decision": "review",
                    "confidence": 0.0,
                    "source": "ai_cap",
                    "is_jp_brand_official": "",
                    "is_reupload_or_compilation": "",
                    "reason": f"Exceeded max_ai_calls ({max_ai_calls}); deferred for review.",
                }
            )
        else:
            stats["ai_text_calls"] += 1
            text_result = classifier.classify_text(video)
            decision, conf, reason = decide_classification(
                text_result,
                approve_threshold=approve_threshold,
            )
            row.update(
                {
                    "decision": decision,
                    "confidence": round(conf, 4),
                    "source": "llm_text",
                    "is_jp_brand_official": int(text_result.is_jp_brand_official),
                    "is_reupload_or_compilation": int(text_result.is_reupload_or_compilation),
                    "reason": reason,
                }
            )
            state.upsert_video({"video_id": vid, **row})

            if (
                auto_allowlist
                and decision == "approved"
                and text_result.is_jp_brand_official
                and conf >= 0.92
                and ch_id
            ):
                added = append_channel_list_entry(
                    allowlist_path,
                    ch_id,
                    name=video.get("channel_title", ""),
                    note=f"Auto-added via high-confidence local LLM match ({conf:.2f})",
                )
                if added:
                    allowlist_ids.add(ch_id)
                    if logger:
                        logger.info(
                            "Auto-added channel '%s' (%s) to allowlist.",
                            video.get("channel_title", ""),
                            ch_id,
                        )

        row["be_excluded"] = 0 if row["decision"] == "approved" else 1
        stats[row["decision"]] += 1
        results.append(row)

    return results, stats


def write_results_csv(
    results: list[dict[str, Any]],
    year_month: str,
    output_dir: str = DEFAULT_OUTPUT_DIR,
) -> str:
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, f"japanese_cm_{year_month}.csv")
    with open(output_path, mode="w", encoding="utf-8", newline="") as csvfile:
        writer = csv.writer(csvfile, quoting=csv.QUOTE_ALL)
        writer.writerow(CSV_HEADERS)
        for row in results:
            writer.writerow([row.get(col, "") for col in CSV_HEADERS])
    return output_path


def find_or_create_private_playlist(
    youtube, title: str, description: str = ""
) -> tuple[str, bool]:
    """Find an existing playlist by exact title or create a new PRIVATE playlist.

    Returns (playlist_id, whether it was just created).
    """
    page_token: str | None = None
    while True:
        response = (
            youtube.playlists()
            .list(part="snippet", mine=True, maxResults=50, pageToken=page_token)
            .execute()
        )
        for item in response.get("items", []):
            if item.get("snippet", {}).get("title") == title:
                return item["id"], False
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    body: dict[str, Any] = {
        "snippet": {"title": title},
        "status": {"privacyStatus": "private"},
    }
    if description:
        body["snippet"]["description"] = description

    created = youtube.playlists().insert(part="snippet,status", body=body).execute()
    return created["id"], True


def add_video_to_playlist(
    youtube, playlist_id: str, video_id: str, not_found_retries: int = 0
) -> None:
    """Add a video to a playlist.

    YouTube can answer playlistNotFound for a few seconds after creating a playlist;
    not_found_retries is how often to wait and try again in that case.
    """
    request = youtube.playlistItems().insert(
        part="snippet",
        body={
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        },
    )
    for attempt in range(not_found_retries + 1):
        try:
            request.execute()
            return
        except HttpError as exc:
            if "playlistNotFound" not in str(exc) or attempt == not_found_retries:
                raise
            time.sleep(2**attempt)


def get_existing_playlist_video_ids(youtube, playlist_id: str) -> set[str]:
    video_ids: set[str] = set()
    page_token: str | None = None
    while True:
        response = (
            youtube.playlistItems()
            .list(
                part="snippet",
                playlistId=playlist_id,
                maxResults=50,
                pageToken=page_token,
            )
            .execute()
        )
        for item in response.get("items", []):
            vid = item.get("snippet", {}).get("resourceId", {}).get("videoId")
            if vid:
                video_ids.add(vid)
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    return video_ids


def sync_private_playlist(
    youtube,
    results: list[dict[str, Any]],
    state: PipelineState,
    title: str,
    description: str = "",
    sleep_seconds: float = 1.0,
    logger=None,
) -> tuple[str, int, int]:
    """Ensure approved videos are present in the private playlist.

    Returns (playlist_id, added_count, skipped_existing_count).
    """
    approved = [row for row in results if row["decision"] == "approved"]
    playlist_id, created = find_or_create_private_playlist(youtube, title, description)
    # A new playlist is empty, and listing it right away can fail with playlistNotFound.
    existing_ids = set() if created else get_existing_playlist_video_ids(youtube, playlist_id)

    added = 0
    skipped = 0
    for row in approved:
        vid = row["id"]
        if vid in existing_ids:
            skipped += 1
            if logger:
                logger.info("Skip existing video in playlist '%s': %s", playlist_id, vid)
            continue

        add_video_to_playlist(
            youtube, playlist_id, vid, not_found_retries=5 if created and added == 0 else 0
        )
        existing_ids.add(vid)
        state.mark_added_to_playlist(vid, playlist_id)
        added += 1
        if logger:
            logger.info("Added '%s' (%s) to private playlist '%s'.", row["title"], vid, title)
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    return playlist_id, added, skipped


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Collect previous-month official Japanese CMs and save to a private YouTube playlist."
    )
    parser.add_argument(
        "--config",
        help=f"TOML file with preferred options (default: {DEFAULT_CONFIG_PATH}, if it exists).",
    )
    parser.add_argument(
        "--month",
        help="Target month in YYYY-MM format (default: previous calendar month in JST).",
    )
    parser.add_argument(
        "--query",
        default=DEFAULT_QUERY,
        help=f"YouTube search.list query (default: {DEFAULT_QUERY!r}).",
    )
    parser.add_argument(
        "--buffer-days",
        type=int,
        default=1,
        help="Padding days added to search publishedAfter/publishedBefore before exact filtering (default: 1).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=10,
        help="Maximum search.list pages to fetch per search window (default: 10).",
    )
    parser.add_argument(
        "--window-days",
        type=int,
        default=4,
        help="Length in days of each search window the month is split into (default: 4).",
    )
    parser.add_argument(
        "--min-duration",
        type=int,
        default=5,
        help="Minimum video duration in seconds (default: 5).",
    )
    parser.add_argument(
        "--max-duration",
        type=int,
        default=240,
        help="Maximum video duration in seconds (default: 240).",
    )
    parser.add_argument(
        "--approve-threshold",
        type=float,
        default=0.7,
        help="Minimum adjusted confidence to approve a video for the playlist (default: 0.7).",
    )
    parser.add_argument(
        "--max-non-japanese-share",
        type=float,
        default=MAX_NON_JAPANESE_SHARE,
        help=(
            "Lower the confidence of official verdicts when more than this share of the "
            f"video description is non-Japanese (default: {MAX_NON_JAPANESE_SHARE})."
        ),
    )
    parser.add_argument(
        "--max-ai-calls",
        type=int,
        default=3000,
        help="Runtime guardrail: max local LLM text classification calls per run (default: 3000).",
    )
    parser.add_argument(
        "--skip-ai",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Skip local LLM calls (allowlist/denylist/heuristic only; others marked review).",
    )
    parser.add_argument(
        "--auto-allowlist",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Automatically append very high-confidence (>=0.92) official channels to allowlist.",
    )
    parser.add_argument(
        "--playlist-period",
        choices=("season", "month"),
        default="season",
        help="Collect videos in one playlist per 'season' (default) or per 'month'.",
    )
    parser.add_argument(
        "--playlist-prefix",
        default=DEFAULT_PLAYLIST_PREFIX,
        help=f"Playlist title prefix, followed by the season or month (default: {DEFAULT_PLAYLIST_PREFIX}).",
    )
    parser.add_argument(
        "--playlist-title",
        help="Override private playlist title (default: '日本の公式CM集 2026年秋' style, see --playlist-period).",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directory for exported monthly CSV/Markdown files (default: {DEFAULT_OUTPUT_DIR}).",
    )
    parser.add_argument(
        "--output-format",
        choices=("both", "md", "csv"),
        default="both",
        help="Output format(s) to write: 'both' (default), 'md' (Markdown only), or 'csv' (CSV only).",
    )
    parser.add_argument(
        "--embed-style",
        choices=EMBED_STYLES,
        default="iframe",
        help="YouTube embed style for Markdown output: 'iframe' (default), 'thumbnail', or 'both'.",
    )
    parser.add_argument(
        "--state-db",
        default=DEFAULT_STATE_DB,
        help=f"SQLite state database path (default: {DEFAULT_STATE_DB}).",
    )
    parser.add_argument(
        "--allowlist",
        default=DEFAULT_ALLOWLIST_PATH,
        help=f"Channel allowlist JSON path (default: {DEFAULT_ALLOWLIST_PATH}).",
    )
    parser.add_argument(
        "--denylist",
        default=DEFAULT_DENYLIST_PATH,
        help=f"Channel denylist JSON path (default: {DEFAULT_DENYLIST_PATH}).",
    )
    parser.add_argument(
        "--token-path",
        default=DEFAULT_TOKEN_PATH,
        help=f"OAuth token cache file path (default: {DEFAULT_TOKEN_PATH}).",
    )
    parser.add_argument(
        "--interactive-auth",
        action="store_true",
        help="Allow opening a local loopback OAuth flow if no saved/env refresh token exists.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch, filter, and export Markdown/CSV without creating or modifying any YouTube playlist.",
    )
    return parser


def load_config(path: str, parser: argparse.ArgumentParser) -> dict[str, Any]:
    """Read preferred options from a TOML file, checking names, types, and choices.

    Keys are the long option names with underscores, e.g. `max_pages`.
    """
    with open(path, mode="rb") as handle:
        config = tomllib.load(handle)

    actions = {a.dest: a for a in parser._actions if a.dest not in CLI_ONLY_OPTIONS}
    for key, value in config.items():
        if key in CLI_ONLY_OPTIONS:
            raise ValueError(f"'{key}' can only be set on the command line.")
        if key not in actions:
            raise ValueError(f"unknown option '{key}'. Available: {', '.join(actions)}.")
        action = actions[key]
        if isinstance(action, argparse.BooleanOptionalAction):
            expected: type = bool
        else:
            expected = action.type or str
        if expected is float and type(value) is int:
            value = config[key] = float(value)
        if type(value) is not expected:
            raise ValueError(
                f"'{key}' must be of type {expected.__name__}, got {value!r}."
            )
        if action.choices and value not in action.choices:
            raise ValueError(
                f"'{key}' must be one of {', '.join(action.choices)}, got {value!r}."
            )
    return config


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse options; the command line overrides the config file, which overrides defaults."""
    parser = build_arg_parser()
    config_path = parser.parse_args(argv).config
    if config_path or os.path.exists(DEFAULT_CONFIG_PATH):
        config_path = config_path or DEFAULT_CONFIG_PATH
        try:
            parser.set_defaults(**load_config(config_path, parser))
        except (OSError, ValueError) as exc:
            parser.error(f"config file '{config_path}': {exc}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logger = get_logger()

    try:
        api_key = os.environ.get("YT_API_KEY")
        if not api_key:
            raise RuntimeError("Missing YT_API_KEY environment variable!")

        year_month, target_start, target_end = resolve_target_month(args.month)
        window_start = target_start - timedelta(days=args.buffer_days)
        window_end = target_end + timedelta(days=args.buffer_days)
        if args.playlist_period == "season":
            period_label, period_range = format_season_ja(year_month)
        else:
            period_label = period_range = format_month_ja(year_month)
        playlist_title = args.playlist_title or f"{args.playlist_prefix} {period_label}"

        logger.info(
            "Starting monthly CM pipeline for %s (target UTC %s .. %s, search buffer %s .. %s)",
            year_month,
            _to_rfc3339(target_start),
            _to_rfc3339(target_end),
            _to_rfc3339(window_start),
            _to_rfc3339(window_end),
        )

        allowlist_ids = load_channel_list(args.allowlist)
        denylist_ids = load_channel_list(args.denylist)
        youtube_read = build("youtube", "v3", developerKey=api_key)

        # Stage 1: Coarse candidate fetch
        with PipelineState(args.state_db) as state:
            candidates, truncated_windows, unfinished_windows = fetch_search_candidates(
                youtube_read,
                args.query,
                window_start,
                window_end,
                state,
                max_pages=args.max_pages,
                window_days=args.window_days,
                logger=logger,
            )
        allowlist_uploads = fetch_allowlist_upload_candidates(
            youtube_read,
            allowlist_ids,
            window_start,
        )
        for vid, src in allowlist_uploads.items():
            candidates.setdefault(vid, src)

        logger.info(
            "Stage 1 fetched %d unique candidate IDs (%d allowlist uploads).",
            len(candidates),
            len(allowlist_uploads),
        )

        # Search results differ between runs, so a video approved earlier can be missing
        # today. Add those back; otherwise they might never reach the playlist.
        searched_count = len(candidates)
        with PipelineState(args.state_db) as state:
            for vid in state.get_approved_video_ids(
                _format_published_at(target_start), _format_published_at(target_end)
            ):
                candidates.setdefault(vid, "saved_approval")
        restored_approvals = len(candidates) - searched_count
        logger.info(
            "Restored %d saved approvals that this search did not return.", restored_approvals
        )

        # Stage 2: Batch enrich & exact month/duration filter
        enriched = enrich_candidates(
            youtube_read,
            candidates,
            target_start,
            target_end,
            min_duration=args.min_duration,
            max_duration=args.max_duration,
        )
        logger.info(
            "Stage 2 kept %d videos inside %s and [%ds, %ds].",
            len(enriched),
            year_month,
            args.min_duration,
            args.max_duration,
        )

        # Stage 3: Pre-filter + local LLM classification
        with PipelineState(args.state_db) as state:
            classifier = None
            if not args.skip_ai:
                needs_ai = any(
                    not (state.get_video(v["id"]) or {}).get("decision")
                    and v["channel_id"] not in allowlist_ids
                    and v["channel_id"] not in denylist_ids
                    and not match_title_rule(v["title"])
                    for v in enriched
                )
                if needs_ai:
                    classifier = LocalCMClassifier(
                        max_non_japanese_share=args.max_non_japanese_share,
                        logger=logger,
                    )

            results, stats = classify_candidates(
                enriched,
                state,
                allowlist_ids,
                denylist_ids,
                classifier,
                approve_threshold=args.approve_threshold,
                max_ai_calls=args.max_ai_calls,
                auto_allowlist=args.auto_allowlist,
                allowlist_path=args.allowlist,
                logger=logger,
            )

            csv_path = ""
            if args.output_format in ("both", "csv"):
                csv_path = write_results_csv(results, year_month, args.output_dir)
                logger.info("Saved monthly CSV to %s", csv_path)

            playlist_url = ""
            added = 0
            skipped = 0
            if not args.dry_run and stats["approved"] > 0:
                credentials = get_youtube_credentials(
                    token_path=args.token_path,
                    interactive=args.interactive_auth,
                )
                youtube_write = build("youtube", "v3", credentials=credentials)
                description = (
                    f"{period_range}に公開された、日本企業・ブランドの公式CMを集めた再生リストです。"
                )
                playlist_id, added, skipped = sync_private_playlist(
                    youtube_write,
                    results,
                    state,
                    title=playlist_title,
                    description=description,
                    logger=logger,
                )
                playlist_url = f"https://www.youtube.com/playlist?list={playlist_id}"

            md_path = ""
            if args.output_format in ("both", "md"):
                md_output_path = os.path.join(
                    args.output_dir, f"japanese_cm_{year_month}.md"
                )
                md_meta = {
                    "Candidates fetched": searched_count,
                    "Restored saved approvals": restored_approvals,
                    "Truncated search windows": truncated_windows,
                    "Unfinished search windows": unfinished_windows,
                    "Allowlist uploads": len(allowlist_uploads),
                    "In-range videos": len(enriched),
                    "Cached": stats["cached"],
                    "Allowlisted": stats["allowlisted"],
                    "Denylisted": stats["denylisted"],
                    "Heuristic rejected": stats["heuristic_rejected"],
                    "AI text calls": stats["ai_text_calls"],
                }
                if not args.dry_run and playlist_url:
                    md_meta["Added to playlist"] = added
                    md_meta["Skipped existing"] = skipped
                md_path = write_videos_markdown(
                    results,
                    md_output_path,
                    f"Japanese CM — {year_month}",
                    embed_style=args.embed_style,
                    playlist_url=playlist_url,
                    playlist_title=playlist_title,
                    metadata=md_meta,
                )
                logger.info("Saved monthly Markdown to %s", md_path)

        outputs_desc = ", ".join(
            label
            for label in (
                f"MD: {md_path}" if md_path else "",
                f"CSV: {csv_path}" if csv_path else "",
            )
            if label
        )
        summary = (
            f"Month: {year_month} | Candidates: {searched_count} | Restored approvals: {restored_approvals} | Truncated windows: {truncated_windows} | Unfinished windows: {unfinished_windows} | In-range: {len(enriched)} | "
            f"Approved: {stats['approved']} | Review: {stats['review']} | Rejected: {stats['rejected']} | "
            f"AI text calls: {stats['ai_text_calls']} | "
            f"Cached: {stats['cached']} | Allowlisted: {stats['allowlisted']} | "
            f"Heuristic rejected: {stats['heuristic_rejected']} | {outputs_desc}"
        )
        if args.dry_run:
            summary += " | Dry-run (playlist untouched)"
        elif playlist_url:
            summary += f" | Private playlist: {playlist_title} ({playlist_url}, added={added}, skipped={skipped})"
        else:
            summary += " | No approved videos to add to playlist"

        logger.info(summary)
        print(summary)
        return 0
    except Exception:
        logger.exception("Monthly CM pipeline failed!")
        raise


if __name__ == "__main__":
    raise SystemExit(main())
