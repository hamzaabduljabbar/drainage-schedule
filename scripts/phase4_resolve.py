"""Phase 4.2 — cross-view field reconciliation (experimental).

Runs AFTER P4.1 (phase4_reconcile.build_graph). Reads the read-only evidence DB and
the P4.1 reconciliation DB, and for each resolved canonical pipe-end reconciles the
INVERT from its independent witnesses:

  * the pipe-schedule end invert  (source family: pipeline_schedule)
  * the manhole connection invert (source family: manhole_schedule)

Two concepts, kept strictly separate (per review):

  * PHYSICAL LINEAGE — a printed source cell, identified by
    (document_sha1|document_id, page_index, normalized cell_bbox). It is INDEPENDENT of
    which evidence table (observation vs connection) or parser pathway emitted it: the
    same physical cell surfaced twice collapses to ONE witness. When any lineage field
    is missing, we do NOT deduplicate — we fall back to the evidence id and record a
    provenance warning (never infer "same cell" from missing data).
  * SOURCE FAMILY — the coarse independent document family, restricted to a VERSIONED
    allowlist {pipeline_schedule, manhole_schedule} AND bound to evidence kind (a pipe
    endpoint invert may only vote pipeline_schedule; a connection invert only
    manhole_schedule). Held as a SET per lineage (never last-write-wins). A cell claiming
    >1 eligible family is ambiguous; an unrecognized/mismatched label is retained for
    audit but excluded from independence. cross_view_agreeing requires the APPROVED PAIR
    to be present — not merely >=2 arbitrary family strings.

Rerun model: resolutions are IMMUTABLE per resolver run. A rerun inserts a fresh set and
marks the prior current rows is_current=0 / superseded_by_run=<new> — it never deletes.
Supersession propagates transitively to any derivation consuming a superseded resolution
(and that derivation's output). Human review decisions are preserved and only flagged
`stale_after_resolver_run`. Issues are scoped to the resolver run that raised them.

Rules:
  * within one lineage, every emitted value must agree (<= LINEAGE_DUP_TOL); if they
    disagree it is an extraction contradiction (lineage_value_conflict) and the endpoint
    cannot be cross_view_agreeing — its resolved value is NULL and every member value is
    preserved on its own candidate;
  * across lineages, agreement requires ALL distinct-lineage values in ONE tolerance
    cluster;
  * cross_view_agreeing only when >=2 distinct source FAMILIES agree; one family alone
    is observed_single; >1 cluster (or a lineage conflict) => observed_conflicting, NULL;
  * every candidate keeps ALL its member evidence ids AND values relationally.

This never mutates evidence. It records its own resolver_run (version + source hash +
tolerance + eligibility policy + a LOGICAL hash of the P4.1 input graph) and is
idempotent: rerunning transactionally replaces only this stage's own output and its
downstream dependents (derivations, review decisions), with FK enforcement on and
guaranteed connection cleanup.

Usage:
    python phase4_resolve.py <evidence.db> --recon <recon.db>
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phase4_reconcile as R  # noqa: E402  (shares normalize_node, eligibility, tol)

RESOLVE_VERSION = "phase4.2-0.5.0"
TOL = R.LEVEL_TOL
LINEAGE_DUP_TOL = 1e-6   # emissions of ONE physical cell must be numerically identical

# --- versioned source-family eligibility (review 4) --------------------------------
# Confidence is agreement between the pipe SCHEDULE endpoint invert and the manhole
# SCHEDULE connection invert — NOT "any two differently named source_view strings".
FAMILY_POLICY_VERSION = "famelig-1.0.0"
DECISIVE_FAMILIES = frozenset({"pipeline_schedule", "manhole_schedule"})
REQUIRED_PAIR = frozenset({"pipeline_schedule", "manhole_schedule"})
# a family claim is only structurally valid when it matches the evidence table it came
# from: pipe endpoint inverts are pipeline-schedule; connection inverts are manhole-schedule.
FAMILY_BY_KIND = {"observation": "pipeline_schedule", "connection": "manhole_schedule"}


def _eligible_family(claimed, evidence_kind):
    """Return the decisive family for a witness, or None if its claim is not eligible to
    establish independence (unrecognized label, or label inconsistent with evidence kind).
    """
    if claimed not in DECISIVE_FAMILIES:
        return None
    if FAMILY_BY_KIND.get(evidence_kind) != claimed:
        return None
    return claimed


def _one_cluster(values, tol):
    """True iff all values fall within tol of each other (single tolerance cluster)."""
    return (max(values) - min(values)) <= tol if values else False


def _family(source_view):
    """Coarse independent document family from a (possibly network-qualified) view."""
    return (source_view or "").split(":", 1)[0]


def _norm_bbox(cb):
    """Normalize a cell bbox to a stable form so formatting noise can't split lineage.
    JSON/number lists -> rounded tuple; opaque labels -> stripped string; empty -> None.
    """
    if cb is None:
        return None
    s = str(cb).strip()
    if not s:
        return None
    try:
        arr = json.loads(s)
        if isinstance(arr, (list, tuple)) and arr:
            return tuple(round(float(x), 3) for x in arr)
    except (ValueError, TypeError):
        pass
    return s


def _lineage(doc_ident, page_index, cell_bbox):
    """Physical printed-cell identity, INDEPENDENT of evidence table / parser pathway.
    Returns None when any field is missing (caller must NOT deduplicate in that case).
    """
    nb = _norm_bbox(cell_bbox)
    if doc_ident is None or page_index is None or nb is None:
        return None
    return (str(doc_ident), page_index, nb)


def _recon_input_hash(rc):
    """Logical hash over ONLY the P4.1 input graph tables — stable regardless of WAL
    state or any P4.2 output already written to the same file (audit-fingerprint fix).
    """
    h = hashlib.sha1()
    for tbl, cols in (
        ("reconciliation_runs", "id,algo_version,evidence_sha1"),
        ("canonical_pits", "id,network,scoped_id,printed_id,identity_status"),
        ("canonical_pipes", "id,network,link_id,identity_status"),
        ("canonical_pipe_ends",
         "id,canonical_pipe_id,endpoint_role,canonical_pit_id,identity_status"),
        ("identity_memberships",
         "id,canonical_kind,canonical_id,evidence_kind,evidence_id,relation"),
    ):
        for row in rc.execute(f"SELECT {cols} FROM {tbl} ORDER BY id"):
            h.update(repr(row).encode())
        h.update(b"|")
    return h.hexdigest()


def resolve_fields(evidence_db, recon_db):
    ev = R._ro_connect(evidence_db)
    # This stage re-reads the evidence DB and normalises structure ids (connection witnesses),
    # so it MUST restore the same locale profile + per-drawing override recorded at ingest — as a
    # separate process it would otherwise default to UK and silently drop every non-UK id (e.g. a
    # McHenry 'ST-A.01' connection), starving the two-witness cross-check.
    R.HP.set_profile(R.evidence_gate.read_profile_name(ev),
                     overrides=R.evidence_gate.read_profile_override(ev))
    rc = sqlite3.connect(recon_db)
    rc.execute("PRAGMA foreign_keys = ON")   # enforce, so orphan-creating deletes fail
    R.ensure_schema(rc)                       # migrate an older reused DB before touching it
    try:
        return _resolve(ev, rc, evidence_db)
    finally:
        ev.close()
        rc.close()


def _index_evidence(ev):
    """(net,link,role)->[witness]  and  (net,pit,link)->[witness], eligible only.
    Each witness: (value, evidence_kind, evidence_id, source_view, family, lineage_or_None).
    """
    pipe_il, conn_il = {}, {}
    for ref, f, vn, ps, sv, oid, pidx, sha, did, cb in ev.execute(
            "SELECT o.entity_ref,o.field,o.value_num,o.parse_status,o.source_view,o.id,"
            "pg.page_index,d.sha1,d.id,o.cell_bbox "
            "FROM observations o JOIN pages pg ON pg.id=o.page_id "
            "JOIN documents d ON d.id=pg.document_id "
            "WHERE o.entity_kind='pipe' AND o.field IN ('us_il_m','ds_il_m')"):
        if vn is None or ps not in R.DECIDE_NUMERIC:
            continue
        role = "upstream" if f == "us_il_m" else "downstream"
        lin = _lineage(sha or did, pidx, cb)
        pipe_il.setdefault((R._network_of(sv), ref, role), []).append(
            (vn, "observation", oid, sv, _family(sv), lin))
    for cid, pit, link, vn, ps, sv, pidx, sha, did, cb in ev.execute(
            "SELECT c.id,c.parent_pit_ref,c.link_ref,c.invert_num,c.parse_status,"
            "c.source_view,pg.page_index,d.sha1,d.id,c.cell_bbox "
            "FROM connection_observations c JOIN pages pg ON pg.id=c.page_id "
            "JOIN documents d ON d.id=pg.document_id"):
        if vn is None or ps not in R.DECIDE_NUMERIC or not link:
            continue
        npit = R.normalize_node(pit)[0]
        if not npit:
            continue
        lin = _lineage(sha or did, pidx, cb)
        conn_il.setdefault((R._network_of(sv), npit, link), []).append(
            (vn, "connection", cid, sv, _family(sv), lin))
    return pipe_il, conn_il


def _supersede_prior_output(cur, run_id, new_resolver_run):
    """Immutable-run rerun (no deletes): retire the prior CURRENT invert resolutions and
    everything that consumed them — including an inferred P4.2b topology invert that DEPENDED
    on this observed end's missing/conflicting state — via the GENERALIZED artifact closure."""
    stale = [r[0] for r in cur.execute(
        "SELECT id FROM field_resolutions WHERE run_id=? AND field='invert_level_m' "
        "AND is_current=1", (run_id,))]
    R.supersede_artifacts(cur, [("field_resolution", s) for s in stale], new_resolver_run)


def _issue(cur, run_id, resolver_run_id, cid, severity, code, detail):
    """Issues are scoped to the resolver run that raised them, so a rerun does not
    double-count history — current-output queries filter on the latest resolver_run_id."""
    cur.execute(
        "INSERT INTO reconciliation_issues(run_id,resolver_run_id,canonical_kind,"
        "canonical_id,severity,category,code,detail) VALUES(?,?,?,?,?,?,?,?)",
        (run_id, resolver_run_id, "pipe_end", cid, severity, "extraction", code, detail))


def _resolve(ev, rc, evidence_db):
    cur = rc.cursor()
    run_id = rc.execute(
        "SELECT id FROM reconciliation_runs ORDER BY id LIMIT 1").fetchone()[0]
    pipe_il, conn_il = _index_evidence(ev)

    resolver_run_id = cur.execute(
        "INSERT INTO resolver_runs(reconciliation_run,started_at,resolver_version,"
        "resolver_src_sha1,eligibility_version,family_policy_version,tolerance,"
        "evidence_sha1,recon_sha1,stage,status) VALUES(?,?,?,?,?,?,?,?,?,'resolve','running')",
        (run_id, datetime.now(timezone.utc).isoformat(), RESOLVE_VERSION,
         R._src_sha1("phase4_resolve.py"), R.ELIGIBILITY_VERSION, FAMILY_POLICY_VERSION,
         TOL, R._sha1_file(evidence_db), _recon_input_hash(rc))).lastrowid

    _supersede_prior_output(cur, run_id, resolver_run_id)
    # retire prior runs of THIS stage explicitly (even one that emitted only issues)
    R.supersede_prior_runs(cur, run_id, "resolve", resolver_run_id)

    stats = {"resolutions": 0, "cross_view_agreeing": 0, "observed_single": 0,
             "observed_conflicting": 0, "missing": 0}

    ends = rc.execute(
        "SELECT e.id, e.endpoint_role, p.network, p.link_id, pit.printed_id "
        "FROM canonical_pipe_ends e JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "LEFT JOIN canonical_pits pit ON pit.id=e.canonical_pit_id "
        "ORDER BY e.id").fetchall()

    for end_id, role, net, link, printed in ends:
        witnesses = list(pipe_il.get((net, link, role), []))
        if printed:
            witnesses += list(conn_il.get((net, printed, link), []))

        # group by PHYSICAL lineage (NOT evidence kind). Missing lineage -> conservative
        # per-evidence key so it can never falsely deduplicate.
        groups = {}
        for val, kind, eid, sv, fam, lin in witnesses:
            key = lin if lin is not None else ("_nolineage", kind, eid)
            if lin is None:
                _issue(cur, run_id, resolver_run_id, end_id, "warning",
                       "incomplete_lineage",
                       f"{kind}:{eid} missing physical-cell fields; not deduplicated")
            g = groups.setdefault(key, {"claimed": set(), "eligible": set(),
                                        "views": set(), "members": []})
            g["claimed"].add(fam)                        # raw source_view families (audit)
            elig = _eligible_family(fam, kind)           # bound to evidence kind (review 4)
            if elig is not None:
                g["eligible"].add(elig)
            g["views"].add(sv)
            g["members"].append((val, kind, eid))

        lineage_conflict = False
        for g in groups.values():
            vals = [m[0] for m in g["members"]]
            g["consistent"] = (max(vals) - min(vals)) <= LINEAGE_DUP_TOL
            g["val"] = vals[0]
            if not g["consistent"]:      # one cell, differing values -> contradiction
                lineage_conflict = True
                _issue(cur, run_id, resolver_run_id, end_id, "contradiction",
                       "lineage_value_conflict", f"one physical cell emitted {sorted(set(vals))}")
            # independence family: the ONE eligible, decisive, evidence-consistent family.
            #  * >1 eligible family in one cell   -> ambiguous (review 3 C1)
            #  * 0 eligible but a claim was made  -> unrecognized/mismatched (review 4)
            g["family"] = next(iter(g["eligible"])) if len(g["eligible"]) == 1 else None
            if len(g["eligible"]) > 1:
                _issue(cur, run_id, resolver_run_id, end_id, "warning",
                       "lineage_family_conflict",
                       f"one physical cell claims families {sorted(g['eligible'])}; "
                       "cannot establish independence")
            elif g["family"] is None and g["claimed"]:
                _issue(cur, run_id, resolver_run_id, end_id, "warning",
                       "ineligible_source_family",
                       f"claimed families {sorted(g['claimed'])} not decisive/"
                       "evidence-consistent; excluded from independence")

        distinct = sorted(
            groups.values(),
            key=lambda g: (g["family"] or "~ambiguous", g["val"], min(m[1:] for m in g["members"])))
        values = [g["val"] for g in distinct]
        # independence counts ONLY eligible, evidence-consistent, decisive families
        families = {g["family"] for g in distinct if g["family"] is not None}

        if not distinct:
            status, resolved = "missing", None
        elif lineage_conflict:
            status, resolved = "observed_conflicting", None
        elif _one_cluster(values, TOL):
            # agreement requires the APPROVED PAIR present (not merely >=2 arbitrary
            # family strings) — review 4.
            status = "cross_view_agreeing" if REQUIRED_PAIR <= families else "observed_single"
            pipe_vals = sorted(g["val"] for g in distinct if g["family"] == "pipeline_schedule")
            resolved = pipe_vals[0] if pipe_vals else min(values)
        else:
            status, resolved = "observed_conflicting", None

        cur.execute(
            "INSERT INTO field_resolutions(run_id,resolver_run_id,canonical_kind,"
            "canonical_id,field,qualifier_kind,qualifier_ref,resolved_value_num,unit,"
            "status) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (run_id, resolver_run_id, "pipe_end", end_id, "invert_level_m",
             "pipe_endpoint", role, resolved, "m", status))
        fr_id = cur.lastrowid
        rel = "conflicts" if status == "observed_conflicting" else "supports"

        for key, g in ((k, groups[k]) for k in
                       sorted(groups, key=lambda k: (groups[k]["family"] or "~ambiguous",
                                                     groups[k]["val"]))):
            lin_str = json.dumps(key if isinstance(key, tuple) else key, default=str)
            if g["consistent"]:
                # one candidate for the cell; ALL member evidence ids attached
                cur.execute(
                    "INSERT INTO resolution_candidates(field_resolution_id,value_num,"
                    "source_view,witness_group) VALUES(?,?,?,?)",
                    (fr_id, g["val"], ";".join(sorted(g["views"])), lin_str))
                cand_id = cur.lastrowid
                for val, kind, eid in g["members"]:
                    cur.execute(
                        "INSERT INTO resolution_evidence(candidate_id,evidence_kind,"
                        "evidence_id,relation) VALUES(?,?,?,?)", (cand_id, kind, eid, rel))
            else:
                # contradictory cell: one candidate PER member so every value is visible
                for val, kind, eid in g["members"]:
                    cur.execute(
                        "INSERT INTO resolution_candidates(field_resolution_id,value_num,"
                        "source_view,witness_group) VALUES(?,?,?,?)",
                        (fr_id, val, ";".join(sorted(g["views"])), lin_str))
                    cur.execute(
                        "INSERT INTO resolution_evidence(candidate_id,evidence_kind,"
                        "evidence_id,relation) VALUES(?,?,?,?)",
                        (cur.lastrowid, kind, eid, "conflicts"))

        stats["resolutions"] += 1
        stats[status] = stats.get(status, 0) + 1

    cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (resolver_run_id,))
    rc.commit()
    return stats


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence_db")
    ap.add_argument("--recon", required=True)
    args = ap.parse_args()
    print("P4.2 RESOLVE:", json.dumps(resolve_fields(args.evidence_db, args.recon), indent=2))
