"""Phase 3a: plan-view extractor.

Finds pit tags on the layout and the level annotations printed near them, plus
pipe callouts (diameter / length / grade / material) sitting on the pipe runs.
Uses spatial proximity in page points — a token belongs to a pit if it is within
PROXIMITY_PT of the pit-id token.
"""
import json
import sqlite3

import patterns

PROXIMITY_PT = 90.0  # ~32 mm at 72 dpi; tune per drawing scale


def _tokens(conn, page_id):
    return conn.execute(
        "SELECT text, x0, y0, x1, y1 FROM tokens WHERE page_id=?", (page_id,)
    ).fetchall()


def _centre(tok):
    _, x0, y0, x1, y1 = tok
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def _near(a, b):
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 <= PROXIMITY_PT


def extract(conn: sqlite3.Connection):
    pit_re = patterns.pit_id_regex()
    pages = conn.execute("SELECT id FROM pages WHERE type='plan' AND is_raster=0").fetchall()
    n_pits = n_pipes = 0

    for (page_id,) in pages:
        toks = _tokens(conn, page_id)

        # --- pits: any token containing a pit id ---
        pit_tokens = []
        for t in toks:
            m = pit_re.search(t[0])
            if m:
                pit_tokens.append((patterns.normalise_pit_id(m.group("id")), t))

        for pit_id, ptok in pit_tokens:
            surface = inv_in = inv_out = None
            consumed = [ [ptok[1], ptok[2], ptok[3], ptok[4] ] ]
            for t in toks:
                if t is ptok or not _near(ptok, t):
                    continue
                ms = patterns.RE_SURFACE.search(t[0])
                if ms and surface is None:
                    surface = float(ms.group("v"))
                    consumed.append([t[1], t[2], t[3], t[4]])
                mi = patterns.RE_INVERT.search(t[0])
                if mi:
                    io = (mi.group("io") or "").upper().replace("/", "")
                    v = float(mi.group("v"))
                    if io in ("IN", "US") and inv_in is None:
                        inv_in = v; consumed.append([t[1], t[2], t[3], t[4]])
                    elif io in ("OUT", "DS") and inv_out is None:
                        inv_out = v; consumed.append([t[1], t[2], t[3], t[4]])
                    elif inv_out is None:
                        inv_out = v; consumed.append([t[1], t[2], t[3], t[4]])

            cx, cy = _centre(ptok)
            conn.execute(
                "INSERT INTO pits_raw(page_id, source, pit_id, pit_type, surface_rl,"
                " invert_rl_in, invert_rl_out, x, y, bbox, source_hint) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (page_id, "plan", pit_id, patterns.pit_type_for(pit_id), surface,
                 inv_in, inv_out, cx, cy, json.dumps(consumed), "plan tag + nearby levels"),
            )
            n_pits += 1

        # --- pipes: callouts on the runs. Snap each callout to its 2 nearest pits. ---
        for t in toks:
            dia = None
            md = patterns.RE_DIA.search(t[0]) or patterns.RE_DIA_MM.search(t[0])
            if md:
                dia = float(md.group("v"))
            length = None
            ml = patterns.RE_LENGTH.search(t[0])
            if ml:
                try:
                    length = float(ml.group("v"))
                except ValueError:
                    length = None
            grade = patterns.parse_grade(t[0])
            mm = patterns.RE_MATERIAL.search(t[0])
            material = mm.group(1).upper() if mm else None

            if not any([dia, length, grade, material]):
                continue

            # nearest two pit tokens => from/to
            ranked = sorted(
                pit_tokens,
                key=lambda pt: (_centre(pt[1])[0] - _centre(t)[0]) ** 2
                + (_centre(pt[1])[1] - _centre(t)[1]) ** 2,
            )
            from_id = ranked[0][0] if len(ranked) >= 1 else None
            to_id = ranked[1][0] if len(ranked) >= 2 else None

            conn.execute(
                "INSERT INTO pipes_raw(page_id, source, from_id, to_id, diameter_mm,"
                " length_m, grade_pct, material, bbox, source_hint) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (page_id, "plan", from_id, to_id, dia, length, grade, material,
                 json.dumps([[t[1], t[2], t[3], t[4]]]), "plan pipe callout"),
            )
            n_pipes += 1

    conn.commit()
    return {"plan_pits": n_pits, "plan_pipes": n_pipes}
