#!/usr/bin/env python3
"""
draft_profile.py - compare a draft's measurable style with samples of the user's own writing, and
report how much of the draft cites more than one source per sentence.

Measures, for the samples (pooled) and for the draft:
  words_per_sentence        mean sentence length in words
  sentences_per_paragraph   mean paragraph length (paragraphs are separated by blank lines)
  first_person_per_100      I, me, my, we, us, our per 100 words
  hedges_per_100            may, might, could, suggest(s), appear(s), likely, possibly, perhaps,
                            tend(s) per 100 words
  citations_per_sentence    author-year citations, (Ng, 2024; Okafor et al., 2023), Ng (2024),
                            and numbered citations [3], [4, 5]
  multi_cite_share          share of sentences citing two or more sources

Lines starting with "#" (headings, notes) are ignored.

A style measure is flagged when the draft differs from the samples by more than --margin (default
0.30, i.e. 30%) of the sample value (with a small floor, so a near-zero sample rate does not flag
every use). multi_cite_share is compared with --min-multi-cite-share (default 0.25): a lower share
points to a draft that describes studies one at a time instead of comparing them. Both thresholds
are heuristics, not published standards. Style also lives in word choice and argument, which these
counts do not measure.

Usage:
    python3 draft_profile.py profile.json
    python3 draft_profile.py profile.json --margin 0.4 --min-multi-cite-share 0.3 --format json

Input schema (paths relative to this file's folder):
{"samples": ["writing/my_article_2023.txt", "writing/my_chapter_2024.txt"],
 "draft": "writing/draft_section.txt"}

Exit codes: 0 no measure flagged, 1 findings, 2 unusable input (missing file, empty text).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from litreview_io import BadInput, emit, input_path, make_parser, parse_object, read_failed, run

FIRST = re.compile(r"\b(i|me|my|we|us|our)\b", re.I)
HEDGE = re.compile(r"\b(may|might|could|suggests?|appears?|likely|possibly|perhaps|tends?)\b", re.I)
PAREN = re.compile(r"\(([^()]*?[A-Za-z][^()]*?\b(?:1[5-9]|20)\d\d[a-z]?)\)")
NARRATIVE = re.compile(r"\b[A-Z][A-Za-z'\-]+(?: et al\.?| (?:and|&) [A-Z][A-Za-z'\-]+)? \((?:1[5-9]|20)\d\d[a-z]?\)")
NUMBERED = re.compile(r"\[(\d+(?:\s*[,–-]\s*\d+)*)\]")
ABBREV = re.compile(r"\b(et al|e\.g|i\.e|cf|pp|p|vs|Fig|No)\.")
FLOOR = {"words_per_sentence": 5, "sentences_per_paragraph": 1, "first_person_per_100": 0.5,
         "hedges_per_100": 0.5, "citations_per_sentence": 0.2}
ADVICE = {
    "words_per_sentence": ("split long sentences", "join short sentences where they share a claim"),
    "sentences_per_paragraph": ("split paragraphs at each new claim", "merge paragraphs that support one claim"),
    "first_person_per_100": ("cut first person to match your usual voice", "use first person as your samples do"),
    "hedges_per_100": ("remove hedges the evidence does not need", "hedge claims that rest on inference"),
    "citations_per_sentence": ("cite only where a claim needs support", "support more claims with citations"),
}


def sentences(text: str) -> list[str]:
    text = ABBREV.sub(lambda m: m.group(1).replace(".", "\u2024") + "\u2024", text)
    parts = re.split(r"(?<=[.!?])[\"')\]]?\s+(?=[A-Z\"'(\[])", " ".join(text.split()))
    return [p for p in parts if re.search(r"\w", p)]


def citations(sentence: str) -> int:
    n = 0
    for m in PAREN.finditer(sentence):
        n += len([x for x in m.group(1).split(";") if re.search(r"\d{4}", x)])
    n += len(NARRATIVE.findall(sentence))
    for m in NUMBERED.finditer(sentence):
        for part in m.group(1).split(","):
            a = re.split(r"\s*[–-]\s*", part.strip())
            n += (int(a[1]) - int(a[0]) + 1) if len(a) == 2 and int(a[1]) >= int(a[0]) else 1
    return n


def measure(text: str) -> dict[str, Any]:
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    sents = [s for p in paras for s in sentences(p)]
    words = sum(len(s.split()) for s in sents)
    if not sents or not words:
        raise BadInput("a text has no sentences")
    cites = [citations(s) for s in sents]
    per100 = 100 / words
    return {"words": words, "sentences": len(sents), "paragraphs": len(paras),
            "words_per_sentence": round(words / len(sents), 1),
            "sentences_per_paragraph": round(len(sents) / len(paras), 1),
            "first_person_per_100": round(sum(len(FIRST.findall(s)) for s in sents) * per100, 2),
            "hedges_per_100": round(sum(len(HEDGE.findall(s)) for s in sents) * per100, 2),
            "citations_per_sentence": round(sum(cites) / len(sents), 2),
            "multi_cite_share": round(sum(1 for c in cites if c >= 2) / len(sents), 2)}


def read_text(base: Path, rel: Any, what: str) -> str:
    if not isinstance(rel, str) or not rel.strip():
        raise BadInput(f"{what} must be a file path")
    p = base / rel
    try:
        t = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise read_failed(str(p), e)
    if not t.strip():
        raise BadInput(f"{p} is empty")
    return t


def build(state: dict[str, Any], base: Path, margin: float, min_multi: float) -> dict[str, Any]:
    samples = state.get("samples")
    if not isinstance(samples, list) or not samples:
        raise BadInput("'samples' is missing or empty: list 2-3 files of your own published writing")
    sample = measure("\n\n".join(read_text(base, s, "each sample") for s in samples))
    draft = measure(read_text(base, state.get("draft"), "'draft'"))
    findings = []
    if len(samples) < 2:
        findings.append({"rule": "one-sample", "input": f"{len(samples)} sample",
                         "fix": "add a second sample of your writing so one text does not set the profile"})
    rows = []
    for k, floor in FLOOR.items():
        s, d = sample[k], draft[k]
        tol = margin * max(s, floor)
        off = abs(d - s) > tol
        rows.append({"measure": k, "samples": s, "draft": d, "flagged": off})
        if off:
            findings.append({"rule": f"style-{k}", "input": f"draft {d} vs samples {s} (margin {tol:.2f})",
                             "fix": ADVICE[k][0] if d > s else ADVICE[k][1]})
    multi_low = draft["multi_cite_share"] < min_multi
    if multi_low:
        findings.append({"rule": "descriptive", "input": f"multi_cite_share {draft['multi_cite_share']} "
                         f"below {min_multi}",
                         "fix": "open paragraphs with a claim that spans two or more studies and compare them"})
    return {
        "thresholds": {"margin": margin, "min_multi_cite_share": min_multi, "note": "heuristics"},
        "samples": sample, "draft": draft, "comparison": rows,
        "multi_cite_share": {"draft": draft["multi_cite_share"], "minimum": min_multi, "below": multi_low},
        "findings": findings,
        "verdict": "PASS" if not findings else f"FIX {len(findings)} issue(s)",
        "next_actions": ["Run claim_check.py on the draft's claims.",
                         "Check every sentence against references/composition-rules.md."],
    }


def render(r: dict[str, Any]) -> str:
    s, d = r["samples"], r["draft"]
    L = [f"Draft profile: samples {s['words']} words / {s['sentences']} sentences; "
         f"draft {d['words']} words / {d['sentences']} sentences", "",
         f"{'measure':26} {'samples':>8} {'draft':>8}"]
    for row in r["comparison"]:
        L.append(f"{row['measure']:26} {row['samples']:>8} {row['draft']:>8}  {'FLAG' if row['flagged'] else ''}")
    m = r["multi_cite_share"]
    L.append(f"{'multi_cite_share':26} {'':>8} {m['draft']:>8}  (minimum {m['minimum']})"
             + ("  FLAG" if m["below"] else ""))
    if r["findings"]:
        L += ["", "Findings:"]
        for i, f in enumerate(r["findings"], 1):
            L += [f"  {i}. [{f['rule']}] {f['input']}", f"     Fix: {f['fix']}"]
    L += ["", "Next actions:"] + [f"  {i}. {a}" for i, a in enumerate(r["next_actions"], 1)]
    L += ["", r["verdict"]]
    return "\n".join(L)


def main() -> int:
    p = make_parser(__doc__, "Compare a draft's style with your own writing")
    p.add_argument("--margin", type=float, default=0.30, help="relative difference flagged (default 0.30)")
    p.add_argument("--min-multi-cite-share", type=float, default=0.25,
                   help="lowest share of sentences citing 2+ sources before flagging (default 0.25)")
    args = p.parse_args()
    if args.margin <= 0:
        raise BadInput("--margin must be above 0")
    if not 0 <= args.min_multi_cite_share <= 1:
        raise BadInput("--min-multi-cite-share must be between 0 and 1")
    path = input_path(args)
    try:
        raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise read_failed(path, e)
    base = Path.cwd() if path == "-" else Path(path).resolve().parent
    report = build(parse_object(raw, path), base, args.margin, args.min_multi_cite_share)
    emit(args, report, render(report))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(run(main))
