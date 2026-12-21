---
name: docs-engineering
description: >-
  Reviews and updates known project documentation (README.md, docs/notes.md, and
  any other docs/**/*.md files) so they stay accurate, consistent, and aligned
  with the current codebase. Use when the user invokes /docs-engineering or asks
  to audit, refresh, or consolidate project documentation.
---

# Docs Engineering

Review and update the project's documentation against the actual repository
state so setup instructions, workflows, references, and design notes remain
accurate and concise.

## Known Documents

- `README.md` — project purpose, setup, configuration, and day-to-day usage.
- `docs/notes.md` — design思路, research notes, filtering strategy, and citations.
- Any additional `*.md` files discovered under `docs/` or repository root
  (excluding `.claude/`, `virtualenv/`, and `.git/`).

## Steps

1. **Discover docs and ground truth**
   - List documentation files (`find . -maxdepth 3 -name "*.md" -not -path '*/.git/*' -not -path '*/virtualenv/*' -not -path '*/.claude/*'`).
   - Read every known document alongside the current source of truth:
     `Makefile`, `requirements.txt`, `.env_yt_api.example`, `data/*.json`,
     `scripts/*.py`, and recent commits (`git log -n 10 --oneline`).

2. **Audit documentation**
   - **Accuracy**: flag stale commands, removed files/runtimes (e.g., legacy Ruby
     or obsolete scripts), renamed targets, outdated API parameters, or wrong
     default values.
   - **Completeness**: check whether current setup steps (`./virtualenv`,
     `requirements.txt`, `.env_yt_api`, `make auth_youtube`), pipeline stages,
     cost guardrails, Markdown/CSV output options, and key `Makefile` targets
     are clearly covered.
   - **Consolidation**: identify duplicate or standalone scratch docs that
     should be merged into `docs/notes.md` (flag before deleting if intent is
     unclear).
   - **Formatting & links**: check relative links, escaped export artifacts
     (e.g., stray `\` or redundant `>` blockquotes), headings, tables, and
     `.editorconfig` conventions (`*.md`: UTF-8, LF, 4-space indent, trailing
     newline).

3. **Update documents carefully**
   - Keep `README.md` focused on why the project exists, setup, and practical
     usage; keep `docs/notes.md` focused on architecture rationale, research,
     and references.
   - Match the existing language and tone of each document (preserve Traditional
     Chinese where already used; avoid unnecessary rewrites of accurate prose).
   - Document only verified behavior from the codebase—never invent features,
     flags, schedules, or credentials.
   - Check docstrings or comments in `scripts/` if a doc file is moved or merged.

4. **Verify changes**
   - Confirm every file path, `Makefile` target, CLI flag, and env var name
     mentioned in the docs actually exists in the repository.
   - Review `git status` and `git diff` to verify clean Markdown formatting,
     zero secrets, and no unintended edits outside documentation.

5. **Report results**
   - Summarize each file reviewed/updated (with clickable links), stale items
     corrected, gaps filled, and any open questions needing user input (for
     example, missing usage details or consolidation candidates).
   - Leave committing to the user (or suggest `/commit-and-push` when ready).
