"""Phase 4.1b — Convention Topology Recovery.

Some schedules (e.g. consultant2) omit pipe<->manhole linkage; it lives only in the naming
convention + printed gradient. This stage recovers a topology HYPOTHESIS and TESTS it:

  * naming convention PROPOSES which pipes lie between which anchor manholes, in what order;
  * printed-gradient geometry CONSTRAINS it — between two anchor manholes the cumulative
    Σ(length·grade_ratio) must equal the anchor invert drop (an independent NUMERIC
    constraint, not a second observation of the endpoints).

So a passing chain is `convention_hydraulically_consistent` (origin=inferred_topology,
agreement=constrained, display_state=review) — always BELOW every observed/derived class and
always flagged "verify against plan". Uniqueness is the real gate: every convention-compatible
hypothesis for a span is enumerated (the product over any parallel pipes at each segment,
bounded by the rule-pack candidate cap); a recovery is promoted only when EXACTLY ONE
survives. Zero → gradient_conflict; >1 → ambiguous; cap hit → search_incomplete;
broad/unknown uncertainty → uncorroborated. No inferred row is ever written to the evidence DB.

Safety contracts (post-review):
  * gradients are consumed as RECONCILED scalar resolutions (P4.2a normalized-gradient stage,
    full physical lineage + evidence links + stable representative + conflict refusal), never
    raw first-value observations;
  * every exact input (anchor inverts, length, gradient) is recorded as a typed
    `artifact_dependencies` edge, so a superseded input retires the topology through the
    shared closure;
  * recovery is OPT-IN via a versioned rule pack that must clear a document FINGERPRINT
    (grammar coverage thresholds), not merely find one matching id;
  * a convention token (F/S) must agree with the entity's canonical network, else the span is
    withheld as `rulepack_scope_mismatch`;
  * an assertion is emitted ONLY for a genuinely-unresolved endpoint; disagreement with an
    already-observed end promotes NOTHING for that span (`topology_observed_conflict`).

Usage:
    python phase41b_topology.py <evidence.db> --recon <recon.db>
"""
import argparse
import hashlib
import itertools
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phase4_reconcile as R  # noqa: E402
import phase42a_scalars as A  # noqa: E402
import units as U  # noqa: E402

TOPO_VERSION = "phase4.1b-0.2.0"

# printed-precision half-widths for interval propagation (drawing rounding).
_LEN_PREC = 0.005      # lengths printed to ~10 mm
_INV_PREC = 0.0005     # inverts printed to the mm
_SLOPE_PREC = 0.5      # a normalized "1:60" denominator is ±0.5

# an endpoint identity that topology may FILL with a decisive assertion: only a plainly
# unresolved / no-evidence end. `ambiguous_endpoint_identity` is NOT fillable — ambiguous is
# not missing; topology may offer a review candidate but must not become the decisive value.
_UNRESOLVED_END = frozenset({"unresolved"})
_AMBIGUOUS_END = frozenset({"ambiguous_endpoint_identity"})

# ---- rule packs -----------------------------------------------------------------------
# Opt-in, versioned. A drawing must clear the pack's FINGERPRINT (grammar coverage) to be
# eligible; a lone matching id is not enough.
RULE_PACKS = {
    "rp-pnmh-linear-0.1.0": {
        "convention_version": "conv-pnmh-1",
        # optional trailing token = a parallel/duplicate pipe at the same segment (PNF1.0b);
        # parsed to the SAME (token, run, seg), so parallels become real enumerated candidates.
        "pipe_grammar": re.compile(r"^PN([FS])(\d+)\.(\d+)(?:[a-z]\w*)?$"),
        "mh_grammar": re.compile(r"^MH([FS])(\d+)\.(\d+)$"),
        # convention token -> the canonical network it MUST belong to.
        "token_network": {"F": "foul", "S": "surface"},
        "max_span_segments": 8,
        "candidate_cap": 64,
        # fingerprint thresholds: a real consultant2-style set has most ids in-grammar.
        # coverage is the real fingerprint: a majority of ids must be in-grammar, so a stray
        # PNF1.0 in an unrelated set (low coverage) never opts in. min_matched guards against
        # trivial single-id activation.
        "min_pipe_coverage": 0.5,
        "min_pit_coverage": 0.5,
        "min_matched": 1,
        # gradient eligibility: consultant2 gradients parse as 'normalized'; permitted here
        # but the resulting topology is always display_state='review'.
        "gradient_parse_status": frozenset({"exact", "normalized"}),
        "max_span_uncertainty_m": 0.05,
    },
}


def _seg_of(grammar, ident):
    """(net_letter, run, seg) or None for an id under a rule-pack grammar."""
    m = grammar.match(ident or "")
    if not m:
        return None
    return (m.group(1), int(m.group(2)), int(m.group(3)))


def _fingerprint(rc, rpid, pack):
    """Compute the coverage fingerprint + the (network, run) scope a pack would apply to."""
    pipes = [r[0] for r in rc.execute("SELECT link_id FROM canonical_pipes")]
    pits = [r[0] for r in rc.execute(
        "SELECT printed_id FROM canonical_pits WHERE printed_id IS NOT NULL")]
    mpipes = [p for p in pipes if pack["pipe_grammar"].match(p or "")]
    mpits = [p for p in pits if pack["mh_grammar"].match(p or "")]
    pc = len(mpipes) / len(pipes) if pipes else 0.0
    ptc = len(mpits) / len(pits) if pits else 0.0
    scope = set()
    for pid in mpits:
        seg = _seg_of(pack["mh_grammar"], pid)
        if seg:
            scope.add((pack["token_network"].get(seg[0]), seg[1]))
    clears = (pc >= pack["min_pipe_coverage"] and ptc >= pack["min_pit_coverage"]
              and len(mpipes) >= pack["min_matched"] and len(mpits) >= pack["min_matched"])
    fp = {"rulepack_id": rpid, "matched_pipes": len(mpipes), "total_pipes": len(pipes),
          "pipe_coverage": round(pc, 3), "matched_pits": len(mpits), "total_pits": len(pits),
          "pit_coverage": round(ptc, 3), "clears_fingerprint": clears,
          "scope": sorted(str(s) for s in scope)}
    return fp, clears


def select_rulepack(rc, rulepack_id):
    """Recovery is OPT-IN. `rulepack_id` MUST be given (pilot: explicit configuration):

      * a concrete id -> that pack, but only if it CLEARS its coverage fingerprint;
      * the sentinel "auto" -> auto-match, and if MORE THAN ONE pack clears its fingerprint
        the result is withheld as `rulepack_ambiguous` (never "first dictionary entry");
      * None -> no recovery at all (nothing is inferred without an explicit opt-in).

    Grammar coverage is a fingerprint FEATURE, not authorization on its own — the explicit
    selection is the authorization. Returns (rulepack_id, pack, fingerprint)."""
    if rulepack_id is None:
        return None, None, {"activated": False, "reason": "no_rulepack_selected"}
    if rulepack_id == "auto":
        cleared = []
        for rpid, pack in RULE_PACKS.items():
            fp, clears = _fingerprint(rc, rpid, pack)
            if clears:
                cleared.append((rpid, pack, fp))
        if len(cleared) == 1:
            rpid, pack, fp = cleared[0]
            fp["activated"] = True
            return rpid, pack, fp
        return None, None, {"activated": False,
                            "reason": "rulepack_ambiguous" if cleared else "no_pack_cleared",
                            "candidates": [c[0] for c in cleared]}
    pack = RULE_PACKS.get(rulepack_id)
    if pack is None:
        return None, None, {"activated": False, "reason": "unknown_rulepack",
                            "requested": rulepack_id}
    fp, clears = _fingerprint(rc, rulepack_id, pack)
    fp["activated"] = clears
    if not clears:
        fp["reason"] = "selected_pack_failed_fingerprint"
    return (rulepack_id if clears else None), (pack if clears else None), fp


# ---- interval helpers -----------------------------------------------------------------
def _fall_interval(length, slope):
    """[lo, hi] fall for one pipe = length/slope, propagating printed precision. Rejects
    non-finite / non-positive inputs (returns None)."""
    if not U._finite(length, slope) or length <= 0 or slope <= 0:
        return None
    l_lo, l_hi = length - _LEN_PREC, length + _LEN_PREC
    s_lo, s_hi = max(slope - _SLOPE_PREC, 1e-6), slope + _SLOPE_PREC
    return (l_lo / s_hi, l_hi / s_lo)   # min fall / max fall


def _classify(cum, drop, max_unc):
    """Compare cumulative-fall interval `cum` to anchor-drop interval `drop`. Returns
    (overlap_class, residual), overlap_class ∈ {strong,marginal,none,indeterminate}.

    strong  = residual within the drop's own half-width (a tight, central agreement);
    marginal= intervals still overlap but the midpoints are further apart (pass, but review);
    none    = intervals disjoint (a real gradient conflict);
    indeterminate = the cumulative interval is wider than the allowed span uncertainty (broad
                    inputs almost always overlap, so overlap alone proves nothing → withhold)."""
    cl, ch = cum
    dl, dh = drop
    cum_width = ch - cl
    residual = abs((cl + ch) / 2 - (dl + dh) / 2)
    if cum_width > max_unc:
        return "indeterminate", residual
    if (min(ch, dh) - max(cl, dl)) < 0:
        return "none", residual
    tight = 0.5 * (dh - dl) + 0.003
    return ("strong" if residual <= tight else "marginal"), residual


# ---- data gathering -------------------------------------------------------------------
def _issue(cur, run_id, rr, kind, cid, severity, category, code, detail, params=None):
    cur.execute(
        "INSERT INTO reconciliation_issues(run_id,resolver_run_id,canonical_kind,canonical_id,"
        "severity,category,code,rule_id,rulepack_version,params_json,detail,state) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,'open')",
        (run_id, rr, kind, cid, severity, category, code, code, TOPO_VERSION,
         json.dumps(params or {}), detail))


def _anchors(cur, run_id, rr, pack):
    """(net, run) -> {seg: (canonical_pit_id, printed_id, invert, invert_fr)} for pits whose
    il_m was RECONCILED by P4.2a (observed_single/cross). The convention token MUST agree
    with the canonical network, else the pit is withheld as rulepack_scope_mismatch."""
    out = {}
    for cid, net, pid, val, fr_id, status in cur.execute(
            "SELECT cp.id, cp.network, cp.printed_id, fr.resolved_value_num, fr.id, fr.status "
            "FROM current_field_resolutions fr JOIN canonical_pits cp ON cp.id=fr.canonical_id "
            "WHERE fr.canonical_kind='pit' AND fr.field='il_m'"):
        if status not in ("observed_single", "cross_view_agreeing") or val is None:
            continue
        seg = _seg_of(pack["mh_grammar"], pid)
        if seg is None:
            continue
        token, run, s = seg
        if pack["token_network"].get(token) != net:
            _issue(cur, run_id, rr, "pit", cid, "warning", "project_rule",
                   "rulepack_scope_mismatch",
                   f"{pid}: convention token '{token}' maps to "
                   f"{pack['token_network'].get(token)} but pit is on network '{net}'",
                   {"printed_id": pid, "network": net, "token": token})
            continue
        out.setdefault((net, run), {})[s] = (cid, pid, val, fr_id)
    return out


def _pipes(cur, run_id, rr, pack):
    """(net, run, seg) -> [pipe dict, ...] (a list: parallel/repeated ids at one segment are
    kept, not overwritten). Each dict: link, length, length_fr, slope, slope_fr,
    slope_conflict, ends{role:(end_id,identity_status,canonical_pit_id)}. length + gradient
    come from RECONCILED scalar resolutions (never raw observations)."""
    def _scalar_map(field):
        m = {}
        for fr_id, val, status, net, link in cur.execute(
                "SELECT fr.id, fr.resolved_value_num, fr.status, p.network, p.link_id "
                "FROM current_field_resolutions fr JOIN canonical_pipes p ON p.id=fr.canonical_id "
                "WHERE fr.canonical_kind='pipe' AND fr.field=?", (field,)):
            m[(net, link)] = (val, fr_id, status)
        return m
    lengths = _scalar_map("length_m")
    grads = _scalar_map(A.GRADIENT_FIELD)   # reconciled normalized/exact gradients

    out = {}
    for cid, net, link in cur.execute("SELECT id, network, link_id FROM canonical_pipes").fetchall():
        seg = _seg_of(pack["pipe_grammar"], link)
        if seg is None:
            continue
        token, run, s = seg
        if pack["token_network"].get(token) != net:
            _issue(cur, run_id, rr, "pipe", cid, "warning", "project_rule",
                   "rulepack_scope_mismatch",
                   f"{link}: convention token '{token}' maps to "
                   f"{pack['token_network'].get(token)} but pipe is on network '{net}'",
                   {"link": link, "network": net, "token": token})
            continue
        lv = lengths.get((net, link))
        gv = grads.get((net, link))
        _ok = ("observed_single", "observed_single_review", "cross_view_agreeing")
        slope = gv[0] if (gv and gv[2] in _ok) else None
        slope_fr = gv[1] if gv else None
        slope_conflict = bool(gv) and gv[2] == "observed_conflicting"
        ends = {}
        for role, eid, ist, cpit in cur.execute(
                "SELECT endpoint_role, id, identity_status, canonical_pit_id "
                "FROM canonical_pipe_ends WHERE canonical_pipe_id=?", (cid,)):
            ends[role] = (eid, ist, cpit)
        out.setdefault((net, run, s), []).append({
            "link": link, "length": lv[0] if lv else None,
            "length_fr": lv[1] if lv else None, "slope": slope, "slope_fr": slope_fr,
            "slope_conflict": slope_conflict, "ends": ends})
    return out


# ---- synthetic nodes ------------------------------------------------------------------
def _synthetic_content_id(pack, net, us_link, ds_link, boundary_token):
    """Content-addressed id over CANONICAL CONTENT ONLY — no run/row id, timestamp, or
    insertion order — so it is identical across reruns and changed ingest order."""
    payload = "|".join([pack["convention_version"], net, str(us_link), str(ds_link),
                        str(boundary_token)])
    return "syn-" + hashlib.sha1(payload.encode()).hexdigest()[:16], payload


def _get_synthetic(cur, run_id, pack, net, token, run, us_link, ds_link, seg):
    cid, payload = _synthetic_content_id(pack, net, us_link, ds_link, seg)
    # display id disambiguates across runs (foul F1 syn1 vs foul F2 syn1) + a content suffix.
    display = f"{net}:{token}{run}:syn{seg}-{cid[4:8]}"
    row = cur.execute("SELECT id, scoped_id FROM synthetic_chain_nodes WHERE run_id=? AND "
                      "content_id=?", (run_id, cid)).fetchone()
    if row:
        return row[0], row[1]
    cur.execute(
        "INSERT INTO synthetic_chain_nodes(run_id,content_id,hash_input,scoped_id,network,"
        "upstream_pipe,downstream_pipe,boundary_token) VALUES(?,?,?,?,?,?,?,?)",
        (run_id, cid, payload, display, net, us_link, ds_link, str(seg)))
    return cur.lastrowid, display


# ---- enumeration + evaluation ---------------------------------------------------------
def decide(survivor_count, candidate_count, cap, saw_none, saw_indeterminate):
    """Pure promotion gate. EXACTLY ONE survivor promotes; anything else withholds.
    Order matters: a cap breach is reported even if something survived, because the space
    was not fully searched (never 'unique because only one was examined')."""
    if candidate_count == 0:
        return "uncorroborated"
    if candidate_count > cap:
        return "search_incomplete"
    if survivor_count == 1:
        return "consistent_unique"
    if survivor_count > 1:
        return "ambiguous"
    if saw_none:
        return "gradient_conflict"
    return "uncorroborated"   # missing inputs / broad uncertainty / slope conflict


def _enumerate(pack, pipes, net, run, a, b):
    """Every convention-compatible pipe SEQUENCE for the span [a, b): the CARTESIAN PRODUCT
    over the (possibly parallel) pipes available at each segment. Returns
    {'candidates': [...], 'count': n} or {'candidates': None, 'count': n} on a cap breach, or
    {'candidates': [], 'count': 0} when a required segment has no pipe."""
    options = []
    for s in range(a, b):
        opts = pipes.get((net, run, s), [])
        if not opts:
            return {"candidates": [], "count": 0, "dims": []}
        options.append([(s, p) for p in opts])
    dims = [{"seg": a + i, "n_pipes": len(o), "links": [p["link"] for _s, p in o]}
            for i, o in enumerate(options)]
    count = 1
    for o in options:
        count *= len(o)
    if count > pack["candidate_cap"]:
        return {"candidates": None, "count": count, "dims": dims}
    cands = [{"pipes": list(combo), "orientation": "forward"}
             for combo in itertools.product(*options)]
    return {"candidates": cands, "count": count, "dims": dims}


def _evaluate(pack, pipes, il_a, il_b, cand):
    """Evaluate one candidate against the numeric constraint. Returns
    (passes, overlap_class, residual, cum_interval)."""
    fall_lo = fall_hi = 0.0
    for _s, p in cand["pipes"]:
        if p["slope_conflict"]:
            return (False, "slope_conflict", None, None)
        fi = _fall_interval(p["length"], p["slope"])
        if fi is None:
            return (False, "missing_input", None, None)
        fall_lo += fi[0]
        fall_hi += fi[1]
    drop = il_a - il_b
    if drop <= 0:                     # backfall -> reject
        return (False, "backfall", None, None)
    drop_int = (drop - 2 * _INV_PREC, drop + 2 * _INV_PREC)
    cls, residual = _classify((fall_lo, fall_hi), drop_int, pack["max_span_uncertainty_m"])
    return (cls in ("strong", "marginal"), cls, residual, (fall_lo, fall_hi))


# ---- main -----------------------------------------------------------------------------
def recover(evidence_db, recon_db, rulepack=None):
    """Recover topology. `rulepack` is the explicit opt-in selection (a rule-pack id, or the
    sentinel "auto"); None => no recovery. Gradients are reconciled ONLY when a pack activates
    and ONLY under that pack's own eligibility policy — never as a global side effect."""
    ev = R._ro_connect(evidence_db)
    rc = sqlite3.connect(recon_db)
    rc.execute("PRAGMA foreign_keys = ON")
    R.ensure_schema(rc)
    try:
        return _recover(ev, rc, evidence_db, rulepack)
    finally:
        ev.close()
        rc.close()


def _recover(ev, rc, evidence_db, rulepack):
    cur = rc.cursor()
    run_id = rc.execute("SELECT id FROM reconciliation_runs ORDER BY id LIMIT 1").fetchone()[0]
    rpid, pack, fp = select_rulepack(rc, rulepack)

    rr = cur.execute(
        "INSERT INTO resolver_runs(reconciliation_run,started_at,resolver_version,"
        "resolver_src_sha1,eligibility_version,evidence_sha1,stage,status) "
        "VALUES(?,?,?,?,?,?,'topology','running')",
        (run_id, datetime.now(timezone.utc).isoformat(), TOPO_VERSION,
         R._src_sha1("phase41b_topology.py"), R.ELIGIBILITY_VERSION,
         R._sha1_file(evidence_db))).lastrowid

    prior = [("topology_hypothesis", r[0]) for r in cur.execute(
        "SELECT id FROM topology_hypotheses WHERE run_id=? AND is_current=1", (run_id,))]
    prior += [("endpoint_assertion", r[0]) for r in cur.execute(
        "SELECT id FROM recovered_endpoint_assertions WHERE run_id=? AND is_current=1", (run_id,))]
    R.supersede_artifacts(cur, prior, rr)
    R.supersede_prior_runs(cur, run_id, "topology", rr)

    # persist the fingerprint + activation decision as an INFORMATIONAL record (severity=info,
    # not an open actionable issue) — audit of WHY recovery ran or not, incl. the applied scope.
    _issue(cur, run_id, rr, "run", run_id, "info", "project_rule",
           "rulepack_activated" if fp.get("activated") else "rulepack_not_activated",
           f"fingerprint {'cleared' if fp.get('activated') else 'not cleared'}: {json.dumps(fp)}",
           fp)

    stats = {"rulepack": rpid, "spans": 0, "consistent_unique": 0, "ambiguous": 0,
             "gradient_conflict": 0, "uncorroborated": 0, "search_incomplete": 0,
             "unsupported_span_size": 0, "topology_observed_conflict": 0,
             "ambiguous_endpoint_review": 0, "assertions": 0, "synthetic_nodes": 0}
    if pack is None:
        cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (rr,))
        rc.commit()
        return stats

    # reconcile gradients HERE — after the pack activates — under the PACK'S eligibility only.
    A.resolve_gradients_on(ev, cur, run_id, pack["gradient_parse_status"])

    anchors = _anchors(cur, run_id, rr, pack)
    pipes = _pipes(cur, run_id, rr, pack)

    for (net, run), segmap in sorted(anchors.items()):
        present = sorted(segmap)
        for a, b in zip(present, present[1:]):
            stats["spans"] += 1
            if b - a > pack["max_span_segments"]:
                # persist, don't silently drop: the user must know it wasn't evaluated.
                _write_hypothesis(cur, run_id, rr, pack, rpid, net, run, segmap[a][1],
                                  segmap[b][1], "unsupported_span_size", 0, "indeterminate",
                                  None, None, segmap[a][2] - segmap[b][2], [])
                stats["unsupported_span_size"] += 1
                continue
            il_a, il_b = segmap[a][2], segmap[b][2]
            enum = _enumerate(pack, pipes, net, run, a, b)
            if enum["candidates"] is None:
                # cap breach: persist the candidate-space DIMENSIONS + count, not materialized combos.
                _write_hypothesis(cur, run_id, rr, pack, rpid, net, run, segmap[a][1],
                                  segmap[b][1], "search_incomplete", enum["count"],
                                  "indeterminate", None, None, il_a - il_b, [],
                                  audit={"dims": enum["dims"], "candidate_count": enum["count"]})
                stats["search_incomplete"] += 1
                continue
            cands = enum["candidates"]
            survivors, saw_none = [], False
            for cand in cands:
                passes, cls, residual, cum = _evaluate(pack, pipes, il_a, il_b, cand)
                if passes:
                    survivors.append((cand, cls, residual, cum))
                elif cls == "none":
                    saw_none = True
            status = decide(len(survivors), len(cands), pack["candidate_cap"], saw_none, False)
            if status == "consistent_unique":
                cand, cls, residual, cum = survivors[0]
                # endpoint policy BEFORE writing anything, so an observed-end conflict
                # promotes nothing and leaves no orphan synthetic nodes.
                policy = _endpoint_policy(pipes, net, run, a, b, segmap, cand)
                if policy["conflict"]:
                    _write_hypothesis(cur, run_id, rr, pack, rpid, net, run, segmap[a][1],
                                      segmap[b][1], "topology_observed_conflict", 1, "none",
                                      residual, cum, il_a - il_b, [])
                    _issue(cur, run_id, rr, "run", run_id, "contradiction", "project_rule",
                           "topology_observed_conflict", policy["detail"], policy["params"])
                    stats["topology_observed_conflict"] += 1
                    continue
                hid = _write_hypothesis(
                    cur, run_id, rr, pack, rpid, net, run, segmap[a][1], segmap[b][1],
                    status, 1, cls, residual, cum, il_a - il_b, cand["pipes"])
                # ambiguous-identity ends: a review candidate, never a decisive assertion.
                for link, role in policy["review_ends"]:
                    _issue(cur, run_id, rr, "pipe", None, "warning", "project_rule",
                           "topology_candidate_for_ambiguous_end",
                           f"{link} {role}: topology offers a review candidate but the observed "
                           f"identity is ambiguous — no decisive assertion emitted",
                           {"link": link, "role": role})
                    stats["ambiguous_endpoint_review"] += 1
                _assert_span(cur, run_id, rr, pack, net, run, a, b, segmap, cand, hid,
                             policy["assert_ends"], stats)
                stats["consistent_unique"] += 1
            else:
                oc = ("none" if status == "gradient_conflict" else
                      "marginal" if status == "ambiguous" else "indeterminate")
                # persist the surviving candidate sequences for audit (why it's ambiguous).
                audit = _candidate_audit(survivors) if status == "ambiguous" else None
                _write_hypothesis(cur, run_id, rr, pack, rpid, net, run, segmap[a][1],
                                  segmap[b][1], status, len(survivors), oc, None, None,
                                  il_a - il_b, [], audit=audit)
                stats[status] += 1

    cur.execute("UPDATE resolver_runs SET status='complete' WHERE id=?", (rr,))
    rc.commit()
    return stats


def _endpoint_policy(pipes, net, run, a, b, segmap, cand):
    """Decide which endpoints topology may assert.

      * plain `unresolved` / no-evidence  -> FILLABLE (a decisive assertion);
      * `ambiguous_endpoint_identity`      -> review only: NO decisive assertion — ambiguous is
        not missing; a topology candidate is offered for human review but must not mask the
        ambiguity (a review issue is raised);
      * already observed-resolved & agreeing -> left alone (nothing to fill);
      * observed-resolved & DISAGREEING with the recovered identity -> the whole span is a
        contradiction, promote nothing.

    Returns {conflict, assert_ends, review_ends, detail, params}."""
    assert_ends, review_ends, conflict, detail, params = set(), [], False, "", {}
    for s, p in cand["pipes"]:
        for role, boundary in (("upstream", s), ("downstream", s + 1)):
            eid, ist, cpit = p["ends"].get(role, (None, None, None))
            anchor = segmap.get(boundary)   # (cid, pid, il, fr) if this boundary is an anchor
            if ist in _UNRESOLVED_END or ist is None:
                assert_ends.add((p["link"], role))
            elif ist in _AMBIGUOUS_END:
                review_ends.append((p["link"], role))     # candidate only, never decisive
            elif anchor is not None and cpit is not None and cpit != anchor[0]:
                conflict = True
                detail = (f"{p['link']} {role}: observed end pit id {cpit} disagrees with "
                          f"recovered anchor {anchor[1]}")
                params = {"link": p["link"], "role": role, "observed_pit": cpit,
                          "recovered_anchor": anchor[1]}
            elif anchor is None and cpit is not None:
                # topology expects a synthetic (no-manhole) boundary but an end names a real pit
                conflict = True
                detail = (f"{p['link']} {role}: observed end names pit {cpit} where topology "
                          f"expects a synthetic intermediate node")
                params = {"link": p["link"], "role": role, "observed_pit": cpit}
    return {"conflict": conflict, "assert_ends": assert_ends, "review_ends": review_ends,
            "detail": detail, "params": params}


def _write_hypothesis(cur, run_id, rr, pack, rpid, net, run, from_a, to_b, status,
                      survivors, overlap_class, residual, cum, drop, pipe_choices, audit=None):
    """`audit` (optional) is a bounded per-candidate record persisted for NON-unique results
    (ambiguous survivors, or the candidate-space dimensions on a cap breach) so a reviewer can
    see which sequences survived / how large the space was, even when edges aren't written."""
    payload = {"cum_interval": cum, "drop": drop}
    if audit is not None:
        payload["candidates"] = audit
    cur.execute(
        "INSERT INTO topology_hypotheses(run_id,resolver_run_id,convention_version,rulepack_id,"
        "network,run_label,span_from_anchor,span_to_anchor,status,survivor_count,overlap_class,"
        "residual,tolerance_interval_json,score) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, rr, pack["convention_version"], rpid, net, str(run), from_a, to_b, status,
         survivors, overlap_class, residual, json.dumps(payload), residual))
    return cur.lastrowid


def _candidate_audit(survivors_or_cands):
    """Bounded per-candidate audit list: pipe links, orientation, overlap class, residual,
    interval — capped so a huge parallel space can't bloat the row."""
    out = []
    for item in survivors_or_cands[:64]:
        cand, cls, residual, cum = item if isinstance(item, tuple) else (item, None, None, None)
        out.append({"links": [p["link"] for _s, p in cand["pipes"]],
                    "orientation": cand["orientation"], "overlap_class": cls,
                    "residual": residual, "cum_interval": cum})
    return out


def _assert_span(cur, run_id, rr, pack, net, run, a, b, segmap, cand, hid, assert_ends, stats):
    """Record edges, synthetic nodes, endpoint assertions, and ALL provenance edges for a
    unique surviving hypothesis. Asserts only the endpoints in `assert_ends` (genuinely
    unresolved). Anchor endpoints carry the P4.2a invert; synthetic boundaries carry a NULL
    asserted invert (P4.3 derives it)."""
    token = _seg_of(pack["mh_grammar"], segmap[a][1])[0]
    node_ids = {a: ("anchor", segmap[a][0], segmap[a][1], segmap[a][2]),
                b: ("anchor", segmap[b][0], segmap[b][1], segmap[b][2])}
    pipe_by_seg = {s: p for s, p in cand["pipes"]}
    for s in range(a, b):
        for boundary in (s, s + 1):
            if boundary not in node_ids:
                us_link = pipe_by_seg.get(boundary - 1, {}).get("link")
                ds_link = pipe_by_seg.get(boundary, {}).get("link")
                syn_id, disp = _get_synthetic(cur, run_id, pack, net, token, run,
                                              us_link, ds_link, boundary)
                node_ids[boundary] = ("synthetic", syn_id, disp, None)
                stats["synthetic_nodes"] += 1

    # anchor-invert provenance edges (both span anchors CONSTRAIN this hypothesis)
    for end in (a, b):
        R.add_dependency(cur, rr, "topology_hypothesis", hid, "field_resolution",
                         segmap[end][3], "constrains")

    for s in range(a, b):
        p = pipe_by_seg[s]
        us_node, ds_node = node_ids[s], node_ids[s + 1]
        cur.execute(
            "INSERT INTO topology_hypothesis_edges(hypothesis_id,seg_index,pipe_link,"
            "us_node_ref,ds_node_ref,orientation) VALUES(?,?,?,?,?,?)",
            (hid, s, p["link"], us_node[2], ds_node[2], cand["orientation"]))
        # length + gradient scalar resolutions CONSTRAIN the hypothesis
        for fr in (p["length_fr"], p["slope_fr"]):
            if fr:
                R.add_dependency(cur, rr, "topology_hypothesis", hid, "field_resolution",
                                 fr, "constrains")
        for role, node in (("upstream", us_node), ("downstream", ds_node)):
            if (p["link"], role) not in assert_ends:
                continue   # already observed — never assert over it
            end_id = p["ends"].get(role, (None,))[0]
            kind, nid, dref, inv = node
            aid = cur.execute(
                "INSERT INTO recovered_endpoint_assertions(run_id,resolver_run_id,hypothesis_id,"
                "canonical_pipe_end_id,node_kind,canonical_node_id,display_ref,anchor_invert_value,"
                "origin) VALUES(?,?,?,?,?,?,?,?, 'inferred_topology')",
                (run_id, rr, hid, end_id, kind, nid, dref, inv)).lastrowid
            R.add_dependency(cur, rr, "endpoint_assertion", aid, "topology_hypothesis", hid,
                             "asserts")
            stats["assertions"] += 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence_db")
    ap.add_argument("--recon", required=True)
    ap.add_argument("--rulepack", default=None,
                    help="explicit rule-pack id to opt in (or 'auto'); omitted => no recovery")
    args = ap.parse_args()
    print("P4.1b TOPOLOGY:",
          json.dumps(recover(args.evidence_db, args.recon, args.rulepack), indent=2))
