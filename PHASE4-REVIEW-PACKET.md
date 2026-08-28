# Phase 4 Review Packet — P4.0 (data contract + math) & P4.1 (identity + graph)

Self-contained record for an independent reviewer, covering the two Phase 4 steps
built after the Phase 4 architecture review. It shows how the review's five hard
blockers were resolved in code, and reports the first measured graph results against
ground truth.

- **Status:** P4.0 approved by review; **P4.1 was reopened by review** (a reproduced
  false self-loop) and **re-hardened here** — see §7. Experimental throughout.
- **Tests:** `test_units.py`, `test_p40.py`, `test_p41.py` (now incl. adversarial
  self-loop / cross-network / conflicting-identity / terminal / read-only cases) +
  the Phase 1/2 suites, all pass.
- **Read this alongside** `PHASE4-PLAN.md` (v2, the architecture) and the main
  `REVIEW-PACKET.md` (Phase 1/2).

---

## 1. How the Phase 4 review's five blockers were resolved

| Blocker (Phase 4 arch review) | Resolution (code) |
|---|---|
| **1. Phase 2 discarded `connections`** — labels-first matching had no data | `phase2_extract.py` now emits `connection_observations` (schema in `phase1_schema.sql`): per-pit, per-connection **link / invert / diameter** in link-mode (Copeland) **and** **IN/OUT/SL** roles in label-mode (consultant 2). Provenance is per-token in link-mode, cell-level with parsed role/value in label-mode. Test: `test_p40.py`. |
| **2. `(entity, field)` can't hold per-endpoint inverts** | `phase4_schema.sql` models `canonical_pipe_ends(pipe, endpoint_role, pit)`; inverts live on the endpoint, not as a pit scalar. `field_resolutions` carries a `qualifier_kind` (pit_scalar / pipe_endpoint / connection_slot). |
| **3. Slope units + 2-vs-3 variables** | `units.py`: `slope_1x` is the 1:X denominator (20.7 → **4.83%**), canonical internal `grade_ratio`, four derivations each requiring **3 inputs**, adversarial inputs (incl. NaN/inf) → `None`. Legacy `derive.py` retired for slope. Test: `test_units.py` (19 assertions). |
| **4. "Independent source" undefined** | Status renamed `cross_view_agreeing`; witness-distinctness by lineage (different source view **and** evidence region); `resolution_candidates.witness_group` records lineage so duplicate values from one cell count once. |
| **5. "Chosen value" vs "never auto-resolve"** | `field_resolutions.resolved_value_num` is **NULL** for `observed_conflicting`; all candidates preserved in `resolution_candidates` + `resolution_evidence` (supports/conflicts/excluded); derivation may not consume an unresolved conflict. |

Plus the review's structural asks: relational provenance (no JSON id-lists),
**identity-before-graph** ordering, explicit depth semantics
(`depth_to_invert/soffit/base`), lineage-aware constraints (P4.4), versioned
tolerances, and **resolution-status** ground truth (not just an edge list).

## 2. P4.0 — data contract + math (built)

- **`connection_observations`** (evidence, immutable): the input the reconciler
  needs. On Copeland, S02 → `PN1.000`(il 81.495) / **`Plot`**(il 81.495) /
  `PN1.001`(il 81.420). This **settles the S02 question the review flagged**: the
  duplicate 81.495 is a **Plot (private-drain) connection**, not a second main —
  established from printed connection structure, not value multiplicity.
  Provenance is **per-token** in link-mode (each connection's own invert token box)
  and **cell-level with parsed role/value** in IN/OUT/SL label-mode.
- **`units.py`** — slope representation + the four derivations + depth-with-named-
  reference. All four permutations mutually consistent on real Copeland values;
  zero/negative fall, zero/negative length, NaN/inf, missing inputs, and 2-of-4
  inputs all return `None` (19 assertions).
- **`phase4_schema.sql`** — the relational reconciliation model (runs, canonical
  pits/pipes/pipe-ends, memberships, field_resolutions, resolution_candidates,
  resolution_evidence, derivations + inputs, structured reconciliation_issues,
  review_decisions).
- **Ground truth** — `topology_copeland.csv` (11 edges) and
  `resolution_status_copeland.csv` (22 pipe-ends; 21 expected `cross_view_agreeing`,
  1 terminal `observed_single`; 2 flagged as identity-resolution targets).

## 3. P4.1 — identity resolution + provisional graph (built)

`phase4_reconcile.py` reads the **read-only** evidence DB and writes a separate
reconciliation DB. Order is **identity → graph** (per review):

1. **Normalise ids** — strip role suffixes that are not identity (`S05 inlet`→`S05`,
   `S04 Silt Trap`→`S04`, `S07 Flow Control`→`S07`), network-scope.
2. **Canonical pits** — network-scoped; terminals (Outfall) created on reference.
3. **Canonical pipes + endpoints** — resolve each end from **two** sources and
   cross-check: the pipe schedule's US/DS node columns, **and** the manhole
   connection evidence (a pit that lists this link), with the endpoint **role**
   assigned by matching the connection invert to the pipe's US/DS invert (±6 mm).
   Source 2 recovers endpoints the pipe schedule dropped.
4. **Memberships** — every endpoint records HOW identity was decided (`exact` /
   `topology_supported` / `ambiguous`). Unresolved ends stay **NULL**, never guessed.

### Measured result (vs ground truth)

| Fixture | edges | edge precision | edge recall | ends resolved | recovered |
|---|---|---|---|---|---|
| **Copeland** | 11 | **100%** | **100%** | **22 / 22** | **2** (S05, S06) |
| consultant 2 | 24 | — | — | 0 / 48 (safely unresolved¹) | 0 |

¹ Consultant 2's pipe schedule prints no US/DS node columns and its label-mode
connections carry no link ref, so topology is not derivable from its schedules;
endpoints stay unresolved (partial graph, flagged not faked). Networks are still
correctly partitioned (foul 11 / surface 9).

The 2 recovered endpoints are exactly the `S05 inlet` / `S06 outlet` cases P4.0's
GT flagged: the pipe schedule dropped the node (text suffix), but S05 lists PN1.003
and S06 lists PN2.000 in their connections, with inverts matching the pipe ends —
so identity resolution recovers them and the graph reaches 100% endpoint resolution.

## 4. Honest limitations / not-yet

- **Cross-view field reconciliation is P4.2, not built** — statuses
  (`cross_view_agreeing` etc.) are defined in the schema and GT but not yet assigned
  by an algorithm. The topology GT proves the *inputs* agree (21/22 pipe-ends match
  between schedules) but the resolver that stamps status + preserves conflicts is
  next.
- **No derivation / constraint engine yet** (P4.3 / P4.4).
- **Topology GT is Copeland-only** — consultant 2/3 lack printed connectivity, so
  their graphs are partial by nature; a second full-topology consultant fixture is
  still wanted.
- **Same GT caveat as Phase 1/2** — manually transcribed, pending independent
  verification; a development signal, not a validated benchmark.
- **Consultant-2 row gaps** (e.g. MHS1.1/1.2 clipped rows) persist from Phase 1/2
  table detection; they reduce connection recall there, surfaced as missing.

## 5. Reproduce

```bash
python -m pip install pdfplumber pypdfium2 pillow openpyxl
# evidence (now includes connection_observations)
python scripts/phase1_ingest.py "test-drawings/copeland-longsections-mh-schedule.pdf" --db out/copeland.db
# provisional graph
python scripts/phase4_reconcile.py out/copeland.db --out out/copeland_recon.db
# tests
python tests/test_units.py
python tests/test_p40.py
python tests/test_p41.py
```

## 7. Responses to the P4.0/P4.1 review (P4.1 re-hardening)

The review approved P4.0 and **reopened P4.1** after reproducing a false self-loop.
All the required-before-P4.2 gate items are addressed in `phase4_reconcile.py` v0.2.0:

| Gate item | Resolution + test |
|---|---|
| **Self-loop from independent recovery** (reproduced) | **Sequential assignment with one-time witness consumption + self-loop/overlap guards** (not yet a global bipartite match — wording corrected): a connection witness is consumed once; a pipe whose fall < 2×tol can't be split by invert (both ends → `ambiguous`); the same pit is never assigned to both ends. `test_self_loop_rejected` replays the exact case → both ends unresolved + issue. |
| Two-source cross-check claimed but not done | Printed endpoints are **now cross-checked** against connection evidence: `cross_view_exact` / `schedule_only` / `conflicting_identity`. Copeland: 19 cross-view ends. `test_conflicting_identity` verifies a disagreement raises an issue. |
| Network scoping lost in dicts | All in-memory keys scoped by `(network, id)`; pipes grouped by `(network, ref)`. `test_cross_network_no_merge`: foul+surface `S01`/`PN1.000` stay 2 pits + 2 pipes. |
| Placeholder identity provenance (`evidence_id=0`) | `identity_memberships` now store the **real** `observations`/`connection_observations` id, `evidence_kind`, and relation (supports/conflicts). |
| Partial graph not flagged | Structured `reconciliation_issues`: `unresolved_pipe_endpoint`, `ambiguous_endpoint_identity`, `conflicting_identity`, `partial_graph`. |
| Evidence DB not opened read-only | `_ro_connect` uses `mode=ro`; `test_readonly_evidence` asserts a write is rejected. |
| Node normalization over-merge | `normalize_node` returns `(id, status)` with **full-match** validation; suffixed ids → `alias` (not `exact`); malformed → `ambiguous`. `test_normalize` covers `S01XYZ`. |
| Terminal creation too permissive | Inferred terminals only for `Outfall/Headwall/Endwall`; unknown ids stay unresolved. `test_terminal_restriction`. |
| Run fingerprint incomplete | `reconciliation_runs` now records evidence ingest-run id, **evidence DB SHA-1**, schema version, tolerance hash. |
| Schema uniqueness | `UNIQUE(run_id, scoped_id)` on pits, `UNIQUE(run_id, network, link_id)` on pipes. |
| Connection link-mode index alignment | Reworked to **y-position-aware** with ambiguity rejection (`_nearest_y`). |
| Units NaN/inf | `_finite()` guard on every derivation. |

**Copeland result after re-hardening (unchanged, now safer):** 11/11 edges,
**22/22 ends**, **2 recovered**, **19 cross-view**, **0 issues**.

**Still deferred (honest):** label-mode provenance is **cell-level with parsed
role/value** (not per-token); a second full-topology consultant fixture; broader
adversarial GT (equal-distance ties, wrapped Plot label). Cross-view **field**
reconciliation + false-agreement measurement remain P4.2.

## 7b. Responses to the re-hardening review (review #2 of P4.1)

Review #2 confirmed the self-loop is closed but **reopened P4.1** on a mixed-witness
false-agreement path. All eight blocking gate items are now addressed and tested:

| Gate item | Resolution + test |
|---|---|
| 1. Contradictory witnesses silently ignored → false `cross_view_exact` | Endpoint now requires **every eligible witness** to agree (`conn_pits == {printed}`), not just one. Any disagreement → `conflicting_identity`. `test_mixed_witness_no_false_agreement` replays the exact S01/S07 case → NOT cross_view. |
| 2. Conflicting endpoint still written to graph | Conflict/ambiguous → `canonical_pit_id = NULL`; printed kept as `provisional_pit_id`; `canonical_pipe_ends.identity_status` added so queries select only resolved ends. `test_conflicting_identity` asserts NULL + provisional. |
| 3. Evidence relation calculated but discarded | `identity_memberships.relation` (+ `exclusion_reason`) added; supports/conflicts now stored. Test checks both witnesses are retained with relation. |
| 4. Arbitrary `fetchone()`/first-value selection | `_resolve_node_field` / `_resolve_num_field` evaluate **all** candidates; multiple distinct values → `conflict` (unresolved), never an arbitrary pick. |
| 5. Mixed support/conflict adversarial test | Added. |
| 6. Reversed-insertion-order conflict test | `test_reversed_order_determinism` — identical unresolved result both orders. |
| 7. Nullable-qualifier uniqueness | `field_resolutions.qualifier_kind/ref` are now `NOT NULL DEFAULT` (fixed before the table is populated). |
| 8. Stale packet line about `evidence_id=0` | Removed (§4). |

Recommended (non-blocking) also done: unit **conversion** finite/sign guards + tests;
"joint assignment" wording corrected to **sequential assignment with one-time witness
consumption**.

## 7c. Responses to review #3 (tolerance-cluster collapse)

Review #2's mixed-witness fix was confirmed; review #3 **reopened P4.1** on a subtler
false-recovery: a numeric endpoint-invert cluster was collapsed to its **minimum**,
then a connection was matched against that single scalar — so a connection within tol
of one cluster edge but outside tol of another member could be falsely recovered. The
principle is right: *a tolerance cluster is not one observation.* All 7 gate items now
addressed in `phase4_reconcile.py` v0.3.0:

| Gate item | Resolution + test |
|---|---|
| 1–2. Preserve the full cluster; require compatibility with the **complete** eligible invert set | `_cluster_num` keeps every value/obs; `_conn_in_cluster` requires the connection to lie within tol of **every** witness (interval `[hi-tol, lo+tol]`). `test_cluster_not_scalar` replays the exact 10.0000/9.9941/9.9882 case → **not** recovered. |
| 3. Surface + preserve conflicting endpoint-invert evidence | `il` cluster with spread > tol → `conflicting_endpoint_invert_evidence` issue; recovery blocked. `test_invert_conflict_surfaced`. |
| 4. Preserve every schedule-node observation id (supporting **and** conflicting) | `_node_candidates` returns all candidates; every one is written to `identity_memberships` with a `supports`/`conflicts` relation. `test_node_conflict_provenance` traverses both S01 + S07. |
| 5. Bump + hash algorithm/schema versions | `ALGO_VERSION 0.3.0`, `SCHEMA_VERSION 0.3.0`; run fingerprint now hashes `phase4_reconcile.py` + `phase4_schema.sql` + Python/SQLite. |
| 6. Reproduced tolerance-cluster regression | `test_cluster_not_scalar`. |
| 7. Exact tolerance-boundary test + documented policy | `test_tolerance_boundary_inclusive`; boundary is **inclusive** (`LEVEL_TOL` doc). |

Recommended also done: deterministic **strongest-status** pit aggregation
(`human>exact>alias>ambiguous`, order-independent); module docstring wording fixed.

## 7d. Responses to review #4 (auditability + evidence eligibility)

Review #4 **accepted the tolerance-cluster repair** and confirmed nothing fabricated,
then named two blocking auditability gaps. Both are now closed (v0.3.0, still
experimental):

| Blocking finding | Resolution + test |
|---|---|
| **1. Invert witnesses used but not persisted** — the `us_il_m`/`ds_il_m` observations that gate/block a match weren't in `identity_memberships` | Every participating invert observation is now written with relation **`supports_tolerance_gate`** / **`conflicts_tolerance_gate`**; the invert-conflict issue also stores the observation ids. Copeland: 22 gate memberships. `test_decision_traversal` proves node + invert + connection witnesses are all reachable from a canonical pipe end. |
| **2. No parse-status eligibility policy** — any normalized/heuristic value could decide identity | Versioned policy `ELIGIBILITY_VERSION=elig-1.0.0`: only `exact` inverts (`DECIDE_NUMERIC`) gate a match; only clean printed ids (`DECIDE_IDENTITY={exact, non_numeric}`) decide identity; everything else is **retained as `excluded` evidence with a reason**, never deciding. Applied to node, invert, and connection observations; folded into the run fingerprint. `test_ineligible_witness_cannot_decide`: a `normalized` invert cannot recover an endpoint and is kept as excluded evidence. |

Non-blocking (acknowledged, deferred): the cluster minimum stays a display
representative only (never a canonical level — P4.3 concern); link-mode y-alignment
remains a candidate generator; true global bipartite matching; second real topology
fixture; WAL-safe logical evidence hashing; the broader product/precision claims
remain unmeasured hypotheses. **Copeland unchanged: 11/11 edges, 22/22 ends, 19
cross-view, 0 issues.** P4.1 now has **14 adversarial/audit tests**.

## 8. What the reviewer is asked to judge

1. Are the five blocker resolutions (§1) genuine and complete, or do any reopen?
2. Is the **connection-evidence contract** (`connection_observations`) the right
   boundary — enough structure for reconciliation without the reconciler re-parsing
   geometry?
3. Is the **slope/units + derivation** math now correct and safely guarded?
4. Is the **identity-before-graph** implementation sound — especially recovering
   endpoints from connection evidence by invert-role match (any risk of a wrong
   recovery)? Note the ±6 mm match tolerance and single-candidate requirement.
5. Is leaving consultant-2 endpoints **unresolved** the right call vs inferring
   connectivity from ref naming?
6. What must P4.2 (cross-view field reconciliation) get right first — particularly
   the false-agreement measurement using `resolution_status_copeland.csv`?
