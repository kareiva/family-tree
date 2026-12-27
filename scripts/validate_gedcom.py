#!/usr/bin/env python3
"""Check GEDCOM 5.5.1 files for structural problems.

Usage: python scripts/validate_gedcom.py FILE [FILE ...]

Errors (exit status 1): unreadable encoding, mixed line endings, malformed lines,
level jumps, missing HEAD/TRLR, duplicate or dangling cross-references, pointers to
the wrong record type, and family links that are not reciprocal.

Warnings (do not fail the run): lines over 255 characters and dates that look
impossible (death before birth, a child born before a parent). They are printed as
GitHub annotations when run in Actions.
"""
import re
import sys
from collections import defaultdict

LINE = re.compile(r"^(\d+) (?:(@[^@\s]+@) )?([A-Za-z0-9_]+)(?: (.*))?$")
POINTER = re.compile(r"^@[A-Za-z0-9_:\-]+@$")
YEAR = re.compile(r"(?<!\d)(\d{3,4})(?!\d)")
EXPECTED_TYPE = {
    "FAMC": "FAM", "FAMS": "FAM",
    "HUSB": "INDI", "WIFE": "INDI", "CHIL": "INDI",
}


class Report:
    def __init__(self, path):
        self.path = path
        self.errors = 0
        self.warnings = 0

    def _emit(self, level, line, msg):
        loc = f",line={line}" if line else ""
        print(f"::{level} file={self.path}{loc}::{msg}")

    def error(self, line, msg):
        self.errors += 1
        self._emit("error", line, msg)

    def warn(self, line, msg):
        self.warnings += 1
        self._emit("warning", line, msg)


def year_of(value):
    """First plausible year in a date value, or None."""
    if not value:
        return None
    m = YEAR.search(value)
    return int(m.group(1)) if m else None


def validate(path):
    rep = Report(path)
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        rep.error(0, f"cannot read as UTF-8: {exc}")
        return rep

    crlf, bare_lf = data.count(b"\r\n"), data.count(b"\n") - data.count(b"\r\n")
    if crlf and bare_lf:
        rep.error(0, f"mixed line endings ({crlf} CRLF, {bare_lf} LF)")
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()

    records = []          # (xref, tag, first line no, [(lineno, level, tag, value)])
    prev_level = -1
    cur = None
    for no, raw in enumerate(lines, 1):
        if not raw.strip():
            rep.error(no, "blank line")
            continue
        if len(raw) > 255:
            rep.warn(no, f"line is {len(raw)} characters; GEDCOM allows 255")
        m = LINE.match(raw)
        if not m:
            rep.error(no, f"malformed line: {raw[:60]!r}")
            continue
        level, xref, tag, value = int(m.group(1)), m.group(2), m.group(3), m.group(4)
        if level > prev_level + 1:
            rep.error(no, f"level {level} follows level {prev_level}")
        prev_level = level
        if level == 0:
            if xref is None and tag not in ("HEAD", "TRLR"):
                rep.error(no, f"level 0 {tag} record has no cross-reference id")
            cur = [xref, tag, no, []]
            records.append(cur)
        else:
            if xref:
                rep.error(no, "cross-reference id on a non-zero level line")
            if cur is None:
                rep.error(no, "line before HEAD")
                continue
            cur[3].append((no, level, tag, value))

    if not records or records[0][1] != "HEAD":
        rep.error(1, "file does not start with 0 HEAD")
    if not records or records[-1][1] != "TRLR":
        rep.error(len(lines), "file does not end with 0 TRLR")
    else:
        head = records[0][3] if records and records[0][1] == "HEAD" else []
        tags = {(lv, t, v) for _, lv, t, v in head}
        if not any(t == "CHAR" for _, t, _ in tags):
            rep.error(records[0][2], "HEAD has no CHAR")
        if not any(t == "VERS" and v and v.startswith("5.5") for lv, t, v in tags):
            rep.warn(records[0][2], "HEAD does not declare GEDCOM 5.5.x")

    by_id = {}
    for xref, tag, no, _ in records:
        if xref is None:
            continue
        if xref in by_id:
            rep.error(no, f"duplicate cross-reference id {xref}")
        else:
            by_id[xref] = (tag, no)

    # pointers
    fam_members = defaultdict(lambda: {"HUSB": set(), "WIFE": set(), "CHIL": set()})
    indi_links = defaultdict(lambda: {"FAMS": set(), "FAMC": set()})
    for xref, tag, no, body in records:
        for lno, level, t, value in body:
            if value is None or not POINTER.match(value):
                continue
            if value not in by_id:
                rep.error(lno, f"{t} points to {value}, which does not exist")
                continue
            want = EXPECTED_TYPE.get(t)
            if want and by_id[value][0] != want:
                rep.error(lno, f"{t} points to {value}, a {by_id[value][0]} record (expected {want})")
            if t == "SOUR" and by_id[value][0] != "SOUR":
                rep.error(lno, f"SOUR points to {value}, a {by_id[value][0]} record")
            if level == 1 and tag == "FAM" and t in ("HUSB", "WIFE", "CHIL"):
                fam_members[xref][t].add(value)
            if level == 1 and tag == "INDI" and t in ("FAMS", "FAMC"):
                indi_links[xref][t].add(value)

    for fam, mem in fam_members.items():
        for role, key in (("HUSB", "FAMS"), ("WIFE", "FAMS"), ("CHIL", "FAMC")):
            for person in mem[role]:
                if by_id.get(person, ("",))[0] == "INDI" and fam not in indi_links[person][key]:
                    rep.error(by_id[fam][1], f"{fam} lists {person} as {role}, but that person has no {key} {fam}")
    for person, links in indi_links.items():
        for key, role_set in (("FAMS", ("HUSB", "WIFE")), ("FAMC", ("CHIL",))):
            for fam in links[key]:
                if by_id.get(fam, ("",))[0] != "FAM":
                    continue
                if not any(person in fam_members[fam][r] for r in role_set):
                    rep.error(by_id[person][1], f"{person} has {key} {fam}, but the family does not list them")

    # plausibility warnings from years only
    births, deaths = {}, {}
    for xref, tag, no, body in records:
        if tag != "INDI":
            continue
        cur_ev = None
        for lno, level, t, value in body:
            if level == 1:
                cur_ev = t
            elif level == 2 and t == "DATE" and cur_ev in ("BIRT", "DEAT"):
                y = year_of(value)
                if y:
                    (births if cur_ev == "BIRT" else deaths).setdefault(xref, (y, lno))
    for xref, (dy, lno) in deaths.items():
        if xref in births and dy < births[xref][0]:
            rep.warn(lno, f"{xref} has a death year ({dy}) before the birth year ({births[xref][0]})")
    for fam, mem in fam_members.items():
        for child in mem["CHIL"]:
            for parent in mem["HUSB"] | mem["WIFE"]:
                if child in births and parent in births and births[child][0] < births[parent][0]:
                    rep.warn(births[child][1], f"{child} (born {births[child][0]}) is born before parent {parent} ({births[parent][0]})")

    people = sum(1 for r in records if r[1] == "INDI")
    fams = sum(1 for r in records if r[1] == "FAM")
    sources = sum(1 for r in records if r[1] == "SOUR")
    print(f"{path}: {people} people, {fams} families, {sources} sources; "
          f"{rep.errors} errors, {rep.warnings} warnings")
    return rep


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    failed = False
    for path in argv[1:]:
        if validate(path).errors:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
