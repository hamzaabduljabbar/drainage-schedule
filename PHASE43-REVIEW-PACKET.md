# Phase 4.3 Review Packet — Derivation Engine

**Scope of this review:** P4.3 only — `scripts/phase43_derive.py` (+ the P5 surfacing of
derived values) and `tests/test_p43.py`. P4.2 is already signed off
(`PHASE4-2-REVIEW-PACKET.md`, Rev 5). P4.3 runs strictly downstream of P4.2, is additive,
and never mutates evidence or P4.2 resolutions.

The plan this implements: `PHASE43-PLAN.md` (written before any P4.3 code).

---

## 1. What P4.3 does — one paragraph

For every canonical pipe, P4.3 fills MISSING values by calculation, using the tested
`units.py`. From the CURRENT P4.2 invert resolutions plus the printed length/slope it
derives: **grade_ratio** and **fall_m** (from two eligible inverts + length), and it
**fills a missing invert** (one eligible invert + length + slope). Printed inputs it
consumes are first promoted to `observed_single` resolutions so every derivation input is
a real `field_resolution` id. Derived results get status `derived_ok` — a THIRD confidence
class, never `cross_view_agreeing`. A printed slope inconsistent with the derived geometry
raises a `grade_mismatch` issue with both numbers retained. P4.3 is its own immutable
resolver run.

---

**Revision 5** — adds a versioned, transactional schema **migration** (+ schema-version
gate) so an older reconciliation DB is upgraded in place instead of crashing on the new
`stage` column. This was the sole remaining round-4 item; the P4.3 derivation logic was
accepted for controlled pilot. See §9/§10/§11/§12 for the round 1–4 responses.

| File | SHA-1 |
|------|-------|
| `scripts/phase43_derive.py` | `7660a15a39db9ade1cb4951c644127d99d944002` |
| `scripts/phase4_reconcile.py` (shared closure + `supersede_prior_runs` + `ensure_schema` migration) | `db94ebfa32bd49b92fad4039d31100ae78de877b` |
| `scripts/phase4_resolve.py` (stage='resolve' + migrate on open) | `28348c460306a7f8847b95f0c512e902a9838c2f` |
| `scripts/phase4_schema.sql` (issue view + `stage` column) | `72015888843256d68c96b9ab34ff585bf8517545` |
| `scripts/phase5_schedule.py` | `6e1ef72708d437924edf0d1a0505b1ff718f613f` |
| `tests/test_p43.py`         | `ef4cff13aa2e528722cc7f78ca10dcbfdfa57298` |
| `tests/test_p5.py`          | `2037e482b917de31405c6faea101b71429d6167f` |

Unchanged dependency (for reference): `scripts/units.py`
`d9ceec5db514a7c883689133656ea8b988078579` (the four derivations, each requiring 3
validated inputs, returning None on degenerate cases).

---

## 3. The 8 conditions you set for P4.3 — how each is met

| # | Condition | Mechanism | Test |
|---|-----------|-----------|------|
| 1 | Read inputs only from `current_field_resolutions` | The only input query joins `current_field_resolutions` | all |
| 2 | Never consume `observed_conflicting`/null | `ELIGIBLE_INPUT = {cross_view_agreeing, observed_single}` AND value not null | `test_conflicting_invert_never_used` |
| 3 | Record exact field-resolution input ids | Printed length/slope promoted to `observed_single` resolutions with evidence links; every `derivation_inputs` row references a real id | `test_provenance_inputs_are_real_resolutions` |
| 4 | Raw + rounded separately, with formula version | `derivations.raw_result` (unrounded) + rounded on the resolution; `formula_version = units.FORMULA_VERSION` | inspect `derivations` |
| 5 | Immutable stage run w/ current/superseded | P4.3 writes its own `resolver_runs` row (`phase4.3-*`), `_supersede_prior` supersedes only prior P4.3 output | `test_p43_rerun_supersedes` |
| 6 | Transitive invalidation on superseded input | Reuses P4.2's derivation-closure: a P4.2 rerun supersedes the inverts AND the P4.3 derivations/outputs consuming them | `test_p42_rerun_transitively_supersedes_p43` |
| 7 | No green just because arithmetic worked | Derived status is `derived_ok`, a distinct class; P5 renders it as a blue **DERIVED** cell, never HIGH | `test_fill_missing_invert_is_derived_not_high` |
| 8 | Keep the full P4.2 adversarial suite | Combined run: units+p40+p41+p42+p43+p5 all green | run below |

---

## 4. Invariants to attack

1. **Additive, never corrective.** P4.3 uses its OWN field namespace (`grade_ratio`,
   `fall_m`, `invert_level_m_derived`); it never writes `invert_level_m`, so it cannot
   overwrite a P4.2 invert. `test_fill_missing_invert_is_derived_not_high` asserts the
   P4.2 end stays `missing` while the derived value lives in a separate field.
2. **Refusal is hard.** A conflicting or null invert is dropped before the pipe loop; it
   cannot reach `units.py`.
3. **Each formula requires its complete declared input set.** The four `units.py`
   derivations require 3 inputs; `fall_m` requires its 2 (`il_us`, `il_ds`). `units.py`
   returns None on any degenerate case
   (non-positive fall, zero length/grade, non-finite); P4.3 emits nothing when it does.
4. **Fill only a truly-missing end.** In P5, a derived invert is shown ONLY where the P4.2
   status is `missing` — never to replace an observation or paper over a `conflict`.
5. **Grade disagreement surfaces, never overwrites.** `grade_mismatch` is an issue; both
   the printed and derived grade remain visible.

---

## 5. Measured result on Copeland

```
derive: grade_ratio=11  fall_m=11  invert_filled=0  grade_mismatch=0
```

All 11 through-pipes get a derived gradient, and **every derived grade lands within 2% of
the printed slope** (e.g. PN1.000 → derived 1:20.69 vs printed 1:20.7) — geometry from the
reconciled inverts reproduces the drawing's stated gradient. `invert_filled=0` because
Copeland prints every invert; the fill path is exercised on synthetic evidence
(`test_fill_missing_invert_is_derived_not_high`).

All P4.3 test blocks PASS (16 blocks as of Rev 4). Combined suite:
```
units PASS · p40 PASS · p41 PASS · p42 PASS · p43 PASS · p5 PASS · phase1 24 · phase2 14
```

---

## 6. Where to attack

- **a. Fill masking a conflict.** Can a derived invert ever be shown for an end whose P4.2
  status is `observed_conflicting` (should stay withheld)? See `_resolve_end` in
  `phase5_schedule.py` — it gates on `st == "missing"`.
- **b. Promoted-input confidence leak.** Promoted length/slope are `observed_single`. Can a
  grade derived from them ever end up HIGH? (Should be `derived_ok` only.)
- **c. Backfall / zero-fall.** `derive_grade_ratio` rejects `fall <= 0`. Confirm a
  flat/adverse pipe yields no fabricated grade.
- **d. Rerun ordering.** P4.3 then P4.2 then P4.3 — does anything leave two current rows
  for one logical field, or an orphaned derivation? (Partial unique index + closure.)
- **e. grade_mismatch tolerance.** `GRADE_REL_TOL = 0.02` relative. Is that the right
  band, and is it applied symmetrically?

---

## 7. Out of scope (deferred, do not flag)

- Full two-witness reconciliation of length/cover/diameter (promoted single-source here;
  a later P4.2-family pass).
- Constraint/issue engine beyond `grade_mismatch` (P4.4).
- Depth derivation is implemented in `units.py` but only wired as a future cross-check;
  the P4.3 headline is grade + fill.
- Second-corpus accuracy validation (Phase-4 release gate, not a P4.3 unit).

---

## 9. Response to independent review round 1

All four critical derivation defects were real and are fixed, each locked with a
regression reproducing the reviewer's exact scenario. The workbook blockers are fixed too.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **C1** | A conflicting invert was filled as if missing (`derived_ok` on a disputed endpoint) | P4.3 loads ALL endpoint statuses; fill is gated on `status == "missing"` only (`FILLABLE_STATUS`). Conflicting/unresolved never filled. | `test_conflicting_target_never_filled` |
| **C2** | Cross-network leakage via `(link, role)` keys | Every P4.3 and P5 key is now `(network, link, role)` / `(network, link)`. | `test_cross_network_duplicate_links_independent` (foul 1:10 vs surface 1:20 stay independent) |
| **C3** | Printed length/slope silently took first exact row | `_printed_scalar` now requires the `pipeline_schedule` family, groups by physical lineage, and marks the scalar `conflict` (refusing derivation + raising `scalar_conflict`) when eligible values disagree; deterministic otherwise. | `test_scalar_conflict_blocks_derivation`, `test_planview_scalar_ignored` |
| **C4** | P4.3 rerun invalidation not transitive | Supersession is now ONE shared stage-agnostic function `phase4_reconcile.supersede_closure`, used by both P4.2 and P4.3; it walks `derivation_inputs` to a fixpoint. | `test_chained_rerun_transitive`, `test_p42_rerun_transitively_supersedes_p43` |
| **Doc** | "every derivation needs 3 inputs" inaccurate | Corrected: the 4 `units.py` derivations need 3; **`fall_m` correctly uses 2** (`il_us`, `il_ds`) — length is not required for fall. | inspect `derivations` |
| **Tol** | Grade tolerance had no uncertainty basis | `_grade_tol` propagates drawing rounding (`2·INVERT_PREC/length + |fall/length²|·LENGTH_PREC`), floored at 2%. | `test_copeland_grade_matches_printed` |

**Workbook blockers:**

| Finding | Fix | Test |
|---------|-----|------|
| Recovered nodes S05/S06 blank | Pipe Schedule reads the RECOVERED canonical identity (`_canonical_nodes`), not just the printed node. | `test_recovered_nodes_and_structure` (S05/S06 present, no blank endpoint) |
| Multi-connection manhole inverts clipped/ambiguous | New **Connections** sheet: one row per pit/pipe/role (link, role, invert, dia). Manhole invert column widened + wrapped. | same test (≥20 connection rows) |
| No run summary / issue queue / audit | New **Run Summary** tab (first): confidence counts, per-code open issues, resolver run id, source doc sha1, timestamp — reconciles to the DB. Pipe rows gained Fall + derived-gradient (blue) + issue notes. | same test (summary HIGH count matches sheet) |

**Still honestly open (unchanged, non-blocking):** full two-witness reconciliation of
length/slope/cover (P4.3 treats them as `observed_single` with conflict-refusal — safe,
but a later P4.2-family pass); second-corpus accuracy validation; the static-export nature
of the workbook (provenance lives in SQLite, not Excel formulas).

## 10. Response to independent review round 2

Both HIGH findings were real and are fixed; the MEDIUM too. HIGH 1 was the same physical-
cell lineage trap already solved in P4.2 that I had not carried into P4.3's scalar path —
now shared.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **HIGH 1** | P4.3 hid a contradiction within one physical-cell lineage: `_printed_scalar` grouped by raw `cell_bbox` with `setdefault` (first wins), so two differing values on the same cell (or both NULL-bbox) collapsed silently | `_printed_scalar` now uses the shared FULL lineage key `(document_sha1\|id, page_index, normalized bbox)` with a per-evidence fallback when incomplete, retains ALL observations, and checks consistency in two stages: **within** a lineage, then **across** lineages. Any disagreement → `scalar_conflict`, derivation refused. All evidence ids are linked on the promoted resolution. | `test_same_cell_contradiction_caught`, `test_missing_bbox_disagreement_caught`, `test_agreeing_duplicates_retain_all_evidence` |
| **HIGH 2** | `current_reconciliation_issues` used `MAX(resolver_runs.id)`, so a valid P4.2 issue vanished once P4.3 became the latest run | View redefined: an issue is current when its producing run is **not superseded** (`resolver_run_id IN (SELECT id FROM resolver_runs WHERE status != 'superseded')`). A later stage no longer hides an earlier stage's live issues; only a rerun of the SAME stage retires its own. | `test_p42_issue_survives_p43` (issue stays in the view AND the workbook Run Summary) |
| **MEDIUM** | Disputed endpoint identity fell back to raw printed text, looking resolved | `_node` now consults `identity_status`: a `conflicting`/`ambiguous`/`unresolved` endpoint is shown as `"<id> (provisional)"`, flagged red on the node cell, with a "endpoint identity disputed — verify node" note. Only safe statuses show plainly. | covered by `test_recovered_nodes_and_structure` (safe statuses stay plain) |

**Note on the "3 inputs" doc point (round 1):** confirmed — the four `units.py` derivations
each need 3 inputs; `fall_m` correctly uses 2 (`il_us`, `il_ds`). Documentation reflects this.

**Still honestly open (unchanged, non-blocking):** full two-witness reconciliation of
length/slope/cover across schedules (P4.3 does safe single-source-with-conflict-refusal);
second-corpus accuracy validation; static-export workbook (provenance lives in SQLite).

## 11. Response to independent review round 3

Round 3 accepted both HIGH fixes and raised one MEDIUM plus a coverage gap — both closed.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **MEDIUM** | An issue-only P4.3 rerun (a run that emits an issue but no field resolution) left its predecessor `complete`, so `current_reconciliation_issues` double-counted the same conflict | Added a persisted `resolver_runs.stage` column (`resolve` / `derive`) and `supersede_prior_runs(cur, recon_run, stage, new_run)`, called by BOTH P4.2 and P4.3 — it retires every prior current run of the SAME stage explicitly, independent of whether it produced field resolutions. No more version-string reliance. | `test_issue_only_rerun_supersedes` (prior run superseded; exactly one current `scalar_conflict`) |
| **Coverage** | The disputed-identity display had no direct regression | Added a workbook test that builds a `conflicting_identity` endpoint and asserts the `(provisional)` text, the red node-cell fill, and the verify-node note; a safe endpoint stays plain. | `test_disputed_identity_marked_provisional` |
| **Doc** | Stale "7 blocks"; "3 inputs" vs fall's 2 | §5 updated; the invariant is now stated as "each formula requires its complete declared input set" (3 for grade/length/invert, 2 for fall). | — |

**Still honestly open (unchanged, non-blocking, per the reviewer):** production-readiness
needs an independently-labelled multi-project evaluation with a measured false-green rate;
full two-witness reconciliation of length/slope/cover is a later P4.2-family pass; the
workbook is a static export (provenance lives in SQLite). None are P4.3 logic defects.

## 12. Response to independent review round 4

Round 4 **accepted the P4.3 derivation logic for controlled pilot** on a fresh database.
The one remaining item was a packaging/upgrade defect — no migration for the Rev-4 schema
change. Fixed with a real migration, per the reviewer's option 1.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **MEDIUM** | `resolver_runs.stage` added under `CREATE TABLE IF NOT EXISTS` (which won't alter an existing table) + `CREATE VIEW IF NOT EXISTS` (won't refresh a drifted view) → an older reconciliation DB crashed with `no column named stage` | New `phase4_reconcile.ensure_schema(conn)`: a **versioned, transactional, idempotent migration** gated on `PRAGMA user_version`. It (a) refuses a DB newer than the tool with a clear message; (b) `ALTER TABLE`-adds `stage` and backfills prior runs deterministically by `resolver_version` prefix; (c) drops+recreates `current_reconciliation_issues` to the current definition; (d) stamps `user_version = SCHEMA_VERSION (2)`. Fresh DBs (`init_out`) stamp the version too. Both write stages (P4.2 resolve, P4.3 derive) call it on open, before any read/write. | `test_schema_migration_from_old_db` (crafted v1 DB: column added, runs backfilled, view refreshed, idempotent, newer-DB refused) and `test_derive_on_downgraded_real_db_migrates` (the reviewer's exact repro: a real DB with `stage` dropped now migrates and derives instead of crashing) |

**Migration contract (documented):** the reconciliation DB carries `PRAGMA user_version`;
`ensure_schema` upgrades v1→v2 in place and is safe to run repeatedly. A DB whose version
exceeds the tool's `SCHEMA_VERSION` is refused rather than silently used.

**Still honestly open (unchanged, non-blocking, per the reviewer):** general production
readiness needs independently-labelled multi-project validation with measured field
accuracy, conflict recall, and false-green rate. Not a P4.3 logic item.

## 8. How to run

```bash
cd stormwater-schedule
python tests/test_p43.py
# end-to-end on Copeland:
python scripts/phase1_ingest.py test-drawings/copeland-longsections-mh-schedule.pdf out/ev.db
python scripts/phase4_reconcile.py out/ev.db --recon out/rec.db
python scripts/phase4_resolve.py   out/ev.db --recon out/rec.db
python scripts/phase43_derive.py   out/ev.db --recon out/rec.db
python scripts/phase5_schedule.py  out/ev.db --recon out/rec.db --out out/schedule.xlsx
```
