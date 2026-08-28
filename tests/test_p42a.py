"""Phase 4.2a tests — scalar/anchor resolution.

The scalar reconciliation that used to live inline in P4.3 now belongs here: physical-
lineage grouping, within/across-lineage conflict refusal, authoritative-family gating,
network scoping, full evidence retention, and immutable rerun. A conflicting scalar must
resolve to observed_conflicting (value NULL) so nothing downstream can use it.

Run: python tests/test_p42a.py
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import phase4_reconcile as R  # noqa: E402
import phase42a_scalars as A  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _cleanup(*fs):
    for f in fs:
        for x in (f, f + "-wal", f + "-shm"):
            try: os.remove(x)
            except OSError: pass


def _build(pipe_rows, pits=(("S01", "surface"), ("S02", "surface")), doc_sha="doc1"):
    """pipe_rows: (field, value, cell_bbox, page_index, family). Builds evidence for one
    pipe 'PL' + pits, runs P4.1 + P4.2a. family defaults to pipeline_schedule."""
    ev = os.path.join(ROOT, "out", "_p42a_ev.db")
    rec = os.path.join(ROOT, "out", "_p42a_rec.db")
    _cleanup(ev, rec)
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported',?)", (doc_sha,))
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,1,0,'supported')")
    for ref, net in pits:
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                  (ref, "cl_m", 100.0, "exact", f"manhole_schedule:{net}", ref + "c"))
    # a minimal pipe so canonical_pipes has PL
    for f, cell in (("us_node", "un"), ("ds_node", "dn")):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PL',?,?,?,?,?)",
                  (f, "S01" if f == "us_node" else "S02", "exact", "pipeline_schedule:surface", cell))
    for field, val, cell, page, fam in pipe_rows:
        pid = 1 if page == 0 else 2
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(?,'pipe','PL',?,?,?,?,?)",
                  (pid, field, val, "exact", f"{fam}:surface", cell))
    c.commit(); c.close()
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    return ev, rec


def _status(conn, field, link="PL"):
    r = conn.execute("SELECT status, resolved_value_num FROM current_field_resolutions fr "
                     "JOIN canonical_pipes p ON p.id=fr.canonical_id "
                     "WHERE p.link_id=? AND fr.field=? AND fr.canonical_kind='pipe'",
                     (link, field)).fetchone()
    return r if r else (None, None)


def test_clean_scalar_observed_single():
    print("a single printed length resolves observed_single with its value:")
    ev, rec = _build([("length_m", 10.0, "cA", 0, "pipeline_schedule")])
    conn = sqlite3.connect(rec)
    st, val = _status(conn, "length_m")
    check("length_m = observed_single", st == "observed_single")
    check("value preserved", val == 10.0)
    conn.close(); _cleanup(ev, rec)


def test_same_cell_contradiction_conflicts():
    print("two DIFFERENT values on the SAME physical cell -> observed_conflicting (NULL):")
    ev, rec = _build([("length_m", 10.0, "same", 0, "pipeline_schedule"),
                      ("length_m", 20.0, "same", 0, "pipeline_schedule")])
    conn = sqlite3.connect(rec)
    st, val = _status(conn, "length_m")
    check("status observed_conflicting", st == "observed_conflicting")
    check("value withheld (NULL)", val is None)
    conn.close(); _cleanup(ev, rec)


def test_cross_lineage_contradiction_conflicts():
    print("two DIFFERENT values on DISTINCT cells beyond tol -> observed_conflicting:")
    ev, rec = _build([("length_m", 10.0, "cA", 0, "pipeline_schedule"),
                      ("length_m", 20.0, "cB", 0, "pipeline_schedule")])
    conn = sqlite3.connect(rec)
    check("status observed_conflicting", _status(conn, "length_m")[0] == "observed_conflicting")
    conn.close(); _cleanup(ev, rec)


def test_missing_bbox_disagreement_conflicts():
    print("disagreeing values with NULL bbox are NOT merged -> observed_conflicting:")
    ev, rec = _build([("length_m", 10.0, None, 0, "pipeline_schedule"),
                      ("length_m", 20.0, None, 0, "pipeline_schedule")])
    conn = sqlite3.connect(rec)
    check("status observed_conflicting", _status(conn, "length_m")[0] == "observed_conflicting")
    conn.close(); _cleanup(ev, rec)


def test_agreeing_duplicates_keep_all_evidence():
    print("agreeing duplicate lengths resolve, and ALL evidence ids are linked:")
    ev, rec = _build([("length_m", 10.0, "cA", 0, "pipeline_schedule"),
                      ("length_m", 10.0, "cB", 0, "pipeline_schedule")])
    conn = sqlite3.connect(rec)
    check("observed_single", _status(conn, "length_m")[0] == "observed_single")
    n = conn.execute("SELECT COUNT(*) FROM resolution_evidence re JOIN resolution_candidates c "
                     "ON c.id=re.candidate_id JOIN field_resolutions fr ON fr.id=c.field_resolution_id "
                     "WHERE fr.field='length_m'").fetchone()[0]
    check("both evidence ids retained", n == 2)
    conn.close(); _cleanup(ev, rec)


def test_nonauthoritative_family_ignored():
    print("a plan_view length is NOT resolved (only the authoritative family counts):")
    ev, rec = _build([("length_m", 10.0, "cA", 0, "plan_view")])
    conn = sqlite3.connect(rec)
    check("no length_m resolution from plan_view", _status(conn, "length_m")[0] is None)
    conn.close(); _cleanup(ev, rec)


def test_cross_network_scalars_independent():
    print("same link id across foul/surface keep independent scalar values:")
    ev = os.path.join(ROOT, "out", "_p42an_ev.db")
    rec = os.path.join(ROOT, "out", "_p42an_rec.db")
    _cleanup(ev, rec)
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for net in ("foul", "surface"):
        for ref in ("S01", "S02"):
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                      "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                      (ref, "cl_m", 100.0, "exact", f"manhole_schedule:{net}", ref + net))
        for f, ref in (("us_node", "S01"), ("ds_node", "S02")):
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                      "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PDUP',?,?,?,?,?)",
                      (f, ref, "exact", f"pipeline_schedule:{net}", f + net))
        length = 7.0 if net == "foul" else 9.0
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PDUP','length_m',?,?,?,?)",
                  (length, "exact", f"pipeline_schedule:{net}", "ln" + net))
    c.commit(); c.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    conn = sqlite3.connect(rec)
    vals = dict(conn.execute(
        "SELECT p.network, fr.resolved_value_num FROM current_field_resolutions fr "
        "JOIN canonical_pipes p ON p.id=fr.canonical_id WHERE fr.field='length_m'"))
    check("foul length = 7.0", vals.get("foul") == 7.0)
    check("surface length = 9.0", vals.get("surface") == 9.0)
    conn.close(); _cleanup(ev, rec)


def _length_value(rows):
    ev, rec = _build(rows)
    conn = sqlite3.connect(rec)
    v = _status(conn, "length_m")[1]
    conn.close(); _cleanup(ev, rec)
    return v


def test_representative_stable_unbiased_lineage_persisted():
    print("within-tolerance values -> stable, unbiased (not min) representative; order- and "
          "row-id-independent; candidate carries physical lineage:")
    fwd = [("length_m", 10.00, "aaa", 0, "pipeline_schedule"),
           ("length_m", 10.03, "zzz", 0, "pipeline_schedule")]
    v1 = _length_value(fwd)
    v2 = _length_value(list(reversed(fwd)))   # reversed insertion -> different obs ids/order
    check("representative identical under reversed insertion (stable)", v1 == v2)
    check("representative is a REAL printed value (not a fabricated mean)", v1 in (10.00, 10.03))
    # SAME-lineage within tolerance, reversed member order -> identical
    a = _length_value([("length_m", 20.00, "one", 0, "pipeline_schedule"),
                       ("length_m", 20.02, "one", 0, "pipeline_schedule")])
    b = _length_value([("length_m", 20.02, "one", 0, "pipeline_schedule"),
                       ("length_m", 20.00, "one", 0, "pipeline_schedule")])
    check("same-cell within-tol representative identical under reversed order", a == b)
    check("same-cell representative is a real printed value", a in (20.00, 20.02))
    # lineage persisted on candidates (not a constant tag)
    ev, rec = _build(fwd)
    conn = sqlite3.connect(rec)
    wg = [r[0] for r in conn.execute(
        "SELECT witness_group FROM resolution_candidates c JOIN field_resolutions fr "
        "ON fr.id=c.field_resolution_id WHERE fr.field='length_m'")]
    check("candidate witness_group carries the physical lineage (not a constant)",
          any("aaa" in (w or "") for w in wg) and all(w != "scalar:length_m" for w in wg))
    conn.close(); _cleanup(ev, rec)


def test_rerun_supersedes():
    print("re-running P4.2a supersedes prior scalar output (one current set):")
    ev, rec = _build([("length_m", 10.0, "cA", 0, "pipeline_schedule")])
    A.resolve_scalars(ev, rec)
    conn = sqlite3.connect(rec)
    cur_n = conn.execute("SELECT COUNT(*) FROM field_resolutions "
                         "WHERE field='length_m' AND is_current=1").fetchone()[0]
    all_n = conn.execute("SELECT COUNT(*) FROM field_resolutions WHERE field='length_m'").fetchone()[0]
    check("exactly one current length_m", cur_n == 1)
    check("prior retained as history", all_n == 2)
    check("prior scalar run marked superseded",
          conn.execute("SELECT COUNT(*) FROM resolver_runs WHERE stage='scalar' "
                       "AND status='superseded'").fetchone()[0] == 1)
    conn.close(); _cleanup(ev, rec)


def test_copeland_manhole_inverts_resolved():
    print("Copeland: manhole inverts + pipe scalars resolve as anchors for later stages:")
    ev = os.path.join(ROOT, "out", "_p42ac_ev.db")
    rec = os.path.join(ROOT, "out", "_p42ac_rec.db")
    _cleanup(ev, rec)
    P.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), ev)
    R.build_graph(ev, rec)
    stats = A.resolve_scalars(ev, rec)
    check("many scalar resolutions produced", stats["resolutions"] >= 40)
    check("no confident-wrong scalar (zero conflicts on clean fixture)",
          stats["observed_conflicting"] == 0)
    conn = sqlite3.connect(rec)
    check("pipe lengths resolved", conn.execute(
        "SELECT COUNT(*) FROM current_field_resolutions WHERE field='length_m'").fetchone()[0] >= 10)
    conn.close(); _cleanup(ev, rec)


def test_structured_heuristic_resolves_as_review():
    print("a structured_heuristic (combined-cell) scalar resolves at REVIEW confidence, not green:")
    ev = os.path.join(ROOT, "out", "_p42ah_ev.db")
    rec = os.path.join(ROOT, "out", "_p42ah_rec.db")
    _cleanup(ev, rec)
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    # cover from a split combined cell (heuristic); invert exact
    c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
              "parse_status,source_view,cell_bbox) VALUES(1,'pit','F1','cl_m',252.5,"
              "'structured_heuristic','manhole_schedule:foul','a')")
    c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
              "parse_status,source_view,cell_bbox) VALUES(1,'pit','F1','il_m',250.75,"
              "'exact','manhole_schedule:foul','b')")
    c.commit(); c.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    conn = sqlite3.connect(rec)
    cl = conn.execute("SELECT status, origin, agreement, display_state, resolved_value_num "
                      "FROM current_field_resolutions fr JOIN canonical_pits cp ON cp.id=fr.canonical_id "
                      "WHERE cp.printed_id='F1' AND fr.field='cl_m'").fetchone()
    il = conn.execute("SELECT status FROM current_field_resolutions fr JOIN canonical_pits cp "
                      "ON cp.id=fr.canonical_id WHERE cp.printed_id='F1' AND fr.field='il_m'").fetchone()
    check("heuristic cover resolved with its value", cl and cl[4] == 252.5)
    check("heuristic cover is observed_single_review", cl and cl[0] == "observed_single_review")
    check("axes observed/single_source/review (never confirmed/green)",
          cl and tuple(cl[1:4]) == ("observed", "single_source", "review"))
    check("an EXACT scalar stays observed_single (not downgraded)", il and il[0] == "observed_single")
    conn.close(); _cleanup(ev, rec)


if __name__ == "__main__":
    test_clean_scalar_observed_single()
    test_structured_heuristic_resolves_as_review()
    test_same_cell_contradiction_conflicts()
    test_cross_lineage_contradiction_conflicts()
    test_missing_bbox_disagreement_conflicts()
    test_agreeing_duplicates_keep_all_evidence()
    test_nonauthoritative_family_ignored()
    test_cross_network_scalars_independent()
    test_representative_stable_unbiased_lineage_persisted()
    test_rerun_supersedes()
    test_copeland_manhole_inverts_resolved()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
