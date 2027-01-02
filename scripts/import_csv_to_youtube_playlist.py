#!/usr/bin/env python3
"""Import videos from a CSV file into a YouTube playlist using OAuth 2.0."""

import csv
import glob
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import time
from urllib.parse import parse_qs, urlparse

from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

try:
    from .helper_logger import get_logger
    from .helper_youtube import NETWORK_ERRORS, describe_error, execute_request, is_quota_error
except ImportError:
    from helper_logger import get_logger
    from helper_youtube import NETWORK_ERRORS, describe_error, execute_request, is_quota_error

REQUIRED_ENV_VARS = ("YT_API_KEY", "YT_CLIENT_ID", "YT_CLIENT_SECRET")
REDIRECT_HOST = "127.0.0.1"
REDIRECT_PORT = 5566
REDIRECT_URI = f"http://{REDIRECT_HOST}:{REDIRECT_PORT}/"
SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]


def _check_env_vars() -> None:
    for env_var in REQUIRED_ENV_VARS:
        if not os.environ.get(env_var):
            raise RuntimeError(f"Missing {env_var} environment variable!")


def _wait_for_auth_code() -> str:
    result: dict[str, str | None] = {"code": None, "error": None}

    class OAuthCallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = parse_qs(urlparse(self.path).query)
            if "code" in query:
                result["code"] = query["code"][0]
                body = b"Got access token, you can safely close this browser tab now."
                status = 200
            elif "error" in query:
                result["error"] = query["error"][0]
                body = b"Authorization failed. You can close this browser tab now."
                status = 400
            else:
                body = b"Not found."
                status = 404

            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    with HTTPServer((REDIRECT_HOST, REDIRECT_PORT), OAuthCallbackHandler) as server:
        while result["code"] is None and result["error"] is None:
            server.handle_request()

    if result["error"]:
        raise RuntimeError(f"OAuth authorization error: {result['error']}")
    if not result["code"]:
        raise RuntimeError("Failed to retrieve OAuth authorization code.")
    return result["code"]


def _authorize() -> Flow:
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    client_config = {
        "installed": {
            "client_id": os.environ["YT_CLIENT_ID"],
            "client_secret": os.environ["YT_CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [REDIRECT_URI],
        }
    }
    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
    )
    auth_url, _ = flow.authorization_url(prompt="consent")
    print(f"Visit this URL: {auth_url}")

    auth_code = _wait_for_auth_code()
    flow.fetch_token(code=auth_code)
    return flow


def select_csv() -> list[dict[str, str]]:
    csv_files = sorted(glob.glob("*.csv"))
    if not csv_files:
        raise FileNotFoundError("No CSV files found in the current directory.")

    for index, csv_file in enumerate(csv_files):
        print(f"  {index}. {csv_file}")
    choice = int(input("Select a CSV file for importing: ").strip())

    with open(csv_files[choice], mode="r", encoding="utf-8", newline="") as csvfile:
        return list(csv.DictReader(csvfile))


def find_or_create_playlist(youtube, title: str) -> str:
    page_token: str | None = None
    while True:
        response = execute_request(
            youtube.playlists().list(
                part="snippet", mine=True, maxResults=50, pageToken=page_token
            )
        )
        for item in response.get("items", []):
            if item.get("snippet", {}).get("title") == title:
                return item["id"]
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    created = (
        youtube.playlists()
        .insert(part="snippet", body={"snippet": {"title": title}})
        .execute()
    )
    return created["id"]


def get_existing_video_ids(youtube, playlist_id: str) -> set[str]:
    video_ids: set[str] = set()
    page_token: str | None = None
    while True:
        response = execute_request(
            youtube.playlistItems().list(
                part="snippet",
                playlistId=playlist_id,
                maxResults=50,
                pageToken=page_token,
            )
        )
        for item in response.get("items", []):
            video_id = item.get("snippet", {}).get("resourceId", {}).get("videoId")
            if video_id:
                video_ids.add(video_id)
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    return video_ids


def main() -> None:
    logger = get_logger()
    try:
        _check_env_vars()
        logger.info("Start importing playlist...")

        flow = _authorize()
        youtube = build("youtube", "v3", credentials=flow.credentials)

        title = input("Enter title of playlist: ").strip()
        playlist_id = find_or_create_playlist(youtube, title)
        existing_video_ids = get_existing_video_ids(youtube, playlist_id)

        for row in select_csv():
            video_id = row["id"]
            if video_id in existing_video_ids:
                logger.info("Skip adding the existed video: '%s'", video_id)
                continue

            if int(row.get("be_excluded") or 0) != 0:
                logger.info("Skip excluded video: '%s'", video_id)
                continue

            logger.info("Adding '%s' to playlist...", video_id)
            request = youtube.playlistItems().insert(
                part="snippet",
                body={
                    "snippet": {
                        "playlistId": playlist_id,
                        "resourceId": {
                            "kind": "youtube#video",
                            "videoId": video_id,
                        },
                    }
                },
            )
            try:
                execute_request(request, logger, retry_temporary=False)
            except (HttpError, *NETWORK_ERRORS) as exc:
                if is_quota_error(exc):
                    message = "Daily quota reached; run this again after it resets to add the rest."
                    logger.warning(message)
                    print(message)
                    break
                logger.warning("Could not add '%s': %s", video_id, describe_error(exc))
                print(f"Could not add {video_id}: {describe_error(exc)}")
                continue
            existing_video_ids.add(video_id)
            time.sleep(1)
    except Exception:
        logger.exception("Oops! There is something wrong!")
        raise


if __name__ == "__main__":
    main()
