"""US-5 reconciliation-identity + artifact-integrity regressions (US-4/5 review round 1).

Covers, on compact SYNTHETIC US evidence (fast, deterministic):
  * bare-numeric + EX structure ids form canonical pits under the US profile;
  * EX6 and 6 stay distinct; a universal terminal (Outfall) resolves under BOTH profiles;
  * the SAME ids do NOT reconcile under the UK profile (grammar is profile-bound);
  * US node_type populates the workbook Type column with exact source text (HIGH-1);
  * P5 refuses a mismatched evidence/reconciliation pair before writing output (HIGH-2);
  * profile metadata is fail-closed: legacy -> uk, malformed/unknown -> raise (MEDIUM-2).

Run: python tests/test_us_reconcile.py
"""
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import phase4_reconcile as R  # noqa: E402
import phase42a_scalars as A  # noqa: E402
import phase5_schedule as P5  # noqa: E402
import evidence_gate as G  # noqa: E402
import header_profiles as HP  # noqa: E402

_fail = 0
US_IDS = [("17", 747.25, "CB TA 4 DIA T23F&G SPL"),
          ("EX6", 707.35, "EX MH"),
          ("6", 700.00, "MH X"),
          ("Outfall", None, "OUTFALL")]


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _fresh(db):
    for suf in ("", "-wal", "-shm", "-journal"):
        try: os.remove(db + suf)
        except OSError: pass


def _mk_ev(name, profile="us", cfg_hash=None, ids=US_IDS):
    """A minimal but gate-valid evidence DB: supported doc + ingest run + profile config +
    pit cl_m / node_type observations (surface network)."""
    db = os.path.join(ROOT, "out", f"_usr_{name}.db")
    _fresh(db)
    conn = P.init_db(db)
    conn.execute("INSERT INTO ingest_runs(config_hash) VALUES(?)",
                 (cfg_hash or f"cfg-{profile}-{name}",))
    conn.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    conn.execute("INSERT INTO run_meta(key,value) VALUES('config',?)",
                 (json.dumps({"profile": {"name": profile}}),))
    for ref, cl, typ in ids:
        if cl is not None:
            conn.execute("INSERT INTO observations(entity_kind,entity_ref,field,value_num,"
                         "value_text,parse_status,source_view) VALUES('pit',?,?,?,?,?,?)",
                         (ref, "cl_m", cl, str(cl), "exact", "manhole_schedule:surface"))
        conn.execute("INSERT INTO observations(entity_kind,entity_ref,field,value_text,"
                     "parse_status,source_view) VALUES('pit',?,?,?,?,?)",
                     (ref, "node_type", typ, "non_numeric", "manhole_schedule:surface"))
    conn.commit(); conn.close()
    return db


def _pits(rec_db):
    c = sqlite3.connect(rec_db)
    try:
        return {r[0] for r in c.execute(
            "SELECT printed_id FROM canonical_pits WHERE printed_id IS NOT NULL")}
    finally:
        c.close()


def test_us_identity_reconciles():
    print("US ids form canonical pits under the US profile; distinct EX; terminal universal:")
    ev = _mk_ev("us")
    rec = os.path.join(ROOT, "out", "_usr_us_rec.db")
    _fresh(rec)
    R.build_graph(ev, rec)
    pits = _pits(rec)
    check("bare-numeric '17' reconciles", "17" in pits)
    check("EX6 reconciles", "EX6" in pits)
    check("EX6 and 6 are DISTINCT pits", "EX6" in pits and "6" in pits)
    check("universal terminal 'OUTFALL' reconciles under US", "OUTFALL" in pits)


def test_uk_profile_rejects_us_ids():
    print("the SAME ids do NOT reconcile under the UK profile (only the terminal):")
    ev = _mk_ev("uk", profile="uk")
    rec = os.path.join(ROOT, "out", "_usr_uk_rec.db")
    _fresh(rec)
    R.build_graph(ev, rec)
    pits = _pits(rec)
    check("US bare-numeric '17' NOT a UK pit", "17" not in pits)
    check("US 'EX6' NOT a UK pit", "EX6" not in pits)
    check("terminal 'OUTFALL' still reconciles under UK", "OUTFALL" in pits)


def test_us_types_in_workbook():
    print("US node_type populates the Type column with exact source text (HIGH-1):")
    ev = _mk_ev("typ")
    rec = os.path.join(ROOT, "out", "_usr_typ_rec.db")
    xlsx = os.path.join(ROOT, "out", "_usr_typ.xlsx")
    _fresh(rec)
    for f in (xlsx,):
        try: os.remove(f)
        except OSError: pass
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    P5.build_schedule(ev, rec, xlsx)
    from openpyxl import load_workbook
    ws = load_workbook(xlsx)["Manhole Schedule"]
    types = {r[1]: r[2] for r in ws.iter_rows(min_row=2, values_only=True)}
    check("structure 17 type is exact source text",
          types.get("17") == "CB TA 4 DIA T23F&G SPL")
    check("EX6 type is exact source text", types.get("EX6") == "EX MH")
    check("no US type left blank", all(types.get(k) for k in ("17", "EX6", "6")))


def test_p5_refuses_mismatched_artifacts():
    print("P5 refuses an evidence/reconciliation pair from different projects (HIGH-2):")
    ev_a = _mk_ev("A", cfg_hash="hashA")
    ev_b = _mk_ev("B", cfg_hash="hashB")
    rec_a = os.path.join(ROOT, "out", "_usr_A_rec.db")
    _fresh(rec_a)
    R.build_graph(ev_a, rec_a)
    ok, _ = G.check_reconciliation_match(ev_a, rec_a)
    check("matching evidence+reconciliation -> ok", ok)
    bad, _ = G.check_reconciliation_match(ev_b, rec_a)
    check("different evidence (config hash) -> mismatch", not bad)
    # end-to-end: P5 raises AND writes no file
    xlsx = os.path.join(ROOT, "out", "_usr_mismatch.xlsx")
    try: os.remove(xlsx)
    except OSError: pass
    refused = False
    try:
        P5.build_schedule(ev_b, rec_a, xlsx)
    except G.ArtifactMismatch:
        refused = True
    check("P5 raises ArtifactMismatch on mismatched pair", refused)
    check("no workbook written on mismatch", not os.path.exists(xlsx))
    # sha change invalidates too (evidence edited after reconciliation)
    conn = sqlite3.connect(ev_a)
    conn.execute("INSERT INTO run_meta(key,value) VALUES('tamper','x')")
    conn.commit(); conn.close()
    ok2, _ = G.check_reconciliation_match(ev_a, rec_a)
    check("changed evidence sha1 -> mismatch", not ok2)


def test_profile_metadata_fail_closed():
    print("profile metadata is fail-closed (MEDIUM-2):")
    def name_for(config_value):
        db = os.path.join(ROOT, "out", "_usr_pmeta.db")
        _fresh(db)
        conn = P.init_db(db)
        if config_value is not None:
            conn.execute("INSERT INTO run_meta(key,value) VALUES('config',?)", (config_value,))
        conn.commit()
        try:
            return G.read_profile_name(conn)
        finally:
            conn.close()

    def raises(config_value):
        try:
            name_for(config_value); return False
        except G.EvidenceProfileError:
            return True

    # ONLY positively-recognised legacy falls back to UK: no config row, or a config with a
    # phase version < 0.3.0. Everything ambiguous or modern-without-profile fails closed.
    check("no config row -> legacy 'uk'", name_for(None) == "uk")
    check("recognised legacy phase (0.2.0), no profile -> 'uk'",
          name_for('{"phase1":"phase1-0.2.0","phase2":"phase2-0.2.0"}') == "uk")
    check("valid US profile -> 'us'", name_for('{"profile":{"name":"us"}}') == "us")

    check("empty config row '{}' (no version, no profile) -> RAISE", raises("{}"))
    check("config with absent phase keys, no profile -> RAISE",
          raises('{"page_scope":{"mode":"full"}}'))
    check("config with an unparseable phase string -> RAISE",
          raises('{"phase1":"phaseX","phase2":"weird"}'))
    check("MODERN evidence (phase 0.3.0) missing profile block -> RAISE",
          raises('{"phase1":"phase1-0.3.0","phase2":"phase2-0.3.0",'
                 '"page_scope":{"mode":"full"}}'))
    check("unknown profile name -> RAISE", raises('{"profile":{"name":"martian"}}'))
    check("profile block without a name -> RAISE", raises('{"profile":{}}'))
    check("malformed JSON config -> RAISE", raises('{not json'))


if __name__ == "__main__":
    test_us_identity_reconciles()
    test_uk_profile_rejects_us_ids()
    test_us_types_in_workbook()
    test_p5_refuses_mismatched_artifacts()
    test_profile_metadata_fail_closed()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
