---
name: commit-and-push
description: >-
  Groups uncommitted repository changes by logical topic, commits each topic
  separately with a clear message, and pushes to the remote branch. Use when
  the user invokes /commit-and-push or asks to commit and push changes by topic.
---

# Commit and Push by Topic

Organize working tree changes into cohesive, topic-based commits and push them
to the current remote branch.

## Steps

1. **Inspect repository state**
   - Run `git status`, `git diff`, `git diff --cached`, `git branch --show-current`,
     and `git log -n 10 --oneline`.
   - Check untracked files to verify whether they belong in the repository or
     should remain ignored/untracked.
   - If there are no uncommitted changes, check `git status -sb` for unpushed
     commits before deciding whether to push or stop.

2. **Exclude sensitive or unintended files**
   - Never stage secrets or local environment files (e.g. `.env_yt_api`, tokens,
     credentials), generated outputs (e.g. `*.csv` outside `archives/`, `*.log`),
     caches (`__pycache__/`), or virtual environments (`virtualenv/`).
   - If such a file appears untracked or modified, leave it out and flag it to
     the user.

3. **Group changes by topic**
   - Partition modified, deleted, and untracked files into coherent logical
     topics (for example: runtime code, dependencies, build/config, docs, or
     agent customizations).
   - Order commits so dependencies or foundational changes come first and each
     commit leaves the repository in a clean, sensible state.
   - Keep each commit focused on one topic; if a single file contains changes
     for multiple topics, split hunks carefully. Interactive `git add -p` is not
     available in Claude Code; write the topic's hunks to a patch file and stage
     them with `git apply --cached <patch>`.

4. **Commit each topic**
   - Stage only the files/hunks belonging to the current topic (`git add` /
     `git rm` for deletions).
   - Confirm the staged set with `git diff --cached --stat`.
   - Commit with a concise, imperative subject line matching the repo's history
     style (add a brief body when the rationale is non-obvious).
   - Repeat until all intended topics are committed.

5. **Verify before pushing**
   - Run `git status` and `git log --oneline -n <count>` to confirm the working
     tree has only intentionally excluded files (or is clean) and each commit
     looks right.

6. **Push to remote**
   - Push the current branch with `git push` (or `git push -u <remote> <branch>`
     if no upstream tracking branch is configured).
   - Never force-push unless the user explicitly asks.
   - If the push is rejected (e.g. remote ahead, auth failure, or network
     restriction), stop and report the exact error without rewriting history.

7. **Report results**
   - Summarize each commit created (short SHA, subject line, and key files),
     any files intentionally left uncommitted, and the push status.
