"""P4.2b endpoint-resolution tests — TRUE pipeline order:
    P4.2a scalars -> P4.1b topology -> P4.2 observed endpoints -> P4.2b inferred endpoints.
Recovered assertions become review-only endpoint resolutions, additively (never over an
observation OR a conflict), fully provenanced, retired when EITHER the topology OR the observed
state they depended on changes."""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)
import phase1_ingest as P            # noqa: E402
import phase4_reconcile as R         # noqa: E402
import phase42a_scalars as A         # noqa: E402
import phase41b_topology as T        # noqa: E402
import phase4_resolve as V           # noqa: E402  (observed endpoint resolver, P4.2)
import phase42b_endpoints as B       # noqa: E402
import phase43_derive as D           # noqa: E402  (synthetic-invert derivation)
import test_p41b as F                # noqa: E402  (reuse RP + cleanup)

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _raw(us_il=None):
    """Build raw evidence for a single foul span MHF1.0..MHF1.2 with omitted MHF1.1, two pipes
    (PNF1.0, PNF1.1). `us_il`: None -> no endpoint invert evidence (P4.2 -> missing); a single
    value -> one us_il_m witness on PNF1.0 (observed); a (v1, v2) pair -> two disagreeing
    witnesses on distinct cells (observed_conflicting). Runs P4.1 + P4.2a only."""
    ev = os.path.join(ROOT, "out", "_p42b_ev.db")
    rec = os.path.join(ROOT, "out", "_p42b_rec.db")
    F._cleanup(ev, rec)
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','d1')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for seg, il in ((0, 38.9), (2, 38.634)):
        pid = f"MHF1.{seg}"
        for fld, val in (("cl_m", il + 1.0), ("il_m", il)):
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                      "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                      (pid, fld, val, "exact", "manhole_schedule:foul", pid + fld))
    for seg in (0, 1):
        link = f"PNF1.{seg}"
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,'length_m',?,?,?,?)",
                  (link, 7.95, "exact", "pipeline_schedule:foul", link + "ln"))
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "value_text,parse_status,source_view,cell_bbox) "
                  "VALUES(1,'pipe',?,'slope_1x',?,?,?,?,?)",
                  (link, 60.0, "60 - Class Z", "normalized", "pipeline_schedule:foul", link + "sl"))
    if us_il is not None:
        vals = us_il if isinstance(us_il, tuple) else (us_il,)
        for i, v in enumerate(vals):
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                      "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PNF1.0','us_il_m',?,?,?,?)",
                      (v, "exact", "pipeline_schedule:foul", f"uil{i}"))
    c.commit(); c.close()
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    return ev, rec


def _pipeline(ev, rec):
    """The DOCUMENTED, corrected order: topology -> observed endpoints -> inferred endpoints."""
    T.recover(ev, rec, F.RP)
    V.resolve_fields(ev, rec)     # P4.2 observed endpoints FIRST
    return B.resolve_endpoints(ev, rec)


def test_anchor_endpoint_becomes_review_resolution():
    print("anchor endpoint -> review-only topology invert (full pipeline, raw evidence):")
    ev, rec = _raw()
    stats = _pipeline(ev, rec)
    rc = sqlite3.connect(rec)
    rows = rc.execute("SELECT status, origin, agreement, display_state, resolved_value_num "
                      "FROM current_field_resolutions WHERE field='invert_level_m_topology'").fetchall()
    check("anchor endpoints resolved", stats["resolved"] >= 1 and len(rows) >= 1)
    check("axes inferred_topology/constrained/review",
          all(tuple(r[1:4]) == ("inferred_topology", "constrained", "review") for r in rows))
    check("carries reconciled anchor invert", all(r[4] in (38.9, 38.634) for r in rows))
    check("no observation was overwritten", stats["withheld_observed_kept"] == 0)
    rc.close(); F._cleanup(ev, rec)


def test_no_false_green():
    print("a recovered endpoint invert is NEVER cross_view_agreeing / confirmed:")
    ev, rec = _raw()
    _pipeline(ev, rec)
    rc = sqlite3.connect(rec)
    bad = rc.execute("SELECT COUNT(*) FROM current_field_resolutions WHERE "
                     "field='invert_level_m_topology' AND (status='cross_view_agreeing' "
                     "OR display_state='confirmed' OR agreement='cross_source')").fetchone()[0]
    check("no confirmed/cross-source topology invert", bad == 0)
    rc.close(); F._cleanup(ev, rec)


def test_synthetic_deferred_and_shown():
    print("synthetic endpoint: NO asserted invert, but SHOWN as DEFERRED in the Recovered sheet:")
    import phase5_schedule as S
    ev, rec = _raw()
    stats = _pipeline(ev, rec)
    V.resolve_fields  # (already run)
    rc = sqlite3.connect(rec)
    syn_rows = [r for r in S._recovered_connections(rc) if r[5] == "DEFERRED — synthetic node"]
    check("at least one synthetic endpoint deferred", stats["synthetic_deferred"] >= 1)
    check("synthetic endpoints appear in the Recovered sheet with blank invert",
          len(syn_rows) >= 1 and all(r[4] is None for r in syn_rows))
    check("synthetic rows keep the recovered node id", all(r[3] for r in syn_rows))
    rc.close(); F._cleanup(ev, rec)


def test_additive_observed_kept_true_pipeline():
    print("an OBSERVED end (raw us_il_m) is kept; recovered value withheld (true pipeline):")
    ev, rec = _raw(us_il=38.90)     # PNF1.0 upstream has a real printed invert
    stats = _pipeline(ev, rec)
    rc = sqlite3.connect(rec)
    end = rc.execute("SELECT e.id FROM canonical_pipe_ends e JOIN canonical_pipes p "
                     "ON p.id=e.canonical_pipe_id WHERE p.link_id='PNF1.0' "
                     "AND e.endpoint_role='upstream'").fetchone()[0]
    topo = rc.execute("SELECT COUNT(*) FROM current_field_resolutions WHERE "
                      "field='invert_level_m_topology' AND canonical_id=?", (end,)).fetchone()[0]
    obs = rc.execute("SELECT status FROM current_field_resolutions WHERE field='invert_level_m' "
                     "AND canonical_id=? AND qualifier_ref='upstream'", (end,)).fetchone()
    kept = rc.execute("SELECT COUNT(*) FROM current_reconciliation_issues "
                      "WHERE code='endpoint_observation_kept'").fetchone()[0]
    check("P4.2 produced an observed invert on that end", obs and obs[0] == "observed_single")
    check("no topology invert written over the observed end", topo == 0)
    check("observation-kept audit recorded", kept >= 1 and stats["withheld_observed_kept"] >= 1)
    rc.close(); F._cleanup(ev, rec)


def test_conflicting_observation_withholds_topology():
    print("a CONFLICTING observed end is not softened by a topology value:")
    ev, rec = _raw(us_il=(38.90, 40.10))    # two disagreeing witnesses -> observed_conflicting
    stats = _pipeline(ev, rec)
    rc = sqlite3.connect(rec)
    end = rc.execute("SELECT e.id FROM canonical_pipe_ends e JOIN canonical_pipes p "
                     "ON p.id=e.canonical_pipe_id WHERE p.link_id='PNF1.0' "
                     "AND e.endpoint_role='upstream'").fetchone()[0]
    obs = rc.execute("SELECT status FROM current_field_resolutions WHERE field='invert_level_m' "
                     "AND canonical_id=? AND qualifier_ref='upstream'", (end,)).fetchone()
    topo = rc.execute("SELECT COUNT(*) FROM current_field_resolutions WHERE "
                      "field='invert_level_m_topology' AND canonical_id=?", (end,)).fetchone()[0]
    flag = rc.execute("SELECT COUNT(*) FROM current_reconciliation_issues "
                      "WHERE code='endpoint_observed_conflict_topology_withheld'").fetchone()[0]
    check("P4.2 saw the conflict", obs and obs[0] == "observed_conflicting")
    check("topology value withheld on a conflicting end", topo == 0)
    check("conflict is flagged, not silently accompanied", flag >= 1
          and stats["withheld_observed_conflict"] >= 1)
    rc.close(); F._cleanup(ev, rec)


def test_p42_rerun_retires_topology_via_observed_state():
    print("missing->observed: a P4.2 rerun retires the topology value that depended on missing:")
    ev, rec = _raw()                 # all ends missing
    _pipeline(ev, rec)               # topology fills the anchor ends
    rc = sqlite3.connect(rec)
    before = rc.execute("SELECT COUNT(*) FROM field_resolutions "
                        "WHERE field='invert_level_m_topology' AND is_current=1").fetchone()[0]
    check("topology inverts present before evidence change", before >= 1)
    rc.close()
    # NEW observed evidence arrives for an anchor end -> P4.2 rerun makes it observed
    conn = sqlite3.connect(ev)
    conn.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                 "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PNF1.0','us_il_m',?,?,?,?)",
                 (38.90, "exact", "pipeline_schedule:foul", "late_uil"))
    conn.commit(); conn.close()
    V.resolve_fields(ev, rec)        # P4.2 rerun supersedes the observed 'missing' -> must cascade
    rc = sqlite3.connect(rec)
    retired = rc.execute("SELECT COUNT(*) FROM field_resolutions "
                         "WHERE field='invert_level_m_topology' AND is_current=0").fetchone()[0]
    check("topology invert retired when its observed-state dependency was superseded", retired >= 1)
    rc.close(); F._cleanup(ev, rec)


def test_topology_rerun_retires_endpoint_resolutions():
    print("a topology rerun retires the P4.2b resolutions built on its assertions:")
    ev, rec = _raw()
    _pipeline(ev, rec)
    T.recover(ev, rec, F.RP)         # topology rerun retires assertions -> cascade to P4.2b frs
    rc = sqlite3.connect(rec)
    retired = rc.execute("SELECT COUNT(*) FROM field_resolutions "
                         "WHERE field='invert_level_m_topology' AND is_current=0").fetchone()[0]
    check("endpoint resolutions retired via the resolves edge", retired >= 1)
    rc.close(); F._cleanup(ev, rec)


def test_p42b_rerun_supersedes_prior():
    print("re-running P4.2b supersedes its own prior output (one current per end/role):")
    ev, rec = _raw()
    _pipeline(ev, rec)
    B.resolve_endpoints(ev, rec)
    rc = sqlite3.connect(rec)
    dupes = rc.execute("SELECT canonical_id, qualifier_ref, COUNT(*) FROM current_field_resolutions "
                       "WHERE field='invert_level_m_topology' GROUP BY 1,2 HAVING COUNT(*) > 1").fetchall()
    check("no duplicate current resolution per (end, role)", dupes == [])
    # the Recovered sheet must stay one row per assertion after a rerun (no phantom stale-edge rows)
    import phase5_schedule as S
    n_assert = rc.execute("SELECT COUNT(*) FROM recovered_endpoint_assertions a "
                          "JOIN topology_hypotheses h ON h.id=a.hypothesis_id "
                          "WHERE a.is_current=1 AND h.is_current=1 "
                          "AND h.status='consistent_unique'").fetchone()[0]
    check("Recovered sheet stays one row per assertion after rerun",
          len(S._recovered_connections(rc)) == n_assert)
    rc.close(); F._cleanup(ev, rec)


def test_only_unique_hypotheses_consumed():
    print("assertions of a non-unique / non-current hypothesis are not consumed:")
    ev, rec = _raw()
    T.recover(ev, rec, F.RP)
    V.resolve_fields(ev, rec)
    rc = sqlite3.connect(rec)
    rc.execute("UPDATE topology_hypotheses SET status='ambiguous' WHERE is_current=1")
    rc.commit(); rc.close()
    stats = B.resolve_endpoints(ev, rec)
    check("nothing resolved when no current unique hypothesis", stats["resolved"] == 0)
    F._cleanup(ev, rec)


def test_out_of_order_fails_closed():
    print("P4.2b run BEFORE P4.2 writes NOTHING and records a stage-prerequisite issue:")
    ev, rec = _raw()
    T.recover(ev, rec, F.RP)          # topology recovered ...
    stats = B.resolve_endpoints(ev, rec)   # ... but P4.2 observed resolver deliberately skipped
    check("stage prerequisite reported not ok", stats["prerequisite_ok"] is False)
    check("nothing resolved out of order", stats["resolved"] == 0)
    rc = sqlite3.connect(rec)
    topo = rc.execute("SELECT COUNT(*) FROM current_field_resolutions "
                      "WHERE field='invert_level_m_topology'").fetchone()[0]
    issue = rc.execute("SELECT canonical_kind FROM current_reconciliation_issues "
                       "WHERE code='stage_prerequisite_missing'").fetchone()
    check("zero topology resolutions persisted out of order", topo == 0)
    check("stage-prerequisite issue raised", issue is not None)
    check("prereq issue is run-scoped, not mis-typed as a pipe_end",
          issue is not None and issue[0] == "reconciliation_run")
    # and no topology invert ever lacks a decided_by edge (checked in-order too)
    V.resolve_fields(ev, rec)
    B.resolve_endpoints(ev, rec)
    rc2 = sqlite3.connect(rec)
    orphan = rc2.execute(
        "SELECT COUNT(*) FROM current_field_resolutions fr WHERE fr.field='invert_level_m_topology' "
        "AND NOT EXISTS (SELECT 1 FROM artifact_dependencies d WHERE d.output_kind='field_resolution' "
        "AND d.output_id=fr.id AND d.relation='decided_by')").fetchone()[0]
    check("every persisted topology invert has a decided_by edge", orphan == 0)
    rc.close(); rc2.close(); F._cleanup(ev, rec)


def test_malformed_assertion_withheld():
    print("a malformed assertion (anchor with NULL invert) is withheld with a structured issue:")
    ev, rec = _raw()
    T.recover(ev, rec, F.RP)
    V.resolve_fields(ev, rec)
    rc = sqlite3.connect(rec)
    # corrupt one anchor assertion: claim anchor but strip the invert
    rc.execute("UPDATE recovered_endpoint_assertions SET anchor_invert_value=NULL "
               "WHERE node_kind='anchor' AND is_current=1")
    rc.commit(); rc.close()
    stats = B.resolve_endpoints(ev, rec)
    rc = sqlite3.connect(rec)
    flagged = rc.execute("SELECT COUNT(*) FROM current_reconciliation_issues "
                         "WHERE code='malformed_endpoint_assertion'").fetchone()[0]
    check("malformed anchor assertion withheld", stats["malformed"] >= 1)
    check("structured malformed issue raised", flagged >= 1)
    rc.close(); F._cleanup(ev, rec)


def test_synthetic_invert_derived_on_chain():
    print("P4.3 fills the omitted synthetic-node invert by walking the chain (review-only):")
    ev, rec = _raw()
    _pipeline(ev, rec)
    stats = D.derive(ev, rec)
    rc = sqlite3.connect(rec)
    rows = rc.execute("SELECT status, origin, agreement, display_state, resolved_value_num "
                      "FROM current_field_resolutions "
                      "WHERE field='invert_level_m_topology_derived'").fetchall()
    check("both synthetic ends derived", stats["topology_invert_derived"] == 2 and len(rows) == 2)
    check("axes inferred_topology/constrained/review",
          all(tuple(r[1:4]) == ("inferred_topology", "constrained", "review") for r in rows))
    # 38.9 - 7.95/60 = 38.7675 ; consistent with 38.634 + 7.95/60 = 38.7665
    check("chain invert ~ 38.767 (anchor - length/slope)",
          all(abs(r[4] - 38.767) < 0.01 for r in rows))
    check("never a green value", all(r[0] == "topology_derived" for r in rows))
    rc.close(); F._cleanup(ev, rec)


def test_synthetic_derivation_is_additive():
    print("deriving synthetic inverts never touches anchor or observed values:")
    ev, rec = _raw()
    _pipeline(ev, rec)
    rc = sqlite3.connect(rec)
    anchors_before = sorted(r[0] for r in rc.execute(
        "SELECT resolved_value_num FROM current_field_resolutions "
        "WHERE field='invert_level_m_topology'"))
    rc.close()
    D.derive(ev, rec)
    rc = sqlite3.connect(rec)
    anchors_after = sorted(r[0] for r in rc.execute(
        "SELECT resolved_value_num FROM current_field_resolutions "
        "WHERE field='invert_level_m_topology'"))
    check("anchor topology inverts unchanged by derivation", anchors_before == anchors_after)
    check("no synthetic invert written under the anchor field", all(
        v in (38.9, 38.634) for v in anchors_after))
    rc.close(); F._cleanup(ev, rec)


def test_topology_rerun_retires_derived_synthetic():
    print("a topology rerun retires the derived synthetic inverts through the chain inputs:")
    ev, rec = _raw()
    _pipeline(ev, rec)
    D.derive(ev, rec)
    rc = sqlite3.connect(rec)
    before = rc.execute("SELECT COUNT(*) FROM field_resolutions "
                        "WHERE field='invert_level_m_topology_derived' AND is_current=1").fetchone()[0]
    rc.close()
    check("derived synthetic inverts present", before == 2)
    T.recover(ev, rec, F.RP)   # topology rerun -> anchors retire -> chain-derived retire
    rc = sqlite3.connect(rec)
    retired = rc.execute("SELECT COUNT(*) FROM field_resolutions "
                         "WHERE field='invert_level_m_topology_derived' AND is_current=0").fetchone()[0]
    check("derived synthetic inverts retired via chain-input closure", retired >= 2)
    rc.close(); F._cleanup(ev, rec)


if __name__ == "__main__":
    test_anchor_endpoint_becomes_review_resolution()
    test_no_false_green()
    test_synthetic_deferred_and_shown()
    test_additive_observed_kept_true_pipeline()
    test_conflicting_observation_withholds_topology()
    test_p42_rerun_retires_topology_via_observed_state()
    test_topology_rerun_retires_endpoint_resolutions()
    test_p42b_rerun_supersedes_prior()
    test_only_unique_hypotheses_consumed()
    test_out_of_order_fails_closed()
    test_malformed_assertion_withheld()
    test_synthetic_invert_derived_on_chain()
    test_synthetic_derivation_is_additive()
    test_topology_rerun_retires_derived_synthetic()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
