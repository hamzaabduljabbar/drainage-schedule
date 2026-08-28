# US End-to-End Validation (US-4 display + US-5 identity)

**Drawing:** `test-drawings/us-idot-plans.pdf` — Illinois DOT plan set, "PROPOSED STORM STRUCTURE
SCHEDULE" (pp. 4–5, 95, 101). First real US drainage schedule validated end-to-end.
**Date:** 2026-08-24. **Result:** end-to-end pipeline runs; **zero-false-green gate PASSED**.

---

## What this covers

The US extraction (US-3) was signed off through 4 review rounds. This document records the two
stages that turn that extraction into a US-formatted deliverable:

- **US-4 — locale display (P5).** The workbook now renders in the profile's units/labels.
- **US-5 — profile-aware reconciliation identity.** The identity layer now forms canonical pits
  from US structure ids, so the Manhole Schedule populates.

---

## US-5 — the fix

`phase4_reconcile.normalize_node` matched a hardcoded UK id grammar
(`^(S\d|F\d|MH…|Outfall|Headwall|Endwall)$`), so US bare-numeric (`17`, `1`) and `EX` ids were
rejected → **0 canonical pits → empty schedule**. The fix keeps UK byte-identical:

- **Universal terminals stay universal.** `Outfall`/`Headwall`/`Endwall` are matched for every
  profile (locale-independent civil terms), so a UK pipe to an outfall is unaffected.
- **Structure ids come from the active profile.** `normalize_node` now accepts
  `TERMINAL_RE OR HP.ACTIVE.node_id_re`. `build_graph` selects the profile recorded at ingest
  (`_ev_profile_name`, from the evidence `run_meta` config) before any node is normalized.
- **UK is identity.** The UK profile's `node_id_re` matches exactly the same non-terminal set as
  the old `ID_RE` (`S\d`/`F\d`/`MH[FS]?…`), so every UK reconciliation is unchanged.

## US-4 — the display

`phase5_schedule` builds a `_Display` from the active profile and converts canonical internals
(metres / mm / slope_1x) back to the profile's print units ONCE, at the loader/print boundary:
US → **feet / inches / percent**, labels **Structure / Rim elevation / Invert elevation**,
networks **storm / sanitary**. UK factors are identity, so UK workbooks are unchanged.

---

## Measured result (full pipeline, `--profile us`, pages 4,5,95,101, scope accepted)

```
ingest → accept_evidence → reconcile → P4.2a → P4.2 → P4.3 → P5
```
- **85 canonical pits** formed (was 0). **85 Manhole Schedule rows** with rim elevations in feet.
- **166 directional inverts** on the Connections sheet, in feet, network `storm`.
- Headers/labels US-localised: `Structure`, `Rim elevation (ft)`, `Invert elevation (ft)`,
  `Dia (in)`, `Gradient (%)`.
- Pipe Schedule is empty **by design** — an IDOT structure schedule has no pipe-run schedule;
  the inverts are per-structure/direction (Connections), not pipe-to-pipe.

### Zero-false-green check (the release gate)
- **82 / 82 printed rim values equal their exact source token** (feet), **0 mismatches**.
- Structures with no printed rim are **blank**, never guessed.
- **Identity kept honest:** `EX6`=707.35 and `EX29`=746.85 stay distinct from new `29`=747.80;
  85 distinct structure ids, no false merges.
- The Manhole invert column is blank because inverts are directional (shown per-direction on the
  Connections sheet), not a single pit-scalar — an honest gap, not a wrong value.

---

## Regression (UK unchanged)

`normalize_node` is reconciliation-core, so the full identity-sensitive suite was re-run:
`test_accuracy` (Copeland canary), `test_p40`, `test_p41`, `test_p41b`, `test_p42`, `test_p42a`,
`test_p42b`, `test_p43`, `test_p5` — **all green**. Plus `test_evidence_gate` (32) and
`test_us_display` (24). UK ingest/reconcile/workbook byte-identical.

Files: `scripts/phase4_reconcile.py` (`fbd0d20dcd208503866e381caa001a15d3403660`),
`scripts/phase5_schedule.py` (`1e2261bafac85e218c46e6fd8486ca80a69036c3`),
`tests/test_us_display.py` (`12abf3eadd26d396ada573aee09eeff60790ddaa`).

---

## Honest boundaries

- **One drawing.** US is validated end-to-end on ONE real IDOT set. A second US drawing
  (different consultant / negative cases) is still wanted before declaring US broadly validated,
  exactly as the UK side used three.
- **Structure schedule only.** This IDOT sheet has no pipe-run schedule, so the pipe-invert
  cross-view reconciliation (the UK two-witness path) isn't exercised on US data yet. A US drawing
  that carries both a structure schedule AND a pipe/line schedule would exercise it.
- **Directional roles.** Connection `role` is the column heading (N/W/S/E); an in-cell `NE`/`SW`
  annotation that differs from the column is not yet reconciled against it (values are exact
  regardless). Deferred.
