# Phase 4.2 Review Packet — Cross-View Field Reconciliation

**Scope of this review:** P4.2 only (`scripts/phase4_resolve.py` + `tests/test_p42.py`).
P4.0 / P4.1 were signed off in the previous packet (`PHASE4-REVIEW-PACKET.md`, §7–§7d).
This layer runs strictly downstream of P4.1 and never mutates evidence.

**Prior review chain, for context:**
- Phase 1/2: `REVIEW-PACKET.md` (5 rounds, signed off)
- Phase 4.0/4.1: `PHASE4-REVIEW-PACKET.md` (4 rounds, hardened ×4, signed off)

---

## 1. What P4.2 does — one paragraph

For every canonical pipe end from P4.1, gather every ELIGIBLE invert witness across
independent source families (pipeline schedule `us_il_m` / `ds_il_m` + manhole schedule
connection inverts). Two concepts are kept **separate**:

- **LINEAGE** — a physical printed cell `(document_sha1|id, page_index, normalized
  cell_bbox)`, **independent of which evidence table or parser pathway emitted it**.
  Deduplication happens on lineage, so one cell emitted twice (even across the
  observation and connection tables) collapses to ONE witness and two genuinely different
  cells never do. A lineage group **retains all of its member evidence ids and values.**
  Missing lineage fields → never deduplicated (conservative fallback + warning).
- **SOURCE FAMILY** — the coarse independent document family (`pipeline_schedule` vs
  `manhole_schedule`), held as a **set per lineage** (never last-write-wins): a cell
  claiming >1 family is ambiguous and cannot by itself establish independence.

If every within-lineage value agrees, ALL distinct-lineage values fall in one tolerance
cluster, AND ≥2 distinct UNAMBIGUOUS source families are present → `cross_view_agreeing`
(the value is a printed level, chosen deterministically, never a mean). One family only →
`observed_single`. More than one
cluster → `observed_conflicting`, `resolved_value_num = NULL`. Every candidate and
**every** contributing evidence id is written to `resolution_candidates` +
`resolution_evidence`, so status is fully traversable back to immutable observations.
Each run records a `resolver_runs` row (version + source hash + tolerance + eligibility
policy + input DB hashes) and is idempotent — rerunning replaces only this stage's own
output, transactionally, with guaranteed connection cleanup.

**Safety metric:** FALSE-AGREEMENT — a resolution stamped `cross_view_agreeing` whose
ground-truth status disagrees, OR whose value is wrong. **Target = 0.**

---

## 2. Files under review

**Revision 5** — closes the round-4 blocking finding by making source-family eligibility a
**versioned, evidence-bound allowlist requiring the approved pair**, and adds the schema
hardening (one-current index, `current_*` views, resolver-run status). See §8 (round 1),
§10 (round 2), §11 (round 3), and §12 (round 4) for point-by-point responses.

| File | SHA-1 | Lines |
|------|-------|-------|
| `scripts/phase4_resolve.py` | `0fbb126a9b9fb4d967019c2dbb2df985a2915a8b` | 390 |
| `scripts/phase4_schema.sql` | `7f519da9657f2cbfc1460c781a40203fa9f3dd10` | — |
| `tests/test_p42.py`         | `294b3a83198d8285d3dc61a102d69164e3f93b38` | 693 |

Dependencies (unchanged from prior review, listed for completeness):

| File | SHA-1 |
|------|-------|
| `scripts/phase4_reconcile.py` | `7b850f9cf1d4f8cd5c95a39d2e78d24ee7726e74` |
| `scripts/units.py`            | `d9ceec5db514a7c883689133656ea8b988078579` |

Ground truth: `tests/ground-truth/resolution_status_copeland.csv` (22 pipe-ends: 21
`cross_view_agreeing`, 1 `observed_single` — the terminal outfall with no downstream
connection witness).

---

## 3. Invariants P4.2 enforces (please try to break these)

1. **Evidence is immutable.** Evidence DB is opened read-only (`R._ro_connect`).
   Nothing in P4.2 issues an INSERT/UPDATE against evidence tables.
2. **No confident-wrong values.** Any endpoint with witnesses in >1 tolerance cluster
   → `observed_conflicting`, `resolved_value_num = NULL`. Both sides are still written
   to `resolution_candidates` with `relation='conflicts'` so a reviewer can see them.
3. **"Agreement" needs ≥2 distinct source views.** A pipe end whose only witness is
   the pipeline schedule (e.g. terminal outfalls with no connection observation) is
   `observed_single`, never `cross_view_agreeing`. Enforced at
   `phase4_resolve.py:104` (`if len(views) >= 2:`).
4. **Duplicate collapse by PHYSICAL lineage — independent of storage table.** Witnesses
   group by `(document_sha1|id, page_index, normalized cell_bbox)` — the printed cell
   itself, NOT the evidence table or parser pathway, and NOT a value bucket. One cell
   emitted as both an observation and a connection collapses to one witness (cannot fake
   a second family); two different cells with the same value stay distinct; missing
   lineage fields → never deduplicated. Within one cell, differing values are quarantined
   as an extraction contradiction, not agreement. (`phase4_resolve.py:_lineage`.)
5. **Eligibility gate reused, not reinvented.** Only `parse_status ∈ R.DECIDE_NUMERIC`
   (currently `{exact}`) witnesses can drive a decision. This is the same versioned
   policy defined in `phase4_reconcile.py` — P4.2 imports it rather than duplicating.
6. **Representative value is a printed level, never a mean.** When multiple witnesses
   agree, the reported `resolved_value_num` is a `pipeline_schedule` witness if present
   (the printed engineered level), else the first witness — never an average.
7. **Full, complete traversal.** Every `field_resolutions` row has ≥1
   `resolution_candidates` row; every candidate links **all** its member
   `resolution_evidence` rows pointing to immutable `observations.id` /
   `connection_observations.id`. Completeness (no dropped duplicate) is verified by
   `test_completeness_every_eligible_id_linked` and
   `test_dual_parser_same_cell_no_false_agreement`.
8. **Recorded execution; immutable runs supersede, never delete.** Each resolve writes a
   `resolver_runs` row (version, source SHA-1, tolerance, eligibility + family-policy
   versions, evidence + logical-recon hashes, status) and links every resolution to it via
   `field_resolutions.resolver_run_id`. Rerunning **inserts a fresh current set and marks
   the prior rows `is_current=0` / `superseded_by_run`** — it deletes nothing. Supersession
   propagates transitively to dependent derivations and their outputs; human review
   decisions are retained and flagged `stale_after_resolver_run`; issues are scoped to the
   run that raised them. A partial unique index enforces one current row per logical key,
   and `current_*` views expose only live data. Semantics: **immutable new run supersedes
   prior current output** (not in-place idempotent replacement). All in one transaction with
   `try/finally` cleanup. Verified by `test_idempotent_rerun`, `test_current_views_exclude_history`.
9. **Confidence requires the APPROVED, evidence-consistent family pair.** Source families
   are a versioned allowlist `{pipeline_schedule, manhole_schedule}` bound to evidence kind;
   `cross_view_agreeing` needs BOTH present. Unrecognized/mismatched labels (e.g.
   `plan_view`, a typo, a connection mislabelled pipeline) are retained for audit but
   excluded from independence. Verified by `test_unapproved_family_never_agrees`,
   `test_valid_pair_still_agrees`.

---

## 4. Measured result on the reference drawing (Copeland)

```
GT rows=22   cross_view=21   single=1   conflict=0
false_agreement=0   missed_agreement=0   value_err=0
```

All 20 test blocks in `tests/test_p42.py` → PASS. Round-4 additions: unapproved/mismatched
source-family rejection (plan_view, typo, mislabelled connection), valid-pair control,
one-current unique index, and current-only views — on top of round-3 (dual-family-cell,
derivation-input transitive invalidation, human-review preservation, per-run issue
scoping), round-2 (cross-table dedup, within-lineage conflict, incomplete-lineage, stable
input hash), and round-1 cases (completeness, immutable-run rerun, determinism).

Combined suite status at time of packet:
```
units:    PASS
p40:      PASS
p41:      PASS
p42:      PASS  ← this packet
phase1:   24 passed
phase2:   14 passed
accuracy: PASS
```

---

## 5. Where to attack

The failure mode we care about is **false confidence**: stamping `cross_view_agreeing`
on a pipe end where the two schedules actually disagree, or on a pipe end where only
one witness exists. Suggested angles:

- **a. Duplicate-lineage bypass.** Can you construct evidence where two rows from the
  SAME source view but slightly different rounding (e.g. `50.0004` vs `50.0006`)
  create the illusion of two distinct witnesses that then agree? See grouping at
  `phase4_resolve.py:92-96`.
- **b. Cluster boundary.** `_one_cluster` uses `(max - min) <= tol`. Is this the right
  inclusive/exclusive rule given how P4.1's `_conn_in_cluster` handles boundaries?
  Consider three witnesses spanning slightly more than `tol` where pairwise all agree.
- **c. Cross-network leakage.** Network is derived via `R._network_of(source_view)`.
  If a pit's `printed_id` collides across two networks, can a connection witness from
  network B contribute to a pipe-end resolution scoped to network A?
- **d. Identity_status ignored?** The endpoint loop reads `identity_status` but does
  not gate on it. If P4.1 marked an endpoint `provisional_pit_id` (identity conflict,
  `canonical_pit_id=NULL`), no connection witnesses are attached. Is that the right
  policy, or should we attach conn witnesses under provisional_pit_id and flag them?
- **e. Representative-value silent drift.** The reported value is a `pipeline_schedule`
  witness when available. If pipeline_schedule and manhole_schedule differ by exactly
  tolerance (still one cluster), the reported value could be up to `tol` off the
  connection witness — is that OK, and is it documented in the row?
- **f. Missing conn parse_status = normalized.** `DECIDE_NUMERIC = {exact}` today.
  This is intentionally strict but may miss legitimate agreements. If you find a real
  case where relaxing to `{exact, normalized}` would help without introducing false
  agreements, flag it.

---

## 6. Non-goals for P4.2 (deferred, do not flag)

- **Derivation.** Filling missing inverts from `fall = il_us − il_ds` via `units.py`
  is P4.3.
- **Constraint / issue engine.** "Grade steeper than 1:20" etc. is P4.4.
- **Query API / Excel schedule output.** P4.5.
- **Depth / grade / soffit fields.** P4.2 scopes strictly to `invert_level_m` at pipe
  endpoints. Other field families reuse the same resolver shell in a later pass.
- **Pit-level field reconciliation.** Cover levels, base levels, dimensions — same
  resolver shell will be applied to `canonical_pits` in a subsequent pass.

---

## 7. How to run

```bash
cd stormwater-schedule
python tests/test_p42.py
```

To rebuild from scratch on Copeland:
```bash
python scripts/phase1_ingest.py test-drawings/copeland-longsections-mh-schedule.pdf out/ev.db
python scripts/phase4_reconcile.py out/ev.db --recon out/rec.db
python scripts/phase4_resolve.py   out/ev.db --recon out/rec.db
```

---

## 8. Response to independent review round 1

All four blocking findings were legitimate — the first packet over-claimed lineage and
reproducibility. Every one is fixed and locked with a regression test; nothing was
argued away.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **B1** | "Lineage key is not lineage" — grouped on `(coarse view, round(val))`, a value bucket | Grouping now keyed on the physical printed cell `(evidence_kind, page_id, table_region_id, cell_bbox)`; **source family** (coarse) and **lineage** (physical) are separate concepts. Full network-qualified `source_view` retained on candidates. | `test_dual_parser_same_cell_no_false_agreement` — one cell via two pathways cannot fake a second family |
| **B2** | Not every evidence id preserved — `setdefault` kept one per group | Each lineage group retains **all** member `(kind, id)`; the resolver writes one `resolution_evidence` row per member, not one per group. | `test_completeness_every_eligible_id_linked`, plus the "2 evidence rows" check in B1's test |
| **B3** | Resolver version/config not persisted | New `resolver_runs` table records version, source SHA-1, tolerance, eligibility version, evidence + recon DB hashes; `field_resolutions.resolver_run_id` FK links each row. | `test_idempotent_rerun` (asserts run recorded with fingerprint) |
| **B4** | Rerun not idempotent (UNIQUE crash) / connection leak | Resolve deletes only this stage's prior invert output and rewrites in one transaction; both DB handles closed in `try/finally`. | `test_idempotent_rerun` (second run: no raise, no duplication) |

**Test-suite weaknesses:**

- *Global two-view assertion* → now **per-resolution**: every `cross_view_agreeing` row
  is individually asserted to draw on ≥2 distinct families
  (`test_traversable_and_null_on_conflict`).
- *Existence-only traversal* → added **completeness** test comparing the full set of
  eligible input ids against linked evidence ids.
- *Insertion-order sensitivity* (non-blocking obs) → representative value is now a
  deterministic pick (`pipeline_schedule` value, else `min`), locked by
  `test_insertion_order_determinism`.

**Acknowledged, still open (honestly scoped, not silently claimed):**

- **Multi-fixture false-agreement (gate 8).** The 0 false-agreement result remains
  **fixture-scoped to Copeland (22 endpoints)**. We do not claim a general production
  rate. Broadening to a second independently-labelled drainage set is tracked and will
  land before Phase 4 as a whole is called done — it is not a P4.2-logic fix.
- **Conflicted-identity reporting.** P4.2 correctly returns `observed_single` (never
  false cross-view) when an endpoint's pit identity is disputed, but does not yet
  *distinguish* "single because no second witness exists" from "single because the
  connection evidence belongs to a disputed identity." That labelling is a P4.5 reporting
  concern, not a safety gap — the safe status is already emitted.
- **Tolerance-level deviation exposure.** A cross-view value can legally differ from its
  connection witness by up to `tol` (6 mm). Surfacing the witness spread in the eventual
  Excel/debug output is a P4.5 presentation item; both witnesses are already stored.

## 10. Response to independent review round 2

Round 2 reproduced **two genuine false-agreement paths** in Revision 2 — both real,
both the exact failure this layer exists to prevent, both now closed and locked with a
regression that replicates the reviewer's scenario. Four important findings addressed too.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **C1** | `evidence_kind` in the lineage key stopped an observation and a connection from the SAME physical cell from deduplicating → one physical source faked two families → `cross_view_agreeing` | Lineage is now `(document_sha1\|id, page_index, normalized cell_bbox)` — **independent of evidence table / parser pathway**. Same cell across tables collapses to one witness. | `test_cross_table_same_cell_no_false_agreement` (obs + conn, same cell → `observed_single`, one candidate) |
| **C2** | A lineage group kept only the first value; later members with a *different* value appended their ids as `supports`, contradiction hidden → `cross_view_agreeing` | Each group now keeps **every member value**. If members disagree beyond `LINEAGE_DUP_TOL` (1e-6) → `lineage_value_conflict` issue, endpoint cannot agree, value NULL, and **one candidate per member** so every value is visible + labelled `conflicts`. | `test_lineage_value_conflict_quarantined` (both insertion orders → conflicting, NULL, both values kept) |
| **I3** | Persisted `witness_group` was `str(g["ev"][0])`, not the lineage | `witness_group` now stores the **actual structured lineage key** (JSON of document/page/normalized-bbox). | asserted via candidate/lineage queries in C1/C2 |
| **I4** | `cell_bbox` compared as raw text; nulls collapsed a whole page | Bboxes are **parsed + rounded** to a stable numeric tuple; when any lineage field is missing the resolver **does NOT deduplicate** (falls back to evidence id) and records an `incomplete_lineage` provenance warning. | `test_incomplete_lineage_not_deduplicated` |
| **I5** | Rerun deletion could orphan downstream `derivations` / `review_decisions`; FK enforcement was off | `PRAGMA foreign_keys=ON` on the writable connection; rerun deletes dependents in FK-dependency order inside the transaction. | `test_rerun_with_downstream_dependent` (no orphans, no raise) |
| **Audit** | `recon_sha1` hashed the live file (WAL + prior P4.2 state) | Replaced with a **logical hash over only the P4.1 input-graph tables**, computed before any write — stable across reruns. | `test_recon_input_hash_stable_across_rerun` |

**Copeland re-verified after the lineage rewrite:** still `21 cross_view + 1 single +
0 conflict`, `false_agreement=0`. The corrected lineage does not disturb the reference
result (pipe-schedule and connection inverts are genuinely different printed cells).

**Still honestly open (unchanged from §8, not a regression):** multi-fixture
false-agreement validation remains fixture-scoped to Copeland; conflicted-identity
*labelling* and tolerance-spread *display* are P4.5 reporting items. The safe status is
already emitted in every case.

## 11. Response to independent review round 3

Round 3 found a **third false-agreement path** (family last-write-wins) and three rerun-
safety hazards. All real; all fixed. The rerun fixes converge on the **immutable
resolver-run model** the reviewer recommended across rounds 2–3.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **C1** | A dual-labelled physical cell got its family via last-write-wins (`g["family"]=fam`); with a second pipeline cell present the endpoint became `cross_view_agreeing`, manufacturing a second family from one ambiguous cell | Family is now a **set per lineage**. A cell claiming >1 family is ambiguous, raises `lineage_family_conflict`, and contributes **nothing** to the independence count — only unambiguous single-family lineages count toward the ≥2 test. | `test_family_label_conflict_no_false_agreement` (dual-family cell + second pipeline cell → `observed_single`, both insertion orders) |
| **C2** | Rerun deleted a derivation only when its OUTPUT was a stale invert; a derivation whose INPUT was a stale invert (output = grade) kept a live value with its provenance gone | Rerun now **transitively supersedes** any derivation consuming a superseded resolution AND its output resolution (fixpoint closure), marking `is_current=0` — nothing deleted, so provenance stays intact. | `test_derivation_input_invalidation` (invert→grade; after rerun grade + derivation both `is_current=0`, inputs retained) |
| **C3** | Rerun executed `DELETE FROM review_decisions …`, destroying human audit history | Human decisions are **never deleted** — they are preserved pointing at the now-superseded resolution and flagged `applicability='stale_after_resolver_run'`. | `test_human_review_preserved_on_rerun` (content preserved verbatim, flagged stale) |
| **I4** | P4.2 issues accumulated across reruns with no run scope | `reconciliation_issues.resolver_run_id` added; every P4.2 issue is stamped with its run, so current-output queries filter on the latest run and history is attributable, not double-counted. | `test_issues_scoped_to_resolver_run` |
| **I5** | "Idempotent" was really replacement | Semantics are now explicit and documented: **immutable runs, new run supersedes prior current output.** Prior rows + issues + decisions are retained as history. | `test_idempotent_rerun` (one current set; prior set retained superseded) |

**Additional cautions addressed:**
- *Document fallback identity is db-local* → lineage now prefers `documents.sha1` and only
  falls back to the row id; a missing sha1 is folded into the conservative
  incomplete-lineage path rather than trusted silently.
- *Stale packet wording* → §1 corrected; it no longer describes `evidence_kind` /
  `table_region_id` in the lineage key.

**Still honestly open (unchanged):** `evidence_sha1` remains a main-file hash (correct
when the evidence DB is checkpointed; a logical evidence hash / immutable snapshot is a
packaging item); persisted lineage is JSON text (a normalized source-lineage table is a
later query-ergonomics improvement, not a safety gap); and the **0 false-agreement metric
stays Copeland-fixture-scoped** until a second corpus is independently labelled. Deriving
family from `table_region.kind` (rather than the `source_view` label) is noted as a
strengthening for when the region-kind link is populated end-to-end — the current set-based
ambiguity guard is already safe without it.

## 12. Response to independent review round 4

Round 4 found one blocking false-agreement path — the resolver counted *any* two distinct
`source_view` prefixes as independent families — plus schema-hardening recommendations.
The blocker is real (a `pipeline_schedule` + `plan_view` pair with no manhole connection
was stamped `cross_view_agreeing`) and is closed, with the reviewer's six regressions.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **Blocking** | `len(families) >= 2` on arbitrary `source_view` prefixes; no allowlist, no evidence-kind binding, no required-pair check | Versioned policy `FAMILY_POLICY_VERSION` with allowlist `{pipeline_schedule, manhole_schedule}`, each **bound to evidence kind** (`FAMILY_BY_KIND`: pipe invert→pipeline, connection→manhole). Independence counts only eligible, evidence-consistent families; `cross_view_agreeing` requires `REQUIRED_PAIR ⊆ families`. Unrecognized/mismatched labels → `ineligible_source_family` issue, excluded. | `test_unapproved_family_never_agrees` (plan_view, typo, two unapproved, mislabelled-connection — all `observed_single`), `test_valid_pair_still_agrees` (control, both orders) |
| **H1** | UNIQUE included `resolver_run_id`, so nothing stopped two `is_current=1` rows | Partial unique index `ux_field_resolutions_current` on the logical key `WHERE is_current=1`. | `test_one_current_index_enforced` (duplicate current row rejected) |
| **H2** | Downstream queries must remember `is_current=1` / current run | `current_field_resolutions`, `current_derivations`, `current_reconciliation_issues` views; P4.3/P4.5 consume these. | `test_current_views_exclude_history` |
| **H3** | No formal resolver-run state | `resolver_runs.status` (`running`→`complete`; prior run→`superseded`). | `test_current_views_exclude_history` (status assertions) |
| **H4** | Invariant 8 still said "deletes" | §3 invariant 8 rewritten to the immutable-supersession model; "idempotent" replaced with "immutable new run supersedes prior current output". | — |

**Family policy is versioned and structural, but deliberately conservative:** it binds
family to the evidence *table* today (pipe-invert observation vs connection observation),
which is already trustworthy. Deriving family from `table_regions.kind` is still the
preferred long-term source and is noted for when that link is populated end-to-end — the
current binding is strictly safe (it can only *reject* claims the table structure doesn't
support), so it is not a gap.

**Still honestly open (unchanged):** `evidence_sha1` remains a checkpointed main-file hash
(logical evidence hash / immutable snapshot is a packaging gate); persisted lineage is JSON
text (normalized source-lineage table is later query ergonomics); and the **0 false-
agreement metric stays Copeland-fixture-scoped** until a second corpus is independently
labelled.

## 9. What signoff means

If §3 invariants all hold under attack, §4 numbers reproduce, and no path exists to
produce a `cross_view_agreeing` row that ground truth disputes, P4.2 is signed off
and P4.3 (derivation using `units.py`) is the next build.
