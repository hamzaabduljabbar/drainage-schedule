"""McHenry self-tune proof (US-6) — the first real drawing tuned end-to-end through the §9
per-drawing override mechanism instead of a code change.

The McHenry set (Des Moines Eng. Dept., us-desmoines-mchenry-park.pdf, pp.10-11) formats its
STORM tabulations unlike IDOT:
  * dotted/lettered ids (ST-A.01 structures, P-A.01 / EX-1 pipes) that the base US grammar misses;
  * a bare 'PIPE' link header, and START/END columns instead of upstream/downstream structure;
  * combined cells: the pipe START/END cell packs a structure ref AND its invert ("ST-A.01 IE=86.35'")
    and the structure 'PIPE CONNECTIONS' cell packs every connection ("P-A.01 IE(IN)=86.35'| ...").

`configs/mchenry.json` teaches the reader this layout as DATA (id grammar, synonyms, combined_cell,
connection_cell) — no core edit. This test drives the whole pipeline on the real PDF and asserts the
extraction + the two-witness cross-check, and — the point of the whole architecture — that the
override cannot manufacture a green: every HIGH value has >=2 independent agreeing witnesses, and a
genuine source disagreement is WITHHELD.

Slower than the synthetic suites (it parses a real page); still deterministic. Run:
    python tests/test_mchenry.py
"""
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P        # noqa: E402
import phase4_reconcile as R     # noqa: E402
import phase42a_scalars as A     # noqa: E402
import phase4_resolve as RS      # noqa: E402
import evidence_gate as G        # noqa: E402
import header_profiles as HP     # noqa: E402

_fail = 0
PDF = os.path.join(ROOT, "test-drawings", "us-desmoines-mchenry-park.pdf")
OVERRIDE = json.load(open(os.path.join(ROOT, "configs", "mchenry.json")))


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _fresh(db):
    for suf in ("", "-wal", "-shm", "-journal"):
        try: os.remove(db + suf)
        except OSError: pass


def _ingest():
    ev = os.path.join(ROOT, "out", "_mh_ev.db")
    _fresh(ev)
    P.ingest(PDF, ev, profile="us", pages={9, 10}, overrides=OVERRIDE)
    return ev


def test_override_extracts_where_base_cannot():
    print("the override pulls structures + pipes + split inverts the base US profile gets 0 of:")
    ev = _ingest()
    c = sqlite3.connect(ev)
    obs = c.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    conns = c.execute("SELECT COUNT(*) FROM connection_observations").fetchone()[0]
    check("observations extracted (was 0 before tuning)", obs >= 140)
    check("connection witnesses extracted", conns >= 28)
    # the combined START/END cell split for P-A.01 -> node + invert, in metres
    row = dict(c.execute("SELECT field,value_num FROM observations WHERE entity_ref='P-A.01' "
                         "AND field IN ('us_il_m','ds_il_m')").fetchall())
    check("P-A.01 us invert = 86.35 ft -> 26.3195 m", abs(row.get("us_il_m", 0) - 26.31948) < 1e-4)
    check("P-A.01 ds invert = 88.09 ft -> 26.8498 m", abs(row.get("ds_il_m", 0) - 26.84983) < 1e-4)
    nodes = {f: v for f, v in c.execute("SELECT field,value_text FROM observations "
             "WHERE entity_ref='P-A.01' AND field IN ('us_node','ds_node')")}
    check("P-A.01 start structure = ST-A.01", nodes.get("us_node") == "ST-A.01")
    check("P-A.01 end structure = ST-A.02", nodes.get("ds_node") == "ST-A.02")
    c.close()
    return ev


def test_two_witness_cross_check_and_zero_false_green(ev):
    print("full pipeline: the two-witness cross-check greens agreeing ends, WITHHOLDS conflicts:")
    G.accept_evidence(ev, "test", "pp.10-11 are the complete McHenry storm tabulation")
    rec = os.path.join(ROOT, "out", "_mh_rec.db")
    _fresh(rec)
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    stats = RS.resolve_fields(ev, rec)
    check("many ends cross-view AGREE (HIGH/green)", stats["cross_view_agreeing"] >= 20)
    check("no false green: at least one genuine disagreement WITHHELD",
          stats["observed_conflicting"] >= 1)

    rc = sqlite3.connect(rec)
    # the safety invariant: EVERY current HIGH invert resolution is backed by BOTH the pipe- and
    # manhole-schedule families — an override can widen matching but can never fabricate a green.
    green = rc.execute("SELECT id FROM field_resolutions WHERE is_current=1 AND field='invert_level_m'"
                       " AND status='cross_view_agreeing'").fetchall()
    bad = 0
    for (frid,) in green:
        fams = {sv.split(":", 1)[0]
                for (sv,) in rc.execute("SELECT source_view FROM resolution_candidates "
                                        "WHERE field_resolution_id=?", (frid,))}
        if not ({"pipeline_schedule", "manhole_schedule"} <= fams):
            bad += 1
    check("every HIGH invert has BOTH witness families (no source-less green)", bad == 0)

    # the withheld conflict is P-D.03 upstream, where the structure lists the pipe twice with a
    # 0.04 ft discrepancy (IE(IN)=91.64 vs IE(OUT)=91.68) — blank beats a bluff.
    conf = rc.execute("SELECT resolved_value_num FROM field_resolutions WHERE is_current=1 "
                      "AND status='observed_conflicting'").fetchall()
    check("every conflicting end resolves to NULL (value withheld)",
          all(v is None for (v,) in conf))
    rc.close()


def test_override_is_isolated_to_this_drawing():
    print("the override does not leak: base US/UK grammar still rejects McHenry ids:")
    HP.set_profile("us")   # base, no override
    check("base US node grammar does NOT match 'ST-A.01'",
          not HP.id_regex("manhole_schedule").match("ST-A.01"))
    HP.set_profile("us", overrides=OVERRIDE)
    check("tuned grammar DOES match 'ST-A.01'",
          bool(HP.id_regex("manhole_schedule").match("ST-A.01")))
    HP.set_profile("uk")
    check("active reset to base after run (no combined_cell leak)",
          HP.ACTIVE.combined_cell is None)


if __name__ == "__main__":
    ev = test_override_extracts_where_base_cannot()
    test_two_witness_cross_check_and_zero_false_green(ev)
    test_override_is_isolated_to_this_drawing()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
