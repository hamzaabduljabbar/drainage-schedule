-- Phase 4 reconciliation schema (relational provenance, per architecture review).
-- Lives in its own DB attached to the read-only evidence DB; Phase 4 NEVER mutates
-- Phase 1/2 evidence. Conflicts carry NULL canonical values; every candidate and its
-- supporting/​conflicting evidence is stored relationally, not as JSON id-lists.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS reconciliation_runs (
    id               INTEGER PRIMARY KEY,
    started_at       TEXT,
    algo_version     TEXT,
    rulepack_version TEXT,
    ingest_config_hash TEXT,     -- extractor config fingerprint
    evidence_ingest_run INTEGER, -- the specific ingest run consumed
    evidence_sha1    TEXT,        -- content hash of the evidence DB file
    schema_version   TEXT,
    tolerance_hash   TEXT,        -- rule-pack / tolerance payload hash
    evidence_db      TEXT
);

-- Canonical identities. Scoped keys (network + asset status) so the same printed id
-- on different networks/phases never merges. Each carries a match decision + status.
CREATE TABLE IF NOT EXISTS canonical_pits (
    id           INTEGER PRIMARY KEY,
    run_id       INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    network      TEXT,            -- foul | surface | unknown
    asset_status TEXT,            -- existing | proposed | unknown
    scoped_id    TEXT NOT NULL,   -- network-scoped canonical id
    printed_id   TEXT,
    sheet        TEXT,
    identity_status TEXT,         -- exact | alias | topology_supported | terminal | ambiguous | human
    UNIQUE(run_id, scoped_id)
);

CREATE TABLE IF NOT EXISTS canonical_pipes (
    id        INTEGER PRIMARY KEY,
    run_id    INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    network   TEXT,
    link_id   TEXT NOT NULL,
    identity_status TEXT,
    UNIQUE(run_id, network, link_id)
);

-- Pipe endpoints — inverts live HERE, on a (pipe, endpoint_role, pit), never as a
-- pit scalar. Resolves the "S02 invert at PN1.000 vs at PN1.001" ambiguity.
CREATE TABLE IF NOT EXISTS canonical_pipe_ends (
    id               INTEGER PRIMARY KEY,
    canonical_pipe_id INTEGER NOT NULL REFERENCES canonical_pipes(id),
    endpoint_role    TEXT NOT NULL,      -- upstream | downstream
    canonical_pit_id INTEGER REFERENCES canonical_pits(id),  -- NULL unless resolved
    provisional_pit_id INTEGER REFERENCES canonical_pits(id),-- disputed/printed but not trusted
    identity_status  TEXT,               -- cross_view_exact | schedule_only |
                                         -- connection_only_recovered | conflicting_identity |
                                         -- ambiguous_endpoint_identity | unresolved
    UNIQUE(canonical_pipe_id, endpoint_role)
);

-- Which raw observations/connections were judged to be the same canonical entity.
CREATE TABLE IF NOT EXISTS identity_memberships (
    id             INTEGER PRIMARY KEY,
    run_id         INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    canonical_kind TEXT NOT NULL,        -- pit | pipe | pipe_end
    canonical_id   INTEGER NOT NULL,
    evidence_kind  TEXT NOT NULL,        -- observation | connection
    evidence_id    INTEGER NOT NULL,     -- id in the evidence DB
    relation       TEXT,                 -- supports | conflicts | excluded
    exclusion_reason TEXT,
    match_status   TEXT                  -- the endpoint identity_status at decision time
);

-- P4.2 resolver runs — recorded separately from the P4.1 reconciliation run so a
-- change in resolver logic/config is auditable even against the same P4.1 graph.
CREATE TABLE IF NOT EXISTS resolver_runs (
    id                 INTEGER PRIMARY KEY,
    reconciliation_run INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    started_at         TEXT,
    resolver_version   TEXT,          -- e.g. phase4.2-x.y.z
    resolver_src_sha1  TEXT,          -- content hash of phase4_resolve.py
    eligibility_version TEXT,         -- P4.2's effective parse-status policy
    family_policy_version TEXT,       -- versioned source-family eligibility policy
    tolerance          REAL,          -- effective invert match tolerance
    evidence_sha1      TEXT,          -- evidence DB content hash (checkpointed main file)
    recon_sha1         TEXT,          -- LOGICAL hash of the P4.1 input graph tables
    stage              TEXT,          -- persisted stage identity: resolve (P4.2) | derive (P4.3)
    status             TEXT DEFAULT 'running'  -- running | complete | failed | superseded
);

-- One CURRENT resolution per (canonical entity, field, qualifier). Resolutions are
-- IMMUTABLE per resolver run: a rerun inserts a new row and marks the prior one
-- is_current=0 / superseded_by_run=<new>, never deletes it. Conflicts => value NULL.
-- UNIQUE includes resolver_run_id so historical runs coexist for audit.
CREATE TABLE IF NOT EXISTS field_resolutions (
    id                INTEGER PRIMARY KEY,
    run_id            INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    resolver_run_id   INTEGER REFERENCES resolver_runs(id),   -- which P4.2 pass wrote this
    canonical_kind    TEXT NOT NULL,     -- pit | pipe | pipe_end
    canonical_id      INTEGER NOT NULL,
    field             TEXT NOT NULL,     -- cl_m | depth_to_invert_m | invert_level_m | ...
    qualifier_kind    TEXT NOT NULL DEFAULT 'pit_scalar', -- non-null so UNIQUE works
    qualifier_ref     TEXT NOT NULL DEFAULT '',
    resolved_value_num REAL,             -- NULL when status = observed_conflicting
    unit              TEXT,
    status            TEXT NOT NULL,     -- cross_view_agreeing | observed_single |
                                         -- observed_conflicting | derived_* | missing | human_verified
    -- three independent confidence axes (v3). status is retained as the legacy single rank;
    -- these are the axes downstream logic should branch on. Back-mapped from status on migrate.
    origin            TEXT,              -- observed | inferred_topology | derived
    agreement         TEXT,              -- cross_source | single_source | constrained | ambiguous | conflicting
    display_state     TEXT,              -- confirmed | review | withheld
    is_current        INTEGER NOT NULL DEFAULT 1,   -- 0 once a later run supersedes it
    superseded_by_run INTEGER REFERENCES resolver_runs(id),
    UNIQUE(run_id, canonical_kind, canonical_id, field, qualifier_kind, qualifier_ref,
           resolver_run_id)
);

-- Every alternative value for a resolution (all witnesses preserved).
CREATE TABLE IF NOT EXISTS resolution_candidates (
    id                  INTEGER PRIMARY KEY,
    field_resolution_id INTEGER NOT NULL REFERENCES field_resolutions(id),
    value_num           REAL,
    value_text          TEXT,
    source_view         TEXT,
    witness_group       TEXT               -- lineage key (view+region); dup values share one
);

-- Links a candidate to the immutable evidence row(s) it came from, with relation.
CREATE TABLE IF NOT EXISTS resolution_evidence (
    id           INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES resolution_candidates(id),
    evidence_kind TEXT NOT NULL,           -- observation | connection
    evidence_id  INTEGER NOT NULL,
    relation     TEXT NOT NULL             -- supports | conflicts | excluded
);

-- Derivations: formula + version + the exact resolutions used as inputs.
CREATE TABLE IF NOT EXISTS derivations (
    id                  INTEGER PRIMARY KEY,
    field_resolution_id INTEGER NOT NULL REFERENCES field_resolutions(id),
    formula_id          TEXT,
    formula_version     TEXT,
    raw_result          REAL,
    rounding            TEXT,
    unit                TEXT,
    is_current          INTEGER NOT NULL DEFAULT 1,   -- 0 when an input resolution is superseded
    superseded_by_run   INTEGER REFERENCES resolver_runs(id)
);
CREATE TABLE IF NOT EXISTS derivation_inputs (
    id                     INTEGER PRIMARY KEY,
    derivation_id          INTEGER NOT NULL REFERENCES derivations(id),
    input_field_resolution_id INTEGER NOT NULL REFERENCES field_resolutions(id)
);

-- Structured, rule-versioned issues for the review queue.
CREATE TABLE IF NOT EXISTS reconciliation_issues (
    id               INTEGER PRIMARY KEY,
    run_id           INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    resolver_run_id  INTEGER REFERENCES resolver_runs(id),  -- P4.2 pass that raised it (NULL = P4.1)
    canonical_kind   TEXT,
    canonical_id     INTEGER,
    severity         TEXT NOT NULL,        -- contradiction | warning | info
    category         TEXT,                 -- math | extraction | engineering | project_rule | incomplete_graph
    code             TEXT NOT NULL,
    rule_id          TEXT,
    rulepack_version TEXT,
    params_json      TEXT,
    detail           TEXT,
    state            TEXT DEFAULT 'open'   -- open | acknowledged | resolved | waived
);

-- Human review is a decision record with lineage, never an in-place overwrite.
CREATE TABLE IF NOT EXISTS review_decisions (
    id                  INTEGER PRIMARY KEY,
    field_resolution_id INTEGER NOT NULL REFERENCES field_resolutions(id),
    reviewer            TEXT,
    decided_at          TEXT,
    reason              TEXT,
    selected_candidate_id INTEGER REFERENCES resolution_candidates(id),
    prior_resolution_status TEXT,
    tool_version        TEXT,
    valid_after_reingest INTEGER DEFAULT 0,
    applicability       TEXT DEFAULT 'current'  -- current | stale_after_resolver_run
                                                -- (decisions are NEVER deleted on rerun)
);

-- Enforce the "one CURRENT resolution per logical key" invariant at the schema level,
-- so no future code path, manual edit, or interrupted migration can leave two current
-- rows for the same field. Historical (is_current=0) rows are unconstrained.
CREATE UNIQUE INDEX IF NOT EXISTS ux_field_resolutions_current
    ON field_resolutions(run_id, canonical_kind, canonical_id, field,
                         qualifier_kind, qualifier_ref)
    WHERE is_current = 1;

-- Current-only interfaces. P4.3 / P4.5 MUST read these, never the base tables, so a
-- forgotten is_current predicate cannot silently mix superseded history with live data.
CREATE VIEW IF NOT EXISTS current_field_resolutions AS
    SELECT * FROM field_resolutions WHERE is_current = 1;
CREATE VIEW IF NOT EXISTS current_derivations AS
    SELECT * FROM derivations WHERE is_current = 1;
-- An issue is CURRENT when its producing run has not been superseded. This keeps a
-- still-valid P4.2 issue visible after a LATER stage (P4.3) run — only a rerun of the
-- SAME stage (which marks its prior run 'superseded') retires that stage's issues.
CREATE VIEW IF NOT EXISTS current_reconciliation_issues AS
    SELECT * FROM reconciliation_issues
    WHERE resolver_run_id IS NULL   -- P4.1 graph issues
       OR resolver_run_id IN (SELECT id FROM resolver_runs WHERE status != 'superseded');

-- ===================================================================================
-- P4.1b Convention Topology Recovery (schema v3). Inferred output is kept STRICTLY
-- separate from evidence and from observed field_resolutions. Nothing here is ever
-- written back to the evidence DB or to connection_observations.
-- ===================================================================================

-- Generalized typed provenance/invalidation edges. The supersession closure walks THIS
-- table (derivation_inputs becomes a special case). Observations are immutable roots and
-- only ever appear as an input.
CREATE TABLE IF NOT EXISTS artifact_dependencies (
    id            INTEGER PRIMARY KEY,
    created_by_run INTEGER REFERENCES resolver_runs(id),
    output_kind   TEXT NOT NULL,   -- field_resolution | topology_hypothesis | endpoint_assertion | node
    output_id     INTEGER NOT NULL,
    input_kind    TEXT NOT NULL,   -- observation | field_resolution | topology_hypothesis | endpoint_assertion | node
    input_id      INTEGER NOT NULL,
    relation      TEXT NOT NULL    -- constrains | asserts | resolves | derives
);
CREATE INDEX IF NOT EXISTS ix_artifact_dependencies_input
    ON artifact_dependencies(input_kind, input_id);

-- One enumerated topology hypothesis for a span between two anchor manholes.
CREATE TABLE IF NOT EXISTS topology_hypotheses (
    id                 INTEGER PRIMARY KEY,
    run_id             INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    resolver_run_id    INTEGER REFERENCES resolver_runs(id),
    convention_version TEXT,
    rulepack_id        TEXT,
    network            TEXT,
    run_label          TEXT,           -- convention run token (e.g. 'F1')
    span_from_anchor   TEXT,
    span_to_anchor     TEXT,
    status             TEXT NOT NULL,  -- consistent_unique | ambiguous | gradient_conflict |
                                       -- uncorroborated | search_incomplete
    survivor_count     INTEGER,
    overlap_class      TEXT,           -- strong | marginal | none | indeterminate
    residual           REAL,
    tolerance_interval_json TEXT,
    score              REAL,
    is_current         INTEGER NOT NULL DEFAULT 1,
    superseded_by_run  INTEGER REFERENCES resolver_runs(id)
);

-- The proposed edges (pipe endpoints + synthetic intermediate nodes) for ONE hypothesis.
CREATE TABLE IF NOT EXISTS topology_hypothesis_edges (
    id            INTEGER PRIMARY KEY,
    hypothesis_id INTEGER NOT NULL REFERENCES topology_hypotheses(id),
    seg_index     INTEGER,
    pipe_link     TEXT,
    us_node_ref   TEXT,
    ds_node_ref   TEXT,
    orientation   TEXT             -- forward | reverse (relative to convention numbering)
);

-- Content-addressed intermediate node with no manhole. NEVER a real manhole; never in the
-- Manhole Schedule. content_id excludes any run/row id, timestamp, or insertion order.
CREATE TABLE IF NOT EXISTS synthetic_chain_nodes (
    id            INTEGER PRIMARY KEY,
    run_id        INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    content_id    TEXT NOT NULL,   -- versioned hash over canonical content only
    hash_input    TEXT,            -- the exact string hashed, for audit
    scoped_id     TEXT,            -- readable id
    network       TEXT,
    upstream_pipe TEXT,
    downstream_pipe TEXT,
    boundary_token TEXT,
    UNIQUE(run_id, content_id)
);

-- Downstream-consumable output of a UNIQUE surviving hypothesis. An ANCHOR endpoint carries
-- anchor_invert_value + canonical_node_id; a SYNTHETIC endpoint carries synthetic_node_id
-- and anchor_invert_value = NULL (its invert is DERIVED later, never asserted here).
CREATE TABLE IF NOT EXISTS recovered_endpoint_assertions (
    id                 INTEGER PRIMARY KEY,
    run_id             INTEGER NOT NULL REFERENCES reconciliation_runs(id),
    resolver_run_id    INTEGER REFERENCES resolver_runs(id),
    hypothesis_id      INTEGER NOT NULL REFERENCES topology_hypotheses(id),
    canonical_pipe_end_id INTEGER REFERENCES canonical_pipe_ends(id),
    node_kind          TEXT,        -- anchor | synthetic
    canonical_node_id  INTEGER,     -- canonical_pits.id (anchor) OR synthetic_chain_nodes.id
    display_ref        TEXT,        -- text for display only; joins use canonical_node_id
    anchor_invert_value REAL,       -- NULL for synthetic endpoints
    origin             TEXT NOT NULL DEFAULT 'inferred_topology',
    is_current         INTEGER NOT NULL DEFAULT 1,
    superseded_by_run  INTEGER REFERENCES resolver_runs(id)
);

CREATE VIEW IF NOT EXISTS current_topology_hypotheses AS
    SELECT * FROM topology_hypotheses WHERE is_current = 1;
CREATE VIEW IF NOT EXISTS current_endpoint_assertions AS
    SELECT * FROM recovered_endpoint_assertions WHERE is_current = 1;
