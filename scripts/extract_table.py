"""Phase 3c: schedule-table extractor.

If the drafter has already drawn a pit/pipe schedule table on a sheet, steal it.
Uses pdfplumber's ruling-line table detection, then maps header cells to our
schema by fuzzy header matching. Everything found here is a third witness.
"""
import json
import re
import sqlite3

import patterns

try:
    import pdfplumber
except ImportError:  # pragma: no cover
    pdfplumber = None

# header token -> schema field
PIT_HEADERS = {
    "pit_id":     ["pit", "id", "no", "structure", "node", "mh"],
    "pit_type":   ["type", "description"],
    "surface_rl": ["surface", "ground", "cover", "top", "sl", "rl"],
    "invert_rl":  ["invert", "il", "inv"],
    "depth_m":    ["depth"],
}
PIPE_HEADERS = {
    "from_id":     ["from", "us", "upstream"],
    "to_id":       ["to", "ds", "downstream"],
    "diameter_mm": ["dia", "size", "diameter", "dn"],
    "material":    ["material", "class", "type"],
    "length_m":    ["length", "len"],
    "grade_pct":   ["grade", "gradient", "slope", "fall"],
}


def _match_columns(header_row, header_map):
    """Return {schema_field: col_index} for a header row."""
    out = {}
    for idx, cell in enumerate(header_row):
        low = (cell or "").strip().lower()
        for field, kws in header_map.items():
            if field in out:
                continue
            if any(kw in low for kw in kws):
                out[field] = idx
    return out


def _num(cell):
    if cell is None:
        return None
    m = re.search(r"-?\d{1,4}\.?\d{0,3}", str(cell))
    return float(m.group(0)) if m else None


def extract(conn: sqlite3.Connection, pdf_path: str):
    if pdfplumber is None:
        return {"table_pits": 0, "table_pipes": 0}

    pages = dict(conn.execute(
        "SELECT id, type FROM pages WHERE type='schedule_table' AND is_raster=0"
    ).fetchall())
    if not pages:
        return {"table_pits": 0, "table_pipes": 0}

    n_pits = n_pipes = 0
    with pdfplumber.open(pdf_path) as pdf:
        for page_id in pages:
            page = pdf.pages[page_id - 1]
            for table in page.extract_tables() or []:
                if not table or len(table) < 2:
                    continue
                header = [c or "" for c in table[0]]
                pit_cols = _match_columns(header, PIT_HEADERS)
                pipe_cols = _match_columns(header, PIPE_HEADERS)

                is_pipe = "from_id" in pipe_cols and "to_id" in pipe_cols
                for row in table[1:]:
                    if not any(row):
                        continue
                    if is_pipe:
                        def g(f):
                            i = pipe_cols.get(f)
                            return row[i] if i is not None and i < len(row) else None
                        from_id = patterns.normalise_pit_id(g("from_id")) if g("from_id") else None
                        to_id = patterns.normalise_pit_id(g("to_id")) if g("to_id") else None
                        if not (from_id or to_id):
                            continue
                        mat = None
                        if g("material"):
                            mmt = patterns.RE_MATERIAL.search(str(g("material")))
                            mat = mmt.group(1).upper() if mmt else str(g("material")).strip()
                        conn.execute(
                            "INSERT INTO pipes_raw(page_id, source, from_id, to_id,"
                            " diameter_mm, length_m, grade_pct, material, bbox, source_hint) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (page_id, "table", from_id, to_id, _num(g("diameter_mm")),
                             _num(g("length_m")), _num(g("grade_pct")), mat,
                             json.dumps([]), "existing pipe schedule table"),
                        )
                        n_pipes += 1
                    elif "pit_id" in pit_cols:
                        def g(f):
                            i = pit_cols.get(f)
                            return row[i] if i is not None and i < len(row) else None
                        raw_id = g("pit_id")
                        if not raw_id or not patterns.pit_id_regex().search(str(raw_id)):
                            continue
                        pit_id = patterns.normalise_pit_id(str(raw_id))
                        inv = _num(g("invert_rl"))
                        conn.execute(
                            "INSERT INTO pits_raw(page_id, source, pit_id, pit_type,"
                            " surface_rl, invert_rl_in, invert_rl_out, bbox, source_hint) "
                            "VALUES(?,?,?,?,?,?,?,?,?)",
                            (page_id, "table", pit_id,
                             g("pit_type") or patterns.pit_type_for(pit_id),
                             _num(g("surface_rl")), inv, inv, json.dumps([]),
                             "existing pit schedule table"),
                        )
                        n_pits += 1

    conn.commit()
    return {"table_pits": n_pits, "table_pipes": n_pipes}
