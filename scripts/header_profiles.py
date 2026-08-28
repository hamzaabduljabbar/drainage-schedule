"""Header / locale profiles — config-driven generalisation across consultant families
AND countries.

Different consultants (and countries) label the same field differently, lay tables out
differently, and print values in different UNITS. This module turns raw header cells into
canonical field names via synonym matching, collapses multi-row headers, infers the network
from the title, and — the country-specific part — converts every printed value to ONE
canonical internal representation so the whole reconciliation/topology/derivation core stays
unit-agnostic:

    lengths / levels  -> metres        (UK: as-printed;  US: feet  × 0.3048)
    diameters         -> millimetres   (UK: as-printed;  US: inches × 25.4)
    gradient          -> slope_1x (the 1:X denominator; grade_ratio = 1/slope_1x)
                         (UK: printed as the 1:X denominator; US: printed as a percent)

No drawing- or country-specific logic lives in the extractor — it lives HERE, as data, so a
new consultant family or country is a config edit (a Profile), not a code change. The active
profile is chosen explicitly (`set_profile`, default 'uk'); it is never auto-guessed.
"""
import re


class Profile:
    """One locale/consultant-family configuration. Everything country-specific is data."""
    def __init__(self, name, pit_synonyms, pipe_synonyms, node_id_re, link_id_re,
                 network_keywords, length_factor=1.0, dia_factor=1.0, slope_mode="denominator",
                 display=None, table_settings=None):
        self.name = name
        self.pit_synonyms = pit_synonyms
        self.pipe_synonyms = pipe_synonyms
        self.node_id_re = node_id_re
        self.link_id_re = link_id_re
        self.network_keywords = network_keywords          # ordered [(fragment, network)]
        self.length_factor = length_factor               # printed length/level -> metres
        self.dia_factor = dia_factor                      # printed diameter -> millimetres
        self.slope_mode = slope_mode                      # 'denominator' (1:X) | 'percent'
        self.display = display or {}                      # P5 labels/units (later stage)
        self.combined_cell = None    # optional per-drawing combined-cell split rule (see derive)
        self.connection_cell = None  # optional per-drawing manhole connection-cell parse rule
        self.overrides = None        # the per-drawing override applied on top of a base, if any
        # Ordered pdfplumber find_tables() strategy CANDIDATES. Table geometry is drawing-specific,
        # not purely locale-specific: IDOT structure schedules need 'lines_strict' (default 'lines'
        # snaps adjacent row rules together, collapsing ~35 rows to 3), while other US sets (e.g.
        # Des Moines park tabulations) are only found by the default 'lines'. Ingest tries each
        # candidate per page and keeps the FIRST that yields a classifiable schedule. None = the
        # library default. `table_settings` (singular) is accepted for back-compat and wrapped.
        if table_settings is None:
            self.table_strategies = [None]                # UK: library default only (canary-safe)
        elif isinstance(table_settings, list):
            self.table_strategies = table_settings
        else:
            self.table_strategies = [table_settings, None]
        self.table_settings = self.table_strategies[0]    # legacy single-value accessor

    def derive(self, overrides):
        """Return a NEW Profile = this base with a per-drawing override applied on top.

        This is the self-tuning FRONT DOOR. Only the ingest/display seam may be widened:
        id grammar, header synonyms, network keywords, table-detection strategies, a
        combined-cell split rule, and display labels. Everything that could change a NUMBER
        or relax a safety guarantee — unit factors, slope mode, the profile name, and (by
        omission) the gate/tolerance/confidence model — is UNREACHABLE from an override.

        This is the safety proof of the self-tuning layer: a bad or malicious override can
        only ever cause a value to be BLANK (the evidence gate withholds anything not
        cross-verified) — it can never fabricate a confident-wrong number, because it cannot
        touch unit conversion or the gate. Any unknown/forbidden key raises (fail-closed)."""
        if not overrides:
            return self
        bad = set(overrides) - _OVERRIDE_ALLOWED
        if bad:
            raise ValueError(
                f"override key(s) {sorted(bad)} not permitted — the self-tuning front door "
                f"may only widen ingest/display: {sorted(_OVERRIDE_ALLOWED)}. Unit factors, "
                f"slope mode, and the gate/tolerance/confidence model are deliberately "
                f"unreachable so an override can never fabricate a value.")
        import copy
        pit = copy.deepcopy(self.pit_synonyms)
        pipe = copy.deepcopy(self.pipe_synonyms)
        _merge_synonyms(pit, overrides.get("pit_synonyms"))
        _merge_synonyms(pipe, overrides.get("pipe_synonyms"))
        node_re = re.compile(overrides["node_id_re"], re.I) if "node_id_re" in overrides \
            else self.node_id_re
        link_re = re.compile(overrides["link_id_re"], re.I) if "link_id_re" in overrides \
            else self.link_id_re
        nk = overrides.get("network_keywords")
        network_keywords = [tuple(x) for x in nk] if nk else list(self.network_keywords)
        ts = overrides.get("table_strategies", self.table_strategies)
        disp = dict(self.display)
        disp.update(overrides.get("display") or {})
        p = Profile(self.name, pit, pipe, node_re, link_re, network_keywords,
                    length_factor=self.length_factor, dia_factor=self.dia_factor,
                    slope_mode=self.slope_mode, display=disp, table_settings=ts)
        p.combined_cell = overrides.get("combined_cell", self.combined_cell)
        p.connection_cell = overrides.get("connection_cell", self.connection_cell)
        p.overrides = overrides
        return p


# Override keys the self-tuning front door may set. INGEST/DISPLAY ONLY — deliberately
# excludes length_factor/dia_factor/slope_mode (would fabricate numbers) and `name`, and
# has no reach into the gate/tolerance/confidence model at all.
_OVERRIDE_ALLOWED = {
    "node_id_re", "link_id_re",          # id grammar (replace)
    "pit_synonyms", "pipe_synonyms",     # header synonyms (ADDITIVE merge only)
    "network_keywords",                  # ordered, conflict-aware network keywords (replace)
    "table_strategies",                  # find_tables candidate list (replace)
    "combined_cell",                     # combined-cell split rule (e.g. "ST-A.01 IE=86.35'")
    "connection_cell",                   # manhole connection-cell parse ("P-A.01 IE(IN)=86.35'")
    "display",                           # P5 labels/units (merge) — display only
}


def _merge_synonyms(base, extra):
    """ADDITIVE-ONLY merge of override synonyms into a base synonym dict, in place. Fragments
    are appended to a field's existing list (or a new field is created); nothing is removed or
    replaced. Additive-only matters: widening which header spellings map to a field can only
    ever pull MORE columns into a known field; it cannot silently repoint an existing mapping."""
    if not extra:
        return
    for field, frags in extra.items():
        if isinstance(frags, str):
            frags = [frags]
        base.setdefault(field, [])
        for f in frags:
            fn = norm(f)
            if fn and fn not in [norm(x) for x in base[field]]:
                base[field].append(fn)


# ---- UK profile: the current, validated behaviour, EXACTLY (all unit factors identity) -----
_UK_PIT = {
    "node":           ["manhole number", "manhole ref", "node", "mh ref", "mh no", "structure"],
    "cl_m":           ["cover level", "cl"],
    "depth_m":        ["depth to soffit", "manhole depth", "depth"],
    "chamber_dia_mm": ["manhole size", "manhole dia", "chamber", "dia"],
    "il_m":           ["invert level", "inverts", "invert", "il"],
    "node_type":      ["node type"],
    "mh_type":        ["mh type", "manhole type", "types"],
    "connections":    ["connections", "connection"],
    "coordinates":    ["coordinates", "easting", "northing"],
}
_UK_PIPE = {
    "link":        ["pipe ref", "link", "pipe code", "code"],
    "length_m":    ["pipe length", "length", "len"],
    "slope_1x":    ["gradient", "slope", "fall"],
    "dia_mm":      ["pipe ø", "pipe dia", "diameter", "dia", "ø"],
    "material":    ["pipe material", "material"],
    "link_type":   ["link type"],
    "us_cl_m":     ["us cl"], "us_il_m": ["us il"], "us_depth_m": ["us depth"],
    "ds_cl_m":     ["ds cl"], "ds_il_m": ["ds il"], "ds_depth_m": ["ds depth"],
    "us_node":     ["us node"], "ds_node": ["ds node"],
}
UK = Profile(
    "uk", _UK_PIT, _UK_PIPE,
    node_id_re=re.compile(r"^(S\d{1,3}|F\d{1,3}|MH[FS]?\d+(?:\.\d+)?|MH\d+)$", re.I),
    link_id_re=re.compile(r"^(PN[FS]?\d+(?:\.\d+)?|PN\d+\.\d+)$", re.I),
    network_keywords=[("foul", "foul"), ("surface", "surface"), ("storm", "surface")],
    length_factor=1.0, dia_factor=1.0, slope_mode="denominator",
    display={"length_unit": "m", "dia_unit": "mm", "cover": "Cover level", "invert": "Invert",
             "structure": "Manhole", "networks": {"foul": "foul", "surface": "surface"}},
)

# ---- US profile: best-effort standard US drainage vocabulary + Imperial units. --------------
# NOT yet validated on a real US drawing — the vocabulary/id patterns will be tuned once one is
# available. Units + the profile mechanism are exercised by tests; the synonym coverage is a
# starting point, deliberately conservative (never guesses a value it can't map).
_US_PIT = {
    "node":           ["structure no", "structure", "str no", "str", "mh no", "manhole",
                       "catch basin", "inlet", "dmh", "node"],
    "cl_m":           ["rim elevation", "rim elev", "rim", "top of casting", "grate elevation",
                       "grate elev"],
    "depth_m":        ["structure depth", "rim to invert", "depth"],
    "chamber_dia_mm": ["structure size", "structure dia", "diameter", "dia", "size"],
    "il_m":           ["invert elevation", "invert elev", "inv elev", "invert", "inv",
                       "flowline", "fl"],
    "node_type":      ["structure type", "type"],
    "mh_type":        ["frame type", "casting"],
    "connections":    ["connections", "connection"],
    "coordinates":    ["coordinates", "northing", "easting"],
}
_US_PIPE = {
    # NB: no bare "pipe" — it collides with "pipe size"/"pipe length"/"pipe material".
    "link":        ["pipe no", "pipe ref", "line no", "line", "run", "segment", "structure to"],
    "length_m":    ["pipe length", "length", "len"],
    "slope_1x":    ["slope", "grade", "s ="],
    "dia_mm":      ["pipe size", "pipe dia", "diameter", "size", "dia"],
    "material":    ["pipe material", "material", "pipe type"],
    "link_type":   ["link type"],
    "us_cl_m":     ["us rim"], "us_il_m": ["upstream invert", "us invert", "us inv"],
    "us_depth_m":  ["us depth"],
    "ds_cl_m":     ["ds rim"], "ds_il_m": ["downstream invert", "ds invert", "ds inv"],
    "ds_depth_m":  ["ds depth"],
    "us_node":     ["from structure", "us structure", "upstream structure"],
    "ds_node":     ["to structure", "ds structure", "downstream structure"],
}
US = Profile(
    "us", _US_PIT, _US_PIPE,
    # US structure IDs: prefixed (MH12, CB-3), bare-numeric (17, 21 — common on DOT
    # schedules), and existing-structure "EX N" (EX 5). The regex only ever runs against the
    # ID column cell (phase2_extract applies it to cols[id_field]), so bare \d+ is column-scoped,
    # not a document-wide match.
    node_id_re=re.compile(
        r"^(?:EX[-_ ]?)?(?:(?:MH|CB|DMH|STM|SD|SS|STR|S|I)[-_ ]?)?\d+[A-Za-z]?$", re.I),
    link_id_re=re.compile(r"^((?:P|L|PIPE|RUN)[-_ ]?\d+[A-Za-z]?)$", re.I),
    # phrase-ordered; NO bare "sewer" (it would mis-tag the standard US term "storm sewer" as
    # foul). "sanitary" => foul; any storm/stormwater/storm-drain phrase => surface. A title with
    # both foul and surface indicators is resolved to None (ambiguous) by network_from_title.
    network_keywords=[("sanitary sewer", "foul"), ("sanitary", "foul"), ("foul", "foul"),
                      ("storm sewer", "surface"), ("storm drain", "surface"),
                      ("stormwater", "surface"), ("storm", "surface"), ("drain", "surface")],
    length_factor=0.3048, dia_factor=25.4, slope_mode="percent",
    display={"length_unit": "ft", "dia_unit": "in", "cover": "Rim elevation",
             "invert": "Invert elevation", "structure": "Structure",
             "networks": {"foul": "sanitary", "surface": "storm"}},
    table_settings={"vertical_strategy": "lines_strict",
                    "horizontal_strategy": "lines_strict"},
)

PROFILES = {"uk": UK, "us": US}
ACTIVE = UK


def set_profile(name, overrides=None):
    """Select the active locale profile by name (default 'uk'). Explicit opt-in — never auto.
    An optional per-drawing `overrides` dict is applied on top via Profile.derive (the
    self-tuning front door); it can only widen ingest/display, never fabricate a value."""
    global ACTIVE
    key = (name or "uk").lower()
    if key not in PROFILES:
        raise ValueError(f"unknown profile {name!r}; known: {sorted(PROFILES)}")
    base = PROFILES[key]
    ACTIVE = base.derive(overrides) if overrides else base
    return ACTIVE


# fields whose printed cell may pack several values (one per connecting pipe / per link)
NUMERIC_FIELDS = {"cl_m", "depth_m", "chamber_dia_mm", "il_m", "dia_mm",
                  "length_m", "slope_1x", "us_cl_m", "us_il_m", "us_depth_m",
                  "ds_cl_m", "ds_il_m", "ds_depth_m"}
_LEVEL_FIELDS = {"cl_m", "depth_m", "il_m", "length_m", "us_cl_m", "us_il_m", "us_depth_m",
                 "ds_cl_m", "ds_il_m", "ds_depth_m"}
_DIA_FIELDS = {"chamber_dia_mm", "dia_mm"}

# id-pattern accessors read the ACTIVE profile (module-level names kept for back-compat).
NODE_ID_RE = UK.node_id_re
LINK_ID_RE = UK.link_id_re


def canonical_value(field, value_num):
    """Convert a PRINTED numeric value into the canonical internal unit for its field, using
    the ACTIVE profile. UK factors are identity, so UK values pass through unchanged. Returns
    None for a None input or a degenerate conversion (e.g. slope percent <= 0)."""
    if value_num is None:
        return None
    if field in _LEVEL_FIELDS:
        return value_num * ACTIVE.length_factor
    if field in _DIA_FIELDS:
        return value_num * ACTIVE.dia_factor
    if field == "slope_1x":
        if ACTIVE.slope_mode == "percent":
            return None if value_num <= 0 else 100.0 / value_num   # percent -> 1:X denominator
        return value_num                                            # already the 1:X denominator
    return value_num


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def collapse_header(header_rows):
    """Merge up to N physical header rows into one list of 'parent child' strings."""
    width = max(len(r) for r in header_rows)
    merged = []
    for j in range(width):
        parts = []
        for row in header_rows:
            cell = norm(row[j]) if j < len(row) else ""
            if cell and cell not in parts:
                parts.append(cell)
        merged.append(" ".join(parts))
    return merged


def _match_field(cell_norm, synonyms, exclude=()):
    for field, frags in synonyms.items():
        if field in exclude:
            continue
        for frag in frags:
            if frag in cell_norm:
                return field
    return None


def map_columns(header_cells, kind):
    """Return {canonical_field: column_index} using the ACTIVE profile's synonyms."""
    syn = ACTIVE.pit_synonyms if kind == "manhole_schedule" else ACTIVE.pipe_synonyms
    id_f = id_field(kind)
    out = {}
    for idx, cell in enumerate(header_cells):
        cn = norm(cell)
        if not cn:
            continue
        field = _match_field(cn, syn)
        # The id field legitimately labels exactly one (leftmost) column. If a later column
        # matches it only because a spanning group label leaked in (e.g. 'MANHOLES, CB & INLETS'
        # sitting above the RIM EL. column), fall through to that column's next, more specific
        # match instead of letting the group word shadow it.
        if field == id_f and id_f in out:
            field = _match_field(cn, syn, exclude={id_f})
        if field and field not in out:
            out[field] = idx
    return out


def classify(header_cells, title=""):
    """manhole_schedule | pipeline_schedule | unknown, from header + title text."""
    joined = " ".join(norm(c) for c in header_cells) + " " + norm(title)
    pit_map = map_columns(header_cells, "manhole_schedule")
    pipe_map = map_columns(header_cells, "pipeline_schedule")

    # A structure/manhole schedule carries a strong pit signal — a structure id AND a cover/rim,
    # plus its inverts or per-structure connections — and NEVER a pipe LENGTH column. Decide this
    # first, so a stray 'grade' inside a rim column header (US 'RIM/FORM GRADE') can't misroute a
    # structure table to the pipe branch via the loose slope/grade text trigger below.
    if ("node" in pit_map and "cl_m" in pit_map
            and ("il_m" in pit_map or "connections" in pit_map)
            and "length_m" not in pipe_map):
        return "manhole_schedule"

    pipe_strong = ("slope" in joined or "gradient" in joined or "grade" in joined) and \
        ("pipe ref" in joined or "us il" in joined or "link" in joined or
         "pipe schedule" in joined or "pipe" in joined)
    pit_strong = (("node" in pit_map or ("cl_m" in pit_map and "il_m" in pit_map)) and
                  "manhole schedule" in joined) or ("node" in pit_map and "il_m" in pit_map)

    if "pipe schedule" in joined or pipe_strong:
        return "pipeline_schedule"
    if "manhole schedule" in joined or "structure schedule" in joined or pit_strong:
        return "manhole_schedule"
    if len(pipe_map) >= 4 and ("length_m" in pipe_map or "slope_1x" in pipe_map):
        return "pipeline_schedule"
    if len(pit_map) >= 3 and "node" in pit_map:
        return "manhole_schedule"
    return "unknown"


def network_from_title(title):
    """Network from the schedule title, phrase-ordered and conflict-aware. A title matching
    indicators for BOTH networks (e.g. a combined 'sanitary & storm' sheet) is AMBIGUOUS and
    returns None rather than confidently mis-tagging — network is part of entity identity, so a
    wrong tag corrupts the namespace. 'storm sewer' must resolve to surface, never foul."""
    t = norm(title)
    nets = {net for frag, net in ACTIVE.network_keywords if frag in t}
    if len(nets) != 1:
        return None  # no match, or conflicting foul+surface indicators -> withhold
    return next(iter(nets))


def connection_columns(collapsed, cols):
    """Locate a manhole schedule's per-connection block columns (evidence for P4)."""
    out = {}
    if "il_m" in cols:
        out["invert"] = cols["il_m"]
    for i, h in enumerate(collapsed):
        if norm(h) == "link":
            out["link"] = i
            break
    link_i = out.get("link", -1)
    chamber = cols.get("chamber_dia_mm", -1)
    for i, h in enumerate(collapsed):
        hn = norm(h)
        if ("dia" in hn or "ø" in hn) and i > link_i and i != chamber:
            out["dia"] = i
            break
    return out


def id_field(kind):
    return "node" if kind == "manhole_schedule" else "link"


def id_regex(kind):
    return ACTIVE.node_id_re if kind == "manhole_schedule" else ACTIVE.link_id_re
