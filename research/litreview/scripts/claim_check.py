#!/usr/bin/env python3
"""
claim_check.py - rate each claim in a draft against the quoted evidence from its cited sources.

For each claim the user lists the sources it cites and the evidence: a quote from a cited source,
its page, and its stance on the claim (supports, partial, disconfirms). Each quote is checked
against the source's text copy, found through the extraction records (extraction_check.py). The
script then rates the claim from the quotes that were found:

  supported         at least one supporting quote and no disconfirming quote
  partly supported  only partial quotes, or supporting and disconfirming quotes together
  not supported     no supporting or partial quote was found

The rating counts quotes. Whether a quote actually supports its claim is the user's judgement:
read each one. The ratings follow the checker step of a synthesis workflow (SUPPORTED, PARTLY
SUPPORTED, NOT SUPPORTED); they are a triage, not a verdict on the claim.

Usage:
    python3 claim_check.py claims.json
    python3 claim_check.py --input claims.json --format json

Input schema ("records_file" is relative to this file's folder):
{
  "records_file": "extraction.json",
  "claims": [{"id": "C1", "text": "Time-restricted eating lowers HbA1c in adults with T2DM.",
              "cites": ["S-001", "S-002"],
              "evidence": [{"source": "S-001", "stance": "supports",
                            "quote": "HbA1c fell by 0.5 percentage points", "page": 3}]}]
}

Exit codes: 0 every claim supported by two or more sources with every quote found, 1 findings,
2 unusable input.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from extraction_check import Checker
from litreview_io import (BadInput, emit, input_path, load_pages, make_parser, parse_object,
                          read_failed, read_object_file, run)

STANCES = {"supports", "partial", "disconfirms"}
FIX = {
    "not supported": "find evidence (SKILL.md: Support a claim), narrow the claim, or mark it as your own inference",
    "partly supported": "narrow the claim to what the sources show, or add a contrast sentence for the disconfirming source",
}


def build(state: dict[str, Any], base: Path) -> dict[str, Any]:
    claims = state.get("claims")
    if not isinstance(claims, list) or not claims:
        raise BadInput("'claims' is missing or empty: list the draft's claims")
    if not all(isinstance(c, dict) and c.get("id") for c in claims):
        raise BadInput("every claim must be an object with an 'id'")
    rf = state.get("records_file")
    if not rf:
        raise BadInput("'records_file' is missing: name the extraction records file")
    rpath = (base / str(rf)).resolve()
    rstate = read_object_file(rpath)
    records = rstate.get("records")
    if not isinstance(records, list):
        raise BadInput(f"{rpath} has no 'records' list")
    texts = rpath.parent / rstate["texts_dir"] if rstate.get("texts_dir") else rpath.parent
    by_id = {str(r.get("id")): r for r in records if isinstance(r, dict)}
    page_cache: dict[str, Any] = {}

    def pages_for(sid: str):
        if sid not in page_cache:
            tf = by_id[sid].get("text_file")
            page_cache[sid] = load_pages(texts / str(tf)) if tf else None
        return page_cache[sid]

    c = Checker()
    rows = []
    for cl in claims:
        cid = str(cl["id"])
        cites = [str(x) for x in (cl.get("cites") or [])]
        evidence = cl.get("evidence") or []
        if not isinstance(evidence, list) or not all(isinstance(e, dict) for e in evidence):
            raise BadInput(f"claim {cid}: evidence must be a list of objects")
        for s in cites:
            if s not in by_id:
                c.add("cited-without-record", f"{cid} cites {s}",
                      "read the source and add its extraction record, or drop the citation")
        counted = {"supports": set(), "partial": set(), "disconfirms": set()}
        for i, e in enumerate(evidence, 1):
            sid, st = str(e.get("source") or ""), str(e.get("stance") or "").lower()
            where = f"{cid} evidence[{i}] from {sid or '?'}"
            if st not in STANCES:
                c.add("bad-stance", f"{where}: stance {e.get('stance')!r}", "use supports, partial or disconfirms")
                continue
            if sid not in cites:
                c.add("evidence-not-cited", where,
                      "cite the source in the claim, or remove the evidence; it is not counted until cited")
                continue
            if sid not in by_id:
                continue
            pages = pages_for(sid)
            if pages is None:
                c.add("text-missing", f"{where}: no text copy", "add the source's text_file to its extraction record")
                continue
            before = c.quotes_found
            c.quote(where, e, pages)
            if c.quotes_found > before:
                counted[st].add(sid)
        cited_no_evidence = [s for s in cites if s in by_id and not any(s in v for v in counted.values())]
        for s in cited_no_evidence:
            c.add("cited-without-evidence", f"{cid} cites {s}",
                  "add a quote from it that bears on the claim, or drop the citation")
        if counted["supports"] and not counted["disconfirms"]:
            rating = "supported"
        elif counted["supports"] or counted["partial"]:
            rating = "partly supported"
        else:
            rating = "not supported"
        if rating in FIX:
            c.add(rating.replace(" ", "-"), f"{cid}: {str(cl.get('text', ''))[:80]!r}", FIX[rating])
        elif len(counted["supports"]) == 1:
            c.add("single-source", f"{cid} rests on {next(iter(counted['supports']))} alone",
                  "find a second independent source, or say the claim rests on one study")
        if counted["disconfirms"] and rating != "partly supported":
            c.add("disconfirming-evidence", f"{cid}: {', '.join(sorted(counted['disconfirms']))} disagree",
                  "write a contrast sentence beside the claim")
        rows.append({"id": cid, "text": cl.get("text", ""), "rating": rating,
                     "supports": sorted(counted["supports"]), "partial": sorted(counted["partial"]),
                     "disconfirms": sorted(counted["disconfirms"])})
    f = c.findings
    return {
        "read": {"claims": len(claims), "records": len(by_id), "quotes_checked": c.quotes_checked,
                 "quotes_found": c.quotes_found},
        "claims": rows,
        "findings": f,
        "verdict": "PASS" if not f else f"FIX {len(f)} issue(s)",
        "next_actions": ["Read every quote counted for a claim and confirm it says what the claim says.",
                         "Revise the claims listed above, then re-run."] if f else
                        ["Read every quote counted for a claim and confirm it says what the claim says."],
    }


def render(r: dict[str, Any]) -> str:
    rd = r["read"]
    L = [f"Claim check: {rd['claims']} claims, {rd['records']} extraction records, "
         f"{rd['quotes_found']}/{rd['quotes_checked']} checked quotes found", ""]
    for c in r["claims"]:
        L.append(f"{c['id']:5} {c['rating'].upper():17} supports {','.join(c['supports']) or '-'}  "
                 f"partial {','.join(c['partial']) or '-'}  disconfirms {','.join(c['disconfirms']) or '-'}"
                 f"  {str(c['text'])[:50]}")
    if r["findings"]:
        L += ["", "Findings:"]
        for i, f in enumerate(r["findings"], 1):
            L += [f"  {i}. [{f['rule']}] {f['input']}", f"     Fix: {f['fix']}"]
    L += ["", "Next actions:"] + [f"  {i}. {a}" for i, a in enumerate(r["next_actions"], 1)]
    L += ["", r["verdict"]]
    return "\n".join(L)


def main() -> int:
    p = make_parser(__doc__, "Rate draft claims against quoted evidence")
    args = p.parse_args()
    path = input_path(args)
    try:
        raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise read_failed(path, e)
    base = Path.cwd() if path == "-" else Path(path).resolve().parent
    report = build(parse_object(raw, path), base)
    emit(args, report, render(report))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(run(main))
