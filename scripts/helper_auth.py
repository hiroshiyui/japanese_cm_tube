#!/usr/bin/env python3
"""Shared YouTube OAuth 2.0 helper supporting headless refresh and local auth."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from urllib.parse import parse_qs, urlparse

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

REDIRECT_HOST = "127.0.0.1"
REDIRECT_PORT = 5566
REDIRECT_URI = f"http://{REDIRECT_HOST}:{REDIRECT_PORT}/"
TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
DEFAULT_TOKEN_PATH = ".yt_token.json"
SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]


def _require_client_env() -> tuple[str, str]:
    client_id = os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YT_CLIENT_SECRET")
    if not client_id:
        raise RuntimeError("Missing YT_CLIENT_ID environment variable!")
    if not client_secret:
        raise RuntimeError("Missing YT_CLIENT_SECRET environment variable!")
    return client_id, client_secret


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


def _save_credentials(credentials: Credentials, token_path: str) -> None:
    with open(token_path, mode="w", encoding="utf-8") as token_file:
        token_file.write(credentials.to_json())
    os.chmod(token_path, 0o600)


def run_interactive_auth(token_path: str = DEFAULT_TOKEN_PATH) -> Credentials:
    """Run local OAuth loopback flow and save offline credentials to token_path."""
    client_id, client_secret = _require_client_env()
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": AUTH_URI,
            "token_uri": TOKEN_URI,
            "redirect_uris": [REDIRECT_URI],
        }
    }
    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
    )
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )
    print(f"Visit this URL: {auth_url}")

    auth_code = _wait_for_auth_code()
    flow.fetch_token(code=auth_code)
    credentials = flow.credentials
    _save_credentials(credentials, token_path)
    return credentials


def get_youtube_credentials(
    token_path: str = DEFAULT_TOKEN_PATH,
    interactive: bool = False,
) -> Credentials:
    """Load YouTube OAuth credentials from env refresh token, token file, or interactive auth."""
    refresh_token = os.environ.get("YT_REFRESH_TOKEN")
    if refresh_token:
        client_id, client_secret = _require_client_env()
        credentials = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri=TOKEN_URI,
            client_id=client_id,
            client_secret=client_secret,
            scopes=SCOPES,
        )
        credentials.refresh(Request())
        return credentials

    if os.path.exists(token_path):
        credentials = Credentials.from_authorized_user_file(token_path, SCOPES)
        if not credentials.valid:
            if credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
                _save_credentials(credentials, token_path)
            elif interactive:
                return run_interactive_auth(token_path)
            else:
                raise RuntimeError(
                    f"Saved OAuth token in '{token_path}' is invalid and cannot be refreshed. "
                    "Run 'make auth_youtube' to re-authorize."
                )
        return credentials

    if interactive:
        return run_interactive_auth(token_path)

    raise RuntimeError(
        "No YouTube OAuth credentials found. Run 'make auth_youtube' once to save "
        f"'{token_path}', or set YT_REFRESH_TOKEN in the environment."
    )


if __name__ == "__main__":
    creds = run_interactive_auth()
    has_refresh = bool(creds.refresh_token)
    print(
        f"Saved OAuth credentials to {DEFAULT_TOKEN_PATH} "
        f"(refresh_token={'yes' if has_refresh else 'no'})."
    )
