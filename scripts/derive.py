"""Phase 5: derivation + sanity checks.

Fill gaps from drainage physics, then flag anything that looks wrong. Every
derived value downgrades the row to LOW and is noted. Sanity flags append to
notes but do NOT change the numbers.
"""
import sqlite3

STD_DIAMETERS = {150, 225, 300, 375, 450, 525, 600, 675, 750, 900, 1050, 1200, 1350, 1500, 1800}
GRADE_MIN, GRADE_MAX = 0.5, 10.0     # %
DEPTH_MIN, DEPTH_MAX = 0.6, 6.0      # m


def _note(existing, msg):
    return f"{existing}; {msg}" if existing else msg


def derive(conn: sqlite3.Connection):
    # ---------- pit depth ----------
    for pit_id, surf, ii, io, depth, conf, notes in conn.execute(
        "SELECT pit_id, surface_rl, invert_rl_in, invert_rl_out, depth_m, confidence, notes FROM pits"
    ).fetchall():
        inverts = [v for v in (ii, io) if v is not None]
        new_depth, new_conf, new_notes = depth, conf, notes or ""
        if depth is None and surf is not None and inverts:
            new_depth = round(surf - min(inverts), 3)
            new_notes = _note(new_notes, "depth derived (surface − lowest invert)")
            if new_conf == "HIGH":
                new_conf = "LOW"
        # sanity
        if new_depth is not None:
            if new_depth < DEPTH_MIN:
                new_notes = _note(new_notes, f"FLAG depth {new_depth} m < {DEPTH_MIN} m min")
            elif new_depth > DEPTH_MAX:
                new_notes = _note(new_notes, f"FLAG depth {new_depth} m > {DEPTH_MAX} m max")
        conn.execute(
            "UPDATE pits SET depth_m=?, confidence=?, notes=? WHERE pit_id=?",
            (new_depth, new_conf, new_notes, pit_id),
        )

    pit_inverts = {pid: (ii, io) for pid, ii, io in conn.execute(
        "SELECT pit_id, invert_rl_in, invert_rl_out FROM pits")}

    # ---------- pipe grade / length / inverts ----------
    for (pid, from_id, to_id, dia, mat, length, grade, il_us, il_ds, conf, notes) in conn.execute(
        "SELECT id, from_id, to_id, diameter_mm, material, length_m, grade_pct,"
        " il_us, il_ds, confidence, notes FROM pipes"
    ).fetchall():
        new_conf, new_notes = conf, notes or ""
        new_grade, new_length, new_us, new_ds = grade, length, il_us, il_ds

        # pull invert ends from the pit table if missing
        if new_us is None and from_id in pit_inverts:
            new_us = pit_inverts[from_id][1] or pit_inverts[from_id][0]
        if new_ds is None and to_id in pit_inverts:
            new_ds = pit_inverts[to_id][0] or pit_inverts[to_id][1]

        known = {
            "grade": new_grade, "length": new_length,
            "us": new_us, "ds": new_ds,
        }
        # grade = (us - ds)/length * 100
        if new_grade is None and None not in (new_us, new_ds, new_length) and new_length:
            new_grade = round((new_us - new_ds) / new_length * 100, 3)
            new_notes = _note(new_notes, "grade derived from inverts + length")
            new_conf = "LOW"
        # length = (us - ds)/grade * 100
        elif new_length is None and None not in (new_us, new_ds, new_grade) and new_grade:
            new_length = round((new_us - new_ds) / new_grade * 100, 3)
            new_notes = _note(new_notes, "length derived from inverts + grade")
            new_conf = "LOW"
        # ds = us - grade/100*length
        elif new_ds is None and None not in (new_us, new_grade, new_length):
            new_ds = round(new_us - new_grade / 100 * new_length, 3)
            new_notes = _note(new_notes, "downstream invert derived")
            new_conf = "LOW"

        # sanity
        if new_grade is not None:
            if new_grade < GRADE_MIN:
                new_notes = _note(new_notes, f"FLAG grade {new_grade}% < {GRADE_MIN}% (self-cleansing)")
            elif new_grade > GRADE_MAX:
                new_notes = _note(new_notes, f"FLAG grade {new_grade}% > {GRADE_MAX}% (scour)")
        if dia is not None and dia not in STD_DIAMETERS:
            new_notes = _note(new_notes, f"FLAG non-standard diameter {int(dia)} mm")
        if None not in (new_us, new_ds) and new_ds > new_us + 1e-6:
            new_notes = _note(new_notes, "FLAG backfall (downstream invert higher than upstream)")

        conn.execute(
            "UPDATE pipes SET length_m=?, grade_pct=?, il_us=?, il_ds=?, confidence=?, notes=? WHERE id=?",
            (new_length, new_grade, new_us, new_ds, new_conf, new_notes, pid),
        )

    # ---------- orphan checks ----------
    pit_ids = {r[0] for r in conn.execute("SELECT pit_id FROM pits")}
    for pid, from_id, to_id, notes in conn.execute(
        "SELECT id, from_id, to_id, notes FROM pipes"
    ).fetchall():
        missing = [x for x in (from_id, to_id) if x and x not in pit_ids]
        if missing:
            conn.execute(
                "UPDATE pipes SET confidence='LOW', notes=? WHERE id=?",
                (_note(notes or "", f"FLAG orphan pipe end(s): {', '.join(missing)}"), pid),
            )

    conn.commit()

    flags = []
    for tbl in ("pits", "pipes"):
        for row in conn.execute(f"SELECT * FROM {tbl} WHERE notes LIKE '%FLAG%'"):
            flags.append((tbl, row))
    return {
        "high_pits": conn.execute("SELECT COUNT(*) FROM pits WHERE confidence='HIGH'").fetchone()[0],
        "low_pits": conn.execute("SELECT COUNT(*) FROM pits WHERE confidence='LOW'").fetchone()[0],
        "high_pipes": conn.execute("SELECT COUNT(*) FROM pipes WHERE confidence='HIGH'").fetchone()[0],
        "low_pipes": conn.execute("SELECT COUNT(*) FROM pipes WHERE confidence='LOW'").fetchone()[0],
        "flagged": len(flags),
    }
