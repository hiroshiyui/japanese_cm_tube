---
name: publish
description: >-
  Runs the full monthly CM pipeline and creates or updates the private YouTube
  playlist with the approved videos. Use when the user invokes /publish.
argument-hint: "[YYYY-MM] [dry-run]"
disable-model-invocation: true
---

# Publish the Monthly Playlist

Run the monthly pipeline end to end: search, classify with the local LLM, write
the reports, and add approved videos to the private YouTube playlist.

Arguments: `$ARGUMENTS`

- `YYYY-MM` — target month. Without it, the pipeline uses the previous calendar
  month in Japan time.
- `dry-run` — do everything except creating or changing the playlist.

Invoking this skill authorizes one pipeline run for one month. If an argument is
anything else, ask what was meant instead of guessing.

## Steps

1. **Check the prerequisites** (never print the contents of `.env_yt_api` or
   `.yt_token.json`)
   - Confirm `.env_yt_api` and `config.toml` exist, and note any options in
     `config.toml` that differ from the defaults, such as `skip_ai`.
   - Unless this is a dry run, confirm the YouTube login works now. The pipeline
     needs it only at the very end, after a possibly hour-long run:

     ```bash
     ( export $(cat .env_yt_api | xargs) && ./virtualenv/bin/python -c "import sys; sys.path.insert(0, 'scripts'); from helper_auth import get_youtube_credentials as g; g(); print('YouTube login OK')" ) 2>&1 | tail -n 1
     ```

     If it fails, stop and ask the user to run `! make auth_youtube`.
   - A busy month can need more than the 100 daily searches (December 2026: an
     estimated 150-180 with 1-day windows). Finished search windows are saved for 7 days, so the next run
     continues with the rest. The quota
     resets at midnight US Pacific time; get that moment in local time with
     `date -d 'TZ="America/Los_Angeles" today 00:00'`. Add up the `page(s)`
     numbers of later `Search window` lines in `japanese_cm_tube.log`. If hardly
     any searches seem to be left, say so: the run can still judge and add the
     videos already found, but the search continues only after the reset.

2. **Make sure the local LLM is running** (skip this if `skip_ai = true`)
   - Check `curl -sf http://127.0.0.1:8080/health`, or the `LLM_BASE_URL` host if
     the user has changed it.
   - If it is not running, start `make start_llm_server` as a background task and
     wait until the health check succeeds. Remember that you started it.

3. **Run the pipeline** as a background task, since it can take over an hour.
   Keep the `sed` filter, because error messages can contain the API key:

   ```bash
   set -o pipefail; make <target> 2>&1 | sed -E 's/key=[^& "]+/key=REDACTED/g'
   ```

   | Request | `<target>` |
   | :--- | :--- |
   | Previous month | `run_monthly_pipeline` |
   | Specific month | `run_year_month_pipeline YEAR=YYYY MONTH=MM` |
   | Previous month, dry run | `run_monthly_pipeline_dry_run` |

   For a dry run of a specific month, replace `make <target>` with:

   ```bash
   ( export $(cat .env_yt_api | xargs) && ./virtualenv/bin/python scripts/monthly_cm_pipeline.py --month YYYY-MM --dry-run )
   ```

   Tell the user it has started.

   If you started the LLM server in step 2, stop it as soon as judging is over,
   since it holds about 8 GB of VRAM and the rest of the run does not use it.
   Right after starting the pipeline, run this as a second background task:

   ```bash
   start=$(date '+%F %T'); sleep 5
   while pgrep -f '[m]onthly_cm_pipeline.py' >/dev/null; do
     awk -v s="$start" -F'[][]' '/Saved monthly CSV/ && $2 >= s {f=1} END {exit !f}' japanese_cm_tube.log && { echo "judging finished"; exit 0; }
     sleep 5
   done; echo "pipeline ended"
   ```

   When it completes, with either message, stop the server's background task.
   Then wait for the pipeline's own completion notice.

4. **Handle problems**
   - **Quota exceeded**: the pipeline stops searching or adding, still writes its
     reports, and ends normally. Do not run it again the same day. Running
     `/publish` again for the same month after the reset continues where it stopped.
   - Hitting the quota while adding videos is expected for a busy month: only
     about 190 videos fit in a day. Get the progress with the query below, then
     tell the user how many are left, about how many more days that takes, and
     the exact command to run after the next reset, such as `/publish 2026-11`.

     ```bash
     sqlite3 "file:data/state.db?mode=ro" "select count(*) approved, count(playlist_id) added from videos where decision='approved' and substr(datetime(replace(published_at,' UTC',''),'+9 hours'),1,7)='YYYY-MM'"
     ```
   - **`Not judged` above `0`**: either the run reached `max_ai_calls`, or the LLM
     failed (`Judging stopped` or `not judged` in the log). The next run judges
     those videos; if the LLM failed, find out why before running again.
   - **`failed` above `0`**: YouTube refused those videos. The next run tries them
     again. If the same video keeps failing, tell the user its link and the reason
     from the `Could not add` line in the log.
   - **Another run is still active**: do not stop it. Check `/show-progress`.
   - **Other errors**: report the exact message with keys removed. Do not delete
     `data/state.db`, change `config.toml`, or modify code to get past an error.

5. **Clean up**: if you started the LLM server in step 2 and it is still running,
   stop it now. Never stop a server that was already running; the user may be
   using it for something else.

6. **Report results**
   - Whether the month is complete or needs more runs on later days.
   - Month, playlist title and link, videos added and already present, and the
     approved, review, and rejected counts, all from the pipeline's summary line.
   - If `Unfinished windows` is above `0`, the daily searches ran out. The month is
     not complete: give the command and time for the next run.
   - Warn if `Truncated windows` is above `0`: some videos were missed, and a
     smaller `window_days` in `config.toml` fixes it.
   - Give the command to check the result:
     `make preview_markdown MD=outputs/japanese_cm_YYYY-MM.md`. The local LLM is
     nearly always fully confident, so suggest looking through the approved list.
   - Do not commit anything; `outputs/` and `data/state.db` are not tracked.
