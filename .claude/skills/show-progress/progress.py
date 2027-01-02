#!/usr/bin/env python3
"""Print the state of a monthly run. Read-only: makes no YouTube API calls."""

import re
import sqlite3
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
LOG = ROOT / "japanese_cm_tube.log"
DB = ROOT / "data" / "state.db"
VIDEOS_PER_DAY = 190
LINE = re.compile(r"^\w, \[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+\]\s+\w+ -- : (.*)")


def main() -> int:
    month = sys.argv[1] if len(sys.argv) > 1 else None
    if month and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        print("Usage: progress.py [YYYY-MM]")
        return 2

    now = datetime.now().astimezone()
    # The API quota resets at midnight Pacific time.
    reset = now.astimezone(ZoneInfo("America/Los_Angeles")).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    next_reset = (reset + timedelta(days=1)).astimezone(now.tzinfo)

    # Read the log once: today's quota use, and the lines of the latest run.
    searches = added_today = 0
    latest_month, collecting, run = None, False, []
    text = LOG.read_text(encoding="utf-8", errors="replace") if LOG.exists() else ""
    when = None
    for raw in text.splitlines():
        match = LINE.match(raw)
        if match:
            when = datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S").astimezone()
        message = match[2] if match else raw
        start = re.match(r"Starting monthly CM pipeline for (\d{4}-\d\d)", message)
        if start:
            latest_month = start[1]
            collecting = month in (None, latest_month)
            if collecting:
                run = []
        if collecting:
            run.append((when, message))
        if match and when >= reset:
            pages = re.match(r"Search window .*?: (\d+) page\(s\)", message)
            searches += int(pages[1]) if pages else 0
            added_today += message.startswith("Added '")

    month = month or latest_month
    if not month:
        previous = datetime.now(ZoneInfo("Asia/Tokyo")).replace(day=1) - timedelta(days=1)
        month = previous.strftime("%Y-%m")

    running = subprocess.run(
        ["pgrep", "-f", r"^\S*python\S* \S*monthly_cm_pipeline\.py"], stdout=subprocess.DEVNULL
    ).returncode == 0 and month == latest_month
    messages = [m for _, m in run]
    summary = next((m for m in messages if m.startswith("Month: ")), None)
    saved = any(m.startswith("Saved monthly CSV") for m in messages)
    print(f"Now: {now:%Y-%m-%d %H:%M:%S}")
    print(f"Month: {month}")
    print(f"Pipeline for this month: {'running' if running else 'not running'}")
    if run:
        print(f"Last logged run: started {run[0][0]:%Y-%m-%d %H:%M:%S}, last line {run[-1][0]:%H:%M:%S}")
        if not saved:
            stage = "judging" if any(m.startswith("Stage 2") for m in messages) else "searching"
        else:
            stage = "adding videos or writing reports"
        if any("Monthly CM pipeline failed!" in m for m in messages):
            quota = any("quotaExceeded" in m for m in messages)
            stage = f"stopped while {stage}: " + ("daily quota reached" if quota else "ERROR, see the log")
        elif summary:
            stage = "finished"
        elif not running:
            stage = f"ended unexpectedly while {stage}"
        print(f"Stage: {stage}")
        for m in messages:
            if unfinished := re.match(r"Search quota used up: (\d+) window", m):
                print(f"Search incomplete: {unfinished[1]} window(s) left for after the next quota reset")
            if m.startswith(("Adding stopped:", "Judging stopped:")):
                print(m)
        refused = sum(m.startswith("Could not add '") for m in messages)
        not_judged = sum(m.startswith("Video ") and " not judged: " in m for m in messages)
        if refused or not_judged:
            print(f"Problems: {refused} video(s) could not be added, {not_judged} failed in the LLM")
        for m in messages:
            if m.startswith("Stage "):
                print(f"  {m}")
        if summary:
            print(f"  {summary}")
        added_in_run = sum(m.startswith("Added '") for m in messages)
        print(f"  Added in this run: {added_in_run}")

    if DB.exists():
        db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        jst = "substr(datetime(replace(published_at,' UTC',''),'+9 hours'),1,7)"
        counts = {d: (n, p) for d, n, p in db.execute(
            f"SELECT decision, count(*), count(playlist_id) FROM videos WHERE {jst}=? GROUP BY 1", (month,)
        )}
        if run:
            since = run[0][0].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            print("Judged since that run started: " + str(db.execute(
                f"SELECT count(*) FROM videos WHERE {jst}=? AND evaluated_at>=?", (month, since)
            ).fetchone()[0]))
        print("Verdicts: " + (", ".join(f"{d} {n}" for d, (n, _) in counts.items()) or "none"))
        approved, added = counts.get("approved", (0, 0))
        left = approved - added
        print(f"In playlist: {added} of {approved} approved, {left} left"
              f" (about {-(-left // VIDEOS_PER_DAY)} full daily quota(s) of {VIDEOS_PER_DAY})")
        last = db.execute(
            f"SELECT max(published_at) FROM videos WHERE {jst}=? AND playlist_id IS NOT NULL", (month,)
        ).fetchone()[0]
        if last:
            print(f"Playlist reaches: videos published up to {last}")
    print(f"Quota since last reset: {searches} of 100 searches, {added_today} videos added")
    print(f"Next quota reset: {next_reset:%Y-%m-%d %H:%M %Z}")
    try:
        urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=2)
        print("Local LLM server: running")
    except OSError:
        print("Local LLM server: not running")
    git = subprocess.run(["git", "-C", str(ROOT), "status", "-sb"], capture_output=True, text=True)
    print("Git:\n" + git.stdout.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
