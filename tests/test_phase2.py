"""Phase 2 cross-family transfer tests.

Proves the generalized extractor pulls correct primary levels from THREE different
consultant layouts (Copeland / consultant2 / consultant3), not just the one it was
built on. Success = correct CL/IL/depth on known nodes + network tagging + no
silently-wrong numbers (messy cells must be non-exact, never a wrong value_num).

Run: python tests/test_phase2.py
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402

_passed = _failed = 0


def check(name, cond):
    global _passed, _failed
    if cond:
        _passed += 1; print(f"  PASS  {name}")
    else:
        _failed += 1; print(f"  FAIL  {name}")


def ingest(name):
    pdf = os.path.join(ROOT, "test-drawings", name + ".pdf")
    db = os.path.join(ROOT, "out", "_t2_" + name + ".db")
    for suf in ("", "-wal", "-shm"):
        try: os.remove(db + suf)
        except OSError: pass
    P.ingest(pdf, db)
    return sqlite3.connect(db)


def val(c, ref, field):
    r = c.execute("SELECT value_num,value_text,parse_status FROM observations "
                  "WHERE entity_ref=? AND field=?", (ref, field)).fetchone()
    return r


def test_copeland():
    print("Copeland (regression):")
    c = ingest("copeland-longsections-mh-schedule")
    check("S01 cl_m = 84.460", val(c, "S01", "cl_m")[0] == 84.46)
    check("S01 il_m = 82.800", val(c, "S01", "il_m")[0] == 82.8)
    check(">=12 pits + 11 pipes",
          c.execute("SELECT COUNT(DISTINCT entity_ref) FROM observations WHERE entity_kind='pit'").fetchone()[0] >= 12
          and c.execute("SELECT COUNT(DISTINCT entity_ref) FROM observations WHERE entity_kind='pipe'").fetchone()[0] >= 11)
    c.close()


def test_consultant2():
    print("Consultant 2 (foul+surface, spelled-out headers):")
    c = ingest("consultant2-foul-surface-schedules")
    check("MHF1.0 cl_m = 39.550", val(c, "MHF1.0", "cl_m")[0] == 39.55)
    check("MHF1.0 il_m = 38.900", val(c, "MHF1.0", "il_m")[0] == 38.9)
    check("foul network tagged",
          c.execute("SELECT COUNT(*) FROM observations WHERE source_view LIKE '%:foul'").fetchone()[0] > 0)
    check("surface network tagged",
          c.execute("SELECT COUNT(*) FROM observations WHERE source_view LIKE '%:surface'").fetchone()[0] > 0)
    check("pipe PNF1.0 length = 7.95", val(c, "PNF1.0", "length_m")[1] == "7.95")
    c.close()


def test_consultant3():
    print("Consultant 3 (Ribble Valley, nested header + combined CL|depth):")
    c = ingest("consultant3-ribblevalley-mh-schedule")
    check("nested header parsed -> S1 present", val(c, "S1", "cl_m") is not None)
    check("S1 cl_m = 252.500", val(c, "S1", "cl_m")[0] == 252.5)
    check("combined cell split -> S1 depth_m = 1.200", val(c, "S1", "depth_m")[0] == 1.2)
    check("S1 il_m = 251.150", val(c, "S1", "il_m")[0] == 251.15)
    c.close()


def test_no_silent_wrong_numbers():
    print("integrity: no exact value_num on a multi-number cell (any family):")
    ok = True
    for name in ("copeland-longsections-mh-schedule",
                 "consultant2-foul-surface-schedules",
                 "consultant3-ribblevalley-mh-schedule"):
        c = ingest(name)
        bad = c.execute(
            "SELECT COUNT(*) FROM observations WHERE parse_status='exact' "
            "AND value_raw LIKE '% %' AND value_raw GLOB '*[0-9] *[0-9]*'").fetchone()[0]
        c.close()
        ok = ok and bad == 0
    check("every 'exact' value is a single number", ok)


def test_token_geometry():
    print("provenance geometry: token_bbox lies within its cell_bbox:")
    import json
    bad = 0
    for name in ("copeland-longsections-mh-schedule",
                 "consultant2-foul-surface-schedules",
                 "consultant3-ribblevalley-mh-schedule"):
        c = ingest(name)
        for cb, tbx in c.execute(
                "SELECT cell_bbox,token_bbox FROM observations "
                "WHERE cell_bbox IS NOT NULL AND token_bbox IS NOT NULL"):
            cx0, cy0, cx1, cy1 = json.loads(cb)
            tx0, ty0, tx1, ty1 = json.loads(tbx)
            if not (tx0 >= cx0 - 1 and ty0 >= cy0 - 1 and tx1 <= cx1 + 1 and ty1 <= cy1 + 1):
                bad += 1
        c.close()
    check("every token_bbox is inside its cell_bbox", bad == 0)


if __name__ == "__main__":
    test_copeland()
    test_consultant2()
    test_consultant3()
    test_no_silent_wrong_numbers()
    test_token_geometry()
    print(f"\n{_passed} passed, {_failed} failed")
    # cleanup
    for f in os.listdir(os.path.join(ROOT, "out")):
        if f.startswith("_t2_"):
            os.remove(os.path.join(ROOT, "out", f))
    sys.exit(1 if _failed else 0)
