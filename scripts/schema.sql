-- Stormwater drainage schedule — SQLite intermediate schema.
-- One DB per drawing set. Raw extractions keep their source + bbox so the
-- reconciler can cross-check and the debug PDF can highlight what was consumed.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- One row per PDF page, with its detected role.
CREATE TABLE IF NOT EXISTS pages (
    id        INTEGER PRIMARY KEY,       -- 1-based page index
    sheet_no  TEXT,                      -- e.g. "C-201" if found in title block
    type      TEXT NOT NULL,             -- plan | long_section | detail | schedule_table | cover | unknown
    is_raster INTEGER NOT NULL DEFAULT 0,-- 1 = no text layer (scanned) -> vision/manual
    width_pt  REAL,
    height_pt REAL
);

-- Every text token with page coordinates (for proximity matching + debug render).
CREATE TABLE IF NOT EXISTS tokens (
    id      INTEGER PRIMARY KEY,
    page_id INTEGER NOT NULL REFERENCES pages(id),
    text    TEXT NOT NULL,
    x0      REAL, y0 REAL, x1 REAL, y1 REAL
);
CREATE INDEX IF NOT EXISTS idx_tokens_page ON tokens(page_id);

-- Raw pit rows, one per (source, pit) observation. Reconciler collapses these.
CREATE TABLE IF NOT EXISTS pits_raw (
    id            INTEGER PRIMARY KEY,
    page_id       INTEGER REFERENCES pages(id),
    source        TEXT NOT NULL,         -- plan | long_section | table
    pit_id        TEXT NOT NULL,         -- normalised, e.g. "SEP01"
    pit_type      TEXT,                  -- side entry pit, junction pit, headwall, manhole...
    surface_rl    REAL,                  -- SL / RL at surface
    invert_rl_in  REAL,                  -- IL in (may be NULL)
    invert_rl_out REAL,                  -- IL out (may be NULL)
    x REAL, y REAL,                      -- centroid on page (plan only)
    bbox          TEXT,                  -- json [x0,y0,x1,y1] of the consumed tokens
    source_hint   TEXT                   -- free text: which tokens produced this
);
CREATE INDEX IF NOT EXISTS idx_pitsraw_id ON pits_raw(pit_id);

-- Raw pipe rows, one per (source, segment) observation.
CREATE TABLE IF NOT EXISTS pipes_raw (
    id           INTEGER PRIMARY KEY,
    page_id      INTEGER REFERENCES pages(id),
    source       TEXT NOT NULL,          -- plan | long_section | table
    from_id      TEXT,                   -- upstream pit id
    to_id        TEXT,                   -- downstream pit id
    diameter_mm  REAL,
    length_m     REAL,
    grade_pct    REAL,
    material     TEXT,                   -- RCP / uPVC / HDPE / FRC ...
    il_us        REAL,                   -- invert upstream
    il_ds        REAL,                   -- invert downstream
    bbox         TEXT,
    source_hint  TEXT
);
CREATE INDEX IF NOT EXISTS idx_pipesraw_fromto ON pipes_raw(from_id, to_id);

-- Reconciled + derived pit schedule (final, one row per pit).
CREATE TABLE IF NOT EXISTS pits (
    pit_id        TEXT PRIMARY KEY,
    pit_type      TEXT,
    surface_rl    REAL,
    invert_rl_in  REAL,
    invert_rl_out REAL,
    depth_m       REAL,
    sources       TEXT,                  -- csv of contributing sources
    sheet_no      TEXT,
    confidence    TEXT NOT NULL,         -- HIGH | LOW
    notes         TEXT
);

-- Reconciled + derived pipe schedule (final, one row per segment).
CREATE TABLE IF NOT EXISTS pipes (
    id           INTEGER PRIMARY KEY,
    from_id      TEXT,
    to_id        TEXT,
    diameter_mm  REAL,
    material     TEXT,
    length_m     REAL,
    grade_pct    REAL,
    il_us        REAL,
    il_ds        REAL,
    sources      TEXT,
    sheet_no     TEXT,
    confidence   TEXT NOT NULL,          -- HIGH | LOW
    notes        TEXT,
    UNIQUE(from_id, to_id)
);

-- Run-level summary line for the report + Excel footer.
CREATE TABLE IF NOT EXISTS run_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
