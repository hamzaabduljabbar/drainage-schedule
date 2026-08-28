"""Phase 2 — generalized, config-driven schedule extractor.

Supersedes the Copeland-specific classify/emit in Phase 1. Handles:
  - flat and NESTED (multi-row) headers        -> header_profiles.collapse_header
  - consultant-specific synonyms               -> header_profiles.map_columns
  - one-row-per-entity AND stacked-cell layouts (N ids per cell) uniformly
  - row-pair continuations (coordinate rows)   -> skipped when id doesn't match
  - combined CL|depth cells                     -> split heuristic
  - foul vs surface network tagging             -> from the table title

Every emitted observation keeps cell_bbox + token_bbox + parse_status, exactly as
the hardened Phase 1 evidence contract requires.
"""
import json
import re

import header_profiles as HP

SUBHEADER_HINTS = ("coordinates", "inverts", "code", "depth to soffit", "diams",
                   "manhole", "cover", "invert", "soffit")
NUM_RE = re.compile(r"-?\d{1,5}(?:\.\d{1,3})?")
# compass directions used as per-connection invert sub-labels on US structure schedules
# (STORM SEWER INVERTS -> NORTH | WEST | SOUTH | EAST). UK schedules carry none, so every
# direction-driven code path below is inert on UK drawings.
DIRECTIONS = ("north", "south", "east", "west")


def _header_vocab_hit(cell_norm):
    """True if a header cell names a known column (any ACTIVE synonym) or a compass direction.
    Used to tell stacked sub-header rows apart from data / section-divider rows."""
    if not cell_norm:
        return False
    if cell_norm in DIRECTIONS:
        return True
    for syn in (HP.ACTIVE.pit_synonyms, HP.ACTIVE.pipe_synonyms):
        for frags in syn.values():
            for frag in frags:
                # word-boundary match so a short fragment ('dia') can't fire inside an
                # unrelated word ('inDIAn') and drag a section-divider row into the header.
                if re.search(r"\b" + re.escape(frag) + r"\b", cell_norm):
                    return True
    return False


def _directional_invert_cols(collapsed):
    """Columns whose (collapsed) header names a compass direction -> {col_idx: ROLE}.
    Whole-word match so 'north' is found inside 'storm sewer inverts north'."""
    out = {}
    for i, h in enumerate(collapsed):
        hn = HP.norm(h)
        for d in DIRECTIONS:
            if re.search(r"\b" + d + r"\b", hn):
                out[i] = d.upper()
                break
    return out


def parse_value(raw, field):
    """(value_text, value_num, parse_status) — never silently trusts a number."""
    if raw is None:
        return None, None, "failed"
    text = re.sub(r"\s+", " ", str(raw).strip())
    if field not in HP.NUMERIC_FIELDS:
        return text, None, "non_numeric"
    nums = NUM_RE.findall(text.replace(",", "."))
    if not nums:
        return text, None, "failed"
    if len(nums) == 1 and re.fullmatch(r"-?\d{1,5}(?:\.\d{1,3})?", text):
        return text, float(nums[0]), "exact"
    if len(nums) == 1:
        return text, float(nums[0]), "normalized"
    vals = [float(n) for n in nums]
    if max(vals) - min(vals) <= 1e-9:
        # same value printed once per connection (e.g. "249.891 249.891") — unambiguous.
        return text, vals[0], "exact"
    return text, None, "ambiguous"


def words_in_bbox(words, bbox, pad=1.0):
    x0, top, x1, bottom = bbox
    inside = [w for w in words
              if w["x0"] >= x0 - pad and w["x1"] <= x1 + pad
              and w["top"] >= top - pad and w["bottom"] <= bottom + pad]
    return sorted(inside, key=lambda w: (round(w["top"], 1), w["x0"]))


def _tok_bbox(ws):
    if not ws:
        return None
    return [round(min(w["x0"] for w in ws), 1), round(min(w["top"] for w in ws), 1),
            round(max(w["x1"] for w in ws), 1), round(max(w["bottom"] for w in ws), 1)]


def _reconstruct_cell(ws):
    """Rebuild a cell's text robustly for the combined/connection cell parsers. Some drawings
    tokenise a cell character-by-character (e.g. McHenry's START cell -> 'S','T','-A','.','0','1'
    then 'IE','=','8','6.','3','5'); a naive space-join scatters a space between every glyph and a
    number like 86.35 fractures into '8 6. 3 5'. So we group tokens by text LINE (y-centre),
    concatenate each line in x-order with NO separator (repairing the split), and join lines with a
    single space. The combined/connection patterns anchor on the literal 'IE', so a genuinely
    spaced 'ST-A.01 IE=86.35' also parses (the id group backtracks off 'IE')."""
    lines = {}
    for w in ws:
        lines.setdefault(round(_yc(w), 0), []).append(w)
    parts = []
    for key in sorted(lines):
        lws = sorted(lines[key], key=lambda w: w["x0"])
        parts.append("".join(w["text"] for w in lws))
    return " ".join(parts)


def _cell(row, j):
    try:
        c = row.cells[j]
        return list(c) if c else None
    except (IndexError, TypeError):
        return None


def _row_cells_text(table_row):
    return [(c or "") for c in table_row]


def _is_subheader(cells):
    """A row that continues the header: label-ish, no level-like numbers."""
    nonempty = [c for c in cells if (c or "").strip()]
    if len(nonempty) < 2:
        return False
    if any(re.search(r"\d+\.\d{2,3}", c or "") for c in cells):
        return False
    joined = HP.norm(" ".join(nonempty))
    return any(h in joined for h in SUBHEADER_HINTS)


def _is_continuation_header(cells):
    """A stacked sub-header row that continues the header (e.g. a UK 'Depth To Soffit / Inverts /
    Cover' band, or a US 'NORTH|WEST|SOUTH|EAST' band, or a lone 'RIM EL.'). Rejected: any row
    carrying a level-like decimal (that's data), and a lone cell that is NOT header vocabulary
    (a street/section divider like 'INDIAN TRAIL ROAD') which ends the header block."""
    nonempty = [c for c in cells if (c or "").strip()]
    if not nonempty:
        return False
    if any(re.search(r"\d+\.\d{2,3}", c or "") for c in cells):
        return False  # a printed level => data row, not a header
    joined = HP.norm(" ".join(nonempty))
    has_hint = any(h in joined for h in SUBHEADER_HINTS)
    has_dir = any(HP.norm(c or "") in DIRECTIONS for c in cells)
    has_vocab = any(_header_vocab_hit(HP.norm(c or "")) for c in cells)
    if len(nonempty) == 1:
        # a lone label continues the header only if it names a column (RIM EL.), not a
        # street/section divider (INDIAN TRAIL ROAD)
        return has_hint or has_dir or has_vocab
    return has_hint or has_dir or has_vocab


def _find_header_block(table):
    """Return (header_rows_as_text, title, data_start_index)."""
    title = ""
    start = 0
    for i, row in enumerate(table):
        nonempty = [c for c in row if (c or "").strip()]
        if len(nonempty) == 1 and not title:
            title = (nonempty[0] or "").replace("\n", " ")
            start = i + 1
            continue
        if len(nonempty) >= 3:
            start = i
            break
    if start >= len(table):
        return None
    header_rows = [_row_cells_text(table[start])]
    # consume any number of stacked continuation sub-header rows (nested / spanning headers).
    # Legacy single-subheader behaviour is preserved: a row that _is_subheader also passes
    # _is_continuation_header, and the loop simply stops at the first data / divider row.
    j = start + 1
    while j < len(table) and _is_continuation_header(_row_cells_text(table[j])):
        header_rows.append(_row_cells_text(table[j]))
        j += 1
    return header_rows, title, j


def classify_table(tb):
    """READ-ONLY: the kind ('manhole_schedule' | 'pipeline_schedule' | 'unknown') a detected table
    WOULD classify as, without writing anything. Used to pick the best find_tables strategy per
    page before committing an extraction."""
    try:
        table = tb.extract()
    except Exception:
        return "unknown"
    if not table or len(table) < 2:
        return "unknown"
    hb = _find_header_block(table)
    if hb is None:
        return "unknown"
    header_rows, title, _ = hb
    return HP.classify(HP.collapse_header(header_rows), title)


def extract_table(cur, page_id, words, tb):
    """Extract one detected table into observations. Returns dict or None if unknown."""
    table = tb.extract()
    if not table or len(table) < 2:
        return None
    hb = _find_header_block(table)
    if hb is None:
        return None
    header_rows, title, data_start = hb
    collapsed = HP.collapse_header(header_rows)
    kind = HP.classify(collapsed, title)
    if kind == "unknown":
        return None

    cols = HP.map_columns(collapsed, kind)
    id_f = HP.id_field(kind)
    if id_f not in cols:
        return None
    id_re = HP.id_regex(kind)
    network = HP.network_from_title(title)
    tbbox = [round(v, 1) for v in tb.bbox]
    tb_json = json.dumps(tbbox)
    # Combined "cover level / depth" column: only when depth is NOT its own column
    # AND the cover-level column's own (collapsed) header also names depth/soffit.
    # This is profile-evidenced, not a blind two-number split.
    cl_header = HP.norm(collapsed[cols["cl_m"]]) if "cl_m" in cols else ""
    combined_cl_depth = (kind == "manhole_schedule" and "depth_m" not in cols
                         and ("depth" in cl_header or "soffit" in cl_header))
    # Combined structure+invert cell (e.g. a US pipe schedule whose START/END column reads
    # "ST-A.01 IE=86.35'"). The ACTIVE profile's `combined_cell` rule (set by a per-drawing
    # override, §9) names, per source field, a regex with named groups whose captures fan out to
    # two canonical fields — a structure ref and its endpoint invert — so the two-witness pipe-end
    # cross-check can run. A cell the pattern can't match is WITHHELD (blank), never guessed; and a
    # mis-parsed value can only disagree with the manhole witness -> conflict -> blank, never green.
    combined = HP.ACTIVE.combined_cell if kind == "pipeline_schedule" else None
    combined_re = re.compile(combined["pattern"]) if combined else None
    combined_fields = (combined or {}).get("fields", {})

    cur.execute(
        "INSERT INTO table_regions(page_id,kind,n_rows,n_cols,header,bbox) VALUES(?,?,?,?,?,?)",
        (page_id, kind + (f":{network}" if network else ""),
         len(table) - data_start, len(collapsed), json.dumps(collapsed), tb_json),
    )
    tr_id = cur.lastrowid

    # Per-direction invert layout (US structure schedules): NORTH|WEST|SOUTH|EAST columns each
    # hold one connection invert. Route them to connection evidence and DROP the pit-scalar il_m
    # so we never print a single directional invert as though it were "the" structure invert.
    dir_cols = _directional_invert_cols(collapsed) if kind == "manhole_schedule" else {}
    directional = len(dir_cols) >= 2

    if kind == "manhole_schedule":
        _emit_connections(cur, page_id, tr_id, collapsed, cols,
                          tb.rows[data_start:], words, id_re, network,
                          dir_cols=dir_cols if directional else None)
    if directional:
        cols = {k: v for k, v in cols.items() if k != "il_m"}

    n = amb = rejected = 0
    data_rows = tb.rows[data_start:]
    for row in data_rows:
        idc = _cell(row, cols[id_f])
        if not idc:
            continue
        id_toks = _merge_id_tokens(idc, words, id_re)
        if not id_toks:
            continue  # continuation row (e.g. coordinate line) — skip

        col_tokens = {}
        for field, j in cols.items():
            cbox = _cell(row, j)
            col_tokens[field] = (cbox, words_in_bbox(words, cbox) if cbox else [])

        single = len(id_toks) == 1
        id_ys = [(_yc(w)) for w in id_toks]
        band = _alignment_band(id_ys)

        for i, idw in enumerate(id_toks):
            ent_ref = HP.norm(idw["text"]).upper().replace(" ", "")
            yc = id_ys[i]
            for field, (cbox, toks) in col_tokens.items():
                if field in (id_f, "coordinates", "connections"):
                    continue
                if single:
                    sel, align = toks, "whole_cell"     # one entity: take the cell
                else:
                    sel, align = _nearest_by_y(toks, yc, band)  # y-aware, not index
                    if align == "ambiguous":
                        rejected += 1
                        continue                         # refuse a shaky association
                if not sel:
                    continue
                raw = "\n".join(w["text"] for w in sel)
                if raw.strip() == "":
                    continue

                # combined cover-level/depth cell -> split by the ACTUAL tokens,
                # marked structured_heuristic (semantic split, not a printed value).
                if combined_cl_depth and field == "cl_m":
                    ordered = sorted(sel, key=_yc)
                    nums = [(w, NUM_RE.findall(w["text"].replace(",", "."))) for w in ordered]
                    numbered = [(w, m[0]) for w, m in nums if m]
                    if len(numbered) == 2:
                        (w_cl, v_cl), (w_dp, v_dp) = numbered
                        _emit(cur, page_id, tr_id, ent_ref, "cl_m", v_cl, "m",
                              "structured_heuristic", kind, network, tb_json, cbox, [w_cl])
                        _emit(cur, page_id, tr_id, ent_ref, "depth_m", v_dp, "m",
                              "structured_heuristic", kind, network, tb_json, cbox, [w_dp])
                        n += 2
                        continue

                # combined structure+invert cell -> split into a node ref + an endpoint invert
                # via the profile's combined_cell rule. Emitted as two independent observations so
                # they feed the two-witness path; unmatched cell -> withheld (no fabrication).
                if combined and field in combined_fields:
                    m = combined_re.search(_reconstruct_cell(sel))
                    if not m:
                        continue
                    mp = combined_fields[field]
                    gd = m.groupdict()
                    node_field, inv_field = mp.get("node"), mp.get("invert")
                    node_txt = (gd.get("node") or "").strip()
                    if node_field and node_txt:
                        _emit(cur, page_id, tr_id, ent_ref, node_field,
                              node_txt.upper().replace(" ", ""), None, "non_numeric",
                              kind, network, tb_json, cbox, sel)
                        n += 1
                    inv_txt = (gd.get("invert") or "").strip()
                    if inv_field and inv_txt:
                        try:
                            inv_num = float(inv_txt)
                        except ValueError:
                            inv_num = None
                        if inv_num is not None:
                            # the invert itself is a clean printed number (only its PACKING was
                            # heuristic) -> 'exact', so it gates the pipe-end cross-check that then
                            # guards it against the manhole witness.
                            _emit(cur, page_id, tr_id, ent_ref, inv_field, inv_txt, "m", "exact",
                                  kind, network, tb_json, cbox, sel, value_num=inv_num)
                            n += 1
                    continue

                vt, vn, ps = parse_value(raw, field)
                amb += int(ps == "ambiguous")
                unit = "m" if field.endswith("_m") else ("mm" if field.endswith("_mm") else None)
                _emit(cur, page_id, tr_id, ent_ref, field, vt, unit, ps, kind, network,
                      tb_json, cbox, sel, value_num=vn, value_raw=raw)
                n += 1

    return {"kind": kind, "network": network, "observations": n, "ambiguous": amb,
            "rejected_alignments": rejected, "n_cols": len(collapsed),
            "header": collapsed, "tbbox": tbbox, "n_data_rows": len(data_rows)}


def _yc(w):
    return (w["top"] + w["bottom"]) / 2


def _alignment_band(id_ys):
    """Half the median gap between stacked ids — the max y-distance for a match."""
    if len(id_ys) < 2:
        return 6.0
    ys = sorted(id_ys)
    gaps = [b - a for a, b in zip(ys, ys[1:]) if b - a > 0.5]
    if not gaps:
        return 6.0
    gaps.sort()
    med = gaps[len(gaps) // 2]
    return max(3.0, med * 0.5)


def _merge_id_tokens(idc, words, id_re):
    """Id tokens in an id cell, one synthetic token per structure. Tokens on the SAME text line
    that JOINTLY match the id regex (e.g. 'EX' + '6' -> 'EX 6', an existing-structure id split
    across two words) merge into one token spanning both; otherwise each token that matches on
    its own is kept. Join-first-then-fallback keeps single-token cells (all UK ids) identical."""
    toks = words_in_bbox(words, idc)
    lines = {}
    for w in toks:
        lines.setdefault(round(_yc(w), 0), []).append(w)
    out = []
    for key in sorted(lines):
        lws = sorted(lines[key], key=lambda w: w["x0"])
        joined = " ".join(w["text"] for w in lws)
        if len(lws) > 1 and id_re.match(joined):
            out.append({"text": joined,
                        "x0": min(w["x0"] for w in lws), "x1": max(w["x1"] for w in lws),
                        "top": min(w["top"] for w in lws), "bottom": max(w["bottom"] for w in lws)})
        else:
            out.extend(w for w in lws if id_re.match(w["text"]))
    return out


def _nearest_by_y(toks, yc, band):
    """Return ([token], status). Match the token nearest in y within band; reject
    if the two nearest are both within band and nearly tied (ambiguous)."""
    if not toks:
        return [], "missing"
    ranked = sorted(toks, key=lambda w: abs(_yc(w) - yc))
    best = ranked[0]
    if abs(_yc(best) - yc) > band:
        return [], "missing"
    if len(ranked) > 1 and abs(_yc(ranked[1]) - yc) <= band \
            and abs(abs(_yc(ranked[1]) - yc) - abs(_yc(best) - yc)) < 1.0:
        return [], "ambiguous"
    return [best], "matched"


ROLE_RE = re.compile(r"\b(IN|OUT|SL)\s*=\s*(-?\d{1,4}\.\d{1,3})", re.I)


def _emit_directional_inverts(cur, page_id, tr_id, id_col, dir_cols, rows, words, id_re, sv):
    """(c) directional mode — one invert per compass column (US structure schedule). Each
    column's ROLE is its heading (NORTH/WEST/SOUTH/EAST); the invert is the lone numeric token
    in the cell (a leading 'EX'/'NE' annotation token is ignored). A cell with 0 or >1 numbers
    is WITHHELD, never guessed."""
    for row in rows:
        idc = _cell(row, id_col)
        if not idc:
            continue
        idw = _merge_id_tokens(idc, words, id_re)
        if len(idw) != 1:
            continue  # 0 ids = continuation row; >1 = stacked-id row we can't safely split
                      # per-direction here -> WITHHOLD rather than mis-attach to idw[0]
        pit = HP.norm(idw[0]["text"]).upper().replace(" ", "")
        for slot, (col, role) in enumerate(sorted(dir_cols.items())):
            cell = _cell(row, col)
            if not cell:
                continue
            toks = [w for w in words_in_bbox(words, cell)
                    if re.match(r"^-?\d{1,4}\.\d{1,3}$", w["text"])]
            if len(toks) != 1:
                continue  # 0 numbers = no connection here; >1 = ambiguous -> withhold
            iw = toks[0]
            _emit_conn_row(cur, page_id, tr_id, pit, slot, None, role,
                           iw["text"], float(iw["text"]), None, "exact", sv,
                           _cellbox(cell), _tok_bbox([iw]))


def _emit_connection_cell(cur, page_id, tr_id, cols, rule, rows, words, id_re, sv):
    """(d) connection-cell mode (config-driven, per-drawing override). A single manhole column
    packs every connecting pipe as its own line, each 'LINK IE(ROLE)=INVERT' (e.g. the McHenry
    'PIPE CONNECTIONS' column: 'P-A.01 IE(IN)=86.35'|EX-2 IE(IN)=81.52''). The rule's regex has
    named groups link/role/invert; each text LINE in the cell is parsed independently so one bad
    line withholds only itself. Emits one connection per matched line — the manhole-side witness
    the pipe-schedule START/END invert (combined_cell) is cross-checked against."""
    col = cols[rule["column"]]
    pat = re.compile(rule["pattern"])
    id_col = cols["node"]
    for row in rows:
        idc = _cell(row, id_col)
        if not idc:
            continue
        idw = _merge_id_tokens(idc, words, id_re)
        if not idw:
            continue
        pit = HP.norm(idw[0]["text"]).upper().replace(" ", "")
        ccell = _cell(row, col)
        if not ccell:
            continue
        cwords = words_in_bbox(words, ccell)
        lines = {}
        for w in cwords:
            lines.setdefault(round(_yc(w), 0), []).append(w)
        slot = 0
        for key in sorted(lines):
            lws = sorted(lines[key], key=lambda w: w["x0"])
            # no-separator concat within a line repairs char-level tokenisation; the pattern
            # anchors on 'IE(' so a genuinely spaced segment parses too (link group backtracks).
            seg = "".join(w["text"] for w in lws)
            m = pat.search(seg)
            if not m:
                continue
            gd = m.groupdict()
            link = (gd.get("link") or "").upper().replace(" ", "") or None
            role = (gd.get("role") or "unknown").upper()
            inv = gd.get("invert")
            try:
                invf = float(inv) if inv else None
            except ValueError:
                invf = None
            if invf is None:
                continue  # a connection line with no readable invert is withheld, never guessed
            _emit_conn_row(cur, page_id, tr_id, pit, slot, link, role, inv, invf, None,
                           "exact", sv, _cellbox(ccell), _tok_bbox(lws))
            slot += 1


def _emit_connections(cur, page_id, tr_id, collapsed, cols, rows, words, id_re, network,
                      dir_cols=None):
    """Emit per-connection evidence (P4.0). Three real layouts:
      (a) label mode — invert cell reads 'IN=.. OUT=.. SL=..' (consultant 2 surface);
      (b) link mode — stacked Link / IL / Dia columns, one row per connecting pipe
          (Copeland: PN1.000 / Plot / PN1.001 with their inverts);
      (c) directional mode — NORTH/WEST/SOUTH/EAST invert columns (US structure schedule).
    Inverts are kept as connection evidence, never as a pit scalar."""
    sv0 = "manhole_schedule" + (f":{network}" if network else "")
    rule = HP.ACTIVE.connection_cell
    if rule and rule.get("column") in cols:
        _emit_connection_cell(cur, page_id, tr_id, cols, rule, rows, words, id_re, sv0)
        return
    if dir_cols:
        _emit_directional_inverts(cur, page_id, tr_id, cols["node"], dir_cols,
                                  rows, words, id_re, sv0)
        return
    conn = HP.connection_columns(collapsed, cols)
    inv_col = conn.get("invert")
    if inv_col is None:
        return
    id_col = cols["node"]
    link_col, dia_col = conn.get("link"), conn.get("dia")
    sv = sv0

    for row in rows:
        idc = _cell(row, id_col)
        if not idc:
            continue
        idw = _merge_id_tokens(idc, words, id_re)
        if not idw:
            continue
        pit = HP.norm(idw[0]["text"]).upper().replace(" ", "")
        inv_cell = _cell(row, inv_col)
        if not inv_cell:
            continue
        inv_words = words_in_bbox(words, inv_cell)
        joined = " ".join(w["text"] for w in inv_words)

        labels = ROLE_RE.findall(joined)
        if labels:  # (a) label mode
            for slot, (role, val) in enumerate(labels):
                _emit_conn_row(cur, page_id, tr_id, pit, slot, None, role.upper(),
                               val, float(val), None, "exact", sv,
                               _cellbox(inv_cell), _tok_bbox(inv_words))
        else:       # (b) link mode — align by VERTICAL POSITION (not list index), so a
                    # missing/wrapped token in one column can't shift the association.
            inv_toks = [w for w in inv_words if re.match(r"^-?\d{1,4}\.\d{1,3}$", w["text"])]
            link_toks = words_in_bbox(words, _cell(row, link_col)) if link_col is not None else []
            dia_toks = [w for w in words_in_bbox(words, _cell(row, dia_col))
                        if re.match(r"^\d{2,4}$", w["text"])] if dia_col is not None else []
            band = _stack_band([_yc(w) for w in inv_toks])
            for slot, iw in enumerate(inv_toks):
                yc = _yc(iw)
                lw = _nearest_y(link_toks, yc, band)
                dw = _nearest_y(dia_toks, yc, band)
                _emit_conn_row(cur, page_id, tr_id, pit, slot,
                               lw["text"] if lw else None, "unknown",
                               iw["text"], float(iw["text"]),
                               float(dw["text"]) if dw else None, "exact", sv,
                               _cellbox(inv_cell), _tok_bbox([iw]))


def _cellbox(cell):
    return json.dumps([round(v, 1) for v in cell]) if cell else None


def _stack_band(ys):
    """Half the median vertical gap between stacked tokens (min match distance)."""
    ys = sorted(ys)
    gaps = [b - a for a, b in zip(ys, ys[1:]) if b - a > 0.5]
    if not gaps:
        return 6.0
    gaps.sort()
    return max(3.0, gaps[len(gaps) // 2] * 0.5)


def _nearest_y(toks, yc, band):
    """Nearest token by y-centre within band; None if the two nearest are tied."""
    if not toks:
        return None
    ranked = sorted(toks, key=lambda w: abs(_yc(w) - yc))
    if abs(_yc(ranked[0]) - yc) > band:
        return None
    if len(ranked) > 1 and abs(_yc(ranked[1]) - yc) <= band \
            and abs(abs(_yc(ranked[1]) - yc) - abs(_yc(ranked[0]) - yc)) < 1.0:
        return None  # ambiguous
    return ranked[0]


def _emit_conn_row(cur, page_id, tr_id, pit, slot, link, role, inv_raw, inv_num,
                   dia, ps, sv, cell_bbox, token_bbox):
    # a connection invert is a level; its diameter a diameter — canonicalise both per profile.
    inv_num = HP.canonical_value("il_m", inv_num)
    dia = HP.canonical_value("dia_mm", dia)
    cur.execute(
        "INSERT INTO connection_observations(page_id,table_region_id,parent_pit_ref,"
        "slot_index,link_ref,role,invert_raw,invert_num,dia_num,parse_status,"
        "source_view,cell_bbox,token_bbox) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (page_id, tr_id, pit, slot, link, role, inv_raw, inv_num, dia, ps, sv,
         cell_bbox, json.dumps(token_bbox) if token_bbox else None),
    )


def _emit(cur, page_id, tr_id, ent_ref, field, value_text, unit, parse_status, kind,
          network, tb_json, cbox, sel_words, value_num=None, value_raw=None):
    entity_kind = "pit" if kind == "manhole_schedule" else "pipe"
    if value_num is None and parse_status in ("exact", "structured_heuristic"):
        try:
            value_num = float(value_text)
        except (TypeError, ValueError):
            value_num = None
    # canonicalise to the internal unit (metres / mm / slope_1x) per the ACTIVE locale profile.
    # UK factors are identity, so UK values are byte-identical; US converts ft/in/percent.
    value_num = HP.canonical_value(field, value_num)
    cur.execute(
        "INSERT OR IGNORE INTO observations(page_id,table_region_id,entity_kind,entity_ref,"
        "field,value_raw,value_text,value_num,unit,parse_status,source_view,extraction,"
        "table_bbox,cell_bbox,token_bbox) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (page_id, tr_id, entity_kind, ent_ref, field,
         value_raw if value_raw is not None else value_text, value_text, value_num,
         unit, parse_status, kind + (f":{network}" if network else ""),
         "table_cell_generic", tb_json,
         json.dumps([round(v, 1) for v in cbox]) if cbox else None,
         json.dumps(_tok_bbox(sel_words))),
    )
