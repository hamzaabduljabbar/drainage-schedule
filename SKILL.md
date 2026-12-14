---
name: stormwater-schedule
description: Turn a civil drainage drawing set (PDF) into a ready-to-issue stormwater pit-and-pipe schedule in Excel. Reads the plan view and the long-section data strip, extracts every pit (ID, type, surface RL, invert levels, depth) and every pipe (from-to, diameter, length, grade, material, inverts), cross-checks the two sources (two-witness rule), derives missing values from drainage physics, runs sanity checks, and writes a color-coded Excel schedule with HIGH/LOW confidence on every row plus an annotated debug PDF. Deterministic, vector-text first, vision only as a labelled fallback. Use when a user has a drainage/stormwater PDF and wants the pit schedule, pipe schedule, or a drainage takeoff.
---

# Stormwater Drainage Schedule Generator

On every civil job — subdivisions, roads, car parks, industrial pads — the drainage
is designed in the drawing (plan + long section), but the **schedule** (the pit and
pipe table issued to the contractor and council) has to be retyped from the drawing
by hand. A 40-pit job is ~40 rows × 7 columns of levels read off the sheet with a
scale rule. It is slow, error-prone, and any design revision means redoing it.

This skill reads the PDF's **vector text layer** (real tags, level annotations, the
long-section data strip), builds a SQLite database, reconciles the two independent
sources, and writes the finished Excel schedule.

## When invoked ("build the drainage schedule", "run the stormwater takeoff", "/stormwater-schedule")

This is ONE request — run the whole pipeline in order, don't stop to ask between
stages, and never make the user name a subcommand.

```
ingest → extract → reconcile → derive → excel
```

Run every stage:

```
py scripts/schedule.py all "inputs/DRAINAGE.pdf" --db out/set.db --xlsx outputs/PROJECT-drainage-schedule.xlsx
```

Or step by step (same result):

```
py scripts/schedule.py ingest    "inputs/DRAINAGE.pdf" --db out/set.db
py scripts/schedule.py extract   --db out/set.db          # plan + long-section + table extractors
py scripts/schedule.py reconcile --db out/set.db          # two-witness confidence
py scripts/schedule.py derive    --db out/set.db          # fill gaps from physics + sanity checks
py scripts/schedule.py excel     --db out/set.db --xlsx outputs/PROJECT-drainage-schedule.xlsx
```

Then report: pits found, pipes found, HIGH/LOW counts, every flagged row, and the
output path. `ingest` flags any scanned/raster page (no text layer) — those need
the vision fallback or manual entry.

## The two-witness rule (do not skip)

A civil drainage set describes the same network **twice**:

- **Plan view** — pit tags and pipe callouts floating on the layout.
- **Long section** — the data strip under the profile (`GROUND LEVEL`, `INVERT LEVEL`,
  `PIPE`, `GRADE`, `CHAINAGE`, `PIT No` rows). **This is the source of truth.**

The reconciler matches pits by ID and pipes by `(from_id, to_id)`:

| Situation | Confidence |
|---|---|
| Both sources present and agree (inverts within ±0.005 m) | **HIGH** |
| One source only | **LOW** (note which) |
| Both present but disagree | **LOW** (both values written to Notes) |
| Value not read, computed from physics | **LOW (derived)** |

Every row carries `confidence` and `notes`. Never hand over a number without its
confidence.

## What gets extracted

**Pit schedule** — Pit ID · Type · Surface RL · IL In · IL Out · Depth (m) · Source · Confidence · Notes
**Pipe schedule** — From · To · Dia (mm) · Material · Length (m) · Grade (%) · IL U/S · IL D/S · Source · Confidence · Notes

Depth, grade and missing inverts are derived when two of the related values are
known (`depth = surface_rl − min(IL)`, `grade = (IL_us − IL_ds)/length × 100`).

## Sanity checks (auto-flagged to Notes)

- Grade outside **0.5%–10%** (below self-cleansing / above scour)
- Depth **< 0.6 m** or **> 6 m**
- Diameter not a standard size (see `references/standard_sizes.md`)
- Downstream IL **higher** than upstream IL (backfall)
- Pit in the pipe schedule but missing from the pit schedule (orphan)
- Pipe with no matching upstream/downstream pit

## Region conventions

Pit-tag prefixes differ by region (AU: SEP/JP/GP/MH/HW · US: CB/DMH/JB · UK: GY/MH).
The regex library in `scripts/patterns.py` defaults to **AU**; pass `--region us`
or `--region uk` to switch, or edit the prefix set. Glossary in
`references/pit_type_glossary.md`.

## Why this beats re-reading the PDF each time

- Reading drawing *images* into the prompt is the most expensive and least reliable
  path — the model guesses levels from pixels.
- Reading the vector text is cheaper and exact where the designer typed a number.
- Querying the finished database is cheapest and deterministic.

## Outputs

- `outputs/PROJECT-drainage-schedule.xlsx` — two sheets, color-coded, summary row.
- `outputs/PROJECT-drainage-debug.pdf` — original sheets with colored boxes over
  every token the extractor consumed (spot what it missed).

## Requirements

`pip install -r requirements.txt` — pdfplumber, pypdfium2, openpyxl (sqlite3 is stdlib).
Vision fallback for ambiguous pit symbols only; the rest is non-vision.


## Labels on the drawing, new firm (scripts/callouts.py + scripts/intake.py)

When the levels are printed as labels (no schedule table) and this firm's style is new:

1. `py scripts/intake.py scan PLANS.pdf out/questions.json` - if it prints questions, ask the user
   ALL of them in one AskUserQuestion call (max 5), each showing the example line. Options:
   invert / invert-in / invert-out / rim / skip. Never answer them yourself.
2. Write their answers to out/answers.json (`{"q1": "rim", ...}`), then
   `py scripts/intake.py answer out/questions.json out/answers.json profiles/FIRM.json`.
3. `py scripts/intake.py check PLANS.pdf profiles/FIRM.json` - show the read-back of 3 structures, ask
   "is that right?". If not, redo step 1-2.
4. `py scripts/callouts.py PLANS.pdf out/ --profile profiles/FIRM.json`.
If scan prints "already readable - no questions", skip straight to step 4 without the profile.
