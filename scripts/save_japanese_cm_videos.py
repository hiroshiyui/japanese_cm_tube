#!/usr/bin/env python3
"""Fetch Japanese CM videos from YouTube Data API v3 and save them to CSV."""

import calendar
import csv
from datetime import datetime, timezone
import logging
import os
import re
import sys
import time

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

try:
    from .helper_logger import get_logger
    from .helper_youtube import SEARCH_INTERVAL_SECONDS, execute_request, is_quota_error
except ImportError:
    from helper_logger import get_logger
    from helper_youtube import SEARCH_INTERVAL_SECONDS, execute_request, is_quota_error

# The daily limit of 100 searches is shared with the monthly pipeline.
MAX_SEARCH_PAGES = 10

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
]

YEAR_MONTH_PATTERN = re.compile(r"^(?P<year>\d+)-(?P<month>\d+)$")


def _to_rfc3339(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _format_published_at(value: str) -> str:
    if not value:
        return ""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def channel_url(channel_id: str) -> str:
    return f"https://www.youtube.com/channel/{channel_id}"


def today() -> dict[str, str]:
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return {"from": _to_rfc3339(start), "to": _to_rfc3339(now)}


def this_month() -> dict[str, str]:
    now = datetime.now(timezone.utc)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return {"from": _to_rfc3339(start), "to": _to_rfc3339(now)}


def last_month() -> dict[str, str]:
    now = datetime.now(timezone.utc)
    if now.month == 1:
        year, month = now.year - 1, 12
    else:
        year, month = now.year, now.month - 1
    return _month_range(year, month)


def specify_year_month(arg: str) -> dict[str, str]:
    match = YEAR_MONTH_PATTERN.match(arg)
    if not match:
        raise ValueError(f"Invalid year-month argument: {arg!r}")
    year = int(match.group("year"))
    month = int(match.group("month"))
    return _month_range(year, month)


def _month_range(year: int, month: int) -> dict[str, str]:
    last_day = calendar.monthrange(year, month)[1]
    start = datetime(year, month, 1, 0, 0, 0, tzinfo=timezone.utc)
    end = datetime(year, month, last_day, 23, 59, 59, tzinfo=timezone.utc)
    return {"from": _to_rfc3339(start), "to": _to_rfc3339(end)}


def get_japanese_cm_videos(
    youtube, period: dict[str, str] | None = None, logger=None
) -> list[dict]:
    """Search for videos, newest first, up to MAX_SEARCH_PAGES pages of 50."""
    if period is None:
        period = today()

    items: list[dict] = []
    page_token: str | None = None
    pages = 0
    outcome = ""
    while pages < MAX_SEARCH_PAGES:
        try:
            response = execute_request(
                youtube.search().list(
                    part="snippet",
                    type="video",
                    q="CM",
                    relevanceLanguage="ja-JP",
                    videoDuration="short",
                    order="date",
                    publishedAfter=period["from"],
                    publishedBefore=period["to"],
                    maxResults=50,
                    pageToken=page_token,
                ),
                logger,
                interval_seconds=SEARCH_INTERVAL_SECONDS,
            )
        except HttpError as exc:
            if not is_quota_error(exc):
                raise
            outcome = " (search quota used up, older videos missed)"
            break
        pages += 1
        items.extend(response.get("items", []))
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    else:
        outcome = " (page limit reached, older videos missed)"

    if logger:
        logger.log(
            logging.WARNING if outcome else logging.INFO,
            "Search window %s .. %s: %d page(s)%s, %d candidates so far.",
            period["from"],
            period["to"],
            pages,
            outcome,
            len(items),
        )
    return items


def save_japanese_cm_videos(
    youtube, logger, period: dict[str, str] | None = None
) -> str:
    if period is None:
        period = today()

    videos = get_japanese_cm_videos(youtube, period, logger)
    output_path = f"{int(time.time())}.csv"
    channel_descriptions: dict[str, str] = {}

    with open(output_path, mode="w", encoding="utf-8", newline="") as csvfile:
        writer = csv.writer(csvfile, quoting=csv.QUOTE_ALL)
        writer.writerow(CSV_HEADERS)

        for item in videos:
            video_id = item["id"]["videoId"]
            video_resp = execute_request(
                youtube.videos().list(part="snippet,statistics", id=video_id), logger
            )
            video_items = video_resp.get("items", [])
            if not video_items:
                logger.warning("Video details not found for '%s', skipping.", video_id)
                continue

            v_detail = video_items[0]
            snippet = v_detail.get("snippet", {})
            statistics = v_detail.get("statistics", {})

            ch_id = snippet.get("channelId", "")
            if ch_id not in channel_descriptions:
                ch_resp = execute_request(
                    youtube.channels().list(part="snippet", id=ch_id), logger
                )
                ch_items = ch_resp.get("items", [])
                channel_descriptions[ch_id] = (
                    ch_items[0].get("snippet", {}).get("description", "")
                    if ch_items
                    else ""
                )

            title = snippet.get("title", item.get("snippet", {}).get("title", ""))
            published_at = _format_published_at(
                snippet.get("publishedAt", item.get("snippet", {}).get("publishedAt", ""))
            )
            url = video_url(video_id)

            writer.writerow(
                [
                    video_id,
                    title,
                    published_at,
                    url,
                    snippet.get("description", ""),
                    statistics.get("viewCount", ""),
                    statistics.get("likeCount", ""),
                    ch_id,
                    snippet.get("channelTitle", ""),
                    channel_url(ch_id) if ch_id else "",
                    channel_descriptions[ch_id],
                    0,
                ]
            )
            logger.info("Saving: %s - %s", title, url)
            time.sleep(1)

    return output_path


def resolve_period(args: list[str]) -> dict[str, str]:
    if not args:
        return today()
    first = args[0]
    if first == "last_month":
        return last_month()
    if first == "this_month":
        return this_month()
    if YEAR_MONTH_PATTERN.match(first):
        return specify_year_month(first)
    raise ValueError(
        f"Unknown argument {first!r}. Expected 'this_month', 'last_month', or 'YYYY-MM'."
    )


def main(args: list[str] | None = None) -> None:
    logger = get_logger()
    try:
        api_key = os.environ.get("YT_API_KEY")
        if not api_key:
            raise RuntimeError("Missing YT_API_KEY environment variable!")

        logger.info("Start saving video list...")
        period = resolve_period(sys.argv[1:] if args is None else args)
        youtube = build("youtube", "v3", developerKey=api_key)
        save_japanese_cm_videos(youtube, logger, period)
    except Exception:
        logger.exception("Oops! There is something wrong!")
        raise


if __name__ == "__main__":
    main()
