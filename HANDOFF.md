# Stormwater / Drainage Schedule Tool — Master Handoff & Roadmap

> **New session: read this first. It is the complete, current picture** — what the tool is,
> everything built (UK + US), how to run it, every safety guarantee and why it exists, the full
> review history, the file map, and the ONE next step (the self-tuning layer).
> Last updated: **2026-08-27**. Supersedes `PROJECT-HANDOFF.md` (2026-08-22, pre-US work).

---

## 0. TL;DR

- **What it is:** ingest a civil **drainage PDF** (manhole/structure + pipe schedules) → a
  **colour-coded Excel schedule** where **every number is either cross-verified or honestly left
  blank — it never prints a confident-wrong value.** That "never bluff" guarantee is the product.
- **Status:** **UK done** (signed off, 3 drawings). **US done & validated end-to-end on one real
  drawing (IDOT)** — extraction + display (feet/inches/percent, US labels) + reconciliation
  identity, zero-false-green gate passed, **all 7 independent review rounds closed**.
- **All 16 core test suites green**, UK canary intact.
- **Next step:** the **self-tuning layer** — let the agent analyse a new drawing, auto-write a
  per-drawing config (id patterns, header synonyms, table strategy), re-run, verify against the
  gate, and explain to the user. Safe *because* the backend can only ever blank, never lie. See §9.
  **Foundation LANDED (2026-08-27):** the per-drawing override mechanism + its gate-proof test are
  built and green (`Profile.derive` / `--profile-override` / `tests/test_self_tuning.py`). Remaining:
  the combined-cell extractor wiring, McHenry self-tune as first proof, and the agent runbook. See §9.

---

## 1. The core idea (and why it's safe to auto-tune later)

A drainage set describes the same network **twice** — the structure/manhole schedule and the
pipe schedule (and, on UK long-sections, the data strip). The tool reconciles the two:

| Situation | Confidence |
|---|---|
| Both sources agree (inverts within tolerance) | **HIGH** (green) |
| One source only | **MEDIUM / single-source** (amber) |
| Both present but disagree | **CONFLICT → value WITHHELD** (red, blank) |
| Not read, computed from physics | **DERIVED** (blue) |
| Recovered from naming convention/topology | **REVIEW** (inferred) |

**The release gate is zero-false-green:** any within/cross-lineage disagreement beyond tolerance →
value withheld (blank + flagged), never guessed. This single guarantee is what makes the future
self-tuning layer safe: a bad auto-tune can only ever yield a *blank*, never a wrong number.

**Universal vs per-drawing (the key architectural split):**
- **Universal backend (never changes per drawing):** reconciliation, two-witness cross-check,
  derivation, the confidence model, the evidence gate.
- **Per-drawing front door (the only thing that varies):** table detection strategy, structure/pipe
  **id grammar**, and **header synonyms**. All of this lives in **config** (`header_profiles.py`
  profiles), not in the core — "a new consultant family is a config edit, not a code change."

---

## 2. Project location & layout

- Root: `C:\Users\Hamza\Downloads\client prototype\stormwater-schedule`
- `scripts/` — pipeline stages (the ACTIVE ones are `phase1_*`, `phase2_*`, `phase4*`, `phase5_*`,
  `header_profiles.py`, `evidence_gate.py`, `accept_evidence.py`, `units.py`).
  - **Legacy/superseded** (ignore; earlier generation): `ingest.py`, `extract_plan.py`,
    `extract_longsec.py`, `extract_table.py`, `reconcile.py`, `derive.py`, `patterns.py`,
    `schema.sql`. The `SKILL.md` still references some of these and is out of date (see §10).
- `tests/` — run with plain `python tests/test_*.py` (each prints `RESULT: PASS/FAIL`).
- `test-drawings/` — real PDFs (see §7).
- `out/` — generated `.db` + `.xlsx` (scratch).
- Review packets & docs — `*.md` in root (see §6).
- Independent reviews (Codex) live at:
  `C:\Users\Hamza\Documents\Codex\2026-08-17\what-we-re-building-a-stormwater-2\outputs\`
- Persistent project memory:
  `C:\Users\Hamza\.claude\projects\C--Users-Hamza-Downloads-client-prototype\memory\`
  (index `MEMORY.md`; the US detail is `us-profile-project.md`).

---

## 3. The pipeline (active stages, in order)

Every stage reads/writes the reconciliation DB (`rec.db`) except ingest (which builds the
read-only evidence DB `ev.db`). The evidence DB is **read-only after ingest** (a tested invariant).

| Stage | Script | Purpose |
|-------|--------|---------|
| **Ingest** | `phase1_ingest.py` (→ `phase2_extract.py`) | PDF → evidence DB. Detect tables (adaptive strategy, see §5), classify manhole vs pipe schedule, map columns via profile synonyms, parse each cell into `(value_text, value_num, parse_status)`, canonicalise units to metric, emit `observations` + `connection_observations`. |
| **P4.1 graph** | `phase4_reconcile.py` (`build_graph`) | Canonical identity graph: canonical pits/pipes/pipe-ends; **profile-aware node normalisation** (US ids, §4). Runs the **evidence gate** first. |
| **P4.2a scalars** | `phase42a_scalars.py` (`resolve_scalars`) | Reconcile printed SCALARs (cover/invert/depth/dia, length/gradient) into `field_resolutions`, conflict-refusing. |
| **P4.1b topology** | `phase41b_topology.py` (`recover`) | OPT-IN (`--rulepack`). Recover a topology HYPOTHESIS from naming + gradient when linkage is omitted; promote only a unique survivor. |
| **P4.2 observed endpoints** | `phase4_resolve.py` (`resolve_fields`) | The original two-witness pipe-end invert cross-check (pipe schedule vs manhole connection). |
| **P4.2b inferred endpoints** | `phase42b_endpoints.py` (`resolve_endpoints`) | Turn recovered topology into review-only endpoint inverts. Fails closed if P4.2 hasn't run. |
| **P4.3 derive** | `phase43_derive.py` (`derive`) | Fill MISSING values by calculation (grade/fall/invert), incl. synthetic-node inverts. Never green. |
| **P5 schedule** | `phase5_schedule.py` (`build_schedule`) | Emit the colour-coded Excel (Run Summary, Pipe Schedule, Manhole Schedule, Connections, Recovered, Legend). **Locale-aware display** (§4). Runs the gate + artifact-match preflight first. |

### End-to-end command — UK
```bash
cd "C:/Users/Hamza/Downloads/client prototype/stormwater-schedule"
python scripts/phase1_ingest.py  test-drawings/copeland-longsections-mh-schedule.pdf --db out/ev.db
python scripts/phase4_reconcile.py out/ev.db --out out/rec.db
python scripts/phase42a_scalars.py out/ev.db --recon out/rec.db
python scripts/phase4_resolve.py   out/ev.db --recon out/rec.db
python scripts/phase43_derive.py   out/ev.db --recon out/rec.db
python scripts/phase5_schedule.py  out/ev.db --recon out/rec.db --out out/schedule.xlsx
```

### End-to-end command — US (note the scope-acceptance step)
```bash
python scripts/phase1_ingest.py test-drawings/us-idot-plans.pdf --db out/ev_us.db \
    --profile us --pages 4,5,95,101
python scripts/accept_evidence.py out/ev_us.db --who "hamza" \
    --reason "pages 4,5,95,101 are the complete storm-structure schedule"
python scripts/phase4_reconcile.py out/ev_us.db --out out/rec_us.db
python scripts/phase42a_scalars.py out/ev_us.db --recon out/rec_us.db
python scripts/phase4_resolve.py   out/ev_us.db --recon out/rec_us.db
python scripts/phase43_derive.py   out/ev_us.db --recon out/rec_us.db
python scripts/phase5_schedule.py  out/ev_us.db --recon out/rec_us.db --out out/us_schedule.xlsx
```

---

## 4. Locale profiles — the config seam (`scripts/header_profiles.py`)

**US is a PROFILE, not an engine rewrite.** The reconciliation/derivation core is unit-agnostic
(`grade_ratio` is dimensionless). Only INGEST (synonyms + id patterns + unit conversion) and
DISPLAY (labels + convert back) are locale-specific. Everything below is data on a `Profile`:

- **Unit canonicalisation at ingest** → one internal unit: levels/lengths **metres**, dia **mm**,
  gradient **`slope_1x`** (the 1:X denominator). UK factors are identity. US: ft×0.3048, in×25.4,
  percent→`slope_1x=100/percent`. Converted back for display.
- **`node_id_re` / `link_id_re`** — the structure/pipe id grammar. UK: `S01`/`MHF1.0`/`PN1.000`.
  US: bare-numeric (`17`), `EX N` existing (`EX6`), `MH/CB/…` prefixes.
- **Header synonyms** (`pit_synonyms` / `pipe_synonyms`) — column-name → canonical field.
- **`network_keywords`** — phrase-ordered, conflict-aware (`storm sewer`→surface, not foul).
- **`table_strategies`** — ordered pdfplumber `find_tables` candidates (§5).
- **`display`** — P5 labels/units (Rim/Invert elevation, Structure, ft/in, sanitary/storm).

Profile is chosen **explicitly** (`set_profile`, CLI `--profile uk|us`; default uk) and **recorded
in the evidence `run_meta` config**. Downstream (reconcile + P5) reads it back via
`evidence_gate.read_profile_name` — **fail-closed** (see §5).

---

## 5. Safety mechanisms (do not weaken — each cost real review rounds)

1. **Zero-false-green** — the release gate. Blank beats wrong.
2. **Three confidence classes, never conflated** — observed / derived / inferred_topology, stored
   as 3 axes (origin/agreement/display_state), validated centrally.
3. **Immutable runs** — stages never delete; supersede via typed dependency edges.
4. **Evidence DB read-only after ingest** — byte-identical hash before/after later stages.
5. **The Evidence Gate (`scripts/evidence_gate.py`)** — a fail-CLOSED preflight called at the top
   of reconciliation (the gateway) and P5 (export):
   - **Allowlist, not denylist.** Only a structurally intact, `status='supported'`, no-blocker
     document passes without an acceptance. `pending`/NULL/unknown/missing → refuse.
   - **Scoped/partial/blocked evidence needs an explicit AUDITED acceptance**
     (`accept_evidence` / `scripts/accept_evidence.py`, records who/why/when), bound to the exact
     **state fingerprint** (config hash + doc sha1 + status + page scope + full blocker records
     incl. detail). Any change invalidates it. No unaudited `--force`.
   - **Artifact-match preflight** — P5 refuses an evidence/reconciliation pair that don't belong
     together (compares ingest config hash + run id + evidence sha1). No mixed workbooks.
   - **Fail-closed profile metadata** — legacy evidence (no config, or phase < 0.3.0) → uk; a
     config that identifies as modern (phase ≥ 0.3.0) or is versionless-but-present, missing/
     malformed/unknown profile → raise.
6. **Adaptive table detection** — table geometry is drawing-specific: `Profile.table_strategies`
   is an ordered candidate list (UK `[None]`; US `[lines_strict, None]`); ingest tries each per
   page and keeps the first that yields a **classifiable** table (`phase2_extract.classify_table`,
   read-only). This is **step 1 of the self-tuning layer** (§9).

---

## 6. Review history (all closed)

Every stage went scope → build → test → independent-review packet → address EVERY finding. Packets
in root; Codex reviews in the outputs folder above.

- **UK core:** `PHASE4-*`, `PHASE41B-*`, `PHASE42A/B-*`, `PHASE43-*`, `REVIEW-PACKET.md`,
  `PHASE4-2-*` — all signed off. Canary: **Copeland 21 HIGH / 1 MEDIUM / 0 CONFLICT**.
- **US-3 extraction — `PHASE-US3-REVIEW-PACKET.md` (§10–§13, 4 rounds):** spanning header,
  directional inverts, EX id-merge, per-profile table strategy, `--pages`, and — across rounds —
  the entire evidence gate (allowlist, state-fingerprint acceptance, artifact identity). Accepted.
- **US-4/5 display + identity — `PHASE-US45-REVIEW-PACKET.md` (§9–§11, 3 rounds):** locale display,
  profile-aware `normalize_node`, structure-type export, artifact-match refusal, fail-closed
  profile metadata. Conditionally accepted for the pilot; **no open findings.**
- **`US-VALIDATION.md`** — the consultant3-style US end-to-end write-up (zero-false-green PASS).

---

## 7. Test drawings

| File | Locale | Notes |
|------|--------|-------|
| `copeland-longsections-mh-schedule.pdf` | UK | signed-off benchmark / **canary** (21H/1M/0C) |
| `copeland-drainage-1of2.pdf` | UK | |
| `consultant2-foul-surface-schedules.pdf` | UK | omitted linkage → drives topology engine |
| `consultant3-ribblevalley-mh-schedule.pdf` | UK | nested header + combined CL\|depth |
| `us-idot-plans.pdf` | US | **primary US validation** — structure schedule (pp.4,5,95,101). 85 pits, 166 directional inverts. |
| `us-desmoines-mchenry-park.pdf` | US | **2nd US family** (Des Moines Eng Dept), pp.10-11. Has BOTH structure + pipe tabulations. **DONE** — self-tuned via `configs/mchenry.json`: 143 obs, 22 cross-checked greens, 1 withheld (`test_mchenry.py`). |
| `us-desmoines-segment003.pdf` | US | plan-callout style, no schedule table (negative case) |

---

## 8. Current status by area

- **UK:** DONE. Signed off, 3 drawings, all suites green.
- **US-1 (profile + units):** DONE.
- **US-3 (extraction):** DONE, signed off (4 rounds).
- **US-4 (locale display):** DONE. `phase5-0.3.0`. Feet/inches/percent, US labels, storm/sanitary.
- **US-5 (reconciliation identity):** DONE. `normalize_node` = `TERMINAL_RE OR profile.node_id_re`;
  `build_graph` sets profile from evidence. IDOT: 85 pits, zero-false-green PASS.
- **US-6 (2nd-drawing generalisation): DONE (2026-08-27) — closed via the §9 override layer.**
  - `us-desmoines-mchenry-park.pdf` (Des Moines Eng. Dept., pp.10-11) now tunes end-to-end through
    `configs/mchenry.json` — NO code change, exactly as §9 intended. All three per-drawing gaps are
    handled as DATA in that override: (1) id grammar (`node_id_re`/`link_id_re` for `ST-A.01`/`P-A.01`/
    `EX-1`); (2) link synonym (`"pipe"→link`, `"start"→us_node`, `"end"→ds_node`); (3) the two
    combined-cell rules (`combined_cell` for the pipe START/END, `connection_cell` for the structure
    connections column). See §9 for the result (0→143 obs, 22 cross-checked greens, 1 withheld).
  - Re-validated after every change: **IDOT 170 obs / 166 connections, UK canary green, all suites
    pass** (`test_mchenry.py` added). The two-witness `us_node`/`us_il` path is now EXERCISED on US
    data for the first time (McHenry).
  - Earlier US-6 groundwork still in place: adaptive table detection (IDOT `lines_strict`, McHenry
    default `lines`) and the `RIM/FORM GRADE` classify fix.

---

## 9. NEXT STEP — the self-tuning layer (the recommended direction)

**Problem it solves:** every consultant formats drawings differently, so today a new "family" needs
manual profile tuning (id patterns, synonyms, table strategy) + a re-validation loop. That never
ends. But the **backend is universal and safe**, so the per-drawing front door can be tuned
*by the agent, at run time*, with the zero-false-green gate as the safety net.

**Why it's safe:** a bad auto-tune can only ever produce a **blank** (the gate refuses to emit an
unverified value), never a confident-wrong number. This is the payoff of the 7 review rounds.

**The loop the agent runs when pointed at a new drawing:**
1. **Probe** — ingest the schedule page(s), inspect the evidence DB.
2. **Diagnose** — symptoms: 0 tables? 0 observations? entity_refs empty (ids don't match)? table
   classified `unknown`? Read the raw `table_regions.header` / cell text to see the actual layout.
3. **Auto-tune** — infer and write a **per-drawing config override** (id regex, header synonyms,
   which `table_strategies` won, combined-cell rules) as **data** — never editing the core.
4. **Re-run + verify** — re-ingest with the override; confirm the zero-false-green gate holds and
   spot-check that emitted values trace to exact source tokens.
5. **Explain to the user in plain English** — e.g. *"This set labels structures `ST-A.01` and puts
   the invert inside the connection cell. I taught the reader that layout and pulled 41 structures
   + 38 pipes, all cross-checked; 3 pipes had a single witness — flagged."*

**What to build (concretely):**
- ✅ **DONE — a per-drawing config override mechanism** (`Profile.derive(overrides)` +
  `set_profile(name, overrides=...)` + `phase1_ingest --profile-override <json | @file>`), applied
  on top of the base locale profile. Overrides only touch INGEST/DISPLAY; the core + gate are
  untouched. **Guardrail is structural:** `derive` fails CLOSED on any key outside a small
  ingest/display allowlist — `length_factor`/`dia_factor`/`slope_mode`/`name` and anything
  gate/tolerance/confidence-shaped RAISE, so an override literally cannot reach a knob that
  fabricates a number. Synonym overrides merge **additively** (widen only, never repoint). The
  override is folded into the extraction fingerprint (`_profile_fingerprint` → `profile.override`),
  so a re-tune gets a NEW hash and the gate's audited acceptance cannot carry across it. Reconcile
  and P5 re-apply the SAME recorded override (`evidence_gate.read_profile_override`) so the widened
  id grammar/synonyms that drove extraction also drive reconciliation identity + display.
- ✅ **DONE — the guardrail test** (`tests/test_self_tuning.py`, 33 checks): forbidden keys refused,
  unit conversion unreachable under a wide-open override, additive-only synonyms, id-grammar
  replace, base profiles never mutated, fingerprint changes per override, loader parses/validates
  JSON+@file, combined-cell/table-strategy pass-through, UK/US byte-identical with no override.
- ⏳ **TODO — the skill runbook** (an updated `SKILL.md` / instruction doc): tell the agent to run
  the analyze → tune → verify → explain loop above, and to **stop and ask** only when it genuinely
  can't map a column (never guess).
- ✅ **DONE — first proof: McHenry tuned end-to-end through the override** (`configs/mchenry.json`,
  `tests/test_mchenry.py`, all green). US-6 is CLOSED. `phase2_extract` now consumes two
  config-driven cell rules (both override-only, so base UK/US are byte-identical):
  `combined_cell` splits the pipe START/END cell (`"ST-A.01 IE=86.35'"`) into `us_node`+`us_il_m`
  (and ds), and `connection_cell` parses the structure "PIPE CONNECTIONS" cell
  (`"P-A.01 IE(IN)=86.35'| …"`) into per-connection manhole witnesses. A `_reconstruct_cell` helper
  repairs char-level cell tokenisation (McHenry tokenises `86.35` as `8`,`6.`,`3`,`5`). **Result:
  0 → 143 observations + 31 connections; the two-witness cross-check (first ever exercised on US
  data) gives 22 HIGH/green, 5 single-witness (amber), 1 genuine disagreement WITHHELD** (P-D.03,
  where the structure lists the pipe twice with a 0.04 ft gap — blank beats a bluff), 8 no-witness.
  Also fixed: `phase4_resolve` (a separate process) now restores the ingest profile+override
  (`read_profile_override`), else it defaulted to UK and silently dropped every non-UK connection id.
- ⏳ **TODO — the skill runbook** (rewrite the stale `SKILL.md`) for the analyze→tune→verify→explain
  loop, so the AGENT authors an override like `configs/mchenry.json` from a diagnosis, not by hand.

**Sequencing — where we are:** (a) override mechanism + gate-proof test ✅ **DONE & all suites
green** (17 suites + 33 new self-tuning checks; IDOT 170 obs under a benign override; UK canary
intact). NEXT: (b) drive it by hand on McHenry to get 3 working overrides (id grammar, link
synonym, combined-cell split — the last needs the `phase2_extract` consume-side); (c) write the
agent runbook that produces those overrides automatically from a diagnosis; (d) re-validate IDOT +
UK canary after every change.

---

## 10. Known cleanups (not blockers)

- **`SKILL.md` is stale** — it references an older script generation (`schedule.py`, `--region`,
  `patterns.py`) that predates the `phase1…phase5` pipeline. Rewrite it as part of §9's runbook.
- **Legacy scripts** (`ingest.py`, `extract_*.py`, `reconcile.py`, `derive.py`, `schema.sql`,
  `patterns.py`) are superseded; safe to archive once §9 lands.
- **US directional role vs in-cell annotation** — connection `role` is the column heading
  (N/W/S/E); an in-cell `NE`/`SW` token that differs isn't reconciled against it (values are exact
  regardless). Deferred.
- **Connection role vs pipe-endpoint** (surfaced by McHenry) — the two-witness resolver keys
  connection witnesses by `(net, pit, link)` WITHOUT the IN/OUT role, so when a structure lists the
  SAME pipe twice (P-D.03 at ST-D.03: `IE(IN)=91.64` and `IE(OUT)=91.68`) both land on one endpoint
  and, disagreeing, are WITHHELD (safe — blank, not wrong). Matching connection role→endpoint would
  recover that green. Deferred; withholding is correct under the current model.
- **Whole-file evidence SHA** in the artifact-match check is conservative (a benign DB touch can
  invalidate a valid pair → just re-reconcile). A logical fingerprint over immutable tables is
  future work; don't weaken the check until it's specified.

---

## 11. How to work on this project (the process the user expects)

- **Follow the discipline:** scope → build → test → (for a reviewable stage) write a review packet
  → address EVERY reviewer finding legitimately (don't argue; each has usually been a real bug).
- **Never weaken a safety guarantee for coverage.** Withholding a value is correct behaviour.
- **Prove it, don't claim it:** after any change, re-run the affected drawing + the suite, and
  confirm the canary stays **Copeland 21 HIGH / 1 MEDIUM / 0 CONFLICT** and **IDOT 170 obs / 166
  connections**.
- **The user values honesty over polish** and gets frustrated by endless loops — be decisive about
  when something is "done enough to ship" vs genuinely blocking.

---

## 12. Quick file reference

| File | Role |
|------|------|
| `scripts/header_profiles.py` | Locale profiles (UK/US): synonyms, id patterns, unit conversion, table strategies, display. **The config seam.** |
| `scripts/phase1_ingest.py` | Ingest; `--profile`, `--pages`; adaptive table detection; scoped-ingest audit. |
| `scripts/phase2_extract.py` | The extractor; header/directional/EX-merge logic; `classify_table`. |
| `scripts/evidence_gate.py` | Fail-closed gate: allowlist, audited acceptance, artifact-match, profile reader. |
| `scripts/accept_evidence.py` | CLI to record an audited scope acceptance. |
| `scripts/phase4_reconcile.py` | Identity graph; profile-aware `normalize_node`; confidence axes. |
| `scripts/phase42a_scalars.py` · `phase4_resolve.py` · `phase42b_endpoints.py` · `phase41b_topology.py` · `phase43_derive.py` | Reconciliation / topology / derivation stages. |
| `scripts/phase5_schedule.py` | Excel output; locale display; artifact-match preflight. |
| `tests/test_us_extract.py` · `test_us_reconcile.py` · `test_us_display.py` | US extraction / identity / display regressions. |
| `tests/test_evidence_gate.py` | Gate: allowlist, acceptance, artifact-match, profile fail-closed. |
| `tests/test_self_tuning.py` | Self-tuning front door: override allowlist, unit-unreachability, additive synonyms, fingerprint binding, loader. |
| `tests/test_mchenry.py` · `configs/mchenry.json` | McHenry (US-6) self-tune proof end-to-end + its override config. |
| `tests/test_accuracy.py` | UK canary. |
| `HANDOFF.md` (this file) · `US-VALIDATION.md` · `PHASE-US3/US45-REVIEW-PACKET.md` | Current state, US validation, US review history. |
