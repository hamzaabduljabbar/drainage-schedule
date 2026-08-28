# Stormwater Drainage Schedule Generator — Review Packet

**Self-contained record for an independent reviewer.** Regenerated from the current
implementation (no stale text carried forward). Covers scope, test data, the
evidence-ingest + cross-family extraction implementation, the ground-truth accuracy
harness, and honest limitations.

- **Region:** UK. **Status:** Phase 1 + schedule-table Phase 2 **closed as a
  controlled development milestone** (reviews #2–#5 applied). Experimental
  reconciliation may begin; no trusted "green" confidence until the drawing-level
  holdout + independent-verification bar (§8) is met.
- **Versions:** `phase1-0.2.0` + `phase2-0.2.0` (recorded together; a per-run
  extraction-config fingerprint also covers package/Python/SQLite versions, source
  hashes, and git commit).
- **Tests:** **38 passing** — `test_phase1.py` (24, incl. raster refusal +
  partial-document reuse regression), `test_phase2.py` (14) — plus a hardened
  ground-truth **accuracy harness** (`test_accuracy.py`) reporting **zero
  numeric/categorical disagreements on covered fields**, 100% precision-on-covered,
  no conflicting duplicates, across three consultant families.
- **What this is NOT yet:** an autonomous scheduler, a reconciliation/derivation
  engine, or a system validated beyond the schedule tables of a few drawing
  families. No processing-time or auto-approval claims are made.

---

## 0. Direction (corrected across two prior reviews)

Positioned as an **assisted, auditable extraction tool**: it extracts a drainage
schedule with cell- and token-level provenance and per-field parse status,
auto-fills what it can read cleanly, and leaves everything else visibly flagged.
Reviews #2 and #3 have been applied — see §7 for the point-by-point responses.

Core engineering boundary: **evidence now, truth later.** Phase 1/2 record what the
document literally contains, with provenance; reconciliation, derivation, and
confidence are deferred to later phases that read this evidence and never overwrite
it.

---

## 1. Phase 0 — supported scope (tiered)

Per reviews #3 and #5, tiers require **measured recall**, not just ground-truth
availability and absence of mismatches:

**Tier A — supported** (independently-verified GT, no critical mismatch, **≥95%
recall** on required fields on a locked holdout): *nothing formally qualifies yet* —
GT is not independently verified and there is no holdout. **Copeland pipe-schedule
fields (length/dia/slope/inverts, 100% recall) are the closest candidate** once
independent verification + holdout exist.

**Tier B — accepted candidate** (parser accepts the layout, emitted values validate
on development fixtures, but recall / diversity / independent verification are
insufficient): the manhole-schedule primary levels across all three families;
foul/surface split schedules (`MHF/MHS`, `PNF/PNS`); nested headers; combined
cover-level/depth cells. Low-recall fields (consultant-2 depth/dia, consultant-3
connection-level invert/dia) are explicitly Tier B.

**Tier C — experimental / out of scope for v1** (refused or not attempted):
- **Scanned/raster** PDFs → refused with a non-zero exit unless `--allow-raster`.
- Drawing **revision** reconciliation across sheets.
- Long-section *graphics*, borderless/rotated tables, OCR/vision.
- Non-UK conventions (parametrised, untested).

**Governing safety metric:** *false-green rate* — a wrong value presented as
trustworthy. The accuracy harness (§6) measures it directly; current value is **0**
on covered fields. Evaluation is split **by drawing**, never by row.

---

## 2. Test drawings (provenance)

Real, public UK vector drainage drawings in `test-drawings/`.

| File | Source | Type | Role |
|---|---|---|---|
| `copeland-longsections-mh-schedule.pdf` | Copeland BC, **k39288-12** (RG Parkins) | long-sections + **manhole & pipe schedules** | Primary + Tier-A ground truth |
| `copeland-drainage-1of2.pdf` | Copeland BC, **7503-pl01** | drainage layout **plan** | Extra plan-view fixture |
| `consultant2-foul-surface-schedules.pdf` | docs.planning.org.uk | **foul + surface** manhole & pipe schedules | 2nd family; Tier-A/B ground truth |
| `consultant3-ribblevalley-mh-schedule.pdf` | Ribble Valley BC, 18/0529 | manhole schedule, **nested header** | 3rd family; Tier-A ground truth |
| `Option 1/2 W24178-...pdf` | user-supplied | UK drainage **strategy plans** | plan-view / single-witness fixture |

> Third-party drawings, included only as extraction test fixtures; their authors'
> copyright applies.

---

## 3. Evidence model (Phase 1)

`ingest_runs → documents → pages → {text_tokens, geometry_elements,
table_regions → observations}`, plus `review_issues` and `run_meta`. DDL in
`scripts/phase1_schema.sql`.

- **One database per run.** A fresh ingest replaces prior evidence in that DB
  (`init_db(..., fresh=True)`). `ingest_runs` records the run's timestamp, package
  versions, tool version, and `config_hash`. (No cross-run append history is
  claimed — see §7 review-#3 findings 2–3.)
- **Provenance per observation:** `value_raw` (verbatim), `value_text`
  (normalised), `value_num` (only when the cell is a clean number), `unit`,
  `parse_status`, `source_view` (with foul/surface network where inferable),
  `table_bbox`, **`cell_bbox`** (exact table cell), **`token_bbox`** (tightest box
  of the contributing token(s) — asserted to lie inside the cell box, by test).
- **Numeric safety:** `parse_status ∈ {exact, normalized, ambiguous,
  structured_heuristic, non_numeric, failed}`. A cell with several numbers →
  `ambiguous`, `value_num` NULL. No silent first-pick.
- **Unsupported input:** a fully text-less document is refused (`UNSUPPORTED
  INPUT`, non-zero exit) unless `--allow-raster`. A **mixed** vector/raster
  document gets `status='partial'` and a **mandatory `blocker` review issue** —
  downstream stages may not silently export from it.
- **Reproducibility:** an **extraction-config fingerprint** (not a complete build
  fingerprint) — `config_hash` covers `CONFIG`, package + Python + SQLite versions,
  phase versions, table settings, **SHA-1 of `phase1_ingest.py` + `phase2_extract.py`
  + `header_profiles.py` + `phase1_schema.sql`**, and the git commit when available.

Reserved / honest: `text_tokens.rotation` is left unset (not fabricated);
`reversal_candidate` is a labelled hypothesis, not a correction; a non-table text
page is tagged `plan_candidate` (not trusted — real page classification is later
plan-view work); `source_view` network tags are **inferred** from the table title.

---

## 4. Phase 1 result (primary fixture) + overlay

```
python scripts/phase1_ingest.py "test-drawings/copeland-longsections-mh-schedule.pdf" \
  --db out/copeland.db --overlay out/copeland_overlay.png
```

Captures 12 pits (`S01–S12`) and 11 pipes (`PN1.000–PN2.006`) with cell + token
provenance and parse status. `out/copeland_overlay.png` renders the page with the
two schedule tables boxed (auto-classified), **each evidence cell boxed (orange)**,
text tokens, and `reversal_candidate` tokens — visual QA confirms alignment at
page, table, and cell level for this fixture.

---

## 5. Phase 2 — cross-family extraction (config-driven)

The Copeland-specific classifier/mapper was replaced by a data-driven layer so a
new consultant is a **centralized profile change** in `header_profiles.py`
(synonyms/id patterns/network rules) rather than edits scattered through the
extractor. (It is still a Python-source edit, not yet external YAML — see §7.)

`scripts/phase2_extract.py` handles, uniformly:
- flat **and nested multi-row** headers (`collapse_header`);
- consultant synonyms (`{Node, Manhole Ref., Manhole Number} → node`, etc.);
- one-row-per-entity **and** stacked-cell layouts (N ids per cell);
- **y-position-aware** alignment of stacked values to their id (not index-based),
  which **rejects ambiguous associations** rather than risk a positional shift;
- row-pair continuation rows (e.g. a coordinate line) — skipped;
- combined cover-level/depth cells — split **only when the column header itself
  names depth/soffit**, using the actual contributing tokens, marked
  `structured_heuristic`;
- foul/surface network tagging from the title.

Result across three families (was 1 family in Phase 1):

| Fixture | Layout challenge | Pits | Pipes |
|---|---|---|---|
| copeland | stacked pipeline cells | 12 | 11 |
| consultant2 | spelled-out headers, foul+surface | 20 | 24 |
| consultant3 | nested header, combined CL/depth | 11 | 0¹ |

¹ Ribble Valley embeds pipe data in the manhole Connections/Inverts columns; that
is deferred to reconciliation, not extracted as a pipe schedule.

---

## 6. Ground-truth accuracy harness (development signal, not yet a validated benchmark)

`tests/ground-truth/*.csv` hold expected values **manually transcribed from renders
of the schedule tables** (not produced by the extractor). **Verification status
(honest):** transcribed by the tool author with extractor output not consulted, but
**without a second independent checker** — i.e. *manually-transcribed ground truth
pending independent verification*, a development signal, not a validated benchmark.
`tests/test_accuracy.py` compares the **full** extracted output against them and
reports, with explicit denominators: numeric + **categorical** (node/material)
match/mismatch/missing, **precision-on-covered**, **conflicting-duplicate**
detection, and **unexpected extracted entities**.

Coverage: **83 entities (47 pits + 36 pipes), ~285 field-level checks** across the
three families. Result (exact-match recall; **mismatch = false-green candidate**):

| Family | pits | cl_m | il_m | depth_m | dia | pipes | length | dia | slope | us_il | ds_il |
|---|---|---|---|---|---|---|---|---|---|---|---|
| copeland | 12/12 | 9/12² | 1/1 | 12/12 | 10/10 | 11/11 | 11 | 11 | 11 | 11 | 11 |

Copeland pipes also score **categorical** us/ds node ids (10/11 each; the one
"missing" is a `Junction`/`Outfall` end, not a manhole id). **Among covered fields
with at least one emitted value, every emitted value matched ground truth**; fields
with no emitted values (e.g. consultant-2 chamber diameter) are reported as **N/A
precision** and count toward missing/recall — they are not credited as 100%. A
**global duplicate scan** over all extracted fields found no conflicting duplicates;
no unexpected entities; unverified extra fields (emitted but outside the GT schema,
e.g. `node_type`, `link_type`) are counted but never credited as validated.
| consultant2 | 20/24 | 20/24 | 16/19 | 5/19⁴ | 0/14⁴ | 24/25 | 24 | 24 | 18/25⁴ | — | — |
| consultant3 | 11/11 | 11/11 | 3/11³ | 11/11 | 3/11³ | — | — | — | — | — | — |

**Zero numeric/categorical disagreements among non-null extracted values for the
covered entity/field pairs**, precision-on-covered 100%, no conflicting duplicates,
no unexpected entities. This is the precise claim — **not** a population
"zero false-green rate": confidence/green classification does not exist yet, coverage
is three families with many fields withheld, and (per review #4) even zero observed
errors over ~285 correlated checks implies only a rough ~1% upper error bound, not
zero. Read every number below as a *development signal*.

² Copeland S10–S12 print dual cover levels (`83.220 (83.07)`) → correctly
`ambiguous`, `value_num` NULL → *missing*, never wrong.
³ Ribble Valley stacks multiple inverts/diameters per node (connection list) → those
single-value fields are legitimately *missing*, pending reconciliation.
⁴ **Quantified limitation:** consultant 2's schedule packs Depth/Type/Ø into cramped
adjacent columns that `find_tables` merges into one cell, and its diameter header is
the `Ø` glyph. So depth/dia/some slopes come back *missing* (bled → non-exact), never
wrong. This is the honest measure of the column-bleed limit noted in §8 — surfaced as
numbers, not hidden.

The safety story: where the tool is unsure it withholds the number (missing); across
the covered checks it did not emit a value that disagrees with ground truth. Low
recall on some Tier-B fields (consultant-2 depth 26%/dia 0%, consultant-3 invert/dia
27%) means those layouts still need **manual entry** — a reviewer-workload cost the
next benchmark should report (safe auto-population rate, required-review rate,
correction rate), not only disagreement count.

---

## 7. Responses to reviews #2 and #3

**Review #2 (Phase 1 hardening) — all fixed:** cell+token bbox; `value_raw` vs
`value_text`; `parse_status`; multi-number → `ambiguous`; rotation not fabricated;
`reversal_candidate` renamed; full deduplicated geometry; raster refusal; stricter
link pattern; richer schema.

**Review #3 (this packet):**

| Finding | Resolution |
|---|---|
| 1 Packet self-contradictions | **This packet fully regenerated** from current state; one unified limitations list (§8). |
| 2 Ingest-run append vs reset | Model chosen and documented: **one database per run** (fresh replaces). No append-history claim. |
| 3 Idempotence claim | Reworded: we claim **determinism** (same input+version → equivalent observations, tested), not idempotent re-ingest. |
| 4 config_hash incomplete | Now hashes CONFIG + **package versions** + phase versions + table settings + **SHA-1 of the profile/extractor source**; `run_meta.config` stores the payload. |
| 5 Tests support narrow claims | Added **ground-truth CSVs + accuracy harness** (§6) reporting per-field match/mismatch/missing; wording changed to "verified against ground truth", mismatch=0. |
| 6 Token-geometry unverified | Combined-cell split now uses **actual contributing tokens**; test asserts **every token_bbox ⊆ cell_bbox**. |
| 7 Index-only alignment fragile | Replaced with **y-position-aware** matching + **ambiguous-alignment rejection**. |
| 8 Combined-cell heuristic too generic | **Gated** on the CL column header naming depth/soffit; marked `structured_heuristic` (not `exact`). |
| 9 "Config-driven" wording | Reworded to **centralized profile change** (Python module); external-YAML config noted as future work. |
| 10 Scope language | **Tiered** scope A/B/C (§1). |
| 11 Raster test manual | **Automated**: default-refusal + `--allow-raster` status recorded in `test_phase1.py`. |
| partial-document policy | `status='partial'` now raises a **mandatory blocker `review_issue`**. |
| page-role / network as fact | `plan_candidate` role; network tags documented as **inferred**. |

**Review #4 (this packet):**

| Finding | Resolution |
|---|---|
| **Critical bug:** fresh ingest fails when a `review_issues` row exists (FK) | **Fixed** — `review_issues` cleared before `documents` in the reset; **regression test** builds a mixed doc, creates the blocker, re-ingests clean, asserts success + stale blocker cleared. |
| Harness measures recall, not full precision | Added **precision-on-covered**, **categorical** scoring (nodes/material), **conflicting-duplicate** detection, **unexpected-entity** reporting, explicit denominators. |
| Duplicate observations hidden by the map | Harness now stores **all** observations per entity/field and **fails on conflicting duplicates** (none currently). |
| "0 false-green candidates" overclaims | Reworded to the precise claim (zero disagreements among non-null covered values); population false-green rate explicitly **not** claimed; ~1% upper-bound caveat included. |
| "independent, human-verified" GT overclaims | Corrected to **manually-transcribed, pending independent verification** (same author as parser, no second checker); verification-workflow note added. |
| config_hash not complete build state | Renamed **extraction-config fingerprint**; added Python/SQLite versions, ingest + schema source hashes, git commit. |
| Partial-document policy untested | **Automated mixed-document test**: status `partial`, exactly one blocker, fresh-reuse clears it. |
| Combined-field still generic; adversarial alignment; holdout breadth | **Acknowledged, deferred** (before-reconciliation work — see §8 and the review's own staging). |

**Review #5 (this packet) — the sign-off correction + adjacent wins:**

| Finding | Resolution |
|---|---|
| **Precision reported 100% when zero values emitted** (the one close-out blocker) | **Fixed** — `precision = matches/extracted if extracted else N/A`; renders `N/A`; packet wording corrected ("among covered fields with ≥1 emitted value…"). |
| Harness scored "full output" but didn't flag unexpected fields | Added **unverified-extra-field** counting (emitted on a GT entity, outside GT schema) — counted, never credited as validated; docstring/packet wording tightened. |
| Duplicate scan limited to GT fields | Added a **global duplicate scan** over ALL extracted entity/field groups. |
| Tiers keyed on GT availability, not recall | **Tier A now requires ≥95% recall on a locked holdout** — nothing formally qualifies yet; Copeland pipes are the nearest candidate; low-recall fields explicitly Tier B. |
| Report reviewer workload, not just accuracy | Recorded as required next-benchmark metrics (§8); not yet measured. |
| pytest / test runtime | Acknowledged maintainability item, **deferred** (not a correctness blocker). |

---

## 8. Honest limitations (unified, current)

- **Coverage is three schedule-table families**, primary levels ground-truthed.
  Borderless/rotated tables, OCR/raster, and long-section *graphics* are untested
  or out of scope.
- **Cramped consultant tables** can bleed an adjacent column into a mapped cell
  (seen on consultant 2's depth/gradient) → surfaces as non-exact `value_num=NULL`,
  never a wrong value.
- **Stacked multi-value cells** (Ribble Valley inverts/diameters; multi-connection
  manhole inverts) are withheld as *missing*, pending connection-aware
  reconciliation.
- **No reconciliation, derivation, confidence, or revision handling yet** — by
  design.
- **Profiles are Python-source**, not external validated config.
- **Ground-truth coverage is partial** (verified subset per family); it should grow
  to every entity/field before broad accuracy claims.
- **GT is not independently verified** (same author as parser, no second checker) —
  a development signal, not a validated benchmark.
- **No drawing-level holdout / consultant breadth** — the review's bar before trusted
  confidence is 20–30 independent sets across 5–10 consultants with a locked holdout.
- **Reviewer-workload metrics not yet measured** — the next benchmark must report
  safe-auto-population rate, required-review rate, correction rate, and time/drawing,
  not only correctness among emitted values.
- **Low recall on some Tier-B fields** (consultant-2 depth 26%/dia 0%, consultant-3
  connection-level invert/dia 27%) means those layouts still need substantial manual
  entry; the current extractor is safe (withholds) but not yet high-automation there.

---

## 9. How to reproduce

```bash
python -m pip install pdfplumber pypdfium2 pillow openpyxl
# ingest + overlay
python scripts/phase1_ingest.py "test-drawings/copeland-longsections-mh-schedule.pdf" \
  --db out/copeland.db --overlay out/copeland_overlay.png
# tests + accuracy
python tests/test_phase1.py
python tests/test_phase2.py
python tests/test_accuracy.py
```

Python 3.12; `py` launcher works on Windows.

---

## 10. Source map

- `scripts/phase1_schema.sql` — evidence DDL (runs, docs, pages, tokens, geometry,
  tables, observations, review_issues).
- `scripts/phase1_ingest.py` — ingest orchestrator (tokens/geometry/pages, raster
  refusal, config hash, partial-doc policy, overlay). Delegates every table to →
- `scripts/phase2_extract.py` — generalized schedule extractor (collapse header,
  classify, map, y-aware align, combined-cell split, emit with provenance).
- `scripts/header_profiles.py` — synonyms / id patterns / network rules (the
  per-family config).
- `tests/` — `test_phase1.py`, `test_phase2.py`, `test_accuracy.py`,
  `ground-truth/*.csv`.
- Superseded (kept for history, not called): the Copeland-specific helpers still
  present in `phase1_ingest.py` and the pre-review draft scripts (`schema.sql`,
  `ingest.py`, `patterns.py`, `extract_*.py`, `reconcile.py`, `derive.py`).

---

## 11. What the reviewer is asked to judge

1. Is the tiered **Phase 0 scope** honest and defensible?
2. Is the **evidence + provenance model** (cell/token bbox, parse_status, config
   hash, one-db-per-run) a sound, auditable foundation?
3. Does the **ground-truth harness** (§6) — 0 mismatches, explicit missing/coverage
   — credibly demonstrate no false-greens on covered fields without over-claiming?
4. Is the **y-aware alignment + ambiguity rejection** sufficient to prevent
   positional false-greens, or are more cases needed before reconciliation?
5. What is the **minimum ground-truth coverage** you would require before Phase 4
   reconciliation begins treating cross-source agreement as trusted confidence?
