"""Phase 3b: long-section extractor — the source of truth.

A drainage long section carries a horizontal DATA STRIP under the profile: rows
labelled GROUND LEVEL / INVERT LEVEL / PIPE / GRADE / CHAINAGE / PIT No. Each pit
sits in a vertical column; the value for a given row is the token whose x-centre
falls in that column band.

Strategy (column-by-x-band):
  1. Locate each labelled row by finding a label token, then take its y-band.
  2. Collect the value tokens on that row (to the right of the label).
  3. Detect column x-positions from the PIT-No row (one x per pit).
  4. For every other row, assign each value token to the nearest column.
  5. A pit = one column. A pipe = the gap between adjacent columns (pipe/grade
     tokens that fall between two pit columns).

This is layout-sensitive; PROXIMITY and band tolerances are tuned constants.
"""
import json
import sqlite3

import patterns

ROW_BAND_PT = 6.0      # vertical tolerance for "same row"
COL_SNAP_PT = 40.0     # horizontal tolerance for "same column"


def _tokens(conn, page_id):
    return conn.execute(
        "SELECT text, x0, y0, x1, y1 FROM tokens WHERE page_id=? ORDER BY y0, x0",
        (page_id,),
    ).fetchall()


def _find_row_label(toks, keywords):
    """Return (y_centre, label_x1) of the first token matching any keyword."""
    for t in toks:
        low = t[0].strip().lower()
        if any(low == kw or low.startswith(kw) for kw in keywords):
            return (t[2] + t[4]) / 2, t[3]
    return None


def _row_values(toks, y_centre, min_x):
    """Tokens on the row band, right of the label."""
    out = []
    for t in toks:
        cy = (t[2] + t[4]) / 2
        cx = (t[1] + t[3]) / 2
        if abs(cy - y_centre) <= ROW_BAND_PT and cx > min_x:
            out.append((cx, t))
    return sorted(out, key=lambda p: p[0])


def _snap_columns(value_tokens, columns):
    """Map each (cx, tok) to the nearest column index within COL_SNAP_PT."""
    mapping = {}
    for cx, tok in value_tokens:
        best_i, best_d = None, COL_SNAP_PT
        for i, colx in enumerate(columns):
            d = abs(cx - colx)
            if d < best_d:
                best_i, best_d = i, d
        if best_i is not None:
            mapping[best_i] = tok
    return mapping


def extract(conn: sqlite3.Connection):
    pit_re = patterns.pit_id_regex()
    pages = conn.execute(
        "SELECT id FROM pages WHERE type='long_section' AND is_raster=0"
    ).fetchall()
    n_pits = n_pipes = 0

    for (page_id,) in pages:
        toks = _tokens(conn, page_id)

        rows = {}
        for key, kws in patterns.LONGSEC_ROW_LABELS.items():
            found = _find_row_label(toks, kws)
            if found:
                rows[key] = found  # (y_centre, label_x1)

        if "pit" not in rows:
            continue  # can't anchor columns without the pit row

        # column x-positions from the pit-id row
        pit_y, pit_x1 = rows["pit"]
        pit_vals = _row_values(toks, pit_y, pit_x1)
        columns, col_ids = [], []
        for cx, tok in pit_vals:
            m = pit_re.search(tok[0])
            if m:
                columns.append(cx)
                col_ids.append(patterns.normalise_pit_id(m.group("id")))
        if not columns:
            continue

        # surface + invert per column
        surface_map = invert_map = {}
        if "surface_rl" in rows:
            y, x1 = rows["surface_rl"]
            surface_map = _snap_columns(_row_values(toks, y, x1), columns)
        if "invert" in rows:
            y, x1 = rows["invert"]
            invert_map = _snap_columns(_row_values(toks, y, x1), columns)

        def bare(tok):
            if tok is None:
                return None
            m = patterns.RE_BARE_RL.match(tok[0]) or patterns.RE_SURFACE.search(tok[0]) \
                or patterns.RE_INVERT.search(tok[0])
            return float(m.group("v")) if m else None

        for i, pit_id in enumerate(col_ids):
            surface = bare(surface_map.get(i))
            invert = bare(invert_map.get(i))
            conn.execute(
                "INSERT INTO pits_raw(page_id, source, pit_id, pit_type, surface_rl,"
                " invert_rl_in, invert_rl_out, x, y, bbox, source_hint) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (page_id, "long_section", pit_id, patterns.pit_type_for(pit_id),
                 surface, invert, invert, columns[i], pit_y, json.dumps([]),
                 "long-section data strip column"),
            )
            n_pits += 1

        # pipes = gap between adjacent columns; read pipe/grade rows in that band
        pipe_map = grade_map = {}
        if "pipe" in rows:
            y, x1 = rows["pipe"]
            pipe_map = _snap_columns(_row_values(toks, y, x1),
                                     [(columns[i] + columns[i + 1]) / 2
                                      for i in range(len(columns) - 1)])
        if "grade" in rows:
            y, x1 = rows["grade"]
            grade_map = _snap_columns(_row_values(toks, y, x1),
                                      [(columns[i] + columns[i + 1]) / 2
                                       for i in range(len(columns) - 1)])

        for i in range(len(col_ids) - 1):
            ptok = pipe_map.get(i)
            gtok = grade_map.get(i)
            dia = length = grade = None
            material = None
            if ptok:
                md = patterns.RE_DIA.search(ptok[0]) or patterns.RE_DIA_MM.search(ptok[0])
                dia = float(md.group("v")) if md else None
                ml = patterns.RE_LENGTH.search(ptok[0])
                length = float(ml.group("v")) if ml else None
                mm = patterns.RE_MATERIAL.search(ptok[0])
                material = mm.group(1).upper() if mm else None
                if grade is None:
                    grade = patterns.parse_grade(ptok[0])
            if gtok and grade is None:
                grade = patterns.parse_grade(gtok[0])

            if any([dia, length, grade, material]):
                conn.execute(
                    "INSERT INTO pipes_raw(page_id, source, from_id, to_id,"
                    " diameter_mm, length_m, grade_pct, material, bbox, source_hint) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (page_id, "long_section", col_ids[i], col_ids[i + 1], dia,
                     length, grade, material, json.dumps([]),
                     "long-section pipe/grade row"),
                )
                n_pipes += 1

    conn.commit()
    return {"longsec_pits": n_pits, "longsec_pipes": n_pipes}
