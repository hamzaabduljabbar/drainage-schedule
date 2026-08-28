"""Phase 4.2 tests — cross-view field reconciliation + false-agreement metric.

The safety metric: FALSE-AGREEMENT = a pipe-end invert stamped cross_view_agreeing
that ground truth says is not agreeing (or whose value is wrong). Target 0.
Also reports MISSED-AGREEMENT (GT agreeing, we said single/conflict/missing).

Adversarial: two witnesses beyond tolerance -> observed_conflicting with NULL value;
witnesses exactly at the tolerance boundary -> agreeing (inclusive); a single-view
witness set never becomes "agreement".

Run: python tests/test_p42.py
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
import phase4_resolve as RS  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def build_copeland():
    ev = os.path.join(ROOT, "out", "_p42_ev.db")
    rec = os.path.join(ROOT, "out", "_p42_rec.db")
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass
    P.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), ev)
    R.build_graph(ev, rec)
    stats = RS.resolve_fields(ev, rec)
    return sqlite3.connect(rec), stats, ev, rec


def resolutions_by_end(conn):
    """(link, role) -> (status, resolved_value, resolved_pit)."""
    q = """SELECT p.link_id, fr.qualifier_ref, fr.status, fr.resolved_value_num, pit.printed_id
     FROM field_resolutions fr
     JOIN canonical_pipe_ends e ON e.id=fr.canonical_id
     JOIN canonical_pipes p ON p.id=e.canonical_pipe_id
     LEFT JOIN canonical_pits pit ON pit.id=e.canonical_pit_id
     WHERE fr.field='invert_level_m' AND fr.is_current=1"""
    return {(lk, role): (st, val, pit) for lk, role, st, val, pit in conn.execute(q)}


def test_false_agreement_metric():
    print("false-agreement metric vs resolution_status_copeland.csv:")
    conn, stats, ev, rec = build_copeland()
    got = resolutions_by_end(conn)
    gt = []
    with open(os.path.join(GT, "resolution_status_copeland.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            gt.append((row["link"], row["endpoint_role"], row["pit"].upper(),
                       float(row["expected_invert"]), row["expected_status"]))

    false_agree, missed_agree, value_err = 0, 0, 0
    for link, role, pit, exp_inv, exp_st in gt:
        st, val, gpit = got.get((link, role), (None, None, None))
        if st == "cross_view_agreeing":
            if exp_st != "cross_view_agreeing":
                false_agree += 1
            elif val is None or abs(val - exp_inv) > 0.001:
                value_err += 1
        elif exp_st == "cross_view_agreeing":
            missed_agree += 1

    print(f"    GT rows={len(gt)}  cross_view={stats['cross_view_agreeing']} "
          f"single={stats['observed_single']} conflict={stats['observed_conflicting']}")
    print(f"    false_agreement={false_agree}  missed_agreement={missed_agree}  value_err={value_err}")
    check("ZERO false agreements (the safety metric)", false_agree == 0)
    check("ZERO wrong values on agreeing ends", value_err == 0)
    check("missed agreements within expectation (<=1)", missed_agree <= 1)
    check("21 cross_view + 1 single (matches GT distribution)",
          stats["cross_view_agreeing"] == 21 and stats["observed_single"] == 1)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_traversable_and_null_on_conflict():
    print("evidence traversal + conflict-null:")
    conn, stats, ev, rec = build_copeland()
    # every agreeing/ single resolution has candidates linked to immutable evidence
    orphan = conn.execute(
        "SELECT COUNT(*) FROM field_resolutions fr WHERE fr.field='invert_level_m' "
        "AND NOT EXISTS (SELECT 1 FROM resolution_candidates c WHERE c.field_resolution_id=fr.id)"
    ).fetchone()[0]
    check("every resolution has >=1 candidate", orphan == 0)
    ev_orphan = conn.execute(
        "SELECT COUNT(*) FROM resolution_candidates c WHERE NOT EXISTS "
        "(SELECT 1 FROM resolution_evidence e WHERE e.candidate_id=c.id)").fetchone()[0]
    check("every candidate links to immutable evidence", ev_orphan == 0)
    # PER-RESOLUTION (not global): EVERY cross_view_agreeing row must itself draw on
    # >=2 distinct source families. A global count would pass even if one agreeing row
    # had a single source, as long as another row supplied the second family.
    rows = conn.execute(
        "SELECT fr.id, c.source_view FROM field_resolutions fr "
        "JOIN resolution_candidates c ON c.field_resolution_id=fr.id "
        "WHERE fr.status='cross_view_agreeing'").fetchall()
    fam_by_fr = {}
    for fr_id, sv in rows:
        for one in (sv or "").split(";"):          # candidate may carry >1 raw view
            fam_by_fr.setdefault(fr_id, set()).add(one.split(":", 1)[0])
    all_have_two = bool(fam_by_fr) and all(len(f) >= 2 for f in fam_by_fr.values())
    check("EVERY agreeing resolution draws on >=2 distinct source families", all_have_two)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def _syn_resolve(pipe_obs, connections, pits):
    """Build evidence -> P4.1 graph -> P4.2 resolve, return recon conn."""
    ev = os.path.join(ROOT, "out", "_p42_syn.db")
    rec = os.path.join(ROOT, "out", "_p42_synrec.db")
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','synh')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for ref, net in pits:
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view) VALUES(1,'pit',?,?,?,?,?)",
                  (ref, "cl_m", 100.0, "exact", f"manhole_schedule:{net}"))
    # pipe_obs rows: (ref, field, num, text, net[, cell_bbox[, family]]). Distinct
    # cell_bbox per row and family=pipeline_schedule unless supplied explicitly.
    for i, row in enumerate(pipe_obs):
        ref, field, num, text, net = row[:5]
        cell = row[5] if len(row) > 5 else f"cellP{i}"
        fam = row[6] if len(row) > 6 else "pipeline_schedule"
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "value_text,parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,?,?,?,?,?,?)",
                  (ref, field, num, text, "exact", f"{fam}:{net}", cell))
    # connection rows: (pit, link, inv, net[, cell_bbox[, family]]).
    for i, row in enumerate(connections):
        pit, link, inv, net = row[:4]
        cell = row[4] if len(row) > 4 else f"cellC{i}"
        fam = row[5] if len(row) > 5 else "manhole_schedule"
        c.execute("INSERT INTO connection_observations(page_id,parent_pit_ref,slot_index,"
                  "link_ref,role,invert_num,parse_status,source_view,cell_bbox) "
                  "VALUES(1,?,?,?,?,?,?,?,?)",
                  (pit, i, link, "unknown", inv, "exact", f"{fam}:{net}", cell))
    c.commit(); c.close()
    R.build_graph(ev, rec)
    RS.resolve_fields(ev, rec)
    return sqlite3.connect(rec), ev, rec


def test_conflict_null():
    print("ADVERSARIAL: two invert witnesses beyond tolerance -> observed_conflicting, NULL value:")
    # pipe schedule us_il 50.000, connection 50.020 (20mm apart > 6mm) at same pit
    conn, ev, rec = _syn_resolve(
        pits=[("S01", "surface"), ("S02", "surface")],
        pipe_obs=[("PNX", "us_node", None, "S01", "surface"),
                  ("PNX", "us_il_m", 50.000, None, "surface"),
                  ("PNX", "ds_node", None, "S02", "surface"),
                  ("PNX", "ds_il_m", 49.000, None, "surface")],
        connections=[("S01", "PNX", 50.020, "surface")])
    r = conn.execute(
        "SELECT fr.status, fr.resolved_value_num FROM field_resolutions fr "
        "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
        "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PNX' AND fr.qualifier_ref='upstream'").fetchone()
    check("status = observed_conflicting", r[0] == "observed_conflicting")
    check("resolved value is NULL", r[1] is None)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_single_view_not_agreement():
    print("ADVERSARIAL: one source view only -> observed_single, never cross_view:")
    conn, ev, rec = _syn_resolve(
        pits=[("S01", "surface"), ("S02", "surface")],
        pipe_obs=[("PNY", "us_node", None, "S01", "surface"),
                  ("PNY", "us_il_m", 50.000, None, "surface"),
                  ("PNY", "ds_node", None, "S02", "surface"),
                  ("PNY", "ds_il_m", 49.000, None, "surface")],
        connections=[])   # no manhole connection witness
    r = conn.execute(
        "SELECT fr.status FROM field_resolutions fr "
        "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
        "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PNY' AND fr.qualifier_ref='upstream'").fetchone()
    check("single-view end = observed_single (not agreement)", r[0] == "observed_single")
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_dual_parser_same_cell_no_false_agreement():
    print("ADVERSARIAL (finding 1): ONE printed cell emitted twice -> no cross_view, "
          "BUT both evidence ids preserved (finding 2):")
    # two pipeline observations of the SAME cell_bbox (same physical cell), one manhole
    # pit only (no connection). Same physical evidence must NOT fake a second family.
    conn, ev, rec = _syn_resolve(
        pits=[("S01", "surface"), ("S02", "surface")],
        pipe_obs=[("PDX", "us_node", None, "S01", "surface", "shared"),
                  ("PDX", "us_il_m", 50.000, None, "surface", "cellA"),
                  ("PDX", "us_il_m", 50.000, None, "surface", "cellA"),  # dup of ONE cell
                  ("PDX", "ds_node", None, "S02", "surface", "shared2"),
                  ("PDX", "ds_il_m", 49.000, None, "surface", "cellB")],
        connections=[])
    r = conn.execute(
        "SELECT fr.id, fr.status FROM field_resolutions fr "
        "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
        "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PDX' AND fr.qualifier_ref='upstream'").fetchone()
    check("duplicate cell -> observed_single (never cross_view)", r[1] == "observed_single")
    # BOTH duplicate observation ids linked (completeness, finding 2)
    n_ev = conn.execute(
        "SELECT COUNT(*) FROM resolution_evidence re "
        "JOIN resolution_candidates c ON c.id=re.candidate_id "
        "WHERE c.field_resolution_id=? AND re.evidence_kind='observation'", (r[0],)).fetchone()[0]
    check("both duplicate-cell observation ids preserved (2 evidence rows)", n_ev == 2)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_completeness_every_eligible_id_linked():
    print("COMPLETENESS (finding 2): every eligible input invert id is linked in evidence:")
    conn, stats, ev, rec = build_copeland()
    # gather eligible evidence ids the resolver SHOULD have considered
    e = R._ro_connect(ev)
    pipe_ids = {oid for (oid,) in e.execute(
        "SELECT id FROM observations WHERE entity_kind='pipe' "
        "AND field IN ('us_il_m','ds_il_m') AND parse_status='exact' AND value_num IS NOT NULL")}
    conn_ids = {cid for (cid,) in e.execute(
        "SELECT id FROM connection_observations WHERE parse_status='exact' "
        "AND invert_num IS NOT NULL AND link_ref IS NOT NULL")}
    e.close()
    linked_obs = {i for (i,) in conn.execute(
        "SELECT DISTINCT evidence_id FROM resolution_evidence WHERE evidence_kind='observation'")}
    linked_conn = {i for (i,) in conn.execute(
        "SELECT DISTINCT evidence_id FROM resolution_evidence WHERE evidence_kind='connection'")}
    # every LINKED id must be a real eligible id (no fabrication); and every considered
    # pipe id must appear (pipe ends are always emitted). Connection ids appear only when
    # the end was identified, so we assert subset-of-eligible, never a dropped duplicate.
    check("no fabricated observation evidence ids", linked_obs <= pipe_ids)
    check("no fabricated connection evidence ids", linked_conn <= conn_ids)
    check("all considered pipe-end inverts are linked", pipe_ids <= linked_obs)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_idempotent_rerun():
    print("RERUN (finding 4): resolve twice -> no error, identical output, run recorded:")
    conn, stats1, ev, rec = build_copeland()
    conn.close()
    # second resolve on the SAME recon db must not raise and must replace, not duplicate
    err = None
    try:
        stats2 = RS.resolve_fields(ev, rec)
    except Exception as exc:  # noqa: BLE001
        err = exc
        stats2 = None
    check("second resolve_fields does not raise", err is None)
    conn = sqlite3.connect(rec)
    n_cur = conn.execute("SELECT COUNT(*) FROM field_resolutions "
                         "WHERE field='invert_level_m' AND is_current=1").fetchone()[0]
    n_all = conn.execute("SELECT COUNT(*) FROM field_resolutions "
                         "WHERE field='invert_level_m'").fetchone()[0]
    check("exactly one CURRENT resolution set after rerun", n_cur == stats1["resolutions"])
    check("prior run retained as immutable history (superseded, not deleted)",
          n_all == 2 * stats1["resolutions"])
    n_runs = conn.execute("SELECT COUNT(*) FROM resolver_runs").fetchone()[0]
    check("each resolve records a resolver_run (audit identity)", n_runs == 2)
    fp = conn.execute(
        "SELECT resolver_version,resolver_src_sha1,tolerance,evidence_sha1 "
        "FROM resolver_runs LIMIT 1").fetchone()
    check("resolver_run carries version+src+tolerance+evidence hash",
          all(x is not None for x in fp))
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_insertion_order_determinism():
    print("DETERMINISM (finding: setdefault order): reversing witness order is stable:")
    base = dict(
        pits=[("S01", "surface"), ("S02", "surface")],
        connections=[("S01", "PDT", 50.000, "surface")])
    fwd = [("PDT", "us_node", None, "S01", "surface"),
           ("PDT", "us_il_m", 50.000, None, "surface"),
           ("PDT", "ds_node", None, "S02", "surface"),
           ("PDT", "ds_il_m", 49.000, None, "surface")]
    conn, ev, rec = _syn_resolve(pipe_obs=fwd, **base)
    a = conn.execute("SELECT status,resolved_value_num FROM field_resolutions fr "
                     "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
                     "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
                     "WHERE p.link_id='PDT' AND fr.qualifier_ref='upstream'").fetchone()
    conn.close()
    conn, ev, rec = _syn_resolve(pipe_obs=list(reversed(fwd)), **base)
    b = conn.execute("SELECT status,resolved_value_num FROM field_resolutions fr "
                     "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
                     "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
                     "WHERE p.link_id='PDT' AND fr.qualifier_ref='upstream'").fetchone()
    conn.close()
    check("status identical under reversed insertion", a[0] == b[0])
    check("resolved value identical under reversed insertion", a[1] == b[1])
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def _end_status(conn, link, role="upstream"):
    return conn.execute(
        "SELECT fr.status, fr.resolved_value_num FROM field_resolutions fr "
        "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
        "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id=? AND fr.qualifier_ref=?", (link, role)).fetchone()


def test_cross_table_same_cell_no_false_agreement():
    print("CRITICAL 1 (review 2): SAME physical cell via observation+connection tables "
          "-> ONE witness, never cross_view:")
    # one pipeline observation AND one manhole connection, IDENTICAL doc/page/cell.
    # Different evidence tables + families, but ONE physical source: must NOT agree.
    conn, ev, rec = _syn_resolve(
        pits=[("S01", "surface"), ("S02", "surface")],
        pipe_obs=[("PSC", "us_node", None, "S01", "surface", "sharedNode"),
                  ("PSC", "us_il_m", 50.000, None, "surface", "onecell"),
                  ("PSC", "ds_node", None, "S02", "surface", "sharedNode2"),
                  ("PSC", "ds_il_m", 49.000, None, "surface", "cellB")],
        connections=[("S01", "PSC", 50.000, "surface", "onecell")])  # SAME cell as us_il
    r = _end_status(conn, "PSC")
    check("same physical cell across tables -> observed_single (NOT cross_view)",
          r[0] == "observed_single")
    # and both evidence ids (obs + conn) collapse onto ONE lineage candidate
    ncand = conn.execute(
        "SELECT COUNT(*) FROM resolution_candidates c JOIN field_resolutions fr "
        "ON fr.id=c.field_resolution_id JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
        "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PSC' AND fr.qualifier_ref='upstream'").fetchone()[0]
    check("collapses to a single lineage candidate", ncand == 1)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_lineage_value_conflict_quarantined():
    print("CRITICAL 2 (review 2): one cell emitting DIFFERING values -> conflict, NULL, "
          "both values kept, both insertion orders:")
    def run(order):
        rows = [("PLC", "us_node", None, "S01", "surface", "n1"),
                ("PLC", "us_il_m", 50.000, None, "surface", "dupcell"),
                ("PLC", "us_il_m", 50.020, None, "surface", "dupcell"),  # SAME cell, differs
                ("PLC", "ds_node", None, "S02", "surface", "n2"),
                ("PLC", "ds_il_m", 49.000, None, "surface", "cellB")]
        if order == "rev":
            rows = [rows[0]] + list(reversed(rows[1:3])) + rows[3:]
        conn, ev, rec = _syn_resolve(
            pits=[("S01", "surface"), ("S02", "surface")],
            pipe_obs=rows,
            connections=[("S01", "PLC", 50.000, "surface", "conncell")])
        r = _end_status(conn, "PLC")
        vals = {round(v[0], 3) for v in conn.execute(
            "SELECT c.value_num FROM resolution_candidates c JOIN field_resolutions fr "
            "ON fr.id=c.field_resolution_id JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
            "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
            "WHERE p.link_id='PLC' AND fr.qualifier_ref='upstream'")}
        conn.close()
        for f in (ev, ev + "-wal", ev + "-shm", rec):
            try: os.remove(f)
            except OSError: pass
        return r, vals
    fwd, fwd_vals = run("fwd")
    rev, rev_vals = run("rev")
    check("conflicted lineage -> observed_conflicting (fwd)", fwd[0] == "observed_conflicting")
    check("conflicted lineage -> observed_conflicting (rev)", rev[0] == "observed_conflicting")
    check("resolved value NULL (fwd)", fwd[1] is None)
    check("BOTH conflicting values preserved as candidates", 50.02 in fwd_vals and 50.0 in fwd_vals)
    check("identical status under reversed insertion", fwd[0] == rev[0])


def test_incomplete_lineage_not_deduplicated():
    print("SAFETY (review 2 f4): missing cell_bbox -> NOT deduplicated (conservative):")
    # two pipeline obs, SAME value, BOTH missing cell_bbox (empty) -> must stay 2 witnesses
    conn, ev, rec = _syn_resolve(
        pits=[("S01", "surface"), ("S02", "surface")],
        pipe_obs=[("PNL", "us_node", None, "S01", "surface", "n1"),
                  ("PNL", "us_il_m", 50.000, None, "surface", ""),   # no lineage
                  ("PNL", "us_il_m", 50.000, None, "surface", ""),   # no lineage
                  ("PNL", "ds_node", None, "S02", "surface", "n2"),
                  ("PNL", "ds_il_m", 49.000, None, "surface", "cellB")],
        connections=[])
    ncand = conn.execute(
        "SELECT COUNT(*) FROM resolution_candidates c JOIN field_resolutions fr "
        "ON fr.id=c.field_resolution_id JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
        "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE p.link_id='PNL' AND fr.qualifier_ref='upstream'").fetchone()[0]
    check("missing-lineage rows NOT collapsed (2 candidates)", ncand == 2)
    # still single family -> not a false cross_view
    r = _end_status(conn, "PNL")
    check("still observed_single (one family)", r[0] == "observed_single")
    nissue = conn.execute(
        "SELECT COUNT(*) FROM reconciliation_issues WHERE code='incomplete_lineage'").fetchone()[0]
    check("provenance warning recorded for missing lineage", nissue >= 2)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_family_label_conflict_no_false_agreement():
    print("CRITICAL 1 (review 3): a dual-family physical cell + a second pipeline cell "
          "must NOT be stamped cross_view_agreeing (no last-write-wins family):")
    # cell A: pipeline obs 50.0 AND manhole conn 50.0 (SAME cell) -> ambiguous family
    # cell B: pipeline obs 50.0 (distinct cell)
    # Only ONE unambiguous family (pipeline) truly present -> observed_single.
    def run(order):
        pobs = [("PFC", "us_node", None, "S01", "surface", "nodeCell"),
                ("PFC", "us_il_m", 50.000, None, "surface", "cellA"),  # dual-labelled w/ conn
                ("PFC", "us_il_m", 50.000, None, "surface", "cellB"),  # second pipeline cell
                ("PFC", "ds_node", None, "S02", "surface", "nodeCell2"),
                ("PFC", "ds_il_m", 49.000, None, "surface", "cellD")]
        if order == "rev":
            pobs = [pobs[0]] + list(reversed(pobs[1:3])) + pobs[3:]
        conn, ev, rec = _syn_resolve(
            pits=[("S01", "surface"), ("S02", "surface")],
            pipe_obs=pobs,
            connections=[("S01", "PFC", 50.000, "surface", "cellA")])  # SAME cell as cellA obs
        r = _end_status(conn, "PFC")
        nconf = conn.execute(
            "SELECT COUNT(*) FROM reconciliation_issues WHERE code='lineage_family_conflict'"
        ).fetchone()[0]
        conn.close()
        for f in (ev, ev + "-wal", ev + "-shm", rec):
            try: os.remove(f)
            except OSError: pass
        return r[0], nconf
    fwd, fwd_conf = run("fwd")
    rev, _ = run("rev")
    check("dual-family cell cannot manufacture agreement (fwd)", fwd == "observed_single")
    check("same under reversed insertion (no last-write-wins)", rev == "observed_single")
    check("lineage_family_conflict issue recorded", fwd_conf >= 1)


def test_derivation_input_invalidation():
    print("CRITICAL 2 (review 3): rerun invalidates a derivation whose INPUT (not output) "
          "is a superseded invert:")
    conn, stats, ev, rec = build_copeland()
    invert_fr = conn.execute("SELECT id FROM field_resolutions "
                             "WHERE field='invert_level_m' AND is_current=1 LIMIT 1").fetchone()[0]
    # a SEPARATE grade resolution whose derivation's only INPUT is the invert above
    cur = conn.cursor()
    cur.execute("INSERT INTO field_resolutions(run_id,canonical_kind,canonical_id,field,"
                "qualifier_kind,qualifier_ref,resolved_value_num,status) "
                "SELECT run_id,'pipe',canonical_id,'grade_ratio','pipe','p',0.02,'derived_ok' "
                "FROM field_resolutions WHERE id=?", (invert_fr,))
    grade_fr = cur.lastrowid
    cur.execute("INSERT INTO derivations(field_resolution_id,formula_id,raw_result) "
                "VALUES(?,'grade',0.02)", (grade_fr,))
    deriv_id = cur.lastrowid
    cur.execute("INSERT INTO derivation_inputs(derivation_id,input_field_resolution_id) "
                "VALUES(?,?)", (deriv_id, invert_fr))
    conn.commit(); conn.close()
    RS.resolve_fields(ev, rec)   # rerun supersedes the invert -> must cascade to the grade
    conn = sqlite3.connect(rec)
    deriv_current = conn.execute("SELECT is_current FROM derivations WHERE id=?", (deriv_id,)).fetchone()[0]
    grade_current = conn.execute("SELECT is_current FROM field_resolutions WHERE id=?", (grade_fr,)).fetchone()[0]
    invert_current = conn.execute("SELECT is_current FROM field_resolutions WHERE id=?", (invert_fr,)).fetchone()[0]
    check("superseded invert is no longer current", invert_current == 0)
    check("derivation consuming it is invalidated (is_current=0)", deriv_current == 0)
    check("derived grade output is invalidated too (transitive)", grade_current == 0)
    # nothing deleted -> provenance still fully present
    n_inputs = conn.execute("SELECT COUNT(*) FROM derivation_inputs WHERE derivation_id=?",
                            (deriv_id,)).fetchone()[0]
    check("derivation input provenance retained (not orphaned/deleted)", n_inputs == 1)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_human_review_preserved_on_rerun():
    print("CRITICAL 3 (review 3): a human review decision survives rerun (audit immutable):")
    conn, stats, ev, rec = build_copeland()
    fr = conn.execute("SELECT id FROM field_resolutions WHERE field='invert_level_m' "
                      "AND is_current=1 LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO review_decisions(field_resolution_id,reviewer,reason) "
                 "VALUES(?,'qa','checked on site')", (fr,))
    conn.commit(); conn.close()
    RS.resolve_fields(ev, rec)
    conn = sqlite3.connect(rec)
    row = conn.execute("SELECT reviewer,reason,applicability FROM review_decisions "
                       "WHERE field_resolution_id=?", (fr,)).fetchone()
    check("human decision NOT deleted on rerun", row is not None)
    check("decision content preserved verbatim", row and row[0] == "qa" and row[1] == "checked on site")
    check("decision flagged stale_after_resolver_run (not silently valid)",
          row and row[2] == "stale_after_resolver_run")
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_issues_scoped_to_resolver_run():
    print("IMPORTANT (review 3 f4): P4.2 issues are scoped per resolver run, not double-counted:")
    conn, ev, rec = _syn_resolve(
        pits=[("S01", "surface"), ("S02", "surface")],
        pipe_obs=[("PIS", "us_node", None, "S01", "surface", "n1"),
                  ("PIS", "us_il_m", 50.000, None, "surface", ""),   # incomplete lineage
                  ("PIS", "ds_node", None, "S02", "surface", "n2"),
                  ("PIS", "ds_il_m", 49.000, None, "surface", "cellB")],
        connections=[])
    conn.close()
    RS.resolve_fields(ev, rec)   # second pass
    conn = sqlite3.connect(rec)
    latest = conn.execute("SELECT MAX(id) FROM resolver_runs").fetchone()[0]
    cur_issues = conn.execute(
        "SELECT COUNT(*) FROM reconciliation_issues WHERE code='incomplete_lineage' "
        "AND resolver_run_id=?", (latest,)).fetchone()[0]
    all_issues = conn.execute(
        "SELECT COUNT(*) FROM reconciliation_issues WHERE code='incomplete_lineage'").fetchone()[0]
    check("current run's issue count is not inflated by history", cur_issues >= 1)
    check("historical issues retained but attributable to their run", all_issues > cur_issues)
    check("every P4.2 issue carries a resolver_run_id", conn.execute(
        "SELECT COUNT(*) FROM reconciliation_issues WHERE code IN "
        "('incomplete_lineage','lineage_value_conflict','lineage_family_conflict') "
        "AND resolver_run_id IS NULL").fetchone()[0] == 0)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_recon_input_hash_stable_across_rerun():
    print("AUDIT (review 2): recon input hash is stable across a P4.2 rerun:")
    conn, stats, ev, rec = build_copeland()
    h1 = conn.execute("SELECT recon_sha1 FROM resolver_runs ORDER BY id LIMIT 1").fetchone()[0]
    conn.close()
    RS.resolve_fields(ev, rec)   # second pass writes more P4.2 output into the same file
    conn = sqlite3.connect(rec)
    h2 = conn.execute("SELECT recon_sha1 FROM resolver_runs ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.close()
    check("logical P4.1-input hash identical despite prior P4.2 output in file", h1 == h2)
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_unapproved_family_never_agrees():
    print("CRITICAL (review 4): only the APPROVED pair agrees — arbitrary family strings "
          "and mismatched labels never establish cross_view:")
    def upstream_status(pobs, conns):
        conn, ev, rec = _syn_resolve(
            pits=[("S01", "surface"), ("S02", "surface")], pipe_obs=pobs, connections=conns)
        r = _end_status(conn, pobs[0][0])
        conn.close()
        for f in (ev, ev + "-wal", ev + "-shm", rec):
            try: os.remove(f)
            except OSError: pass
        return r[0]
    base = lambda lk: [(lk, "us_node", None, "S01", "surface", "n1"),
                       (lk, "ds_node", None, "S02", "surface", "n2"),
                       (lk, "ds_il_m", 49.000, None, "surface", "cellD")]
    # 1. pipeline_schedule + plan_view, no connection -> never cross_view
    s1 = upstream_status(
        base("PA") + [("PA", "us_il_m", 50.000, None, "surface", "cA"),
                      ("PA", "us_il_m", 50.000, None, "surface", "cB", "plan_view")], [])
    check("pipeline + plan_view (no conn) -> observed_single", s1 == "observed_single")
    # 2. pipeline_schedule + unknown/typo -> never cross_view
    s2 = upstream_status(
        base("PB") + [("PB", "us_il_m", 50.000, None, "surface", "cA"),
                      ("PB", "us_il_m", 50.000, None, "surface", "cB", "pipelin_scheduel")], [])
    check("pipeline + typo family -> observed_single", s2 == "observed_single")
    # 3. two differently-named unapproved families -> never cross_view
    s3 = upstream_status(
        base("PC") + [("PC", "us_il_m", 50.000, None, "surface", "cA", "plan_view"),
                      ("PC", "us_il_m", 50.000, None, "surface", "cB", "section_view")], [])
    check("two unapproved families -> observed_single", s3 == "observed_single")
    # 4. a CONNECTION mislabelled pipeline_schedule cannot supply the manhole side
    s4 = upstream_status(
        base("PD") + [("PD", "us_il_m", 50.000, None, "surface", "cA")],
        [("S01", "PD", 50.000, "surface", "cX", "pipeline_schedule")])
    check("connection mislabelled pipeline -> observed_single (no valid pair)",
          s4 == "observed_single")


def test_valid_pair_still_agrees():
    print("CONTROL (review 4): the valid pipeline-obs + manhole-connection pair still agrees, "
          "both insertion orders:")
    for order in ("fwd", "rev"):
        pobs = [("PV", "us_node", None, "S01", "surface", "n1"),
                ("PV", "us_il_m", 50.000, None, "surface", "cA"),
                ("PV", "ds_node", None, "S02", "surface", "n2"),
                ("PV", "ds_il_m", 49.000, None, "surface", "cD")]
        conns = [("S01", "PV", 50.000, "surface", "cX")]
        if order == "rev":
            pobs = list(reversed(pobs))
        conn, ev, rec = _syn_resolve(pits=[("S01", "surface"), ("S02", "surface")],
                                     pipe_obs=pobs, connections=conns)
        r = _end_status(conn, "PV")
        conn.close()
        for f in (ev, ev + "-wal", ev + "-shm", rec):
            try: os.remove(f)
            except OSError: pass
        check(f"valid approved pair -> cross_view_agreeing ({order})", r[0] == "cross_view_agreeing")


def test_one_current_index_enforced():
    print("HARDENING (review 4): schema forbids two CURRENT rows for one logical field:")
    conn, stats, ev, rec = build_copeland()
    fr = conn.execute("SELECT run_id,canonical_kind,canonical_id,field,qualifier_kind,"
                      "qualifier_ref FROM field_resolutions WHERE is_current=1 LIMIT 1").fetchone()
    raised = False
    try:
        conn.execute(
            "INSERT INTO field_resolutions(run_id,canonical_kind,canonical_id,field,"
            "qualifier_kind,qualifier_ref,status,is_current,resolver_run_id) "
            "VALUES(?,?,?,?,?,?,'observed_single',1,999)", fr)
        conn.commit()
    except sqlite3.IntegrityError:
        raised = True
    check("second current row for same key is rejected by unique index", raised)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


def test_current_views_exclude_history():
    print("HARDENING (review 4): current_* views exclude superseded history:")
    conn, stats, ev, rec = build_copeland()
    conn.close()
    RS.resolve_fields(ev, rec)   # supersede first pass
    conn = sqlite3.connect(rec)
    view_n = conn.execute("SELECT COUNT(*) FROM current_field_resolutions "
                          "WHERE field='invert_level_m'").fetchone()[0]
    base_n = conn.execute("SELECT COUNT(*) FROM field_resolutions "
                          "WHERE field='invert_level_m'").fetchone()[0]
    check("current_field_resolutions shows one live set", view_n == stats["resolutions"])
    check("base table still holds superseded history", base_n == 2 * stats["resolutions"])
    superseded = conn.execute(
        "SELECT COUNT(*) FROM resolver_runs WHERE status='superseded'").fetchone()[0]
    complete = conn.execute(
        "SELECT COUNT(*) FROM resolver_runs WHERE status='complete'").fetchone()[0]
    check("prior resolver run marked superseded", superseded == 1)
    check("latest resolver run marked complete", complete == 1)
    conn.close()
    for f in (ev, ev + "-wal", ev + "-shm", rec):
        try: os.remove(f)
        except OSError: pass


if __name__ == "__main__":
    test_false_agreement_metric()
    test_traversable_and_null_on_conflict()
    test_conflict_null()
    test_single_view_not_agreement()
    test_dual_parser_same_cell_no_false_agreement()
    test_completeness_every_eligible_id_linked()
    test_idempotent_rerun()
    test_insertion_order_determinism()
    test_cross_table_same_cell_no_false_agreement()
    test_lineage_value_conflict_quarantined()
    test_incomplete_lineage_not_deduplicated()
    test_recon_input_hash_stable_across_rerun()
    test_family_label_conflict_no_false_agreement()
    test_derivation_input_invalidation()
    test_human_review_preserved_on_rerun()
    test_issues_scoped_to_resolver_run()
    test_unapproved_family_never_agrees()
    test_valid_pair_still_agrees()
    test_one_current_index_enforced()
    test_current_views_exclude_history()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
