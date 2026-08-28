# Ground-truth fixtures

Expected values for each test drawing, **manually transcribed from high-resolution
renders of the schedule tables** (not produced by the extractor), used by
`tests/test_accuracy.py` to score field-level recall / precision-on-covered /
mismatch — not just spot-checks.

> **Verification status (honest):** these were transcribed by the tool author
> (Claude) — the same party that wrote the parser — with the extractor's output
> *not* consulted during transcription, but WITHOUT a second independent checker.
> They are therefore **manually-transcribed ground truth pending independent
> verification**, not yet independent in the formal evaluation sense. A production
> benchmark needs a two-person or blinded workflow recording transcriber, checker,
> date, and the source page/cell for each value. Treat current accuracy numbers as
> a development signal, not a validated benchmark.

**Coverage is explicit** and the harness reports it (`GT entities found` vs total)
so a reviewer sees exactly how much is proven. Current coverage: **83 entities
(47 pits + 36 pipes), ~285 field checks** —

- copeland: 12 pits (full manhole schedule) + 11 pipes (full pipeline schedule,
  incl. us/ds inverts).
- consultant2: 24 manholes (foul + surface) + 25 pipes (foul + surface).
- consultant3: 11 manholes (full; no separate pipe schedule on the sheet).

Values were transcribed by reading high-resolution renders of each schedule table.
Blank = not applicable/verifiable for that field (e.g. multi-invert catchpits, or
rectangular chambers with no single diameter) and is excluded from scoring.

## Format

`pits_<family>.csv` — columns: `node,cl_m,il_m,depth_m,chamber_dia_mm`
`pipes_<family>.csv` — columns: `link,length_m,dia_mm,slope_1x`

Blank cell = not verified for that field (excluded from scoring, not counted as a
miss). A value present = the transcriber confirmed it against the drawing.

## Provenance of each fixture

- `*_copeland` — RG Parkins K39288, "SW Drainage Longitudinal Sections & Manhole
  Schedules", read from the Manhole + Pipeline schedule tables on the sheet.
- `*_consultant2` — docs.planning.org.uk foul+surface schedules.
- `*_consultant3` — Ribble Valley 18/0529 manhole schedule (nested header).
