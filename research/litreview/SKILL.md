---
name: litreview
description: >
  Literature review for academic and R&D research: overview, search strategy,
  source assessment, extraction from PDFs, definitions, synthesis, claim
  checking and drafting. Use when conducting a systematic literature review,
  building a bibliography, updating an older review, finding evidence for a
  claim, or drafting a review section. Builds broad and narrow Boolean queries
  per database, imports RIS/BibTeX exports, triages sources, checks quotes
  against source texts, and builds a theme evidence table with gaps.
license: MIT + Commons Clause
metadata:
  version: 1.1.0
  author: borghei
  category: research
  domain: research
  updated: 2026-12-16
  tags: [literature-review, research, citation, synthesis, prisma, academic]
---

# Literature Review

A structured literature-review skill grounded in PRISMA-style protocols
(adapted for non-medical fields), source-assessment frameworks, and
thematic synthesis patterns.

## When to use this skill

- Conducting a **systematic literature review** on a specific question
- Building a **research bibliography** for a paper, report, or grant
- Performing a **scoping review** to map a field
- Auditing an existing review for **gaps, bias, or methodological flaws**
- **Updating an older review** with recent work
- Finding **evidence for a claim** that has none
- **Drafting a review section** in the user's own style
- Synthesizing findings from a **structured set of sources**
- Preparing a **research-grounded section** of a longer report

## Inputs the advisor expects

- Research question(s) — specific, answerable
- Inclusion / exclusion criteria, each with a one-sentence reason
- Time bound (e.g., past 5 years), with its reason
- Geographic / domain bound
- Source types accepted (peer-reviewed, gray literature, conference)
- Existing seed sources (if any)
- Key terms the review must define
- For drafting: 2-3 samples of the user's own published writing, target length, citation style

## Clarify First

Before building the review, settle the inputs below. When one is missing or vague and would change the result, ask about it; when it wouldn't, use a sensible default and say which one you used.

- **Research question (PICO frame):** makes search and synthesis tractable; vague questions yield unfocused reviews.
- **Review type (systematic, scoping, or narrative):** sets rigor, criteria stringency, and output structure (e.g. whether a PRISMA flow is needed).
- **Inclusion / exclusion criteria (year range, source type, methodology), each with a one-sentence reason:** drives screening and reproducibility; the reasons go in the methods section. Claude may draft the reasons; the user confirms or edits them before searching.
- **Synthesis goal (answer a specific question vs map a field):** selects the synthesis approach.

Ask about the two or three inputs that matter most for this request, not the whole list. If the user wants a result straight away, produce it and state your assumptions at the top.

## Commands

Run from the skill folder. Each tool reads a JSON file (`import_records.py` reads RIS or BibTeX) (positional or `--input`, `-` for stdin), supports `--format text|json` (`markdown` is an alias of `text`; `--json` is an alias of `--format json`) and `--output FILE`. Schemas are in each script's `--help`; working inputs are in `assets/`.

### 1. Plan the search

```bash
python3 scripts/search_strategy_builder.py assets/sample_question.json
```

Real output (excerpt):

```
Core concepts (broad query): population, intervention
[PubMed]
  broad:  ("adults with type 2 diabetes" OR T2DM OR "type 2 diabetes mellitus")[Title/Abstract] AND ("time-restricted eating" OR "intermittent fasting")[Title/Abstract]
  narrow: ... AND ("standard diet" OR "caloric restriction")[Title/Abstract] AND (HbA1c OR "glycemic control" OR "glycated hemoglobin")[Title/Abstract]
...
Criteria (paste into the methods section):
  ID   Kind     Rule | Reason
  I1   include  adults aged 18 or over with type 2 diabetes | the question's population
PASS
```

Writes a broad query (core concepts only; set `core_concepts`, default the first two in the frame) and a narrow query (every concept) for each database, a criteria table with reasons, and the key terms to define. Supported databases include PubMed, Scopus, Web of Science, Embase, PsycInfo, EBSCO, ScienceDirect and Gale; for EBSCO, ScienceDirect and Gale it prints where to enter the query and what the vendor documents (`references/search-strategy-and-prisma.md` section 12). It flags empty or single-synonym concepts, unknown databases, a single database, inverted year ranges, missing filters, criteria or filters without a reason, and a broad query that equals the narrow one. Year, language and study-type filters are listed, not encoded in the queries: set them in each database.

### 2. Run the searches and import the results

The scripts never query a database. Run the queries by one of three routes (details: `references/search-strategy-and-prisma.md` section 12), and log database, date, exact query and hit count for each:

1. **The database's own interface:** the user runs the queries and exports RIS or BibTeX.
2. **A browser tool:** if Claude has a browser tool and the user has logged in to the database through their library, Claude enters each query, records the hit count and uses the database's export function. The user logs in; Claude never handles credentials. Check the library's licence terms on automated use. Wait between queries; stop at a rate-limit page; record which queries ran and resume from the first that did not.
3. **A search connector**, if one is connected: its results add to the database searches and do not replace them.

```bash
python3 scripts/import_records.py assets/sample_export.ris --add assets/sample_export.bib
```

Real output (excerpt):

```
Import: 4 records read, 1 duplicates removed, 3 kept
S-001  2024  10.0000/example.2024.014          Time-restricted eating and HbA1c: a randomised trial
...
PASS
```

`--format json` output is the source scorer's input file. Duplicates are removed by DOI, or by title and year when there is no DOI. Quality fields are left blank for the scorer to report as "not recorded".

### 3. Triage sources

```bash
python3 scripts/source_quality_scorer.py assets/flawed_sources.json
```

Real output (excerpt):

```
S-001  EXCLUDE       met 6/6 recorded, 0 not recorded  Time-restricted eating and HbA1c: a randomised trial
S-003  CANNOT DECIDE met 0/0 recorded, 6 not recorded  Untitled import with no metadata
Seminal sources (recency not applied):
  S-004  1998  Claimed foundational paper with no link  NO DOI OR URL
Age profile (include + candidate, not seminal): 0/0 within 5 years, recent share n/a, median age n/a, no minimum set
FIX 4 source(s)
```

Six checks per source (methodology, sample, peer review, reproducibility, recency, citation rate). A missing field is "not recorded", never a pass or a fail. There is no composite score; the decision rules are in the script's `--help` and are an internal heuristic. Recency and citation-rate thresholds (`--max-age`, 3 citations per year) are heuristics.

- **Seminal sources:** a source marked `"seminal": true` skips the recency check ("not applicable"), needs a `doi` or `url`, and is listed separately. A review with no seminal source is flagged.
- **Age profile:** the share of include and candidate sources (not seminal) published within `--recent-window` years (default 5), and their median age. `--min-recent-share` (0-1) makes a low share a finding; it is off by default.

### 4. Read the included sources

For each include or candidate source, Claude reads the PDF and writes an extraction record (`assets/extraction_template.json`): a summary at the length the user asks for, method, sample, limitations, the scorer's quality fields, theme findings with a stance, and definitions. Every item carries a verbatim quote of under 15 words and its page. A field the paper does not report is marked `NOT REPORTED`. Answer any question about a paper from the paper itself, with page numbers, never from memory.

```bash
python3 scripts/extraction_check.py assets/flawed_extraction.json
python3 scripts/extraction_check.py assets/sample_extraction.json --sources-out sources.json --tagged-out tagged.json
```

Real output (excerpt):

```
Read: 3 records; 4/6 checked quotes found
  time-restricted eating | NOT CHOSEN | -, p- | - | Ng 2024 p1; Okafor 2023 p1
  1. [quote-not-found] S-001 (Ng 2024) evidence.method_described: 'participants were blinded to allocation'
FIX 10 issue(s)
```

The script cannot read PDFs (the standard library has no PDF reader). Each record names a text copy of its PDF, made by Claude or by `pdftotext -layout`; with pdftotext's page breaks, page numbers are checked too. It checks every quote, flags long quotes and missing pages, flags key terms no source defines, terms defined in different ways with no adopted definition, and second-hand definitions, and prints a definitions table. `--sources-out` and `--tagged-out` write the scorer's and synthesis builder's inputs.

### 5. Synthesise themes

```bash
python3 scripts/thematic_synthesis_builder.py assets/flawed_tagged.json
```

Classifies each theme as strong, moderate, contested, disconfirmed, anecdotal or gap by counting supporting and disconfirming sources by quality, and reports tagging problems (unknown theme, bad stance, missing quality). Themes listed in `overview_themes` (from the overview, see workflows) that no source addresses are reported as `overview-not-found`: either the search missed them or the overview was wrong.

### 6. Check claims

```bash
python3 scripts/claim_check.py assets/flawed_claims.json
```

Real output (excerpt):

```
C1    SUPPORTED         supports S-001  partial -  disconfirms -  Adherence to time-restricted eating is high.
C2    PARTLY SUPPORTED  supports -  partial S-001  disconfirms -  Time-restricted eating lowers HbA1c more than calo
C3    NOT SUPPORTED     supports -  partial -  disconfirms -  Benefits persist beyond two years.
```

Rates each claim from quotes found in its cited sources' text copies. Flags a claim resting on one source, disconfirming evidence (write a contrast sentence), citations with no extraction record or no quote, and evidence from uncited sources. The rating counts quotes; whether a quote supports its claim is the user's call.

### 7. Profile a draft

```bash
python3 scripts/draft_profile.py assets/flawed_profile.json
```

Compares the draft with samples of the user's writing on sentence length, paragraph length, first person, hedges and citations per sentence (flagged beyond `--margin`, default 30%), and reports the share of sentences citing two or more sources (flagged below `--min-multi-cite-share`, default 0.25; a low share points to description instead of synthesis). Both thresholds are heuristics.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | no findings (the verdict line says `PASS`) |
| 1 | findings to act on (the verdict line says `FIX n ...`) |
| 2 | unusable input: missing file, empty, not JSON, not an object, wrong field types (one-line `error:` on stderr) |

## Decision frameworks

### Search strategy — the PICO frame
- **P**opulation / problem
- **I**ntervention / phenomenon of interest
- **C**omparator (if relevant)
- **O**utcome

A well-framed question makes search and synthesis tractable.

### Inclusion / exclusion criteria
- Year range
- Language
- Source type (peer-reviewed, gray, conference, preprint)
- Methodology (empirical, theoretical, review)
- Geographic scope
- Quality threshold

Publish criteria up front; apply consistently.

### Source quality dimensions

| Dimension | Question |
|-----------|----------|
| Methodology | Is the method sound? |
| Sample / dataset | Is it adequate for the claim? |
| Peer review | Has it been peer-reviewed? |
| Reproducibility | Is data / code available? |
| Recency | Is it current? |
| Citation impact | Has it been cited / accepted? |

A single sub-dimension is rarely fatal; the combination matters.

### Synthesis approaches

| Approach | When |
|----------|------|
| Narrative synthesis | Heterogeneous sources; explanatory |
| Thematic synthesis | Multiple sources address common themes |
| Meta-analysis | Quantitative, comparable studies |
| Realist synthesis | Complex interventions; context-mechanism-outcome |
| Scoping review | Mapping a field rather than answering specific question |

For most non-clinical fields, **thematic synthesis** is the default.

## Common engagements

### "Help me build the literature review for my paper"
1. **Overview.** Claude writes an overview of the topic from `assets/overview_template.md`: phases, research traditions, changes in method, fields that study it, open debates, terms found. It is labelled as Claude's recall with its knowledge cutoff, is never cited, and is read before searching.
2. **Seminal papers.** Claude lists 3-5 candidate seminal papers, each with a DOI or link. Each stays unverified until the user opens the link and confirms it is the paper named; only then is it marked `"seminal": true`.
3. Frame the research question (PICO); take concepts and synonyms from the overview's "terms found".
4. Define inclusion and exclusion criteria, each with a reason, and the key terms to define.
5. Identify search databases / repositories; build broad and narrow queries (command 1).
6. Run the searches by one of the three routes; import and deduplicate the exports (command 2).
7. Screen titles + abstracts (command 3); full-text the candidates.
8. Read each included source and write its extraction record; check it (command 4).
9. Synthesize (command 5), entering the overview's strands as `overview_themes`.
10. Write: definitions, gaps, themes, contribution (see "Draft a section").

### "Update my existing review"
1. Score the old reference list (command 3) and read its age profile; mark seminal works.
2. Rerun the search strategy with `year_min` set to the date of the old search.
3. Claude may suggest newer papers, each with a DOI or link; each stays unverified until the user checks it.
4. If the recent share is low: check the date of the last search and rerun from that date if time has passed; add newer terms to the search; if neither applies, record that the field has published little recently.

### "Support a claim"
1. Split the claim into its parts.
2. Search the extraction records already made for quotes that support each part.
3. If none: build a targeted query (command 1) and run it by one of the search routes. New sources stay unverified until read and extracted (command 4).
4. Search for evidence against the claim as well.
5. Run `claim_check.py`. If no support is found, narrow the claim or mark it as the author's own inference.

### "Draft a section"
Inputs: the section topic, the evidence table (extraction records and synthesis output), 2-3 samples of the user's own published writing, target length, citation style.
1. Open each paragraph with a claim that spans two or more studies.
2. Cite only sources whose extracted quotes support the claim.
3. Give each contested theme a contrast sentence beside the related claim.
4. Keep the author's own inferences in separate sentences from claims attributed to a source.
5. Use the definitions table for key terms.
6. Run `draft_profile.py` against the writing samples and revise.
7. List the draft's claims and run `claim_check.py`; revise and re-run.
8. Check every sentence against `references/composition-rules.md`, rewrite each that fails, and test the rewrites again. Report the number of sentences checked and the rule number behind each rewrite.

Many journals require authors to disclose AI-assisted drafting: check the target journal's policy.

### "Audit my draft literature review"
1. Check the search strategy: reproducible? comprehensive?
2. Check inclusion criteria: applied consistently?
3. Check synthesis: themes substantiated?
4. Check gap identification: real gaps, or convenient?
5. Check citation balance: not over-relying on a single source / group.

### "Map the landscape of [research area]"
1. Conduct a scoping review (different from systematic).
2. Less stringent quality criteria; broader scope.
3. Goal: map the field, not answer specific question.
4. Output: themes, gaps, key authors, key venues.

## Anti-patterns to avoid

- **Search strategy that's "Google Scholar for keywords."** Not reproducible.
- **Inclusion criteria written after seeing results.** Cherry-picking.
- **Synthesizing only confirming sources.** Bias.
- **Citing without reading.** Cite chains repeat errors.
- **No quality scoring.** All sources weighted equally.
- **No gap discussion.** Reader can't see what's not known.
- **Over-reliance on one author / group / venue.** Hidden bias.
- **No PRISMA-style flow diagram (for systematic reviews).** Process opaque.

## Scope & Limitations

**In Scope:**
- A pre-search overview and candidate seminal papers written by Claude from recall, labelled as unverified
- Search strategies from a PICO-style question with `search_strategy_builder.py`: broad and narrow Boolean query strings per database, criteria with reasons, filters and a PRISMA-style log template
- Running searches through a browser tool or search connector when the user has one (Claude does this; the scripts do not), and importing RIS/BibTeX exports with `import_records.py`
- Extraction records from source PDFs, checked against text copies with `extraction_check.py`, including definitions of key terms
- Claim checking (`claim_check.py`) and draft style profiling (`draft_profile.py`), with the composition rules for drafts
- Source scoring on six quality dimensions (methodology, sample, peer review, reproducibility, recency, citation impact) plus relevance with `source_quality_scorer.py`, triaged to include, exclude or read in full
- Theme-by-source evidence tables with `thematic_synthesis_builder.py`, showing well-supported, contested and gap themes
- Guidance on inclusion criteria, PRISMA discipline adapted for non-medical fields, and choosing among narrative, thematic, scoping and other synthesis approaches

**Out of Scope:**
- Retrieving full texts behind paywalls, and logging in to databases. The user logs in; Claude never handles credentials.
- Meta-analysis statistics and effect-size pooling (see `data-analytics/statistical-analyst/` for general statistics)
- Patent prior-art searching (see `research/patent/`)
- Writing grant proposals that build on the review (see `research/grants/`)

**Important Caveats:**
- The tools have no database or network access and cannot read PDFs. Source metadata, theme tags and findings come from exports, extraction records or the user, and quality scores are heuristics built from that metadata.
- The overview and the seminal-paper list come from Claude's memory and can be wrong or name papers that do not exist. They are labelled as recall and checked against sources.
- The claim and draft checks count quotes and measure style; whether a quote supports a claim is the user's judgement.
- The output is not a registered systematic review protocol. Pre-registration, dual independent screening and a formal risk-of-bias tool are steps the user must do separately.
- Database syntax and coverage change over time, so generated queries need testing in each database before use.

## References

- `references/search-strategy-and-prisma.md` — search patterns, PRISMA discipline, broad and narrow queries, criteria reasons, running searches, updating a review
- `references/source-quality-assessment.md` — quality dimensions, common assessments, finding seminal works
- `references/synthesis-and-citation-management.md` — synthesis approaches, citation hygiene, definitions, drafting from the evidence
- `references/composition-rules.md` — the 17 composition rules applied to every draft sentence

## Assets

- `assets/overview_template.md` — the pre-search overview, labelled as recall
- `assets/extraction_template.json` — one extraction record per included source
- `assets/sample_*.json`, `flawed_*`, `malformed_*` and `assets/texts/`, `assets/writing/` — fictional test inputs for every command (`assets/contract.json`)

## Related skills

- `research/grants` — grant proposals built on literature
- `research/patent` — IP-focused literature search
- `research/dossier` — intelligence research patterns
- `product-team/research-summarizer` — synthesizing qualitative research
