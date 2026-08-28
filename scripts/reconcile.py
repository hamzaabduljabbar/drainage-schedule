"""Phase 4: reconciliation — the two-witness confidence engine.

Collapse pits_raw / pipes_raw (multiple source observations of the same object)
into the final pits / pipes tables, assigning HIGH/LOW confidence:

  HIGH  = >=2 sources present AND their key level agrees within tolerance
  LOW   = single source, or sources disagree (both values noted)
"""
import sqlite3
from collections import defaultdict

LEVEL_TOL = 0.005  # metres — inverts agree within 5 mm


def _agree(values):
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return None  # can't confirm
    return (max(vals) - min(vals)) <= LEVEL_TOL


def _pick(values):
    """First non-null, preferring order the callers pass (table/longsec first)."""
    for v in values:
        if v is not None:
            return v
    return None


def reconcile(conn: sqlite3.Connection):
    # ---- pits ----
    rows = conn.execute(
        "SELECT source, pit_id, pit_type, surface_rl, invert_rl_in, invert_rl_out,"
        " page_id FROM pits_raw"
    ).fetchall()
    by_pit = defaultdict(list)
    for r in rows:
        by_pit[r[1]].append(r)

    conn.execute("DELETE FROM pits")
    for pit_id, obs in by_pit.items():
        # prefer long_section > table > plan for authoritative levels
        order = {"long_section": 0, "table": 1, "plan": 2}
        obs = sorted(obs, key=lambda o: order.get(o[0], 9))
        sources = sorted({o[0] for o in obs})

        pit_type = _pick([o[2] for o in obs])
        surface = _pick([o[3] for o in obs])
        inv_in = _pick([o[4] for o in obs])
        inv_out = _pick([o[5] for o in obs])
        sheet = conn.execute("SELECT sheet_no FROM pages WHERE id=?", (obs[0][6],)).fetchone()
        sheet_no = sheet[0] if sheet else None

        notes = []
        inv_all = [o[4] for o in obs] + [o[5] for o in obs]
        agree = _agree([v for v in inv_all if v is not None])
        if len(sources) >= 2 and agree:
            conf = "HIGH"
        else:
            conf = "LOW"
            if len(sources) < 2:
                notes.append(f"single source ({sources[0]})")
            elif agree is False:
                notes.append(f"invert mismatch across sources: {sorted(set(v for v in inv_all if v is not None))}")

        conn.execute(
            "INSERT INTO pits(pit_id, pit_type, surface_rl, invert_rl_in, invert_rl_out,"
            " depth_m, sources, sheet_no, confidence, notes) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (pit_id, pit_type, surface, inv_in, inv_out, None, ",".join(sources),
             sheet_no, conf, "; ".join(notes)),
        )

    # ---- pipes ----
    prows = conn.execute(
        "SELECT source, from_id, to_id, diameter_mm, length_m, grade_pct, material,"
        " il_us, il_ds, page_id FROM pipes_raw"
    ).fetchall()
    by_pipe = defaultdict(list)
    for r in prows:
        key = tuple(sorted([r[1] or "", r[2] or ""]))
        by_pipe[key].append(r)

    conn.execute("DELETE FROM pipes")
    for key, obs in by_pipe.items():
        order = {"long_section": 0, "table": 1, "plan": 2}
        obs = sorted(obs, key=lambda o: order.get(o[0], 9))
        sources = sorted({o[0] for o in obs})
        from_id = _pick([o[1] for o in obs])
        to_id = _pick([o[2] for o in obs])
        dia = _pick([o[3] for o in obs])
        length = _pick([o[4] for o in obs])
        grade = _pick([o[5] for o in obs])
        material = _pick([o[6] for o in obs])
        il_us = _pick([o[7] for o in obs])
        il_ds = _pick([o[8] for o in obs])
        sheet = conn.execute("SELECT sheet_no FROM pages WHERE id=?", (obs[0][9],)).fetchone()
        sheet_no = sheet[0] if sheet else None

        notes = []
        dia_agree = _agree([o[3] for o in obs])
        if len(sources) >= 2 and dia_agree is not False:
            conf = "HIGH"
        else:
            conf = "LOW"
            if len(sources) < 2:
                notes.append(f"single source ({sources[0]})")
            elif dia_agree is False:
                notes.append("diameter mismatch across sources")

        conn.execute(
            "INSERT OR REPLACE INTO pipes(from_id, to_id, diameter_mm, material,"
            " length_m, grade_pct, il_us, il_ds, sources, sheet_no, confidence, notes) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (from_id, to_id, dia, material, length, grade, il_us, il_ds,
             ",".join(sources), sheet_no, conf, "; ".join(notes)),
        )

    conn.commit()
    npits = conn.execute("SELECT COUNT(*) FROM pits").fetchone()[0]
    npipes = conn.execute("SELECT COUNT(*) FROM pipes").fetchone()[0]
    return {"pits": npits, "pipes": npipes}
