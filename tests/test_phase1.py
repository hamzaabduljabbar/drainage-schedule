"""Phase 1 hardening tests (review #2 checkpoints).

Run: python tests/test_phase1.py
Covers: deterministic re-runs, numeric parse-status behaviour on malformed/blank/
multi-token/ambiguous cells, strict link pattern, raster refusal path.
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402

PDF = os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf")

_passed = _failed = 0


def check(name, cond):
    global _passed, _failed
    if cond:
        _passed += 1; print(f"  PASS  {name}")
    else:
        _failed += 1; print(f"  FAIL  {name}")


def dump_observations(db):
    c = sqlite3.connect(db)
    rows = c.execute(
        "SELECT entity_kind,entity_ref,field,value_raw,value_num,parse_status,cell_bbox "
        "FROM observations ORDER BY entity_kind,entity_ref,field,cell_bbox").fetchall()
    c.close()
    return rows


def test_parse_value():
    print("parse_value():")
    check("exact single number", P.parse_value("84.460", "cl_m") == ("84.460", 84.46, "exact"))
    check("blank -> failed", P.parse_value("", "cl_m")[2] == "failed")
    check("None -> failed", P.parse_value(None, "cl_m")[2] == "failed")
    check("multi-value -> ambiguous, no num",
          P.parse_value("81.495\n81.495\n81.420", "il_m") == ("81.495 81.495 81.420", None, "ambiguous"))
    check("repeated-IDENTICAL tokens -> one exact value (invert printed per connection)",
          P.parse_value("249.891 249.891", "il_m")[1:] == (249.891, "exact"))
    check("repeated tokens that DIFFER stay ambiguous",
          P.parse_value("249.137 247.741", "il_m")[1:] == (None, "ambiguous"))
    check("number + stray text -> normalized",
          P.parse_value("225 approx", "dia_mm")[2] == "normalized"
          and P.parse_value("225 approx", "dia_mm")[1] == 225.0)
    check("text field -> non_numeric", P.parse_value("Manhole", "node_type") == ("Manhole", None, "non_numeric"))
    check("multi-token text preserved", P.parse_value("Silt Trap", "node_type")[0] == "Silt Trap")


def test_link_pattern():
    print("link pattern (Phase 0 contract PN<n>.<n>):")
    check("PN1.000 matches", bool(P.LINK_RE.match("PN1.000")))
    check("PN2.006 matches", bool(P.LINK_RE.match("PN2.006")))
    check("bare 'P' rejected", not P.LINK_RE.match("P"))
    check("'Plot' rejected", not P.LINK_RE.match("Plot"))
    check("'PIPE' rejected", not P.LINK_RE.match("PIPE"))


def test_determinism():
    print("determinism (two ingests -> identical observations):")
    db1 = os.path.join(ROOT, "out", "_det1.db")
    db2 = os.path.join(ROOT, "out", "_det2.db")
    for db in (db1, db2):
        for suf in ("", "-wal", "-shm"):
            try: os.remove(db + suf)
            except OSError: pass
    P.ingest(PDF, db1)
    P.ingest(PDF, db2)
    check("observation rows identical", dump_observations(db1) == dump_observations(db2))
    r = dump_observations(db1)
    check("every observation has a cell_bbox", all(row[6] for row in r))
    check(">=12 pits + 11 pipes present",
          len({x[1] for x in r if x[0] == "pit"}) >= 12
          and len({x[1] for x in r if x[0] == "pipe"}) >= 11)


def test_supported_status():
    print("document status:")
    db = os.path.join(ROOT, "out", "_status.db")
    P.ingest(PDF, db)
    c = sqlite3.connect(db)
    check("vector PDF -> supported", c.execute("SELECT status FROM documents").fetchone()[0] == "supported")
    c.close()


def test_raster_refusal():
    print("raster refusal (safety boundary):")
    from PIL import Image
    pdf = os.path.join(ROOT, "out", "_raster_fixture.pdf")
    db = os.path.join(ROOT, "out", "_raster_fixture.db")
    Image.new("RGB", (1000, 700), "white").save(pdf)  # image-only, no text layer
    # default: must refuse with SystemExit
    refused = False
    try:
        P.ingest(pdf, db)
    except SystemExit as e:
        refused = "UNSUPPORTED INPUT" in str(e)
    check("textless PDF refused by default", refused)
    # --allow-raster: proceeds, records unsupported_raster status
    P.ingest(pdf, db, allow_raster=True)
    c = sqlite3.connect(db)
    check("status recorded unsupported_raster",
          c.execute("SELECT status FROM documents").fetchone()[0] == "unsupported_raster")
    check("raster page flagged is_raster",
          c.execute("SELECT is_raster FROM pages").fetchone()[0] == 1)
    c.close()
    for suf in ("", "-wal", "-shm"):
        for p in (pdf, db):
            try: os.remove(p + suf)
            except OSError: pass


def _build_mixed_pdf(path):
    """A 2-page doc: page 0 vector (copeland), page 1 image-only (raster)."""
    import pypdfium2 as pdfium
    from PIL import Image
    rp = path + ".raster.pdf"
    Image.new("RGB", (800, 600), "white").save(rp)
    dst = pdfium.PdfDocument.new()
    s1 = pdfium.PdfDocument(PDF)
    s2 = pdfium.PdfDocument(rp)
    dst.import_pages(s1)
    dst.import_pages(s2)
    dst.save(path)
    for d in (dst, s1, s2):
        d.close()
    os.remove(rp)


def test_partial_document():
    print("partial document (mixed vector/raster) policy:")
    pdf = os.path.join(ROOT, "out", "_mixed.pdf")
    db = os.path.join(ROOT, "out", "_mixed.db")
    for p in (pdf, db, db + "-wal", db + "-shm"):
        try: os.remove(p)
        except OSError: pass
    _build_mixed_pdf(pdf)
    P.ingest(pdf, db)  # partial has a supported page -> proceeds, not refused
    c = sqlite3.connect(db)
    check("status = partial", c.execute("SELECT status FROM documents").fetchone()[0] == "partial")
    check("exactly one blocker issue",
          c.execute("SELECT COUNT(*) FROM review_issues WHERE severity='blocker' "
                    "AND code='partial_document'").fetchone()[0] == 1)
    c.close()
    # REGRESSION (review #4 bug): a fresh ingest into the SAME db must succeed
    # despite the existing review_issues row, and must clear the stale blocker.
    ok = True
    try:
        P.ingest(PDF, db)
    except Exception as e:
        ok = False; print("    reuse failed:", e)
    check("fresh re-ingest after a blocker succeeds", ok)
    c = sqlite3.connect(db)
    check("stale blocker cleared on fresh ingest",
          c.execute("SELECT COUNT(*) FROM review_issues").fetchone()[0] == 0)
    c.close()
    for p in (pdf, db, db + "-wal", db + "-shm"):
        try: os.remove(p)
        except OSError: pass


def test_no_false_blocker():
    print("review issues (no false blocker on a clean supported doc):")
    db = os.path.join(ROOT, "out", "_clean.db")
    P.ingest(PDF, db)
    c = sqlite3.connect(db)
    n = c.execute("SELECT COUNT(*) FROM review_issues WHERE severity='blocker'").fetchone()[0]
    c.close()
    check("clean vector doc raises no blocker", n == 0)
    for suf in ("", "-wal", "-shm"):
        try: os.remove(db + suf)
        except OSError: pass


if __name__ == "__main__":
    test_parse_value()
    test_link_pattern()
    test_determinism()
    test_supported_status()
    test_raster_refusal()
    test_partial_document()
    test_no_false_blocker()
    print(f"\n{_passed} passed, {_failed} failed")
    sys.exit(1 if _failed else 0)
