# US-3 Review Packet — US Structure-Schedule Ingest (extraction only)

**Scope:** teaching the INGEST stage to read a real US drainage schedule end-to-end, using the
first real US drawing obtained for this project (`test-drawings/us-idot-plans.pdf`, an Illinois
DOT plan set; the "PROPOSED STORM STRUCTURE SCHEDULE" on pp.4-5). This is **extraction only** —
it produces evidence-DB `observations` + `connection_observations`. The reconciliation /
topology / derivation / P5 stages are unchanged and out of scope here (US-4/US-5 come next).

Prior context: US-1 (profile mechanism + unit conversion, `tests/test_profiles.py`) is done and
UK-byte-identical. This packet covers the four ingest changes needed to make the US profile
actually parse an authentic US schedule layout the UK drawings never exercised.

**The one guarantee under review is unchanged from the UK tool:** never a confident-wrong value,
and never a merged/ambiguous structure identity. Every asserted number traces to an exact source
token; anything ambiguous is withheld.

---

## 1. What changed — one paragraph

The IDOT schedule has a layout no UK drawing had: a **4-row spanning header** (title / group
labels `MANHOLES, CB & INLETS` + `STORM SEWER INVERTS` / a `NORTH|WEST|SOUTH|EAST` sub-band /
a `RIM EL.` sub-label), **per-direction inverts** (four invert columns per structure), and
structure ids that are **bare numeric** (`17`, `21`) or **two-token existing-structure ids**
(`EX 6`). Four ingest changes handle it, all gated so UK behaviour is untouched: (1) a
**per-profile table-detection strategy** — US uses pdfplumber `lines_strict` because the default
`lines` snaps adjacent row rules together and collapses ~35 rows to 3; (2) **multi-row header
consumption** so the stacked `RIM EL.` / compass sub-labels merge into their columns; (3)
**directional-invert routing** — `NORTH/WEST/SOUTH/EAST` columns each emit a
`connection_observation` with the compass `role`, and the lone pit-scalar `il_m` is dropped so no
single direction masquerades as "the" invert; (4) **same-line id-token merge** so `EX 6` stays
one id (`EX6`) instead of collapsing to `6` and colliding with the new structure `6`. Plus a
`--pages` ingest filter (perf: the full 127-page scan is minutes; the schedule is 4 pages) and a
broadened US `node_id_re` (accepts bare-numeric + `EX N`). UK factors/paths are identity;
**all 14 suites green incl. the Copeland canary.**

---

## 2. Why the design is safe by construction (UK cannot regress)

- **Table strategy is per-profile data, defaulting to None.** `Profile.table_settings` is `None`
  for UK → pdfplumber's exact prior default. Only US sets `lines_strict`. The canary
  (`test_accuracy`) and byte-level UK ingest are unchanged.
- **Header merge is permissive-but-guarded, matching the OLD predicate.** `_is_continuation_header`
  keeps the legacy hint-based rule (a row of SUBHEADER_HINTS / vocab / compass labels with **no
  level-like decimal**) and additionally stops at a lone non-vocabulary cell (a street/section
  divider like `INDIAN TRAIL ROAD`). A first attempt that required *all* cells be vocab hits broke
  consultant3 (its real UK subheader has `Manhole`/`Cover`/`Diams Inv-soff`, none of which are bare
  UK synonyms) — caught by `test_phase2`/`test_accuracy` and reverted to the hint-based rule (§7).
- **Directional routing only fires when ≥2 compass columns exist.** UK schedules have none, so
  `_directional_invert_cols` returns `{}` → the generic connection path is used exactly as before.
- **Id-token merge is join-first-then-fallback.** A line's tokens are joined only if the JOINED
  string matches the id regex; otherwise it falls back to the exact prior per-token match. A UK id
  cell is a single token per line → joined == token → identical result (locked by a unit test).
- **Word-boundary vocab match.** `_header_vocab_hit` uses `\bfrag\b`, so a short fragment (`dia`)
  can't fire inside an unrelated word (`inDIAn`) and drag a divider row into the header.
- **id-field fall-through never steals a column.** `map_columns` only reassigns when the id field
  matched a NON-first column via a leaked group label (`MANHOLES…` over the RIM column); it then
  falls through to that column's next, more specific match (`cl_m`). UK unaffected (no such spans).
- **Evidence DB read-only after ingest** — unchanged; no later stage touched.

---

## 3. Files under review

| File | SHA-1 | What changed |
|------|-------|--------------|
| `scripts/header_profiles.py` | `122f9883940bd289b226d9a748d401bab484e469` | `Profile.table_settings`; US `table_settings=lines_strict`; broadened US `node_id_re` (bare-numeric + `EX N`); `map_columns` id-field fall-through + `_match_field(exclude=)` |
| `scripts/phase2_extract.py` | `83217b1fe16603b4f6e5da47944f8a729d95416b` | `_find_header_block` multi-row consume + `_is_continuation_header`; `_header_vocab_hit` (word-boundary); `_directional_invert_cols` + `_emit_directional_inverts` + `_emit_connections` dir path; `il_m` scalar drop when directional; `_merge_id_tokens` at all 3 id sites; `_find_header_block` None-guard |
| `scripts/phase1_ingest.py` | `93c860c48f7743aaa494272958b31ee9d9ea06bd` | `--pages`/`_parse_pages` page filter; `pages=` arg on `ingest()`; wire `HP.ACTIVE.table_settings` into `find_tables` |
| `tests/test_us_extract.py` | `b2c3d42a9e891d3c6b0985b8465cea5a4c247a0e` | new end-to-end US extraction suite (11 checks) |

Reuses unchanged: `collapse_header`, `classify`, `canonical_value`, `_emit`, `_emit_conn_row`,
the whole reconciliation/P4/P5 core.

---

## 4. Invariants to attack

1. **No confident-wrong value.** Every emitted rim/invert equals an exact source token; a cell
   with 0 or >1 numeric tokens in a directional invert cell is WITHHELD, never guessed.
2. **No merged identity.** `EX N` and new `N` are distinct refs; **zero** structures carry two
   rim values (asserted by the test). The id-merge must not fabricate an id that no line spells.
3. **UK byte-identical.** UK ingest, the Copeland canary (21 HIGH / 1 MEDIUM / 0 CONFLICT
   downstream; ingest 175 obs / 26 conn / 2 tables), and every prior suite are unchanged.
4. **Directional exclusivity.** A directional schedule emits per-direction connection inverts and
   NO pit-scalar `il_m` (so one direction never poses as the structure invert).
5. **Header boundary.** A section/street divider row (`INDIAN TRAIL ROAD`) is NOT absorbed into the
   header; a genuine stacked sub-label (`RIM EL.`, `NORTH…`) IS.
6. **Evidence read-only after ingest.**

---

## 5. Measured results (us-idot-plans.pdf, pages 4,5,95,101; `--profile us`)

Command:
```bash
python scripts/phase1_ingest.py test-drawings/us-idot-plans.pdf --db out/ev_us.db \
    --profile us --pages 4,5,95,101
```
- **85 distinct structures**; **170 scalar observations** (85 `cl_m` rim + 85 `node_type`);
  **166 connection observations** (NORTH 45 / SOUTH 46 / WEST 38 / EAST 37). `il_m` pit scalars: 0.
- **Zero rim-value collisions** across ids; `EX5…EX29` preserved distinct from new `5…29`.
- Spot values verified vs source: struct `17` RIM `747.25 ft` → `cl_m` 227.76 m, NORTH invert
  `741.57 ft` → 226.03 m; `EX6` RIM `707.35`; `EX29` `746.85` vs new `29` `747.80`.
- Perf: page-scoped ingest ~27 s (full 127-page scan was ~30 min — detection is 3–11 s/page).
- **UK unchanged:** Copeland ingest still 175 obs / 26 conn / 2 tables; `test_accuracy` PASS.

Suites (all green): `test_profiles` (4), **`test_us_extract` (11, NEW)**, `test_phase1` (26),
`test_phase2` (14), `test_accuracy`, `test_p40`, `test_p41`, `test_p41b`, `test_p42`,
`test_p42a`, `test_p42b`, `test_p43`, `test_p5`, `test_units`.

---

## 6. Tests (`tests/test_us_extract.py` — real IDOT ingest, from raw PDF)

1. Spanning header → `RIM EL.` reaches `cl_m` (struct 17 = 747.25 ft, stored metric).
2. ≥80 structures carry a rim.
3. `node_type` captured (structure-type column not shadowed to node).
4. All four compass roles present in connections.
5. Directional invert value correct (struct 17 NORTH = 741.57 ft → connection).
6. No pit-scalar `il_m` emitted for the directional layout.
7. `EX6` rim (707.35) recovered — EX prefix not dropped.
8. `EX29` (746.85) separated from new `29` (747.80).
9. Zero rim-value id collisions.
10. Rim stored in canonical metres, not raw feet.
11. UK id-token merge is inert on a single-token cell (`S01` → one id `S01`).

---

## 7. Self-caught regression during build (disclosed)

The first `_is_continuation_header` required **every** non-empty cell to be header vocabulary.
That broke consultant3 (real UK): its subheader row `Coordinates | Depth To Soffit | Code |
Inverts | Diams Inv-soff | Manhole | Cover` contains `Manhole`/`Cover`/`Diams Inv-soff`, which
are NOT bare UK synonyms (`manhole number`, `cover level`), so the row was rejected, the header
collapsed to one row, and the **combined CL|depth split** was lost (`test_phase2` FAIL: S1
depth_m). Fixed by reverting to the legacy hint/vocab/compass rule + decimal guard. This is the
kind of finding the discipline expects; flagged here so the reviewer knows the current rule was
chosen to preserve UK, not by first principles.

---

## 8. Known scope boundaries (flags, not defects)

- **In-cell direction annotation vs column role.** Some invert cells carry their own prefix
  (`NE 741.57`, `SW 741.40`) that can differ from the column heading (`NORTH`/`WEST`). We tag the
  connection `role` by COLUMN position; the numeric VALUE (the thing reconciliation trusts) is
  exact regardless. Reconciling the in-cell compass token vs the column is deferred.
- **Section/street context is parsed-past, not stored.** Divider rows (`INDIAN TRAIL ROAD`) end
  the header and are skipped as data. On this drawing every apparent bare-number collision turned
  out to be an `EX`-twin, so per-street key-scoping was NOT needed; if a future US drawing renumbers
  per street with genuine overlap, structure keys would need the street prefix (a follow-up).
- **Single drawing.** US extraction is validated on ONE real US set. A second US drawing (ideally
  a negative / different-consultant layout) is still wanted before declaring US broadly validated,
  exactly as the UK side used three.
- **US-4/US-5 not started.** P5 still prints canonical metric with UK labels; end-to-end US
  pipeline + zero-false-green gate write-up is the next stage.

---

## 10. Response to independent review round 1 (all 3 HIGH + 2 MEDIUM addressed)

Reviewer verdict was **CHANGES REQUIRED** — parser sound, defects at the audit/integration
boundary. Every finding is fixed and covered by a new regression. Updated SHAs:

| File | SHA-1 |
|------|-------|
| `scripts/header_profiles.py` | `ca6dacf1b3127fdb6872ce5e60c1802fc03dee4c` |
| `scripts/phase2_extract.py` | `42c4a4bd468e15a5759582544e9663d691e0d24b` |
| `scripts/phase1_ingest.py` | `90a2fced0d769804143b34374bc6dbeda4156af1` |
| `tests/test_profiles.py` | `53a3257855eddd5d3d5c80c20ef3218aef84dec3` |
| `tests/test_us_extract.py` | `e58ee0a6c689039d759dbffcce5a4d071e7f0975` |

**HIGH 1 — scoped ingest masqueraded as a complete document.** A scoped run now gets a distinct
status `supported_scoped` (never plain `supported`) and a **mandatory `blocker` review issue
`scoped_ingest`** naming the requested pages and stating the unexamined pages were not looked at
— mirroring the existing `partial_document` gate, so a scoped run cannot be silently trusted or
exported as the whole schedule. `stats` now carries `pages_total` / `pages_processed` /
`page_scope`. *Test:* `test_us_extract.test_scoped_ingest_is_audited`.

**HIGH 2 — fingerprint didn't identify profile or page scope.** `_config_hash` is now built AFTER
profile selection and includes `_profile_fingerprint()` (name, length/dia factors, slope_mode,
effective `table_settings`, node/link id patterns) plus the `page_scope` (mode + requested pages).
Phase versions bumped (`phase1-0.3.0` / `phase2-0.3.0`). *Tests:* UK vs US fingerprints differ;
payload names the profile + carries `lines_strict`; changing page scope changes the fingerprint
(`test_profiles.test_config_fingerprint_identifies_profile_and_scope`).

**HIGH 3 — "storm sewer" classified as foul.** Removed the bare `sewer→foul` rule; US
`network_keywords` are now phrase-ordered (`sanitary sewer`/`sanitary`/`foul`→foul;
`storm sewer`/`storm drain`/`stormwater`/`storm`/`drain`→surface). `network_from_title` is now
**conflict-aware**: a title with both foul and surface indicators returns **None (ambiguous)**
rather than mis-tagging identity. *Tests:* `storm sewer`→surface, `sanitary sewer`→foul,
`storm drain`→surface, mixed→None (`test_profiles.test_us_network_classification`); UK unchanged.

**MEDIUM 4 — `_parse_pages` lacked validation.** Now rejects page < 1, descending ranges,
malformed ranges, non-integers, and empty selections (`ValueError`); out-of-document pages are
rejected against the real page count inside `ingest()`; the CLI turns these into a clean
`SystemExit` message (no traceback). *Test:* `test_profiles.test_page_filter_validation`.

**MEDIUM 5 — directional path assumed one id per row.** `_emit_directional_inverts` now requires
**exactly one** id token in the row; a stacked multi-id row is WITHHELD (never attaches every
directional invert to `idw[0]`). *Test:* two-id row emits nothing, single-id row still emits
(`test_us_extract.test_directional_two_id_row_withheld`).

**Scope observations (§ reviewer):** noted and retained — compass columns as connection evidence
is the intended conservative choice; the in-cell NE/SW vs column-role reconciliation and general
(non-IDOT) US support remain explicitly deferred to US-4/US-5.

**Suites after fixes:** all **14** green, incl. Copeland canary; `test_profiles` now 7 blocks,
`test_us_extract` 5 blocks (16 checks). UK ingest still `supported` / `profile=uk` / full scope.

---

## 11. Response to independent review round 2 (extraction ACCEPTED; the 1 HIGH + 2 MED + 1 LOW closed)

Round 2 accepted the extractor and confirmed four round-1 fixes; it left the scoped-ingest HIGH
**partially** closed: the status/blocker were recorded but **not enforced** — P4.1 ran on scoped
evidence without objection. That critique was correct; the round-1 packet overclaimed. This
revision makes the guarantee real by ENFORCING it, and closes the two MEDIUMs + the LOW.

New/changed files:

| File | SHA-1 | Role |
|------|-------|------|
| `scripts/evidence_gate.py` (NEW) | `66e822b4aea728b6d93acbd37994b9b66811acbd` | shared preflight `require_usable_evidence` + audited `accept_evidence` |
| `scripts/accept_evidence.py` (NEW) | `d5913bb09eb00e027868b7e1ff53f18666dd9833` | CLI to record an audited scope acceptance |
| `scripts/phase4_reconcile.py` | `6c4ee80a87d24626296d8736dc7a1dd6f8af52e2` | `build_graph` calls the preflight (the evidence→recon gateway) |
| `scripts/phase5_schedule.py` | `ac37f4ed655b9e27334eb6b353bf8550dd54bd5b` | `build_schedule` calls the preflight (export boundary) |
| `scripts/phase1_schema.sql` | `e40bcc465737f8b7ad5cd59b9f1c5f2f03193f99` | `evidence_acceptances` audit table |
| `scripts/phase1_ingest.py` | `5650859d59d735dbc969c8d5c0fdce131462e89d` | `partial_scoped` status; legacy `region` removed; wipe-list |
| `tests/test_evidence_gate.py` (NEW) | `956b3a583f676c5cacf9e10b975b1681b3f31417` | enforcement + acceptance + fingerprint-binding |
| `tests/test_us_extract.py` | `16df105bc013630e9bbe527bfc630ccaa622f645` | fixture-required env gate (skip≠pass) |

**HIGH — enforce the blocker downstream (was partial).** Added a shared fail-closed preflight
`evidence_gate.require_usable_evidence(ev_db)`, called at the TOP of `build_graph` (the single
gateway from evidence → reconciliation DB that every later stage consumes) and `build_schedule`
(export). It **raises `EvidenceIncomplete`** when `documents.status ∈ {partial, partial_scoped,
supported_scoped, unsupported_raster}` OR any open `severity='blocker'` issue exists — UNLESS an
**audited acceptance bound to this evidence's `config_hash`** is present. Acceptance is written
only by `accept_evidence(who, reason)` (CLI `scripts/accept_evidence.py`), recording
who/why/when/config-hash/status/page-scope into the new `evidence_acceptances` table; a bare
`--force` is deliberately not offered. Because acceptance is keyed on the ingest fingerprint, a
re-ingest (different scope/profile/source) invalidates it. *Tests
(`test_evidence_gate.py`):* clean full doc passes + reconciles; scoped doc is REFUSED at
reconciliation (no rec.db written); acceptance requires who+reason; after acceptance
reconciliation proceeds; the audit row records who/reason/config_hash; **re-ingesting a different
scope invalidates the stale acceptance**.

**MEDIUM — scoped+partial lost the partial dimension.** Scope and raster-completeness are now
orthogonal in the status: scoped+clean → `supported_scoped`, scoped+raster-mix → **`partial_scoped`**
(both blocker issues still raised), all-raster → `unsupported_raster` (dominant). The gate treats
all of these as incomplete.

**MEDIUM — real-PDF test silently passed when the fixture was absent.** `test_us_extract.py` now
distinguishes SKIP from PASS and honours `US_FIXTURE_REQUIRED=1`: in the authoritative job a
missing `us-idot-plans.pdf` is a **FAIL**, not a skip. The result line prints the skip count.

**LOW — legacy `region='uk'` in the payload.** Removed `region` and `table_settings` from the
static `CONFIG`; the `profile` fingerprint block is the single source of truth. The legacy config
object is now just `{'raster_word_threshold': 5}` — no contradictory audit data on a US run.

**Enforcement boundary (design note):** reconciliation is THE gateway from evidence into the
pipeline; P5 double-guards the export edge. Intermediate stages consume the reconciliation DB the
gateway produces, so a refusal at the gateway stops incomplete evidence from flowing downstream.
`check_evidence()` is also exposed for any future entry point to preflight without raising.

**Suites after fixes:** all **16** green (added `test_evidence_gate`, 13 checks), incl. Copeland
canary and the full pipeline (p40…p5) now running THROUGH the active gate on clean evidence.

---

## 12. Response to independent review round 3 (both HIGH fail-open paths + MED + LOW closed)

Round 3 accepted the architecture and confirmed the scoped bypass is closed, but found the gate
was still **fail-OPEN** in two ways: (1) it used an incomplete-status **denylist**, so `pending` /
`NULL` / unknown statuses passed; (2) acceptance was keyed on `config_hash` only, so a blocker
added AFTER acceptance was silently waived. Both are now fixed by making the gate a strict
allowlist and binding acceptance to the exact evidence STATE.

| File | SHA-1 |
|------|-------|
| `scripts/evidence_gate.py` | `0f62521332104064a64ddb57c3ba371078fe7153` |
| `scripts/phase1_schema.sql` | `c8e913ce8e297d4956361fa4a7dd9b8d99fa94c1` |
| `tests/test_evidence_gate.py` | `4a2553bf3676f9972cd570deee9761e322b7ba9f` |

**HIGH 1 — unknown/unfinished statuses passed (denylist → allowlist).** `check_evidence` is now a
strict **allowlist**: without an acceptance, the ONLY passing state is a structurally intact DB
(a `documents` row + an `ingest_runs` row **with** a config hash) whose `status == 'supported'`
with **no** blockers. Everything else — `pending`, `NULL`, missing document, missing ingest run,
misspelled/future statuses, and any `sqlite3.OperationalError` — **refuses**. Deliberate-
incompleteness states (`supported_scoped`, `partial`, `partial_scoped`, `unsupported_raster`, or a
clean status that unexpectedly carries a blocker) are the ONLY ones an acceptance can unlock;
`pending`/unknown/NULL can never be unlocked. *Tests:* clean passes; pending/NULL/unknown/missing-
doc/missing-run/supported+blocker all refuse; acceptance cannot unlock a `pending` ingest.

**HIGH 2 — old acceptance waived later blockers (state fingerprint).** Acceptance is now bound to
an immutable **evidence-state fingerprint** — `state_fingerprint()` = SHA-1 over {config hash,
ingest-run id, document sha1, status, page scope, **full sorted blocker set**}. `accept_evidence`
stores that `state_hash`; the preflight recomputes it and requires an exact match. Any added/
removed/changed blocker, a status flip, or a source swap changes the hash and invalidates the
prior acceptance. *Test:* accept a `supported_scoped`/`scoped_ingest` state, add
`new_safety_blocker`, gate now REFUSES.

**MEDIUM — acceptance now source-bound (not config-only).** The state fingerprint includes the
document `sha1`, so a changed source invalidates the acceptance **without relying on the fresh-
ingest table wipe**. *Test:* mutate `documents.sha1` in place on an accepted DB → gate refuses.

**LOW — whitespace-only audit fields rejected.** `accept_evidence` trims `who`/`reason`, requires
a non-empty `who` and a `reason` of ≥ 3 non-space chars. *Tests:* blank who, blank reason, and a
1-char reason are all rejected; a real who+reason is accepted.

**Acceptance-criteria mapping:** (1) only clean `supported` passes without acceptance — ✔;
(2) missing/pending/null/malformed/unknown refuse — ✔; (3) acceptance matches exact status +
blocker/evidence state — ✔; (4) a new blocker/status change invalidates prior acceptance — ✔;
(5) acceptance bound to document identity, not only config — ✔ (doc sha1 in fingerprint);
(6) whitespace-only audit fields rejected — ✔; (7) all UK/US + pipeline suites green — ✔.

**Suites after fixes:** all **16** green; `test_evidence_gate` now **26 checks** (adds the fail-
closed allowlist, state-fingerprint invalidation, source-binding, and audit-field cases).

---

## 13. Response to independent review round 4 (MEDIUM + hardening notes closed)

Round 4 verdict: **CONDITIONALLY ACCEPTED for the pilot, no blocking HIGH** — both former HIGH
fail-open paths confirmed closed. One MEDIUM (blocker DETAILS absent from the fingerprint) plus
three hardening observations. The MEDIUM and the two actionable hardening notes are now closed, so
the "exact state" guarantee matches the implementation.

| File | SHA-1 |
|------|-------|
| `scripts/evidence_gate.py` | `f23b3b76b959896c7a2f3b368fc659ea046012a6` |
| `tests/test_evidence_gate.py` | `132edb9d846da23e91bbc055069c0d484a85c20a` |
| `tests/test_p41.py` | `2d73192888313dd9f6efffa46ee39894e17f31ca` |
| `tests/test_p42.py` | `01dcb72538d64be9df2ffeba0da96404460eab8b` |

**MEDIUM — blocker DETAILS now participate in the fingerprint.** `state_fingerprint` used only
sorted blocker *codes*, so changing an existing blocker's meaning (same code, different detail)
left a prior acceptance valid — narrower than the packet's claim. Added `_blocker_records()`
(code + severity + **detail**, deterministically sorted); the state fingerprint hashes those
records. Changing a blocker's detail while keeping its code now invalidates acceptance. (`_blocker_codes`
is retained purely for human-facing display.) *Test:* accept a `scoped_ingest`/`'pages 4 and 5 only'`
state, change the detail to `'pages 4 through 101 now affected'`, gate now REFUSES.

**Hardening — acceptance refuses non-acceptable states (no dead audit rows).** `accept_evidence`
now rejects up front any state the gate could never honour: structurally incomplete (missing
document/sha1/ingest-run/config-hash), already-clean (no-op), or a non-acceptable status
(`pending`/unknown). *Tests:* accepting a pending / clean / no-sha1 state raises; a refused
acceptance leaves zero audit rows.

**Hardening — document identity (sha1) is now structurally required.** The clean-state allowlist
(and acceptance) now require a non-null `documents.sha1`, so evidence with no content identity
refuses even when otherwise `supported`. Real ingests always populate it; four synthetic
pipeline-test fixtures that omitted it were updated to insert a sha1.

**Hardening — tamper-evidence (noted, not claimed).** The evidence DB is mutable SQLite; the state
fingerprint detects covered state changes at preflight but is explicitly NOT a signature against
deliberate tampering. This packet does not claim tamper-evidence — the guarantee is fail-closed
preflight + audited, state-bound acceptance for a local pilot.

**Suites after fixes:** all **16** green; `test_evidence_gate` now **32 checks** (adds blocker-
detail invalidation, accept-time rejection of non-acceptable states + no-dead-row, and the sha1
identity requirement).

---

## 9. How to run

```bash
cd "C:/Users/Hamza/Downloads/client prototype/stormwater-schedule"
# US extraction (page-scoped for speed):
python scripts/phase1_ingest.py test-drawings/us-idot-plans.pdf --db out/ev_us.db \
    --profile us --pages 4,5,95,101
# A scoped ingest is GATED: reconciliation refuses it until the scope is accepted (audited).
python scripts/phase4_reconcile.py out/ev_us.db --out out/rec_us.db   # -> EvidenceIncomplete
python scripts/accept_evidence.py out/ev_us.db --who "hamza" \
    --reason "pages 4,5,95,101 are the complete storm-structure schedule"
python scripts/phase4_reconcile.py out/ev_us.db --out out/rec_us.db   # now proceeds

python tests/test_us_extract.py          # real-PDF extraction (skip≠pass; US_FIXTURE_REQUIRED=1 to force)
python tests/test_evidence_gate.py       # gate enforcement + audited acceptance
# UK canary + full suite:
python tests/test_accuracy.py            # Copeland must stay green
for t in profiles phase1 phase2 p40 p41 p41b p42 p42a p42b p43 p5 units; do \
    python tests/test_$t.py; done
```
