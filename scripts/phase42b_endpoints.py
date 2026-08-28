"""Phase 4.2b — endpoint resolution from recovered topology.

Turns the `recovered_endpoint_assertions` of a UNIQUE surviving topology hypothesis (P4.1b)
into first-class endpoint `field_resolutions`, so P5/P4.3 consume a uniform resolution surface
instead of special-casing assertions. This is the SEPARATE POLICY PATH the architecture
review required: a recovered value enters through `origin='inferred_topology'` and can at most
be `convention_hydraulically_consistent` (origin=inferred_topology, agreement=constrained,
display_state=review) — it can NEVER manufacture a `cross_view_agreeing` observed value.

Hard invariants:
  * ADDITIVE ONLY. If P4.2 already produced a current OBSERVED endpoint invert for an end,
    the recovered value is withheld (never overwrites observation) and an audit issue records
    that the observation was kept. Recovery fills only ends observation left unresolved.
  * Written under a DISTINCT field (`invert_level_m_topology`) so it is never mistaken for an
    observed `invert_level_m`; P4.3's eligibility (`observed_single`/`cross_view_agreeing`)
    therefore never consumes it, and it never collides with the observed resolution's key.
  * ANCHOR endpoints only carry an invert (the P4.2a-reconciled anchor value the span was
    constrained through). SYNTHETIC intermediate endpoints have NULL — their invert is left
    for P4.3 to DERIVE, never asserted here.
  * Every resolution records a `resolves` dependency edge FROM its endpoint assertion, so a
    topology rerun (retiring the assertion) retires this resolution through the shared closure.
  * Own immutable run (`stage='endpoint'`); a rerun supersedes prior P4.2b output.

Usage:
    python phase42b_endpoints.py <evidence.db> --recon <recon.db>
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

ENDPOINT_VERSION = "phase4.2b-0.2.0"
TOPO_INVERT_FIELD = "invert_level_m_topology"
# an OBSERVED endpoint invert that must never be overwritten by a recovered value.
_OBSERVED = frozenset({"cross_view_agreeing", "observed_single", "human_verified"})
# recovery may fill ONLY an end whose observed resolution is genuinely missing. A conflicting
# observation is NOT absence — it is withheld (contradiction must stay visible, not be papered
# over by an inferred value).
_FILLABLE_OBSERVED = frozenset({"missing"})


def resolve_endpoints(evidence_db, recon_db):
    rc = sqlite3.connect(recon_db)
    rc.execute("PRAGMA foreign_keys = ON")
    R.ensure_schema(rc)
    try:
        return _resolve(rc, evidence_db)
    finally:
        rc.close()


def _observed_invert(cur):
    """(pipe_end_id, role) -> (fr_id, status) for current invert_level_m resolutions produced
    by the OBSERVED resolver (P4.2). P4.2b's fill decision consults this state AND records a
    typed dependency on it, so a P4.2 rerun that changes the state retires the inferred value."""
    out = {}
    for fr_id, cid, qref, status in cur.execute(
            "SELECT id, canonical_id, qualifier_ref, status FROM current_field_resolutions "
            "WHERE field='invert_level_m' AND canonical_kind='pipe_end'"):
        out[(cid, qref)] = (fr_id, status)
    return out


def _resolve(rc, evidence_db):
    cur = rc.cursor()
    run_id = rc.execute("SELECT id FROM reconciliation_runs ORDER BY id LIMIT 1").fetchone()[0]
    rr = cur.execute(
        "INSERT INTO resolver_runs(reconciliation_run,started_at,resolver_version,"
        "resolver_src_sha1,eligibility_version,evidence_sha1,stage,status) "
        "VALUES(?,?,?,?,?,?,'endpoint','running')",
        (run_id, datetime.now(timezone.utc).isoformat(), ENDPOINT_VERSION,
         R._src_sha1("phase42b_endpoints.py"), R.ELIGIBILITY_VERSION,
         R._sha1_file(evidence_db))).lastrowid

    # immutable rerun: retire prior P4.2b topology-invert resolutions (+ anything downstream).
    stale = [r[0] for r in cur.execute(
        "SELECT id FROM field_resolutions WHERE run_id=? AND is_current=1 AND field=?",
        (run_id, TOPO_INVERT_FIELD))]
    R.supersede_artifacts(cur, [("field_resolution", s) for s in stale], rr)
    R.supersede_prior_runs(cur, run_id, "endpoint", rr)

    stats = {"assertions_seen": 0, "resolved": 0, "withheld_observed_kept": 0,
             "withheld_observed_conflict": 0, "withheld_no_observed": 0,
             "synthetic_deferred": 0, "malformed": 0, "prerequisite_ok": True}

    # STAGE PREREQUISITE (fail closed): the OBSERVED endpoint resolver (P4.2, stage='resolve')
    # MUST have completed for this reconciliation run before we may infer anything. Stage order
    # is an ENFORCED invariant, not a documented convention — an out-of-order call writes
    # nothing and records why.
    has_resolve = cur.execute(
        "SELECT COUNT(*) FROM resolver_runs WHERE reconciliation_run=? AND stage='resolve' "
        "AND status='complete'", (run_id,)).fetchone()[0]
    if not has_resolve:
        _issue(cur, run_id, rr, run_id, "warning", "stage_prerequisite_missing",
               "P4.2b requires a completed P4.2 observed endpoint resolution (stage='resolve') "
               "for this reconciliation run; none found — no topology values written",
               kind="reconciliation_run")
        stats["prerequisite_ok"] = False
        cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (rr,))
        rc.commit()
        return stats

    observed = _observed_invert(cur)

    # only assertions of CURRENT unique hypotheses (is_current on both).
    rows = cur.execute(
        "SELECT a.id, a.canonical_pipe_end_id, a.node_kind, a.canonical_node_id, "
        "a.display_ref, a.anchor_invert_value, e.endpoint_role "
        "FROM recovered_endpoint_assertions a "
        "JOIN topology_hypotheses h ON h.id=a.hypothesis_id "
        "LEFT JOIN canonical_pipe_ends e ON e.id=a.canonical_pipe_end_id "
        "WHERE a.is_current=1 AND h.is_current=1 AND h.status='consistent_unique'").fetchall()

    for aid, end_id, node_kind, node_id, dref, inv, role in rows:
        stats["assertions_seen"] += 1
        # ---- strict assertion-contract validation -----------------------------------
        bad = _validate_assertion(node_kind, node_id, inv, end_id, role)
        if bad:
            _issue(cur, run_id, rr, end_id, "warning", "malformed_endpoint_assertion",
                   f"assertion {aid}: {bad}")
            stats["malformed"] += 1
            continue
        if node_kind == "synthetic":
            stats["synthetic_deferred"] += 1     # invert derived later by P4.3, never asserted
            continue

        # ---- additive / conflict policy, keyed on the OBSERVED resolver's current state ----
        obs = observed.get((end_id, role))
        if obs is None:
            # NO observed resolution for this end (P4.2 never produced one). Absence is NOT
            # 'missing' — fail closed: never write an inferred value without a concrete
            # observed-state dependency to invalidate it later.
            _issue(cur, run_id, rr, end_id, "warning", "endpoint_observed_state_absent",
                   f"end {end_id} {role}: no observed resolution to depend on; recovered withheld")
            stats["withheld_no_observed"] += 1
            continue
        obs_fr, obs_status = obs
        if obs_status in _OBSERVED:
            _issue(cur, run_id, rr, end_id, "info", "endpoint_observation_kept",
                   f"end {end_id} {role}: observed invert ({obs_status}) kept; recovered withheld")
            stats["withheld_observed_kept"] += 1
            continue
        if obs_status == "observed_conflicting":
            # contradiction must stay visible — never soften it with an inferred value.
            _issue(cur, run_id, rr, end_id, "warning", "endpoint_observed_conflict_topology_withheld",
                   f"end {end_id} {role}: direct evidence is conflicting; recovered value withheld")
            stats["withheld_observed_conflict"] += 1
            continue
        if obs_status not in _FILLABLE_OBSERVED:
            # unknown observed status -> conservative withhold (never a silent write)
            _issue(cur, run_id, rr, end_id, "warning", "endpoint_unfillable_observed_status",
                   f"end {end_id} {role}: observed status '{obs_status}' not fillable; withheld")
            continue

        # here obs_status == 'missing' and obs_fr is a concrete row -> write WITH decided_by.
        fr_id = R.insert_field_resolution(
            cur, run_id, rr, "pipe_end", end_id, TOPO_INVERT_FIELD, "pipe_endpoint",
            role or "", inv, "m", "convention_hydraulically_consistent")
        # provenance: RESOLVED FROM the assertion, and its fill DECISION DEPENDED ON the
        # current observed (missing) resolution — so a P4.2 rerun retires this value.
        R.add_dependency(cur, rr, "field_resolution", fr_id, "endpoint_assertion", aid, "resolves")
        R.add_dependency(cur, rr, "field_resolution", fr_id, "field_resolution", obs_fr,
                         "decided_by")   # obs_fr is guaranteed concrete (obs_status=='missing')
        cur.execute("INSERT INTO resolution_candidates(field_resolution_id,value_num,"
                    "value_text,source_view,witness_group) VALUES(?,?,?,?,?)",
                    (fr_id, inv, dref, "inferred_topology",
                     json.dumps({"assertion": aid, "node_id": node_id, "node_kind": node_kind})))
        stats["resolved"] += 1

    cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (rr,))
    rc.commit()
    return stats


def _validate_assertion(node_kind, node_id, inv, end_id, role):
    """Return a reason string if the assertion violates its contract, else None."""
    if end_id is None or role not in ("upstream", "downstream"):
        return f"missing/invalid pipe end or role ({role!r})"
    if node_kind == "anchor":
        if node_id is None or inv is None:
            return "anchor endpoint requires a canonical node id and a non-null invert"
        return None
    if node_kind == "synthetic":
        if inv is not None:
            return "synthetic endpoint must have a NULL invert (derived later, not asserted)"
        return None
    return f"unknown node_kind {node_kind!r}"


def _issue(cur, run_id, rr, cid, severity, code, detail, kind="pipe_end"):
    # informational audit records are state='info' (not an actionable open issue); genuine
    # warnings (conflict/malformed/unfillable) are state='open'. `kind` scopes the record —
    # a run-level issue (e.g. a stage prerequisite) is NOT a pipe-end, so its numeric id must
    # not be read as a canonical_pipe_ends.id.
    state = "info" if severity == "info" else "open"
    cur.execute(
        "INSERT INTO reconciliation_issues(run_id,resolver_run_id,canonical_kind,canonical_id,"
        "severity,category,code,rule_id,rulepack_version,params_json,detail,state) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, rr, kind, cid, severity, "project_rule", code, code, ENDPOINT_VERSION,
         "{}", detail, state))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence_db")
    ap.add_argument("--recon", required=True)
    args = ap.parse_args()
    print("P4.2b ENDPOINTS:",
          json.dumps(resolve_endpoints(args.evidence_db, args.recon), indent=2))
