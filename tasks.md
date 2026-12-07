# tasks.md

In-flight work on the method itself. One of the three root files, because it answers "what is
happening right now?" without being asked.

## Conventions

Detail lives in `decisions/`; status lives here. Mark user-owned items explicitly. Archive completed
workstreams into `decisions/` at boundaries.

---

## Conform ContextEng to the taxonomy (2026-07-29)

Tracking `decisions/2026-07-29 - Conform ContextEng to the groundwork archetype.md`.

- [x] Install the reference guard + fixture suite + CI `[completed]` — green before the moves, so the restructure was verified rather than trusted
- [x] `docs/UV Setup.md` → `runbooks/` `[completed]` — a step-by-step operator procedure, misfiled since it was written
- [x] `prompts/` → `specs/` `[completed]` — machine-fetched text whose paths are API; the guard caught all 10 stale references
- [x] Bucket READMEs in every directory `[completed]` — membership test verbatim, pointing at the archetype for the canonical text
- [x] `CLAUDE.md` gains "The tree" as a first-class section `[completed]` — placement procedure, per-bucket permissions, source precedence, post-`/clear` reading order
- [x] Re-vendor `CLAUDE.md` into groundwork and confirm `contract-sync` green `[completed]` — verified 2026-09-03: CLAUDE.md/settings.json/env.example byte-identical, last 10 daily runs green

## Replace FSIregulation.md with a validated corpus (2026-09-17)

Tracking `decisions/2026-09-17 - Replacing FSIregulation.md with a validated corpus.md`.

- [x] Survey the replacement, its taxonomy placement and its inbound references `[completed]` — found two demonstrable defects in the current file (duplicate citation URL, authority/host mismatch) and one legislative-status error
- [x] Fix the defects the survey found `[completed]` — each Act points at its own subchapter; MSRB points at msrb.org; HIPAA, NIST, GDPR and AML moved out of "Global"; GENIUS Act added, and the 2022–23 stablecoin bills marked not enacted. Also found and fixed: 17 dead links and a withdrawn SEC proposal presented as law
- [x] Where generated machine-consumable JSON lives `[completed]` — the record's recommendation, at `specs/fsi/export/` (`dist/` is gitignored repo-wide); exception recorded in `specs/README.md`. **Owner to confirm**
- [x] Toolchain, schemas and validator with a fixture per failure mode `[completed]` — `utils/fsi_corpus.py`, 20 case fixtures, `make fsi-check`, CI `fsi-corpus.yml`
- [x] Seed corpus, Layer 1, seven auditability instruments `[completed]`
- [x] Rendering, export, link verification, coverage report `[completed]` — `docs/FSIregulation.md` generated at the same address, plus `docs/regulations/{us,eu}.md` and `specs/fsi/export/corpus.json`
- [x] Obligations for the seven, every source fetched and every duration quoted `[completed]` — 34 obligations; quotes compared verbatim against source text retrieved 2026-09-18
- [x] Controls and AWS bindings `[completed]` — 11 controls; every obligation has at least one
- [x] Re-vendor `CLAUDE.md` after its FSI bullet repoints `[completed]` — not needed, because the address did not move
- [ ] **User-owned:** human/counsel review of the 34 obligations before relying on them `[pending]`
- [ ] Flip the decision record to `Shipped` once this work is merged `[pending]`
- [ ] Next cluster: model risk and AI governance, then operational resilience and third-party risk, UK, EU core `[pending]`

## Add the UK, EU level 1 and New York cybersecurity references to the corpus (2026-12-06)

- [x] 27 unmigrated references added to `specs/fsi/holding.yaml` `[completed]` — 17 CFR part 242; NY DFS Cybersecurity Resource Center and the 23 NYCRR Part 500 text; 19 EU level 1 texts on EUR-Lex (MiFID II, DORA and GDPR were already held); and a new United Kingdom jurisdiction with the FCA Handbook, PRA Rulebook, Takeover Code, FSMA 2000 and UK MAR. Every address tested 2026-12-06: the EUR-Lex ones answer HTTP 202 to a checker and are recorded `blocked`, the rest answer 200.
- [x] Registry and schema extended to carry them `[completed]` — jurisdiction `UK`, four UK authorities, and the topic `artificial-intelligence` for the AI Act.
- [x] The one dead reference repaired `[completed]` — the FinCEN advisory dated May 2020 in its address is FIN-2019-A003 of 9 May 2019, at a working address.
- [x] These began as hand edits to `docs/FSIregulation.md` made on 2026-12-04, before the generated corpus was pulled. They were ported into `specs/fsi/` and the hand edits dropped. `make fsi-check` and `make check-links` pass.

## Build the knowledge-base corpus from the FSI references (2026-12-06)

Consumer and design: xact.ai `decisions/2026-12-06 - Regulatory Knowledge Base.md`. Uncommitted.

- [x] Source manifest `[completed]` — `specs/fsi/sources.yaml`: the 139 cited addresses are 115 distinct pages, answered by 107 sources, each with a licence class and either a fetch or a reason it is held out. Schema, `utils/fsi_sources.py`, 12 failure-mode fixtures; runs inside `make fsi-check`.
- [x] Fetch and normalise `[completed]` — `utils/fsi_fetch.py`, `make fsi-fetch`: eCFR, US Code and public laws on govinfo, Federal Register, EU Publications Office, legislation.gov.uk, HTML and PDF. 85 sources ingested, 22 held as pointers, 0 failed; 16,109 documents in `scratch/fsi-kb/` since 2026-12-07, when long sections began splitting at 4,000 characters on top-level paragraphs with each part naming the paragraphs it falls under (9,758 before). 12 parser tests on fixtures.
- [x] Quote verification against live sources is now automatic `[completed]` — the build fails unless each obligation's quote is found verbatim in the text fetched for it. 31 of 34 found; the 3 FINRA Rule 4511 obligations are held out with their source.
- [x] Link rot found by the fetch, repaired `[completed]` — three FinCEN addresses had moved since 2026-09-18 (old addresses kept under `replaces`); CFTC press release 8051-20 answers 200 with an empty listing and is recorded `broken`; `whistleblowers.gov` refuses retrieval and is held as a pointer.
- [ ] **User-owned:** check the terms of the 20 sources held out for licence (FINRA, MSRB, PCAOB, NAIC, FCA, PRA, Takeover Panel, Westlaw, NY DFS site pages, EU agency site pages) `[pending]`
- [ ] **User-owned:** nominate documents beneath the open-ended portals; only their landing pages are ingested `[pending]`

## Open

- [ ] `vision/` — not created. Nothing here is aspirational positioning yet, and an empty directory is a claim that isn't true `[pending]`
