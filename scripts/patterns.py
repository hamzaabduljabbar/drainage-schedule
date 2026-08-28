"""Regex + vocabulary library for stormwater drainage extraction.

Kept in one place so tuning against a new drawing set / region is a single edit.
Region default = AU. Override with set_region("us"|"uk").
"""
import re

# ---------------------------------------------------------------- pit id prefixes
# Prefix -> canonical pit type. Order matters for the alternation (longest first).
PIT_PREFIXES = {
    "au": {
        "SEP": "Side Entry Pit",
        "GP":  "Grated Pit",
        "JP":  "Junction Pit",
        "FP":  "Field Pit",
        "MH":  "Manhole",
        "SW":  "Stormwater Pit",
        "SP":  "Sump Pit",
        "HW":  "Headwall",
        "EW":  "Endwall",
        "OSD": "On-Site Detention",
        "GPT": "Gross Pollutant Trap",
    },
    "us": {
        "CB":  "Catch Basin",
        "DMH": "Drainage Manhole",
        "JB":  "Junction Box",
        "MH":  "Manhole",
        "DI":  "Drop Inlet",
        "ES":  "End Section",
        "FES": "Flared End Section",
    },
    "uk": {
        "GY":  "Gully",
        "MH":  "Manhole",
        "CH":  "Catchpit",
        "IC":  "Inspection Chamber",
        "OF":  "Outfall",
    },
}

# ---------------------------------------------------------------- pipe materials
MATERIALS = {
    "RCP":  "Reinforced Concrete Pipe",
    "FRC":  "Fibre Reinforced Concrete",
    "UPVC": "uPVC",
    "PVC":  "PVC",
    "HDPE": "HDPE",
    "PE":   "Polyethylene",
    "DICL": "Ductile Iron",
    "VC":   "Vitrified Clay",
    "CPP":  "Corrugated Poly Pipe",
}

# ---------------------------------------------------------------- long-section labels
# Row labels found in the long-section data strip. Lowercased comparison.
LONGSEC_ROW_LABELS = {
    "surface_rl":  ["ground level", "surface level", "natural surface", "design surface", "ns", "ds level"],
    "invert":      ["invert level", "invert", "pipe invert", "il"],
    "pipe":        ["pipe", "pipe size", "size / grade", "size & grade", "pipe / grade"],
    "grade":       ["grade", "gradient", "slope"],
    "chainage":    ["chainage", "chain", "distance"],
    "pit":         ["pit no", "pit number", "structure", "pit id", "mh no", "node"],
}

# page-type classification keywords (lowercased page text search)
PAGE_KEYWORDS = {
    "long_section":   ["long section", "longitudinal section", "pipe long section", "drainage long section"],
    "plan":           ["drainage plan", "stormwater plan", "layout plan", "catchment plan"],
    "schedule_table": ["pit schedule", "pipe schedule", "drainage schedule", "manhole schedule"],
    "detail":         ["typical detail", "standard detail", "pit detail", "sections and details"],
    "cover":          ["cover sheet", "drawing index", "sheet list", "locality plan"],
}

_region = "au"


def set_region(region: str):
    global _region
    region = (region or "au").lower()
    if region not in PIT_PREFIXES:
        raise ValueError(f"unknown region {region!r}; choose au|us|uk")
    _region = region


def region() -> str:
    return _region


def pit_type_for(pit_id: str):
    """Return the pit type inferred from the id prefix, or None."""
    up = pit_id.upper()
    prefixes = sorted(PIT_PREFIXES[_region], key=len, reverse=True)
    for p in prefixes:
        if up.startswith(p):
            return PIT_PREFIXES[_region][p]
    return None


def pit_id_regex():
    """Compiled regex matching a pit tag for the active region, e.g. SEP01 / JP-7 / MH 12."""
    prefixes = sorted(PIT_PREFIXES[_region], key=len, reverse=True)
    alt = "|".join(re.escape(p) for p in prefixes)
    return re.compile(rf"\b(?P<id>(?:{alt})[-\s]?\d{{1,3}}[A-Z]?)\b", re.IGNORECASE)


def normalise_pit_id(raw: str) -> str:
    """SEP 01 / sep-1 -> SEP01 ; keep trailing letter suffixes."""
    m = re.match(r"^\s*([A-Za-z]+)[-\s]?0*(\d+)([A-Za-z]?)\s*$", raw)
    if not m:
        return raw.strip().upper().replace(" ", "").replace("-", "")
    prefix, num, suffix = m.groups()
    return f"{prefix.upper()}{int(num):02d}{suffix.upper()}"


# ---------------------------------------------------------------- value patterns
# Level annotations, tolerant to SL/IL/RL/INV prefixes and =, : separators.
RE_SURFACE = re.compile(r"\b(?:SL|RL|SURF|GL|NS)\s*[:=]?\s*(?P<v>\d{1,4}\.\d{2,3})\b", re.IGNORECASE)
RE_INVERT  = re.compile(r"\b(?:IL|INV|INVERT)\s*(?P<io>IN|OUT|U/?S|D/?S)?\s*[:=]?\s*(?P<v>\d{1,4}\.\d{2,3})\b", re.IGNORECASE)

# pipe callouts: diameter, length, grade, material
RE_DIA      = re.compile(r"(?:Ø|DIA\.?|DN|φ)\s*(?P<v>\d{2,4})\b", re.IGNORECASE)
RE_DIA_MM   = re.compile(r"\b(?P<v>150|225|300|375|450|525|600|675|750|900|1050|1200|1350|1500|1800)\s*(?:mm|Ø|dia)?\b", re.IGNORECASE)
RE_LENGTH   = re.compile(r"\bL\s*[:=]?\s*(?P<v>\d{1,4}\.?\d{0,2})\s*m?\b", re.IGNORECASE)
RE_GRADE    = re.compile(r"(?:@|GRADE|G)\s*[:=]?\s*(?P<v>\d{1,2}\.?\d{0,3})\s*%", re.IGNORECASE)
RE_GRADE_1N = re.compile(r"\b1\s*(?:IN|:)\s*(?P<v>\d{1,4})\b", re.IGNORECASE)  # "1 in 200" style
RE_MATERIAL = re.compile(r"\b(RCP|FRC|UPVC|PVC|HDPE|DICL|VC|CPP|PE)\b", re.IGNORECASE)

# a bare RL-looking number (used inside the long-section strip where labels are row-wide)
RE_BARE_RL = re.compile(r"^\s*(?P<v>\d{1,4}\.\d{2,3})\s*$")


def parse_grade(text: str):
    """Return grade in % from either '2.5%' or '1 in 200' notation, else None."""
    m = RE_GRADE.search(text)
    if m:
        return float(m.group("v"))
    m = RE_GRADE_1N.search(text)
    if m:
        n = float(m.group("v"))
        return round(100.0 / n, 3) if n else None
    return None
