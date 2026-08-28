# Phase 4.2a Review Packet — Scalar / Anchor Resolution

**Scope:** the first build stage of the P4.1b topology work (`PHASE41B-PLAN.md` §0). P4.2a
turns every printed SCALAR into a reconciled `field_resolutions` row so later stages
(topology, derivation) consume already-reconciled anchors — never raw first-value data.
This packet covers `scripts/phase42a_scalars.py`, the rewiring of `scripts/phase43_derive.py`
to consume it, and `tests/test_p42a.py`.

Prior signed-off context: P4.2 (`PHASE4-2-REVIEW-PACKET.md`), P4.3 logic accepted
(`PHASE43-REVIEW-PACKET.md`).

---

## 1. What P4.2a does — one paragraph

For each canonical pit and pipe, and each printed scalar field (manhole cover/invert/depth/
dia; pipe length/gradient/dia), P4.2a gathers eligible observations (`parse_status ∈
DECIDE_NUMERIC={exact}`, value not null, AND from the field's AUTHORITATIVE schedule family),
groups them by FULL physical lineage (document|page|normalized bbox, missing-lineage falls
back per-evidence), retains ALL evidence, and reconciles: within-lineage OR cross-lineage
disagreement beyond the field tolerance → `observed_conflicting` (value NULL); otherwise
`observed_single`. Because each scalar is gated to ONE authoritative family, cross-family
agreement is not reachable — a consistent scalar is at most `observed_single` (the reported
value is the nearest-median PRINTED value, stable across re-ingestion, never a fabricated
mean). It is its own immutable resolver run (`stage='scalar'`); reruns supersede prior scalar
output via the shared closure. It never mutates evidence.

---

## 2. Why this stage exists (the architecture reason)

The P4.1b architecture review (round 2, HIGH 1) showed topology needs *reconciled* anchor
inverts, but the old ordering would have read raw first-value manhole inverts — reintroducing
the exact first-value / false-agreement bug class already fixed in P4.2. So the resolution
stage is split:

```
P4.1 graph → P4.2a scalars → (P4.1b topology, next) → P4.2 endpoints → P4.3 derive → P5
```

P4.3 no longer promotes its own length/slope (that inline mini-resolver is deleted); it reads
P4.2a's reconciled `length_m`/`slope_1x` resolutions and references their field-resolution ids
as derivation inputs. This is the shared-resolution direction the review asked for, and it
removes a duplicate code path.

---

**Revision 3** — closes the round-2 HIGH (manhole network identity + mh_type contamination)
and the audit/stability MEDIUMs. See §8 (round 1) and §9 (round 2) for the responses.

## 3. Files under review

| File | SHA-1 |
|------|-------|
| `scripts/phase42a_scalars.py` | `7ef5f3680c7a8e27bc124873cac6fd9412d2c290` |
| `scripts/phase43_derive.py` (consumes P4.2a; promotion removed) | `cf4259448f84b1ce87cfbec037d3331a1ceb72d3` |
| `scripts/phase5_schedule.py` (reconciled scalars; network-scoped manholes; conflict audit) | `2000f142088cc3b0522c01ac0ca3da7c8e47c069` |
| `tests/test_p42a.py` | `1c60dddcdb0bef0a10d287cafdb68abac0a45dc4` |
| `tests/test_p5.py` | `7450a3e4b47cf514c51bea67e2805fa7ccef45fa` |

Reuses (unchanged): `phase4_reconcile.py` shared helpers — `lineage_key`, `norm_bbox`,
`family_of`, `DECIDE_NUMERIC`, `supersede_closure`, `supersede_prior_runs`, `ensure_schema`.

---

## 4. Invariants to attack

1. **No confident-wrong scalar.** Any within/across-lineage disagreement beyond the field
   tolerance → `observed_conflicting`, value NULL. Both values preserved as candidates.
2. **Authoritative family only.** A scalar is trusted only from its schedule family
   (`FIELD_FAMILY`): a `plan_view`/other-label length is ignored, so it can never later drive
   derivation.
3. **Physical-lineage dedup, all evidence kept.** Grouped by `(doc|page|norm bbox)`; missing
   lineage falls back per-evidence (never merged); every evidence id linked.
4. **Network-scoped.** Scalars matched to canonical entities by `(network, ref)`; a repeated
   link id across foul/surface stays independent.
5. **Immutable rerun.** Own `stage='scalar'` run; a rerun supersedes prior scalar output +
   retires the prior scalar run (even issue-only) via shared machinery. Evidence untouched.
6. **P4.3 consumes, does not re-derive scalars.** A conflicting/missing scalar is simply
   absent from P4.3's eligible inputs, so derivation refuses it — no separate scalar path.

---

## 5. Measured results

Copeland: 67 scalar resolutions (cl_m 9, depth 12, dia 11, il 3, length 11, slope 11) — all
`observed_single`, 0 conflicts. Consultant2: 84 (cl_m 20, dia 24, il 16, length 24) — 0
conflicts; slopes absent because consultant2's are `normalized` (extracted from "60 - Class Z")
not `exact`, correctly excluded under the strict eligibility (an explicit P4.1b decision point,
noted below).

End-to-end unchanged: **Copeland still 21 HIGH / 1 MEDIUM / 0 conflict**; consultant2 still
degrades safely (inverts now resolved as anchors, awaiting topology).

Suites: `test_p42a` (9 blocks) PASS; full suite green — units, p40, p41, p42, p42a, p43, p5,
phase1 (24), phase2 (14).

---

## 6. Known scope boundary (flag, not defect)

- **Eligibility is exact-only.** Consultant2 gradients parse as `normalized` and are therefore
  not resolved by P4.2a today. Whether topology may consume `normalized` gradients (with a
  clearly lower confidence) is a P4.1b eligibility decision, deliberately deferred to that
  phase's review rather than loosened here.
- P4.2a resolves scalars for entities the P4.1 graph canonicalized; a scalar for an
  un-canonicalized ref is skipped safely.
- Cross-view agreement for scalars is supported by the same family-count logic but is rare
  (most scalars are single-source); no fixture currently exercises a 2-family scalar.

---

## 8. Response to independent review round 1

The core resolver was accepted; the HIGH was that P5 still read raw scalars, so a conflict
P4.2a withheld got printed anyway. Real safety hole at the deliverable — fixed, plus the
MEDIUM/LOW items.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **HIGH** | P5 `_printed_pipe_attrs`/`_pits` read raw `observations` with first-value `setdefault`; a conflicting scalar still printed | P5 now reads every P4.2a-owned scalar from `current_field_resolutions` (network-scoped, via `_scalar_res`/`_pit_rows`). Display contract: eligible → value; `observed_conflicting` → **withheld (blank), red cell, note**; missing → blank. Non-numeric text (material, mh_type, nodes) stays clearly separate. | `test_conflicting_scalar_withheld_in_workbook` (reviewer's 10/20 repro → blank + note, not `10`) |
| **MEDIUM** | `cross_view_agreeing` unreachable under one-family filter | Removed the branch — a `FIELD_FAMILY`-gated scalar is at most `observed_single`; documented. | `_resolve_one` (no family-count branch) |
| **MEDIUM** | `witness_group` was constant `scalar:<field>`, discarding lineage | Candidates now persist the JSON physical-lineage key. | `test_representative_no_min_bias_and_lineage_persisted` |
| **MEDIUM** | `min(reps)` gave a systematic downward bias | Representative is now the value from the **deterministically-first lineage** (by lineage key), no value bias; documented. | same test (10.00 vs 10.03 within tol → 10.00 by lineage, not min) |
| **MEDIUM** | Normalized consultant gradients block topology | Disclosed as a P4.1b eligibility decision; NOT loosened here. The topology path is not claimed operational. | §6 |
| **LOW** | P4.3 docstring still said scalars are "PROMOTED" | Updated — P4.2a owns scalar resolution; P4.3 consumes current eligible scalar resolutions. | — |

**End-to-end proof:** consultant2's workbook now shows P4.2a-reconciled cover/invert/length
(e.g. MHF1.0 cover 39.55, invert 38.9; PNF1.0 length 7.95) and an honest **blank** gradient
(normalized, excluded) — no raw first-value masquerade. Copeland unchanged (21 HIGH / 1 MEDIUM).

## 9. Response to independent review round 2

Round 2 accepted the resolver + P4.3 integration; the remaining items were contained P5 /
provenance fixes. All addressed.

| # | Finding | Fix | Test |
|---|---------|-----|------|
| **HIGH** | Manhole Schedule omitted Network and keyed `mh_type` by bare ref → repeated ids across foul/surface indistinguishable + cross-network type bleed | Manhole Schedule gains a **Network** column (first); `mh_type` keyed by `(network, ref)` with a deterministic + conflict-aware policy (`(type ambiguous)` when >1). Connections sheet is network-scoped too. | `test_manhole_network_scoped_no_contamination` (foul MH1 / surface MH1 keep own cover + type) |
| **MEDIUM** | Scalar conflicts absent from Run Summary; manhole conflict was an unexplained blank red cell | Manhole Schedule gains a **Notes** column (names the withheld fields); Run Summary gains a **"Withheld scalar conflicts"** section counting every current `observed_conflicting` scalar by kind+field. | `test_manhole_conflict_withheld_and_summarized` |
| **MEDIUM** | Within-lineage representative still `min` (downward bias) | `_representative` (nearest-median printed value) applied WITHIN and across lineages — central, not min-biased. | `test_representative_stable_unbiased_lineage_persisted` |
| **MEDIUM** | Missing-lineage representative unstable across re-ingestion (row-id dependent) | `_representative` is order- and row-id-independent (median-based); verified stable under reversed insertion for both distinct-cell and same-cell cases. | same test |
| **MEDIUM** | Legend misdescribed starred fields as "read straight from the drawing, NOT cross-reconciled" | Legend rewritten: starred fields are reconciled within their authoritative schedule, agreeing duplicates merged, conflicts withheld, still single-source. | Legend text |
| **LOW** | Packet §1 still claimed scalar `cross_view_agreeing` | §1 corrected — a scalar is at most `observed_single`. | — |

**End-to-end:** consultant2 manholes now carry a Network column and reconciled cover/invert;
Copeland unchanged (21 HIGH / 1 MEDIUM). Full suite green — p42a (12 blocks), p5 (8 blocks),
units/p40/p41/p42/p43, phase1 (24), phase2 (14).

## 7. How to run

```bash
python tests/test_p42a.py
# end-to-end:
python scripts/phase1_ingest.py <drawing.pdf> out/ev.db
python scripts/phase4_reconcile.py out/ev.db --recon out/rec.db
python scripts/phase42a_scalars.py out/ev.db --recon out/rec.db
python scripts/phase4_resolve.py   out/ev.db --recon out/rec.db
python scripts/phase43_derive.py   out/ev.db --recon out/rec.db
python scripts/phase5_schedule.py  out/ev.db --recon out/rec.db --out out/schedule.xlsx
```
