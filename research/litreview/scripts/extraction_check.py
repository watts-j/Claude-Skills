#!/usr/bin/env python3
"""
extraction_check.py - check extraction records against the source texts, then write the scorer's
and the synthesis builder's input files.

An extraction record is what Claude (or the user) writes after reading one included source PDF:
a summary, method, sample, limitations, the scorer's quality fields, theme findings and
definitions. Every claim about the paper carries a verbatim quote (under 15 words) and a page
number. Template: assets/extraction_template.json.

The script cannot read PDFs (the Python standard library has no PDF reader). Each record names a
text copy of its PDF ("text_file"), made by Claude or by `pdftotext -layout paper.pdf paper.txt`.
When the text copy separates pages with form feeds (pdftotext does), the page number is checked
too. Quotes are matched after normalising spacing, hyphenated line breaks, curly quotes and case.

Checks:
  text-missing          the text copy cannot be read: no quote in the record can be checked
  quote-not-found       the quote is not in the text copy
  quote-wrong-page      the quote is in the text copy, but not on the stated page
  quote-too-long        15 words or more: shorten it to the words that carry the point
  no-page / no-quote    a quoted item without a page, or a filled field without a quote
  key-term-undefined    a key term (from the search strategy) that no record defines
  definitions-differ    the sources define a term differently and no adopted definition is recorded
  secondary-definition  the source cites someone else's definition: find and cite the original
  bad-adoption          the adopted definition names a source that does not define the term

A field the paper does not report carries the quote "NOT REPORTED" and a null value; it is not
checked, and the scorer reports it as "not recorded".

Usage:
    python3 extraction_check.py extraction.json
    python3 extraction_check.py extraction.json --sources-out sources.json --tagged-out tagged.json
    python3 extraction_check.py --input extraction.json --format json

Input schema (paths are relative to the input file's folder, or to "texts_dir" if given):
{
  "review_name": "...", "research_question": "...", "texts_dir": "texts",
  "key_terms": ["time-restricted eating"],
  "adopted_definitions": {"time-restricted eating": {"source": "S-001", "reason": "..."}},
  "records": [{"id": "S-001", "citation": "Ng 2024", "title": "...", "text_file": "S-001.txt",
    "quality": "high",                                 # for the synthesis builder
    "summary": "...",
    "metadata": {"year": 2024, "peer_reviewed": true, "preprint": false, "retracted": false,
                 "citation_count": 40, "study_type": "RCT", "relevance_to_question": "high",
                 "seminal": false, "doi": "10.xxxx/..."},
    "evidence": {"method_described": {"value": true, "quote": "...", "page": 3},
                 "sample_size_adequate": {"value": true, "quote": "...", "page": 4},
                 "data_or_code_available": {"value": null, "quote": "NOT REPORTED"}},
    "method": {"text": "...", "quote": "...", "page": 3},
    "sample": {"text": "...", "quote": "...", "page": 4},
    "limitations": {"text": "...", "quote": "...", "page": 9},
    "theme_findings": [{"theme": "...", "stance": "supports", "note": "...", "quote": "...", "page": 6}],
    "definitions": [{"term": "...", "definition": "...", "quote": "...", "page": 2,
                     "defined_by": "self", "cited_source": "", "original_checked": false}]}]
}

Exit codes: 0 every quote found and no findings, 1 findings, 2 unusable input.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from litreview_io import (BadInput, emit, input_path, load_pages, locate_quote, make_parser,
                          norm_text, parse_object, read_failed, run)

EVIDENCE = ("method_described", "sample_size_adequate", "data_or_code_available")
METADATA = ("year", "peer_reviewed", "preprint", "retracted", "citation_count", "study_type",
            "relevance_to_question", "seminal", "doi", "url", "venue")
MAX_QUOTE_WORDS = 14


def not_reported(item: dict[str, Any]) -> bool:
    return str(item.get("quote", "")).strip().upper().startswith("NOT REPORTED")


class Checker:
    def __init__(self) -> None:
        self.findings: list[dict[str, str]] = []
        self.quotes_checked = 0
        self.quotes_found = 0

    def add(self, rule: str, where: str, fix: str) -> None:
        self.findings.append({"rule": rule, "input": where, "fix": fix})

    def quote(self, where: str, item: Any, pages: list[str] | None, needs_quote: bool = True) -> None:
        if not isinstance(item, dict):
            return
        if not_reported(item):
            return
        q = str(item.get("quote") or "").strip()
        if not q:
            if needs_quote:
                self.add("no-quote", where, "add a verbatim quote of under 15 words, or mark it NOT REPORTED")
            return
        if len(q.split()) > MAX_QUOTE_WORDS:
            self.add("quote-too-long", f"{where}: {len(q.split())} words",
                     "shorten the quote to under 15 words")
        page = item.get("page")
        if page is None or isinstance(page, bool) or not isinstance(page, int):
            self.add("no-page", where, "add the page number the quote is on")
            page = None
        if pages is None:
            return
        self.quotes_checked += 1
        found = locate_quote(q, pages)
        if not found:
            self.add("quote-not-found", f"{where}: {q[:70]!r}",
                     "copy the quote from the paper word for word, or correct the claim")
            return
        self.quotes_found += 1
        if page is not None and len(pages) > 1 and page not in found:
            self.add("quote-wrong-page", f"{where}: page {page}, found on {', '.join(map(str, found))}",
                     "correct the page number")


def build(state: dict[str, Any], base: Path) -> dict[str, Any]:
    records = state.get("records")
    if not isinstance(records, list) or not records:
        raise BadInput("'records' is missing or empty: add one extraction record per source")
    if not all(isinstance(r, dict) and r.get("id") for r in records):
        raise BadInput("every record must be an object with an 'id'")
    texts = base / state["texts_dir"] if state.get("texts_dir") else base
    c = Checker()
    defs: dict[str, list[dict[str, Any]]] = {}
    scorer_sources, tagged_sources = [], []
    for r in records:
        rid = str(r["id"])
        label = f"{rid} ({r.get('citation') or r.get('title') or 'no citation'})"
        pages = None
        if r.get("text_file"):
            pages = load_pages(texts / str(r["text_file"]))
        if pages is None:
            c.add("text-missing", f"{label}: text_file {r.get('text_file')!r}",
                  "make a text copy of the PDF (pdftotext -layout) and name it in text_file")
        ev = r.get("evidence") or {}
        if not isinstance(ev, dict):
            raise BadInput(f"record {rid}: 'evidence' must be an object")
        for k in EVIDENCE:
            item = ev.get(k)
            if item is None:
                continue
            if not isinstance(item, dict):
                raise BadInput(f"record {rid}: evidence.{k} must be an object with value, quote, page")
            c.quote(f"{label} evidence.{k}", item, pages, needs_quote=item.get("value") is not None)
        for k in ("method", "sample", "limitations"):
            c.quote(f"{label} {k}", r.get(k), pages, needs_quote=bool((r.get(k) or {}).get("text")))
        tfs = r.get("theme_findings") or []
        if not isinstance(tfs, list) or not all(isinstance(t, dict) for t in tfs):
            raise BadInput(f"record {rid}: theme_findings must be a list of objects")
        for i, tf in enumerate(tfs, 1):
            c.quote(f"{label} theme_findings[{i}] {tf.get('theme', '?')!r}", tf, pages)
        ds = r.get("definitions") or []
        if not isinstance(ds, list) or not all(isinstance(d, dict) for d in ds):
            raise BadInput(f"record {rid}: definitions must be a list of objects")
        for d in ds:
            term = str(d.get("term") or "").strip()
            if not term:
                c.add("no-term", f"{label} definitions", "name the term the definition is for")
                continue
            c.quote(f"{label} definition of {term!r}", d, pages)
            if str(d.get("defined_by") or "self").lower() == "cites" and not d.get("original_checked"):
                c.add("secondary-definition", f"{label} definition of {term!r} cites "
                      f"{d.get('cited_source') or 'another source'}",
                      "find the original source, read it and cite it; then set original_checked to true")
            defs.setdefault(term.lower(), []).append({"source": rid, "citation": r.get("citation") or rid,
                                                       "term": term, "definition": d.get("definition", ""),
                                                       "page": d.get("page")})
        md = r.get("metadata") or {}
        if not isinstance(md, dict):
            raise BadInput(f"record {rid}: 'metadata' must be an object")
        src = {"id": rid, "title": r.get("title") or r.get("citation") or rid}
        src.update({k: md[k] for k in METADATA if md.get(k) is not None})
        for k in EVIDENCE:
            item = ev.get(k)
            if isinstance(item, dict) and isinstance(item.get("value"), bool):
                src[k] = item["value"]
        scorer_sources.append(src)
        tagged_sources.append({"id": rid, "citation": r.get("citation") or rid, "quality": r.get("quality"),
                               "theme_findings": [{k: tf[k] for k in ("theme", "stance", "note") if k in tf}
                                                  for tf in tfs]})

    key_terms = state.get("key_terms") or []
    if not isinstance(key_terms, list) or not all(isinstance(t, str) for t in key_terms):
        raise BadInput("'key_terms' must be a list of strings")
    adopted = state.get("adopted_definitions") or {}
    if not isinstance(adopted, dict):
        raise BadInput("'adopted_definitions' must be an object keyed by term")
    adopted_l = {k.lower(): v for k, v in adopted.items() if isinstance(v, dict)}
    for t in key_terms:
        if t.strip() and t.strip().lower() not in defs:
            c.add("key-term-undefined", f"key term {t!r}",
                  "find a source that defines it and add the definition to that source's record")
    table = []
    for tl, ds in defs.items():
        distinct = {norm_text(str(d["definition"])) for d in ds}
        choice = adopted_l.get(tl)
        chosen = None
        if choice:
            chosen = next((d for d in ds if d["source"] == choice.get("source")), None)
            if chosen is None:
                c.add("bad-adoption", f"adopted definition of {ds[0]['term']!r} names {choice.get('source')!r}",
                      "name a source whose record defines the term: " + ", ".join(d["source"] for d in ds))
            elif not str(choice.get("reason") or "").strip():
                c.add("adoption-no-reason", f"adopted definition of {ds[0]['term']!r}",
                      "record why this definition was chosen")
        elif len(distinct) > 1:
            c.add("definitions-differ", f"{ds[0]['term']!r} is defined {len(distinct)} ways by "
                  + ", ".join(d["source"] for d in ds),
                  "choose one definition and record it in adopted_definitions with the reason")
        else:
            chosen = ds[0]
        table.append({"term": ds[0]["term"],
                      "adopted": (chosen or {}).get("definition", ""),
                      "source": (chosen or {}).get("citation", ""), "page": (chosen or {}).get("page"),
                      "reason": (choice or {}).get("reason", ""),
                      "others": [{"source": d["citation"], "definition": d["definition"], "page": d["page"]}
                                 for d in ds if d is not chosen]})
    f = c.findings
    return {
        "review_name": state.get("review_name", ""),
        "read": {"records": len(records), "quotes_checked": c.quotes_checked, "quotes_found": c.quotes_found},
        "definitions_table": table,
        "scorer_input": {"research_question": state.get("research_question", ""), "sources": scorer_sources},
        "synthesis_input": {"review_name": state.get("review_name", ""), "sources": tagged_sources},
        "findings": f,
        "verdict": "PASS" if not f else f"FIX {len(f)} issue(s)",
        "next_actions": [a for a in (
            "Correct the quotes and page numbers listed above, then re-run." if any(
                x["rule"].startswith("quote") or x["rule"] in ("no-page", "no-quote") for x in f) else "",
            "Write --sources-out and run source_quality_scorer.py on it.",
            "Write --tagged-out and run thematic_synthesis_builder.py on it.") if a],
    }


def render(r: dict[str, Any]) -> str:
    rd = r["read"]
    L = [f"Extraction check: {r['review_name'] or '(unnamed)'}",
         f"Read: {rd['records']} records; {rd['quotes_found']}/{rd['quotes_checked']} checked quotes found", ""]
    if r["definitions_table"]:
        L.append("Definitions (term | adopted definition | source, page | reason | other definitions):")
        for d in r["definitions_table"]:
            others = "; ".join(f"{o['source']} p{o['page']}" for o in d["others"]) or "none"
            L.append(f"  {d['term']} | {d['adopted'] or 'NOT CHOSEN'} | {d['source'] or '-'}, p{d['page'] if d['page'] is not None else '-'} "
                     f"| {d['reason'] or '-'} | {others}")
    if r["findings"]:
        L += ["", "Findings:"]
        for i, f in enumerate(r["findings"], 1):
            L += [f"  {i}. [{f['rule']}] {f['input']}", f"     Fix: {f['fix']}"]
    L += ["", "Next actions:"] + [f"  {i}. {a}" for i, a in enumerate(r["next_actions"], 1)]
    L += ["", r["verdict"]]
    return "\n".join(L)


def write_json(path: str, data: dict[str, Any]) -> None:
    try:
        Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as e:
        raise BadInput(f"cannot write {path}: {e}")
    print(f"wrote {path}", file=sys.stderr)


def main() -> int:
    p = make_parser(__doc__, "Check extraction records against the source texts")
    p.add_argument("--sources-out", help="write the source scorer's input file here")
    p.add_argument("--tagged-out", help="write the synthesis builder's input file here")
    args = p.parse_args()
    path = input_path(args)
    try:
        raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise read_failed(path, e)
    base = Path.cwd() if path == "-" else Path(path).resolve().parent
    report = build(parse_object(raw, path), base)
    if args.sources_out:
        write_json(args.sources_out, report["scorer_input"])
    if args.tagged_out:
        write_json(args.tagged_out, report["synthesis_input"])
    emit(args, report, render(report))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(run(main))
