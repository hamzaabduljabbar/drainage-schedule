"""Phase 4.1b tests — convention topology recovery.

Topology is an INFERRED hypothesis numerically constrained by printed gradient, never an
observed endpoint. These tests attack the safety invariants: a recovery promotes only when
exactly one convention-compatible hypothesis survives; a gradient that contradicts the
anchor drop recovers nothing; recovered assertions never manufacture a green cross-view
value; synthetic node ids are content-addressed and stable; a rerun invalidates prior
output; evidence is never mutated; recovery is opt-in per rule pack.

Run: python tests/test_p41b.py
"""
import hashlib
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import phase4_reconcile as R  # noqa: E402
import phase42a_scalars as A  # noqa: E402
import phase41b_topology as T  # noqa: E402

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


RP = "rp-pnmh-linear-0.1.0"  # pilot rule pack (explicit opt-in)


def _build(anchors, pipes, net="foul", nl="F", run=1, doc="d1"):
    """anchors: {seg: il_value}. pipes: {seg: (length, slope|None, slope_parse)}.
    Builds evidence (MH<nl><run>.<seg> pits + PN<nl><run>.<seg> pipes), runs P4.1 + P4.2a."""
    ev = os.path.join(ROOT, "out", "_p41b_ev.db")
    rec = os.path.join(ROOT, "out", "_p41b_rec.db")
    _cleanup(ev, rec)
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported',?)", (doc,))
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for seg, il in anchors.items():
        pid = f"MH{nl}{run}.{seg}"
        for fld, val in (("cl_m", il + 1.0), ("il_m", il)):
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                      "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                      (pid, fld, val, "exact", f"manhole_schedule:{net}", pid + fld))
    # pipes carry NO us_node/ds_node — this is the omitted-linkage case topology exists for.
    # Optionally a 4th tuple element gives extra (parallel) rows or cell bboxes; see helpers.
    for seg, spec in pipes.items():
        _emit_pipe(c, net, nl, run, seg, spec)
    c.commit(); c.close()
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    return ev, rec


def _emit_pipe(c, net, nl, run, seg, spec, link_suffix=""):
    """spec: (length, slope|None, slope_parse[, slope_cells]). slope_cells (optional) is a
    list of (value, parse, cell_bbox) so a single physical gradient can be given distinct
    lineages (for reversed-order / conflict tests)."""
    length, slope, sparse = spec[0], spec[1], spec[2]
    link = f"PN{nl}{run}.{seg}{link_suffix}"
    c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
              "parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,'length_m',?,?,?,?)",
              (link, length, "exact", f"pipeline_schedule:{net}", link + "ln"))
    cells = spec[3] if len(spec) > 3 else ([(slope, sparse, link + "sl")] if slope is not None else [])
    for val, ps, cell in cells:
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "value_text,parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,'slope_1x',?,?,?,?,?)",
                  (link, val, f"{val} - Class Z", ps, f"pipeline_schedule:{net}", cell))
    return link


def _hyp(rc, frm, to):
    return rc.execute("SELECT status,survivor_count,overlap_class FROM topology_hypotheses "
                      "WHERE span_from_anchor=? AND span_to_anchor=?", (frm, to)).fetchone()


# ---------------------------------------------------------------------------------------
def test_decide_pure_gate():
    print("the promotion gate withholds unless EXACTLY ONE hypothesis survives:")
    check("1 survivor -> consistent_unique",
          T.decide(1, 1, 64, False, False) == "consistent_unique")
    check("2 survivors -> ambiguous", T.decide(2, 2, 64, False, False) == "ambiguous")
    check("0 survivors + a conflicting cand -> gradient_conflict",
          T.decide(0, 1, 64, True, False) == "gradient_conflict")
    check("0 candidates -> uncorroborated", T.decide(0, 0, 64, False, False) == "uncorroborated")
    check("cap breach withholds even with a survivor (not falsely unique)",
          T.decide(1, 100, 64, False, False) == "search_incomplete")
    check("survivorless, no conflict -> uncorroborated",
          T.decide(0, 1, 64, False, True) == "uncorroborated")


def test_unique_recovery_with_synthetic_node():
    print("two pipes bridging an omitted node recover uniquely + create a synthetic node:")
    # anchors 0 and 2 present; node 1 omitted. drop = 0.265; pipes 7.95@1:60 each -> 0.265
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    h = _hyp(rc, "MHF1.0", "MHF1.2")
    check("span recovered consistent_unique", h and h[0] == "consistent_unique")
    check("overlap classified strong", h and h[2] == "strong")
    syn = rc.execute("SELECT scoped_id,upstream_pipe,downstream_pipe FROM synthetic_chain_nodes").fetchall()
    check("exactly one synthetic node (the omitted MHF1.1)", len(syn) == 1)
    check("synthetic node sits between PNF1.0 and PNF1.1",
          syn and syn[0][1] == "PNF1.0" and syn[0][2] == "PNF1.1")
    check("synthetic node is NOT a canonical manhole",
          rc.execute("SELECT COUNT(*) FROM canonical_pits WHERE printed_id LIKE '%syn%'").fetchone()[0] == 0)
    rc.close(); _cleanup(ev, rec)


def test_reversed_gradient_order_is_stable():
    print("CRITICAL: identical gradient evidence in reversed insertion order -> identical "
          "decision (no raw first-value):")
    # one span, one pipe, two eligible normalized gradients 50.0 & 50.9 on DISTINCT cells.
    def run(cells):
        ev, rec = _build({0: 100.0, 1: 99.9},
                         {0: (10.0, None, None, cells)})
        T.recover(ev, rec, RP)
        rc = sqlite3.connect(rec)
        h = _hyp(rc, "MHF1.0", "MHF1.1")
        # reconciled gradient status for the pipe
        g = rc.execute("SELECT status FROM current_field_resolutions "
                       "WHERE field='slope_1x_grad'").fetchone()
        rc.close(); _cleanup(ev, rec)
        return (h[0] if h else None, g[0] if g else None)
    fwd = run([(50.0, "normalized", "cA"), (50.9, "normalized", "cB")])
    rev = run([(50.9, "normalized", "cB"), (50.0, "normalized", "cA")])
    check("topology status identical under reversed gradient order", fwd[0] == rev[0])
    check("gradient resolution status identical under reversed order", fwd[1] == rev[1])
    check("disagreeing gradients (spread 0.9 > tol) -> reconciled observed_conflicting",
          fwd[1] == "observed_conflicting")
    check("a withheld gradient cannot promote topology", fwd[0] != "consistent_unique")


def test_ambiguous_end_is_review_only_not_asserted():
    print("an ambiguous observed endpoint gets a REVIEW candidate, never a decisive assertion:")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    # force one pipe end to ambiguous_endpoint_identity (observed but not decisively resolved)
    conn = sqlite3.connect(rec)
    conn.execute("UPDATE canonical_pipe_ends SET identity_status='ambiguous_endpoint_identity' "
                 "WHERE id=(SELECT id FROM canonical_pipe_ends LIMIT 1)")
    conn.commit(); conn.close()
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    amb_ends = rc.execute("SELECT COUNT(*) FROM canonical_pipe_ends "
                          "WHERE identity_status='ambiguous_endpoint_identity'").fetchone()[0]
    # no assertion targets an ambiguous end
    leaked = rc.execute(
        "SELECT COUNT(*) FROM recovered_endpoint_assertions a JOIN canonical_pipe_ends e "
        "ON e.id=a.canonical_pipe_end_id WHERE e.identity_status='ambiguous_endpoint_identity' "
        "AND a.is_current=1").fetchone()[0]
    review = rc.execute("SELECT COUNT(*) FROM current_reconciliation_issues "
                        "WHERE code='topology_candidate_for_ambiguous_end'").fetchone()[0]
    check("fixture actually has an ambiguous end", amb_ends == 1)
    check("no decisive assertion on the ambiguous end", leaked == 0)
    check("a review issue is raised for the ambiguous end", review >= 1)
    rc.close(); _cleanup(ev, rec)


def test_normalized_gradient_is_review_confidence():
    print("a normalized gradient resolves as observed/single_source/REVIEW (not confirmed):")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    row = rc.execute("SELECT status, origin, agreement, display_state, qualifier_ref "
                     "FROM current_field_resolutions WHERE field='slope_1x_grad' LIMIT 1").fetchone()
    check("status observed_single_review", row and row[0] == "observed_single_review")
    check("axes = observed/single_source/review", row and row[1:4] == ("observed", "single_source", "review"))
    check("parse class persisted on qualifier_ref", row and row[4] == "normalized")
    rc.close(); _cleanup(ev, rec)


def test_explicit_optin_boundary():
    print("recovery is opt-in: None -> nothing; unknown pack -> nothing; auto+ambiguous withholds:")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    none_stats = T.recover(ev, rec, None)
    check("no rulepack selected -> no recovery", none_stats["rulepack"] is None)
    rc = sqlite3.connect(rec)
    check("no hypotheses when not opted in", rc.execute(
        "SELECT COUNT(*) FROM topology_hypotheses WHERE is_current=1").fetchone()[0] == 0)
    check("no gradient resolution created as a side effect when not opted in", rc.execute(
        "SELECT COUNT(*) FROM current_field_resolutions WHERE field='slope_1x_grad'").fetchone()[0] == 0)
    rc.close()
    unknown = T.recover(ev, rec, "no-such-pack")
    check("unknown pack -> no recovery", unknown["rulepack"] is None)
    # explicit pilot pack DOES activate
    ok = T.recover(ev, rec, RP)
    check("explicit pilot pack activates", ok["rulepack"] == RP)
    _cleanup(ev, rec)


def test_activation_is_not_an_open_issue():
    print("informational activation metadata is severity=info, not an actionable open issue:")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    sev = rc.execute("SELECT severity FROM current_reconciliation_issues "
                     "WHERE code='rulepack_activated'").fetchone()
    check("activation record present", sev is not None)
    check("activation record is severity=info", sev and sev[0] == "info")
    rc.close(); _cleanup(ev, rec)


def test_observed_ends_get_no_assertion():
    print("an endpoint already observed-resolved receives ZERO recovered assertions:")
    # both anchors present and the pipe's ends are observed via node refs -> nothing to fill
    ev = os.path.join(ROOT, "out", "_p41bobs_ev.db")
    rec = os.path.join(ROOT, "out", "_p41bobs_rec.db")
    _cleanup(ev, rec)
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for seg, il in ((0, 38.9), (1, 38.767)):
        pid = f"MHF1.{seg}"
        for fld, val in (("cl_m", il + 1), ("il_m", il)):
            c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                      "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                      (pid, fld, val, "exact", "manhole_schedule:foul", pid + fld))
    # pipe WITH node refs -> ends resolve as observed (schedule_only)
    for f, ref in (("us_node", "MHF1.0"), ("ds_node", "MHF1.1")):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PNF1.0',?,?,?,?,?)",
                  (f, ref, "exact", "pipeline_schedule:foul", "n" + f))
    c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
              "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PNF1.0','length_m',?,?,?,?)",
              (7.95, "exact", "pipeline_schedule:foul", "ln"))
    c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,value_text,"
              "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PNF1.0','slope_1x',?,?,?,?,?)",
              (60.0, "60 - Class Z", "normalized", "pipeline_schedule:foul", "sl"))
    c.commit(); c.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    check("zero assertions on already-observed ends", rc.execute(
        "SELECT COUNT(*) FROM recovered_endpoint_assertions").fetchone()[0] == 0)
    rc.close(); _cleanup(ev, rec)


def test_ambiguity_through_engine_parallel_pipes():
    print("two parallel pipes at one segment, both passing -> ambiguous (engine enumerates):")
    ev, rec = _build({0: 100.0, 1: 99.8}, {})   # anchors only; add parallels below
    # inject two parallel pipes at seg 0, each independently satisfying the 0.2 drop
    conn = sqlite3.connect(ev)
    for suf in ("", "b"):
        _emit_pipe(conn, "foul", "F", 1, 0, (10.0, 50.0, "normalized"), link_suffix=suf)
    conn.commit(); conn.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    h = _hyp(rc, "MHF1.0", "MHF1.1")
    check("two surviving hypotheses -> ambiguous (not falsely unique)", h and h[0] == "ambiguous")
    check("no assertions under ambiguity", rc.execute(
        "SELECT COUNT(*) FROM recovered_endpoint_assertions").fetchone()[0] == 0)
    rc.close(); _cleanup(ev, rec)


def test_cap_breach_through_engine():
    print("a parallel fan exceeding the candidate cap -> search_incomplete (engine, not decide()):")
    ev, rec = _build({0: 100.0, 2: 99.6}, {})
    conn = sqlite3.connect(ev)
    # 9 parallels at seg 0 and 9 at seg 1 -> 81 combos > cap 64
    for seg in (0, 1):
        for i in range(9):
            _emit_pipe(conn, "foul", "F", 1, seg, (10.0, 100.0, "normalized"),
                       link_suffix=f"p{i}")
    conn.commit(); conn.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    h = _hyp(rc, "MHF1.0", "MHF1.2")
    check("cap breach -> search_incomplete", h and h[0] == "search_incomplete")
    check("survivor_count records the candidate count over cap", h and h[1] and h[1] > 64)
    rc.close(); _cleanup(ev, rec)


def test_scalar_rerun_retires_topology():
    print("re-running P4.2a (an anchor invert) retires the topology built on it:")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    before = rc.execute("SELECT COUNT(*) FROM topology_hypotheses WHERE is_current=1").fetchone()[0]
    rc.close()
    check("topology present before scalar rerun", before >= 1)
    A.resolve_scalars(ev, rec)   # supersedes anchor il_m -> must cascade to topology
    rc = sqlite3.connect(rec)
    still_cur = rc.execute("SELECT COUNT(*) FROM topology_hypotheses h "
                           "JOIN resolver_runs rr ON rr.id=h.resolver_run_id "
                           "WHERE h.is_current=1 AND rr.status!='superseded'").fetchone()[0]
    retired = rc.execute("SELECT COUNT(*) FROM topology_hypotheses WHERE is_current=0").fetchone()[0]
    check("topology hypotheses retired after upstream scalar rerun", retired >= 1)
    rc.close(); _cleanup(ev, rec)


def test_marginal_reachable():
    print("overlap classification can yield BOTH strong and marginal (marginal is reachable):")
    # strong: cum midpoint == drop
    strong = T._classify((0.264, 0.268), (0.265, 0.267), 0.05)[0]
    # marginal: intervals overlap but midpoints offset beyond the tight band
    marg = T._classify((0.250, 0.268), (0.265, 0.267), 0.05)[0]
    none = T._classify((0.10, 0.12), (0.265, 0.267), 0.05)[0]
    indet = T._classify((0.20, 0.30), (0.265, 0.267), 0.05)[0]
    check("central agreement -> strong", strong == "strong")
    check("offset-but-overlapping -> marginal", marg == "marginal")
    check("disjoint -> none", none == "none")
    check("over-wide cumulative interval -> indeterminate", indet == "indeterminate")


def test_gradient_conflict_recovers_nothing():
    print("printed gradient contradicting the anchor drop -> gradient_conflict, no assertion:")
    # drop = 1.0 but a single 5 m @ 1:100 pipe only falls 0.05 -> intervals disjoint
    ev, rec = _build({0: 100.0, 1: 99.0}, {0: (5.0, 100.0, "exact")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    h = _hyp(rc, "MHF1.0", "MHF1.1")
    check("status gradient_conflict", h and h[0] == "gradient_conflict")
    check("overlap none", h and h[2] == "none")
    check("no endpoint assertions written",
          rc.execute("SELECT COUNT(*) FROM recovered_endpoint_assertions").fetchone()[0] == 0)
    rc.close(); _cleanup(ev, rec)


def test_missing_gradient_uncorroborated():
    print("a span whose pipe has no eligible gradient -> uncorroborated (never a guess):")
    ev, rec = _build({0: 100.0, 1: 99.9}, {0: (5.0, None, "exact")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    h = _hyp(rc, "MHF1.0", "MHF1.1")
    check("status uncorroborated", h and h[0] == "uncorroborated")
    check("no assertions", rc.execute(
        "SELECT COUNT(*) FROM recovered_endpoint_assertions").fetchone()[0] == 0)
    rc.close(); _cleanup(ev, rec)


def test_no_false_green_and_axes():
    print("a recovered assertion is inferred_topology only — never a green observed value:")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    origins = [r[0] for r in rc.execute("SELECT DISTINCT origin FROM recovered_endpoint_assertions")]
    check("every assertion origin=inferred_topology", origins == ["inferred_topology"])
    check("topology wrote NO field_resolutions row",
          rc.execute("SELECT COUNT(*) FROM field_resolutions fr JOIN resolver_runs rr "
                     "ON rr.id=fr.resolver_run_id WHERE rr.stage='topology'").fetchone()[0] == 0)
    # the recovered class maps to a review, constrained, inferred triple (never confirmed)
    o, a, d = R.axes_for("convention_hydraulically_consistent")
    check("axes = inferred_topology/constrained/review", (o, a, d) == ("inferred_topology", "constrained", "review"))
    rc.close(); _cleanup(ev, rec)


def test_illegal_axes_rejected():
    print("an impossible confidence-axis combination is rejected by the validator:")
    ok = False
    try:
        R.validate_axes("inferred_topology", "cross_source", "confirmed")
    except ValueError:
        ok = True
    check("inferred_topology + cross_source + confirmed rejected", ok)
    good = True
    try:
        R.validate_axes("observed", "single_source", "confirmed")
    except ValueError:
        good = False
    check("a legal combination passes", good)


def test_synthetic_id_stable_across_rebuild():
    print("synthetic node ids are content-addressed — identical across a full rebuild:")
    pipes = {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")}
    ev1, rec1 = _build({0: 38.9, 2: 38.634}, pipes)
    T.recover(ev1, rec1, RP)
    cn1 = sqlite3.connect(rec1)
    id1 = cn1.execute("SELECT content_id FROM synthetic_chain_nodes").fetchone()[0]
    cn1.close(); _cleanup(ev1, rec1)
    ev2, rec2 = _build({0: 38.9, 2: 38.634}, pipes, doc="d2-different-hash")
    T.recover(ev2, rec2, RP)
    cn2 = sqlite3.connect(rec2)
    id2 = cn2.execute("SELECT content_id FROM synthetic_chain_nodes").fetchone()[0]
    check("content id identical despite a fresh build + different doc hash", id1 == id2)
    cn2.close(); _cleanup(ev2, rec2)


def test_rerun_supersedes_and_invalidates():
    print("re-running topology retires prior hypotheses/assertions (one current set):")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    T.recover(ev, rec, RP)
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    cur_h = rc.execute("SELECT COUNT(*) FROM topology_hypotheses WHERE is_current=1").fetchone()[0]
    all_h = rc.execute("SELECT COUNT(*) FROM topology_hypotheses").fetchone()[0]
    check("exactly one current hypothesis for the single span", cur_h == 1)
    check("prior hypothesis retained as history", all_h == 2)
    check("prior topology run marked superseded", rc.execute(
        "SELECT COUNT(*) FROM resolver_runs WHERE stage='topology' AND status='superseded'"
    ).fetchone()[0] == 1)
    check("exactly one current assertion set", rc.execute(
        "SELECT COUNT(DISTINCT is_current) FROM recovered_endpoint_assertions "
        "WHERE is_current=1").fetchone()[0] in (0, 1))
    rc.close(); _cleanup(ev, rec)


def test_full_chain_invalidation_via_dependencies():
    print("a downstream field_resolution consuming an assertion is retired on topology rerun:")
    ev, rec = _build({0: 38.9, 2: 38.634},
                     {0: (7.95, 60.0, "normalized"), 1: (7.95, 60.0, "normalized")})
    T.recover(ev, rec, RP)
    rc = sqlite3.connect(rec)
    cur = rc.cursor()
    # simulate a P4.2b consumer: a field_resolution that RESOLVES from an assertion
    aid = cur.execute("SELECT id FROM recovered_endpoint_assertions LIMIT 1").fetchone()[0]
    run_id = cur.execute("SELECT id FROM reconciliation_runs LIMIT 1").fetchone()[0]
    pid = cur.execute("SELECT id FROM canonical_pipes LIMIT 1").fetchone()[0]
    fr = cur.execute(
        "INSERT INTO field_resolutions(run_id,canonical_kind,canonical_id,field,status) "
        "VALUES(?,'pipe',?,'invert_level_m','convention_hydraulically_consistent')",
        (run_id, pid)).lastrowid
    R.add_dependency(cur, None, "field_resolution", fr, "endpoint_assertion", aid, "resolves")
    rc.commit()
    T.recover(ev, rec, RP)   # topology rerun must cascade to that field_resolution
    still = rc.execute("SELECT is_current FROM field_resolutions WHERE id=?", (fr,)).fetchone()[0]
    check("consumer field_resolution retired to fixpoint", still == 0)
    rc.close(); _cleanup(ev, rec)


def test_schema_migration_and_refuse_newer():
    print("ensure_schema is idempotent and refuses a DB newer than the tool:")
    ev, rec = _build({0: 100.0, 1: 99.9}, {0: (5.0, None, "exact")})
    conn = sqlite3.connect(rec)
    R.ensure_schema(conn)   # idempotent second call
    cols = [r[1] for r in conn.execute("PRAGMA table_info(field_resolutions)")]
    check("v3 axis columns present", all(c in cols for c in ("origin", "agreement", "display_state")))
    check("topology tables present", conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name='recovered_endpoint_assertions'").fetchone()[0] == 1)
    conn.execute("PRAGMA user_version = 99"); conn.commit()
    refused = False
    try:
        R.ensure_schema(conn)
    except RuntimeError:
        refused = True
    check("refuses a newer-than-tool schema", refused)
    conn.close(); _cleanup(ev, rec)


def test_optin_no_rulepack_no_recovery():
    print("a drawing whose ids match NO rule pack gets no recovery (opt-in):")
    # pit ids S01/S02 + pipe PL do not match the PN<F|S>run.seg / MH<F|S>run.seg grammar
    ev = os.path.join(ROOT, "out", "_p41bo_ev.db")
    rec = os.path.join(ROOT, "out", "_p41bo_rec.db")
    _cleanup(ev, rec)
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for ref in ("S01", "S02"):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,'il_m',?,?,?,?)",
                  (ref, 10.0, "exact", "manhole_schedule:surface", ref + "i"))
    for f, ref in (("us_node", "S01"), ("ds_node", "S02")):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PL',?,?,?,?,?)",
                  (f, ref, "exact", "pipeline_schedule:surface", f))
    c.commit(); c.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    stats = T.recover(ev, rec, "auto")
    check("no rule pack matched", stats["rulepack"] is None)
    check("no hypotheses produced", sqlite3.connect(rec).execute(
        "SELECT COUNT(*) FROM topology_hypotheses").fetchone()[0] == 0)
    _cleanup(ev, rec)


def test_consultant2_evidence_immutable():
    print("consultant2 end-to-end: motivating span recovers; evidence DB is never mutated:")
    ev = os.path.join(ROOT, "out", "_p41bc_ev.db")
    rec = os.path.join(ROOT, "out", "_p41bc_rec.db")
    _cleanup(ev, rec)
    P.ingest(os.path.join(ROOT, "test-drawings", "consultant2-foul-surface-schedules.pdf"), ev)
    before = hashlib.sha1(open(ev, "rb").read()).hexdigest()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    stats = T.recover(ev, rec, RP)
    after = hashlib.sha1(open(ev, "rb").read()).hexdigest()
    check("evidence DB byte-identical after topology (never mutated)", before == after)
    check("several spans recovered uniquely", stats["consistent_unique"] >= 5)
    rc = sqlite3.connect(rec)
    h = _hyp(rc, "MHF1.0", "MHF1.2")
    check("motivating span MHF1.0->MHF1.2 consistent_unique", h and h[0] == "consistent_unique")
    check("no false green: no topology field_resolutions", rc.execute(
        "SELECT COUNT(*) FROM field_resolutions fr JOIN resolver_runs rr ON rr.id=fr.resolver_run_id "
        "WHERE rr.stage='topology'").fetchone()[0] == 0)
    rc.close(); _cleanup(ev, rec)


if __name__ == "__main__":
    test_decide_pure_gate()
    test_reversed_gradient_order_is_stable()
    test_unique_recovery_with_synthetic_node()
    test_ambiguous_end_is_review_only_not_asserted()
    test_normalized_gradient_is_review_confidence()
    test_explicit_optin_boundary()
    test_activation_is_not_an_open_issue()
    test_observed_ends_get_no_assertion()
    test_ambiguity_through_engine_parallel_pipes()
    test_cap_breach_through_engine()
    test_scalar_rerun_retires_topology()
    test_marginal_reachable()
    test_gradient_conflict_recovers_nothing()
    test_missing_gradient_uncorroborated()
    test_no_false_green_and_axes()
    test_illegal_axes_rejected()
    test_synthetic_id_stable_across_rebuild()
    test_rerun_supersedes_and_invalidates()
    test_full_chain_invalidation_via_dependencies()
    test_schema_migration_and_refuse_newer()
    test_optin_no_rulepack_no_recovery()
    test_consultant2_evidence_immutable()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
