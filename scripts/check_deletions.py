#!/usr/bin/env python3
"""Fail a pull request that removes GEDCOM lines without declaring it.

Usage: python scripts/check_deletions.py BASE_SHA [HEAD_SHA]

Counts the lines each changed .ged file loses between BASE_SHA and HEAD_SHA
(default HEAD). If any file loses lines, the pull request description (read from the
PR_BODY environment variable) must have a "Deleted" section that is not just "None"
and that names the sources which invalidated the data. See CONTRIBUTING-style rules
in RESEARCH.md ("How changes are made").
"""
import os
import re
import subprocess
import sys


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def removed_lines(base, head):
    out = {}
    for row in git("diff", "--numstat", base, head, "--", "*.ged").splitlines():
        added, removed, name = row.split("\t", 2)
        if removed != "-" and int(removed) > 0:
            out[name] = (int(added), int(removed))
    return out


def deleted_section(body):
    m = re.search(r"^#{1,4}\s*Deleted[^\n]*\n(.*?)(?=^#{1,4}\s|\Z)", body or "", re.S | re.M | re.I)
    return m.group(1).strip() if m else None


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    base = argv[1]
    head = argv[2] if len(argv) > 2 else "HEAD"
    removed = removed_lines(base, head)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")

    def say(text):
        print(text)
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(text + "\n")

    if not removed:
        say("No GEDCOM lines removed.")
        return 0

    say("### GEDCOM lines removed")
    for name, (added, gone) in removed.items():
        say(f"- `{name}`: {gone} removed, {added} added")

    section = deleted_section(os.environ.get("PR_BODY", ""))
    meaningful = bool(section) and not re.fullmatch(r"(none|n/?a|nothing)\.?", section.strip(), re.I)
    if not meaningful:
        print("::error::This pull request removes GEDCOM lines. Its description needs a "
              "'## Deleted' section that says what is deleted and which sources invalidated it "
              "(not 'None').")
        return 1
    say("The description has a Deleted section. A reviewer should check that it lists every removal "
        "and cites a source for each.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
