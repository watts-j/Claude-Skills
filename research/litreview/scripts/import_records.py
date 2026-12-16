#!/usr/bin/env python3
"""
import_records.py - turn RIS or BibTeX exports into the source scorer's input file.

Reads one or more exports from a database (EBSCO, ScienceDirect, Gale, Web of Science, Scopus,
PubMed), a reference manager (Zotero) or a connector, removes duplicates by DOI (or, without a
DOI, by normalised title and year), and writes the "sources" file that source_quality_scorer.py
reads. Only what the export holds is copied: title, year, authors, venue, DOI, URL. The quality
fields (peer review, method, sample, relevance ...) are left out, so the scorer reports them as
"not recorded" until the user or the extraction step (extraction_check.py) fills them in.

Offline: it reads files only. It never queries a database.

Usage:
    python3 import_records.py ebsco_export.ris
    python3 import_records.py wos.ris --add sciencedirect.bib --add gale.ris --format json --output sources.json

The JSON output (--format json) is itself a valid input for source_quality_scorer.py.
Format is detected from the content: RIS lines start "TY  - "; BibTeX entries start "@".

Exit codes: 0 every record has a title and a year, 1 findings (records without a title or year,
entries that could not be parsed), 2 unusable input (missing or empty file, unknown format).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from litreview_io import BadInput, emit, input_path, make_parser, read_failed, run

RIS_TAG = re.compile(r"^([A-Z][A-Z0-9])  -(?: (.*))?$")
YEAR = re.compile(r"(1[5-9]\d\d|20\d\d)")
DOI = re.compile(r"10\.\d{4,9}/\S+", re.I)


def clean_doi(v: str) -> str:
    m = DOI.search(v or "")
    return m.group(0).rstrip(".,;").lower() if m else ""


def parse_ris(text: str, origin: str) -> tuple[list[dict[str, Any]], list[str]]:
    records, bad, cur = [], [], None
    for n, line in enumerate(text.splitlines(), 1):
        line = line.rstrip("\r").lstrip("﻿")
        m = RIS_TAG.match(line)
        if not m:
            continue
        tag, val = m.group(1), (m.group(2) or "").strip()
        if tag == "TY":
            cur = {"origin": origin, "authors": []}
        elif cur is None:
            bad.append(f"{origin} line {n}: tag {tag} before any TY line")
            continue
        elif tag == "ER":
            records.append(cur)
            cur = None
        elif tag in ("TI", "T1") and not cur.get("title"):
            cur["title"] = val
        elif tag in ("AU", "A1"):
            cur["authors"].append(val)
        elif tag in ("PY", "Y1", "DA") and not cur.get("year"):
            y = YEAR.search(val)
            if y:
                cur["year"] = int(y.group(1))
        elif tag in ("JO", "JF", "T2", "JA", "BT") and not cur.get("venue"):
            cur["venue"] = val
        elif tag == "DO" and not cur.get("doi"):
            cur["doi"] = clean_doi(val)
        elif tag == "UR" and not cur.get("url"):
            cur["url"] = val
            if not cur.get("doi") and clean_doi(val):
                cur["doi"] = clean_doi(val)
    if cur is not None:
        bad.append(f"{origin}: last record has no ER line; it was not imported")
    return records, bad


def _bib_value(s: str, i: int) -> tuple[str, int]:
    """Read a braced, quoted or bare BibTeX value starting at s[i]."""
    if s[i] == "{":
        depth, j = 0, i
        while j < len(s):
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    return s[i + 1:j], j + 1
            j += 1
        raise ValueError("unbalanced braces")
    if s[i] == '"':
        j = s.index('"', i + 1)
        return s[i + 1:j], j + 1
    m = re.match(r"[^,}\s]+", s[i:])
    return (m.group(0), i + m.end()) if m else ("", i)


def parse_bibtex(text: str, origin: str) -> tuple[list[dict[str, Any]], list[str]]:
    records, bad = [], []
    for m in re.finditer(r"@(\w+)\s*\{", text):
        kind = m.group(1).lower()
        if kind in ("comment", "string", "preamble"):
            continue
        i = m.end()
        comma = text.find(",", i)
        if comma < 0:
            bad.append(f"{origin}: entry @{kind} at offset {m.start()} has no fields")
            continue
        key = text[i:comma].strip()
        i, fields = comma + 1, {}
        try:
            while True:
                fm = re.compile(r"\s*(\w[\w-]*)\s*=\s*").match(text, i)
                if not fm:
                    break
                val, i = _bib_value(text, fm.end())
                fields[fm.group(1).lower()] = " ".join(val.replace("{", "").replace("}", "").split())
                tail = re.compile(r"\s*,?").match(text, i)
                i = tail.end()
        except (ValueError, IndexError) as e:
            bad.append(f"{origin}: entry {key or '?'} could not be parsed ({e})")
            continue
        rec: dict[str, Any] = {"origin": origin, "authors": [a.strip() for a in
                                                         fields.get("author", "").split(" and ") if a.strip()]}
        if fields.get("title"):
            rec["title"] = fields["title"]
        y = YEAR.search(fields.get("year", "") or fields.get("date", ""))
        if y:
            rec["year"] = int(y.group(1))
        venue = fields.get("journal") or fields.get("booktitle") or fields.get("publisher")
        if venue:
            rec["venue"] = venue
        doi = clean_doi(fields.get("doi", "")) or clean_doi(fields.get("url", ""))
        if doi:
            rec["doi"] = doi
        if fields.get("url"):
            rec["url"] = fields["url"]
        records.append(rec)
    return records, bad


def read_export(path: str) -> tuple[list[dict[str, Any]], list[str], str]:
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise read_failed(path, e)
    if not text.strip():
        raise BadInput(f"{path} is empty")
    if re.search(r"^TY  - ", text, re.M):
        return (*parse_ris(text, path), "RIS")
    if re.search(r"^\s*@\w+\s*\{", text, re.M):
        return (*parse_bibtex(text, path), "BibTeX")
    raise BadInput(f"{path} is neither RIS (lines starting 'TY  - ') nor BibTeX (entries starting '@')")


def title_key(rec: dict[str, Any]) -> str:
    return re.sub(r"[^a-z0-9]", "", str(rec.get("title", "")).lower()) + f"|{rec.get('year', '')}"


def build(paths: list[str]) -> dict[str, Any]:
    raw, parse_problems, formats = [], [], {}
    for p in paths:
        recs, bad, fmt = read_export(p)
        raw += recs
        parse_problems += bad
        formats[p] = {"format": fmt, "records": len(recs)}
    kept, seen, dupes = [], {}, []
    for r in raw:
        key = r.get("doi") or title_key(r)
        if key in seen:
            dupes.append({"kept": seen[key], "dropped_from": r["origin"], "title": r.get("title", "")})
            continue
        sid = f"S-{len(kept) + 1:03d}"
        seen[key] = sid
        src = {"id": sid, **{k: r[k] for k in ("title", "year", "venue", "doi", "url") if r.get(k)}}
        if r["authors"]:
            src["authors"] = r["authors"]
        src["imported_from"] = r["origin"]
        kept.append(src)
    findings = [{"rule": "unparsed", "input": b, "fix": "re-export the file or add the record by hand"}
                for b in parse_problems]
    for s in kept:
        missing = [k for k in ("title", "year") if k not in s]
        if missing:
            findings.append({"rule": "missing-" + "-and-".join(missing), "input": f"{s['id']} from {s['imported_from']}"
                             f" ({s.get('title', 'no title')[:60]})",
                             "fix": "add the " + " and ".join(missing) + " by hand, or check the export settings"})
    return {
        "research_question": "",
        "sources": kept,
        "import_log": {"files": formats, "records_read": len(raw), "duplicates_removed": len(dupes),
                       "duplicates": dupes, "kept": len(kept),
                       "without_doi": [s["id"] for s in kept if "doi" not in s]},
        "findings": findings,
        "verdict": "PASS" if not findings else f"FIX {len(findings)} issue(s)",
        "next_actions": ["Run source_quality_scorer.py on this file (--format json --output sources.json).",
                         "Fill in relevance_to_question and the quality fields, or run the extraction step.",
                         "Record the records read and duplicates removed in the PRISMA log."],
    }


def render(r: dict[str, Any]) -> str:
    log = r["import_log"]
    L = [f"Import: {log['records_read']} records read, {log['duplicates_removed']} duplicates removed, "
         f"{log['kept']} kept"]
    L += [f"  {p}: {v['format']}, {v['records']} records" for p, v in log["files"].items()]
    L.append("")
    for s in r["sources"]:
        L.append(f"{s['id']}  {s.get('year', '----')}  {s.get('doi', 'no doi'):32.32}  {s.get('title', '(no title)')[:60]}")
    if log["duplicates"]:
        L += ["", "Duplicates removed:"]
        L += [f"  {d['title'][:60]} (from {d['dropped_from']}) = {d['kept']}" for d in log["duplicates"]]
    if r["findings"]:
        L += ["", "Findings:"]
        for i, f in enumerate(r["findings"], 1):
            L += [f"  {i}. [{f['rule']}] {f['input']}", f"     Fix: {f['fix']}"]
    L += ["", "Next actions:"] + [f"  {i}. {a}" for i, a in enumerate(r["next_actions"], 1)]
    L += ["", r["verdict"]]
    return "\n".join(L)


def main() -> int:
    p = make_parser(__doc__, "Import RIS or BibTeX exports into a sources file")
    p.add_argument("--add", action="append", default=[], metavar="FILE",
                   help="another RIS or BibTeX export to merge (repeatable)")
    args = p.parse_args()
    report = build([input_path(args)] + args.add)
    emit(args, report, render(report))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(run(main))
