# US-4 / US-5 Review Packet — Locale Display + Profile-Aware Reconciliation Identity

**Scope:** the two stages that turn the (already signed-off) US extraction into a US-formatted
deliverable that populates end-to-end.

- **US-4 — locale display (P5).** Convert canonical internals (metres / mm / slope_1x) back to the
  active profile's print units + labels. UK unchanged; US → feet / inches / percent, US labels.
- **US-5 — profile-aware reconciliation identity.** Make `phase4_reconcile.normalize_node` accept
  the ACTIVE profile's structure-id grammar (plus universal terminals), so US bare-numeric / `EX`
  ids form canonical pits and the Manhole Schedule populates. UK reconciliation is unchanged (cell-and-style identical output).

Prior context: US-1 (profile+units), US-3 (extraction; accepted through 4 review rounds — see
`PHASE-US3-REVIEW-PACKET.md` §10–§13, incl. the fail-closed evidence gate). This packet does NOT
touch ingest/extraction or the gate.

**The one guarantee under review is unchanged: never a confident-wrong value, never a false
identity merge, and UK output cell-and-style unchanged (behaviourally identical; not a byte-for-byte XLSX claim).**

---

## 1. What changed — one paragraph

The US pipeline produced an EMPTY schedule because reconciliation's identity layer
(`normalize_node`) matched a hardcoded UK id grammar (`^(S\d|F\d|MH…|Outfall|Headwall|Endwall)$`),
rejecting US bare-numeric (`17`, `1`) and `EX` ids → 0 canonical pits. **US-5** fixes this by
keeping the universal civil terminals (`Outfall`/`Headwall`/`Endwall`) locale-independent and
otherwise deferring the structure-id grammar to the ACTIVE profile's `node_id_re`; `build_graph`
selects the profile recorded at ingest (from the evidence `run_meta` config) before any node is
normalized. **US-4** makes P5 build a `_Display` from the active profile and convert every
canonical value to that profile's units ONCE, at the loader/print boundary, and localise headers /
labels / network names. UK's `length_factor`/`dia_factor` are `1.0` and its `node_id_re` matches
the same non-terminal set as the old `ID_RE`, so **every UK ingest / reconciliation / workbook is
unchanged** (canary + full suite green).

---

## 2. Why the design is safe by construction (UK cannot regress)

- **Terminals stay universal.** `Outfall`/`Headwall`/`Endwall` are matched for EVERY profile, so a
  UK pipe to an outfall keeps its terminal node exactly as before.
- **UK id grammar is identical.** The UK profile's `node_id_re`
  (`^(S\d{1,3}|F\d{1,3}|MH[FS]?\d+(?:\.\d+)?|MH\d+)$`) matches the same set as the old `ID_RE`
  minus terminals (the extra `MH\d+` is subsumed by `MH[FS]?\d+`). So `TERMINAL_RE OR
  UK.node_id_re` == the old `ID_RE`. UK normalization output is unchanged.
- **Profile is explicit, never guessed.** `build_graph` reads the profile from the evidence DB's
  `run_meta` config (recorded at ingest); absent → `'uk'`. Synthetic reconciliation-test DBs (no
  config row) therefore stay UK.
- **Display converts, never re-decides.** P5 only changes presentation: canonical → display units
  at the load/print boundary. Withheld/conflict/blank logic is untouched; a `None` stays `None`.
- **UK display is identity.** `length_factor==1.0`/`dia_factor==1.0` → values returned unchanged;
  UK slope stays `1:X`. No re-rounding of UK values.
- **Evidence DB still read-only after ingest; the gate still runs first** (unchanged).

---

## 3. Files under review

| File | SHA-1 | What changed |
|------|-------|--------------|
| `scripts/phase4_reconcile.py` | `fbd0d20dcd208503866e381caa001a15d3403660` | `normalize_node` = `TERMINAL_RE OR HP.ACTIVE.node_id_re`; `_ev_profile_name`; `build_graph` sets profile from evidence; removed hardcoded `ID_RE` |
| `scripts/phase5_schedule.py` | `1e2261bafac85e218c46e6fd8486ca80a69036c3` | `_Display` + `DISP` + `_disp_scalar` + `_active_profile_name`; loaders convert canonical→display; profile-aware headers/labels/gradient/network; `phase5-0.3.0` |
| `tests/test_us_display.py` (NEW) | `12abf3eadd26d396ada573aee09eeff60790ddaa` | 24 checks: UK identity, US conversions, field dispatch, profile reader |
| `US-VALIDATION.md` (NEW) | — | end-to-end validation writeup + zero-false-green result |

Reuses unchanged: the whole P4.2/P4.2a/P4.1b/P4.3 core, the evidence gate, `header_profiles`
profiles (US `node_id_re` was authored + validated in US-3).

---

## 4. Invariants to attack

1. **UK cell-and-style unchanged.** UK ingest, Copeland canary (21 HIGH / 1 MEDIUM / 0 CONFLICT), and every
   reconciliation/P5 test are unchanged after the `normalize_node` + P5 changes.
2. **No false identity merge.** Distinct US structures never collapse: `EX6`≠`6`, `EX29`≠`29`.
3. **Zero-false-green.** Every printed rim equals an exact source token (in display units);
   absent values are blank, never guessed.
4. **Display is lossless + correct.** Canonical metres/mm round-trip to the source feet/inches;
   UK values unchanged.
5. **Profile is explicit.** Reconciliation of US evidence uses the US grammar ONLY because the
   evidence recorded `profile=us`; evidence with no profile defaults to UK.
6. **Terminals preserved.** Outfall/Headwall/Endwall still resolve for both locales.

---

## 5. Measured results (us-idot-plans.pdf, `--profile us`, pages 4,5,95,101, scope accepted)

Full pipeline: ingest → `accept_evidence` → reconcile → P4.2a → P4.2 → P4.3 → P5.

- **85 canonical pits** formed (was **0** before US-5). **85 Manhole Schedule rows**, rim
  elevations in feet (e.g. structure `1` = 750.95 ft; `17` = 747.25 ft).
- **166 directional inverts** on the Connections sheet, in feet, network `storm`.
- Headers localised: `Structure`, `Rim elevation (ft)`, `Invert elevation (ft)`, `Dia (in)`,
  `Gradient (%)`; networks `storm`/`sanitary`.
- **Zero-false-green:** 82/82 printed rims equal their exact source token, **0 mismatches**;
  `EX6`=707.35 and `EX29`=746.85 distinct from new `29`=747.80; blank where no rim is printed.
- Pipe Schedule empty **by design** (structure schedule, no pipe-run schedule).
- **UK verified unchanged:** Copeland reconcile + workbook identical; `test_accuracy` PASS.

Suites (all green): `test_us_display` (24, NEW), `test_accuracy` (canary), `test_p40`, `test_p41`,
`test_p41b`, `test_p42`, `test_p42a`, `test_p42b`, `test_p43`, `test_p5`, `test_evidence_gate`
(32), `test_profiles`, `test_units`, `test_phase1`, `test_phase2`, `test_us_extract`.

---

## 6. Tests

`tests/test_us_display.py` (unit, deterministic):
1. UK `_Display` is identity (level/dia/slope/labels/network unchanged).
2. US conversions: 227.762 m→747.25 ft, 304.8 mm→12 in, slope_1x 200→0.5 %, grade 0.005→0.5 %.
3. US labels/units: ft/in, Rim/Invert elevation, Structure, "Gradient (%)", storm/sanitary.
4. `_disp_scalar` routes by field class; `None` passes through; UK identity after restore.
5. `_active_profile_name` reads `us` from `run_meta` config; defaults to `uk` when absent.

US-5 identity is exercised by the end-to-end run in §5 (85 pits, zero-false-green) and guarded
against UK regression by the full reconciliation suite (p40–p43, p5, accuracy).

---

## 7. Known scope boundaries (flags, not defects)

- **One drawing.** US is validated end-to-end on ONE real IDOT set. A second US drawing (different
  consultant / negative cases) is still wanted before declaring US broadly validated.
- **No US pipe-run schedule yet.** This IDOT sheet is structures-only, so the two-witness
  pipe-invert cross-view path (the UK core) is NOT exercised on US data. A US drawing with both a
  structure AND a pipe/line schedule would exercise it.
- **Directional role vs in-cell annotation.** Connection `role` is the column heading (N/W/S/E);
  an in-cell `NE`/`SW` token that differs is not reconciled against the column (values exact
  regardless). Deferred.
- **Manhole invert column blank for US.** Inverts are per-direction (Connections sheet), not a
  single pit-scalar — an honest blank, not a withheld value.

---

## 9. Response to independent review round 1 (2 HIGH + 2 MEDIUM + LOW)

Round 1 verdict: **CHANGES REQUIRED** — conversion math + identity mechanism accepted; two HIGH
integration defects (types dropped; mismatched artifacts accepted) plus two MEDIUM and one LOW.
All addressed.

| File | SHA-1 |
|------|-------|
| `scripts/evidence_gate.py` | `cea0a72796a7357d3c37a9ffa84c9bf749814350` |
| `scripts/phase4_reconcile.py` | `dd381f643889448017b03f96898a1abedfa771b9` |
| `scripts/phase5_schedule.py` | `5e7d32f98c25428a3bdf67f52659c5982e6a4198` |
| `tests/test_us_reconcile.py` (NEW) | `dfce20d3cf6cb6c98192c4594cf4288dbdaf6c3a` |
| `tests/test_p5.py` (fixture linkage) | `2564d015fc643b63e5e34cfcf18a1e882edb3eba` |

**HIGH 1 — US structure types dropped.** `_pit_rows` read only the UK field `mh_type`; US extraction
stores the structure type as `node_type`. Fixed by reading **both** fields into one type set keyed
by `(network, id)` — UK `mh_type` unchanged, US `node_type` now populated, and multiple distinct
values across either field stay conflict-aware (`… (type ambiguous)`). *Result:* the US workbook's
Type column now populates 85/85 with exact source text (`17` → `CB TA 4 DIA T23F&G SPL`,
`EX6` → `EX MH`, …). *Test:* `test_us_reconcile.test_us_types_in_workbook`.

**HIGH 2 — P5 accepted evidence + reconciliation from different projects.** Added
`evidence_gate.require_matching_reconciliation(ev, rec)`, called in `build_schedule` **before any
output**. It compares the evidence DB's ingest identity (config hash + ingest-run id + content
sha1) against the reconciliation run's recorded source linkage
(`reconciliation_runs.ingest_config_hash / evidence_ingest_run / evidence_sha1`), and raises
`ArtifactMismatch` on any difference — content sha1 (not path) catches copied/replaced/re-ingested
files. *Verified:* US evidence + UK reconciliation → refused, **no workbook written**; matching
pair → proceeds; an evidence edit after reconciliation → refused. The reconcile + P5 CLIs now emit
a clean `REFUSED:` message, not a traceback. *Tests:*
`test_us_reconcile.test_p5_refuses_mismatched_artifacts` (config-hash mismatch, sha mismatch,
no-file-on-refusal).

**MEDIUM 1 — no automated US reconciliation-identity regression.** Added `tests/test_us_reconcile.py`
(compact synthetic US evidence, fast): bare-numeric `17` and `EX6` reconcile; `EX6`≠`6`; a
universal terminal (`Outfall`) resolves under BOTH profiles; the SAME ids do **NOT** reconcile
under the UK profile; profile is read from evidence. This guards the central US-5 fix against
regressing back to zero US pits while unit tests still pass.

**MEDIUM 2 — missing/malformed profile metadata silently defaulted to UK.** Centralised the reader
as `evidence_gate.read_profile_name(conn)` (used by BOTH reconcile and P5) with fail-closed rules:
LEGACY evidence (no `run_meta` config row, or a config predating the profile block) → `uk`; MODERN
evidence whose config carries a `profile` block that is **malformed or names an unknown profile**
→ raises `EvidenceProfileError`. *Tests:* unknown name, nameless profile block, and malformed JSON
all raise; legacy shapes still resolve to `uk`.

**LOW — "byte-identical" overclaim.** Corrected: UK output is **cell-and-style unchanged** (verified
by the behavioural P5 test + the Copeland accuracy canary), not a byte-for-byte XLSX comparison
(zip archives can differ in metadata). Wording updated here and in §2/§4/§7.

**Suites after fixes:** all green — `test_us_reconcile` (21, NEW), `test_us_display` (24),
`test_evidence_gate` (32), `test_p5`, `test_accuracy` (canary), and the full pipeline (p40–p43),
`test_profiles`/`test_units`/`test_phase1`/`test_phase2`/`test_us_extract`.

---

## 10. Response to independent review round 2 (MEDIUM closed; LOW accepted-by-design)

Round 2 verdict: **CONDITIONALLY ACCEPTED for the pilot; both HIGH closed.** One MEDIUM
(modern-missing-profile still defaulted to UK) + one LOW (file-SHA brittleness). The MEDIUM is
fixed; the LOW is accepted as intentionally conservative.

| File | SHA-1 |
|------|-------|
| `scripts/evidence_gate.py` | `caca46e41eaf298c06553f628055cea7fb97b522` |
| `tests/test_us_reconcile.py` | `0e14126eb9fafd9e9e1382eaa652e3f97a922fb5` |

**MEDIUM — modern evidence missing the profile block now FAILS CLOSED.** `read_profile_name`
previously treated *any* config lacking a `profile` key as legacy → UK. Now legacy fallback is tied
to an explicit **version signal**: the profile block shipped with the phase 0.3.0 config payload
(`PROFILE_ERA = (0,3,0)`), so a config that identifies itself as that era or later
(`phase1`/`phase2` semver ≥ 0.3.0) but carries **no** profile block raises `EvidenceProfileError`
— it is corrupt modern evidence, not legacy. Recognised legacy (no config row, no phase version, or
phase < 0.3.0) still resolves to `uk`. *Tests (`test_us_reconcile`):* modern `phase1-0.3.0` payload
with no profile → RAISE; recognised legacy `phase1-0.2.0` → `uk`; version-less `{}` → `uk`; plus
the existing unknown-name / nameless-block / malformed-JSON raises. Real US ingest still reads
`us`; UK still `uk`.

Maps to the round-2 acceptance criteria: (1) modern missing-profile refuses — ✔; (2) legacy
fallback tied to a recognised version — ✔; (3) malformed/unknown-profile tests green — ✔;
(4) real IDOT workbook still 85/85 types + 166 connections — ✔ (unchanged); (5) UK +
artifact-mismatch regressions green — ✔.

**LOW — file-level SHA matching (accepted, no change).** The reviewer noted the full-file SQLite
SHA is conservative-not-unsafe and explicitly advised NOT to weaken it until a logical
evidence-fingerprint is specified and tested. We keep the file-SHA check as-is: it correctly
catches project swaps, re-ingests, and mutations, and a benign-maintenance false-invalidation is
resolved simply by re-running reconciliation. A deterministic logical fingerprint over the
immutable ingest/evidence tables is recorded as future work, not a blocker.

**Suites after fixes:** all green — `test_us_reconcile` (23), `test_evidence_gate` (46),
`test_us_display` (30), `test_p5`, plus the full pipeline + canary from round 1 (unchanged).

---

## 11. Response to independent review round 3 (MEDIUM closed — fail-closed now complete)

Round 3 verdict: **CONDITIONALLY ACCEPTED**; both HIGH still closed, the `phase1-0.3.0`
missing-profile case fixed. Remaining MEDIUM: a **present** config row with no recognisable phase
version and no profile (e.g. `{}`) still fell back to UK, so fallback was not strictly limited to
*positively recognised* legacy. Now closed.

| File | SHA-1 |
|------|-------|
| `scripts/evidence_gate.py` | `f51311e96afc90668de2b86363ff00ba5e02841f` |
| `tests/test_us_reconcile.py` | `201f7d0f2ed33f8eac0f34a8113822dd6604f3a3` |
| `tests/test_us_display.py` | `c5c754775b673787af0f51fcaa28f86a8759edda` |

**MEDIUM — UK fallback is now limited to positively-recognised legacy.** `read_profile_name`
implements the reviewer's decision table exactly:

| Metadata state | Behaviour |
|---|---|
| No `run_meta` config row (pre-config schema) | `uk` (recognised legacy) |
| Config with recognised phase version `< 0.3.0`, no profile | `uk` (recognised legacy) |
| Config with phase version `>= 0.3.0`, missing profile | **refuse** |
| Config row present, version absent/unparseable, no profile | **refuse** |
| Profile block malformed or unknown name | **refuse** |
| Valid profile block | that profile |

The only change from round 2: a present config with no parseable phase version (`ver is None`) now
raises `EvidenceProfileError` instead of returning `uk`. Verified safe: every real ingest writes a
full `phase1`/`phase2`+profile config, and synthetic pipeline-test DBs carry **no** config row (so
they stay `uk` via the recognised-legacy path) — no real or test pipeline produces a versionless
config row. *Tests (`test_us_reconcile`, `test_us_display`):* `{}` → RAISE; absent phase keys →
RAISE; unparseable phase string → RAISE; recognised `phase1-0.2.0` → `uk`; no config row → `uk`;
`phase1-0.3.0`-no-profile → RAISE; unknown/nameless/malformed profile → RAISE.

**LOW — whole-file SHA (unchanged, accepted).** Reaffirmed as conservative-not-unsafe; a logical
evidence fingerprint remains recorded future work, not a blocker.

**Acceptance-criteria mapping:** (1) versionless/unrecognised config fails closed — ✔; (2) UK
fallback tied to recognised legacy version / no-config-row — ✔; (3) tests for `{}`, absent phase
keys, malformed phase strings, pre-0.3.0, and modern versions — ✔; (4) UK canary + full P5 suite
re-run locally with all PDF fixtures present — ✔ (`test_accuracy`, `test_p5` green here; the
reviewer's copy lacked the PDFs); (5) broad-US validation on a 2nd drawing + a pipe/line schedule —
**still open, disclosed pilot limitation** (needs a second real US drawing).

**Suites after fixes (all green, fixtures present):** `test_us_reconcile` (26), `test_us_display`
(32), `test_evidence_gate` (46), `test_accuracy` (canary), `test_p5`, `test_p40`, `test_p41`,
`test_p42a`, `test_phase1`.

---

## 8. How to run

```bash
cd "C:/Users/Hamza/Downloads/client prototype/stormwater-schedule"
python scripts/phase1_ingest.py test-drawings/us-idot-plans.pdf --db out/ev_us.db \
    --profile us --pages 4,5,95,101
python scripts/accept_evidence.py out/ev_us.db --who "hamza" \
    --reason "pages 4,5,95,101 are the complete storm-structure schedule"
python scripts/phase4_reconcile.py out/ev_us.db --out out/rec_us.db
python scripts/phase42a_scalars.py out/ev_us.db --recon out/rec_us.db
python scripts/phase4_resolve.py   out/ev_us.db --recon out/rec_us.db
python scripts/phase43_derive.py   out/ev_us.db --recon out/rec_us.db
python scripts/phase5_schedule.py  out/ev_us.db --recon out/rec_us.db --out out/us_schedule.xlsx
# tests:
python tests/test_us_display.py
python tests/test_accuracy.py       # UK canary must stay green
for t in p40 p41 p41b p42 p42a p42b p43 p5 evidence_gate; do python tests/test_$t.py; done
```
