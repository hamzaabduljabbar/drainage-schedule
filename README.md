# Drainage PDF → Colour-coded Excel Schedule (beta)

> **Beta.** Works on the drawings listed below; it has not yet been validated on a wide set of consultants' layouts. A new layout may need a profile override, and every output should be checked before use. Feedback and failing drawings welcome.

Drop in a **civil drainage PDF** (stormwater or sanitary sewer drawings — the manhole/structure schedule + pipe schedule sheets) and get back a **colour-coded Excel schedule** where every rim, invert, length, slope, and diameter is either **cross-verified against a second source in the drawing, or honestly left blank**.

It never prints a confident-wrong number. That's the whole product.

> Built by [Hamza Jabbar](https://thehamzajabbar.com)

---

## Who this is for

Civil engineers, drainage estimators, contractors, and reviewers — anyone who's been handed a drainage set and has to type all those rim/invert/pipe numbers into a schedule by hand. Built for **UK** drawings (mm + metres + 1:X gradient); tested on 3 UK consultants' layouts. **US** drawings (ft + inches + percent slope) tested on 2 public sets so far.

---

## What makes this different

A drainage set describes the same network **twice**: once in the **structure schedule** ("manhole ST-A.01, rim 89.53', invert of pipe P-A.01 going in = 86.35'") and once in the **pipe schedule** ("pipe P-A.01 starts at ST-A.01, invert there = 86.35'"). This tool reads both, cross-checks every number, and colour-codes the result:

| What happened | How it shows up |
|---|---|
| Both sources agree | **GREEN** — HIGH confidence, trust it |
| Only one source has it | **AMBER** — verify (flagged in Notes) |
| The two sources disagree | **BLANK** — refuses to guess (flagged) |
| Not printed, calculated from physics | **BLUE** — DERIVED (fall from slope, etc.) |

Estimators currently do this cross-check in their heads while typing. Mistakes here cost real money. This tool refuses to guess.

---

## How to use it (the easy way — no coding)

You need [**Claude Code**](https://claude.com/product/claude-code) installed. That's it.

**1. Clone this repo** (one-time)
Open Claude Code and say:
> *Clone https://github.com/hamzaabduljabbar/drainage-schedule into my home folder.*

**2. Install it as a slash command** (one-time — works from ANY Claude session)
Ask Claude:
> *Install the drainage-schedule skill: copy `SKILL.md` from the cloned repo to `~/.claude/skills/drainage-schedule/SKILL.md`.*

Now `/drainage-schedule` works from any Claude session on your machine.

**3. Run it — from any session, forever after**
Put a drainage PDF in `inputs/`, then in any Claude session type:
> `/drainage-schedule`

Or just describe what you want:
> *Read my drainage PDF and produce the schedule.*

Claude runs the pipeline and lands a formatted Excel workbook in `outputs/`. Open it. Done.

**No re-cloning, no cd-ing around. Once installed, it's a slash command.**

---

## What you get

A single Excel workbook with these sheets, colour-coded throughout:

- **Manhole / Structure Schedule** — every structure with its rim elevation, invert(s), depth, chamber size, type.
- **Pipe Schedule** — every pipe with its diameter, length, slope, and upstream/downstream inverts.
- **Connections** — every pipe-to-structure connection witnessed on the drawing.
- **Run Summary** — count of HIGH / AMBER / BLANK / DERIVED, and any conflicts flagged for review.
- **Legend** — colour key so anyone opening it knows what green/amber/blank means.

Every green number in there was checked against a second source in the same drawing. Every blank is a spot the drawing itself doesn't agree on, or doesn't say — verify manually.

---

## Handles new consultants automatically

Every civil consultant lays out their schedules differently — different id styles (`S01`, `MH15`, `ST-A.01`, `EX-6`, or just `17`), different column names (`Cover Level` vs `Rim Elevation`), different ways of packing values into cells. This tool **auto-tunes** to a new layout:

1. You point it at the new drawing.
2. It reads the schedule, sees the id style + column names + cell format.
3. It writes a tiny config file describing that consultant's layout.
4. Re-runs, and produces the Excel — with the same green/amber/blank guarantee.

Because the safety guarantee (never print a wrong number) lives in the backend and can't be turned off, a bad auto-tune can only ever produce **more blanks** — never a wrong green. That's why it's safe to let it self-adjust.

**Real proof:** a Des Moines consultant drawing (McHenry Park) that this tool couldn't read yesterday now produces a full schedule with **22 cross-verified green inverts**, **5 amber**, and **1 conservatively blanked** (where the drawing itself lists the pipe twice with different inverts — a real error in the source). No code was changed to make that happen; only a config was written.

---

## What you need in the drawing

**A vector PDF** — the drainage drawing exported from CAD, not a scan-of-a-scan. If you can select/copy text in a normal PDF reader, you're good. A pure scanned image can't be read by any text-based tool.

Ideal drawings contain **both** a structure schedule and a pipe schedule (that's how the cross-check gets its two witnesses). If your drawing only has one, that's still fine — you just get more amber and fewer greens (single-witness, flagged for verification).

---

## No schedule table? Labels on the drawing work too

Most US Civil 3D storm sets don't have a schedule table. Every manhole is labelled on the plan and again on the profile (`RIM:4292.99`, `INV IN:4288.63 15" RCP N`), and every pipe has its own label (`30.86' of 15" RCP @ 0.44%`). For these sets run:

```
python scripts/callouts.py PLANS.pdf out/myjob        # --min-cover 2.0 (ft) to change the cover limit
```

You get `drainage-check.xlsx` (Issues, Structures, Pipes, Legend), `dashboard.html` (one offline file with a drawing crop for every structure) and `result.json`.

- **Green:** the same value is printed on 2+ views. **Amber:** printed once. **Withheld:** the views disagree.
- **Pipes are tied to their two manholes** only when exactly one pair of inverts fits the printed length, slope, size and direction. The distance between the manholes (from their station/offset) is a second check.
- **Issue list:** views that disagree, outlet set above an inlet, back-falls and flat pipes, sump above invert, shallow cover, pipes whose ends don't fit, missing levels.

Tested on 5 public US sets (Ogden UT ×2, York Ave MN, Peoria IL, Tampa FL); every planted error in the test drawing was caught, none shown green. Full numbers and limits: [VALIDATION-LABELS.md](VALIDATION-LABELS.md).

---


### New firm, new label style? It asks first

Every firm writes levels differently: `INV IN (N) = 104.52`, `IE=104.52'`, `FL OUT S = 102.95`, `TOP OF CASTING 108.40`.
Common formats are built in. When a set uses one it can't read, it scans first and asks up to 5 questions, each with a real line from your drawing:

> 24 lines on this set look like "FL OUT S = 102.95" and I can't read them yet. What is the number? (invert / invert-in / invert-out / rim / skip)

Your answers become a small style file for that firm, reused on their next set. Then it reads back 3 structures so you can confirm.

```bash
python scripts/intake.py scan   PLANS.pdf questions.json
python scripts/intake.py answer questions.json answers.json style.json
python scripts/intake.py check  PLANS.pdf style.json
python scripts/callouts.py PLANS.pdf out/ --profile style.json
```

Answers only teach it where a level is written. Green still needs two places in the drawing to agree, and a mixed-up answer (rim read as invert) is flagged HIGH as "Invert above rim". Tested in `tests/test_intake.py`.

## Checking plans against a bid tab

That is a separate tool: **[plans-vs-bid](https://github.com/hamzaabduljabbar/plans-vs-bid)** (every bid line checked against the drawings and the contract).

---

## Real example — the tool proving itself

Ran on two entirely different drawings from different countries and different consultants:

| Drawing | Country | Result |
|---|---|---|
| Copeland (UK, industrial) | UK | 21 HIGH / 1 AMBER / 0 CONFLICT — signed-off benchmark |
| IDOT plans (US, Illinois DOT) | US | 85 structures, 166 connections extracted, every rim exact to the source |
| McHenry Park (US, Des Moines) | US | 143 observations, **22 GREEN inverts cross-verified, 1 BLANK on a real drawing contradiction** |

Every green number in every one of those workbooks was verified twice, from two independent places in the drawing.

---

## For the technical crowd

If you'd rather run the scripts yourself:

```bash
pip install pdfplumber pypdfium2 pymupdf openpyxl pillow
# UK drawing:
python scripts/phase1_ingest.py  drawing.pdf --db out/ev.db
python scripts/phase4_reconcile.py out/ev.db --out out/rec.db
python scripts/phase42a_scalars.py out/ev.db --recon out/rec.db
python scripts/phase4_resolve.py   out/ev.db --recon out/rec.db
python scripts/phase43_derive.py   out/ev.db --recon out/rec.db
python scripts/phase5_schedule.py  out/ev.db --recon out/rec.db --out schedule.xlsx
```

US drawing: add `--profile us --pages <schedule-pages>` to `phase1_ingest`, then run `accept_evidence.py` before the reconcile step. New consultant layout: add `--profile-override @configs/<yourname>.json`.

Full architecture, safety model (zero-false-green gate, evidence acceptance), and the self-tuning override layer are documented in [HANDOFF.md](HANDOFF.md) and [SKILL.md](SKILL.md).

---

## License

MIT. Client drawings and any generated output are yours — nothing in this repo owns them.
