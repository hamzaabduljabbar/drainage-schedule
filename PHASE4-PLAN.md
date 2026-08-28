# Phase 4 — Reconciliation & Canonical Graph (experimental) — v2

Scope doc in the Phase 0/1 style, **revised after the Phase 4 architecture review**.
Phase 4 is cleared to build **experimentally**: no cross-source agreement becomes
trusted "green" confidence until the independent-verification + drawing-level holdout
bar (packet §8) is met.

The review approved the direction but required a **P4.0 data-contract + mathematics
hardening step before P4.1**. This v2 folds those fixes in. The five blockers and how
v2 resolves them are listed at the end.

---

## What Phase 4 ingests

The **Phase 1/2 evidence DB** (`observations`) — read-only. Phase 4 writes new tables
alongside and never mutates evidence. **Caveat the review caught:** the labels-first
invert matching this plan depends on needs the schedule's **connection rows** (a
manhole's per-pipe IN/OUT/SL inverts), which Phase 2 currently *discards*
(`if field in (..., "connections"): continue`). So P4.0 must first **extend Phase 2
to emit connection evidence** — see P4.0 below. Phase 4 must not re-parse raw tokens
inside the reconciler.

## What Phase 4 produces

1. A **provisional → canonical directed multigraph** — pits as nodes, pipes as
   directed edges (two structures may be joined by >1 conduit). "Canonical" only
   *after* identity resolution; a raw candidate graph is labelled **provisional**.
2. **Pipe-end level resolutions** (inverts live on a pipe endpoint at a pit, not as a
   scalar pit field) + **qualified field resolutions** for everything else.
3. A **reconciliation issue list** (structured, rule-versioned) for the review queue.
4. (Phase 5) reconciled Excel + annotated debug PDF.

## Units & math (fixed — was wrong in v1)

The evidence stores **`slope_1x`** (the `1:X` denominator; Copeland `20.7` = `1:20.7`).
This is **not** percent. Canonical internal representation and conversions:

```
fall          = il_us − il_ds                 (m, must be > 0 for downstream flow)
grade_ratio   = fall / length                 (dimensionless)
slope_1x      = length / fall = 1 / grade_ratio
grade_percent = 100 × grade_ratio = 100 / slope_1x
```

So `slope_1x = 20.7` → grade_ratio ≈ 0.0483 → **4.83%**, not 20.7%. We store the
printed `slope_1x` as evidence and normalise to `grade_ratio` with a documented,
versioned formula. **The legacy `derive.py` (which used `grade_pct`) must NOT be run
against `slope_1x`.**

**Derivation needs 3 of 4.** The relation ties `{fall(=il_us−il_ds), length,
grade_ratio}` — knowing any two gives the third; recovering an invert needs the other
invert too. So: **three independent inputs are required to solve the fourth**, never
two. All four permutations get unit tests; reject zero/negative fall, zero/negative
length, and ambiguous slope notation.

## Status taxonomy (evidence-based; renamed for honesty)

Field-level, never a calibrated probability. **Renamed** per the review: a manhole
schedule and pipe schedule on the same sheet are separate *views*, not statistically
independent sources.

| status | meaning |
|---|---|
| `cross_view_agreeing` | ≥2 **distinct witnesses** (different source view **and** different evidence region) agree within tolerance |
| `observed_single` | one witness only |
| `observed_conflicting` | distinct witnesses disagree → **both preserved, canonical value = NULL** |
| `derived_from_cross_view` | derived; every input is cross-view-agreeing or human-verified |
| `derived_from_single` | derived; ≥1 input is single-source |
| `derived_from_derived` | derived; ≥1 input is itself derived (dependency graph stored, cycle-checked) |
| `derived_blocked_conflict` / `derived_blocked_missing` | not derived — an input conflicts / is missing |
| `missing` | not observed, not derivable |
| `human_verified` | set only by a **review decision record** (Phase 3), not a bare flag |

**Witness distinctness rule (initial):** two witnesses must come from different source
views AND different evidence cells; duplicate values from the *same* printed cell
count once. Even then the result is *cross-view agreement*, not proof of correctness.

## Conflict rule (fixed — was contradictory in v1)

v1 said every resolution has "the chosen value" **and** conflicts are never
auto-resolved — a contradiction. **v2:** for `observed_conflicting`,
`resolved_value_num = NULL`, all candidates preserved relationally, **no
schedule-ready value** until a human decision or a governed precedence rule resolves
it. Derivations **may not** consume an unresolved conflict. A provisional
`display_candidate` may exist but is marked unusable for export/derivation.

## The S02 example (rewritten — v1 over-asserted)

Evidence establishes only: the S02 manhole cell contains `[81.495, 81.495, 81.420]`;
one downstream pipe end (PN1.000) is `81.495`; one upstream pipe end (PN1.001) is
`81.420`. v1 claimed the duplicate `81.495` "means a second pipe enters at the same
level" — **not safe from value multiplicity alone.** v2: match inverts to pipe ends by
**printed connection structure (labels/slots)**; the third value stays an **unmatched
observation** until its connection label/table position proves its role. It could be a
real second connection, a repeated sub-column, or a duplicate token — the reconciler
must not guess.

## Architecture (identity BEFORE graph — reordered per review)

```
observations
  → canonicalization candidates
  → network/system partitioning (foul ≠ surface; existing ≠ proposed)
  → identity matching + collision detection      (each match has its own status)
  → provisional nodes + pipe endpoints
  → canonical graph construction
  → cross-view field & connection reconciliation
  → derivation (versioned formulas, 3-of-4, cycle-checked)
  → constraint checks (lineage-aware, non-tautological)
  → reconciled views + issues
```

## Relational schema (not JSON id-lists — per review)

Immutable evidence stays in Phase 1/2 tables. New relational tables:

```
reconciliation_runs(id, algo_version, rulepack_version, ingest_run_id, config_hash)
canonical_pits(id, run_id, network, asset_status, scoped_id, sheet, …)
canonical_pipes(id, run_id, network, link_id, …)
canonical_pipe_ends(id, canonical_pipe_id, endpoint_role, canonical_pit_id, …)
identity_memberships(canonical_id, observation_entity_ref, match_status, evidence…)
field_resolutions(canonical_entity_id, field, qualifier_kind, qualifier_ref,
                  resolved_value_num, unit, status)     -- qualifier_kind ∈
                  {pit_scalar, pipe_endpoint, connection_slot}
resolution_candidates(field_resolution_id, value_num, source_view, …)
resolution_evidence(candidate_id, observation_id, relation)  -- supports|conflicts|excluded
derivations(field_resolution_id, formula_id, formula_version, raw_result, rounding, unit)
derivation_inputs(derivation_id, input_field_resolution_id)
reconciliation_issues(run_id, entity_id, severity, code, category, rule_id,
                      rulepack_version, params_json, detail, state)  -- state ∈
                      {open, acknowledged, resolved, waived}
review_decisions(field_resolution_id, reviewer, ts, reason, selected_candidate,
                 prior_resolution, tool_version, valid_after_reingest)
```

Depth is **not** universally `CL − lowest invert`: store the reference explicitly
(`depth_to_invert_m` / `depth_to_soffit_m` / `depth_to_base_m`) per consultant profile
(consultant 3's header literally says "Depth To Soffit").

## Constraint checks (lineage-aware — per review)

Each check must **exclude comparisons that share the same originating observation**
(else continuity is tautological — a node invert built from a pipe end will always
"agree" with that pipe end). Classify every finding as: mathematical contradiction /
extraction inconsistency / unusual engineering condition / project-rule warning /
incomplete graph. Backfall only when direction is resolved; diameter-decrease is a
warning; a terminal pipe leaving the sheet is not automatically an orphan; disconnected
components may be separate valid networks.

## Tolerances (versioned, not hard-coded)

±5 mm level comparison is an **initial experimental** value for 3-dp-metre fields,
stored in a versioned rule pack with boundary tests — not a locked universal. Grade
tolerance is defined only **after** fixing canonical units (in `grade_ratio`, e.g.
±0.0005), never the ambiguous "±0.1".

## Build order (P4.0 added — the hardening gate)

| Step | Deliverable | Gate |
|---|---|---|
| **P4.0 ✅ DONE** | **Data contract + math.** ✅ Phase 2 emits `connection_observations` (link/IL/Dia stacked **and** IN/OUT/SL labels, with cell+token provenance). ✅ `units.py` slope conversion + 4 derivations. ✅ Relational schema `phase4_schema.sql` (canonical pits/pipes/**pipe-ends**, resolution candidates + evidence, derivations, structured issues, review decisions). ✅ Topology + resolution-status GT for Copeland. | **MET** — connection evidence + slope math + all-4-derivations unit-tested; every Phase 4 input now exists as structured, provenance-linked evidence |
| **P4.1 ✅ DONE (hardened ×4)** | Candidate identity + provisional graph. Reopened 4× by review (self-loop → mixed-witness → tolerance-cluster collapse → auditability/eligibility), now v0.3.0: full-cluster invert matching, complete-witness eval, conflict→NULL+provisional, **all witnesses persisted incl. invert tolerance-gate + excluded evidence** (fully traversable), **versioned parse-status eligibility** (only exact decides; heuristic kept as excluded), invert-conflict issues, strongest-status aggregation, source-hashed fingerprint, self-loop guard, read-only evidence. | **MET** — Copeland 11/11 edges, 22/22 ends (2 recovered, 19 cross-view, 0 issues); **14 adversarial/audit tests** incl. all 4 reproduced review findings; consultant 2 stays partial/unresolved |
| **P4.2 ✅ STARTED** | Cross-view field reconciliation. `phase4_resolve.py`: reconciles each pipe-end invert from its pipe-schedule + manhole-connection witnesses; **cross_view_agreeing only when ≥2 distinct views agree in one tolerance cluster**; >1 cluster → observed_conflicting NULL; every candidate + evidence traversable; eligible (exact) witnesses only. | **MET (Copeland)** — matches resolution GT exactly: **21 cross_view_agreeing + 1 observed_single, false-agreement = 0, missed = 0, value-err = 0**. Adversarial: conflict→NULL, single-view never agreement. |
| **P4.3** | Derivation engine (normalised slope, versioned formulas, 3-of-4, block on conflict/missing, dependency graph) | all formula permutations + adversarial cases pass |
| **P4.4** | Constraint + issue engine (lineage-aware, rule-packed, structured issues) | seeded + real issue fixtures hit measured precision/recall, no critical missed contradiction |
| **P4.5** | Query API + experimental schedule view (excludes unresolved conflicts, surfaces partial/blocker, full evidence traversal) | every displayed value traces to evidence/derivation; export marked experimental |

## Success metrics (the false-agreement safety metric needs resolution GT)

Edge-list GT alone measures graph precision/recall but **not** false agreement. So GT
also covers: expected identity matches/non-matches, witness groups,
connection→pipe-end assignments, expected field status (agreeing/single/conflicting/
missing), expected candidates, expected unresolved conflicts, expected derivations &
blocks. Metrics, per-drawing: node/edge precision & recall, endpoint-direction
accuracy, identity merge/split errors, connection-assignment accuracy,
**false-agreement rate (target 0)**, missed-agreement rate, conflict recall,
incorrect-canonical-value rate, derivation correctness + inappropriate-derivation rate,
issue precision & recall. Seeded conflicts create **new** fixtures, never mutate the
sole evidence DB.

## Decisions (locked)

- **Invert matching:** labels first (IN/OUT/SL), value-proximity only **ranks**
  candidates — never establishes `cross_view_agreeing` alone; requires topology +
  endpoint role + uniqueness + an ambiguity margin, else the connection stays
  unmatched.
- **Topology + resolution-status ground truth:** built in P4.0, not deferred.
- **Foul/surface identity:** network-scoped; never auto-reconcile MHF↔MHS.
- **Consultant 3:** no separate pipe schedule → partial graph, flagged not faked.

## Blockers from the review → resolution in v2

1. Phase 2 discards `connections` → **P4.0 extends Phase 2** to emit
   `connection_observations` with provenance (unblocks labels-first matching).
2. `(entity, field)` can't hold per-endpoint inverts → **`canonical_pipe_ends` +
   qualified `field_resolutions`** (pipe_endpoint / connection_slot / pit_scalar).
3. Slope/units + 2-vs-3 variables → **`slope_1x` conversion fixed; derivation requires
   3 inputs**; legacy `derive.py` retired for slope.
4. "Independent source" undefined → **`cross_view_agreeing` + witness-distinctness by
   lineage**.
5. "Chosen value" vs "never auto-resolved" → **conflict ⇒ canonical value NULL**,
   candidates preserved, derivation blocked.
Plus: relational provenance (not JSON), identity-before-graph, explicit depth
semantics, lineage-aware constraints, versioned tolerances, resolution-status GT.

## Status

**P4.0 built and green.** Delivered: `connection_observations` evidence (both
layouts, with provenance + a passing test that the S02 duplicate is a **Plot**
connection, not a second main), `units.py` (slope `1:X`↔ratio↔% + the four
derivations, 18 assertions), `phase4_schema.sql` (relational reconciliation model),
and Copeland topology + resolution-status ground truth (21 of 22 pipe-ends are
two-witness `cross_view_agreeing` — 2 of them flagged as P4.1 identity-resolution
targets for the "S05 inlet"/"S06 outlet" suffix).

**Next action = BUILD P4.1** (candidate identity + provisional graph), which the GT
now makes measurable.
