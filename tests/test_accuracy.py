"""Ground-truth accuracy harness (hardened per reviews #4 and #5).

Scores extracted output against manually-transcribed ground truth (pending
independent verification). Reports, with explicit denominators:
  - numeric fields: match / mismatch / missing (recall) + precision-on-emitted
    (N/A when zero values were emitted — undefined precision is NOT reported as 100%)
  - categorical fields (nodes, material): string match / mismatch / missing
  - a GLOBAL duplicate scan over ALL extracted entity/field groups (not only GT
    columns) — conflicting duplicates fail
  - UNEXPECTED extracted entities not in GT, and UNVERIFIED extra fields emitted on
    a GT entity but outside the GT schema (counted, not validated)

Scope note: this scores the GT-covered entity/field pairs plus the global duplicate
and unexpected-output tallies — it does NOT independently validate every emitted
value (fields outside GT are counted as unverified, never as confirmed).

Fails on: any numeric/categorical MISMATCH, or any CONFLICTING duplicate.
Missing values do NOT fail (withhold-when-unsure safety behaviour).

Precise claim supported: *among covered fields with at least one emitted value,
every emitted value matched ground truth; fields with no emitted values are N/A
precision and count toward missing/recall.* NOT a population false-green rate.

Run: python tests/test_accuracy.py
"""
import csv
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GT = os.path.join(HERE, "ground-truth")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402

FAMILIES = {
    "copeland": "copeland-longsections-mh-schedule",
    "consultant2": "consultant2-foul-surface-schedules",
    "consultant3": "consultant3-ribblevalley-mh-schedule",
}
NUM_TOL = {"cl_m": 0.001, "il_m": 0.001, "depth_m": 0.001, "chamber_dia_mm": 0.5,
           "length_m": 0.01, "dia_mm": 0.5, "slope_1x": 0.05,
           "us_il_m": 0.001, "ds_il_m": 0.001}
CATEGORICAL = {"us_node", "ds_node", "material", "node_type"}

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def load_gt(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def extracted_lists(db, entity_kind):
    """{ref: {field: [(value_num, value_text, parse_status), ...]}} — keeps ALL
    observations so duplicates/conflicts are visible, never silently overwritten."""
    c = sqlite3.connect(db)
    rows = c.execute(
        "SELECT entity_ref,field,value_num,value_text,parse_status FROM observations "
        "WHERE entity_kind=?", (entity_kind,)).fetchall()
    c.close()
    out = {}
    for ref, field, vnum, vtext, ps in rows:
        out.setdefault(ref.upper(), {}).setdefault(field, []).append((vnum, vtext, ps))
    return out


def _numeric_ok(field, got_num, exp):
    return got_num is not None and abs(got_num - float(exp)) <= NUM_TOL.get(field, 0.001)


def _conflicting(observations, field):
    """True if the same entity/field has >1 DISTINCT emitted value."""
    if field in CATEGORICAL:
        vals = {o[1] for o in observations if o[1] not in (None, "")}
    else:
        vals = {round(o[0], 3) for o in observations if o[0] is not None}
    return len(vals) > 1


def score(family, kind_csv, entity_kind, db):
    gt = load_gt(os.path.join(GT, f"{kind_csv}_{family}.csv"))
    if not gt:
        return None
    idcol = "node" if entity_kind == "pit" else "link"
    ext = extracted_lists(db, entity_kind)
    fields = [k for k in gt[0].keys() if k != idcol]

    st = {f: {"gt": 0, "match": 0, "mismatch": 0, "missing": 0, "extracted": 0}
          for f in fields}
    mism, dups = [], []
    gt_refs = set()
    for row in gt:
        ref = row[idcol].upper()
        gt_refs.add(ref)
        for f in fields:
            exp = (row[f] or "").strip()
            obs = ext.get(ref, {}).get(f, [])
            if _conflicting(obs, f):
                dups.append(f"{ref}.{f}: conflicting {[o[1] for o in obs]}")
            emitted = [o for o in obs if (o[1] not in (None, ""))
                       and (f in CATEGORICAL or o[0] is not None)]
            if exp == "":
                continue
            st[f]["gt"] += 1
            if emitted:
                st[f]["extracted"] += 1
            if not emitted:
                st[f]["missing"] += 1
                continue
            got = emitted[0]
            ok = (got[1].upper() == exp.upper()) if f in CATEGORICAL else _numeric_ok(f, got[0], exp)
            if ok:
                st[f]["match"] += 1
            else:
                st[f]["mismatch"] += 1
                mism.append(f"{ref}.{f}: expected {exp!r}, got {got[1]!r} ({got[2]})")
    extras = sorted(set(ext.keys()) - gt_refs)
    # unexpected / unverified fields: emitted on a GT entity but not a GT column
    gt_cols = set(fields)
    unexpected_fields = 0
    for ref in gt_refs:
        for f in ext.get(ref, {}):
            if f not in gt_cols and f != idcol:
                unexpected_fields += 1
    # GLOBAL duplicate scan over ALL extracted fields (not only GT columns)
    global_conflicts = []
    for ref, fmap in ext.items():
        for f, obs in fmap.items():
            if _conflicting(obs, f):
                global_conflicts.append(f"{ref}.{f}: {[o[1] for o in obs]}")
    return {"gt_entities": len(gt), "found": len(gt_refs & set(ext.keys())),
            "fields": st, "mismatches": mism, "dups": dups, "extras": extras,
            "unexpected_fields": unexpected_fields, "global_conflicts": global_conflicts}


def report(family, db):
    print(f"\n=== {family} ===")
    for kind_csv, ek in (("pits", "pit"), ("pipes", "pipe")):
        r = score(family, kind_csv, ek, db)
        if not r:
            continue
        print(f"  {kind_csv}: {r['found']}/{r['gt_entities']} GT entities found"
              f"  | extra entities (uncovered): {len(r['extras'])}"
              f"  | unverified extra fields: {r['unexpected_fields']}")
        for f, s in r["fields"].items():
            if s["gt"] == 0:
                continue
            recall = s["match"] / s["gt"] * 100
            # precision is UNDEFINED when nothing was emitted -> N/A, not 100%
            prec = f"{s['match'] / s['extracted'] * 100:5.1f}%" if s["extracted"] else "  N/A"
            print(f"    {f:16s} gt={s['gt']:2d} match={s['match']:2d} "
                  f"mismatch={s['mismatch']} missing={s['missing']}  "
                  f"recall={recall:5.1f}%  precision-on-emitted={prec}")
        for m in r["mismatches"]:
            print(f"    MISMATCH  {m}")
        for d in r["global_conflicts"]:
            print(f"    CONFLICT  {d}")
        check(f"{family}/{kind_csv}: no numeric/categorical mismatch", not r["mismatches"])
        check(f"{family}/{kind_csv}: no conflicting duplicates (global scan)",
              not r["global_conflicts"])


if __name__ == "__main__":
    for fam, name in FAMILIES.items():
        db = os.path.join(ROOT, "out", f"_acc_{fam}.db")
        for suf in ("", "-wal", "-shm"):
            try: os.remove(db + suf)
            except OSError: pass
        P.ingest(os.path.join(ROOT, "test-drawings", name + ".pdf"), db)
        report(fam, db)
        os.remove(db)
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} check(s) failed)")
    sys.exit(1 if _fail else 0)
