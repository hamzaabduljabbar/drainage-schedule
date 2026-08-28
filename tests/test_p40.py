"""P4.0 data-contract tests — connection evidence exists with provenance.

Verifies the input Phase 4 needs is now emitted structurally (not re-parsed later):
  - Copeland link-mode connections (Link/IL/Dia stacked per connecting pipe),
    including the Plot connection that resolves the S02 duplicate-invert question;
  - consultant-2 label-mode connections (IN/OUT/SL);
  - every connection row carries provenance (cell/token bbox).

Run: python tests/test_p40.py
"""
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def ingest(name):
    db = os.path.join(ROOT, "out", f"_p40_{name}.db")
    for suf in ("", "-wal", "-shm"):
        try: os.remove(db + suf)
        except OSError: pass
    P.ingest(os.path.join(ROOT, "test-drawings", name + ".pdf"), db)
    return sqlite3.connect(db), db


def test_copeland_link_mode():
    print("Copeland link-mode connections (S02 = PN1.000 / Plot / PN1.001):")
    c, db = ingest("copeland-longsections-mh-schedule")
    rows = c.execute(
        "SELECT slot_index,link_ref,invert_num,dia_num FROM connection_observations "
        "WHERE parent_pit_ref='S02' ORDER BY slot_index").fetchall()
    check("S02 has 3 connection slots", len(rows) == 3)
    check("slot0 = PN1.000 il 81.495 dia 150", rows[0] == (0, "PN1.000", 81.495, 150.0))
    check("slot1 = Plot il 81.495 (the duplicate is a PLOT drain, not a 2nd main)",
          rows[1][1] == "Plot" and abs(rows[1][2] - 81.495) < 1e-6)
    check("slot2 = PN1.001 il 81.420 dia 225", rows[2] == (2, "PN1.001", 81.42, 225.0))
    # this is the two-witness link: connection il must match the pipe schedule's end
    ds = c.execute("SELECT value_num FROM observations WHERE entity_ref='PN1.000' AND field='ds_il_m'").fetchone()[0]
    check("PN1.000 connection il == pipe-schedule ds_il (two witnesses agree)",
          abs(rows[0][2] - ds) < 1e-6)
    c.close(); os.remove(db)


def test_consultant2_label_mode():
    print("Consultant-2 label-mode connections (IN/OUT/SL):")
    c, db = ingest("consultant2-foul-surface-schedules")
    roles = dict(c.execute("SELECT role,COUNT(*) FROM connection_observations GROUP BY role"))
    check("IN/OUT/SL roles were parsed", roles.get("IN", 0) > 0 and roles.get("OUT", 0) > 0)
    ex = c.execute("SELECT role,invert_num FROM connection_observations "
                   "WHERE parent_pit_ref='MHS1.3' ORDER BY slot_index").fetchall()
    check("MHS1.3 has IN=37.530 OUT=37.530 SL=36.930",
          any(r == ("IN", 37.53) for r in ex) and any(r == ("OUT", 37.53) for r in ex)
          and any(r == ("SL", 36.93) for r in ex))
    c.close(); os.remove(db)


def test_provenance():
    print("connection evidence carries provenance:")
    c, db = ingest("copeland-longsections-mh-schedule")
    bad = 0
    for cb, tb in c.execute("SELECT cell_bbox,token_bbox FROM connection_observations"):
        if not cb or not tb:
            bad += 1; continue
        cx0, cy0, cx1, cy1 = json.loads(cb)
        tx0, ty0, tx1, ty1 = json.loads(tb)
        if not (tx0 >= cx0 - 1 and tx1 <= cx1 + 1 and ty0 >= cy0 - 1 and ty1 <= cy1 + 1):
            bad += 1
    check("every connection has cell+token bbox, token inside cell", bad == 0)
    c.close(); os.remove(db)


if __name__ == "__main__":
    test_copeland_link_mode()
    test_consultant2_label_mode()
    test_provenance()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
