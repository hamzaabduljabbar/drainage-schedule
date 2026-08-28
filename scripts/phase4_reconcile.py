"""Phase 4.1 — candidate identity resolution + provisional drainage graph.

Reads the evidence DB READ-ONLY and writes a separate reconciliation DB. Order is
identity -> graph. Rewritten after review to be safe outside the happy path:

  * Endpoints are resolved with sequential assignment with one-time witness consumption (a connection witness is
    consumed once; the same pit is never assigned to both ends of a pipe unless a
    project rule allows a loop; a pipe whose fall is smaller than 2x tolerance cannot
    be split by invert alone -> both ends stay ambiguous). This kills the false
    self-loop the review reproduced.
  * Printed endpoints are CROSS-CHECKED against connection evidence even when present
    (cross_view_exact / schedule_only / conflicting_identity), not only when missing.
  * All in-memory keys are NETWORK-scoped, so the same S01/PN1.000 in foul vs surface
    never merge.
  * identity_memberships record the REAL evidence id + kind + relation.
  * Unresolved / ambiguous / partial-graph states raise structured reconciliation_issues.
  * Inferred terminals are created only for known terminal ids (Outfall/Headwall/...).

Usage:
    python phase4_reconcile.py <evidence.db> --out <recon.db>
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import units as U  # noqa: F401  (used by later phases; imported to pin the contract)
import evidence_gate  # noqa: E402
import header_profiles as HP  # noqa: E402

ALGO_VERSION = "phase4.1-0.3.0"
RULEPACK_VERSION = "rp-0.1.0"
SCHEMA_VERSION = "phase4-schema-0.3.0"
LEVEL_TOL = 0.006  # m — endpoint invert match tolerance (inclusive boundary)
SELF_LOOP_ALLOWED = False
# Pit identity status precedence when the same pit appears via different evidence.
STATUS_RANK = {"human": 4, "exact": 3, "alias": 2, "ambiguous": 1, "none": 0}

# Versioned evidence-eligibility policy (which parse_status may DECIDE identity).
# Node/text ids parse as 'non_numeric' cleanly; inverts must be 'exact' to gate a
# match. Anything else (normalized/ambiguous/heuristic/failed) is retained in the
# audit trail as 'excluded' but never decides, corroborates a match, or causes a
# conflict.
ELIGIBILITY_VERSION = "elig-1.0.0"
DECIDE_IDENTITY = frozenset({"exact", "non_numeric"})   # clean printed text ids
DECIDE_NUMERIC = frozenset({"exact"})                    # only exact inverts gate a match

SUFFIX_RE = re.compile(
    r"\s+(inlet|outlet|silt\s*trap|hydrobrake|existing\s*mh|tank\s*inlet|"
    r"tank\s*outlet|flow\s*control|hydrodynamic\s*separator)\b.*$", re.I)
# Universal civil terminals (locale-independent) — recognised for EVERY profile so a pipe to an
# outfall/headwall keeps its terminal node regardless of the structure-id grammar.
TERMINAL_RE = re.compile(r"^(Outfall|Headwall|Endwall)$", re.I)


def normalize_node(raw):
    """Return (canonical_id, status) where status in {exact, alias, ambiguous, none}.
    A structure id is accepted if it is a universal terminal OR matches the ACTIVE locale
    profile's node-id grammar (UK: S01/MHF1.0; US: 17/EX6/CB-3). 'S05 inlet' -> ('S05','alias');
    'S01' -> ('S01','exact'); 'S01x' -> (None,'ambiguous')."""
    if not raw:
        return None, "none"
    s = str(raw).strip()
    stripped = SUFFIX_RE.sub("", s).strip()
    had_suffix = stripped != s
    compact = re.sub(r"\s+", "", stripped)
    if TERMINAL_RE.match(compact) or HP.ACTIVE.node_id_re.match(compact):
        return compact.upper(), ("alias" if had_suffix else "exact")
    return None, "ambiguous"


def _ro_connect(evidence_db):
    """Open the evidence DB strictly read-only (safety boundary the review flagged)."""
    uri = f"file:{os.path.abspath(evidence_db).replace(os.sep, '/')}?mode=ro"
    return sqlite3.connect(uri, uri=True)




def _sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _src_sha1(name):
    return _sha1_file(os.path.join(HERE, name))


# Reconciliation-DB schema version. Bump when the physical schema changes AND add a
# migration step to `ensure_schema`. v2 introduced resolver_runs.stage + the non-
# superseded `current_reconciliation_issues` view. v3 introduced the P4.1b topology
# tables (artifact_dependencies, topology_hypotheses/_edges, synthetic_chain_nodes,
# recovered_endpoint_assertions) + the 3-axis confidence columns on field_resolutions.
SCHEMA_VERSION = 3

# --- three-axis confidence -----------------------------------------------------------
# Deterministic back-map from the legacy single `status` to (origin, agreement,
# display_state). Used by the v3 migration AND by every writer so the axes are always set.
CONFIDENCE_AXES = {
    "cross_view_agreeing":  ("observed", "cross_source", "confirmed"),
    "observed_single":      ("observed", "single_source", "confirmed"),
    # a printed value resolved from a LOWER-PRECISION parse class (e.g. a normalized "60 -
    # Class Z" gradient): still observed + single-source, but never shown as confirmed.
    "observed_single_review": ("observed", "single_source", "review"),
    "observed_conflicting": ("observed", "conflicting", "withheld"),
    "missing":              ("observed", "single_source", "withheld"),
    "human_verified":       ("observed", "cross_source", "confirmed"),
    "derived_ok":           ("derived", "constrained", "review"),
    # topology-recovered scalar/endpoint (constrained by a numeric relation, not observed)
    "convention_hydraulically_consistent": ("inferred_topology", "constrained", "review"),
    # a synthetic-node invert DERIVED by walking the recovered chain from a topology anchor:
    # part of the inferred-topology layer, confidence no higher than its inferred inputs.
    "topology_derived":     ("inferred_topology", "constrained", "review"),
}
# Combinations that must never occur (a numeric-only inference can't be a confirmed
# cross-source observation, etc.). Enforced by `validate_axes`.
_ILLEGAL_AXES = {
    ("inferred_topology", "cross_source", "confirmed"),
    ("inferred_topology", "cross_source", "review"),
    ("derived", "cross_source", "confirmed"),
    ("observed", "constrained", "confirmed"),
}
_ORIGINS = frozenset({"observed", "inferred_topology", "derived"})
_AGREEMENTS = frozenset({"cross_source", "single_source", "constrained", "ambiguous",
                         "conflicting"})
_DISPLAY = frozenset({"confirmed", "review", "withheld"})


def axes_for(status):
    """(origin, agreement, display_state) for a resolution status; conservative default
    (withheld) for an unknown status so nothing unknown is shown as confirmed."""
    return CONFIDENCE_AXES.get(status, ("observed", "single_source", "withheld"))


def validate_axes(origin, agreement, display_state):
    """Reject an impossible confidence-axis combination (central validator standing in for
    a CHECK constraint, so old SQLite builds without strict CHECK still get the guarantee)."""
    if origin not in _ORIGINS or agreement not in _AGREEMENTS or display_state not in _DISPLAY:
        raise ValueError(f"unknown confidence axis: {origin}/{agreement}/{display_state}")
    if (origin, agreement, display_state) in _ILLEGAL_AXES:
        raise ValueError(
            f"illegal confidence-axis combination: {origin}/{agreement}/{display_state}")

_CURRENT_ISSUES_VIEW = (
    "CREATE VIEW current_reconciliation_issues AS "
    "SELECT * FROM reconciliation_issues "
    "WHERE resolver_run_id IS NULL "
    "OR resolver_run_id IN (SELECT id FROM resolver_runs WHERE status != 'superseded')")


def init_out(out_db):
    with open(os.path.join(HERE, "phase4_schema.sql"), encoding="utf-8") as f:
        sql = f.read()
    if os.path.exists(out_db):
        os.remove(out_db)
    conn = sqlite3.connect(out_db)
    conn.executescript(sql)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    return conn


def ensure_schema(conn):
    """Idempotent, transactional migration for reconciliation DBs opened by a later stage.
    Brings an older DB up to SCHEMA_VERSION; refuses a DB newer than this code. Callers
    (P4.2 resolve, P4.3 derive) run this before any read/write so a reused intermediate
    never fails cryptically (e.g. 'no column named stage')."""
    cur = conn.cursor()
    v = cur.execute("PRAGMA user_version").fetchone()[0]
    if v > SCHEMA_VERSION:
        raise RuntimeError(
            f"reconciliation DB schema v{v} is newer than this tool (v{SCHEMA_VERSION}); "
            "upgrade the tool or rebuild the reconciliation DB from Phase 4.1.")
    # --- migration to v2: resolver_runs.stage + refreshed current-issue view ---------
    info = cur.execute("PRAGMA table_info(resolver_runs)").fetchall()
    if info:
        cols = [r[1] for r in info]
        if "stage" not in cols:
            cur.execute("ALTER TABLE resolver_runs ADD COLUMN stage TEXT")
            cur.execute("UPDATE resolver_runs SET stage='resolve' "
                        "WHERE stage IS NULL AND resolver_version LIKE 'phase4.2-%'")
            cur.execute("UPDATE resolver_runs SET stage='derive' "
                        "WHERE stage IS NULL AND resolver_version LIKE 'phase4.3-%'")
    # the view definition can drift silently under CREATE VIEW IF NOT EXISTS — refresh it
    cur.execute("DROP VIEW IF EXISTS current_reconciliation_issues")
    cur.execute(_CURRENT_ISSUES_VIEW)
    # --- migration to v3: P4.1b topology tables + 3-axis confidence columns -----------
    _ensure_v3_tables(cur)
    fr_cols = [r[1] for r in cur.execute("PRAGMA table_info(field_resolutions)").fetchall()]
    if fr_cols and "origin" not in fr_cols:
        for col in ("origin", "agreement", "display_state"):
            cur.execute(f"ALTER TABLE field_resolutions ADD COLUMN {col} TEXT")
        for status, (o, a, d) in CONFIDENCE_AXES.items():
            cur.execute("UPDATE field_resolutions SET origin=?, agreement=?, display_state=? "
                        "WHERE status=? AND origin IS NULL", (o, a, d, status))
        # any residual unknown status -> conservative withheld
        cur.execute("UPDATE field_resolutions SET origin='observed', agreement='single_source', "
                    "display_state='withheld' WHERE origin IS NULL")
    cur.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


# DDL for the v3 topology tables, applied to already-existing DBs by `ensure_schema`.
# Fresh DBs get these from phase4_schema.sql; the two definitions must stay in sync.
_V3_TABLES = """
CREATE TABLE IF NOT EXISTS artifact_dependencies (
    id INTEGER PRIMARY KEY, created_by_run INTEGER REFERENCES resolver_runs(id),
    output_kind TEXT NOT NULL, output_id INTEGER NOT NULL,
    input_kind TEXT NOT NULL, input_id INTEGER NOT NULL, relation TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_artifact_dependencies_input
    ON artifact_dependencies(input_kind, input_id);
CREATE TABLE IF NOT EXISTS topology_hypotheses (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    resolver_run_id INTEGER REFERENCES resolver_runs(id),
    convention_version TEXT, rulepack_id TEXT, network TEXT, run_label TEXT,
    span_from_anchor TEXT, span_to_anchor TEXT, status TEXT NOT NULL, survivor_count INTEGER,
    overlap_class TEXT, residual REAL, tolerance_interval_json TEXT, score REAL,
    is_current INTEGER NOT NULL DEFAULT 1, superseded_by_run INTEGER REFERENCES resolver_runs(id));
CREATE TABLE IF NOT EXISTS topology_hypothesis_edges (
    id INTEGER PRIMARY KEY,
    hypothesis_id INTEGER NOT NULL REFERENCES topology_hypotheses(id), seg_index INTEGER,
    pipe_link TEXT, us_node_ref TEXT, ds_node_ref TEXT, orientation TEXT);
CREATE TABLE IF NOT EXISTS synthetic_chain_nodes (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    content_id TEXT NOT NULL, hash_input TEXT, scoped_id TEXT, network TEXT, upstream_pipe TEXT,
    downstream_pipe TEXT, boundary_token TEXT, UNIQUE(run_id, content_id));
CREATE TABLE IF NOT EXISTS recovered_endpoint_assertions (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    resolver_run_id INTEGER REFERENCES resolver_runs(id),
    hypothesis_id INTEGER NOT NULL REFERENCES topology_hypotheses(id),
    canonical_pipe_end_id INTEGER REFERENCES canonical_pipe_ends(id), node_kind TEXT,
    canonical_node_id INTEGER, display_ref TEXT, anchor_invert_value REAL,
    origin TEXT NOT NULL DEFAULT 'inferred_topology', is_current INTEGER NOT NULL DEFAULT 1,
    superseded_by_run INTEGER REFERENCES resolver_runs(id));
CREATE VIEW IF NOT EXISTS current_topology_hypotheses AS
    SELECT * FROM topology_hypotheses WHERE is_current = 1;
CREATE VIEW IF NOT EXISTS current_endpoint_assertions AS
    SELECT * FROM recovered_endpoint_assertions WHERE is_current = 1;
"""


def _ensure_v3_tables(cur):
    cur.executescript(_V3_TABLES)


def _network_of(source_view):
    if source_view and ":" in source_view:
        return source_view.split(":", 1)[1]
    return "unknown"


def family_of(source_view):
    """Coarse independent document family from a (possibly network-qualified) view."""
    return (source_view or "").split(":", 1)[0]


def norm_bbox(cb):
    """Normalize a cell bbox so formatting noise can't split/merge lineage.
    JSON/number lists -> rounded tuple; opaque labels -> stripped string; empty -> None."""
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


def lineage_key(doc_ident, page_index, cell_bbox):
    """Physical printed-cell identity (document|page|normalized bbox), INDEPENDENT of the
    evidence table. Returns None when any field is missing — caller must NOT deduplicate."""
    nb = norm_bbox(cell_bbox)
    if doc_ident is None or page_index is None or nb is None:
        return None
    return (str(doc_ident), page_index, nb)


def supersede_prior_runs(cur, reconciliation_run, stage, new_run):
    """Mark every prior current run of THIS stage (for this reconciliation) superseded —
    independent of whether it emitted field resolutions. Ensures an issue-only rerun still
    retires its predecessor so `current_reconciliation_issues` cannot double-count."""
    cur.execute(
        "UPDATE resolver_runs SET status='superseded' WHERE reconciliation_run=? "
        "AND stage=? AND status!='superseded' AND id!=?",
        (reconciliation_run, stage, new_run))


def supersede_closure(cur, stale_frs, new_run):
    """STAGE-AGNOSTIC immutable supersession (shared by P4.2 and P4.3).

    Given an initial set of field_resolution ids to retire, transitively supersede every
    derivation that CONSUMES a stale resolution as an input (and that derivation's OUTPUT
    resolution), to a fixpoint — so no downstream derived value can stay current on a
    superseded input. Marks is_current=0 / superseded_by_run, flags (never deletes) human
    review decisions on stale resolutions, and marks the affected prior resolver runs.
    """
    stale = set(stale_frs)
    if not stale:
        return
    stale_deriv, changed = set(), True
    while changed:
        changed = False
        for did, out_fr, in_fr in cur.execute(
                "SELECT d.id, d.field_resolution_id, di.input_field_resolution_id "
                "FROM derivations d LEFT JOIN derivation_inputs di ON di.derivation_id=d.id "
                "WHERE d.is_current=1").fetchall():
            if did in stale_deriv:
                continue
            if out_fr in stale or (in_fr is not None and in_fr in stale):
                stale_deriv.add(did)
                if out_fr not in stale:
                    stale.add(out_fr)
                    changed = True
    sfr = ",".join("?" * len(stale))
    cur.execute(f"UPDATE field_resolutions SET is_current=0, superseded_by_run=? "
                f"WHERE id IN ({sfr})", [new_run, *stale])
    if stale_deriv:
        sd = ",".join("?" * len(stale_deriv))
        cur.execute(f"UPDATE derivations SET is_current=0, superseded_by_run=? "
                    f"WHERE id IN ({sd})", [new_run, *stale_deriv])
    cur.execute(f"UPDATE review_decisions SET applicability='stale_after_resolver_run' "
                f"WHERE field_resolution_id IN ({sfr})", list(stale))
    cur.execute("UPDATE resolver_runs SET status='superseded' WHERE id IN "
                "(SELECT DISTINCT resolver_run_id FROM field_resolutions WHERE is_current=0 "
                f" AND id IN ({sfr})) AND id!=?", [*stale, new_run])


def insert_field_resolution(cur, run_id, resolver_run_id, canonical_kind, canonical_id,
                            field, qualifier_kind, qualifier_ref, value, unit, status):
    """The ONE validated path for writing a field_resolution. Derives the three confidence
    axes from `status` and rejects an illegal combination, so no production writer can leave
    the axes NULL or insert an impossible triple. Returns the new row id."""
    origin, agreement, display_state = axes_for(status)
    validate_axes(origin, agreement, display_state)
    cur.execute(
        "INSERT INTO field_resolutions(run_id,resolver_run_id,canonical_kind,canonical_id,"
        "field,qualifier_kind,qualifier_ref,resolved_value_num,unit,status,origin,agreement,"
        "display_state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, resolver_run_id, canonical_kind, canonical_id, field, qualifier_kind,
         qualifier_ref, value, unit, status, origin, agreement, display_state))
    return cur.lastrowid


def add_dependency(cur, run, output_kind, output_id, input_kind, input_id, relation):
    """Record one typed provenance/invalidation edge (what an artifact CONSUMED)."""
    cur.execute(
        "INSERT INTO artifact_dependencies(created_by_run,output_kind,output_id,"
        "input_kind,input_id,relation) VALUES(?,?,?,?,?,?)",
        (run, output_kind, output_id, input_kind, input_id, relation))


# Physical (table, current-flag col) each artifact kind lives in, for the generalized closure.
_ARTIFACT_TABLE = {
    "field_resolution": "field_resolutions",
    "topology_hypothesis": "topology_hypotheses",
    "endpoint_assertion": "recovered_endpoint_assertions",
}


def supersede_artifacts(cur, seeds, new_run):
    """STAGE- AND KIND-AGNOSTIC supersession over `artifact_dependencies`.

    seeds: iterable of (kind, id) artifacts to retire. Walk edges FORWARD (an artifact that
    CONSUMED a stale artifact as input is itself retired) to a fixpoint, then mark every
    reached artifact is_current=0 / superseded_by_run in its own table. Field resolutions
    additionally cascade through the legacy derivation walk (via `supersede_closure`) so a
    derived value on a retired input can't stay current. Observations are immutable roots
    and are never superseded (they only ever appear as inputs)."""
    reached = set(seeds)
    frontier = list(seeds)
    while frontier:
        nxt = []
        for kind, oid in frontier:
            for ok, oi in cur.execute(
                    "SELECT output_kind, output_id FROM artifact_dependencies "
                    "WHERE input_kind=? AND input_id=?", (kind, oid)).fetchall():
                if (ok, oi) not in reached:
                    reached.add((ok, oi))
                    nxt.append((ok, oi))
        frontier = nxt
    stale_frs = [oid for k, oid in reached if k == "field_resolution"]
    for kind in ("topology_hypothesis", "endpoint_assertion"):
        ids = [oid for k, oid in reached if k == kind]
        if ids:
            q = ",".join("?" * len(ids))
            cur.execute(f"UPDATE {_ARTIFACT_TABLE[kind]} SET is_current=0, superseded_by_run=? "
                        f"WHERE id IN ({q})", [new_run, *ids])
    if stale_frs:
        supersede_closure(cur, stale_frs, new_run)   # cascades derivations too
    return reached


def _node_candidates(cands):
    """Return every ELIGIBLE node candidate (parse_status in DECIDE_IDENTITY) with its
    observation id; ineligible ones are retained separately as excluded evidence.
    cands: [(vn, vt, oid, ps)]. status: none | resolved | conflict."""
    out, excluded = [], []
    for vn, vt, oid, ps in cands:
        nid = normalize_node(vt)[0]
        if nid is None:
            continue
        if ps in DECIDE_IDENTITY:
            out.append((nid, oid))
        else:
            excluded.append((oid, f"ineligible_parse_status:{ps}"))
    distinct = sorted({n for n, _ in out})
    status = "none" if not distinct else ("resolved" if len(distinct) == 1 else "conflict")
    return {"candidates": out, "excluded": excluded, "distinct": distinct, "status": status,
            "chosen": distinct[0] if len(distinct) == 1 else None}


def _cluster_num(cands, tol):
    """Keep the FULL numeric cluster of ELIGIBLE (exact) inverts — not a scalar. A
    connection is compatible only if it lies within tol of EVERY member (interval
    [hi-tol, lo+tol]); the minimum is a display representative for fall computation
    only, never a truth value for matching. Ineligible numerics are retained as
    excluded evidence. cands: [(vn, vt, oid, ps)]. status: none|resolved|conflict."""
    nums = [(vn, oid) for vn, vt, oid, ps in cands if vn is not None and ps in DECIDE_NUMERIC]
    excluded = [(oid, f"ineligible_parse_status:{ps}")
                for vn, vt, oid, ps in cands if vn is not None and ps not in DECIDE_NUMERIC]
    if not nums:
        return {"status": "none", "values": [], "obs": [], "excluded": excluded,
                "lo": None, "hi": None, "rep": None}
    vals = [n for n, _ in nums]
    lo, hi = min(vals), max(vals)
    status = "resolved" if (hi - lo) <= tol else "conflict"
    return {"status": status, "values": vals, "obs": [o for _, o in nums],
            "excluded": excluded, "lo": lo, "hi": hi, "rep": lo}


def _conn_in_cluster(conn_inv, cl, tol):
    """True iff conn_inv is within tol of EVERY eligible endpoint-invert witness."""
    if cl["status"] != "resolved" or conn_inv is None or cl["lo"] is None:
        return False
    return (cl["hi"] - tol) <= conn_inv <= (cl["lo"] + tol)


def _issue(cur, run_id, kind, cid, severity, category, code, detail, params=None):
    cur.execute(
        "INSERT INTO reconciliation_issues(run_id,canonical_kind,canonical_id,severity,"
        "category,code,rule_id,rulepack_version,params_json,detail,state) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,'open')",
        (run_id, kind, cid, severity, category, code, code, RULEPACK_VERSION,
         json.dumps(params or {}), detail))


def build_graph(evidence_db, out_db):
    # GATEWAY preflight: reconciliation is the single entry from evidence -> reconciliation DB
    # (every later stage consumes that DB), so refusing incomplete/scoped/blocked evidence here
    # stops it from silently flowing through the whole pipeline. Accept explicitly to override.
    evidence_gate.require_usable_evidence(evidence_db)
    ev = _ro_connect(evidence_db)
    # identity grammar is locale-specific: select the profile recorded at ingest so US bare-numeric
    # / EX ids form canonical pits (UK default keeps S/MH behaviour byte-identical). Fail-closed on
    # modern evidence whose profile metadata is malformed/unknown.
    HP.set_profile(evidence_gate.read_profile_name(ev),
                   overrides=evidence_gate.read_profile_override(ev))
    cfg = ev.execute("SELECT id, config_hash FROM ingest_runs LIMIT 1").fetchone()
    out = init_out(out_db)
    cur = out.cursor()
    # tolerance + Phase 4 SOURCE hashes so two different algorithms can't share a run id
    tol_hash = hashlib.sha1(json.dumps(
        {"level_tol": LEVEL_TOL, "self_loop": SELF_LOOP_ALLOWED,
         "eligibility": ELIGIBILITY_VERSION,
         "decide_identity": sorted(DECIDE_IDENTITY), "decide_numeric": sorted(DECIDE_NUMERIC),
         "algo_src": _src_sha1("phase4_reconcile.py"),
         "schema_src": _src_sha1("phase4_schema.sql"),
         "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version},
        sort_keys=True).encode()).hexdigest()
    cur.execute(
        "INSERT INTO reconciliation_runs(started_at,algo_version,rulepack_version,"
        "ingest_config_hash,evidence_ingest_run,evidence_sha1,schema_version,"
        "tolerance_hash,evidence_db) VALUES(?,?,?,?,?,?,?,?,?)",
        (datetime.now(timezone.utc).isoformat(), ALGO_VERSION, RULEPACK_VERSION,
         cfg[1] if cfg else None, cfg[0] if cfg else None, _sha1_file(evidence_db),
         SCHEMA_VERSION, tol_hash, os.path.abspath(evidence_db)))
    run_id = cur.lastrowid

    # ---- evidence, all NETWORK-scoped ----
    def _strongest(existing, new):
        return new if STATUS_RANK.get(new, 0) > STATUS_RANK.get(existing, 0) else existing

    pit_keys = {}  # (net, pit) -> strongest normalisation status (order-independent)
    for ref, sv in ev.execute(
        "SELECT entity_ref, source_view FROM observations WHERE entity_kind='pit'"):
        pid, st = normalize_node(ref)
        if pid:
            k = (_network_of(sv), pid)
            pit_keys[k] = _strongest(pit_keys.get(k, "none"), st)
    # connections: (net, link) -> [(conn_id, pit, invert)] — eligible parse_status only
    conn_by_link = {}
    for cid, pit, link, inv, ps, sv in ev.execute(
        "SELECT id,parent_pit_ref,link_ref,invert_num,parse_status,source_view "
        "FROM connection_observations"):
        net = _network_of(sv)
        pid, st = normalize_node(pit)
        if pid:
            k = (net, pid)
            pit_keys[k] = _strongest(pit_keys.get(k, "none"), st)
        if link and inv is not None and ps in DECIDE_NUMERIC:
            conn_by_link.setdefault((net, link), []).append((cid, pid, inv))

    # pipes, grouped by (network, ref) so the same link id in two networks stays split
    pipe_fields = {}
    for ref, f, vn, vt, ps, sv, oid in ev.execute(
            "SELECT entity_ref,field,value_num,value_text,parse_status,source_view,id "
            "FROM observations WHERE entity_kind='pipe'"):
        pipe_fields.setdefault((_network_of(sv), ref), {}).setdefault(f, []).append((vn, vt, oid, ps))
    pipes = {}
    for (net, ref), by in pipe_fields.items():
        pipes[(net, ref)] = {
            "us_nodes": _node_candidates(by.get("us_node", [])),
            "ds_nodes": _node_candidates(by.get("ds_node", [])),
            "us_cluster": _cluster_num(by.get("us_il_m", []), LEVEL_TOL),
            "ds_cluster": _cluster_num(by.get("ds_il_m", []), LEVEL_TOL),
        }

    # ---- canonical pits ----
    pit_id = {}
    for (net, pit), st in sorted(pit_keys.items()):
        status = "exact" if st == "exact" else "alias"
        cur.execute(
            "INSERT INTO canonical_pits(run_id,network,asset_status,scoped_id,printed_id,"
            "identity_status) VALUES(?,?,?,?,?,?)",
            (run_id, net, "unknown", f"{net}:{pit}", pit, status))
        pit_id[(net, pit)] = cur.lastrowid

    def get_or_make_terminal(net, printed):
        if (net, printed) in pit_id:
            return pit_id[(net, printed)], False
        if TERMINAL_RE.match(printed or ""):
            cur.execute(
                "INSERT INTO canonical_pits(run_id,network,asset_status,scoped_id,"
                "printed_id,identity_status) VALUES(?,?,?,?,?,?)",
                (run_id, net, "unknown", f"{net}:{printed}", printed, "terminal"))
            pit_id[(net, printed)] = cur.lastrowid
            return pit_id[(net, printed)], True
        return None, False  # unknown id -> NOT a canonical terminal

    # ---- pipes + endpoints (joint assignment + cross-check) ----
    for (net, link), d in sorted(pipes.items()):
        cur.execute("INSERT INTO canonical_pipes(run_id,network,link_id,identity_status) "
                    "VALUES(?,?,?,?)", (run_id, net, link, "exact"))
        cpipe = cur.lastrowid
        cands = list(conn_by_link.get((net, link), []))  # (conn_id, pit, invert)
        uc, dc = d["us_cluster"], d["ds_cluster"]
        fall = (uc["rep"] - dc["rep"]) if (uc["rep"] is not None and dc["rep"] is not None) else None
        indistinct = fall is not None and abs(fall) < 2 * LEVEL_TOL
        used_conn = set()
        assigned_pits = {}

        ends = [("upstream", d["us_nodes"], uc), ("downstream", d["ds_nodes"], dc)]
        for role, node_res, cluster in ends:
            printed = node_res["chosen"]
            node_conflict = node_res["status"] == "conflict"
            invert_conflict = cluster["status"] == "conflict"
            pit, provisional, status, evidence = None, None, "unresolved", []
            # a connection is eligible only if compatible with the WHOLE invert cluster
            matches = [(cid, p, inv) for (cid, p, inv) in cands
                       if _conn_in_cluster(inv, cluster, LEVEL_TOL)]

            # preserve EVERY participating witness (node ids, invert cluster, connections)
            # AND every excluded (ineligible) observation, so the full decision basis is
            # reconstructable from the reconciliation DB alone.
            for nid, oid in node_res["candidates"]:
                evidence.append(("observation", oid,
                                 "supports" if nid == printed else "conflicts", None))
            for oid, reason in node_res["excluded"]:
                evidence.append(("observation", oid, "excluded", reason))
            gate_rel = "conflicts_tolerance_gate" if invert_conflict else "supports_tolerance_gate"
            for oid in cluster["obs"]:
                evidence.append(("observation", oid, gate_rel, None))
            for oid, reason in cluster["excluded"]:
                evidence.append(("observation", oid, "excluded", reason))

            if node_conflict:  # schedule itself has conflicting node observations
                status = "conflicting_identity"
                for c, p, _ in matches:
                    evidence.append(("connection", c, "conflicts", None))
            elif printed:  # printed identity -> require ALL eligible witnesses to agree
                conn_pits = {p for _, p, _ in matches}
                if not matches:
                    pit, status = printed, "schedule_only"
                elif conn_pits == {printed}:            # every eligible witness agrees
                    pit, status = printed, "cross_view_exact"
                    for c, _, _ in matches:
                        evidence.append(("connection", c, "supports", None))
                        used_conn.add(c)
                else:                                    # >=1 witness names a different pit
                    provisional, status = printed, "conflicting_identity"
                    for c, p, _ in matches:
                        evidence.append(("connection", c,
                                         "supports" if p == printed else "conflicts", None))
            elif invert_conflict:  # cannot recover on a conflicted invert cluster
                status = "unresolved"
            else:        # recover from connections — one-time consumption, cluster-gated
                avail = [(cid, p, inv) for (cid, p, inv) in matches if cid not in used_conn]
                uniq = sorted({p for _, p, _ in avail})
                if indistinct:
                    status = "ambiguous_endpoint_identity"
                elif len(uniq) == 1:
                    cid, p, inv = min(avail, key=lambda t: abs(t[2] - cluster["rep"]))
                    if p in assigned_pits.values() and not SELF_LOOP_ALLOWED:
                        status = "ambiguous_endpoint_identity"   # would form a self-loop
                    else:
                        pit, status = p, "connection_only_recovered"
                        used_conn.add(cid)
                        evidence.append(("connection", cid, "supports", None))
                elif len(uniq) > 1:
                    status = "ambiguous_endpoint_identity"

            cpit = None
            if pit:
                cpit, _ = get_or_make_terminal(net, pit)
                if cpit is None:  # unknown id, not a valid terminal
                    status = "unresolved"
            prov_id = None
            if provisional:
                prov_id, _ = get_or_make_terminal(net, provisional)
            if cpit is not None:
                assigned_pits[role] = pit
            cur.execute(
                "INSERT INTO canonical_pipe_ends(canonical_pipe_id,endpoint_role,"
                "canonical_pit_id,provisional_pit_id,identity_status) VALUES(?,?,?,?,?)",
                (cpipe, role, cpit, prov_id, status))
            end_id = cur.lastrowid
            for ekind, eid, rel, reason in evidence:
                if eid is None:
                    continue
                cur.execute(
                    "INSERT INTO identity_memberships(run_id,canonical_kind,canonical_id,"
                    "evidence_kind,evidence_id,relation,exclusion_reason,match_status) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (run_id, "pipe_end", end_id, ekind, eid, rel, reason, status))
            if invert_conflict:  # conflicting endpoint-invert evidence must be surfaced
                _issue(cur, run_id, "pipe_end", end_id, "contradiction", "extraction",
                       "conflicting_endpoint_invert_evidence",
                       f"{link} {role}: invert observations span {cluster['lo']}..{cluster['hi']} "
                       f"(> {LEVEL_TOL} m); invert-based recovery blocked",
                       {"link": link, "role": role, "values": cluster["values"],
                        "observation_ids": cluster["obs"]})
            if status == "conflicting_identity":
                _issue(cur, run_id, "pipe_end", end_id, "contradiction", "extraction",
                       "conflicting_identity",
                       f"{link} {role}: schedule vs connection/duplicate identity disagree",
                       {"link": link, "role": role, "printed": printed})
            elif cpit is None:
                _issue(cur, run_id, "pipe_end", end_id, "warning", "incomplete_graph",
                       "ambiguous_endpoint_identity" if status == "ambiguous_endpoint_identity"
                       else "unresolved_pipe_endpoint",
                       f"{link} {role} endpoint {status}", {"link": link, "role": role})

    # partial-graph summary issue
    total_ends = out.execute("SELECT COUNT(*) FROM canonical_pipe_ends").fetchone()[0]
    unresolved = out.execute(
        "SELECT COUNT(*) FROM canonical_pipe_ends WHERE canonical_pit_id IS NULL").fetchone()[0]
    if unresolved:
        _issue(cur, run_id, "run", run_id, "warning", "incomplete_graph", "partial_graph",
               f"{unresolved} of {total_ends} pipe endpoints unresolved",
               {"unresolved": unresolved, "total": total_ends})

    out.commit()
    stats = {
        "pits": out.execute("SELECT COUNT(*) FROM canonical_pits").fetchone()[0],
        "pipes": out.execute("SELECT COUNT(*) FROM canonical_pipes").fetchone()[0],
        "pipe_ends": total_ends,
        "resolved_ends": total_ends - unresolved,
        "recovered_ends": out.execute(
            "SELECT COUNT(DISTINCT canonical_id) FROM identity_memberships "
            "WHERE match_status='connection_only_recovered'").fetchone()[0],
        "cross_view_ends": out.execute(
            "SELECT COUNT(DISTINCT canonical_id) FROM identity_memberships "
            "WHERE match_status='cross_view_exact'").fetchone()[0],
        "issues": out.execute("SELECT COUNT(*) FROM reconciliation_issues").fetchone()[0],
    }
    ev.close(); out.close()
    return stats


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence_db")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    try:
        stats = build_graph(args.evidence_db, args.out)
    except (evidence_gate.EvidenceIncomplete, evidence_gate.EvidenceProfileError) as e:
        raise SystemExit(f"RECONCILE REFUSED: {e}")
    print("P4.1 GRAPH:", json.dumps(stats, indent=2))
