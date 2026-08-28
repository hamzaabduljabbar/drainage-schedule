"""Phase 4.2a — scalar / anchor resolution.

Runs after P4.1 `build_graph`, before P4.1b topology and P4.2b endpoint resolution. It
turns every printed SCALAR field (manhole cover/invert/depth/dia, pipe length/gradient/dia)
into a first-class, fully-provenanced `field_resolutions` row so that later stages
(topology, derivation) consume RECONCILED anchors — never a raw first-value observation.

It reuses the exact safety model proven in P4.2:
  * eligible evidence only (parse_status ∈ DECIDE_NUMERIC = {exact}, value not null);
  * group by FULL physical lineage (document|page|normalized bbox), missing lineage falls
    back per-evidence so nothing is silently merged; ALL evidence ids retained;
  * within-lineage contradiction OR cross-lineage disagreement beyond the field tolerance
    => observed_conflicting (value NULL) — never a confident wrong scalar;
  * >=2 distinct source families agreeing => cross_view_agreeing, else observed_single.

Own immutable resolver run (stage='scalar'); reruns supersede prior scalar output through
the shared closure. Never mutates evidence.

Usage:
    python phase42a_scalars.py <evidence.db> --recon <recon.db>
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phase4_reconcile as R  # noqa: E402

SCALAR_VERSION = "phase4.2a-0.1.0"

# canonical entity kind -> {field: match tolerance}
SCALAR_FIELDS = {
    "pit":  {"cl_m": R.LEVEL_TOL, "il_m": R.LEVEL_TOL, "depth_m": 0.01,
             "chamber_dia_mm": 1.0},
    "pipe": {"length_m": 0.05, "slope_1x": 0.5, "dia_mm": 1.0},
}
_FIELD_LIST = sorted({f for m in SCALAR_FIELDS.values() for f in m})

# each scalar is only trusted from its AUTHORITATIVE schedule family — a plan_view or other
# label can never supply a scalar that later drives derivation (review C3, now at source).
FIELD_FAMILY = {
    "cl_m": "manhole_schedule", "il_m": "manhole_schedule", "depth_m": "manhole_schedule",
    "chamber_dia_mm": "manhole_schedule",
    "length_m": "pipeline_schedule", "slope_1x": "pipeline_schedule",
    "dia_mm": "pipeline_schedule",
}


def _entity_index(rc):
    """(kind, network, ref) -> canonical id, for pits (by printed_id) and pipes (by link)."""
    idx = {}
    for cid, net, pid in rc.execute(
            "SELECT id, network, printed_id FROM canonical_pits WHERE printed_id IS NOT NULL"):
        idx[("pit", net, pid)] = cid
    for cid, net, link in rc.execute("SELECT id, network, link_id FROM canonical_pipes"):
        idx[("pipe", net, link)] = cid
    return idx


# scalar parse classes we resolve. `exact` is confirmed-grade; `structured_heuristic` (a
# combined cover/depth cell the extractor split by position) is a faithful read of what is
# printed but INFERRED, so a resolution relying on it is downgraded to review (never confirmed).
_SCALAR_PARSE_OK = frozenset({"exact", "structured_heuristic"})


def _witnesses(ev):
    """(kind, network, ref, field) -> [(value, obs_id, source_view, family, lineage, parse)]."""
    out = {}
    for kind, ref, field, vn, ps, sv, oid, pidx, sha, did, cb in ev.execute(
            "SELECT o.entity_kind,o.entity_ref,o.field,o.value_num,o.parse_status,"
            "o.source_view,o.id,pg.page_index,d.sha1,d.id,o.cell_bbox "
            "FROM observations o JOIN pages pg ON pg.id=o.page_id "
            "JOIN documents d ON d.id=pg.document_id "
            "WHERE o.field IN (%s)" % ",".join("?" * len(_FIELD_LIST)), _FIELD_LIST):
        if vn is None or ps not in _SCALAR_PARSE_OK:
            continue
        if field not in SCALAR_FIELDS.get(kind, {}):
            continue
        if R.family_of(sv) != FIELD_FAMILY.get(field):   # authoritative family only
            continue
        net = R._network_of(sv)
        lin = R.lineage_key(sha or did, pidx, cb) or ("_nolineage", oid)
        out.setdefault((kind, net, ref, field), []).append(
            (vn, oid, sv, R.family_of(sv), lin, ps))
    return out


def _representative(values):
    """A stable, unbiased representative: the ACTUAL printed value nearest the median
    (tie-break by value). Order-independent and row-id-independent (so re-ingestion in a
    different order can't change it), central rather than min-biased, and never a fabricated
    mean — the reported number is always one that appears on the drawing."""
    s = sorted(values)
    n = len(s)
    med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0
    return min(s, key=lambda v: (abs(v - med), v))


def _resolve_one(witnesses, tol):
    """Return (status, value, groups). groups carry lineage + members for provenance.

    A scalar is filtered to ONE authoritative family (FIELD_FAMILY), so cross-family
    agreement is not reachable — a consistent scalar is at most `observed_single`. Any
    within- or cross-lineage disagreement beyond `tol` => `observed_conflicting` (value NULL).

    Representative-value policy: `_representative` (nearest-median printed value), applied
    within each lineage and then across lineages — no min bias, stable across re-ingestion.
    """
    groups = {}
    for val, oid, sv, fam, lin in witnesses:
        g = groups.setdefault(lin, {"lineage": lin, "families": set(), "members": []})
        g["families"].add(fam)
        g["members"].append((val, oid))
    conflict = False
    rep_vals = []
    for lin, g in groups.items():
        vals = [v for v, _ in g["members"]]
        g["consistent"] = (max(vals) - min(vals)) <= tol
        g["value"] = _representative(vals)         # within-lineage: central, not min
        if not g["consistent"]:
            conflict = True
        rep_vals.append(g["value"])
    if not rep_vals:
        return "missing", None, []
    if conflict or (max(rep_vals) - min(rep_vals)) > tol:
        return "observed_conflicting", None, list(groups.values())
    return "observed_single", _representative(rep_vals), list(groups.values())


def resolve_scalars(evidence_db, recon_db):
    ev = R._ro_connect(evidence_db)
    rc = sqlite3.connect(recon_db)
    rc.execute("PRAGMA foreign_keys = ON")
    R.ensure_schema(rc)
    try:
        return _resolve(ev, rc, evidence_db)
    finally:
        ev.close()
        rc.close()


def _resolve(ev, rc, evidence_db):
    cur = rc.cursor()
    run_id = rc.execute("SELECT id FROM reconciliation_runs ORDER BY id LIMIT 1").fetchone()[0]
    rr = cur.execute(
        "INSERT INTO resolver_runs(reconciliation_run,started_at,resolver_version,"
        "resolver_src_sha1,eligibility_version,tolerance,evidence_sha1,stage,status) "
        "VALUES(?,?,?,?,?,?,?,'scalar','running')",
        (run_id, datetime.now(timezone.utc).isoformat(), SCALAR_VERSION,
         R._src_sha1("phase42a_scalars.py"), R.ELIGIBILITY_VERSION, None,
         R._sha1_file(evidence_db))).lastrowid
    # supersede prior scalar output (its fields), then retire prior scalar runs explicitly
    qs = ",".join("?" * len(_FIELD_LIST))
    stale = [r[0] for r in cur.execute(
        f"SELECT id FROM field_resolutions WHERE run_id=? AND is_current=1 "
        f"AND field IN ({qs})", (run_id, *_FIELD_LIST))]
    # seed the GENERALIZED artifact closure so retiring a scalar (e.g. an anchor invert or a
    # length) also retires any topology hypothesis / assertion that consumed it (review HIGH).
    R.supersede_artifacts(cur, [("field_resolution", s) for s in stale], rr)
    R.supersede_prior_runs(cur, run_id, "scalar", rr)

    idx = _entity_index(rc)
    wits = _witnesses(ev)
    stats = {"resolutions": 0, "cross_view_agreeing": 0, "observed_single": 0,
             "observed_conflicting": 0}

    for (kind, net, ref, field), witnesses in sorted(wits.items()):
        cid = idx.get((kind, net, ref))
        if cid is None:
            continue   # a scalar for an entity the graph didn't canonicalize — skip safely
        tol = SCALAR_FIELDS[kind][field]
        # strip the parse-class tag for the shared resolver; use it to set confidence.
        core = [(v, oid, sv, fam, lin) for (v, oid, sv, fam, lin, _ps) in witnesses]
        parse_class = "exact" if all(w[5] == "exact" for w in witnesses) else "heuristic"
        status, value, groups = _resolve_one(core, tol)
        if status == "missing":
            continue
        # a value resolved from an inferred (structured_heuristic) read is review, not confirmed.
        if status == "observed_single" and parse_class == "heuristic":
            status = "observed_single_review"
        fr_id = R.insert_field_resolution(
            cur, run_id, rr, kind, cid, field,
            "pit_scalar" if kind == "pit" else "pipe_scalar", "", value, _unit(field), status)
        rel = "conflicts" if status == "observed_conflicting" else "supports"
        for g in groups:
            lin_str = json.dumps(g["lineage"], default=str)   # persist physical lineage
            fam_str = ";".join(sorted(g["families"]))
            if g["consistent"]:
                cur.execute("INSERT INTO resolution_candidates(field_resolution_id,value_num,"
                            "source_view,witness_group) VALUES(?,?,?,?)",
                            (fr_id, g["value"], fam_str, lin_str))
                cand = cur.lastrowid
                for _, oid in g["members"]:
                    cur.execute("INSERT INTO resolution_evidence(candidate_id,evidence_kind,"
                                "evidence_id,relation) VALUES(?,?,?,?)",
                                (cand, "observation", oid, rel))
            else:
                for val, oid in g["members"]:   # contradictory cell: one candidate per value
                    cur.execute("INSERT INTO resolution_candidates(field_resolution_id,"
                                "value_num,source_view,witness_group) VALUES(?,?,?,?)",
                                (fr_id, val, fam_str, lin_str))
                    cur.execute("INSERT INTO resolution_evidence(candidate_id,evidence_kind,"
                                "evidence_id,relation) VALUES(?,?,?,?)",
                                (cur.lastrowid, "observation", oid, "conflicts"))
        stats["resolutions"] += 1
        stats[status] = stats.get(status, 0) + 1

    cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (rr,))
    rc.commit()
    return stats


def _unit(field):
    return {"cl_m": "m", "il_m": "m", "depth_m": "m", "length_m": "m",
            "slope_1x": "1:x", "slope_1x_grad": "1:x", "dia_mm": "mm",
            "chamber_dia_mm": "mm"}.get(field, "")


# ---- normalized-gradient resolution (its own stage) ----------------------------------
# consultant2 gradients parse as `normalized` ("60 - Class Z") so the strict exact-only P4.2a
# does not resolve them. Rather than let a consumer read raw first-value observations (the
# exact bug class P4.2a exists to kill), this is a dedicated, lineage-aware resolution: it
# groups by full physical lineage, retains all evidence + the original source text, refuses
# contradictions (observed_conflicting), chooses the stable `_representative`, and exposes a
# real field_resolution id. Written under a DISTINCT field name so it never collides with an
# exact `slope_1x` resolution. It is OPT-IN via `parse_statuses` (a consumer's eligibility).
GRADIENT_VERSION = "phase4.2a-grad-0.1.0"
GRADIENT_FIELD = "slope_1x_grad"
GRADIENT_TOL = 0.5


def _gradient_witnesses(ev, parse_statuses):
    """(net, link) -> [(value, obs_id, source_view, family, lineage, text, parse_status)] for
    pipe slope_1x observations whose parse_status is in `parse_statuses`, authoritative
    family. `parse_statuses` is the CONSUMER'S eligibility policy (e.g. a rule pack's
    `gradient_parse_status`) — there is NO global default, so a stage that admits only exact
    gradients never silently ingests normalized ones."""
    out = {}
    for ref, vn, vt, ps, sv, oid, pidx, sha, did, cb in ev.execute(
            "SELECT o.entity_ref,o.value_num,o.value_text,o.parse_status,o.source_view,o.id,"
            "pg.page_index,d.sha1,d.id,o.cell_bbox FROM observations o "
            "JOIN pages pg ON pg.id=o.page_id JOIN documents d ON d.id=pg.document_id "
            "WHERE o.entity_kind='pipe' AND o.field='slope_1x'"):
        if vn is None or ps not in parse_statuses:
            continue
        if R.family_of(sv) != "pipeline_schedule":
            continue
        net = R._network_of(sv)
        lin = R.lineage_key(sha or did, pidx, cb) or ("_nolineage", oid)
        out.setdefault((net, ref), []).append((vn, oid, sv, R.family_of(sv), lin, vt, ps))
    return out


def resolve_gradients_on(ev, cur, run_id, parse_statuses):
    """Resolve pipe gradients on an ALREADY-OPEN reconciliation cursor + evidence connection,
    under the caller's explicit `parse_statuses` eligibility. Confidence honours the parse
    class: a resolution that consumed any `normalized` witness is written as
    `observed_single_review` (origin=observed, agreement=single_source, display_state=review)
    and never as confirmed; a purely-exact resolution stays `observed_single`. The winning
    parse class is persisted on the resolution's `qualifier_ref`. Own `stage='scalar_gradient'`
    run; retires prior gradient output through the generalized closure."""
    rr = cur.execute(
        "INSERT INTO resolver_runs(reconciliation_run,started_at,resolver_version,"
        "resolver_src_sha1,eligibility_version,evidence_sha1,stage,status) "
        "VALUES(?,?,?,?,?,?,'scalar_gradient','running')",
        (run_id, datetime.now(timezone.utc).isoformat(), GRADIENT_VERSION,
         R._src_sha1("phase42a_scalars.py"), R.ELIGIBILITY_VERSION, None)).lastrowid
    stale = [r[0] for r in cur.execute(
        "SELECT id FROM field_resolutions WHERE run_id=? AND is_current=1 AND field=?",
        (run_id, GRADIENT_FIELD))]
    R.supersede_artifacts(cur, [("field_resolution", s) for s in stale], rr)
    R.supersede_prior_runs(cur, run_id, "scalar_gradient", rr)

    idx = _entity_index(cur)
    wits = _gradient_witnesses(ev, parse_statuses)
    stats = {"resolutions": 0, "observed_single": 0, "observed_single_review": 0,
             "observed_conflicting": 0}
    for (net, ref), witnesses in sorted(wits.items()):
        cid = idx.get(("pipe", net, ref))
        if cid is None:
            continue
        core = [(v, oid, sv, fam, lin) for (v, oid, sv, fam, lin, _t, _p) in witnesses]
        status, value, groups = _resolve_one(core, GRADIENT_TOL)
        if status == "missing":
            continue
        # parse-class provenance: any normalized witness -> review confidence.
        parse_class = "exact" if all(p == "exact" for *_r, p in witnesses) else "normalized"
        if status == "observed_single" and parse_class == "normalized":
            status = "observed_single_review"
        fr_id = R.insert_field_resolution(cur, run_id, rr, "pipe", cid, GRADIENT_FIELD,
                                          "pipe_scalar", parse_class, value,
                                          _unit(GRADIENT_FIELD), status)
        text_by_oid = {oid: t for (_v, oid, _sv, _f, _l, t, _p) in witnesses}
        rel = "conflicts" if status == "observed_conflicting" else "supports"
        for g in groups:
            lin_str = json.dumps(g["lineage"], default=str)
            fam_str = ";".join(sorted(g["families"]))
            for val, oid in g["members"]:
                cur.execute("INSERT INTO resolution_candidates(field_resolution_id,"
                            "value_num,value_text,source_view,witness_group) VALUES(?,?,?,?,?)",
                            (fr_id, val, text_by_oid.get(oid), fam_str, lin_str))
                cur.execute("INSERT INTO resolution_evidence(candidate_id,evidence_kind,"
                            "evidence_id,relation) VALUES(?,?,?,?)",
                            (cur.lastrowid, "observation", oid,
                             rel if g["consistent"] else "conflicts"))
        stats["resolutions"] += 1
        stats[status] = stats.get(status, 0) + 1
    cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (rr,))
    return stats


def resolve_gradients(evidence_db, recon_db, parse_statuses):
    """Standalone wrapper (CLI/tests). `parse_statuses` is REQUIRED — the eligibility policy
    is always the caller's explicit decision, never a hidden global default."""
    ev = R._ro_connect(evidence_db)
    rc = sqlite3.connect(recon_db)
    rc.execute("PRAGMA foreign_keys = ON")
    R.ensure_schema(rc)
    try:
        cur = rc.cursor()
        run_id = rc.execute(
            "SELECT id FROM reconciliation_runs ORDER BY id LIMIT 1").fetchone()[0]
        stats = resolve_gradients_on(ev, cur, run_id, parse_statuses)
        rc.commit()
        return stats
    finally:
        ev.close()
        rc.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence_db")
    ap.add_argument("--recon", required=True)
    args = ap.parse_args()
    import json
    print("P4.2a SCALARS:", json.dumps(resolve_scalars(args.evidence_db, args.recon), indent=2))
