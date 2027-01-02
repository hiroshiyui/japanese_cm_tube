#!/usr/bin/env python3
"""State persistence and channel allowlist/denylist helpers for the CM pipeline."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import glob
import json
import os
import sqlite3
from typing import Any, Iterator

DEFAULT_STATE_DB = "data/state.db"
DEFAULT_ALLOWLIST_PATH = "data/channel_allowlist.json"
DEFAULT_DENYLIST_PATH = "data/channel_denylist.json"
BACKUPS_TO_KEEP = 7


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_channel_list(path: str) -> set[str]:
    """Load channel IDs from a JSON list of strings or {channel_id: ...} objects."""
    if not os.path.exists(path):
        return set()
    with open(path, mode="r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError(f"Channel list in '{path}' must be a JSON array.")

    channel_ids: set[str] = set()
    for entry in data:
        if isinstance(entry, str) and entry.strip():
            channel_ids.add(entry.strip())
        elif isinstance(entry, dict):
            ch_id = str(entry.get("channel_id", "")).strip()
            if ch_id:
                channel_ids.add(ch_id)
    return channel_ids


def append_channel_list_entry(
    path: str,
    channel_id: str,
    name: str = "",
    note: str = "",
) -> bool:
    """Append a channel entry to a JSON channel list if not already present."""
    existing: list[Any] = []
    if os.path.exists(path):
        with open(path, mode="r", encoding="utf-8") as handle:
            existing = json.load(handle)
        if not isinstance(existing, list):
            raise ValueError(f"Channel list in '{path}' must be a JSON array.")

    existing_ids = load_channel_list(path)
    if channel_id in existing_ids:
        return False

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    existing.append(
        {
            "channel_id": channel_id,
            "name": name,
            "note": note,
            "added_at": _utc_now_iso(),
        }
    )
    with open(path, mode="w", encoding="utf-8") as handle:
        json.dump(existing, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return True


class AlreadyRunningError(RuntimeError):
    """Another pipeline run is using the same state database."""


@contextmanager
def single_run_lock(db_path: str = DEFAULT_STATE_DB) -> Iterator[None]:
    """Allow one pipeline run at a time. The system releases the lock if the run dies."""
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    with open(f"{db_path}.lock", mode="w", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunningError(
                "Another pipeline run is still active; wait until it has finished."
            ) from None
        yield


def backup_state(db_path: str = DEFAULT_STATE_DB, keep: int = BACKUPS_TO_KEEP) -> str:
    """Copy the state database to backups/, once a day, and keep the newest copies.

    Returns the path of the new copy, or "" if none was needed.
    """
    if not os.path.exists(db_path):
        return ""
    folder = os.path.join(os.path.dirname(db_path), "backups")
    stem = os.path.splitext(os.path.basename(db_path))[0]
    path = os.path.join(folder, f"{stem}-{datetime.now():%Y-%m-%d}.db")
    if os.path.exists(path):
        return ""
    os.makedirs(folder, exist_ok=True)
    unfinished = f"{path}.tmp"
    if os.path.exists(unfinished):
        os.remove(unfinished)
    with closing(sqlite3.connect(db_path)) as source, closing(sqlite3.connect(unfinished)) as copy:
        source.backup(copy)
    os.replace(unfinished, path)
    dated = f"{glob.escape(os.path.join(folder, stem))}-[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].db"
    for old in sorted(glob.glob(dated))[:-keep]:
        os.remove(old)
    return path


class PipelineState:
    """SQLite state store for incremental deduplication and playlist tracking."""

    def __init__(self, db_path: str = DEFAULT_STATE_DB) -> None:
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS videos (
                video_id TEXT PRIMARY KEY,
                channel_id TEXT,
                title TEXT,
                published_at TEXT,
                duration_seconds INTEGER,
                decision TEXT,
                confidence REAL,
                source TEXT,
                is_jp_brand_official INTEGER,
                is_reupload_or_compilation INTEGER,
                reason TEXT,
                playlist_id TEXT,
                added_to_playlist_at TEXT,
                evaluated_at TEXT
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS search_windows (
                query TEXT,
                window_start TEXT,
                window_end TEXT,
                max_pages INTEGER,
                truncated INTEGER,
                video_ids TEXT,
                fetched_at TEXT,
                PRIMARY KEY (query, window_start, window_end)
            )
            """
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS playlists (title TEXT PRIMARY KEY, playlist_id TEXT)"
        )
        self.conn.commit()

    def get_playlist_id(self, title: str) -> str | None:
        """Return the ID of the playlist created for this title, even if it was renamed since."""
        row = self.conn.execute(
            "SELECT playlist_id FROM playlists WHERE title = ?", (title,)
        ).fetchone()
        return row[0] if row else None

    def save_playlist_id(self, title: str, playlist_id: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO playlists VALUES (?, ?)", (title, playlist_id))
        self.conn.commit()

    def get_search_window(
        self, query: str, window_start: str, window_end: str, max_pages: int, fetched_since: str
    ) -> tuple[list[str], bool] | None:
        """Return (video IDs, whether results were cut off) of a saved search, or None.

        A search that was cut off at a lower page limit than max_pages does not count.
        """
        row = self.conn.execute(
            "SELECT video_ids, truncated FROM search_windows"
            " WHERE query = ? AND window_start = ? AND window_end = ? AND fetched_at >= ?"
            " AND (truncated = 0 OR max_pages >= ?)",
            (query, window_start, window_end, fetched_since, max_pages),
        ).fetchone()
        return (json.loads(row[0]), bool(row[1])) if row else None

    def save_search_window(
        self,
        query: str,
        window_start: str,
        window_end: str,
        max_pages: int,
        truncated: bool,
        video_ids: list[str],
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO search_windows VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                query,
                window_start,
                window_end,
                max_pages,
                int(truncated),
                json.dumps(video_ids),
                _utc_now_iso(),
            ),
        )
        self.conn.commit()

    def get_approved_video_ids(self, published_from: str, published_before: str) -> list[str]:
        """Return IDs approved in earlier runs and published in the given range.

        Bounds use the stored format, "YYYY-MM-DD HH:MM:SS UTC", which sorts by time.
        """
        rows = self.conn.execute(
            "SELECT video_id FROM videos WHERE decision = 'approved'"
            " AND published_at >= ? AND published_at < ? ORDER BY published_at",
            (published_from, published_before),
        )
        return [row[0] for row in rows]

    def get_video(self, video_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM videos WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return dict(row) if row else None

    def upsert_video(self, record: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO videos (
                video_id,
                channel_id,
                title,
                published_at,
                duration_seconds,
                decision,
                confidence,
                source,
                is_jp_brand_official,
                is_reupload_or_compilation,
                reason,
                evaluated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                title = excluded.title,
                published_at = excluded.published_at,
                duration_seconds = excluded.duration_seconds,
                decision = excluded.decision,
                confidence = excluded.confidence,
                source = excluded.source,
                is_jp_brand_official = excluded.is_jp_brand_official,
                is_reupload_or_compilation = excluded.is_reupload_or_compilation,
                reason = excluded.reason,
                evaluated_at = excluded.evaluated_at
            """,
            (
                record["video_id"],
                record.get("channel_id", ""),
                record.get("title", ""),
                record.get("published_at", ""),
                record.get("duration_seconds"),
                record.get("decision", ""),
                record.get("confidence"),
                record.get("source", ""),
                (
                    int(bool(record["is_jp_brand_official"]))
                    if record.get("is_jp_brand_official") is not None
                    else None
                ),
                (
                    int(bool(record["is_reupload_or_compilation"]))
                    if record.get("is_reupload_or_compilation") is not None
                    else None
                ),
                record.get("reason", ""),
                record.get("evaluated_at") or _utc_now_iso(),
            ),
        )
        self.conn.commit()

    def mark_added_to_playlist(self, video_id: str, playlist_id: str) -> None:
        self.conn.execute(
            """
            UPDATE videos
            SET playlist_id = ?, added_to_playlist_at = ?
            WHERE video_id = ?
            """,
            (playlist_id, _utc_now_iso(), video_id),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "PipelineState":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
