"""Phase 4.3 — derivation engine.

Runs AFTER P4.2. Fills MISSING pipe values by calculation (via the tested `units.py`)
without ever dressing a calculated value up as an independently-confirmed one.

Design (see PHASE43-PLAN.md):
  * inputs come ONLY from the `current_field_resolutions` view, and NEVER from an
    `observed_conflicting`/null resolution (reviewer rules 1, 2);
  * length_m / slope_1x inputs are RESOLVED by P4.2a (not by P4.3); P4.3 consumes those
    current eligible scalar field_resolutions and references their ids, so every derivation
    input is a real field_resolution id (rule 3). A conflicting/missing scalar is simply
    absent from the eligible set, so derivation refuses it;
  * each derivation stores raw + rounded results with formula version (rule 4);
  * P4.3 is its own immutable resolver run; a rerun supersedes only prior P4.3 output
    (rule 5); a P4.2 rerun transitively supersedes P4.3 derived values through the shared
    derivation-closure in phase4_resolve (rule 6);
  * derived resolutions get status `derived_ok` — a THIRD class, never `cross_view_agreeing`
    (rule 7). P4.3 is ADDITIVE: it uses its own field names and never overwrites a P4.2
    invert.

Usage:
    python phase43_derive.py <evidence.db> --recon <recon.db>
"""
import argparse
import os
import sqlite3
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phase4_reconcile as R  # noqa: E402
import units as U  # noqa: E402

DERIVE_VERSION = "phase4.3-0.2.0"
# an input invert may drive a derivation only if it is a real observed value.
ELIGIBLE_INPUT = frozenset({"cross_view_agreeing", "observed_single"})
# a target endpoint may be FILLED only when it is genuinely absent, never when disputed.
FILLABLE_STATUS = frozenset({"missing"})
GRADE_REL_TOL = 0.02   # floor: printed vs derived grade_ratio relative disagreement
# per-field precision (drawing rounding) used for an uncertainty-based grade tolerance.
INVERT_PREC = 0.001    # inverts printed to the mm
LENGTH_PREC = 0.05     # lengths ~ 50 mm
# the P4.3-owned DERIVED field namespace (P4.2a now owns length_m/slope_1x resolution).
P43_FIELDS = ("grade_ratio", "fall_m", "invert_level_m_derived",
              "depth_to_invert_m_derived", "invert_level_m_topology_derived")
TOPO_INVERT_FIELD = "invert_level_m_topology"          # P4.2b anchor inverts (review)
TOPO_DERIVED_FIELD = "invert_level_m_topology_derived"  # this-stage synthetic inverts (review)
# gradients feeding a topology chain: normalized ones resolve as observed_single_review, which
# is a DELIBERATELY accepted input here because the whole chain is review-only anyway.
_TOPO_SLOPE_OK = frozenset({"observed_single", "cross_view_agreeing", "observed_single_review"})


def _scalar_inputs(rc, field):
    """(net, link) -> (field_resolution_id, value) for ELIGIBLE current pipe-scalar
    resolutions produced by P4.2a. A conflicting/missing scalar is simply absent here, so
    derivation naturally refuses it — and the input is a real field_resolution id."""
    out = {}
    for fr_id, val, status, net, link in rc.execute(
            "SELECT fr.id, fr.resolved_value_num, fr.status, p.network, p.link_id "
            "FROM current_field_resolutions fr "
            "JOIN canonical_pipes p ON p.id=fr.canonical_id "
            "WHERE fr.field=? AND fr.canonical_kind='pipe'", (field,)):
        if status in ELIGIBLE_INPUT and val is not None:
            out[(net, link)] = (fr_id, val)
    return out


def _grade_tol(il_us, il_ds, length, gr_printed):
    """Uncertainty-aware tolerance for the printed-vs-derived grade check (review).

    grade_ratio = (il_us - il_ds)/length. Propagate drawing rounding:
        d(grade) ≈ (2·INVERT_PREC)/length + |fall/length²|·LENGTH_PREC
    Compared as an absolute band on grade_ratio, floored at GRADE_REL_TOL·printed so a
    long shallow pipe still gets a sensible minimum band.
    """
    if not length or length <= 0:
        return GRADE_REL_TOL * (gr_printed or 0)
    fall = abs(il_us - il_ds)
    prop = (2 * INVERT_PREC) / length + (fall / (length * length)) * LENGTH_PREC
    return max(prop, GRADE_REL_TOL * (gr_printed or 0))


def _supersede_prior(cur, run_id, new_resolver_run):
    """Immutable rerun: retire prior CURRENT P4.3 output AND everything transitively
    derived from it, via the shared stage-agnostic closure (same as P4.2)."""
    qmarks = ",".join("?" * len(P43_FIELDS))
    stale = [r[0] for r in cur.execute(
        f"SELECT id FROM field_resolutions WHERE run_id=? AND is_current=1 "
        f"AND field IN ({qmarks})", (run_id, *P43_FIELDS))]
    R.supersede_artifacts(cur, [("field_resolution", s) for s in stale], new_resolver_run)


def _resolution(cur, run_id, rr, kind, cid, field, qref, value, status, unit):
    return R.insert_field_resolution(
        cur, run_id, rr, kind, cid, field,
        "pipe_scalar" if qref == "" else "pipe_endpoint", qref, value, unit, status)




def _derivation(cur, fr_id, formula_id, raw, unit, input_frs):
    cur.execute("INSERT INTO derivations(field_resolution_id,formula_id,formula_version,"
                "raw_result,unit) VALUES(?,?,?,?,?)",
                (fr_id, formula_id, U.FORMULA_VERSION, raw, unit))
    did = cur.lastrowid
    for ifr in input_frs:
        cur.execute("INSERT INTO derivation_inputs(derivation_id,input_field_resolution_id) "
                    "VALUES(?,?)", (did, ifr))
    return did


def _issue(cur, run_id, rr, cid, severity, code, detail):
    cur.execute("INSERT INTO reconciliation_issues(run_id,resolver_run_id,canonical_kind,"
                "canonical_id,severity,category,code,detail) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, rr, "pipe", cid, severity, "math", code, detail))


def _end_index(cur):
    """(net, link, role) -> canonical_pipe_ends.id."""
    idx = {}
    for eid, role, net, link in cur.execute(
            "SELECT e.id, e.endpoint_role, p.network, p.link_id FROM canonical_pipe_ends e "
            "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id"):
        idx[(net, link, role)] = eid
    return idx


def _topo_slopes(cur):
    """(net, link) -> (fr_id, slope_1x) for gradients eligible to feed a topology chain
    (includes the review-grade normalized resolution). A conflict is absent -> chain stops."""
    out = {}
    for fr_id, val, status, net, link in cur.execute(
            "SELECT fr.id, fr.resolved_value_num, fr.status, p.network, p.link_id "
            "FROM current_field_resolutions fr JOIN canonical_pipes p ON p.id=fr.canonical_id "
            "WHERE fr.field='slope_1x_grad' AND fr.canonical_kind='pipe'"):
        if status in _TOPO_SLOPE_OK and val is not None:
            out[(net, link)] = (fr_id, val)
    return out


def _topo_anchor_invert(cur, net, link, role):
    """(fr_id, value) for the P4.2b topology anchor invert on one pipe end, or None."""
    row = cur.execute(
        "SELECT fr.id, fr.resolved_value_num FROM current_field_resolutions fr "
        "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
        "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
        "WHERE fr.field=? AND p.network=? AND p.link_id=? AND e.endpoint_role=? "
        "AND fr.resolved_value_num IS NOT NULL", (TOPO_INVERT_FIELD, net, link, role)).fetchone()
    return (row[0], row[1]) if row else None


def _derive_topology_inverts(cur, run_id, rr, lengths, stats):
    """Fill the SYNTHETIC-node inverts that P4.2b deferred. For each current unique hypothesis,
    walk its ordered chain from the recovered anchor invert, subtracting each pipe's fall
    (length·grade_ratio); write the running invert to the two pipe ends that meet at each
    synthetic boundary as `invert_level_m_topology_derived` (status `topology_derived` ->
    inferred_topology/constrained/review). Each derived invert records its full input chain
    (anchor invert + every length + every gradient), so retiring any of them — or the topology
    itself — retires it through the shared derivation closure. ADDITIVE + review-only; it never
    touches an observed or a P4.2b anchor value, and stops a chain the moment an input is
    missing/ineligible (remaining synthetic nodes stay honestly blank)."""
    ends = _end_index(cur)
    slopes = _topo_slopes(cur)
    hyps = cur.execute(
        "SELECT id, network FROM topology_hypotheses "
        "WHERE is_current=1 AND status='consistent_unique'").fetchall()
    for hid, net in hyps:
        edges = cur.execute(
            "SELECT pipe_link FROM topology_hypothesis_edges WHERE hypothesis_id=? "
            "ORDER BY seg_index", (hid,)).fetchall()
        links = [e[0] for e in edges]
        if len(links) < 2:
            continue                              # no interior synthetic boundary to fill
        anchor = _topo_anchor_invert(cur, net, links[0], "upstream")
        if anchor is None:
            continue
        cur_inv, inputs = anchor[1], [anchor[0]]
        for i, link in enumerate(links):
            L = lengths.get((net, link))
            S = slopes.get((net, link))
            if L is None or S is None:
                break                            # chain broken -> stop; rest stay blank
            gr = U.slope_1x_to_ratio(S[1])
            if gr is None:
                break
            next_inv = round(cur_inv - gr * L[1], 3)
            inputs = inputs + [L[0], S[0]]
            if i < len(links) - 1:               # ds boundary of this pipe is SYNTHETIC
                for plink, role in ((link, "downstream"), (links[i + 1], "upstream")):
                    eid = ends.get((net, plink, role))
                    if eid is None:
                        continue
                    fr = _resolution(cur, run_id, rr, "pipe_end", eid, TOPO_DERIVED_FIELD,
                                     role, next_inv, "topology_derived", "m")
                    _derivation(cur, fr, "topology_chain_invert", cur_inv - gr * L[1], "m",
                                list(inputs))
                    stats["topology_invert_derived"] += 1
            cur_inv = next_inv


def derive(evidence_db, recon_db):
    ev = R._ro_connect(evidence_db)
    rc = sqlite3.connect(recon_db)
    rc.execute("PRAGMA foreign_keys = ON")
    R.ensure_schema(rc)                       # migrate an older reused DB before touching it
    try:
        return _derive(ev, rc, evidence_db)
    finally:
        ev.close()
        rc.close()


def _derive(ev, rc, evidence_db):
    cur = rc.cursor()
    run_id = rc.execute("SELECT id FROM reconciliation_runs ORDER BY id LIMIT 1").fetchone()[0]
    rr = cur.execute(
        "INSERT INTO resolver_runs(reconciliation_run,started_at,resolver_version,"
        "resolver_src_sha1,tolerance,evidence_sha1,stage,status) "
        "VALUES(?,?,?,?,?,?,'derive','running')",
        (run_id, datetime.now(timezone.utc).isoformat(), DERIVE_VERSION,
         R._src_sha1("phase43_derive.py"), GRADE_REL_TOL, R._sha1_file(evidence_db))).lastrowid
    _supersede_prior(cur, run_id, rr)
    # retire prior runs of THIS stage explicitly — even an issue-only run with no fields
    R.supersede_prior_runs(cur, run_id, "derive", rr)

    # length/slope now come from P4.2a's RECONCILED scalar resolutions (a conflicting or
    # missing scalar is simply absent, so derivation refuses it) — inputs are real fr ids.
    lengths = _scalar_inputs(rc, "length_m")
    slopes = _scalar_inputs(rc, "slope_1x")

    # ALL current invert resolutions, NETWORK-SCOPED: (net, link, role) -> (fr_id, value,
    # status). Keep every status so 'missing' can be told apart from 'observed_conflicting'.
    inv_status = {}
    for fr_id, role, val, status, net, link in rc.execute(
            "SELECT fr.id, fr.qualifier_ref, fr.resolved_value_num, fr.status, "
            "p.network, p.link_id FROM current_field_resolutions fr "
            "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
            "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
            "WHERE fr.field='invert_level_m'"):
        inv_status[(net, link, role)] = (fr_id, val, status)

    def eligible(net, link, role):
        row = inv_status.get((net, link, role))
        if row and row[2] in ELIGIBLE_INPUT and row[1] is not None:
            return (row[0], row[1])
        return None

    def status_of(net, link, role):
        row = inv_status.get((net, link, role))
        return row[2] if row else "missing"

    stats = {"grade_ratio": 0, "fall_m": 0, "invert_filled": 0, "grade_mismatch": 0,
             "topology_invert_derived": 0}
    pipes = rc.execute(
        "SELECT id, network, link_id FROM canonical_pipes ORDER BY network, link_id").fetchall()

    for pipe_id, net, link in pipes:
        end_ids = dict(rc.execute(
            "SELECT endpoint_role, id FROM canonical_pipe_ends WHERE canonical_pipe_id=?",
            (pipe_id,)).fetchall())
        us = eligible(net, link, "upstream")     # NETWORK-SCOPED (review C2)
        ds = eligible(net, link, "downstream")

        # reconciled scalar inputs from P4.2a: (fr_id, value) or None
        length = lengths.get((net, link))
        slope = slopes.get((net, link))
        length_fr = length[0] if length else None
        slope_fr = slope[0] if slope else None
        length_v = length[1] if length else None
        slope_v = slope[1] if slope else None

        # (1) grade + (2) fall from two eligible inverts (+ length for grade)
        derived_ratio = None
        if us and ds:
            fall = round(us[1] - ds[1], 3)
            if fall > 0:
                fr = _resolution(cur, run_id, rr, "pipe", pipe_id, "fall_m", "",
                                 fall, "derived_ok", "m")
                _derivation(cur, fr, "fall", us[1] - ds[1], "m", [us[0], ds[0]])
                stats["fall_m"] += 1
            if length_fr is not None:
                gr = U.derive_grade_ratio(us[1], ds[1], length_v)
                if gr is not None:
                    derived_ratio = gr
                    fr = _resolution(cur, run_id, rr, "pipe", pipe_id, "grade_ratio", "",
                                     gr, "derived_ok", "ratio")
                    _derivation(cur, fr, "grade_ratio", (us[1] - ds[1]) / length_v, "ratio",
                                [us[0], ds[0], length_fr])
                    stats["grade_ratio"] += 1

        # (3) fill a TRULY-MISSING invert (never a conflicting one) from the other invert
        #     + length + slope (review C1)
        if length_fr is not None and slope_fr is not None:
            gr_printed = U.slope_1x_to_ratio(slope_v)
            ds_missing = status_of(net, link, "downstream") in FILLABLE_STATUS
            us_missing = status_of(net, link, "upstream") in FILLABLE_STATUS
            if us and ds_missing and gr_printed is not None and "downstream" in end_ids:
                dv = U.derive_ds_invert(us[1], length_v, gr_printed)
                if dv is not None:
                    fr = _resolution(cur, run_id, rr, "pipe_end", end_ids["downstream"],
                                     "invert_level_m_derived", "downstream", dv,
                                     "derived_ok", "m")
                    _derivation(cur, fr, "ds_invert", us[1] - gr_printed * length_v, "m",
                                [us[0], length_fr, slope_fr])
                    stats["invert_filled"] += 1
            elif ds and us_missing and gr_printed is not None and "upstream" in end_ids:
                dv = U.derive_us_invert(ds[1], length_v, gr_printed)
                if dv is not None:
                    fr = _resolution(cur, run_id, rr, "pipe_end", end_ids["upstream"],
                                     "invert_level_m_derived", "upstream", dv,
                                     "derived_ok", "m")
                    _derivation(cur, fr, "us_invert", ds[1] + gr_printed * length_v, "m",
                                [ds[0], length_fr, slope_fr])
                    stats["invert_filled"] += 1

        # printed slope vs derived grade — uncertainty-aware band, overwrite nothing
        if derived_ratio is not None and slope_v is not None:
            gr_printed = U.slope_1x_to_ratio(slope_v)
            if gr_printed and abs(derived_ratio - gr_printed) > _grade_tol(
                    us[1], ds[1], length_v, gr_printed):
                _issue(cur, run_id, rr, pipe_id, "warning", "grade_mismatch",
                       f"derived grade 1:{round(1/derived_ratio,1)} vs printed 1:{slope_v}")
                stats["grade_mismatch"] += 1

    # fill synthetic-node inverts on the recovered topology chains (review-only, additive)
    _derive_topology_inverts(cur, run_id, rr, lengths, stats)

    cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (rr,))
    rc.commit()
    return stats


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence_db")
    ap.add_argument("--recon", required=True)
    args = ap.parse_args()
    import json
    print("P4.3 DERIVE:", json.dumps(derive(args.evidence_db, args.recon), indent=2))
