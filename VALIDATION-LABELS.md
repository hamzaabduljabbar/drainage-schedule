# Label reader validation (US plan/profile sheets)

`scripts/callouts.py` reads drainage levels printed as **labels on the drawing** (rim, sump,
inverts with size and direction, pipe length/size/slope). Most US Civil 3D storm sets are
drawn this way rather than with a schedule table. Measured December 2026 on public bid
drawings. Nothing here was tuned on a drawing after its numbers were recorded, except the
fixes listed at the bottom, which were found on these drawings and are re-measured.

## How a value becomes green

- **Green (checked):** the same value is printed on 2 or more views (plan, profile, detail).
- **Amber:** printed once. Shown, not cross-checked.
- **Withheld:** views print different values. Blank and listed in Issues.
- **Pipe ends (blue, inferred):** a pipe label is linked to two structures only when exactly
  one upstream OUT / downstream IN pair fits the printed length, slope, size and direction
  inside the printed rounding. If two labels fit the same pair, neither is linked. The
  distance between the two structures from their printed station/offset is a second check,
  shown per pipe (agrees / differs / n/a).

## Results

| Drawing set (public) | Label style | Structures | Pipe labels | Pipes linked | Station / drawing-position check on linked pipes | Levels green / amber / withheld |
|---|---|---|---|---|---|---|
| Ogden UT, Childs Ave storm | Civil 3D | 8 | 7 | 7 | 7 agree / 4 agree | 22 / 3 / 0 |
| Ogden UT, Detention to 1100 N storm | Civil 3D | 23 | 20 | 16 | 14 agree, 1 differs, 1 n/a / 4 agree | 47 / 13 / 0 |
| Minnehaha Creek WD, York Ave (MN) 90% plans | MnDOT style | 53 | 36 | 7 (was 6) | no stations / all 7 agree | 41 / 95 / some |
| Peoria IL, 2025 storm sewer repairs | "INV ELEVATION =", pipes as "43 L.F. OF 15\" CMP" | 30 | 12 | 8 traced (was 0) | traced length by scale bar agrees on all 8 | 2 / 61 / 0 |
| Tampa FL, 25-C-00020 | mixed notes | 4 | 0 | - | - | 0 / 13 / 0 |

Second batch (Dec 8), searched for as "Civil 3D storm plan and profile", read unchanged
except two label styles added (size before INV with bracketed direction; INV IN (N) with no "="):

| Drawing set (public) | What it really is | Structures | Pipes linked | Result |
|---|---|---|---|---|
| Haverhill MA, revised plan/profile | 1 sheet, storm + sanitary, slope as "S=0.0032", no lengths | 5 | 0 | levels read, each printed once; 2 unnamed structure labels skipped |
| Cortlandt NY, Quarry Acres retrofit | small retrofit, pipe labels without length | 2 | 0 | one note line misread as a structure name |
| Raleigh NC, ASR-0049-2023 | site plan, pipes labelled "18\" RCP" only | 6 | 0 | same generic name on 6 sheets kept apart (not proven the same) |
| Fayetteville NC, Lyon/Ivy addendum 3 | addendum, mostly sanitary survey | 13 | 0 | levels read once each |
| Riceboro GA, AD6 drainage | survey of existing inlets, size/direction on its own line | 83 | 0 | levels read once each |
| Newberry SC, NPS site | building site, mostly sanitary | 4 | 0 of 2 | - |

None of these is a full storm plan-and-profile set where each structure is labelled on
two views and pipes carry length + slope, so they show reading, not cross-checking. No crash,
no false green, no HIGH issue on any of them. Placerville CA, Taos NM, Salt Lake City and
GDOT links returned web pages, not PDFs.

Third batch (Dec 8): complete plan sets pulled from the Ogden City bid document center.

| Drawing set (public, ogdencity.gov) | Structures | Pipes linked | Station check | Levels green / amber / withheld | Issues left after fixes |
|---|---|---|---|---|---|
| 28th St Utility Improvements (2024) | 13 | 7 of 9 | 7 of 7 agree | 36 / 4 / 0 | 2 pipes whose far end is not labelled on these sheets; 1 shallow cover (60" MH, 1.38 ft over a 15" inlet). All real. |
| East Central Ogden stormwater (2026) | 0 | - | - | - | green-infrastructure job: levels written as notes ("PIPE INVERT: 73.2"), not structure labels |
| 3300 S Storm Retention (2024) | 0 | - | - | - | no INV/RIM text on the sheets |
| 20th St & Valley Dr (2025) | 1 | - | - | - | roadway job |

First run on 28th St raised 3 false alarms, all fixed and re-measured:
12. 'EX 12" SWR' (a pipe description used as a label heading) merged two different existing
    manholes -> false "labels disagree". A pipe size no longer counts as an ID number.
13. Sheets with no scale bar fell back to the written 1"=20', which is half true on a half-size
    PDF -> false "drawn length differs". The written scale is no longer used; no bar = no
    length check.
14. 4X6 COMBO BOX (curb inlet) flagged for shallow cover -> now treated as an inlet (LOW note).

Not usable for this reader (recorded so nobody re-tries them blind):
- Ogden 23rd St / Kiesel: roadway job, no storm levels.
- Hampton Coliseum: 84 sheets, no storm levels in the text layer.
- IDOT, Des Moines: schedule tables, read by the table pipeline instead (see US-VALIDATION.md).
- Ogden 3300 S: contract book, no plan sheets.

## Planted-error test

`tests/test_callouts.py` plants one error at a time into the Childs Ave labels: rim typo on
one view, invert typo on one view, invert typo on every view, wrong slope label, outlet set
above an inlet, negative slope, sump above invert, station typo. Every planted error is
caught, and no planted wrong value is ever shown green. 25 of 25 checks pass (16 planted errors on the real sheet, 6 synthetic drawing-position cases, 3 trace cases).

## The one linked pipe where the station check differs

Ogden 1100 N, 76.36' of 30" @ 2.58%, MH10 -> MH9. The inverts give exactly 2.58%. The two
manholes sit on different alignments (1100 N and the 605 line), so station distance does
not apply. Shown as "differs: check" in the workbook.

## What it does not do yet

- York Ave links only 7 of 36 pipes (6 before the Dec 8 changes). Most of the rest connect to structures that are
  labelled on other sheets in a different way, or are existing pipes without both ends
  labelled. They are listed as "Pipe not matched", never guessed.
- Tampa has no pipe labels at all, so its pipes cannot be linked. Peoria pipes are linked by
  tracing; 2 of the 8 have inverts that cannot show flow direction, so their ends are listed
  without up/down.
- Cover is measured at the structure (rim - invert - pipe size), not along the pipe.
- Scanned sheets are not read.

## Fixes made during this validation (each re-measured above)

1. Two different same-size pipes at one structure (no IN/OUT, no direction) were treated as
   one pipe printed two ways -> false "views disagree". Now kept separate.
2. Generic names ("EX MH") merged different structures. Now split by station, or kept
   apart when nothing proves they are the same structure.
3. Coordinate lines ("E: 1512005.19") were taken as names. Now skipped.
4. Elevation notes ("INFILTRATION CUTOUTS INV = 866.00") were read as structures. A label
   now needs a rim or a sized invert, and note-like names are rejected.
5. 0% storage pipes were called back-falls. Now "flat pipe" (medium); negative = back-fall.
6. Profiles that omit the pipe size split one invert in two. Now merged into the sized one.
7. Two pipe labels fitting the same structure pair were both linked. Now neither is.
8. Inverts printed without a pipe size never matched a sized pipe label. Now they can, but
   only if the drawing position or station distance confirms the pair (numbers alone are too
   weak with a size missing).
9. Drawing position (Dec 8): each label's leader line is followed to where it points. A pipe
   label must sit between its two structures. Used only to choose between pairs the numbers
   already allow, never to link on its own. A label far off the line (another view on the same
   sheet) counts as no check, not as "differs". On the 31 linked pipes across 3 sets it agrees
   on 14 and contradicts none. Synthetic tests: 22 of 22 checks pass.

10. Drawn-pipe tracing (Dec 8, `scripts/pipetrace.py`). From where a pipe label's leader
    lands, the drawn pipe is followed dash to dash (stroked lines or filled dashes, same style,
    no turns over 60 degrees) until it reaches a structure at each end. Length is measured
    with the sheet's graphic scale bar (the written 1"=20' was wrong on Peoria's half-size
    sheets; the bar shrinks with the sheet). A trace links a pipe only when the label prints
    no slope, or picks between pairs the numbers already allow, and only when the traced
    length agrees with the printed length within 10% + 12 ft. On busy Civil 3D sheets
    (Ogden) the tracer sometimes runs past a structure, so there a trace never overrules or
    flags a link; it is a note only. Proof image: out/val/peoria-7422/trace-proof-sheet7.png.
11. Leaders: only dark stroked lines count (aerial photos and grey existing linework were
    posing as leaders), tight 3 pt first, 6 pt only if nothing is found.

Tests: 25 of 25 pass (16 planted errors, 6 drawing-position cases, 3 trace cases on the real
Peoria sheet including a planted wrong length).

## Still not solved

- Tampa: no pipe labels at all.
- Peoria: 4 of 12 pipes not linked (2 drawn lengths far from the label, 2 traces did not
  reach a structure at both ends). All listed in Issues.
- York: many structures have no single clear leader, so most of its short connector pipes
  stay unlinked.
