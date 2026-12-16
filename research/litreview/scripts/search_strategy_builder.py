#!/usr/bin/env python3
"""
search_strategy_builder.py - build Boolean search queries per database from a framed question.

Reads a JSON question (PICO / PEO / SPIDER concepts with synonyms) and writes two queries per
database in that database's field syntax: a narrow query that ANDs every concept, and a broad query
that ANDs only the core concepts. It also writes the inclusion / exclusion criteria table with the
reason for each criterion, the key terms the review must define, the filters to set by hand, and a
PRISMA log template. It checks the strategy and reports findings, each with a fix.

Usage:
    python3 search_strategy_builder.py question.json
    python3 search_strategy_builder.py --input question.json --format json

Input schema:
{
  "research_question": "Does X reduce Y in population Z?",
  "frame": "pico",                                   # pico | peo | spider
  "terms": {"population": ["adults with type 2 diabetes", "T2DM"],
            "intervention": ["intermittent fasting", "time-restricted eating"],
            "outcome": ["HbA1c", "glycemic control"]},
  "filters": {"year_min": 2018, "year_max": 2026, "languages": ["English"],
              "study_types": ["RCT"]},
  "databases": ["PubMed", "Scopus", "Web of Science"],
  "core_concepts": ["population", "intervention"],  # optional; default: first two concepts in frame order
  "filter_reasons": {"years": "TRE trials begin after 2018",       # one reason per filter set above
                     "languages": "no translation capacity",
                     "study_types": "the question asks about effect"},
  "criteria": [{"id": "I1", "kind": "include", "rule": "adults 18+ with T2DM",
                "reason": "the question's population"},
               {"id": "E1", "kind": "exclude", "rule": "type 1 diabetes",
                "reason": "different disease mechanism"}],
  "key_terms": ["time-restricted eating"]           # optional; terms the review must define
}

Exit codes: 0 no findings, 1 findings to act on, 2 unusable input.
Query syntax is a heuristic starting point: test each query in its database before use.
"""

from __future__ import annotations

import sys
from datetime import date
from typing import Any

from pathlib import Path

from litreview_io import BadInput, emit, input_path, make_parser, parse_object, read_failed, run

# wrapper(group) puts a parenthesised OR-group into the database's title/abstract field syntax.
def _suffix(tag):
    return lambda g: f"{g}{tag}"
def _prefix(tag):
    return lambda g: f"{tag}{g}"

DATABASES = {
    "PubMed": _suffix("[Title/Abstract]"),
    "Web of Science": _prefix("TS="),
    "Scopus": lambda g: f"TITLE-ABS-KEY{g}",
    "Embase": _suffix(":ab,ti,kw"),
    "Google Scholar": lambda g: g,
    "IEEE Xplore": lambda g: g,
    "ACM Digital Library": _prefix("Abstract:"),
    "JSTOR": _prefix("ab:"),
    "PsycInfo": _suffix(".ti,ab,id"),
    "arXiv": _prefix("abs:"),
    "SSRN": lambda g: g,
    # Verified 2026-12-16 against EBSCO Connect "Searching with Field Codes": a field code applies
    # to a parenthesised group, e.g. AU (Smith AND Peters NOT Lee).
    "EBSCO": lambda g: f"(TI {g} OR AB {g})",
    # Verified 2026-12-16 against ScienceDirect Support Center "How do I use the advanced search?":
    # no typed field syntax; the query goes into a form field.
    "ScienceDirect": lambda g: g,
    # Gale "Advanced Search Tip Sheet" (2024): fields are chosen from a drop-down; no typed codes.
    "Gale": lambda g: g,
}
# Where a query is entered and what the vendor documents, printed with that database's queries.
DB_NOTES = {
    "EBSCO": "Type search terms in lowercase; use uppercase only for field codes and Boolean operators. "
             "Field codes vary by database. In one supported database, XB searches title and abstract "
             "together. Source: EBSCO Connect, 'Searching with Field Codes' and 'XB Field Code'.",
    "ScienceDirect": "Paste into Advanced search > Show more fields > 'Title, abstract, or author-specified "
                     "keywords'. Boolean operators must be uppercase; proximity operators are not supported. "
                     "Source: ScienceDirect Support Center, 'How do I use the advanced search?'.",
    "Gale": "Choose the field (e.g. Keyword or Subject) in Advanced Search's Field drop-down; Gale documents "
            "no typed field codes. Gale's tip sheet does not say how it treats typed Boolean operators and "
            "parentheses: check the result count against a simpler search. Source: Gale, 'Advanced Search "
            "Tip Sheet'.",
}
FRAMES = {
    "pico": ["population", "intervention", "comparator", "outcome"],
    "peo": ["population", "exposure", "outcome"],
    "spider": ["sample", "phenomenon", "design", "evaluation", "research_type"],
}


def quote(t: str, db: str = "") -> str:
    t = t.strip()
    # EBSCO reads an uppercase two-letter word as a field code unless it is quoted.
    if db == "EBSCO" and len(t) == 2 and t.isalpha() and t.isupper():
        return f'"{t}"'
    return f'"{t}"' if " " in t else t


def group(terms: list[str], db: str = "") -> str:
    return "(" + " OR ".join(quote(t, db) for t in terms) + ")"


FILTER_KEYS = {"years": "date range", "languages": "language", "study_types": "study type"}
KINDS = {"include", "exclude"}


def _criteria(spec: dict[str, Any], add) -> list[dict[str, str]]:
    raw = spec.get("criteria")
    if raw is None:
        add("no-criteria", "criteria missing",
            "write inclusion and exclusion criteria, each with a one-sentence reason, before searching")
        return []
    if not isinstance(raw, list) or not all(isinstance(c, dict) for c in raw):
        raise BadInput("'criteria' must be a list of objects with id, kind, rule and reason")
    out, seen = [], set()
    for i, c in enumerate(raw, 1):
        cid = str(c.get("id") or f"C{i}")
        kind = str(c.get("kind") or "").lower()
        rule = str(c.get("rule") or "").strip()
        reason = str(c.get("reason") or "").strip()
        if cid in seen:
            add("duplicate-criterion-id", f"criteria id {cid!r} repeats", "give every criterion its own id")
        seen.add(cid)
        if kind not in KINDS:
            add("bad-criterion-kind", f"criterion {cid}: kind = {c.get('kind')!r}", "use include or exclude")
        if not rule:
            add("criterion-no-rule", f"criterion {cid}: rule missing", "state the rule a screener applies")
        if not reason:
            add("criterion-no-reason", f"criterion {cid}: {rule or '(no rule)'}",
                "state the reason: the scope limit, method standard or practical constraint behind it")
        out.append({"id": cid, "kind": kind, "rule": rule, "reason": reason})
    return out


def build(spec: dict[str, Any]) -> dict[str, Any]:
    question = spec.get("research_question")
    terms_raw = spec.get("terms")
    if not isinstance(terms_raw, dict) or not terms_raw:
        raise BadInput("'terms' is missing or empty: give at least one concept with search terms")
    terms: dict[str, list[str]] = {}
    findings: list[dict[str, str]] = []

    def add(rule, quoted, fix):
        findings.append({"rule": rule, "input": quoted, "fix": fix})

    for concept, lst in terms_raw.items():
        if not isinstance(lst, list) or not all(isinstance(t, str) for t in lst):
            raise BadInput(f"terms.{concept} must be a list of strings")
        clean = [t.strip() for t in lst if t.strip()]
        if not clean:
            add("empty-concept", f"terms.{concept} = {lst!r}",
                f"add synonyms for '{concept}' or delete the concept")
            continue
        terms[concept] = clean
    if not terms:
        raise BadInput("every concept in 'terms' is empty: nothing to search for")

    frame = str(spec.get("frame") or "pico").lower()
    if frame not in FRAMES:
        add("unknown-frame", f"frame = {frame!r}", "use one of: pico, peo, spider")
    else:
        for c in terms:
            if c not in FRAMES[frame]:
                add("concept-not-in-frame", f"terms.{c}",
                    f"{frame} concepts are {', '.join(FRAMES[frame])}; rename '{c}' or change frame")
    if not question or not isinstance(question, str):
        add("no-question", "research_question missing", "state the question in one sentence")
    if len(terms) < 2:
        only = next(iter(terms))
        add("single-concept", f"terms has only '{only}'",
            "add a second concept (e.g. outcome) so the AND narrows the result set (heuristic)")
    for c, lst in terms.items():
        if len(lst) == 1:
            add("single-synonym", f"terms.{c} = {lst}",
                f"add synonyms, spelling variants or acronyms for '{lst[0]}' (recall heuristic: >= 2 per concept)")
        dup = {t.lower() for t in lst if [x.lower() for x in lst].count(t.lower()) > 1}
        if dup:
            add("duplicate-term", f"terms.{c} repeats {sorted(dup)}", "remove the duplicate")

    dbs = spec.get("databases")
    if not isinstance(dbs, list) or not dbs or not all(isinstance(d, str) for d in dbs):
        add("no-databases", f"databases = {dbs!r}",
            "list at least two databases, e.g. [\"PubMed\", \"Scopus\"]")
        dbs = []
    elif len(dbs) < 2:
        add("one-database", f"databases = {dbs}",
            "search at least two databases to limit coverage bias (heuristic)")
    core_raw = spec.get("core_concepts")
    if core_raw is None:
        order = FRAMES.get(frame, list(terms))
        core = [c for c in order if c in terms][:2] or list(terms)[:2]
    else:
        if not isinstance(core_raw, list) or not all(isinstance(c, str) for c in core_raw):
            raise BadInput("'core_concepts' must be a list of concept names")
        core = [c for c in core_raw if c in terms]
        for c in core_raw:
            if c not in terms:
                add("unknown-core-concept", f"core_concepts includes {c!r}",
                    f"use concept names from 'terms': {', '.join(terms)}")
        if not core:
            core = list(terms)[:2]
    if set(core) >= set(terms) and len(terms) >= 1:
        add("broad-equals-narrow", f"core concepts {core} are all the concepts",
            "add an outcome or comparator concept, or name fewer core_concepts, so the broad query differs")
    queries: dict[str, dict[str, str]] = {}
    for db in dbs:
        wrap = DATABASES.get(db)
        if wrap is None:
            add("unknown-database", f"databases includes {db!r}",
                f"no syntax known for it; use one of: {', '.join(DATABASES)} or write its query by hand")
            continue
        queries[db] = {"broad": " AND ".join(wrap(group(terms[c], db)) for c in core),
                       "narrow": " AND ".join(wrap(group(t, db)) for t in terms.values())}
        if db in DB_NOTES:
            queries[db]["note"] = DB_NOTES[db]

    filters_raw = spec.get("filters") or {}
    if not isinstance(filters_raw, dict):
        raise BadInput("'filters' must be an object")
    filters: dict[str, str] = {}
    ymin, ymax = filters_raw.get("year_min"), filters_raw.get("year_max")
    for k, v in (("year_min", ymin), ("year_max", ymax)):
        if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
            raise BadInput(f"filters.{k} must be an integer year, got {v!r}")
    if ymin and ymax and ymin > ymax:
        add("year-range", f"year_min {ymin} > year_max {ymax}", "swap the two years")
    elif ymin or ymax:
        filters["years"] = f"{ymin or ''}-{ymax or ''}"
    if ymax and ymax > date.today().year:
        add("year-future", f"year_max = {ymax}", f"use {date.today().year} or earlier")
    for k in ("languages", "study_types"):
        v = filters_raw.get(k)
        if v:
            filters[k] = ", ".join(map(str, v))
    if not filters:
        add("no-filters", "filters empty",
            "record inclusion limits (years, language, study type) before searching, not after")
    reasons_raw = spec.get("filter_reasons") or {}
    if not isinstance(reasons_raw, dict):
        raise BadInput("'filter_reasons' must be an object keyed by years, languages, study_types")
    filter_rows = []
    for k, v in filters.items():
        why = str(reasons_raw.get(k) or "").strip()
        if not why:
            add("filter-no-reason", f"filter {k} = {v}",
                f"add filter_reasons.{k}: why the review limits the {FILTER_KEYS[k]}")
        filter_rows.append({"filter": k, "value": v, "reason": why})
    criteria = _criteria(spec, add)

    kt_raw = spec.get("key_terms") or []
    if not isinstance(kt_raw, list) or not all(isinstance(t, str) for t in kt_raw):
        raise BadInput("'key_terms' must be a list of strings")
    key_terms = list(dict.fromkeys(t.strip() for t in kt_raw if t.strip()))

    return {
        "research_question": question or "",
        "frame": frame,
        "concepts": {c: len(t) for c, t in terms.items()},
        "core_concepts": core,
        "queries": queries,
        "filters_to_set_in_each_database": filters,
        "filter_reasons": filter_rows,
        "criteria": criteria,
        "key_terms": key_terms,
        "prisma_log_template": ["records per database (broad)", "records per database (narrow)",
                                "additional sources", "after deduplication",
                                "title/abstract screened", "excluded", "full text assessed",
                                "excluded with reasons", "included in synthesis"],
        "read": {"concepts": len(terms), "terms": sum(map(len, terms.values())),
                 "databases": len(dbs)},
        "findings": findings,
        "verdict": "PASS" if not findings else f"FIX {len(findings)} issue(s)",
        "next_actions": ["Run the broad and narrow query in each database on the same day; record the date "
                         "and both hit counts. Screen the broad set when its size is manageable.",
                         "Deduplicate by DOI, then screen titles/abstracts against written criteria.",
                         "Fill the PRISMA log as you go."],
    }


def render(r: dict[str, Any]) -> str:
    L = [f"Search strategy: {r['research_question'] or '(no question)'}",
         f"Read: {r['read']['concepts']} concepts, {r['read']['terms']} terms, "
         f"{r['read']['databases']} databases (frame {r['frame']})", ""]
    L.append(f"Core concepts (broad query): {', '.join(r['core_concepts'])}")
    for db, q in r["queries"].items():
        L += [f"[{db}]", f"  broad:  {q['broad']}", f"  narrow: {q['narrow']}"]
        if q.get("note"):
            L.append(f"  note:   {q['note']}")
    if r["filter_reasons"]:
        L += ["", "Filters to set by hand (not encoded in the queries):"]
        L += [f"  {f['filter']}: {f['value']}  (reason: {f['reason'] or 'NOT GIVEN'})" for f in r["filter_reasons"]]
    if r["criteria"]:
        L += ["", "Criteria (paste into the methods section):", "  ID   Kind     Rule | Reason"]
        L += [f"  {c['id']:4} {c['kind']:8} {c['rule']} | {c['reason'] or 'NOT GIVEN'}" for c in r["criteria"]]
    if r["key_terms"]:
        L += ["", "Key terms to define (from sources, see extraction_check.py): " + "; ".join(r["key_terms"])]
    L += ["", "PRISMA log fields: " + "; ".join(r["prisma_log_template"])]
    if r["findings"]:
        L += ["", "Findings:"]
        for i, f in enumerate(r["findings"], 1):
            L += [f"  {i}. [{f['rule']}] {f['input']}", f"     Fix: {f['fix']}"]
    L += ["", "Next actions:"] + [f"  {i}. {a}" for i, a in enumerate(r["next_actions"], 1)]
    L += ["", r["verdict"]]
    return "\n".join(L)


def read_json(args) -> dict[str, Any]:
    path = input_path(args)
    try:
        raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise read_failed(path, e)
    return parse_object(raw, path)


def main() -> int:
    p = make_parser(__doc__, "Build a literature search strategy")
    args = p.parse_args()
    report = build(read_json(args))
    emit(args, report, render(report))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(run(main))
