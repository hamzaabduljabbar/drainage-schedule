"""Phase 1-2: PDF -> SQLite. Splits pages, classifies each, stores the text layer.

Deterministic, vector-text first. Pages with no extractable text are flagged
is_raster=1 (need vision fallback or manual entry).
"""
import json
import os
import sqlite3

import patterns

try:
    import pdfplumber
except ImportError:  # pragma: no cover
    pdfplumber = None


def init_db(db_path: str) -> sqlite3.Connection:
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "schema.sql"), encoding="utf-8") as f:
        schema = f.read()
    conn = sqlite3.connect(db_path)
    conn.executescript(schema)
    return conn


def classify_page(page_text: str) -> str:
    """Return the best page-type guess from keyword hits."""
    t = (page_text or "").lower()
    best, best_hits = "unknown", 0
    for ptype, kws in patterns.PAGE_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in t)
        if hits > best_hits:
            best, best_hits = ptype, hits
    return best


def find_sheet_no(page_text: str):
    """Grab a drawing/sheet number from the title block region if present."""
    import re
    m = re.search(r"\b([A-Z]{1,3}[-\s]?\d{2,4}(?:\.\d{1,3})?)\b", page_text or "")
    return m.group(1).replace(" ", "") if m else None


def ingest(pdf_path: str, db_path: str, region: str = "au") -> dict:
    if pdfplumber is None:
        raise RuntimeError("pdfplumber not installed — pip install -r requirements.txt")
    patterns.set_region(region)

    conn = init_db(db_path)
    cur = conn.cursor()
    # fresh run: clear prior page/token/raw data for this db
    for tbl in ("tokens", "pits_raw", "pipes_raw", "pits", "pipes", "pages"):
        cur.execute(f"DELETE FROM {tbl}")

    counts = {"pages": 0, "raster": 0, "by_type": {}}
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            words = page.extract_words(use_text_flow=False) or []
            page_text = " ".join(w["text"] for w in words)
            is_raster = 1 if len(words) < 5 else 0
            ptype = "unknown" if is_raster else classify_page(page_text)
            sheet_no = find_sheet_no(page_text)

            cur.execute(
                "INSERT INTO pages(id, sheet_no, type, is_raster, width_pt, height_pt) "
                "VALUES(?,?,?,?,?,?)",
                (i, sheet_no, ptype, is_raster, float(page.width), float(page.height)),
            )
            cur.executemany(
                "INSERT INTO tokens(page_id, text, x0, y0, x1, y1) VALUES(?,?,?,?,?,?)",
                [(i, w["text"], w["x0"], w["top"], w["x1"], w["bottom"]) for w in words],
            )

            counts["pages"] += 1
            counts["raster"] += is_raster
            counts["by_type"][ptype] = counts["by_type"].get(ptype, 0) + 1

    cur.execute("INSERT OR REPLACE INTO run_meta(key,value) VALUES('region',?)", (region,))
    cur.execute("INSERT OR REPLACE INTO run_meta(key,value) VALUES('source_pdf',?)",
                (os.path.abspath(pdf_path),))
    cur.execute("INSERT OR REPLACE INTO run_meta(key,value) VALUES('page_types',?)",
                (json.dumps(counts["by_type"]),))
    conn.commit()
    conn.close()
    return counts
