# Phase 4.3 — Derivation Engine (scope & plan)

Runs AFTER P4.2. Fills *missing* pipe values by calculation (using the already-built,
already-tested `units.py`) so the schedule has fewer blanks — WITHOUT ever dressing a
calculated value up as an independently-confirmed one.

This plan is written before any P4.3 code, same as every prior phase. It is bounded on
purpose: P4.3 is the fall→grade→fill chain and depth checks, nothing more.

---

## 1. What P4.3 computes (via `units.py`; each formula needs its complete input set — 3 for grade/length/invert, 2 for fall)

Per canonical pipe, from CURRENT P4.2 invert resolutions + the printed length/slope:

1. **grade_ratio** (and its `slope_1x` form) — `derive_grade_ratio(il_us, il_ds, length)`.
   Requires both end inverts usable + a length. New derived field.
2. **fall_m** = `il_us − il_ds` — recorded explicitly (the quantity the grade rests on).
3. **A missing invert** — `derive_us_invert` / `derive_ds_invert` — when exactly ONE end
   has a usable invert and we have length + slope. This is the headline "fill the blank":
   a pipe that was `observed_single`/`missing` on one end can be completed by geometry.
4. **depth to invert** at an end — `derive_depth(cover, invert, "invert")` — when a printed
   cover level is available. Secondary; used mainly as a cross-check.

A printed **slope** that disagrees with the derived grade beyond tolerance raises a
`grade_mismatch` issue (both values retained; neither silently overwrites the other).

---

## 2. The 8 reviewer conditions and how P4.3 meets each

| # | Condition | How |
|---|-----------|-----|
| 1 | Read inputs only from `current_field_resolutions` (or a mandatory API) | P4.3 reads the `current_field_resolutions` view only, never base tables |
| 2 | Never consume `observed_conflicting`/null as inputs | Input filter: status ∈ {`cross_view_agreeing`,`observed_single`} AND value NOT NULL |
| 3 | Record the exact field-resolution IDs used by every derivation | Printed inputs (length, slope, cover) are first PROMOTED to `observed_single` field_resolutions; then every `derivation_inputs` row references a real field_resolution id |
| 4 | Preserve raw and rounded results separately with formula/version metadata | `derivations.raw_result` (unrounded) + the rounded value on the `field_resolutions` row; `formula_id` + `formula_version` = `units.FORMULA_VERSION` |
| 5 | Immutable stage run with current/superseded state | P4.3 creates its own `resolver_runs` row (version `phase4.3-*`); its resolutions/derivations carry `is_current`; a rerun supersedes prior P4.3 output |
| 6 | Propagate invalidation transitively when an input is superseded | Already built: P4.2 `_supersede_prior_output` walks the derivation graph. P4.3 uses the SAME closure so a re-derive also supersedes stale derived outputs |
| 7 | Don't turn `observed_single`/derived into green/HIGH just because arithmetic worked | Derived resolutions get status `derived_ok` (NEVER `cross_view_agreeing`). A derivation is at best as strong as its weakest input; a value derived from any single-source input is capped at MEDIUM-equivalent and shown as its own **DERIVED** class (distinct colour) in P5 |
| 8 | Keep the full P4.2 adversarial suite as a prerequisite | Combined test run executes units + p40 + p41 + p42 + p43 + p5; P4.3 never lands if any P4.2 regression breaks |

---

## 3. Confidence semantics (the safety line)

- `derived_ok` is a THIRD class, not a promotion. Ordering: `cross_view_agreeing` (HIGH) >
  `observed_single` (MEDIUM) > `derived_ok` (DERIVED, shown blue) > `observed_conflicting`
  (withheld).
- A derived invert NEVER overwrites a P4.2 `cross_view_agreeing` invert. P4.3 only fills
  ends that P4.2 left `observed_single`/`missing` — it is additive, never corrective.
- If a printed slope and the derived grade disagree, BOTH are surfaced; the derived value
  is still emitted but the `grade_mismatch` issue flags the pipe for review.

---

## 4. Sub-steps (built and reviewed in order, not skipped)

- **P4.3a — promote inputs**: resolve the printed scalars P4.3 consumes (`length_m`,
  `slope_1x`) into `observed_single` field_resolutions, via the existing immutable-run
  machinery. Gives every derivation input a first-class id + confidence stamp.
- **P4.3b — derive**: the four derivations above, each written as a `derivations` row +
  `derivation_inputs` (exact ids) + a `derived_ok` `field_resolutions` row.
- **P4.3c — surface in P5**: the Excel gains a DERIVED colour class and a "derived from
  us/ds invert + length" note, plus a derived-gradient column; printed vs derived slope
  shown side by side when they differ.

---

## 5. Out of scope for P4.3 (deferred, do not build here)

- Full cross-view reconciliation of length/cover/diameter (P4.3 promotes them as
  single-source only; a fuller two-witness reconciliation of those fields is a later
  P4.2-family pass).
- The constraint/issue engine beyond `grade_mismatch` (P4.4).
- Second-corpus accuracy validation (Phase-4 release gate, not a P4.3 unit).

---

## 6. Tests P4.3 must ship with

1. Copeland: derives a gradient for pipes with two resolved inverts; matches printed
   `slope_1x` within tolerance where both exist.
2. **Fill**: a pipe with one `observed_single` end + length + slope → the missing invert
   is derived, marked `derived_ok`, never `cross_view_agreeing`.
3. **Refusal**: an `observed_conflicting` invert is NEVER used as a derivation input.
4. **No promotion**: a derived value cannot acquire HIGH confidence.
5. **Provenance**: every derivation references real field_resolution input ids.
6. **Rerun**: re-deriving supersedes prior P4.3 output (no duplicate current rows); a P4.2
   rerun transitively supersedes P4.3 derived values.
7. **grade_mismatch**: a printed slope inconsistent with the geometry raises the issue and
   still shows both numbers.
8. Full P4.2 adversarial suite still green.
