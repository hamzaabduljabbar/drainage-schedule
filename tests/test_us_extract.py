"""US extraction tests — end-to-end ingest of a real US structure schedule (IDOT plans).

Proves the US profile pulls correct data off an actual US drainage schedule with a layout the
UK drawings never exercise: a multi-row SPANNING header (title / group labels / NORTH-WEST-
SOUTH-EAST sub-band / RIM EL.), per-direction inverts, bare-numeric + 'EX N' structure ids,
and feet->metre conversion. Success = correct rim/invert VALUES, per-direction connection
evidence, EX-vs-new identity kept distinct, and zero id collisions — never a silently-wrong
value.

Requires test-drawings/us-idot-plans.pdf (a real Illinois DOT plan set, schedule on pp.4-5).
Run: python tests/test_us_extract.py
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import header_profiles as HP  # noqa: E402

_passed = _failed = _skipped = 0
PDF = os.path.join(ROOT, "test-drawings", "us-idot-plans.pdf")
FT = 0.3048
# In the authoritative review/CI job set US_FIXTURE_REQUIRED=1: a missing real PDF then FAILS
# rather than silently skipping, so a green run cannot hide un-run real-PDF assertions.
FIXTURE_REQUIRED = bool(os.environ.get("US_FIXTURE_REQUIRED"))


def check(name, cond):
    global _passed, _failed
    if cond:
        _passed += 1; print(f"  PASS  {name}")
    else:
        _failed += 1; print(f"  FAIL  {name}")


def missing_fixture(where):
    """Handle an absent real PDF: hard FAIL when required, else an explicit SKIP (not a pass)."""
    global _failed, _skipped
    if FIXTURE_REQUIRED:
        _failed += 1
        print(f"  FAIL  {where}: required fixture us-idot-plans.pdf is missing "
              "(US_FIXTURE_REQUIRED=1)")
    else:
        _skipped += 1
        print(f"  SKIP  {where}: us-idot-plans.pdf not present "
              "(set US_FIXTURE_REQUIRED=1 to make this a failure)")


def _close(a, b, tol=1e-4):
    return a is not None and abs(a - b) <= tol


def ingest_us():
    db = os.path.join(ROOT, "out", "_tus_idot.db")
    for suf in ("", "-wal", "-shm", "-journal"):
        try: os.remove(db + suf)
        except OSError: pass
    # scope to the schedule pages so the test is fast (full 127pg scan is minutes)
    P.ingest(PDF, db, profile="us", pages={3, 4, 94, 100})
    return sqlite3.connect(db)


def scalar(c, ref, field):
    r = c.execute("SELECT value_raw, value_num FROM observations "
                  "WHERE entity_ref=? AND field=?", (ref, field)).fetchone()
    return r


def test_idot():
    if not os.path.exists(PDF):
        missing_fixture("test_idot")
        return
    print("US IDOT structure schedule (spanning header + directional inverts + EX ids):")
    c = ingest_us()

    # --- spanning header: RIM EL. (row 3) reached cl_m; structure type mapped ---
    rim = scalar(c, "17", "cl_m")
    check("struct 17 RIM 747.25 ft -> cl_m", rim is not None and rim[0] == "747.25"
          and _close(rim[1], 747.25 * FT))
    check(">=80 structures have a rim (cl_m)",
          c.execute("SELECT COUNT(*) FROM observations WHERE field='cl_m'").fetchone()[0] >= 80)
    check("structure type captured (node_type, not shadowed to node)",
          c.execute("SELECT COUNT(*) FROM observations WHERE field='node_type'").fetchone()[0] >= 80)

    # --- directional inverts land as connection evidence with a compass role ---
    roles = dict(c.execute("SELECT role, COUNT(*) FROM connection_observations GROUP BY role"))
    check("all four compass roles present",
          all(r in roles for r in ("NORTH", "SOUTH", "EAST", "WEST")))
    n17 = c.execute("SELECT invert_raw, invert_num FROM connection_observations "
                    "WHERE parent_pit_ref='17' AND role='NORTH'").fetchone()
    check("struct 17 NORTH invert 741.57 ft -> connection", n17 is not None
          and n17[0] == "741.57" and _close(n17[1], 741.57 * FT))

    # --- directional layout must NOT also emit a lone pit-scalar invert ---
    check("no pit-scalar il_m emitted for a directional schedule",
          c.execute("SELECT COUNT(*) FROM observations WHERE field='il_m'").fetchone()[0] == 0)

    # --- 'EX N' existing-structure ids kept distinct from the new N (no collision) ---
    ex6 = scalar(c, "EX6", "cl_m")
    check("EX6 RIM 707.35 recovered (EX prefix not dropped)",
          ex6 is not None and ex6[0] == "707.35")
    ex29, new29 = scalar(c, "EX29", "cl_m"), scalar(c, "29", "cl_m")
    check("EX29 (746.85) separated from new 29 (747.80)",
          ex29 is not None and ex29[0] == "746.85"
          and new29 is not None and new29[0] == "747.80")

    # --- zero-false-identity: every structure has exactly one rim (no merged keys) ---
    collisions = c.execute(
        "SELECT COUNT(*) FROM (SELECT entity_ref FROM observations WHERE field='cl_m' "
        "GROUP BY entity_ref HAVING COUNT(*) > 1)").fetchone()[0]
    check("no rim-value collisions across structure ids", collisions == 0)

    # --- evidence DB read-only after ingest is covered elsewhere; here assert values metric ---
    check("rim stored in metres (canonical), not raw feet",
          _close(scalar(c, "17", "cl_m")[1], 747.25 * FT))
    c.close()


def test_scoped_ingest_is_audited():
    """A page-scoped ingest must be visibly incomplete, not masquerade as a full document."""
    if not os.path.exists(PDF):
        missing_fixture("test_scoped_ingest_is_audited")
        return
    print("scoped ingest audit (review findings 1 & 2):")
    c = ingest_us()
    check("document status = supported_scoped (not plain 'supported')",
          c.execute("SELECT status FROM documents").fetchone()[0] == "supported_scoped")
    check("blocker review issue 'scoped_ingest' raised",
          c.execute("SELECT COUNT(*) FROM review_issues WHERE severity='blocker' "
                    "AND code='scoped_ingest'").fetchone()[0] == 1)
    import json
    cfg = json.loads(c.execute("SELECT value FROM run_meta WHERE key='config'").fetchone()[0])
    check("config fingerprint names the US profile", cfg["profile"]["name"] == "us")
    check("config fingerprint records the requested page scope",
          cfg["page_scope"]["requested_pages_1indexed"] == [4, 5, 95, 101])
    check("stats record processed vs total pages",
          c.execute("SELECT n_pages FROM documents").fetchone()[0] == 127)
    c.close()


def test_directional_two_id_row_withheld():
    """A directional row carrying TWO structure ids must WITHHOLD (never attach both inverts to
    the first id). Single-id rows still emit (positive control). (review finding 5)"""
    print("directional stacked-id safety (review finding 5):")
    import phase1_ingest as PI
    import phase2_extract as PE
    HP.set_profile("us")
    id_re = HP.id_regex("manhole_schedule")
    db = os.path.join(ROOT, "out", "_tus_dir.db")
    for suf in ("", "-wal", "-shm", "-journal"):
        try: os.remove(db + suf)
        except OSError: pass
    conn = PI.init_db(db)
    cur = conn.cursor()

    class Row:
        def __init__(self, cells): self.cells = cells

    # id cell = col 0 bbox [0..20]; invert cell = col 1 bbox [20..40]
    id_cell, inv_cell = [0, 0, 20, 100], [20, 0, 40, 100]
    dir_cols = {1: "NORTH"}

    def word(t, x0, top): return {"text": t, "x0": x0, "x1": x0 + 8, "top": top, "bottom": top + 8}

    # TWO ids stacked on separate lines in the id cell -> must withhold
    two = Row([id_cell, inv_cell])
    words_two = [word("1", 2, 0), word("2", 2, 30), word("700.00", 22, 0)]
    PE._emit_directional_inverts(cur, None, None, 0, dir_cols, [two], words_two, id_re, "x")
    n_two = cur.execute("SELECT COUNT(*) FROM connection_observations").fetchone()[0]
    check("two-id directional row emits NOTHING (withheld)", n_two == 0)

    # ONE id -> emits its NORTH invert (positive control)
    one = Row([id_cell, inv_cell])
    words_one = [word("5", 2, 0), word("701.00", 22, 0)]
    PE._emit_directional_inverts(cur, None, None, 0, dir_cols, [one], words_one, id_re, "x")
    n_one = cur.execute("SELECT COUNT(*) FROM connection_observations "
                        "WHERE parent_pit_ref='5'").fetchone()[0]
    check("single-id directional row emits its invert", n_one == 1)
    conn.close()


def test_uk_id_merge_unchanged():
    """The same-line id-token merge must leave a UK single-token id cell identical."""
    print("UK id-token merge is inert (single-token cells):")
    import phase2_extract as PE
    HP.set_profile("uk")
    id_re = HP.id_regex("manhole_schedule")
    # a UK id cell: one token 'S01' on its own line -> unchanged
    words = [{"text": "S01", "x0": 0, "x1": 10, "top": 0, "bottom": 8}]
    merged = PE._merge_id_tokens([-1, -1, 20, 10], words, id_re)
    check("single UK token 'S01' -> one id 'S01'",
          len(merged) == 1 and merged[0]["text"] == "S01")
    HP.set_profile("uk")


if __name__ == "__main__":
    test_idot()
    test_scoped_ingest_is_audited()
    test_directional_two_id_row_withheld()
    test_uk_id_merge_unchanged()
    print(f"\nRESULT: {'PASS' if _failed == 0 else 'FAIL'} "
          f"({_failed} failed, {_skipped} skipped)")
    sys.exit(1 if _failed else 0)
