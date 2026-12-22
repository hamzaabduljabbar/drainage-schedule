---
name: drainage-schedule
description: Turn a civil drainage drawing (PDF) into a colour-coded, checked drainage schedule in Excel. Reads every manhole and pipe (rim or cover level, inverts, size, length, slope), compares each level with a second place in the same drawing, leaves it blank when the drawing disagrees with itself, and lists the problems it finds. Works on UK and US drawings, with schedule tables or with levels printed as labels. Use when a user has a stormwater or sewer drainage PDF and wants a manhole schedule, a pipe schedule, or the levels checked.
---

# Drainage schedule

The scripts read the exact text in the PDF. Never read levels off an image, and never fill in a level yourself.

Run everything from the repo folder (the one with `scripts/`). If only this file was installed as a skill, find the cloned
`drainage-schedule` repo first; if it isn't on this machine, ask the user before cloning https://github.com/hamzaabduljabbar/drainage-schedule.

First time only: `pip install pdfplumber pypdfium2 pymupdf openpyxl pillow`. On Windows use `py` if `python` isn't found.

## 1. Pick the route

Open the PDF and see how the levels are printed.

- **Labels on the drawing** (`RIM:4307.33`, `INV OUT:4304.03 15" ...` beside each manhole): route A. Most US Civil 3D sets.
- **Tables** (a manhole schedule and/or a pipe schedule): route B. Most UK sets, some US sets.
- **No selectable text** (a scan): stop and tell the user it can't be read.

Not sure? Run route A. If it reports 0 structures, use route B.

## 2A. Labels on the drawing

```
python scripts/callouts.py "inputs/DRAWING.pdf" out/PROJECT
```

Options: `--pages 3,4`, `--min-cover 2.0` (feet), `--profile profiles/FIRM.json`.
Writes `drainage-check.xlsx`, `dashboard.html` and `result.json` in that folder.

If levels you can see on the drawing were not read, this firm's label style is new:

1. `python scripts/intake.py scan "inputs/DRAWING.pdf" out/questions.json`. Ask the user all its questions in one go (max 5), each with its
   example line. Choices: invert / invert-in / invert-out / rim / skip. Never answer them yourself.
2. Write the answers to `out/answers.json` (`{"q1": "rim", ...}`), then
   `python scripts/intake.py answer out/questions.json out/answers.json profiles/FIRM.json` (create the `profiles` folder first).
3. `python scripts/intake.py check "inputs/DRAWING.pdf" profiles/FIRM.json`. Show the user the 3 structures it read back and ask if they're right.
   If not, repeat steps 1 and 2.
4. Run `callouts.py` again with `--profile profiles/FIRM.json`.

## 2B. Tables

Run in this order. Use a new pair of `.db` names for each drawing.

```
python scripts/phase1_ingest.py    "inputs/DRAWING.pdf" --db out/PROJECT-ev.db
python scripts/phase4_reconcile.py out/PROJECT-ev.db --out   out/PROJECT-rec.db
python scripts/phase42a_scalars.py out/PROJECT-ev.db --recon out/PROJECT-rec.db
python scripts/phase4_resolve.py   out/PROJECT-ev.db --recon out/PROJECT-rec.db
python scripts/phase43_derive.py   out/PROJECT-ev.db --recon out/PROJECT-rec.db
python scripts/phase5_schedule.py  out/PROJECT-ev.db --recon out/PROJECT-rec.db --out outputs/PROJECT-drainage-schedule.xlsx
```

- **US drawing:** add `--profile us` to the first command.
- **Only some pages have the schedules:** add `--pages 10,11` to the first command. Then confirm with the user that those pages hold the whole
  schedule, and record it before the second command:
  `python scripts/accept_evidence.py out/PROJECT-ev.db --who "NAME" --reason "pages 10-11 are the whole schedule"`.
- **New table layout** (0 pipes or 0 manholes read): write a small settings file for that firm's IDs, column names and cell format, using
  `configs/mchenry.json` as the example, and add `--profile-override @configs/FIRM.json` to the first command. Never change the scripts to fit one drawing.

## 3. What the colours mean

| Colour | Meaning |
|---|---|
| Green | Two places in the drawing print the same value |
| Amber | Printed once, nothing to compare it with |
| Blank / red | The places disagree, so the value is withheld |
| Blue | Worked out from other values, not printed |

Green means the drawing agrees with itself, not that the design is right. Answers and settings files only tell the tool where to look; they never
make a value green.

## 4. Report back

Tell the user: how many structures and pipes were read, how many levels are green / amber / blank, every HIGH issue in full, which pipes couldn't
be linked, and where the files are. Say that an engineer has to review it before use.
