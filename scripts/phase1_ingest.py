"""Phase 1 — evidence-preserving ingest (hardened per review #2).

Records, with CELL- and TOKEN-level provenance and NO reconciliation/derivation:
  - every text token (bbox + reversal_candidate hypothesis; rotation left unset)
  - vector geometry (all lines/rects, de-duplicated)
  - detected table regions, classified manhole_schedule / pipeline_schedule
  - schedule cells -> per-entity observations with value_raw, parse_status,
    cell_bbox and token_bbox

Unsupported input (all pages lack a usable text layer) is REFUSED with a clear
status unless --allow-raster is passed.

Usage:
    python phase1_ingest.py "<pdf>" --db out/set.db [--overlay out/o.png] [--allow-raster]
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone

import pdfplumber
import pypdfium2 as pdfium
from PIL import ImageDraw

import phase2_extract

HERE = os.path.dirname(os.path.abspath(__file__))
PHASE1_VERSION = "phase1-0.3.0"   # profile+scope in fingerprint; supported_scoped audit
PHASE2_VERSION = "phase2-0.3.0"   # US spanning header, directional inverts, EX id-merge
TOOL_VERSION = f"{PHASE1_VERSION}+{PHASE2_VERSION}"
# Table-detection settings are part of reproducibility; pin them explicitly.
# Locale-independent knobs only. The active locale (region, table settings, unit factors, id
# patterns) lives in the profile fingerprint (`_profile_fingerprint`), the single source of truth
# — no stale hardcoded `region='uk'` in the config payload during a US run.
CONFIG = {"raster_word_threshold": 5}


def _pkg_versions():
    import importlib.metadata as md
    out = {}
    for p in ("pdfplumber", "pypdfium2", "pillow"):
        try:
            out[p] = md.version(p)
        except Exception:
            out[p] = "unknown"
    return out


def _src_sha1(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def _git_commit():
    try:
        import subprocess
        return subprocess.check_output(
            ["git", "-C", HERE, "rev-parse", "HEAD"], stderr=subprocess.DEVNULL
        ).decode().strip()
    except Exception:
        return None


def _profile_fingerprint():
    """The ACTIVE locale profile's identity + unit/id/table conventions, so the config
    fingerprint distinguishes otherwise-identical UK vs US runs (different units, id rules,
    slope interpretation, table detection)."""
    p = phase2_extract.HP.ACTIVE
    return {
        "name": p.name,
        "length_factor": p.length_factor,
        "dia_factor": p.dia_factor,
        "slope_mode": p.slope_mode,
        "table_settings": p.table_settings or {},
        "node_id_re": p.node_id_re.pattern,
        "link_id_re": p.link_id_re.pattern,
        # A per-drawing self-tuning override is part of the extraction identity: two runs that
        # differ only by an override must NOT share a fingerprint (else the gate's acceptance
        # binding, keyed on the config hash, would carry across a re-tune). Absent => null.
        "override": p.overrides or None,
    }


def _config_hash(profile_meta=None, page_scope=None):
    """Extraction-config fingerprint (NOT a complete build fingerprint): thresholds,
    table settings, package + Python/SQLite versions, phase versions, the source
    hashes of the ingest + extractor + profile + schema, the git commit when
    available, AND the active profile + page scope. A changed synonym/rule/schema/profile/
    scope invalidates the hash."""
    payload = {
        "config": CONFIG,
        "profile": profile_meta,
        "page_scope": page_scope,
        "packages": _pkg_versions(),
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "phase1": PHASE1_VERSION,
        "phase2": PHASE2_VERSION,
        "src_sha1": {
            "phase1_ingest.py": _src_sha1("phase1_ingest.py"),
            "phase2_extract.py": _src_sha1("phase2_extract.py"),
            "header_profiles.py": _src_sha1("header_profiles.py"),
            "phase1_schema.sql": _src_sha1("phase1_schema.sql"),
        },
        "git_commit": _git_commit(),
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest(), payload

MH_HEADER_KEYS = {
    "node": ["node"], "cl_m": ["cl"], "depth_m": ["depth"],
    "chamber_dia_mm": ["dia"], "node_type": ["node type"], "mh_type": ["mh type"],
    "il_m": ["il"], "connections": ["connection"], "link": ["link"],
}
PIPE_HEADER_KEYS = {
    "link": ["link"], "length_m": ["length"], "slope_1x": ["slope"],
    "dia_mm": ["dia"], "link_type": ["link type"],
    "us_cl_m": ["us cl"], "us_il_m": ["us il"], "us_depth_m": ["us depth"],
    "ds_cl_m": ["ds cl"], "ds_il_m": ["ds il"], "ds_depth_m": ["ds depth"],
    "us_node": ["us node"], "ds_node": ["ds node"],
}

# Phase 0 contract: UK links are PN<num>.<num>. Kept strict; extend explicitly.
LINK_RE = re.compile(r"^PN\d+\.\d+$", re.I)
NODE_RE = re.compile(r"^(S\d{1,3})\b")
NUMERIC_FIELDS = {"cl_m", "depth_m", "chamber_dia_mm", "il_m", "dia_mm",
                  "length_m", "slope_1x", "us_cl_m", "us_il_m", "us_depth_m",
                  "ds_cl_m", "ds_il_m", "ds_depth_m"}


def sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def init_db(db_path, fresh=True):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)) or ".", exist_ok=True)
    with open(os.path.join(HERE, "phase1_schema.sql"), encoding="utf-8") as f:
        sql = f.read()
    conn = sqlite3.connect(db_path)
    conn.executescript(sql)
    if fresh:
        # Delete children before parents so no FK constraint fails. review_issues
        # references documents and MUST be cleared before documents (review #4 bug).
        for t in ("observations", "connection_observations", "review_issues",
                  "table_regions", "geometry_elements", "text_tokens", "pages",
                  "documents", "ingest_runs", "run_meta", "evidence_acceptances"):
            conn.execute(f"DELETE FROM {t}")
    return conn


def looks_reversed(tok):
    """HYPOTHESIS only: a level printed mirrored (e.g. '008.28' == '82.800' reversed).
    Not a confirmed orientation — must be verified against page geometry later."""
    if re.match(r"^\d{3}\.\d{2}$", tok):
        return bool(re.match(r"^\d{2}\.\d{3}$", tok[::-1]))
    return False


def classify_header(header_cells):
    joined = " ".join(_norm(c) for c in header_cells)
    if "slope" in joined and "us il" in joined:          # pipeline is the superset
        return "pipeline_schedule"
    if "node" in joined and "cl" in joined and ("mh type" in joined or "node type" in joined):
        return "manhole_schedule"
    return "unknown"


def map_columns(header_cells, header_keys):
    out = {}
    lowered = [_norm(c) for c in header_cells]
    for field, keys in header_keys.items():
        for idx, cell in enumerate(lowered):
            if idx in out.values():
                continue
            if any(cell == k or cell.startswith(k) for k in keys):
                out[field] = idx
                break
    return out


def parse_value(raw, field):
    """Return (value_text, value_num, parse_status). Never silently trusts a number."""
    if raw is None:
        return None, None, "failed"
    text = re.sub(r"\s+", " ", str(raw).strip())
    if field not in NUMERIC_FIELDS:
        return text, None, "non_numeric"
    nums = re.findall(r"-?\d{1,5}(?:\.\d{1,3})?", text.replace(",", "."))
    if not nums:
        return text, None, "failed"
    if len(nums) == 1 and re.fullmatch(r"-?\d{1,5}(?:\.\d{1,3})?", text):
        return text, float(nums[0]), "exact"          # cell is exactly one number
    if len(nums) == 1:
        return text, float(nums[0]), "normalized"      # one number + stray chars
    vals = [float(n) for n in nums]
    if max(vals) - min(vals) <= 1e-9:
        # the SAME value printed once per connection (e.g. "249.891 249.891" for a manhole
        # with two pipes at one invert) — repeated, not conflicting, so it is unambiguous.
        return text, vals[0], "exact"
    return text, None, "ambiguous"                     # DIFFERENT numbers -> do NOT pick


def words_in_bbox(words, bbox, pad=1.0):
    x0, top, x1, bottom = bbox
    inside = [w for w in words
              if w["x0"] >= x0 - pad and w["x1"] <= x1 + pad
              and w["top"] >= top - pad and w["bottom"] <= bottom + pad]
    return sorted(inside, key=lambda w: (round(w["top"], 1), w["x0"]))


def _tok_bbox(words):
    if not words:
        return None
    return [round(min(w["x0"] for w in words), 1), round(min(w["top"] for w in words), 1),
            round(max(w["x1"] for w in words), 1), round(max(w["bottom"] for w in words), 1)]


def _cell(row, j):
    """cell bbox tuple for column j of a pdfplumber Row, or None."""
    try:
        c = row.cells[j]
        return list(c) if c else None
    except (IndexError, TypeError):
        return None


def _parse_pages(spec):
    """'4,5,95,101' or '4-6,10' -> set of 0-indexed page numbers. None -> all pages.
    Validates: 1-indexed, page >= 1, ascending ranges, well-formed integers. An invalid scope
    raises ValueError rather than silently producing negative indices or an empty selection
    (out-of-document pages are checked against the real page count later, in ingest())."""
    if not spec:
        return None
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bits = part.split("-")
            if len(bits) != 2 or not bits[0].strip().isdigit() or not bits[1].strip().isdigit():
                raise ValueError(f"--pages: malformed range {part!r} (use 'A-B', A<=B, 1-indexed)")
            a, b = int(bits[0]), int(bits[1])
            if a < 1 or b < 1:
                raise ValueError(f"--pages: page numbers are 1-indexed and must be >= 1 ({part!r})")
            if a > b:
                raise ValueError(f"--pages: descending range {part!r} (need A<=B)")
            out.update(range(a - 1, b))  # inclusive, 1-indexed input
        else:
            if not part.isdigit():
                raise ValueError(f"--pages: non-integer page {part!r}")
            n = int(part)
            if n < 1:
                raise ValueError(f"--pages: page numbers are 1-indexed and must be >= 1 ({part!r})")
            out.add(n - 1)
    if not out:
        raise ValueError("--pages: empty selection")
    return out


def _load_override(spec):
    """Parse a --profile-override argument into a dict. `spec` is a JSON string, or '@path' to
    read JSON from a file, or None. Must decode to an object; anything else is a ValueError so a
    malformed override fails LOUDLY at ingest rather than silently ingesting with no tuning."""
    if not spec:
        return None
    if spec.startswith("@"):
        with open(spec[1:], encoding="utf-8") as f:
            spec = f.read()
    try:
        obj = json.loads(spec)
    except json.JSONDecodeError as e:
        raise ValueError(f"--profile-override: not valid JSON ({e})")
    if not isinstance(obj, dict):
        raise ValueError("--profile-override: JSON must be an object of override keys")
    return obj


def ingest(pdf_path, db_path, allow_raster=False, profile="uk", pages=None, overrides=None):
    # select the locale profile (header synonyms + id patterns + unit conversion). Explicit,
    # default UK; US converts feet/inches/percent to the canonical metric internals. An optional
    # per-drawing `overrides` dict is applied on top (self-tuning front door) — it can only widen
    # ingest/display, so it can never fabricate a value, only cause a blank.
    phase2_extract.HP.set_profile(profile, overrides=overrides)
    conn = init_db(db_path)   # one-database-per-run: a fresh ingest replaces prior evidence
    cur = conn.cursor()
    scoped = pages is not None
    page_scope = {"mode": "scoped" if scoped else "full",
                  "requested_pages_1indexed": sorted(p + 1 for p in pages) if scoped else None}
    cfg_hash, cfg_payload = _config_hash(profile_meta=_profile_fingerprint(),
                                         page_scope=page_scope)
    cur.execute(
        "INSERT INTO ingest_runs(started_at,parser,config_hash,tool_version) VALUES(?,?,?,?)",
        (datetime.now(timezone.utc).isoformat(), json.dumps(cfg_payload["packages"]),
         cfg_hash, TOOL_VERSION),
    )
    run_id = cur.lastrowid
    conn.execute("INSERT OR REPLACE INTO run_meta(key,value) VALUES('config',?)",
                 (json.dumps(cfg_payload),))
    mtime = datetime.fromtimestamp(os.path.getmtime(pdf_path), timezone.utc).isoformat()
    cur.execute(
        "INSERT INTO documents(run_id,path,sha1,mtime,status) VALUES(?,?,?,?,?)",
        (run_id, os.path.abspath(pdf_path), sha1_file(pdf_path), mtime, "pending"),
    )
    doc_id = cur.lastrowid

    stats = {"tokens": 0, "geometry": 0, "tables": 0, "observations": 0,
             "reversal_candidates": 0, "pages": 0, "raster_pages": 0,
             "ambiguous_values": 0}

    with pdfplumber.open(pdf_path) as pdf:
        n_total = len(pdf.pages)
        cur.execute("UPDATE documents SET n_pages=? WHERE id=?", (n_total, doc_id))
        if scoped:
            bad = sorted(p + 1 for p in pages if p < 0 or p >= n_total)
            if bad:
                conn.close()
                raise ValueError(f"--pages: page(s) {bad} out of range for a {n_total}-page PDF")
        for pi, page in enumerate(pdf.pages):
            if pages is not None and pi not in pages:
                continue  # page-scoped ingest: skip pages outside the requested range
            words = page.extract_words() or []
            is_raster = 1 if len(words) < CONFIG["raster_word_threshold"] else 0
            page_status = "unsupported_raster" if is_raster else "supported"
            cur.execute(
                "INSERT INTO pages(document_id,page_index,width_pt,height_pt,rotation,"
                "cropbox,n_words,is_raster,status,roles) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (doc_id, pi, float(page.width), float(page.height),
                 float(page.rotation or 0), json.dumps([round(v, 1) for v in page.cropbox]),
                 len(words), is_raster, page_status, "[]"),
            )
            page_id = cur.lastrowid
            stats["pages"] += 1
            stats["raster_pages"] += is_raster
            if is_raster:
                continue  # nothing reliable to extract from a text-less page

            # tokens
            tok_rows = []
            for w in words:
                rev = looks_reversed(w["text"])
                stats["reversal_candidates"] += int(rev)
                tok_rows.append((page_id, w["text"], w["x0"], w["top"], w["x1"],
                                 w["bottom"], None, "native", int(rev)))
            cur.executemany(
                "INSERT INTO text_tokens(page_id,text,x0,y0,x1,y1,rotation,method,"
                "reversal_candidate) VALUES(?,?,?,?,?,?,?,?,?)", tok_rows)
            stats["tokens"] += len(tok_rows)

            # geometry: keep ALL, de-duplicated to 1-decimal coords
            seen = set()
            geo = []
            for ln in (page.lines or []):
                key = ("line", round(ln["x0"], 1), round(ln["top"], 1),
                       round(ln["x1"], 1), round(ln["bottom"], 1))
                if key not in seen:
                    seen.add(key); geo.append((page_id,) + key)
            for rc in (page.rects or []):
                key = ("rect", round(rc["x0"], 1), round(rc["top"], 1),
                       round(rc["x1"], 1), round(rc["bottom"], 1))
                if key not in seen:
                    seen.add(key); geo.append((page_id,) + key)
            cur.executemany(
                "INSERT INTO geometry_elements(page_id,kind,x0,y0,x1,y1) VALUES(?,?,?,?,?,?)", geo)
            stats["geometry"] += len(geo)

            # tables + observations
            roles = set()
            # Table geometry is drawing-specific: try each of the profile's strategy CANDIDATES
            # and keep the FIRST that yields a classifiable schedule on this page (classification
            # is read-only; nothing is written for a rejected strategy). UK has a single candidate
            # (library default), so UK ingest is unchanged.
            found = []
            for ts in phase2_extract.HP.ACTIVE.table_strategies:
                try:
                    cand = page.find_tables(table_settings=ts) if ts else page.find_tables()
                    cand = cand or []
                except Exception:
                    cand = []
                if any(phase2_extract.classify_table(tb) != "unknown" for tb in cand):
                    found = cand
                    break
            for tb in found:
                res = phase2_extract.extract_table(cur, page_id, words, tb)
                if not res:
                    continue
                roles.add("schedule_table")
                stats["tables"] += 1
                stats["observations"] += res["observations"]
                stats["ambiguous_values"] += res["ambiguous"]

            if len(words) > 50 and "schedule_table" not in roles:
                roles.add("plan_candidate")   # NOT trusted; real classification is Phase 2 plan-view work
            cur.execute("UPDATE pages SET roles=? WHERE id=?", (json.dumps(sorted(roles)), page_id))

    # document-level supported/unsupported decision
    supported_pages = conn.execute(
        "SELECT COUNT(*) FROM pages WHERE document_id=? AND is_raster=0", (doc_id,)).fetchone()[0]
    doc_status = "supported" if supported_pages else "unsupported_raster"
    if stats["raster_pages"] and supported_pages:
        doc_status = "partial"
    # A page-scoped ingest examined only SOME pages of the document. It must NOT masquerade as a
    # complete ingest: it gets a distinct status + a mandatory blocker so a scoped run cannot be
    # silently trusted (or exported) as the whole schedule without explicit acceptance. Scope and
    # raster-completeness are ORTHOGONAL, so a scoped+partial doc keeps BOTH dimensions in its
    # status (partial_scoped) rather than one overwriting the other.
    if scoped:
        if doc_status == "partial":
            doc_status = "partial_scoped"
        elif doc_status == "supported":
            doc_status = "supported_scoped"
        # unsupported_raster (no readable page at all) stays as-is — dominant.
    stats["pages_total"] = n_total
    stats["pages_processed"] = stats["pages"]
    stats["page_scope"] = page_scope
    cur.execute("UPDATE documents SET status=? WHERE id=?", (doc_status, doc_id))
    # Partial documents MUST raise a mandatory review issue: downstream stages may
    # not silently export a schedule from a document with unread (raster) pages.
    if stats["raster_pages"] and supported_pages:
        cur.execute(
            "INSERT INTO review_issues(document_id,severity,code,detail) VALUES(?,?,?,?)",
            (doc_id, "blocker", "partial_document",
             f"{stats['raster_pages']} of {stats['pages']} page(s) had no text layer and "
             "were not extracted; schedule is incomplete until those pages are handled."),
        )
    if scoped:
        req = ", ".join(str(p) for p in page_scope["requested_pages_1indexed"])
        cur.execute(
            "INSERT INTO review_issues(document_id,severity,code,detail) VALUES(?,?,?,?)",
            (doc_id, "blocker", "scoped_ingest",
             f"Page-scoped ingest: only {stats['pages']} of {n_total} page(s) were examined "
             f"(requested pages: {req}). The remaining {n_total - stats['pages']} page(s) were "
             "NOT looked at; any schedule continuation there is missing. Confirm the selected "
             "pages are the complete schedule before reconciliation/export."),
        )
    cur.execute("INSERT OR REPLACE INTO run_meta(key,value) VALUES('stats',?)", (json.dumps(stats),))
    cur.execute("INSERT OR REPLACE INTO run_meta(key,value) VALUES('doc_status',?)", (doc_status,))
    conn.commit()
    conn.close()

    if doc_status == "unsupported_raster" and not allow_raster:
        raise SystemExit(
            "UNSUPPORTED INPUT: no page has a usable text layer (scanned/raster PDF). "
            "v1 supports vector PDFs only. Re-run with --allow-raster to record evidence anyway.")
    return stats


def _emit_manhole(cur, page_id, tr_id, header, rows, words, tbbox):
    cols = map_columns(header, MH_HEADER_KEYS)
    n = amb = 0
    tb_json = json.dumps(tbbox)
    for row in rows:
        cells = [row.cells[j] if j < len(row.cells) else None for j in range(len(header))]
        node_txt = None
        if "node" in cols and cols["node"] < len(row.cells) and row.cells[cols["node"]]:
            cw = words_in_bbox(words, row.cells[cols["node"]])
            node_txt = " ".join(w["text"] for w in cw)
        if not node_txt:
            continue
        m = NODE_RE.match(node_txt.strip())
        if not m:
            continue
        node = m.group(1)
        for field in ("cl_m", "depth_m", "chamber_dia_mm", "il_m", "node_type", "mh_type"):
            if field not in cols:
                continue
            cbox = _cell(row, cols[field])
            if not cbox:
                continue
            cw = words_in_bbox(words, cbox)
            raw = "\n".join(w["text"] for w in cw)
            if raw.strip() == "":
                continue
            vt, vn, ps = parse_value(raw, field)
            amb += int(ps == "ambiguous")
            unit = "m" if field.endswith("_m") else ("mm" if field.endswith("_mm") else None)
            cur.execute(
                "INSERT OR IGNORE INTO observations(page_id,table_region_id,entity_kind,entity_ref,"
                "field,value_raw,value_text,value_num,unit,parse_status,source_view,extraction,"
                "table_bbox,cell_bbox,token_bbox) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (page_id, tr_id, "pit", node, field, raw, vt, vn, unit, ps,
                 "manhole_schedule", "table_cell", tb_json, json.dumps(cbox),
                 json.dumps(_tok_bbox(cw))),
            )
            n += 1
    return n, amb


def _emit_pipeline(cur, page_id, tr_id, header, rows, words, tbbox):
    """Pipeline columns stack multiple links vertically inside one cell. For each
    column, read the tokens inside the cell top-to-bottom and align by position to
    the link list; each value keeps its own token_bbox."""
    cols = map_columns(header, PIPE_HEADER_KEYS)
    if "link" not in cols:
        return 0, 0
    tb_json = json.dumps(tbbox)
    n = amb = 0
    for row in rows:
        link_cbox = _cell(row, cols["link"])
        if not link_cbox:
            continue
        link_words = words_in_bbox(words, link_cbox)
        links = [w for w in link_words if LINK_RE.match(w["text"])]
        if not links:
            continue
        # build per-column ordered token lists
        col_tokens = {}
        for field, j in cols.items():
            cbox = _cell(row, j)
            col_tokens[field] = (cbox, words_in_bbox(words, cbox) if cbox else [])
        for i, lw in enumerate(links):
            link_id = lw["text"]
            for field, (cbox, toks) in col_tokens.items():
                if field == "link" or i >= len(toks):
                    continue
                tw = toks[i]
                raw = tw["text"]
                vt, vn, ps = parse_value(raw, field)
                amb += int(ps == "ambiguous")
                unit = "m" if field.endswith("_m") else ("mm" if field.endswith("_mm") else None)
                cur.execute(
                    "INSERT OR IGNORE INTO observations(page_id,table_region_id,entity_kind,entity_ref,"
                    "field,value_raw,value_text,value_num,unit,parse_status,source_view,extraction,"
                    "table_bbox,cell_bbox,token_bbox) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (page_id, tr_id, "pipe", link_id, field, raw, vt, vn, unit, ps,
                     "pipeline_schedule", "table_cell_positional", tb_json,
                     json.dumps([round(v, 1) for v in cbox]) if cbox else None,
                     json.dumps(_tok_bbox([tw]))),
                )
                n += 1
    return n, amb


def render_overlay(pdf_path, db_path, out_png, scale=1.4):
    conn = sqlite3.connect(db_path)
    doc = pdfium.PdfDocument(pdf_path)
    img = doc[0].render(scale=scale).to_pil().convert("RGB")
    draw = ImageDraw.Draw(img, "RGBA")
    page_id = conn.execute("SELECT id FROM pages ORDER BY id LIMIT 1").fetchone()[0]
    for x0, y0, x1, y1, rev in conn.execute(
        "SELECT x0,y0,x1,y1,reversal_candidate FROM text_tokens WHERE page_id=?", (page_id,)):
        col = (255, 0, 0, 180) if rev else (120, 120, 120, 70)
        draw.rectangle([x0*scale, y0*scale, x1*scale, y1*scale], outline=col)
    # cell-level evidence boxes (orange) — the new precise provenance
    for cell_bbox, in conn.execute(
        "SELECT cell_bbox FROM observations WHERE page_id=? AND cell_bbox IS NOT NULL", (page_id,)):
        x0, y0, x1, y1 = json.loads(cell_bbox)
        draw.rectangle([x0*scale, y0*scale, x1*scale, y1*scale], outline=(255, 140, 0, 220))
    for kind, bbox in conn.execute(
        "SELECT kind,bbox FROM table_regions WHERE page_id=?", (page_id,)):
        x0, y0, x1, y1 = json.loads(bbox)
        c = (0, 90, 220, 255) if kind == "manhole_schedule" else (0, 160, 80, 255)
        draw.rectangle([x0*scale, y0*scale, x1*scale, y1*scale], outline=c, width=3)
        draw.text((x0*scale+4, y0*scale+4), kind, fill=c)
    os.makedirs(os.path.dirname(os.path.abspath(out_png)) or ".", exist_ok=True)
    img.save(out_png)
    conn.close()
    return out_png


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--db", required=True)
    ap.add_argument("--overlay", default=None)
    ap.add_argument("--allow-raster", action="store_true")
    ap.add_argument("--profile", default="uk", help="locale profile: uk (default) | us")
    ap.add_argument("--pages", default=None,
                    help="1-indexed page filter, e.g. '4,5,95,101' or '4-6,10' (default: all pages)")
    ap.add_argument("--profile-override", default=None, dest="profile_override",
                    help="per-drawing self-tuning override: a JSON string, or @path to a JSON "
                         "file. May only widen ingest/display (id grammar, synonyms, network "
                         "keywords, table strategies, combined-cell split, display labels). "
                         "Unit factors and the safety gate are unreachable by design.")
    args = ap.parse_args()
    try:
        page_set = _parse_pages(args.pages)
        overrides = _load_override(args.profile_override)
        stats = ingest(args.pdf, args.db, allow_raster=args.allow_raster, profile=args.profile,
                       pages=page_set, overrides=overrides)
    except ValueError as e:
        raise SystemExit(str(e))
    print("INGEST STATS:", json.dumps(stats, indent=2))
    if args.overlay:
        print("OVERLAY:", render_overlay(args.pdf, args.db, args.overlay))
