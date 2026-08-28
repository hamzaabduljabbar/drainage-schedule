-- Phase 1 evidence-preserving schema (revised per architecture review #2).
-- EVIDENCE layer only: what the document literally contains, with provenance
-- down to the CELL and TOKEN. No reconciliation / derivation / truth decisions.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- One ingest run. Repeated runs append a new run_id rather than depending only
-- on table deletion; the CLI can prune old runs explicitly.
CREATE TABLE IF NOT EXISTS ingest_runs (
    id           INTEGER PRIMARY KEY,
    started_at   TEXT,
    parser       TEXT,          -- library versions
    config_hash  TEXT,          -- hash of extractor config for reproducibility
    tool_version TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    id           INTEGER PRIMARY KEY,
    run_id       INTEGER REFERENCES ingest_runs(id),
    path         TEXT NOT NULL,
    sha1         TEXT,
    mtime        TEXT,          -- source file modification time
    n_pages      INTEGER,
    status       TEXT           -- supported | unsupported_raster | partial
);

CREATE TABLE IF NOT EXISTS pages (
    id          INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id),
    page_index  INTEGER NOT NULL,     -- 0-based
    width_pt    REAL,
    height_pt   REAL,
    rotation    REAL DEFAULT 0,       -- page /Rotate from the PDF
    cropbox     TEXT,                 -- json [x0,y0,x1,y1]
    n_words     INTEGER,
    is_raster   INTEGER NOT NULL DEFAULT 0,
    status      TEXT,                 -- supported | unsupported_raster
    roles       TEXT
);

CREATE TABLE IF NOT EXISTS text_tokens (
    id                 INTEGER PRIMARY KEY,
    page_id            INTEGER NOT NULL REFERENCES pages(id),
    text               TEXT NOT NULL,
    x0 REAL, y0 REAL, x1 REAL, y1 REAL,   -- page points, top-left origin
    rotation           REAL DEFAULT 0,    -- reserved; only set when derived from geometry
    method             TEXT DEFAULT 'native',
    reversal_candidate INTEGER DEFAULT 0  -- HEURISTIC hypothesis, NOT a confirmed orientation
);
CREATE INDEX IF NOT EXISTS idx_tokens_page ON text_tokens(page_id);

CREATE TABLE IF NOT EXISTS geometry_elements (
    id       INTEGER PRIMARY KEY,
    page_id  INTEGER NOT NULL REFERENCES pages(id),
    kind     TEXT NOT NULL,     -- line | rect
    x0 REAL, y0 REAL, x1 REAL, y1 REAL
);
CREATE INDEX IF NOT EXISTS idx_geom_page ON geometry_elements(page_id);

CREATE TABLE IF NOT EXISTS table_regions (
    id       INTEGER PRIMARY KEY,
    page_id  INTEGER NOT NULL REFERENCES pages(id),
    kind     TEXT,              -- manhole_schedule | pipeline_schedule | unknown
    n_rows   INTEGER,
    n_cols   INTEGER,
    header   TEXT,
    bbox     TEXT
);

-- One observation per (entity, field). Provenance is now CELL + TOKEN level.
CREATE TABLE IF NOT EXISTS observations (
    id              INTEGER PRIMARY KEY,
    page_id         INTEGER REFERENCES pages(id),
    table_region_id INTEGER REFERENCES table_regions(id),
    entity_kind     TEXT NOT NULL,   -- pit | pipe
    entity_ref      TEXT NOT NULL,   -- S01 / PN1.000
    field           TEXT NOT NULL,   -- cl_m | il_m | ...
    value_raw       TEXT,            -- exactly as extracted, untouched
    value_text      TEXT,            -- whitespace-normalised
    value_num       REAL,            -- parsed number IFF parse_status='exact'
    unit            TEXT,
    parse_status    TEXT,            -- exact | normalized | ambiguous | failed | non_numeric
    source_view     TEXT,            -- manhole_schedule | pipeline_schedule
    extraction      TEXT,
    table_bbox      TEXT,            -- region bbox (context)
    cell_bbox       TEXT,            -- the exact table cell [x0,y0,x1,y1]
    token_bbox      TEXT,            -- tightest bbox of the contributing token(s)
    UNIQUE(page_id, table_region_id, entity_kind, entity_ref, field, cell_bbox)
);
CREATE INDEX IF NOT EXISTS idx_obs_entity ON observations(entity_kind, entity_ref, field);

-- P4.0: per-connection evidence from a manhole schedule's connection block
-- (a pit's incoming/outgoing pipes each with their own invert/diameter). Kept as
-- EVIDENCE (verbatim + provenance); reconciliation matches these to pipe ends later.
-- A manhole invert is meaningful only per connection, so it is NOT a pit scalar.
CREATE TABLE IF NOT EXISTS connection_observations (
    id              INTEGER PRIMARY KEY,
    page_id         INTEGER REFERENCES pages(id),
    table_region_id INTEGER REFERENCES table_regions(id),
    parent_pit_ref  TEXT NOT NULL,      -- e.g. S02
    slot_index      INTEGER NOT NULL,   -- vertical order within the cell (0,1,2,…)
    link_ref        TEXT,               -- connecting pipe id if printed (PN1.000 / Plot / NULL)
    role            TEXT,               -- IN | OUT | SL | unknown
    invert_raw      TEXT,
    invert_num      REAL,
    dia_num         REAL,
    parse_status    TEXT,
    source_view     TEXT,
    cell_bbox       TEXT,
    token_bbox      TEXT
);
CREATE INDEX IF NOT EXISTS idx_conn_pit ON connection_observations(parent_pit_ref);

-- Mandatory review flags a downstream stage MUST surface before trusting output.
CREATE TABLE IF NOT EXISTS review_issues (
    id       INTEGER PRIMARY KEY,
    document_id INTEGER REFERENCES documents(id),
    severity TEXT NOT NULL,      -- blocker | warning
    code     TEXT NOT NULL,      -- partial_document | ...
    detail   TEXT
);

CREATE TABLE IF NOT EXISTS run_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- Explicit, audited acceptance of otherwise-incomplete evidence (e.g. a page-scoped ingest, or
-- a document carrying a blocker) so a downstream stage may proceed. Tied to config_hash: a
-- re-ingest changes the fingerprint and invalidates the acceptance. Recorded who/why/when.
CREATE TABLE IF NOT EXISTS evidence_acceptances (
    id          INTEGER PRIMARY KEY,
    state_hash  TEXT NOT NULL, -- fingerprint of the EXACT safety state accepted (config hash +
                               -- document sha1 + status + page scope + full blocker set); the
                               -- preflight recomputes this and requires an exact match, so any
                               -- added/changed blocker, status flip, or source swap invalidates it
    config_hash TEXT,          -- component: the ingest fingerprint (audit)
    doc_sha1    TEXT,          -- component: document content identity (audit)
    doc_status  TEXT,          -- component: status at acceptance time
    page_scope  TEXT,          -- component: accepted page scope (JSON)
    blockers    TEXT,          -- component: blocker codes acknowledged (JSON, sorted)
    accepted_by TEXT NOT NULL, -- who/what accepted
    reason      TEXT NOT NULL, -- why
    accepted_at TEXT NOT NULL  -- ISO8601 UTC
);
