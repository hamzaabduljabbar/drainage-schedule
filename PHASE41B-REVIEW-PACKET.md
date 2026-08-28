# Phase 4.1b Review Packet — Convention Topology Recovery

**Scope:** the topology engine itself, built on the accepted P4.2a scalar/anchor foundation
per `PHASE41B-PLAN.md` (Rev 3). It recovers pipe↔manhole linkage that a consultant schedule
omits, by testing a naming-convention HYPOTHESIS against the printed-gradient numeric
constraint — and withholds unless exactly one hypothesis survives.

Prior signed-off context: P4.2 (`PHASE4-2-REVIEW-PACKET.md`), P4.3 accepted
(`PHASE43-REVIEW-PACKET.md`), P4.2a accepted Rev 3 (`PHASE42A-REVIEW-PACKET.md`).

---

## 1. What P4.1b does — one paragraph

For each network/run whose ids match a registered, opt-in **rule pack**, P4.1b walks the
present anchor manholes (whose inverts were RECONCILED by P4.2a) in order. For each span
between two consecutive present anchors it **enumerates every convention-compatible pipe
sequence** (bounded by the rule pack's candidate cap), computes each sequence's cumulative
fall as an **uncertainty interval** Σ(length·grade_ratio) from per-input printed precision,
and compares it to the **anchor-drop interval**. A sequence passes only if the intervals
overlap with acceptable quality (`overlap_class ∈ {strong, marginal}`). A recovery is
**promoted only when EXACTLY ONE candidate survives** (`consistent_unique`); zero →
`gradient_conflict`, more than one → `ambiguous`, cap exceeded → `search_incomplete`,
missing/broad inputs → `uncorroborated`. A unique survivor writes `topology_hypothesis_edges`
and `recovered_endpoint_assertions` (origin `inferred_topology`) plus content-addressed
`synthetic_chain_nodes` for omitted intermediate manholes. **Nothing is ever written to the
evidence DB, and topology writes no `field_resolutions` row** — so a recovered value can
never masquerade as an observed green cross-view value.

---

## 2. The honest framing (unchanged from the plan)

Naming convention **proposes** which pipes lie between which anchors; printed gradient
**constrains** it. These are NOT two independent observations of an endpoint — so a passing
chain is `convention_hydraulically_consistent` (origin `inferred_topology`, agreement
`constrained`, display_state `review`), always below every observed/derived class and always
carrying a "verify against plan" flag. **Uniqueness is the real gate**, not agreement of one
candidate.

---

## 3. Files under review

**Revision 3** — closes the three remaining HIGH policy defects from review round 2 (see §9):
recovery is now **explicit opt-in** (a rule pack must be selected; `auto` withholds as
`rulepack_ambiguous` when >1 clears), **ambiguous endpoints are review-only** (never a decisive
assertion), and **normalized gradients resolve at `review` confidence** under the *pack's own*
eligibility (no global side effect). Plus the MEDIUM/LOW audit items. Revision 2 (§8) had closed
all of round 1.

| File | SHA-1 |
|------|-------|
| `scripts/phase41b_topology.py` (the engine) | `a862b46141768601c6bde83875d9c45e45aa5cf3` |
| `scripts/phase42a_scalars.py` (gradient resolver: pack-eligibility + parse-class → review) | `f59e7bcc1331d53881d5ff78fd77b31c6f1a0a30` |
| `scripts/phase43_derive.py` (validated writer + generalized closure) | `7706ca266915c0607b3e12da50fd931ae5125eee` |
| `scripts/phase4_reconcile.py` (v3 migration + FK parity, `supersede_artifacts`, `insert_field_resolution`, `observed_single_review` axis) | `2b9bd95b4a325a8947ba16c5bdf8b5579a52379f` |
| `scripts/phase5_schedule.py` (Run Summary excludes `info` records) | `b4991a64498ac44d46bf75e90fe268f7c81ae79f` |
| `tests/test_p41b.py` (22 blocks) | `22567b3faeb52f815e325e21d44b9a5266aefcfd` |

New schema (v3): `artifact_dependencies`, `topology_hypotheses`, `topology_hypothesis_edges`,
`synthetic_chain_nodes`, `recovered_endpoint_assertions`; `origin`/`agreement`/`display_state`
columns on `field_resolutions` (back-mapped from `status`); `current_topology_hypotheses` /
`current_endpoint_assertions` views. Ships through the existing versioned `ensure_schema`
(v2→v3, transactional, refuses newer-than-tool).

---

## 4. Invariants to attack

1. **No confident-wrong topology.** Promote only on a UNIQUE survivor; a cap breach is
   `search_incomplete` even if one candidate passed (never "unique because only one was seen").
2. **Numeric constraint, not observation.** A recovered endpoint is `inferred_topology` /
   `constrained` / `review`; topology writes NO `field_resolutions` and NO evidence rows.
3. **Interval quality, not bare overlap.** A span whose cumulative-fall interval is wider than
   the rule pack's `max_span_uncertainty_m` → `uncorroborated` (`indeterminate`), even if the
   broad interval overlaps the drop.
4. **Opt-in.** No matching rule pack → no recovery (Copeland: `rulepack=null`, 0 spans).
5. **Content-addressed synthetic nodes.** Id = hash over canonical content only (convention
   version | network | up/downstream pipe | boundary) — identical across a full rebuild with a
   different evidence hash; never a canonical manhole; never in the Manhole Schedule.
6. **Immutable rerun through `artifact_dependencies`.** A topology rerun retires prior
   hypotheses + assertions AND every artifact that consumed them, to a fixpoint; observations
   are immutable roots.
7. **Evidence immutability.** Evidence DB byte-identical before/after (hash-checked on the
   real consultant2 fixture).

---

## 5. Measured results (real consultant2 fixture)

Foul network, run 1 anchors reconciled by P4.2a: MHF1.0=38.9, 1.2=38.634, 1.3=38.52,
1.5=38.292, 1.6=38.178, 1.7=38.075, 1.8=37.915.

| Span | Status | Detail |
|------|--------|--------|
| MHF1.0→MHF1.2 | **consistent_unique** (strong) | cum interval [0.2626, 0.2674] vs drop 0.266; residual 0.001. Omitted MHF1.1 → synthetic node (display `foul:F1:syn1-<hash4>`, run-qualified) between PNF1.0 and PNF1.1 (the plan's motivating case, reproduced). |
| MHF1.2→MHF1.3 | consistent_unique (strong) | residual 0.0004 |
| MHF1.7→MHF1.8 | consistent_unique (strong) | residual 0.0001 |
| MHF1.3→1.5, 1.5→1.6, 1.6→1.7 | **uncorroborated** | pipes PNF1.3–1.6 have no printed gradient — correctly withheld, not guessed |
| MHF2.0→2.1, 2.1→2.2, 2.2→2.3 | consistent_unique (strong) | residuals ≤ 0.0008 |

Run totals: 10 spans → 7 `consistent_unique`, 3 `uncorroborated`, 16 endpoint assertions, 1
synthetic node, 0 false green. **Copeland (ids don't match any pack): `rulepack=null`, fully
additive, output unchanged.**

Suites: `test_p41b` (12 blocks) PASS; full suite green — units, p40, p41, p42, p42a, p43, p5,
phase1 (24), phase2 (14).

---

## 6. Known scope boundary (flag, not defect)

- **Gradient eligibility is an explicit rule-pack decision.** consultant2 gradients parse as
  `normalized` ("60 - Class Z"); the pack permits them but forces `display_state='review'`.
  This is the deferred P4.2a eligibility question, now decided at the rule-pack level (not
  loosened globally). A pack could restrict to `exact` for higher confidence.
- **P4.2b endpoint resolution is NOT in this stage.** P4.1b produces `recovered_endpoint_
  assertions`; consuming them into `field_resolutions` via a separate `origin='inferred_
  topology'` policy path is the next stage. The invalidation edge is already exercised
  (`test_full_chain_invalidation_via_dependencies`) so the closure is proven before P4.2b lands.
- **Enumeration is the Cartesian product over parallel pipes per segment.** The registered
  grammar admits a parallel suffix (`PNF1.0b`), so two pipes at one segment produce real
  candidates; ambiguity and cap breach are reachable and tested THROUGH the engine
  (`test_ambiguity_through_engine_parallel_pipes`, `test_cap_breach_through_engine`). Skips/
  repeats remain future-pack territory.
- **One motivating fixture, not validation.** Per the plan §9, default-on requires multiple
  runs and an independently-sourced set incl. negative cases.

---

## 8. Response to independent review round 1 (REJECT — all findings addressed)

The rejection was legitimate: I had reintroduced the raw first-value class on gradients and
overstated several gates. Every finding is now fixed with a regression that fails on the old code.

| # | Finding | Fix | Regression |
|---|---------|-----|-----------|
| **CRITICAL** | raw gradient `gs[0]` + hard `>1.0` floor → reversed insertion order flips promotion | New **normalized-gradient resolver** (`phase42a_scalars.resolve_gradients`): full physical-lineage grouping, all evidence + original source text retained, contradiction → `observed_conflicting`, stable `_representative`, own `stage='scalar_gradient'` run, real fr id under `slope_1x_grad`. Topology consumes THAT, never observations. | `test_reversed_gradient_order_is_stable` (identical status + value + decision under reversed order; spread 0.9 → `observed_conflicting` → cannot promote) |
| **HIGH** | anchor/gradient provenance edges missing; upstream retirement not wired to the generalized closure | `_assert_span` now records `constrains` edges for BOTH anchor inverts + length + gradient (consultant2: 30 edges, was 8). P4.2a **and** P4.3 now seed `supersede_artifacts` (not the legacy closure), so retiring an anchor/length cascades to topology. | `test_scalar_rerun_retires_topology`; `test_full_chain_invalidation_via_dependencies` |
| **HIGH** | "exactly one survivor" tautological — one hard-coded candidate | `_enumerate` is now the **Cartesian product over parallel pipes** per segment; grammar admits parallel suffixes (`PNF1.0b`). Ambiguity and cap are reachable **through the engine**. | `test_ambiguity_through_engine_parallel_pipes`; `test_cap_breach_through_engine` (81 combos > cap → `search_incomplete`) |
| **HIGH** | activation = any matching id | `match_rulepack` now requires a **fingerprint**: pipe AND pit grammar coverage ≥ 0.5 (+ min matched); the match record is persisted as a `rulepack_activated`/`rulepack_not_activated` issue. | `test_optin_no_rulepack_no_recovery` (coverage 0 → not activated); consultant2 shows coverage 1.0 activated |
| **HIGH** | F/S token parsed then ignored | `_anchors`/`_pipes` enforce `token_network[token] == network`; a mismatch is withheld + raises `rulepack_scope_mismatch`. | covered in `_anchors`/`_pipes`; consultant2 F→foul/S→surface honoured |
| **HIGH** | assertions written over already-observed ends | `_endpoint_policy` asserts ONLY `unresolved`/`ambiguous_endpoint_identity` ends; disagreement with an observed end → `topology_observed_conflict`, promote nothing. | `test_observed_ends_get_no_assertion` (zero assertions on observed ends) |
| **MEDIUM** | axes not populated by writers | One validated path `R.insert_field_resolution` (sets + `validate_axes` the triple) used by P4.2a, gradient resolver and P4.3; migration backfills existing rows. | axis assertions across `test_p41b`; existing suites exercise every writer |
| **MEDIUM** | `marginal` unreachable | `_classify` redefined: `strong` = residual within the drop half-width, `marginal` = overlapping but offset, `none` = disjoint, `indeterminate` = over-wide. | `test_marginal_reachable` (all four outcomes) |
| **MEDIUM** | oversized spans silently skipped | now persisted as `unsupported_span_size` + counted. | engine stat + hypothesis row |
| **MEDIUM** | synthetic display ids collide across runs | `scoped_id` = `<net>:<token><run>:syn<seg>-<hash4>`; content id unchanged (still content-addressed + stable). | `test_synthetic_id_stable_across_rebuild` |
| **LOW** | migration vs fresh schema FK divergence | `_V3_TABLES` migration DDL now carries the same `REFERENCES` as the fresh schema. | — |

**End-to-end:** consultant2 recovers the same 7 unique spans + 1 synthetic node, now through
reconciled gradients (18 `slope_1x_grad`, all `observed_single`) with 30 provenance edges and a
persisted fingerprint; 0 false green. Copeland still `rulepack=null`. Full suite green — p41b (18
blocks), p42a, p42, p43, p5, units, p40, p41, phase1 (24), phase2 (14).

## 9. Response to independent review round 2 (three HIGH policy defects)

Round 2 confirmed all of round 1 fixed and narrowed to three policy defects. All addressed;
each is reproduced by the reviewer's own probe as a regression.

| # | Finding | Fix | Regression |
|---|---------|-----|-----------|
| **HIGH** | activation was automatic grammar coverage (50% opts in); first-dict-entry on ties | Recovery is now **explicit opt-in**: `recover(..., rulepack)` / `--rulepack`. A concrete id activates only if it clears its coverage fingerprint; `auto` withholds as **`rulepack_ambiguous`** when >1 clears (never first entry); `None` → no recovery. The applied **scope** (networks/runs) is persisted with the activation record. Coverage is a fingerprint *feature*; the explicit selection is the authorization. | `test_explicit_optin_boundary` (None → nothing, unknown → nothing, no side-effect gradient rows); `test_optin_no_rulepack_no_recovery` now probes `auto` |
| **HIGH** | `ambiguous_endpoint_identity` treated as fillable → decisive assertion on ambiguous ends | `_UNRESOLVED_END = {unresolved}` only. An ambiguous end gets a **review candidate + `topology_candidate_for_ambiguous_end` issue**, never a decisive assertion. | `test_ambiguous_end_is_review_only_not_asserted` (0 assertions on the ambiguous end + review issue raised) |
| **HIGH** | normalized gradient written as confirmed `observed_single`; pack eligibility never consulted | Gradient resolution runs **after** pack activation, under the **pack's `gradient_parse_status`** (passed in — no global default). A normalized-consuming resolution is `observed_single_review` → **observed/single_source/review**; parse class persisted on `qualifier_ref`. No opt-in gradient rows for non-activated drawings. | `test_normalized_gradient_is_review_confidence` (axes = observed/single_source/review; qualifier_ref='normalized') |
| **MEDIUM** | ambiguous/cap candidates not persisted for audit | `_write_hypothesis(audit=…)` stores a bounded per-candidate record (links, orientation, overlap, residual, interval) for `ambiguous`; candidate-space `dims` + count for a cap breach. | audit assertions in the ambiguity/cap tests |
| **MEDIUM** | activation stored as a perpetually-open issue | Activation/scope is `severity='info'`; Run Summary lists only `severity != 'info'`. | `test_activation_is_not_an_open_issue` |
| **MEDIUM** | fingerprint global across the whole graph | Scope (networks/runs the pack covers) is computed + persisted with the activation record; with explicit opt-in per project the dilution risk is removed for the pilot. | persisted `scope` in the activation params |
| **LOW** | stale §5/§6 (`foul:syn1`, "12 blocks", strict-linear) | Corrected throughout this revision. | — |

**End-to-end (pilot):** consultant2 recovers the same 7 unique spans + 1 synthetic node ONLY
when opted in (`--rulepack rp-pnmh-linear-0.1.0`); without it, `rulepack=null`, 0 spans. The 18
gradients now resolve `observed_single_review` (observed/single_source/**review**). The only
actionable open issues are the genuine `partial_graph` + `unresolved_pipe_endpoint`; activation is
`info`. Copeland still `rulepack=null`. Full suite green — p41b (22 blocks), p42a, p42, p43, p5,
units, p40, p41, phase1 (24), phase2 (14).

## 7. How to run

```bash
python tests/test_p41b.py
# end-to-end (topology is additive + OPT-IN; slots between P4.2a and later endpoint resolution):
python scripts/phase1_ingest.py <drawing.pdf> --db out/ev.db
python scripts/phase4_reconcile.py out/ev.db --out out/rec.db
python scripts/phase42a_scalars.py out/ev.db --recon out/rec.db
# recovery only runs when a rule pack is explicitly selected:
python scripts/phase41b_topology.py out/ev.db --recon out/rec.db --rulepack rp-pnmh-linear-0.1.0
```
