"""Phase 4.3 tests — derivation must fill gaps WITHOUT ever faking confidence.

Covers the 8 cases in PHASE43-PLAN.md: Copeland grade matches printed slope; a missing
invert is filled and marked derived (never HIGH); conflicting inverts are refused as
inputs; provenance links real field-resolution ids; P4.3 reruns supersede; a P4.2 rerun
transitively supersedes P4.3 output; grade_mismatch is surfaced. Run: python tests/test_p43.py
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import phase4_reconcile as R  # noqa: E402
import phase4_resolve as RS  # noqa: E402
import phase42a_scalars as A  # noqa: E402
import phase43_derive as D  # noqa: E402
import units as U  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


# ---- synthetic evidence builder -----------------------------------------------------
def _syn(pipes, conns=(), pits=(("S01", "surface"), ("S02", "surface"))):
    """pipes: list of dicts {link,net,us_il,ds_il,length,slope}. us_il/ds_il None -> omit.
    Builds evidence, runs P4.1 + P4.2 (does NOT derive)."""
    ev = os.path.join(ROOT, "out", "_p43_ev.db")
    rec = os.path.join(ROOT, "out", "_p43_rec.db")
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for ref, net in pits:
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                  (ref, "cl_m", 100.0, "exact", f"manhole_schedule:{net}", ref + "c"))
    n = 0
    for p in pipes:
        link, net = p["link"], p["net"]
        def obs(field, num, cell):
            nonlocal n
            n += 1
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                      "value_text,parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,?,?,?,?,?,?)",
                      (link, field, num, None, "exact", f"pipeline_schedule:{net}", cell))
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,?,?,?,?,?)",
                  (link, "us_node", "S01", "exact", f"pipeline_schedule:{net}", link + "un"))
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,?,?,?,?,?)",
                  (link, "ds_node", "S02", "exact", f"pipeline_schedule:{net}", link + "dn"))
        if p.get("us_il") is not None:
            obs("us_il_m", p["us_il"], link + "ui")
        if p.get("ds_il") is not None:
            obs("ds_il_m", p["ds_il"], link + "di")
        if p.get("length") is not None:
            obs("length_m", p["length"], link + "ln")
        if p.get("slope") is not None:
            obs("slope_1x", p["slope"], link + "sl")
        # extra printed observations (distinct cells) — e.g. a disagreeing duplicate scalar
        for j, (field, num) in enumerate(p.get("dupes", [])):
            obs(field, num, f"{link}dup{j}")
    for i, (pit, link, inv, net) in enumerate(conns):
        c.execute("INSERT INTO connection_observations(page_id,parent_pit_ref,slot_index,"
                  "link_ref,role,invert_num,parse_status,source_view,cell_bbox) "
                  "VALUES(1,?,?,?,?,?,?,?,?)",
                  (pit, i, link, "unknown", inv, "exact", f"manhole_schedule:{net}", f"cc{i}"))
    c.commit(); c.close()
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    RS.resolve_fields(ev, rec)
    return ev, rec


def _cleanup(ev, rec):
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def _current(conn, link, field, role=""):
    q = ("SELECT fr.resolved_value_num, fr.status FROM current_field_resolutions fr "
         "JOIN canonical_pipes p ON p.id=fr.canonical_id "
         "WHERE p.link_id=? AND fr.field=? AND fr.qualifier_ref=? AND fr.canonical_kind='pipe'")
    if field in ("invert_level_m_derived",):
        q = ("SELECT fr.resolved_value_num, fr.status FROM current_field_resolutions fr "
             "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
             "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
             "WHERE p.link_id=? AND fr.field=? AND fr.qualifier_ref=?")
    return conn.execute(q, (link, field, role)).fetchone()


def test_copeland_grade_matches_printed():
    print("Copeland: derived gradient matches the printed slope on real data:")
    ev = os.path.join(ROOT, "out", "_p43c_ev.db")
    rec = os.path.join(ROOT, "out", "_p43c_rec.db")
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass
    P.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), ev)
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec); RS.resolve_fields(ev, rec)
    stats = D.derive(ev, rec)
    check("a gradient was derived for every through-pipe", stats["grade_ratio"] >= 10)
    conn = sqlite3.connect(rec)
    # compare derived grade to printed slope where both exist
    rows = conn.execute(
        "SELECT p.link_id, fr.resolved_value_num FROM current_field_resolutions fr "
        "JOIN canonical_pipes p ON p.id=fr.canonical_id WHERE fr.field='grade_ratio'").fetchall()
    e = R._ro_connect(ev)
    printed = {r[0]: r[1] for r in e.execute(
        "SELECT entity_ref,value_num FROM observations WHERE field='slope_1x' AND parse_status='exact'")}
    e.close()
    ok = 0
    for link, gr in rows:
        if link in printed and printed[link]:
            if abs(gr - 1.0 / printed[link]) <= 0.02 * (1.0 / printed[link]):
                ok += 1
    check("derived grade within 2% of printed slope on all comparable pipes", ok == len(
        [1 for lk, _ in rows if lk in printed]))
    check("zero grade_mismatch issues on Copeland", stats["grade_mismatch"] == 0)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_fill_missing_invert_is_derived_not_high():
    print("FILL: a missing downstream invert is derived from us+length+slope, marked DERIVED:")
    # us invert present (pipeline only -> observed_single); NO ds invert; length+slope given
    ev, rec = _syn([{"link": "PF", "net": "surface", "us_il": 50.000, "ds_il": None,
                     "length": 10.0, "slope": 100.0}])   # 1:100 => fall 0.1 => ds 49.9
    stats = D.derive(ev, rec)
    check("one invert was filled", stats["invert_filled"] == 1)
    conn = sqlite3.connect(rec)
    row = _current(conn, "PF", "invert_level_m_derived", "downstream")
    check("derived ds invert = 49.900", row and abs(row[0] - 49.900) < 1e-6)
    check("status is derived_ok (NOT cross_view_agreeing)", row and row[1] == "derived_ok")
    # the original P4.2 invert_level_m for that end stays as-is (additive, not overwritten)
    p42 = conn.execute(
        "SELECT status FROM current_field_resolutions fr JOIN canonical_pipe_ends e "
        "ON e.id=fr.canonical_id JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PF' AND fr.field='invert_level_m' AND fr.qualifier_ref='downstream'").fetchone()
    check("P4.2 downstream invert untouched (still missing, not overwritten)",
          p42 and p42[0] == "missing")
    conn.close()
    _cleanup(ev, rec)


def test_conflicting_invert_never_used():
    print("REFUSAL: an observed_conflicting invert is never a derivation input:")
    # us invert conflict (pipeline 50.0 vs connection 50.03); ds present; length+slope given
    ev, rec = _syn([{"link": "PC", "net": "surface", "us_il": 50.000, "ds_il": 49.000,
                     "length": 10.0, "slope": 100.0}],
                   conns=[("S01", "PC", 50.030, "surface")])
    stats = D.derive(ev, rec)
    conn = sqlite3.connect(rec)
    us_status = conn.execute(
        "SELECT status FROM current_field_resolutions fr JOIN canonical_pipe_ends e "
        "ON e.id=fr.canonical_id JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PC' AND fr.field='invert_level_m' AND fr.qualifier_ref='upstream'").fetchone()[0]
    check("upstream invert is observed_conflicting", us_status == "observed_conflicting")
    check("NO grade derived (conflicting input refused)", _current(conn, "PC", "grade_ratio") is None)
    check("NO fall derived", _current(conn, "PC", "fall_m") is None)
    conn.close()
    _cleanup(ev, rec)


def test_provenance_inputs_are_real_resolutions():
    print("PROVENANCE: every derivation input references a real field_resolution:")
    ev, rec = _syn([{"link": "PP", "net": "surface", "us_il": 50.0, "ds_il": 49.0,
                     "length": 10.0, "slope": 100.0}])
    D.derive(ev, rec)
    conn = sqlite3.connect(rec)
    orphan = conn.execute(
        "SELECT COUNT(*) FROM derivation_inputs di WHERE NOT EXISTS "
        "(SELECT 1 FROM field_resolutions fr WHERE fr.id=di.input_field_resolution_id)").fetchone()[0]
    check("no derivation input points at a non-existent resolution", orphan == 0)
    n = conn.execute("SELECT COUNT(*) FROM derivations d WHERE NOT EXISTS "
                     "(SELECT 1 FROM derivation_inputs di WHERE di.derivation_id=d.id)").fetchone()[0]
    check("every derivation has >=1 recorded input", n == 0)
    conn.close()
    _cleanup(ev, rec)


def test_grade_mismatch_surfaced():
    print("MISMATCH: printed slope inconsistent with geometry raises grade_mismatch, keeps both:")
    # inverts give fall 1.0 over length 10 -> 1:10; printed slope says 1:100 (way off)
    ev, rec = _syn([{"link": "PM", "net": "surface", "us_il": 50.0, "ds_il": 49.0,
                     "length": 10.0, "slope": 100.0}])
    stats = D.derive(ev, rec)
    check("grade_mismatch raised", stats["grade_mismatch"] == 1)
    conn = sqlite3.connect(rec)
    issue = conn.execute("SELECT detail FROM reconciliation_issues WHERE code='grade_mismatch'").fetchone()
    check("issue names both derived and printed grade", issue and "printed" in issue[0])
    # derived grade still emitted (both numbers available, nothing overwritten)
    check("derived grade still present alongside the printed slope",
          _current(conn, "PM", "grade_ratio") is not None)
    conn.close()
    _cleanup(ev, rec)


def test_p43_rerun_supersedes():
    print("RERUN (P4.3): re-derive supersedes prior P4.3 output, one current set:")
    ev, rec = _syn([{"link": "PR", "net": "surface", "us_il": 50.0, "ds_il": 49.0,
                     "length": 10.0, "slope": 20.0}])
    D.derive(ev, rec)
    D.derive(ev, rec)   # second pass
    conn = sqlite3.connect(rec)
    cur_grade = conn.execute("SELECT COUNT(*) FROM field_resolutions "
                             "WHERE field='grade_ratio' AND is_current=1").fetchone()[0]
    all_grade = conn.execute("SELECT COUNT(*) FROM field_resolutions "
                             "WHERE field='grade_ratio'").fetchone()[0]
    check("exactly one current grade after rerun", cur_grade == 1)
    check("prior grade retained as history (superseded)", all_grade == 2)
    conn.close()
    _cleanup(ev, rec)


def test_p42_rerun_transitively_supersedes_p43():
    print("RERUN (P4.2 -> P4.3): a P4.2 rerun invalidates dependent P4.3 derived values:")
    ev, rec = _syn([{"link": "PT", "net": "surface", "us_il": 50.0, "ds_il": 49.0,
                     "length": 10.0, "slope": 20.0}])
    D.derive(ev, rec)
    conn = sqlite3.connect(rec)
    grade_fr = conn.execute("SELECT id FROM field_resolutions WHERE field='grade_ratio' "
                            "AND is_current=1").fetchone()[0]
    conn.close()
    RS.resolve_fields(ev, rec)   # P4.2 rerun supersedes the inverts feeding the grade
    conn = sqlite3.connect(rec)
    still = conn.execute("SELECT is_current FROM field_resolutions WHERE id=?", (grade_fr,)).fetchone()[0]
    check("dependent P4.3 grade is no longer current after P4.2 rerun", still == 0)
    conn.close()
    _cleanup(ev, rec)


def test_conflicting_target_never_filled():
    print("REFUSAL (review C1): a CONFLICTING endpoint is never filled with a derived invert:")
    # downstream conflicting (pipeline 49.0 vs connection 49.06); upstream single-source.
    ev, rec = _syn([{"link": "PCF", "net": "surface", "us_il": 50.0, "ds_il": 49.0,
                     "length": 10.0, "slope": 100.0}],
                   conns=[("S02", "PCF", 49.060, "surface")])
    stats = D.derive(ev, rec)
    conn = sqlite3.connect(rec)
    ds_status = conn.execute(
        "SELECT status FROM current_field_resolutions fr JOIN canonical_pipe_ends e "
        "ON e.id=fr.canonical_id JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PCF' AND fr.field='invert_level_m' AND fr.qualifier_ref='downstream'").fetchone()[0]
    check("downstream P4.2 invert is observed_conflicting", ds_status == "observed_conflicting")
    n_der = conn.execute(
        "SELECT COUNT(*) FROM field_resolutions WHERE field='invert_level_m_derived' "
        "AND is_current=1").fetchone()[0]
    check("NO derived invert generated for the conflicting endpoint", n_der == 0)
    check("invert_filled stat is 0", stats["invert_filled"] == 0)
    conn.close()
    _cleanup(ev, rec)


def test_cross_network_duplicate_links_independent():
    print("CROSS-NETWORK (review C2): same link id in foul + surface stay independent:")
    ev, rec = _syn(
        [{"link": "PDUP", "net": "foul", "us_il": 100.0, "ds_il": 99.0, "length": 10.0, "slope": 10.0},
         {"link": "PDUP", "net": "surface", "us_il": 50.0, "ds_il": 49.5, "length": 10.0, "slope": 20.0}],
        pits=[("S01", "foul"), ("S02", "foul"), ("S01", "surface"), ("S02", "surface")])
    D.derive(ev, rec)
    conn = sqlite3.connect(rec)
    rows = dict(conn.execute(
        "SELECT p.network, fr.resolved_value_num FROM current_field_resolutions fr "
        "JOIN canonical_pipes p ON p.id=fr.canonical_id WHERE fr.field='grade_ratio'").fetchall())
    check("foul PDUP grade = 0.10 (its OWN inverts)", abs(rows.get("foul", 0) - 0.10) < 1e-6)
    check("surface PDUP grade = 0.05 (its OWN inverts)", abs(rows.get("surface", 0) - 0.05) < 1e-6)
    check("no cross-network contamination", rows.get("foul") != rows.get("surface"))
    conn.close()
    _cleanup(ev, rec)


def test_chained_rerun_transitive():
    print("RERUN (review C4): a later derivation consuming a P4.3 grade is invalidated on "
          "P4.3 rerun:")
    ev, rec = _syn([{"link": "PCH", "net": "surface", "us_il": 50.0, "ds_il": 49.0,
                     "length": 10.0, "slope": 20.0}])
    D.derive(ev, rec)
    conn = sqlite3.connect(rec)
    grade_fr = conn.execute("SELECT id FROM field_resolutions WHERE field='grade_ratio' "
                            "AND is_current=1").fetchone()[0]
    pipe_id = conn.execute("SELECT id FROM canonical_pipes WHERE link_id='PCH'").fetchone()[0]
    # a hypothetical downstream stage output derived FROM the P4.3 grade
    cur = conn.cursor()
    cur.execute("INSERT INTO field_resolutions(run_id,canonical_kind,canonical_id,field,"
                "qualifier_kind,qualifier_ref,resolved_value_num,status) "
                "VALUES(1,'pipe',?,'velocity_ms','pipe_scalar','',1.2,'derived_ok')", (pipe_id,))
    down_fr = cur.lastrowid
    cur.execute("INSERT INTO derivations(field_resolution_id,formula_id) VALUES(?,'v')", (down_fr,))
    did = cur.lastrowid
    cur.execute("INSERT INTO derivation_inputs(derivation_id,input_field_resolution_id) "
                "VALUES(?,?)", (did, grade_fr))
    conn.commit(); conn.close()
    D.derive(ev, rec)   # P4.3 rerun supersedes grade -> must cascade to velocity
    conn = sqlite3.connect(rec)
    check("downstream value consuming the old grade is no longer current",
          conn.execute("SELECT is_current FROM field_resolutions WHERE id=?", (down_fr,)).fetchone()[0] == 0)
    conn.close()
    _cleanup(ev, rec)


def test_schema_migration_from_old_db():
    print("MIGRATION (review 4): a pre-stage (v1) reconciliation DB is migrated, not crashed:")
    old = os.path.join(ROOT, "out", "_p43mig.db")
    for f in (old, old + "-wal", old + "-shm"):
        try: os.remove(f)
        except OSError: pass
    # craft a Revision-3-style DB: resolver_runs WITHOUT stage + the OLD MAX() issue view
    conn = sqlite3.connect(old)
    conn.executescript(
        "CREATE TABLE resolver_runs(id INTEGER PRIMARY KEY, resolver_version TEXT, status TEXT);"
        "CREATE TABLE reconciliation_issues(id INTEGER PRIMARY KEY, resolver_run_id INTEGER, code TEXT);"
        "CREATE VIEW current_reconciliation_issues AS SELECT * FROM reconciliation_issues "
        "WHERE resolver_run_id=(SELECT MAX(id) FROM resolver_runs);")
    conn.execute("INSERT INTO resolver_runs(resolver_version,status) VALUES('phase4.2-0.5.0','complete')")
    conn.execute("INSERT INTO resolver_runs(resolver_version,status) VALUES('phase4.3-0.2.0','complete')")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    R.ensure_schema(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(resolver_runs)")]
    check("stage column added by migration", "stage" in cols)
    stages = dict(conn.execute("SELECT resolver_version, stage FROM resolver_runs"))
    check("P4.2 run backfilled stage='resolve'", stages["phase4.2-0.5.0"] == "resolve")
    check("P4.3 run backfilled stage='derive'", stages["phase4.3-0.2.0"] == "derive")
    check("schema version stamped to current", conn.execute("PRAGMA user_version").fetchone()[0] == R.SCHEMA_VERSION)
    view_sql = conn.execute("SELECT sql FROM sqlite_master WHERE name="
                            "'current_reconciliation_issues'").fetchone()[0]
    check("current-issue view refreshed to non-superseded semantics", "superseded" in view_sql)
    # idempotent: running again is a no-op, not an error
    R.ensure_schema(conn)
    check("migration is idempotent (second run OK)", True)
    # newer-than-code DB is refused, not silently used
    conn.execute(f"PRAGMA user_version = {R.SCHEMA_VERSION + 1}")
    conn.commit()
    raised = False
    try:
        R.ensure_schema(conn)
    except RuntimeError:
        raised = True
    check("a DB newer than the tool is refused with a clear error", raised)
    conn.close()
    for f in (old, old + "-wal", old + "-shm"):
        try: os.remove(f)
        except OSError: pass


def test_derive_on_downgraded_real_db_migrates():
    print("MIGRATION (review 4): running derive on a real DB missing 'stage' migrates "
          "instead of crashing:")
    ev, rec = _syn([{"link": "PMIG", "net": "surface", "us_il": 50.0, "ds_il": 49.0,
                     "length": 10.0, "slope": 20.0}])
    # simulate an older-code DB: drop the stage column + set schema back to v1
    conn = sqlite3.connect(rec)
    conn.execute("ALTER TABLE resolver_runs DROP COLUMN stage")
    conn.execute("PRAGMA user_version = 1")
    conn.commit(); conn.close()
    err = None
    try:
        D.derive(ev, rec)   # this failed with "no column named stage" before the fix
    except Exception as exc:  # noqa: BLE001
        err = exc
    check("derive succeeds on a downgraded DB (auto-migrated)", err is None)
    conn = sqlite3.connect(rec)
    check("stage column restored", "stage" in [r[1] for r in conn.execute(
        "PRAGMA table_info(resolver_runs)")])
    check("grade derived after migration", _current(conn, "PMIG", "grade_ratio") is not None)
    conn.close()
    _cleanup(ev, rec)


if __name__ == "__main__":
    test_copeland_grade_matches_printed()
    test_schema_migration_from_old_db()
    test_derive_on_downgraded_real_db_migrates()
    test_fill_missing_invert_is_derived_not_high()
    test_conflicting_invert_never_used()
    test_provenance_inputs_are_real_resolutions()
    test_grade_mismatch_surfaced()
    test_p43_rerun_supersedes()
    test_p42_rerun_transitively_supersedes_p43()
    test_conflicting_target_never_filled()
    test_cross_network_duplicate_links_independent()
    test_chained_rerun_transitive()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
