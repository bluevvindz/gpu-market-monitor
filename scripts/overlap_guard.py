"""Fail a PR that deletes lines another change added to main in the last 24 hours.

Several threads change this repo in parallel. A merge conflict is caught by
git, but a later PR can quietly drop a line an earlier PR just added (a
resolved conflict, a stale copy of a file). This check lists every deleted
line that main gained in the last 24h. If the deletion is deliberate, say so
in the PR body with a line like:

    Overrides: <file or #PR> because <reason>

    python scripts/overlap_guard.py BASE_SHA HEAD_SHA   (PR_BODY in env)
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from collections import defaultdict

TRIVIAL = re.compile(r"^[\s{}()\[\],;:#*/\-]*$")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def changed_lines(diff: str, sign: str) -> dict[str, list[tuple[str, str]]]:
    """{file: [(commit, line)]} for lines starting with `sign` in a -U0 diff/log."""
    out: dict[str, list[tuple[str, str]]] = defaultdict(list)
    commit, path, in_hunk = "", None, False
    for raw in diff.splitlines():
        if raw.startswith("commit ") and len(raw) == 47:
            commit, in_hunk = raw[7:19], False
        elif raw.startswith("diff --git "):
            path, in_hunk = None, False
        elif not in_hunk and raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else path
        elif not in_hunk and raw.startswith("--- "):
            path = raw[6:] if raw.startswith("--- a/") else path
        elif raw.startswith("@@"):
            in_hunk = True
        elif in_hunk and path and raw.startswith(sign):
            line = raw[1:].strip()
            if len(line) > 3 and not TRIVIAL.match(line):
                out[path].append((commit, line))
    return out


def main(base: str, head: str) -> int:
    merge_base = git("merge-base", base, head).strip()
    deleted = changed_lines(git("diff", "-U0", f"{merge_base}..{head}"), "-")
    recent = changed_lines(git("log", "-p", "-U0", "--no-merges", "--format=commit %H",
                               "--since=24 hours ago", base), "+")
    body = os.environ.get("PR_BODY") or ""
    hits = []
    for path, lines in deleted.items():
        added = {line: commit for commit, line in recent.get(path, [])}
        for _, line in lines:
            if line in added:
                hits.append((path, added[line], line))
    if not hits:
        print("overlap guard: no deletions of lines added to main in the last 24h")
        return 0
    overridden = {p for p in {h[0] for h in hits} if re.search(rf"overrides:.*{re.escape(p)}", body, re.I)}
    blanket = re.search(r"overrides:\s*all\b", body, re.I)
    bad = [h for h in hits if not blanket and h[0] not in overridden]
    for path, commit, line in hits:
        mark = "ok (declared)" if (path, commit, line) not in bad else "UNDECLARED"
        print(f"{mark}: {path}: deletes a line added in {commit}: {line[:120]}")
    if bad:
        print("\nThis PR removes lines another change added to main in the last 24 hours. If that is "
              "deliberate, add 'Overrides: <file> because <reason>' to the PR body and tell the thread "
              "that owns the file. Otherwise update your branch from main and keep their lines.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
