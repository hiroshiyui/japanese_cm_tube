---
name: show-progress
description: >-
  Shows a short summary of the current progress: the monthly pipeline run, the
  playlist, the daily YouTube quota, and uncommitted work. Read-only. Use when
  the user invokes /show-progress or asks for a summary of the current progress.
argument-hint: "[YYYY-MM]"
---

# Show Progress

Summarize where the work stands. This skill only reads: do not start, stop, or
fix anything, and do not call the YouTube API, which would use up quota.

## Steps

1. **Collect the facts** with the bundled script. Pass the month if the user gave
   one; without it, the script uses the month of the latest logged run:

   ```bash
   ./virtualenv/bin/python .claude/skills/show-progress/progress.py [YYYY-MM]
   ```

   Do not print raw lines from `japanese_cm_tube.log`; errors in it can contain
   the API key.

2. **Write the summary**
   - Start with one sentence that says what is happening now, or what the last
     run ended with.
   - Then a small table: search, judging, playlist (added of approved), LLM
     server, and project (uncommitted or unpushed work, if any).
   - Compare with the previous summary in this conversation if there is one.
   - `daily quota reached` is expected for a busy month, not a failure. For
     `ERROR` or `ended unexpectedly`, say so first and offer to look into it.
   - The script cannot tell how many videos are still waiting to be judged, so
     do not estimate a finish time for that stage.

3. **Say what comes next**: whether the user has to do anything, and the exact
   command and time if so, such as `/publish 2026-11` after the next quota reset.
