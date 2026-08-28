# Phase 4.1b — Convention Topology Recovery (scope & plan)

**Revision 3** — the Rev 2 conceptual architecture was approved; this revision pins the
three implementation contracts the second review required: (1) a safe, already-reconciled
source for anchor inverts (a split resolution stage); (2) a concrete generalized
dependency/supersession schema; (3) content-addressed synthetic-node ids — plus bounded
hypothesis enumeration, uncertainty quality gates, and confidence-axis persistence/migration.

Additive only: never overwrites a P4.1 identity resolved from real node references, never
mutates the evidence DB.

---

## 0. Stage contract (explicit & executable — the key structural change)

Topology needs RECONCILED anchor inverts, but the old ordering put it before any numeric
resolution. The resolution stage is therefore SPLIT so topology consumes already-reconciled
anchor values (never a raw first-value invert):

```
P4.1  canonical identity graph
  → P4.2a  scalar/anchor resolution   (manhole invert cl/il, pipe length, gradient — via the
                                        SHARED resolver shell: physical-lineage grouping,
                                        eligibility, within/across-lineage conflict refusal)
  → P4.1b  topology hypothesis enumeration + constraint checking (consumes P4.2a anchors)
  → P4.2b  endpoint resolution   (consumes observed evidence AND recovered assertions via
                                   SEPARATE policy paths — never conflated)
  → P4.3   derivation
  → P5     display
```

P4.2a/P4.2b reuse the existing P4.2 resolver core (they are passes of it, not a second
implementation). An anchor with conflicting / null / ineligible invert data **cannot
constrain topology**. `observed_single` anchors are permitted but the resulting topology is
always `display_state='review'`. The stage number is secondary to this explicit ordering.

---

## 1. Honest framing — an inferred hypothesis, numerically constrained (not observed)

Some schedules (e.g. consultant2) omit pipe↔manhole linkage; it lives only in the naming
convention and the plan geometry. P4.1b recovers a **topology HYPOTHESIS** and tests it:

- **Naming convention PROPOSES** which pipes lie between which anchor manholes, and in what
  order. This is a hypothesis, not evidence of connectivity.
- **Printed-gradient geometry CONSTRAINS** that hypothesis: between two anchor manholes the
  cumulative Σ(length ÷ gradient) must equal the anchor invert drop. This is an
  independent *numeric constraint*, not an independent observation of the endpoints.

So a passing chain is **`convention_hydraulically_consistent`** — an inferred topology
corroborated by a numeric constraint — NOT the equivalent of an observed cross-view
endpoint. It is displayed below every observed/derived class and always carries a
"verify against plan" flag.

**Uniqueness is the real gate.** Because different sequences can share a near-equal
cumulative fall (rounded lengths/gradients, repeated slopes, omitted nodes, parallel pipes),
agreement of ONE candidate is not enough. P4.1b **enumerates every convention-compatible
hypothesis for a span**, bounded by the rule pack (§5a), and promotes a recovery only when
**exactly one survives** all constraints (direction, completeness, monotonic fall, hydraulic
interval quality). Zero survivors → `topology_gradient_conflict`. More than one →
`topology_ambiguous`. Enumeration hitting the rule pack's candidate cap → `search_incomplete`.
All three → **no decisive endpoint recovered** (never "unique because only one was examined").

Motivating fixture (consultant2 foul run 1): between MHF1.0 and MHF1.2 the single
convention-compatible span PNF1.0+PNF1.1 gives cumulative fall 0.265 m vs anchor drop
0.266 m — one surviving hypothesis. This is a *fixture*, not general validation (see §9).

---

## 2. Data model — inferred output kept strictly separate from evidence

**No inferred row is ever written to the evidence DB or to `connection_observations`.**
P4.1b writes only to new reconciliation-layer tables:

- `topology_hypotheses` — (id, run_id, resolver_run_id, convention_version, rulepack_id,
  network, run, span_from_anchor, span_to_anchor, status, survivor_count,
  overlap_class, residual, tolerance_interval_json, score).
  `status ∈ {consistent_unique, ambiguous, gradient_conflict, uncorroborated,
  search_incomplete}`.
- `topology_hypothesis_edges` — proposed pipe endpoints + synthetic intermediate nodes for
  one hypothesis (hypothesis_id, pipe_link, us_node_ref, ds_node_ref, orientation).
- `recovered_endpoint_assertions` — downstream-consumable output of a UNIQUE surviving
  hypothesis (assertion_id, hypothesis_id, canonical_pipe_end_id, canonical_node_id,
  display_ref, anchor_invert_value, origin='inferred_topology'). **Field semantics:** an
  ANCHOR endpoint carries `anchor_invert_value` (the P4.2a-reconciled value it was
  constrained through) + a canonical_node_id; a SYNTHETIC intermediate endpoint carries
  canonical_node_id (continuity) but `anchor_invert_value = NULL` — its invert is left for
  P4.3 to DERIVE, never asserted as topology evidence. `display_ref` is text-for-display
  only; joins use `canonical_node_id`, never text.

### Generalized dependency graph (the supersession contract)

Provenance AND invalidation run through one typed edge table — the shared closure traverses
it, not stage names or derivation-inputs alone:

```
artifact_dependencies(
  id, created_by_run,
  output_kind, output_id,      -- what was produced
  input_kind,  input_id,       -- what it consumed
  relation                     -- constrains | asserts | resolves | derives
)
-- kinds: observation | field_resolution | topology_hypothesis | endpoint_assertion | node
```

- **Observations are immutable roots** — never superseded; they only ever appear as `input`.
- Edges recorded: anchor/scalar resolutions **constrain** a hypothesis; a unique hypothesis
  **asserts** an endpoint assertion; P4.2b **resolves** a field resolution FROM an assertion;
  P4.3 **derives** FROM field resolutions.
- **Closure:** retiring any output supersedes every current artifact reachable forward
  through `artifact_dependencies` to a fixpoint, in one transaction. This replaces the
  derivation-inputs-only walk (which becomes a special case).
- **DB-level uniqueness:** a partial unique index guarantees one current artifact per logical
  endpoint/assertion key.
- **P4.1 graph rebuild** changes canonical entity ids → forces a clean reconciliation rebuild
  (topology/resolution are not migrated across a graph rebuild); documented, not silently
  remapped.

P4.2b consumes `recovered_endpoint_assertions` through a **separate policy path**
(`origin='inferred_topology'`) — never an observed `source_view` family — so a recovered
value can never manufacture `cross_view_agreeing`; at most it yields a distinct
`convention_hydraulically_consistent` resolution.

**Evidence immutability is a tested invariant:** evidence DB hash + row counts identical
before and after P4.1b (§8 test 11).

---

## 3. Synthetic intermediate nodes

A corroborated chain may span an intermediate node with no manhole (e.g. between PNF1.0 and
PNF1.1). That boundary is a **`synthetic_chain_node`**:

- a distinct canonical node type, NOT a manhole — it never appears in the Manhole Schedule;
- a **content-addressed id** = versioned hash over CANONICAL CONTENT ONLY:
  `convention_version | network | convention_run | upstream_pipe_scoped_id |
  downstream_pipe_scoped_id | boundary_token`. It **excludes** any resolver-run id, hypothesis
  row id, insertion order, timestamp or DB primary key — so it is identical across reruns and
  changed insertion order (§8 tests 13, and added-test 5). Both the readable scoped id and the
  full hash input are persisted for audit;
- labelled in P5 as an inferred intermediate connection;
- designed so later plan-geometry evidence can replace/merge it audibly.

---

## 4. Direction is evaluated, not assumed

Numeric segment order gives *adjacency*, not *flow direction*. P4.1b evaluates **both
orientations** of a span and accepts only the unique orientation giving positive falls
consistent with the anchor inverts and the convention policy. Backfall in anchors, or two
admissible orientations, → refusal. Segment tokens are parsed **numerically and
unambiguously** (`1.2` vs `1.10`, leading zeros, suffixes, gaps, duplicates) with a defined
policy or refusal per case (§8 test 3).

---

## 5. Uncertainty-aware corroboration (interval + quality gates, not just overlap)

A cumulative fall accumulates uncertainty from every printed length and gradient plus both
anchor inverts. P4.1b compares the **anchor-drop interval** against the **cumulative-fall
interval**, each built from per-input printed precision — but interval overlap ALONE is
insufficient (broad intervals almost always overlap). Quality gates, all persisted:

- **max allowed uncertainty** per input AND for the whole span (from the rule pack); a span
  exceeding it → `uncorroborated`/withheld, never `consistent_unique`.
- **normalized residual / overlap fraction** classified as `overlap_class ∈ {strong,
  marginal, none, indeterminate}`. `strong` → pass; `marginal` → pass with `display_state='review'`;
  `none` → `gradient_conflict`; `indeterminate` (broad/unknown precision) → `uncorroborated`.
- stored per hypothesis: raw values, per-input precision, computed intervals, residual,
  overlap_class, formula version, effective threshold.

Supported gradient encodings are explicit (`1:X`, percent, decimal); zero/negative/
non-finite are rejected; units are never silently mixed.

## 5a. Rule-pack grammar (bounds the candidate space)

"Every convention-compatible hypothesis" is defined by an explicit, versioned **rule pack**
keyed to a consultant/template fingerprint. Each rule pack declares:

- accepted id grammar + normalization (e.g. `PN<F|S><run>.<seg>` / `MH…`, decimal-segment
  parsing for `1.2` vs `1.10`, leading zeros, suffixes);
- adjacency rules, allowed gaps, and **maximum span size** (segment count);
- whether pipes may be skipped / repeated / reversed;
- permitted anchor pairings;
- branch/parallel detection → **refusal** unless uniquely resolvable;
- a **deterministic upper bound on candidate count**, and `search_incomplete` (withheld)
  when exceeded.

A drawing whose fingerprint matches no registered rule pack gets **no recovery** — recovery
is opt-in, never a default guess.

---

## 6. Confidence as dimensions, not one fragile rank

P4.1b (and P5) describe each value on three independent axes rather than a single ordering:

- **origin:** `observed` | `inferred_topology` | `derived`
- **agreement:** `cross_source` | `single_source` | `constrained` (numeric constraint only,
  e.g. topology) | `ambiguous` | `conflicting`
- **display_state:** `confirmed` | `review` | `withheld`

`convention_hydraulically_consistent` = origin `inferred_topology`, agreement `constrained`,
display_state `review`. P5 maps the triple to a colour/label; downstream logic branches on
the axes, not a total rank. `observed_conflicting` stays a *withheld contradiction*, never
merely "lower confidence".

**Persistence + migration contract.** The three axes are added as explicit columns
(`origin`, `agreement`, `display_state`) on `field_resolutions`, with existing `status`
values back-mapped deterministically (e.g. `cross_view_agreeing → observed/cross_source/
confirmed`; `observed_conflicting → observed/conflicting/withheld`). A **CHECK constraint (or
central validator)** rejects impossible combinations (e.g. `inferred_topology + cross_source +
confirmed`). The change ships through the existing versioned `ensure_schema` migration
(bump `SCHEMA_VERSION`, transactional ALTER + backfill, refuse newer-than-tool DBs) — the
same contract proven in P4.3 review round 4.

---

## 7. Dependency & rerun direction (corrected)

Ordering: **P4.1 graph → P4.1b topology → P4.2 resolve → P4.3 derive → P5.** Invalidation
follows recorded input edges (`topology_hypothesis_inputs`, and P4.2 dependency edges on
consumed assertions), NOT stage names:

- a **P4.1b (topology) rerun** transitively supersedes the P4.2 resolutions that consumed
  its assertions and the P4.3 derivations beyond them;
- a **P4.2 rerun** replaces P4.2 output but does NOT retire an unchanged upstream topology
  hypothesis;
- a **P4.1 graph rebuild** invalidates topology (canonical entities may have changed).

P4.1b is its own immutable stage run (`stage='topology'`); every P4.2 result consuming a
recovered assertion records an explicit dependency edge so the closure can retire it.

---

## 8. Tests P4.1b must ship with

1. Consultant2 foul run 1: the unique consistent span recovers; assertions attributed;
   chain monotonic; P4.3 gradients match printed.
2. **Gradient conflict** — printed gradients contradict the anchor drop → recover nothing,
   raise `topology_gradient_conflict`.
3. **Ambiguity** — two convention-compatible hypotheses with equal cumulative fall →
   `topology_ambiguous`, no decisive recovery.
4. **Cross-scope** — same naming pattern in two networks/runs → no contamination.
5. **Segment parsing** — `1.2` vs `1.10`, gaps, duplicates, suffixes → deterministic
   policy or refusal.
6. **Direction** — a reverse-numbered but hydraulically valid chain → orientation handled
   explicitly; ambiguous orientation refused.
7. **Parallel/repeated** segment references → refusal unless uniquely resolved.
8. **Bad inputs** — missing/zero/negative/non-finite length or gradient → no recovery.
9. **Interval boundary** — accumulated rounding near tolerance → interval-based decision.
10. **Additive** — a Copeland end resolved from node refs is never overwritten; `unresolved`
    is distinguished from `conflicting`.
11. **Evidence immutability** — evidence DB hash + row counts unchanged after P4.1b.
12. **No false green** — a recovered assertion never yields `cross_view_agreeing`.
13. **Synthetic node stability** — identical reruns produce identical synthetic node ids;
    they never appear as real manholes.
14. **Rerun direction** — a topology rerun transitively invalidates consuming P4.2b/P4.3
    output through `artifact_dependencies` to a fixpoint; a P4.2b rerun does NOT retire
    unchanged topology.
15. Full existing P4.1/P4.2/P4.3/P5 suites stay green; Copeland output unchanged.
16. **Conflicting raw anchor** invert cannot constrain or promote topology (P4.2a refuses it).
17. **Agreeing duplicate anchor** observations retain all provenance without double-weighting.
18. **Full-chain invalidation** — assertion → P4.2b resolution → P4.3 derivation retired to a
    fixpoint on topology rerun.
19. **Issue-only topology rerun** with no assertions still retires its prior same-stage run.
20. **Synthetic id stability** across reruns, changed insertion order, and unrelated added rows.
21. **Candidate-cap exhaustion** → withheld `search_incomplete` (not falsely unique).
22. **Broad/unknown uncertainty** → `uncorroborated` even when intervals overlap.
23. **Illegal confidence-axis combination** is rejected by the constraint/validator.
24. **Schema migration** — an older reconciliation DB migrates transactionally or fails with a
    clear rebuild instruction.
25. **Synthetic endpoint never leaks** into the Manhole Schedule or appears as an observed node.

---

## 9. Scope honesty & rollout

- P4.1b supports **documented linear consultant naming conventions** with anchor inverts and
  complete numeric inputs. It does NOT solve arbitrary "topology not in tables", and it does
  not by itself de-risk US drawings — US naming conventions and datasets need separate study.
- The convention is an **opt-in rule pack** keyed to a consultant/template fingerprint, NOT
  enabled by default. A drawing whose fingerprint isn't recognized gets no recovery.
- Consultant2 foul run 1 is a motivating fixture, not validation. Before enabling by default,
  validate across multiple runs AND at least one independently-sourced set, including
  negative cases.

---

## 10. Out of scope (deferred)

- Plan-geometry topology (connectivity from drawing vectors).
- Junction/branch resolution where runs merge beyond what ids state → `unresolved`.
- Recovery on ids that don't match a registered convention rule pack.
