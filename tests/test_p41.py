"""Phase 4.1 tests — identity resolution + provisional graph vs topology GT.

Verifies: node-id normalisation strips role suffixes; the built graph's edges and
directions match the hand-built topology ground truth (precision & recall); the two
pipe-schedule-dropped endpoints are recovered from connection evidence; ambiguous
identities are left unresolved rather than guessed.

Run: python tests/test_p41.py
"""
import csv
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GT = os.path.join(HERE, "ground-truth")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import phase4_reconcile as R  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def build():
    ev = os.path.join(ROOT, "out", "_p41_ev.db")
    rec = os.path.join(ROOT, "out", "_p41_rec.db")
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass
    P.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), ev)
    stats = R.build_graph(ev, rec)
    return sqlite3.connect(rec), stats, ev, rec


def edges(conn):
    q = """SELECT p.link_id, us.printed_id, ds.printed_id FROM canonical_pipes p
     LEFT JOIN canonical_pipe_ends ue ON ue.canonical_pipe_id=p.id AND ue.endpoint_role='upstream'
     LEFT JOIN canonical_pipe_ends de ON de.canonical_pipe_id=p.id AND de.endpoint_role='downstream'
     LEFT JOIN canonical_pits us ON us.id=ue.canonical_pit_id
     LEFT JOIN canonical_pits ds ON ds.id=de.canonical_pit_id"""
    return {r[0]: (r[1], r[2]) for r in conn.execute(q)}


def test_normalize():
    print("identity normalisation (suffixes are not identity):")
    check("'S05 inlet' -> (S05, alias)", R.normalize_node("S05 inlet") == ("S05", "alias"))
    check("'S06 outlet' -> S06", R.normalize_node("S06 outlet")[0] == "S06")
    check("'S04 Silt Trap' -> S04", R.normalize_node("S04 Silt Trap")[0] == "S04")
    check("'S07 Flow Control' -> S07", R.normalize_node("S07 Flow Control")[0] == "S07")
    check("plain 'S01' -> (S01, exact)", R.normalize_node("S01") == ("S01", "exact"))
    check("malformed 'S01XYZ' -> ambiguous, not merged",
          R.normalize_node("S01XYZ") == (None, "ambiguous"))


def test_graph_vs_topology():
    print("provisional graph vs topology GT:")
    conn, stats, ev, rec = build()
    gt = {}
    with open(os.path.join(GT, "topology_copeland.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            gt[row["link"]] = (row["us_node"].upper(), row["ds_node"].upper())
    built = edges(conn)

    # edge precision & recall on (link, us, ds) direction triples
    correct = sum(1 for lk, uv in gt.items() if built.get(lk) == uv)
    check(f"edge recall 100% ({correct}/{len(gt)})", correct == len(gt))
    check("no extra/misdirected edges (precision)", len(built) == len(gt) and correct == len(built))
    check("all 22 pipe-ends resolved", stats["resolved_ends"] == 22)
    check("2 endpoints recovered from connection evidence (S05/S06)",
          stats["recovered_ends"] == 2 and built["PN1.003"] == ("S04", "S05")
          and built["PN2.000"] == ("S06", "S07"))
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def _make_evidence(pits, pipes, connections):
    """Build a minimal evidence DB directly (no PDF) for adversarial identity tests.
    pits: [(ref, network)]; pipes: [(ref, network, {field:value})];
    connections: [(pit, link, invert, network)]."""
    import phase1_ingest as PI
    db = os.path.join(ROOT, "out", "_p41_syn.db")
    for f in (db, db + "-wal", db + "-shm"):
        try: os.remove(f)
        except OSError: pass
    conn = PI.init_db(db)
    conn.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    conn.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','synh')")
    conn.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for ref, net in pits:
        conn.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,"
                     "value_num,parse_status,source_view) VALUES(1,'pit',?,?,?,?,?)",
                     (ref, "cl_m", 100.0, "exact", f"manhole_schedule:{net}"))
    for ref, net, fields in pipes:
        for f, v in fields.items():
            vt = v if isinstance(v, str) else None
            vn = v if not isinstance(v, str) else None
            conn.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,"
                         "value_num,value_text,parse_status,source_view) VALUES(1,'pipe',?,?,?,?,?,?)",
                         (ref, f, vn, vt, "exact", f"pipeline_schedule:{net}"))
    for i, (pit, link, inv, net) in enumerate(connections):
        conn.execute("INSERT INTO connection_observations(page_id,parent_pit_ref,slot_index,"
                     "link_ref,role,invert_num,parse_status,source_view) VALUES(1,?,?,?,?,?,?,?)",
                     (pit, i, link, "unknown", inv, "exact", f"manhole_schedule:{net}"))
    conn.commit(); conn.close()
    rec = os.path.join(ROOT, "out", "_p41_synrec.db")
    stats = R.build_graph(db, rec)
    return sqlite3.connect(rec), stats, db, rec


def _endpoints(conn, link):
    q = """SELECT up.printed_id, ds.printed_id FROM canonical_pipes p
     LEFT JOIN canonical_pipe_ends ue ON ue.canonical_pipe_id=p.id AND ue.endpoint_role='upstream'
     LEFT JOIN canonical_pipe_ends de ON de.canonical_pipe_id=p.id AND de.endpoint_role='downstream'
     LEFT JOIN canonical_pits up ON up.id=ue.canonical_pit_id
     LEFT JOIN canonical_pits ds ON ds.id=de.canonical_pit_id WHERE p.link_id=?"""
    r = conn.execute(q, (link,)).fetchone()
    return (r[0], r[1]) if r else (None, None)


def _cleanup(*paths):
    for p in paths:
        for suf in ("", "-wal", "-shm"):
            try: os.remove(p + suf)
            except OSError: pass


def test_self_loop_rejected():
    print("ADVERSARIAL: shallow pipe, one connection in both tolerance bands (review's bug):")
    # us=10.000 ds=9.995 (fall 5mm < 2*6mm); connection S99 @9.997 (3mm/2mm from ends)
    conn, stats, db, rec = _make_evidence(
        pits=[("S99", "surface")],
        pipes=[("PNX", "surface", {"us_il_m": 10.000, "ds_il_m": 9.995})],
        connections=[("S99", "PNX", 9.997, "surface")])
    us, ds = _endpoints(conn, "PNX")
    check("no false self-loop (both ends NOT S99)", not (us == "S99" and ds == "S99"))
    check("shallow-fall ends left unresolved", us is None and ds is None)
    check("ambiguity raised as an issue",
          conn.execute("SELECT COUNT(*) FROM reconciliation_issues "
                       "WHERE code='ambiguous_endpoint_identity'").fetchone()[0] >= 1)
    conn.close(); _cleanup(db, rec)


def test_cross_network_no_merge():
    print("ADVERSARIAL: same S01/PN1.000 in foul AND surface -> stay distinct:")
    conn, stats, db, rec = _make_evidence(
        pits=[("S01", "foul"), ("S02", "foul"), ("S01", "surface"), ("S02", "surface")],
        pipes=[("PN1.000", "foul", {"us_node": "S01", "ds_node": "S02"}),
               ("PN1.000", "surface", {"us_node": "S01", "ds_node": "S02"})],
        connections=[])
    check("two distinct canonical pits named S01",
          conn.execute("SELECT COUNT(*) FROM canonical_pits WHERE printed_id='S01'").fetchone()[0] == 2)
    check("two distinct canonical pipes named PN1.000",
          conn.execute("SELECT COUNT(*) FROM canonical_pipes WHERE link_id='PN1.000'").fetchone()[0] == 2)
    conn.close(); _cleanup(db, rec)


def _end_status(conn, link, role):
    r = conn.execute(
        "SELECT e.canonical_pit_id, e.provisional_pit_id, e.identity_status "
        "FROM canonical_pipe_ends e JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id=? AND e.endpoint_role=?", (link, role)).fetchone()
    return r  # (canonical_pit_id, provisional_pit_id, identity_status)


def test_conflicting_identity():
    print("ADVERSARIAL: printed us=S01 but a connection says the us pit is S07:")
    conn, stats, db, rec = _make_evidence(
        pits=[("S01", "surface"), ("S02", "surface"), ("S07", "surface")],
        pipes=[("PNZ", "surface", {"us_node": "S01", "ds_node": "S02",
                                   "us_il_m": 50.000, "ds_il_m": 49.000})],
        connections=[("S07", "PNZ", 50.000, "surface")])
    cpit, prov, st = _end_status(conn, "PNZ", "upstream")
    check("conflicting endpoint NOT resolved (canonical_pit_id NULL)", cpit is None)
    check("printed S01 kept only as provisional", prov is not None)
    check("identity_status = conflicting_identity", st == "conflicting_identity")
    check("issue raised",
          conn.execute("SELECT COUNT(*) FROM reconciliation_issues "
                       "WHERE code='conflicting_identity'").fetchone()[0] >= 1)
    conn.close(); _cleanup(db, rec)


def test_mixed_witness_no_false_agreement():
    print("ADVERSARIAL: printed S01 + one supporting (S01) AND one contradicting (S07) witness:")
    # the exact false-cross-view case the review reproduced
    conn, stats, db, rec = _make_evidence(
        pits=[("S01", "surface"), ("S02", "surface"), ("S07", "surface")],
        pipes=[("PNM", "surface", {"us_node": "S01", "ds_node": "S02",
                                   "us_il_m": 50.000, "ds_il_m": 49.000})],
        connections=[("S01", "PNM", 50.000, "surface"),   # supports
                     ("S07", "PNM", 50.000, "surface")])  # contradicts, same level
    cpit, prov, st = _end_status(conn, "PNM", "upstream")
    check("NOT cross_view_exact", st != "cross_view_exact")
    check("endpoint not falsely resolved (canonical_pit_id NULL)", cpit is None)
    check("contradiction issue raised",
          conn.execute("SELECT COUNT(*) FROM reconciliation_issues "
                       "WHERE code='conflicting_identity'").fetchone()[0] >= 1)
    # BOTH witnesses retained with relation
    rels = dict(conn.execute(
        "SELECT relation,COUNT(*) FROM identity_memberships WHERE relation IN ('supports','conflicts') "
        "AND evidence_kind='connection' GROUP BY relation"))
    check("both witnesses retained (>=1 supports and >=1 conflicts)",
          rels.get("supports", 0) >= 1 and rels.get("conflicts", 0) >= 1)
    conn.close(); _cleanup(db, rec)


def test_reversed_order_determinism():
    print("ADVERSARIAL: two conflicting us_node observations -> unresolved regardless of order:")
    import phase1_ingest as PI
    results = []
    for i, order in enumerate((["S01", "S07"], ["S07", "S01"])):
        db = os.path.join(ROOT, "out", f"_p41_ord{i}.db")
        rec = os.path.join(ROOT, "out", f"_p41_ord{i}_rec.db")
        _cleanup(db, rec)
        c = PI.init_db(db)
        c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
        c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','synh')")
        c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
        for n in ("S01", "S07", "S02"):
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                      "parse_status,source_view) VALUES(1,'pit',?,?,?,?,?)",
                      (n, "cl_m", 100.0, "exact", "manhole_schedule:surface"))
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view) VALUES(1,'pipe','PNR','ds_node',?,?,?)",
                  ("S02", "exact", "pipeline_schedule:surface"))
        for n in order:  # two conflicting us_node observations, in the given order
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                      "parse_status,source_view) VALUES(1,'pipe','PNR','us_node',?,?,?)",
                      (n, "exact", "pipeline_schedule:surface"))
        c.commit(); c.close()
        R.build_graph(db, rec)
        rc = sqlite3.connect(rec)
        results.append(_end_status(rc, "PNR", "upstream")[2])
        rc.close(); _cleanup(db, rec)
    check("conflicting us_node -> unresolved, identical in both insertion orders",
          results[0] == results[1] and results[0] in ("conflicting_identity", "unresolved"))


def test_terminal_restriction():
    print("ADVERSARIAL: unknown printed endpoint is NOT invented as a terminal:")
    conn, stats, db, rec = _make_evidence(
        pits=[("S01", "surface")],
        pipes=[("PNT", "surface", {"us_node": "S01", "ds_node": "ZZZ99"})],
        connections=[])
    check("unknown 'ZZZ99' not created as canonical pit",
          conn.execute("SELECT COUNT(*) FROM canonical_pits WHERE printed_id='ZZZ99'").fetchone()[0] == 0)
    conn.close(); _cleanup(db, rec)


def _syn(pits, pipe_obs, connections):
    """Raw evidence builder: pipe_obs = [(ref, field, num, text, network)] allowing
    MULTIPLE observations per field (for cluster tests)."""
    import phase1_ingest as PI
    db = os.path.join(ROOT, "out", "_p41_syn2.db")
    rec = os.path.join(ROOT, "out", "_p41_syn2_rec.db")
    _cleanup(db, rec)
    c = PI.init_db(db)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','synh')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for ref, net in pits:
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view) VALUES(1,'pit',?,?,?,?,?)",
                  (ref, "cl_m", 100.0, "exact", f"manhole_schedule:{net}"))
    for row in pipe_obs:
        ref, field, num, text, net = row[:5]
        ps = row[5] if len(row) > 5 else "exact"
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "value_text,parse_status,source_view) VALUES(1,'pipe',?,?,?,?,?,?)",
                  (ref, field, num, text, ps, f"pipeline_schedule:{net}"))
    for i, (pit, link, inv, net) in enumerate(connections):
        c.execute("INSERT INTO connection_observations(page_id,parent_pit_ref,slot_index,"
                  "link_ref,role,invert_num,parse_status,source_view) VALUES(1,?,?,?,?,?,?,?)",
                  (pit, i, link, "unknown", inv, "exact", f"manhole_schedule:{net}"))
    c.commit(); c.close()
    R.build_graph(db, rec)
    return sqlite3.connect(rec), db, rec


def test_cluster_not_scalar():
    print("ADVERSARIAL: connection matched only to a cluster edge (review's 10.0/9.9941/9.9882):")
    conn, db, rec = _syn(
        pits=[("S99", "surface")],
        pipe_obs=[("PNC", "us_il_m", 10.0000, None, "surface"),
                  ("PNC", "us_il_m", 9.9941, None, "surface"),  # 5.9mm apart -> one cluster
                  ("PNC", "ds_il_m", 9.0000, None, "surface")],
        connections=[("S99", "PNC", 9.9882, "surface")])       # 5.9mm from one, 11.8mm from other
    cpit, prov, st = _end_status(conn, "PNC", "upstream")
    check("NOT connection_only_recovered on a cluster-edge match", st != "connection_only_recovered")
    check("endpoint left unresolved (S99 not assigned)", cpit is None)
    conn.close(); _cleanup(db, rec)


def test_tolerance_boundary_inclusive():
    print("ADVERSARIAL: connection exactly at the inclusive cluster boundary is accepted:")
    # single-value cluster at 50.000; boundary conn at 50.006 (== lo+tol) must match
    conn, db, rec = _syn(
        pits=[("S01", "surface")],
        pipe_obs=[("PNB", "us_il_m", 50.000, None, "surface"),
                  ("PNB", "ds_il_m", 49.000, None, "surface")],
        connections=[("S01", "PNB", 50.006, "surface")])
    cpit, prov, st = _end_status(conn, "PNB", "upstream")
    check("boundary (lo+tol) connection recovers the endpoint", st == "connection_only_recovered")
    conn.close(); _cleanup(db, rec)


def test_invert_conflict_surfaced():
    print("ADVERSARIAL: conflicting endpoint-invert evidence blocks recovery + raises an issue:")
    conn, db, rec = _syn(
        pits=[("S99", "surface")],
        pipe_obs=[("PND", "us_il_m", 10.000, None, "surface"),
                  ("PND", "us_il_m", 10.500, None, "surface"),  # 500mm apart -> CONFLICT
                  ("PND", "ds_il_m", 9.000, None, "surface")],
        connections=[("S99", "PND", 10.000, "surface")])
    cpit, prov, st = _end_status(conn, "PND", "upstream")
    check("no recovery on conflicted invert cluster", cpit is None)
    check("conflicting_endpoint_invert_evidence issue raised",
          conn.execute("SELECT COUNT(*) FROM reconciliation_issues "
                       "WHERE code='conflicting_endpoint_invert_evidence'").fetchone()[0] >= 1)
    conn.close(); _cleanup(db, rec)


def test_node_conflict_provenance():
    print("ADVERSARIAL: both conflicting schedule-node witnesses are traversable:")
    conn, db, rec = _syn(
        pits=[("S01", "surface"), ("S07", "surface")],
        pipe_obs=[("PNP", "us_node", None, "S01", "surface"),
                  ("PNP", "us_node", None, "S07", "surface"),
                  ("PNP", "ds_il_m", 9.0, None, "surface")],
        connections=[])
    # both S01 and S07 schedule observations must appear as identity evidence
    seen = conn.execute(
        "SELECT COUNT(DISTINCT evidence_id) FROM identity_memberships "
        "WHERE evidence_kind='observation' AND relation IN ('supports','conflicts')").fetchone()[0]
    check("both schedule-node observations retained as evidence", seen >= 2)
    conn.close(); _cleanup(db, rec)


def test_decision_traversal():
    print("AUDIT: every witness (node + invert + connection) is traversable from the endpoint:")
    conn, db, rec = _syn(
        pits=[("S01", "surface"), ("S02", "surface")],
        pipe_obs=[("PNT", "us_node", None, "S01", "surface"),
                  ("PNT", "us_il_m", 50.000, None, "surface"),
                  ("PNT", "ds_node", None, "S02", "surface"),
                  ("PNT", "ds_il_m", 49.000, None, "surface")],
        connections=[("S01", "PNT", 50.000, "surface")])   # supports S01 at us invert
    eid = conn.execute(
        "SELECT e.id FROM canonical_pipe_ends e JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PNT' AND e.endpoint_role='upstream'").fetchone()[0]
    mem = conn.execute("SELECT evidence_kind,relation FROM identity_memberships "
                       "WHERE canonical_id=?", (eid,)).fetchall()
    kinds = {(k, r) for k, r in mem}
    check("node witness present", ("observation", "supports") in kinds)
    check("invert witness present (tolerance gate)",
          any(r == "supports_tolerance_gate" for _, r in mem))
    check("connection witness present", any(k == "connection" for k, _ in mem))
    conn.close(); _cleanup(db, rec)


def test_ineligible_witness_cannot_decide():
    print("AUDIT: a normalized (ineligible) invert cannot gate a connection recovery:")
    conn, db, rec = _syn(
        pits=[("S99", "surface")],
        pipe_obs=[("PNE", "us_il_m", 50.000, "50.000 approx", "surface", "normalized"),  # ineligible
                  ("PNE", "ds_il_m", 49.000, None, "surface")],
        connections=[("S99", "PNE", 50.000, "surface")])   # would match IF the invert were eligible
    cpit, prov, st = _end_status(conn, "PNE", "upstream")
    check("no recovery from an ineligible-invert gate", cpit is None)
    check("ineligible invert retained as excluded evidence",
          conn.execute("SELECT COUNT(*) FROM identity_memberships "
                       "WHERE relation='excluded' AND exclusion_reason LIKE '%normalized%'").fetchone()[0] >= 1)
    conn.close(); _cleanup(db, rec)


def test_readonly_evidence():
    print("safety: evidence DB is opened read-only:")
    import phase1_ingest as PI
    db = os.path.join(ROOT, "out", "_p41_ro.db")
    _cleanup(db)
    PI.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), db)
    ro = R._ro_connect(db)
    blocked = False
    try:
        ro.execute("DELETE FROM observations"); ro.commit()
    except sqlite3.OperationalError:
        blocked = True
    ro.close()
    check("write through evidence connection is rejected", blocked)
    _cleanup(db)


if __name__ == "__main__":
    test_normalize()
    test_graph_vs_topology()
    test_self_loop_rejected()
    test_cross_network_no_merge()
    test_conflicting_identity()
    test_mixed_witness_no_false_agreement()
    test_reversed_order_determinism()
    test_cluster_not_scalar()
    test_tolerance_boundary_inclusive()
    test_invert_conflict_surfaced()
    test_node_conflict_provenance()
    test_decision_traversal()
    test_ineligible_witness_cannot_decide()
    test_terminal_restriction()
    test_readonly_evidence()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
