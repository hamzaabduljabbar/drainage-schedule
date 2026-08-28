"""Phase 5 tests — the Excel schedule must reflect reconciliation truthfully.

Key safety property carried into the OUTPUT: a withheld (conflicting) invert must be
blank in the sheet and flagged, never printed; a HIGH cell must equal the resolved value;
printed-only columns must be marked unverified. Run: python tests/test_p5.py
"""
import os
import sqlite3
import sys

from openpyxl import load_workbook

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import phase4_reconcile as R  # noqa: E402
import phase4_resolve as RS  # noqa: E402
import phase42a_scalars as A  # noqa: E402
import phase5_schedule as S  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _build():
    ev = os.path.join(ROOT, "out", "_p5_ev.db")
    rec = os.path.join(ROOT, "out", "_p5_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5_sched.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    P.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), ev)
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    RS.resolve_fields(ev, rec)
    stats = S.build_schedule(ev, rec, xlsx)
    return xlsx, rec, stats, (ev, rec, xlsx)


def test_schedule_matches_reconciliation():
    print("Copeland schedule reflects reconciliation:")
    xlsx, rec, stats, files = _build()
    check("workbook written", os.path.exists(xlsx))
    wb = load_workbook(xlsx)
    check("has Pipe Schedule + Manhole Schedule + Legend sheets",
          {"Pipe Schedule", "Manhole Schedule", "Legend & Confidence"} <= set(wb.sheetnames))
    ws = wb["Pipe Schedule"]
    data_rows = ws.max_row - 1
    check("one row per canonical pipe", data_rows == stats["pipes"])

    # confidence counts in the sheet match the resolver's stamps
    conn = sqlite3.connect(rec)
    hi = conn.execute("SELECT COUNT(*) FROM current_field_resolutions "
                      "WHERE field='invert_level_m' AND status='cross_view_agreeing'").fetchone()[0]
    conn.close()
    sheet_high = sum(1 for row in ws.iter_rows(min_row=2, values_only=True)
                     for c in (row[5], row[7]) if c == "HIGH")
    check("HIGH cells in sheet == cross_view_agreeing count", sheet_high == hi == stats["HIGH"])
    for f in files:
        try: os.remove(f)
        except OSError: pass


def test_conflict_value_withheld_in_output():
    print("SAFETY: a conflicting invert is BLANK + flagged in the sheet (never printed):")
    # forge a recon DB with one conflicting endpoint via the synthetic P4.2 harness path
    ev = os.path.join(ROOT, "out", "_p5c_ev.db")
    rec = os.path.join(ROOT, "out", "_p5c_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5c.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for ref in ("S01", "S02"):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                  (ref, "cl_m", 100.0, "exact", "manhole_schedule:surface", ref + "c"))
    pn = [("PX", "us_node", None, "S01", "n1"), ("PX", "us_il_m", 50.000, None, "cA"),
          ("PX", "ds_node", None, "S02", "n2"), ("PX", "ds_il_m", 49.000, None, "cB")]
    for ref, field, num, txt, cell in pn:
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "value_text,parse_status,source_view,cell_bbox) VALUES(1,'pipe',?,?,?,?,?,?,?)",
                  (ref, field, num, txt, "exact", "pipeline_schedule:surface", cell))
    # connection 20mm off the printed us invert -> observed_conflicting
    c.execute("INSERT INTO connection_observations(page_id,parent_pit_ref,slot_index,link_ref,"
              "role,invert_num,parse_status,source_view,cell_bbox) VALUES(1,?,?,?,?,?,?,?,?)",
              ("S01", 0, "PX", "unknown", 50.020, "exact", "manhole_schedule:surface", "cc"))
    c.commit(); c.close()
    R.build_graph(ev, rec)
    A.resolve_scalars(ev, rec)
    RS.resolve_fields(ev, rec)
    S.build_schedule(ev, rec, xlsx)
    ws = load_workbook(xlsx)["Pipe Schedule"]
    row = next(r for r in ws.iter_rows(min_row=2, values_only=True) if r[1] == "PX")
    us_val, us_conf, notes = row[4], row[5], row[-1]
    check("upstream invert cell is blank (value withheld)", us_val in (None, ""))
    check("upstream confidence marked CONFLICT", us_conf == "CONFLICT")
    check("note tells the estimator to verify manually", "verify manually" in (notes or ""))
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass


def test_recovered_nodes_and_structure():
    print("WORKBOOK (review): recovered canonical nodes present; structured Connections; summary:")
    import phase43_derive as D
    ev = os.path.join(ROOT, "out", "_p5w_ev.db")
    rec = os.path.join(ROOT, "out", "_p5w_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5w.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    P.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), ev)
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec); RS.resolve_fields(ev, rec); D.derive(ev, rec)
    stats = S.build_schedule(ev, rec, xlsx)
    wb = load_workbook(xlsx)
    check("has Run Summary + Connections sheets",
          {"Run Summary", "Connections"} <= set(wb.sheetnames))
    ws = wb["Pipe Schedule"]
    nodes = set()
    for row in ws.iter_rows(min_row=2, values_only=True):
        nodes.add(row[2]); nodes.add(row[3])
    check("recovered canonical node S05 appears (not blank)", "S05" in nodes)
    check("recovered canonical node S06 appears (not blank)", "S06" in nodes)
    # no populated cell is left blank where P4.1 recovered an identity
    blank_nodes = sum(1 for row in ws.iter_rows(min_row=2, values_only=True)
                      for c in (row[2], row[3]) if c in (None, ""))
    check("no blank endpoint node on any pipe row", blank_nodes == 0)
    check("Connections sheet has one row per connection", wb["Connections"].max_row - 1 >= 20)
    # run summary reconciles to DB confidence counts
    summ = "\n".join(str(c.value) for c in wb["Run Summary"]["A"] if c.value)
    check("summary reports the HIGH count matching the sheet", f"HIGH {stats['HIGH']}" in summ)
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass


def test_p42_issue_survives_p43():
    print("WORKBOOK (review 2 HIGH2): a P4.2 issue stays visible after P4.3 runs:")
    import phase43_derive as D
    ev = os.path.join(ROOT, "out", "_p5i_ev.db")
    rec = os.path.join(ROOT, "out", "_p5i_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5i.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    P.ingest(os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf"), ev)
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec); RS.resolve_fields(ev, rec)
    # stamp a P4.2-stage issue on the current P4.2 resolver run
    conn = sqlite3.connect(rec)
    p42_run = conn.execute("SELECT MAX(id) FROM resolver_runs").fetchone()[0]
    pipe_id = conn.execute("SELECT id FROM canonical_pipes LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO reconciliation_issues(run_id,resolver_run_id,canonical_kind,"
                 "canonical_id,severity,category,code,detail) VALUES(1,?,?,?,?,?,?,?)",
                 (p42_run, "pipe", pipe_id, "warning", "engineering", "p42_probe", "x"))
    conn.commit(); conn.close()
    D.derive(ev, rec)   # a LATER stage run — must NOT hide the P4.2 issue
    conn = sqlite3.connect(rec)
    visible = conn.execute("SELECT COUNT(*) FROM current_reconciliation_issues "
                           "WHERE code='p42_probe'").fetchone()[0]
    check("P4.2 issue still current after P4.3 run (not hidden by newer run)", visible == 1)
    conn.close()
    S.build_schedule(ev, rec, xlsx)
    summ = "\n".join(str(c.value) for c in load_workbook(xlsx)["Run Summary"]["A"] if c.value)
    check("P4.2 issue appears in the workbook Run Summary", "p42_probe" in summ)
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass


def test_disputed_identity_marked_provisional():
    print("WORKBOOK (review 3): a disputed endpoint identity shows (provisional) + flag:")
    from openpyxl.styles import PatternFill  # noqa: F401
    ev = os.path.join(ROOT, "out", "_p5d_ev.db")
    rec = os.path.join(ROOT, "out", "_p5d_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5d.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    # minimal evidence so P5 can open the evidence db
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    c.commit(); c.close()
    # hand-build a reconciliation DB with ONE pipe whose downstream identity is disputed.
    # Populate the source-linkage the same way build_graph does, so P5's artifact-match
    # preflight recognises this rec as built from THIS evidence.
    import evidence_gate as _G
    conn = R.init_out(rec)
    cur = conn.cursor()
    cur.execute("INSERT INTO reconciliation_runs(algo_version,ingest_config_hash,"
                "evidence_ingest_run,evidence_sha1) VALUES('t','syn',1,?)", (_G._sha1_file(ev),))
    cur.execute("INSERT INTO canonical_pits(run_id,network,scoped_id,printed_id,identity_status)"
                " VALUES(1,'surface','S01','S01','exact')")
    up = cur.lastrowid
    cur.execute("INSERT INTO canonical_pits(run_id,network,scoped_id,printed_id,identity_status)"
                " VALUES(1,'surface','S09','S09','ambiguous')")
    dn = cur.lastrowid
    cur.execute("INSERT INTO canonical_pipes(run_id,network,link_id,identity_status) "
                "VALUES(1,'surface','PD','ok')")
    pipe = cur.lastrowid
    cur.execute("INSERT INTO canonical_pipe_ends(canonical_pipe_id,endpoint_role,"
                "canonical_pit_id,identity_status) VALUES(?,?,?,?)",
                (pipe, "upstream", up, "cross_view_exact"))
    cur.execute("INSERT INTO canonical_pipe_ends(canonical_pipe_id,endpoint_role,"
                "canonical_pit_id,identity_status) VALUES(?,?,?,?)",
                (pipe, "downstream", dn, "conflicting_identity"))
    conn.commit(); conn.close()
    S.build_schedule(ev, rec, xlsx)
    ws = load_workbook(xlsx)["Pipe Schedule"]
    row = next(r for r in ws.iter_rows(min_row=2) if r[1].value == "PD")
    us_cell, ds_cell, notes = row[2], row[3], row[-1]
    check("safe upstream identity shown plainly (S01)", us_cell.value == "S01")
    check("disputed downstream identity marked provisional", "provisional" in (ds_cell.value or ""))
    check("disputed node cell flagged red",
          ds_cell.fill is not None and ds_cell.fill.fgColor.rgb.endswith("FFC7CE"))
    check("note asks to verify the disputed node", "identity disputed" in (notes.value or ""))
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass


def test_conflicting_scalar_withheld_in_workbook():
    print("WORKBOOK (review): a conflicting printed length is WITHHELD in Excel, not first-value:")
    ev = os.path.join(ROOT, "out", "_p5s_ev.db")
    rec = os.path.join(ROOT, "out", "_p5s_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5s.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for ref in ("S01", "S02"):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit',?,?,?,?,?,?)",
                  (ref, "cl_m", 100.0, "exact", "manhole_schedule:surface", ref + "c"))
    for f, ref in (("us_node", "S01"), ("ds_node", "S02")):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PL',?,?,?,?,?)",
                  (f, ref, "exact", "pipeline_schedule:surface", f))
    for val, cell in ((10.0, "cA"), (20.0, "cB")):   # two disagreeing lengths -> conflict
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pipe','PL','length_m',?,?,?,?)",
                  (val, "exact", "pipeline_schedule:surface", cell))
    c.commit(); c.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec); RS.resolve_fields(ev, rec)
    S.build_schedule(ev, rec, xlsx)
    ws = load_workbook(xlsx)["Pipe Schedule"]
    row = next(r for r in ws.iter_rows(min_row=2, values_only=True) if r[1] == "PL")
    length_cell, notes = row[9], row[-1]
    check("length is WITHHELD (blank), not the first raw value 10", length_cell in (None, ""))
    check("a scalar-conflict note is present", "withheld" in (notes or ""))
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass


def test_manhole_network_scoped_no_contamination():
    print("WORKBOOK (review 2 HIGH): foul MH1 + surface MH1 -> two network-labelled rows, "
          "no cross-network field/type bleed:")
    ev = os.path.join(ROOT, "out", "_p5n_ev.db")
    rec = os.path.join(ROOT, "out", "_p5n_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5n.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for net, cover, mtype in (("foul", 40.0, "Type A"), ("surface", 50.0, "Type B")):
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit','MH1','cl_m',?,?,?,?)",
                  (cover, "exact", f"manhole_schedule:{net}", "cl" + net))
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_text,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit','MH1','mh_type',?,?,?,?)",
                  (mtype, "exact", f"manhole_schedule:{net}", "ty" + net))
    c.commit(); c.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    S.build_schedule(ev, rec, xlsx)
    ws = load_workbook(xlsx)["Manhole Schedule"]
    rows = {(r[0], r[1]): (r[2], r[3]) for r in ws.iter_rows(min_row=2, values_only=True)}
    check("two rows, one per network", ("foul", "MH1") in rows and ("surface", "MH1") in rows)
    check("foul MH1 keeps its OWN cover 40 + type A", rows[("foul", "MH1")] == ("Type A", 40.0))
    check("surface MH1 keeps its OWN cover 50 + type B", rows[("surface", "MH1")] == ("Type B", 50.0))
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass


def test_manhole_conflict_withheld_and_summarized():
    print("WORKBOOK (review 2 MEDIUM): a conflicting manhole invert is withheld + noted + "
          "counted in Run Summary:")
    ev = os.path.join(ROOT, "out", "_p5m_ev.db")
    rec = os.path.join(ROOT, "out", "_p5m_rec.db")
    xlsx = os.path.join(ROOT, "out", "_p5m.xlsx")
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass
    c = P.init_db(ev)
    c.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    c.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(1,'syn','supported','h')")
    c.execute("INSERT INTO pages(document_id,page_index,is_raster,status) VALUES(1,0,0,'supported')")
    for il, cell in ((38.5, "iA"), (39.9, "iB")):   # two disagreeing manhole inverts
        c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
                  "parse_status,source_view,cell_bbox) VALUES(1,'pit','MH9','il_m',?,?,?,?)",
                  (il, "exact", "manhole_schedule:surface", cell))
    c.execute("INSERT INTO observations(page_id,entity_kind,entity_ref,field,value_num,"
              "parse_status,source_view,cell_bbox) VALUES(1,'pit','MH9','cl_m',41.0,'exact',"
              "'manhole_schedule:surface','clx')")
    c.commit(); c.close()
    R.build_graph(ev, rec); A.resolve_scalars(ev, rec)
    S.build_schedule(ev, rec, xlsx)
    wb = load_workbook(xlsx)
    ws = wb["Manhole Schedule"]
    row = next(r for r in ws.iter_rows(min_row=2, values_only=True) if r[1] == "MH9")
    inv_cell, note = row[4], row[-1]
    check("conflicting invert withheld (blank)", inv_cell in (None, ""))
    check("manhole row has an explanatory note", "withheld" in (note or "") and "invert" in (note or ""))
    summ = "\n".join(str(cc.value) for cc in wb["Run Summary"]["A"] if cc.value)
    check("Run Summary counts the withheld scalar conflict", "pit il_m: 1" in summ)
    for f in (ev, ev + "-wal", ev + "-shm", rec, xlsx):
        try: os.remove(f)
        except OSError: pass


if __name__ == "__main__":
    test_schedule_matches_reconciliation()
    test_conflict_value_withheld_in_output()
    test_recovered_nodes_and_structure()
    test_p42_issue_survives_p43()
    test_disputed_identity_marked_provisional()
    test_conflicting_scalar_withheld_in_workbook()
    test_manhole_network_scoped_no_contamination()
    test_manhole_conflict_withheld_and_summarized()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
