# Phase 4.2b Review Packet — Endpoint Resolution from Recovered Topology

**Scope:** the stage that turns a UNIQUE surviving topology hypothesis's
`recovered_endpoint_assertions` (P4.1b) into first-class endpoint `field_resolutions`, so P5
and P4.3 consume a uniform persistence model instead of special-casing assertions. This is
the SEPARATE POLICY PATH the P4.1b architecture review mandated — a recovered value enters
through `origin='inferred_topology'` and can never manufacture an observed cross-view value.

Prior signed-off / accepted context: P4.2 (`PHASE4-2-REVIEW-PACKET.md`), P4.2a
(`PHASE42A-REVIEW-PACKET.md` Rev 3), P4.1b (`PHASE41B-REVIEW-PACKET.md` Rev 3 — reviewer:
"suitable for an explicitly configured consultant2 pilot").

**Revision 3** — closes the round-2 HIGH: stage order is now an ENFORCED invariant, not a
convention. P4.2b **fails closed** if the observed resolver hasn't run, and never writes a
topology invert without a concrete observed-state `decided_by` edge (see §10). Also fixes the
round-2 LOW (typed `output_kind` in the P5 join) and a latent rerun bug that the fail-closed
work surfaced (stale resolves-edges creating phantom sheet rows). Revision 2 (§9) closed the
round-1 stage-order + dependency HIGHs; Revision 1 built the stage.

---

## 1. What P4.2b does — one paragraph

For each CURRENT assertion of a CURRENT `consistent_unique` hypothesis, P4.2b writes an
endpoint invert resolution under a DISTINCT field `invert_level_m_topology`
(`qualifier_kind='pipe_endpoint'`, `qualifier_ref=role`) with status
`convention_hydraulically_consistent` → axes **inferred_topology / constrained / review**.
Only ANCHOR endpoints (which carry the P4.2a-reconciled `anchor_invert_value`) get an invert;
SYNTHETIC intermediate endpoints (invert NULL) are DEFERRED to P4.3 derivation, never
asserted. Recovery fills ONLY an end whose OBSERVED (P4.2) resolution is `missing`: an observed
value is kept (`endpoint_observation_kept`) and an `observed_conflicting` end is withheld with a
warning (`endpoint_observed_conflict_topology_withheld`) — a contradiction is never softened by
an inferred value. Each written resolution records TWO typed edges: `resolves` FROM its endpoint
assertion, and `decided_by` on the current observed (missing) resolution it evaluated — so
EITHER a topology rerun OR a P4.2 rerun retires it through the shared closure. Assertions are
validated against a strict contract (anchor⇒node+invert, synthetic⇒null invert, end/role must
exist) before any write. Own immutable run (`stage='endpoint'`); a rerun supersedes prior P4.2b
output. It never mutates evidence.

---

## 2. Why the design is safe by construction

- **Distinct field name.** Written as `invert_level_m_topology`, never `invert_level_m`. P4.3's
  eligibility is `{observed_single, cross_view_agreeing}` and its fillable set is `{missing}`,
  so a recovered value is neither consumed as a derivation input nor treated as a gap to fill,
  and it can never collide with the observed resolution's uniqueness key.
- **Confidence ceiling.** The only status P4.2b can emit is `convention_hydraulically_consistent`,
  which `axes_for` maps to inferred_topology/constrained/review and `validate_axes` guards — a
  recovered invert can never be `cross_view_agreeing` or `display_state='confirmed'`.
- **Additive.** An observed invert is looked up first; if present, recovery is withheld with an
  audit trail. Recovery fills only what observation left unresolved.
- **Invalidation.** `field_resolution --resolves--> endpoint_assertion` edges mean the
  generalized `supersede_artifacts` closure retires P4.2b output whenever the assertion (and
  hence the hypothesis / the anchor invert upstream) is retired.
- **Enforced stage order.** P4.2b refuses to run unless a completed P4.2 (`stage='resolve'`)
  exists for the reconciliation run, AND per endpoint it withholds unless a concrete current
  observed resolution exists — so out-of-order invocation persists NOTHING, and no topology
  invert can exist without a `decided_by` edge to the observed state it was allowed by. Stage
  order is an invariant, not a documented convention.

---

## 3. Files under review

| File | SHA-1 |
|------|-------|
| `scripts/phase42b_endpoints.py` (fail-closed prereq + per-end absent guard; run-scoped prereq issue) | `5e24e4ba46fe6a707a6a2508838750c4b70af300` |
| `scripts/phase5_schedule.py` (Recovered sheet: typed exact edge to CURRENT fr; synthetic rows) | `f97272c606bae7cb7065f42662ae7865caa9655d` |
| `scripts/phase4_resolve.py` (P4.2 rerun cascades through `supersede_artifacts`) | `21d35787d72841f1d5ac085e7de334e30b8b731b` |
| `tests/test_p42b.py` (12 blocks, true pipeline + fail-closed) | `57a8e8b7f999a3b8aedd8c9dbcee3d422f5da4c9` |

Reuses unchanged: `phase4_reconcile.insert_field_resolution`, `add_dependency`,
`supersede_artifacts`, `supersede_prior_runs`, `ensure_schema`; consumes P4.1b's
`recovered_endpoint_assertions` + `topology_hypotheses`.

---

## 4. Invariants to attack

1. **No false green.** No `invert_level_m_topology` row is ever cross_view_agreeing / confirmed
   / cross_source.
2. **Additive.** An observed endpoint invert is never overwritten; recovery is withheld + audited.
3. **Synthetic deferral.** A synthetic intermediate endpoint gets NO asserted invert.
4. **Unique-only.** Only current `consistent_unique` hypotheses' current assertions are consumed;
   ambiguous / superseded produce nothing.
5. **Invalidation.** A topology rerun retires P4.2b resolutions through the `resolves` edge to a
   fixpoint; a P4.2b rerun supersedes its own prior output (one current per end/role).
6. **Evidence untouched.** No writes to the evidence DB.

---

## 5. Measured results (consultant2 pilot, opt-in)

Pipeline: ingest → reconcile → P4.2a → **P4.1b `--rulepack rp-pnmh-linear-0.1.0`** → **P4.2 observed endpoints** →
**P4.2b inferred endpoints** → P4.3 → P5.

- P4.2b: 16 assertions seen → **14 anchor endpoint inverts resolved** (all
  `convention_hydraulically_consistent` / review), **2 synthetic deferred**, 0 observed
  overwritten. **14 `resolves` provenance edges**.
- P5's **"Recovered (topology)"** sheet shows all **16** assertion rows (14 anchor inverts +
  2 synthetic `DEFERRED — synthetic node` with the recovered node id and a blank invert), e.g.
  `foul | PNF1.0 | upstream | MHF1.0 | 38.9 | strong` and
  `foul | PNF1.0 | downstream | foul:F1:syn1-a5c5 | (blank) | DEFERRED — synthetic node`.
- **Copeland unchanged**: opted-in with the same pack it still `rulepack=null` (ids off-grammar,
  coverage 0) → no assertions → no P4.2b rows → no Recovered sheet. Observed schedule identical.

Suites: `test_p42b` (12 blocks, true pipeline + fail-closed) PASS; full suite green — units,
p40, p41, p42, p42a, p41b (22), p42b, p43, p5, phase1 (24), phase2 (14).

---

## 6. Tests (`tests/test_p42b.py` — all through the true pipeline, from raw evidence)

1. Anchor endpoint → review resolution (status + axes + reconciled anchor value).
2. No false green (never cross_view/confirmed/cross_source).
3. Synthetic endpoint deferred AND shown in the Recovered sheet as `DEFERRED` with node id.
4. Additive — a raw observed end (`us_il_m`) → P4.2 `observed_single` → recovery withheld +
   `endpoint_observation_kept`.
5. Conflict — two disagreeing witnesses → P4.2 `observed_conflicting` → recovery withheld +
   `endpoint_observed_conflict_topology_withheld` (contradiction stays visible).
6. **`missing→observed`** — a P4.2 rerun after new evidence retires the topology value through
   its `decided_by` dependency (the round-1 HIGH #2 repro).
7. Topology rerun retires P4.2b resolutions via the `resolves` edge.
8. P4.2b rerun supersedes prior (one current per end/role).
9. Only current unique hypotheses consumed (flip to ambiguous → nothing resolved).
10. Malformed assertion (anchor with NULL invert) → withheld + structured issue.
11. **Out-of-order fails closed** — P4.2b before P4.2 writes zero resolutions + a
    `stage_prerequisite_missing` issue; and every persisted topology invert has a `decided_by` edge.
12. Recovered sheet stays one row per assertion across a P4.2b rerun (no phantom stale-edge rows).

---

## 7. Known scope boundary (flag, not defect)

- **Synthetic-node inverts are now DERIVED by P4.3** (follow-up, shipped): `_derive_topology_
  inverts` walks each current unique chain from the recovered anchor invert
  (`invert_level_m_topology`), subtracting each pipe's fall (length·grade_ratio), and writes
  the running value to the two ends meeting at each synthetic boundary as
  `invert_level_m_topology_derived` (status `topology_derived` → inferred_topology/constrained/
  review). Additive + review-only; it records the full input chain so retiring the anchor,
  any length/gradient, or the topology itself retires it; a broken input stops the chain
  (remaining nodes stay honestly blank). consultant2: the omitted MHF1.1 now shows 38.767 at
  both ends (= 38.9 − 7.95/60), matching the far anchor. Tests in `test_p42b.py` (blocks 13–15).
- **Endpoint IDENTITY** (which node an end connects to) is surfaced via the assertion +
  the Recovered sheet's node column; it is not yet a separate identity field resolution.
- Same single-fixture caveat as P4.1b: consultant2 is a motivating pilot, not validation.

---

## 9. Response to independent review round 1 (both HIGHs + all mediums/lows)

The rejection was correct — the two HIGHs were real integration defects rooted in a wrong
documented stage order. Every finding is fixed with a regression that runs the TRUE pipeline.

| # | Finding | Fix | Regression |
|---|---------|-----|-----------|
| **HIGH** | documented order ran P4.2b BEFORE the observed resolver, so its additive guard couldn't see observations not yet materialized | Corrected order everywhere: **P4.2a → P4.1b → P4.2 observed → P4.2b inferred → P4.3**. Recovery fills only an end whose observed status is `missing`. Every test starts from raw evidence and runs P4.2 first. | `test_additive_observed_kept_true_pipeline` (raw `us_il_m` → observed → withheld) |
| **HIGH** | P4.2b didn't depend on the observed state it evaluated, so a P4.2 rerun left a stale topology value current | Each written topology invert records a **`decided_by`** edge on the observed (missing) resolution; P4.2's rerun now cascades through **`supersede_artifacts`**, retiring the dependent topology value. | `test_p42_rerun_retires_topology_via_observed_state` (missing→observed retires it) |
| **MEDIUM** | an `observed_conflicting` end could be silently accompanied by a topology value | Safest policy: **withhold** on a conflicting observation + `endpoint_observed_conflict_topology_withheld` warning. Only `missing` is fillable. | `test_conflicting_observation_withholds_topology` |
| **MEDIUM** | synthetic identities absent from the Recovered sheet | The sheet is now built **from the assertions** of current unique hypotheses, left-joined to the invert through the exact edge; synthetic rows show `DEFERRED — synthetic node` + node id + blank invert. | `test_synthetic_deferred_and_shown`; consultant2 shows 14 anchor + 2 synthetic |
| **MEDIUM** | sheet joined by bare end-id, could duplicate/mis-attach | Joins `recovered_endpoint_assertions → field_resolution` through the `resolves` `artifact_dependencies` edge and requires the assertion's current `consistent_unique` hypothesis. | same |
| **MEDIUM** | unknown/malformed assertion kinds could be written | `_validate_assertion`: anchor⇒node+invert, synthetic⇒null invert, end/role must exist; anything else withheld with `malformed_endpoint_assertion`. | `test_malformed_assertion_withheld` |
| **LOW** | `endpoint_observation_kept` shown as an open issue | informational audit records are `state='info'` (and `severity='info'`, already excluded from the Run Summary actionable list); genuine warnings stay `state='open'`. | — |
| **LOW** | "uniform surface consumed by P5 and P4.3" overstated | Reworded to a uniform **persistence model** for future consumption; P4.3 behaviour is unchanged today (§7). | — |

## 10. Response to independent review round 2 (stage order must be ENFORCED)

Round 2 accepted the round-1 fixes in-order but flagged that the order was still only a
convention — an out-of-order CLI call treated an ABSENT observed row as `missing` and wrote
untracked inferred values. Correct. Now enforced two ways, plus the LOW and a latent rerun bug.

| # | Finding | Fix | Regression |
|---|---------|-----|-----------|
| **HIGH** | P4.2b fails OPEN when P4.2 hasn't run: absent observed row == `missing`, writes without `decided_by` | **Fail closed, two guards:** (1) a run-level prerequisite — P4.2b aborts (writes nothing, raises `stage_prerequisite_missing`) unless a completed `stage='resolve'` run exists for this reconciliation run; (2) per endpoint, an ABSENT observed row is `endpoint_observed_state_absent` (withheld), never `missing`. Only a concrete observed `missing` row is fillable, so a topology invert can never exist without its `decided_by` edge. | `test_out_of_order_fails_closed` (P4.2b before P4.2 → 0 resolutions + prereq issue; and every persisted invert has a `decided_by` edge) |
| **LOW** | P5 exact-edge join didn't constrain `output_kind` | Added `AND d.output_kind='field_resolution'`. | — |
| **(latent, surfaced here)** | edges aren't versioned → a prior P4.2b run's stale `resolves` edge produced a phantom blank-invert row in the Recovered sheet | The sheet join now requires the edge's target to be a CURRENT topology fr, so each assertion contributes exactly one row. | `test_p42b_rerun_supersedes_prior` (sheet stays one row per assertion after a rerun) |

**End-to-end:** consultant2 in-order still shows exactly 16 rows (14 anchor + 2 synthetic);
out-of-order writes nothing. Full suite green — p42b (12 blocks), p42, p42a, p41b (22), p43, p5,
units, p40, p41, phase1 (24), phase2 (14).

## 11. Response to independent review round 3 (ACCEPTED; LOW closed)

Round 3 **accepted** P4.2b for the pilot scope with no blocking findings — one LOW: the
`stage_prerequisite_missing` record was typed `canonical_kind='pipe_end'` with the run id as
`canonical_id`, so its number could collide with a real pipe-end id and mislead issue grouping.

| # | Finding | Fix | Regression |
|---|---------|-----|-----------|
| **LOW** | run-level prereq issue mis-scoped as a pipe-end | `_issue` takes an explicit `kind`; the stage-prerequisite record is now `canonical_kind='reconciliation_run'`, never a pipe-end id. | `test_out_of_order_fails_closed` asserts the prereq issue's `canonical_kind == 'reconciliation_run'` |

No behavioural change to the safety path; audit scoping only. Suite remains green.

## 8. How to run

```bash
python tests/test_p42b.py
# end-to-end — OBSERVED endpoints (P4.2) run BEFORE inferred endpoints (P4.2b):
python scripts/phase42a_scalars.py  out/ev.db --recon out/rec.db
python scripts/phase41b_topology.py out/ev.db --recon out/rec.db --rulepack rp-pnmh-linear-0.1.0
python scripts/phase4_resolve.py    out/ev.db --recon out/rec.db   # P4.2 observed endpoints
python scripts/phase42b_endpoints.py out/ev.db --recon out/rec.db  # P4.2b inferred endpoints
python scripts/phase43_derive.py    out/ev.db --recon out/rec.db
python scripts/phase5_schedule.py   out/ev.db --recon out/rec.db --out out/schedule.xlsx
```
