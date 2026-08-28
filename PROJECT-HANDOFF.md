> ⚠️ **SUPERSEDED (2026-08-27). Read `HANDOFF.md` instead** — it is the current master handoff
> (covers all US work: US-1/3/4/5, the evidence gate, US-6 self-tuning roadmap). This file predates
> the entire US effort and is kept only for history.

# Stormwater / Drainage Schedule Tool — Project Handoff

> **Read this first if you are a new session.** It is a complete, self-contained map of what
> this project is, everything built so far, how to run it, and exactly what to do next.
> Last updated: 2026-08-22.

---

## 1. What this tool is (the one-paragraph pitch)

It ingests a **UK civil drainage PDF** (manhole schedules + pipe/pipeline schedules) and produces
a **colour-coded Excel schedule** where **every number is either cross-verified by two independent
witnesses or honestly left blank/flagged — it never prints a confident-wrong value.** That single
guarantee ("never bluff") is the whole product and the thing that differentiates it from
guess-based tools. An estimator can trust a filled cell and knows a blank cell was deliberately
withheld.

The tool is a **SQLite-backed pipeline** of stages. Each stage is its own script, writes its
output immutably (supersede-never-delete), and is covered by an adversarial test suite. The work
was done in tight increments: **scope → build → test → independent-review packet → address every
finding**. Multiple stages went through 3–5 review rounds; each round fixed a *real* safety bug.

---

## 2. Project location & layout

- Project root: `C:\Users\Hamza\Downloads\client prototype\stormwater-schedule`
- Scripts: `scripts/` — the pipeline stages
- Tests: `tests/` — run with plain `python tests/test_*.py` (each prints `RESULT: PASS/FAIL`)
- Test drawings: `test-drawings/` — real PDFs used for validation
- Output: `out/` — generated `.xlsx` workbooks + scratch DBs
- Review packets: `*.md` in root (`PHASE41B-REVIEW-PACKET.md`, `PHASE42B-REVIEW-PACKET.md`, etc.)
- Independent reviews (Codex) live at:
  `C:\Users\Hamza\Documents\Codex\2026-08-17\what-we-re-building-a-stormwater-2\outputs\`

### Test drawings currently present (ALL UK)
- `copeland-longsections-mh-schedule.pdf` — the signed-off benchmark (**21 HIGH / 1 MEDIUM / 0 CONFLICT**)
- `copeland-drainage-1of2.pdf`
- `consultant2-foul-surface-schedules.pdf` — omitted pipe↔manhole linkage; drives the topology engine
- `consultant3-ribblevalley-mh-schedule.pdf` — the 3rd validation drawing

**There is NO US drawing yet.** That is the main blocker for finishing the US profile (see §7).

---

## 3. The pipeline (stages, in order)

Run order and what each stage does. Every stage reads/writes the reconciliation DB (`rec.db`)
except ingest (which builds the evidence DB `ev.db`). The evidence DB is **read-only** after
ingest — no later stage ever mutates it (a tested invariant).

| Stage | Script | Purpose |
|-------|--------|---------|
| **Ingest** | `phase1_ingest.py` (delegates extraction to `phase2_extract.py`) | PDF → evidence DB: detect tables, classify manhole vs pipeline schedule, map columns via synonyms, parse each cell into `(value_text, value_num, parse_status)`, emit `observations` + `connection_observations`. |
| **P4.1 graph** | `phase4_reconcile.py` (`build_graph`) | Build canonical identity graph: canonical pits, pipes, pipe-ends; resolve which node each pipe-end connects to. |
| **P4.2a scalars** | `phase42a_scalars.py` (`resolve_scalars`) | Reconcile every printed SCALAR (manhole cover/invert/depth/dia, pipe length/gradient/dia) into `field_resolutions`, grouped by physical lineage, conflict-refusing. Also `resolve_gradients_on` for normalized gradients. |
| **P4.1b topology** | `phase41b_topology.py` (`recover`) | **OPT-IN** (`--rulepack <id>`). For schedules that omit linkage, recover a topology HYPOTHESIS from naming convention + gradient, promote only if EXACTLY ONE hypothesis survives. |
| **P4.2 observed endpoints** | `phase4_resolve.py` (`resolve_fields`) | Reconcile pipe-end inverts from pipe-schedule vs manhole-connection witnesses (the original two-witness cross-check). |
| **P4.2b inferred endpoints** | `phase42b_endpoints.py` (`resolve_endpoints`) | Turn recovered topology assertions into review-only endpoint invert resolutions. Fails closed if P4.2 hasn't run. |
| **P4.3 derive** | `phase43_derive.py` (`derive`) | Fill MISSING values by calculation (grade, fall, invert). Also derives SYNTHETIC-node inverts by walking recovered chains. Derived = a third confidence class, never green. |
| **P5 schedule** | `phase5_schedule.py` (`build_schedule`) | Emit the colour-coded Excel workbook (Run Summary, Pipe Schedule, Manhole Schedule, Connections, Recovered (topology), Legend). |

### End-to-end command (UK)
```bash
cd "C:\Users\Hamza\Downloads\client prototype\stormwater-schedule"
python scripts/phase1_ingest.py  test-drawings/<drawing>.pdf --db out/ev.db
python scripts/phase4_reconcile.py out/ev.db --out out/rec.db
python scripts/phase42a_scalars.py out/ev.db --recon out/rec.db
python scripts/phase41b_topology.py out/ev.db --recon out/rec.db --rulepack rp-pnmh-linear-0.1.0   # opt-in; omit if not applicable
python scripts/phase4_resolve.py   out/ev.db --recon out/rec.db
python scripts/phase42b_endpoints.py out/ev.db --recon out/rec.db
python scripts/phase43_derive.py   out/ev.db --recon out/rec.db
python scripts/phase5_schedule.py  out/ev.db --recon out/rec.db --out out/schedule.xlsx
```

---

## 4. Core design principles (do not violate these)

1. **Never a confident-wrong value.** Any within/cross-lineage disagreement beyond tolerance →
   value WITHHELD (blank + flagged), never guessed. Zero-false-green is the release gate.
2. **Three confidence classes, never conflated:**
   - `observed` (cross_view_agreeing=green / observed_single=amber / observed_single_review=review),
   - `derived` (`derived_ok`, blue, calculated),
   - `inferred_topology` (`convention_hydraulically_consistent` / `topology_derived`, review).
   These are stored as three axes on `field_resolutions`: **origin / agreement / display_state**,
   validated by `axes_for` + `validate_axes` in `phase4_reconcile.py`.
3. **Immutable runs.** Stages never delete; they insert a new resolver_run and supersede prior
   output via `supersede_artifacts` (walks the `artifact_dependencies` typed edge graph to a
   fixpoint). `current_*` views expose the live rows.
4. **Additive.** A later stage never overwrites an earlier, higher-confidence value. Inferred
   values use distinct field names (`invert_level_m_topology`, `invert_level_m_topology_derived`).
5. **Opt-in, never auto-guess.** Topology recovery needs an explicit `--rulepack`. Locale needs
   an explicit `--profile`. A drawing that doesn't match gets NO recovery, not a bad guess.
6. **Evidence DB is read-only after ingest** (byte-identical hash before/after later stages).

---

## 5. Current status — UK is DONE & validated

**The UK tool is built, independently reviewed, signed off, validated on 3 drawings, and
polished.** All test suites green. Summary of what landed:

- **P4.2 cross-view reconciliation** — signed off (5 review rounds).
- **P4.2a scalar resolution** — signed off (Rev 3).
- **P4.1b convention-topology recovery** — accepted for pilot (Rev 3). Opt-in rule pack,
  enumerates hypotheses, promotes only a unique survivor, fingerprint-gated activation,
  F/S↔network enforcement, review-only output, full provenance.
- **P4.2b endpoint resolution** — ACCEPTED (Rev 3). Consumes topology assertions additively,
  fails closed out-of-order, review-only, full invalidation edges.
- **P4.3 derivation** + synthetic-node invert wiring — done. The omitted intermediate manhole
  now gets a derived invert by walking the chain (review).
- **P5 Excel** — Run Summary, Pipe Schedule, Manhole Schedule, Connections, **Recovered
  (topology)** sheet, Legend. Colour-coded by confidence.
- **Consultant3 validation pass** — safety gate PASSED (0 false-green). Found & fixed 3 real
  extraction gaps: (1) repeated-identical tokens (`"249.891 249.891"`) now collapse to one exact
  value; (2) `structured_heuristic` cover/depth now surface at REVIEW confidence; (3) network
  label inferred from F/S id prefix when the schedule didn't state it. Plus a smart
  cover-invert-depth sanity check (flags only deviations from the schedule's median offset).

### Full test suite (all green)
`test_units`, `test_accuracy`, `test_p40`, `test_p41`, `test_p41b` (22), `test_p42`,
`test_p42a`, `test_p42b` (15), `test_p43`, `test_p5`, `test_phase1` (26), `test_phase2` (14),
`test_profiles` (4).

---

## 6. US profile — Stage US-1 DONE (foundation + units)

**Key insight (confirmed true): US is a PROFILE, not an engine rewrite.** The reconciliation /
topology / derivation core is unit-agnostic (`grade_ratio` is dimensionless). Only **ingest**
(header synonyms + id patterns + unit conversion) and **display** (labels + convert back) are
locale-specific. `scripts/header_profiles.py` was already the config-driven seam for this.

**Architecture:** convert every printed value to ONE canonical internal unit at ingest, so the
whole core stays metric:
- levels / lengths → **metres**, diameters → **mm**, gradient → **`slope_1x`** (the 1:X denominator).
- UK factors are identity (pass-through). US: feet ×0.3048, inches ×25.4, percent → `slope_1x = 100/percent`.

**What US-1 delivered (all tested):**
- `header_profiles.py` refactored to a `Profile` class + module-level `ACTIVE` + `set_profile(name)`
  (explicit; default `'uk'`; unknown name → `ValueError`; never auto-guessed).
  - `UK` profile reproduces prior behaviour EXACTLY.
  - `US` profile added: rim/invert/structure/sanitary/storm vocabulary, US id patterns
    (`^(MH|CB|DMH|STM|SD|SS|STR|S|I)[-_ ]?\d+` structures, `^(P|L|PIPE|RUN)[-_ ]?\d+` pipes),
    `length_factor=0.3048`, `dia_factor=25.4`, `slope_mode='percent'`, and a `display` dict of
    labels/units for P5 (not yet wired).
- `canonical_value(field, value_num)` applies the right factor by field class. Hooked into the
  SINGLE ingest write points: `phase2_extract._emit` (scalars) + `_emit_conn_row` (connection
  invert + dia). UK identity → UK output byte-identical.
- `phase1_ingest.ingest(pdf, db, profile="uk")` + CLI `--profile uk|us`.
- **UK verified unchanged**: consultant3 still 41 scalars / 10 inverts (values 250.75, 249.891…),
  Copeland still 21 HIGH / 1 MEDIUM / 0 CONFLICT, accuracy PASS.
- `tests/test_profiles.py` (4 blocks) locks: UK identity; US conversion (100ft→30.48m,
  12in→304.8mm, 0.5%→1:200, 0%→refused); US vocab/id mapping; selection guardrails.

**Gotcha already fixed:** bare `"pipe"` in US link synonyms greedily matched "Pipe Size" → removed.

---

## 7. NEXT STEPS (for the next session)

The remaining US stages are **blocked on one thing: a real US drainage drawing to validate
against.** The next session should do what was done for the UK drawings — **find a real US
drawing and run it end-to-end** — then finish the display stage.

### Step 1 — FIND A REAL US DRAWING (do this first)
When the UK 3rd drawing was "found," it was already sitting in `test-drawings/`. So:
1. **Check `test-drawings/` and the wider project/Downloads folder** for any US storm/sanitary
   drainage schedule PDF (look for terms: "storm sewer", "sanitary sewer", "structure schedule",
   "rim elevation", "invert elevation", catch basin / CB / DMH, feet/inches, "%").
   ```bash
   find "C:/Users/Hamza/Downloads" -iname "*.pdf" 2>/dev/null | head -50
   ```
2. If none is present, **ask the user to drop a US drainage-schedule PDF into `test-drawings/`.**
   The tool cannot be validated for US without one — the current US vocabulary/id patterns are
   best-effort standard-practice guesses, NOT validated on real data.

### Step 2 — US-3: tune the US profile to the real drawing
Ingest with `--profile us`, inspect the evidence DB (`observations`, `connection_observations`,
parse_status distribution), and adjust `US` synonyms / id patterns / slope_mode in
`header_profiles.py` until the columns map correctly and values parse. Watch for: slopes printed
as `ft/ft` vs `percent` vs `1:X`; elevation vs depth conventions; combined cells; multi-line
headers. Same conservative rule: if a cell is ambiguous, WITHHOLD — never guess.

### Step 3 — US-4: wire P5 display to the profile
`phase5_schedule.py` currently prints canonical metric with UK labels. Make it locale-aware:
convert canonical metres/mm BACK to feet/inches for US output, and use `Profile.display` labels
(Rim elevation / Invert elevation / Structure, sanitary/storm networks). The `display` dict is
already defined on each profile; P5 just needs to read it. **P5 will need access to the active
profile** — simplest is to store the profile name in the evidence DB at ingest (e.g. in
`run_meta` or `ingest_runs`) and have P5 `set_profile` from it, OR pass `--profile` to P5.

### Step 4 — US-5: validate end-to-end + safety gate
Run the full pipeline on the US drawing. Confirm the **zero-false-green** gate holds (every
resolved value matches an exact source; everything uncertain is blank). Do a consultant3-style
validation write-up. Add regression coverage. Ideally get a SECOND US drawing for negative cases
before declaring US validated.

### Step 5 — (optional) US topology rule pack
If a US drawing omits linkage like consultant2 did, author a US naming-convention rule pack in
`phase41b_topology.py` `RULE_PACKS` (opt-in, fingerprint-gated, same discipline as the UK pack).

---

## 8. How to work on this project (process the user expects)

- **Follow the discipline:** scope → build → test → (for a reviewable stage) write a review
  packet → address EVERY reviewer finding legitimately (don't argue; each finding has usually
  been a real bug). Build in stages; don't skip.
- **Never weaken a safety guarantee to get more coverage.** Withholding a value is correct
  behaviour, not a bug. If in doubt, blank it.
- **Prove it, don't claim it:** re-run the affected drawing + the full suite after any change,
  and confirm Copeland stays 21 HIGH / 1 MEDIUM / 0 CONFLICT (the canary for regressions).
- **The user values honesty over polish.** Report what actually passed/failed with numbers. If
  something is conservative-but-safe, say so plainly rather than dressing it up.
- Persistent memory lives at
  `C:\Users\Hamza\.claude\projects\C--Users-Hamza-Downloads-client-prototype\memory\` —
  see `MEMORY.md` index; the detailed project notes are `stormwater-schedule-project.md`,
  `consultant3-validation.md`, and `us-profile-project.md`.

---

## 9. Quick reference — key files

| File | Role |
|------|------|
| `scripts/header_profiles.py` | **Locale profiles** (UK/US): synonyms, id patterns, unit conversion. The US work lives here. |
| `scripts/phase1_ingest.py` | Ingest entry (`ingest(pdf, db, profile=)`, CLI `--profile`). |
| `scripts/phase2_extract.py` | The real extractor; `_emit`/`_emit_conn_row` canonicalize units. |
| `scripts/phase4_reconcile.py` | Identity graph, shared closure, confidence axes, schema/migration. |
| `scripts/phase42a_scalars.py` | Scalar + gradient resolution. |
| `scripts/phase41b_topology.py` | Opt-in topology recovery + rule packs. |
| `scripts/phase4_resolve.py` | Observed endpoint (P4.2) resolution. |
| `scripts/phase42b_endpoints.py` | Inferred endpoint (P4.2b) resolution. |
| `scripts/phase43_derive.py` | Derivation, incl. synthetic-node inverts. |
| `scripts/phase5_schedule.py` | Excel output (needs US display wiring for US-4). |
| `tests/test_profiles.py` | US/UK profile tests. |

**Canary check after any change:** Copeland end-to-end must stay **21 HIGH / 1 MEDIUM / 0 CONFLICT**.
