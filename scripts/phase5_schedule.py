"""Phase 5 — drainage schedule output (the deliverable).

Reads the read-only evidence DB and the P4.1/P4.2 reconciliation DB and writes a
colour-coded Excel drainage schedule. It is deliberately HONEST about confidence:

  * pipe-end INVERTS come from P4.2 cross-view reconciliation and carry a real
    confidence stamp derived from `current_field_resolutions.status`:
        cross_view_agreeing  -> HIGH    (green)   both schedules independently agree
        observed_single      -> MEDIUM  (amber)   one witness only
        observed_conflicting -> CONFLICT(red)     witnesses disagree; VALUE WITHHELD
  * every other pipe attribute (diameter, length, gradient, node ids) is PRINTED but
    not yet cross-reconciled, so it is shown as "printed (unverified)" — never dressed
    up as confirmed. This is the whole point of the tool: no false green.

Reads only current_* views, so superseded history can never leak into the output.

Usage:
    python phase5_schedule.py <evidence.db> --recon <recon.db> --out schedule.xlsx
"""
import argparse
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import phase4_reconcile as R  # noqa: E402
import evidence_gate  # noqa: E402
import header_profiles as HP  # noqa: E402

SCHEDULE_VERSION = "phase5-0.3.0"   # locale-aware display (US-4): convert canonical -> profile units


# ---- locale display: canonical internals (metres / mm / slope_1x) -> the profile's print units.
# UK factors are identity, so UK output is unchanged; US converts back to feet/inches/percent and
# uses US labels (Rim/Invert elevation, Structure, sanitary/storm). Conversion happens ONCE, at the
# loader/print boundary; the reconciliation core stays metric.
_LEVEL_FIELDS = {"cl_m", "il_m", "depth_m", "length_m", "fall_m", "invert_level_m",
                 "invert_level_m_derived", "invert_level_m_topology",
                 "invert_level_m_topology_derived"}
_DIA_FIELDS = {"dia_mm", "chamber_dia_mm"}


class _Display:
    def __init__(self, profile):
        self.p = profile
        d = profile.display or {}
        self.len_unit = d.get("length_unit", "m")
        self.dia_unit = d.get("dia_unit", "mm")
        self.cover_label = d.get("cover", "Cover level")
        self.invert_label = d.get("invert", "Invert")
        self.structure_label = d.get("structure", "Manhole")
        self.networks = d.get("networks", {})
        self.slope_percent = (profile.slope_mode == "percent")

    def level(self, v):
        if v is None:
            return None
        return v if self.p.length_factor == 1.0 else round(v / self.p.length_factor, 2)

    length = level

    def dia(self, v):
        if v is None:
            return None
        return v if self.p.dia_factor == 1.0 else round(v / self.p.dia_factor, 1)

    def gradient_from_slope1x(self, s):
        if s is None:
            return None
        return round(100.0 / s, 3) if self.slope_percent else s  # UK 1:X unchanged

    def gradient_from_grade(self, g):
        if g is None:
            return None
        return round(g * 100.0, 3) if self.slope_percent else round(1.0 / g, 1)

    @property
    def grad_header(self):
        return "Gradient (%)" if self.slope_percent else "Gradient 1:X"

    def net(self, net):
        return self.networks.get(net, net)


DISP = _Display(HP.UK)   # default; rebuilt from the evidence DB's profile in build_schedule


def _disp_scalar(field, v):
    """Convert a canonical scalar value to display units by field class."""
    if v is None:
        return None
    if field in _LEVEL_FIELDS:
        return DISP.level(v)
    if field in _DIA_FIELDS:
        return DISP.dia(v)
    if field == "slope_1x":
        return DISP.gradient_from_slope1x(v)
    return v


def _active_profile_name(ev):
    """The locale profile recorded at ingest — fail-closed on malformed/unknown modern metadata
    (delegates to the shared reader so reconcile and P5 agree)."""
    return evidence_gate.read_profile_name(ev)

# confidence -> (label, fill)
CONF = {
    "cross_view_agreeing": ("HIGH", "C6EFCE"),     # green
    "observed_single":     ("MEDIUM", "FFEB9C"),   # amber
    "observed_single_review": ("REVIEW", "FFF2CC"), # light amber — printed but inferred read
    "derived_ok":          ("DERIVED", "BDD7EE"),  # blue — calculated, never green
    "observed_conflicting": ("CONFLICT", "FFC7CE"),  # red
    "missing":             ("—", "FFFFFF"),
}
HDR_FILL = PatternFill("solid", fgColor="1F4E78")
HDR_FONT = Font(bold=True, color="FFFFFF")
SUB_FILL = PatternFill("solid", fgColor="D9E1F2")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _pipe_text(ev):
    """(network, link) -> {us_node, ds_node, material} — TEXT/context only (never numeric
    measurements; those come reconciled from P4.2a)."""
    out = {}
    for ref, field, vt, sv in ev.execute(
            "SELECT entity_ref,field,value_text,source_view FROM observations "
            "WHERE entity_kind='pipe' AND field IN ('us_node','ds_node','material')"):
        out.setdefault((R._network_of(sv), ref), {}).setdefault(field, vt)
    return out


def _scalar_res(rc, kind, fields):
    """(network, ref, field) -> (value, status) from CURRENT P4.2a scalar resolutions, so
    the workbook shows the RECONCILED value (or withholds a conflict), never a raw first row."""
    out = {}
    join = ("JOIN canonical_pipes e ON e.id=fr.canonical_id" if kind == "pipe"
            else "JOIN canonical_pits e ON e.id=fr.canonical_id")
    refcol = "e.link_id" if kind == "pipe" else "e.printed_id"
    qs = ",".join("?" * len(fields))
    for net, ref, field, val, status in rc.execute(
            f"SELECT e.network, {refcol}, fr.field, fr.resolved_value_num, fr.status "
            f"FROM current_field_resolutions fr {join} "
            f"WHERE fr.canonical_kind=? AND fr.field IN ({qs})", (kind, *fields)):
        out[(net, ref, field)] = (_disp_scalar(field, val), status)
    return out


def _resolved_inverts(rc):
    """(net, link, role) -> (value, status) from the CURRENT reconciliation only."""
    q = ("SELECT p.network, p.link_id, fr.qualifier_ref, fr.resolved_value_num, fr.status "
         "FROM current_field_resolutions fr "
         "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
         "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
         "WHERE fr.field='invert_level_m'")
    return {(net, lk, role): (DISP.level(val), st) for net, lk, role, val, st in rc.execute(q)}


def _canonical_nodes(rc):
    """(net, link, role) -> (node_id, identity_status). The RECOVERED canonical identity
    (P4.1), not the raw printed node — so recovered nodes (e.g. S05/S06) are not lost."""
    q = ("SELECT p.network, p.link_id, e.endpoint_role, pit.printed_id, e.identity_status "
         "FROM canonical_pipe_ends e JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
         "LEFT JOIN canonical_pits pit ON pit.id=e.canonical_pit_id")
    return {(net, lk, role): (nid, st) for net, lk, role, nid, st in rc.execute(q)}


def _derived_inverts(rc):
    """(net, link, role) -> value from CURRENT P4.3 derived inverts (fills P4.2 gaps)."""
    try:
        rows = rc.execute(
            "SELECT p.network, p.link_id, fr.qualifier_ref, fr.resolved_value_num "
            "FROM current_field_resolutions fr "
            "JOIN canonical_pipe_ends e ON e.id=fr.canonical_id "
            "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
            "WHERE fr.field='invert_level_m_derived'").fetchall()
    except sqlite3.OperationalError:
        return {}
    return {(net, lk, role): DISP.level(val) for net, lk, role, val in rows}


def _derived(rc, field):
    """(net, link) -> value from a CURRENT pipe-scalar derived field (grade_ratio/fall_m)."""
    try:
        rows = rc.execute(
            "SELECT p.network, p.link_id, fr.resolved_value_num FROM current_field_resolutions fr "
            "JOIN canonical_pipes p ON p.id=fr.canonical_id "
            "WHERE fr.field=? AND fr.canonical_kind='pipe'", (field,)).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {(net, lk): v for net, lk, v in rows}


def _pipe_issues(rc):
    """(net, link) -> [codes] from CURRENT reconciliation issues attached to pipes."""
    out = {}
    try:
        rows = rc.execute(
            "SELECT p.network, p.link_id, i.code FROM current_reconciliation_issues i "
            "JOIN canonical_pipes p ON p.id=i.canonical_id "
            "WHERE i.canonical_kind='pipe'").fetchall()
    except sqlite3.OperationalError:
        return {}
    for net, lk, code in rows:
        out.setdefault((net, lk), []).append(code)
    return out


def _connections(ev):
    """Structured connection rows: (network, parent_pit, link, role, invert, dia) — one per
    connection, network-scoped so repeated ids across foul/surface stay distinct."""
    return [
        (R._network_of(sv), pit, link, role, DISP.level(inv), DISP.dia(dia))
        for pit, link, role, inv, dia, sv in ev.execute(
            "SELECT parent_pit_ref, link_ref, role, invert_num, dia_num, source_view "
            "FROM connection_observations ORDER BY source_view, parent_pit_ref, slot_index")]


def _recovered_connections(rc):
    """The INFERRED topology layer (P4.1b/P4.2b), always review. Built from the ASSERTIONS of
    current UNIQUE hypotheses (so synthetic/deferred endpoints appear too), left-joined to the
    topology invert through its EXACT `resolves` dependency edge — never a bare end-id match.
    Returns (network, pipe, role, recovered_node, invert|None, note). Empty unless topology ran."""
    rows = []
    for net, link, role, node, kind, inv, dinv, oc in rc.execute(
            "SELECT p.network, p.link_id, e.endpoint_role, a.display_ref, a.node_kind, "
            "fr.resolved_value_num, frd.resolved_value_num, h.overlap_class "
            "FROM recovered_endpoint_assertions a "
            "JOIN topology_hypotheses h ON h.id=a.hypothesis_id "
            "  AND h.is_current=1 AND h.status='consistent_unique' "
            "JOIN canonical_pipe_ends e ON e.id=a.canonical_pipe_end_id "
            "JOIN canonical_pipes p ON p.id=e.canonical_pipe_id "
            # edges aren't versioned, so a prior P4.2b run leaves a stale resolves-edge to a
            # now-superseded fr; require the edge's target to be a CURRENT topology fr so each
            # assertion contributes exactly one row (current invert, or blank if none current).
            "LEFT JOIN artifact_dependencies d ON d.input_kind='endpoint_assertion' "
            "  AND d.input_id=a.id AND d.relation='resolves' AND d.output_kind='field_resolution' "
            "  AND d.output_id IN (SELECT id FROM current_field_resolutions "
            "                      WHERE field='invert_level_m_topology') "
            "LEFT JOIN current_field_resolutions fr ON fr.id=d.output_id "
            "  AND fr.field='invert_level_m_topology' "
            # synthetic-node inverts derived by P4.3 (walking the chain) live on the SAME end
            "LEFT JOIN current_field_resolutions frd ON frd.canonical_id=e.id "
            "  AND frd.field='invert_level_m_topology_derived' AND frd.qualifier_ref=e.endpoint_role "
            "WHERE a.is_current=1 "
            "ORDER BY p.network, p.link_id, e.endpoint_role"):
        if kind == "synthetic":
            note = "derived (chain)" if dinv is not None else "DEFERRED — synthetic node"
        else:
            note = oc or ""
        rows.append((net, link, role, node,
                     DISP.level(inv if inv is not None else dinv), note))
    return rows


def _pit_rows(rc, ev):
    """One row per CANONICAL pit: (network, printed_id, {field:(value,status)}, mh_type).
    Numeric fields come from P4.2a resolutions; mh_type is text context keyed by
    (network, ref) with a deterministic + conflict-aware policy (no cross-network bleed)."""
    types = {}   # (net, ref) -> set of distinct printed types
    # Structure type is 'mh_type' in the UK vocabulary and 'node_type' in the US vocabulary; read
    # BOTH into one type set so the Type column populates for either locale, keyed by (net, ref).
    # Multiple distinct values (across either field) stay conflict-aware (-> "type ambiguous").
    for ref, vt, sv in ev.execute("SELECT entity_ref,value_text,source_view FROM observations "
                                  "WHERE entity_kind='pit' AND field IN ('mh_type','node_type')"):
        if vt:
            types.setdefault((R._network_of(sv), ref), set()).add(vt)
    sc = _scalar_res(rc, "pit", ("cl_m", "il_m", "depth_m", "chamber_dia_mm"))
    pits = rc.execute("SELECT network, printed_id FROM canonical_pits "
                      "WHERE printed_id IS NOT NULL ORDER BY network, printed_id").fetchall()
    rows = []
    for net, ref in pits:
        fields = {f: sc.get((net, ref, f)) for f in ("cl_m", "il_m", "depth_m", "chamber_dia_mm")}
        tset = types.get((net, ref), set())
        mh_type = sorted(tset)[0] if len(tset) == 1 else (
            f"{sorted(tset)[0]} (type ambiguous)" if tset else None)
        rows.append((net, ref, fields, mh_type))
    return rows


def _scell(res):
    """(value, status)|None -> (display, is_conflict). Withhold a conflicting scalar."""
    if res is None:
        return "", False
    val, st = res
    if st == "observed_conflicting":
        return "", True
    return _fmt(val), False


def _is_review(res):
    """True when a scalar was resolved from an INFERRED read (structured_heuristic split) —
    printed, single-source, but review-grade rather than a plain confirmed cell."""
    return res is not None and res[1] == "observed_single_review"


def _num(res):
    """The numeric value of a shown scalar (not withheld), else None."""
    if res is None or res[0] is None or res[1] == "observed_conflicting":
        return None
    return res[0]


def _style_header(ws, headers, row=1):
    for col, h in enumerate(headers, 1):
        c = ws.cell(row=row, column=col, value=h)
        c.fill, c.font, c.border = HDR_FILL, HDR_FONT, BORDER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _fmt(v):
    return "" if v is None else v


def _net_label(net, ref):
    """Display network. When the schedule didn't declare foul/surface (network 'unknown'),
    infer conservatively from a UK F/S id prefix (F→foul, S→surface); otherwise leave as-is.
    Only affects the DISPLAYED label, never a lookup key."""
    if net and net not in ("unknown", None):
        return DISP.net(net)   # foul/surface -> profile label (US: sanitary/storm)
    m = re.match(r"^([FS])\d", str(ref or ""))
    base = {"F": "foul", "S": "surface"}[m.group(1)] if m else (net or "unknown")
    return DISP.net(base)


def _run_summary(wb, ev, rc, evidence_db, counts, n_pipes, n_pits):
    """A compact audit/summary sheet: confidence counts, open issues, run identity,
    evidence hash and generation time — so the sheet reconciles to the database."""
    ws = wb.create_sheet("Run Summary", 0)   # first tab
    doc = ev.execute("SELECT sha1, path FROM documents LIMIT 1").fetchone() or (None, None)
    try:
        run = rc.execute("SELECT MAX(id) FROM resolver_runs").fetchone()[0]
        issue_rows = rc.execute(
            "SELECT code, COUNT(*) FROM current_reconciliation_issues "
            "WHERE severity != 'info' GROUP BY code ORDER BY code").fetchall()
        # every current withheld scalar, grouped by entity kind + field — so a blank red
        # manhole/pipe cell is always accounted for in the summary, never unexplained.
        scalar_conflicts = rc.execute(
            "SELECT canonical_kind, field, COUNT(*) FROM current_field_resolutions "
            "WHERE status='observed_conflicting' AND field IN "
            "('cl_m','il_m','depth_m','chamber_dia_mm','length_m','slope_1x','dia_mm') "
            "GROUP BY canonical_kind, field ORDER BY canonical_kind, field").fetchall()
    except sqlite3.OperationalError:
        run, issue_rows, scalar_conflicts = None, [], []
    rows = [
        ("Stormwater drainage schedule — run summary", True),
        (f"Generated {datetime.now(timezone.utc).isoformat(timespec='seconds')}  "
         f"({SCHEDULE_VERSION})", False),
        ("", False),
        ("Source document", True),
        (f"  path      {doc[1]}", False),
        (f"  sha1      {doc[0]}", False),
        (f"  resolver run  {run}", False),
        ("", False),
        ("Coverage", True),
        (f"  pipes {n_pipes}    manholes {n_pits}", False),
        ("", False),
        ("Invert confidence (per endpoint)", True),
        (f"  HIGH {counts['HIGH']}    MEDIUM {counts['MEDIUM']}    "
         f"DERIVED {counts['DERIVED']}    CONFLICT {counts['CONFLICT']}", False),
        ("", False),
        ("Withheld scalar conflicts (blank/red cells)", True),
    ] + ([(f"  {k} {f}: {n}", False) for k, f, n in scalar_conflicts]
         or [("  none", False)]) + [
        ("", False),
        ("Open issues (current run)", True),
    ]
    for i, (txt, bold) in enumerate(rows, 1):
        c = ws.cell(row=i, column=1, value=txt)
        if bold:
            c.font = Font(bold=True)
    rn = len(rows) + 1
    if issue_rows:
        for code, n in issue_rows:
            ws.cell(row=rn, column=1, value=f"  {code}: {n}")
            rn += 1
    else:
        ws.cell(row=rn, column=1, value="  none")
    ws.column_dimensions["A"].width = 82


def build_schedule(evidence_db, recon_db, out_xlsx):
    # Export preflight: never write a schedule from incomplete/scoped/blocked evidence unless it
    # was explicitly accepted (double-guards the reconciliation gateway at the export boundary).
    evidence_gate.require_usable_evidence(evidence_db)
    # Artifact-compatibility preflight: the display profile comes from the EVIDENCE DB while the
    # engineering values come from the RECONCILIATION DB — they MUST be the same project, or the
    # workbook applies one locale's units/labels to another's numbers. Fail closed BEFORE any
    # output file is created.
    evidence_gate.require_matching_reconciliation(evidence_db, recon_db)
    ev = R._ro_connect(evidence_db)
    rc = sqlite3.connect(recon_db)
    try:
        # locale display: use the profile recorded at ingest so values print in that locale's
        # units/labels. UK is identity -> UK workbooks are unchanged.
        global DISP
        HP.set_profile(_active_profile_name(ev),
                       overrides=evidence_gate.read_profile_override(ev))
        DISP = _Display(HP.ACTIVE)
        inverts = _resolved_inverts(rc)
        nodes = _canonical_nodes(rc)
        text = _pipe_text(ev)
        pipe_sc = _scalar_res(rc, "pipe", ("dia_mm", "length_m", "slope_1x"))
        d_inv = _derived_inverts(rc)
        d_grade = _derived(rc, "grade_ratio")   # dimensionless; converted at print via DISP
        d_fall = {k: DISP.level(v) for k, v in _derived(rc, "fall_m").items()}
        p_issues = _pipe_issues(rc)
        pipes = rc.execute(
            "SELECT DISTINCT p.network, p.link_id FROM canonical_pipes p ORDER BY "
            "p.network, p.link_id").fetchall()

        wb = Workbook()
        # ---- Pipe schedule -------------------------------------------------------
        ws = wb.active
        ws.title = "Pipe Schedule"
        L, D = DISP.len_unit, DISP.dia_unit
        headers = ["Network", "Link", "US node", "DS node",
                   f"US invert ({L})", "US conf.", f"DS invert ({L})", "DS conf.",
                   f"Dia ({D})*", f"Length ({L})*", f"Fall ({L})", f"{DISP.grad_header}*",
                   f"{DISP.grad_header} (derived)", "Notes"]
        _style_header(ws, headers)
        counts = {"HIGH": 0, "MEDIUM": 0, "DERIVED": 0, "CONFLICT": 0}
        r = 2

        DISPUTED_IDENTITY = {"conflicting_identity", "ambiguous_endpoint_identity"}

        def _node(net, link, role, printed_fallback):
            """Return (display, kind). Three honest outcomes:
              * a recovered/printed identity shows plainly (kind None);
              * a conflicting/ambiguous identity is marked (provisional) + flagged red
                ('disputed');
              * an endpoint with no linkage data in this schedule format is left blank with
                a soft note ('unresolved') — NOT dressed up as a dispute."""
            nid, st = nodes.get((net, link, role), (None, None))
            ident = nid if nid else printed_fallback
            if st in DISPUTED_IDENTITY:
                return (f"{ident} (provisional)" if ident else "(disputed)"), "disputed"
            if not ident:
                return "", "unresolved"
            return ident, None

        def _resolve_end(net, link, role):
            """(value, label, fill). Use a P4.3 derived value ONLY to fill a truly-missing
            end — never to replace a P4.2 observation or mask a conflict."""
            val, st = inverts.get((net, link, role), (None, "missing"))
            if st == "missing" and (net, link, role) in d_inv:
                return d_inv[(net, link, role)], "DERIVED", CONF["derived_ok"][1]
            lbl, fill = CONF.get(st, CONF["missing"])
            return val, lbl, fill

        for net, link in pipes:
            txt = text.get((net, link), {})
            dia_disp, dia_c = _scell(pipe_sc.get((net, link, "dia_mm")))
            len_disp, len_c = _scell(pipe_sc.get((net, link, "length_m")))
            grad_disp, grad_c = _scell(pipe_sc.get((net, link, "slope_1x")))
            us_val, us_lbl, us_fill = _resolve_end(net, link, "upstream")
            ds_val, ds_lbl, ds_fill = _resolve_end(net, link, "downstream")
            for lbl in (us_lbl, ds_lbl):
                if lbl in counts:
                    counts[lbl] += 1
            notes = []
            if "CONFLICT" in (us_lbl, ds_lbl):
                notes.append("invert conflict — value withheld, verify manually")
            if "MEDIUM" in (us_lbl, ds_lbl):
                notes.append("single-source invert — confirm on second view")
            if "DERIVED" in (us_lbl, ds_lbl):
                notes.append("invert calculated from geometry — not directly measured")
            for code in p_issues.get((net, link), []):
                notes.append(f"issue: {code}")
            us_node, us_kind = _node(net, link, "upstream", txt.get("us_node"))
            ds_node, ds_kind = _node(net, link, "downstream", txt.get("ds_node"))
            us_disp = us_kind == "disputed"
            ds_disp = ds_kind == "disputed"
            if us_disp or ds_disp:
                notes.append("endpoint identity disputed — verify node")
            elif "unresolved" in (us_kind, ds_kind):
                notes.append("no manhole reference in this schedule — pipe/MH link not in source")
            if dia_c or len_c or grad_c:
                notes.append("printed scalar conflict — value withheld, verify manually")
            row = [_net_label(net, link), link, us_node, ds_node,
                   _fmt(us_val), us_lbl, _fmt(ds_val), ds_lbl,
                   dia_disp, len_disp,
                   _fmt(d_fall.get((net, link))), grad_disp,
                   _fmt(DISP.gradient_from_grade(d_grade.get((net, link)))),
                   "; ".join(notes)]
            for col, v in enumerate(row, 1):
                cell = ws.cell(row=r, column=col, value=v)
                cell.border = BORDER
            ws.cell(row=r, column=6).fill = PatternFill("solid", fgColor=us_fill)
            ws.cell(row=r, column=8).fill = PatternFill("solid", fgColor=ds_fill)
            for col, conflicted in ((9, dia_c), (10, len_c), (12, grad_c)):
                if conflicted:
                    ws.cell(row=r, column=col).fill = PatternFill("solid", fgColor=CONF["observed_conflicting"][1])
            if us_disp:   # disputed identity flagged red on the node cell
                ws.cell(row=r, column=3).fill = PatternFill("solid", fgColor=CONF["observed_conflicting"][1])
            if ds_disp:
                ws.cell(row=r, column=4).fill = PatternFill("solid", fgColor=CONF["observed_conflicting"][1])
            if d_grade.get((net, link)) is not None:   # derived-gradient cell = DERIVED blue
                ws.cell(row=r, column=13).fill = PatternFill("solid", fgColor=CONF["derived_ok"][1])
            r += 1
        widths = [10, 12, 10, 10, 13, 10, 13, 10, 10, 11, 9, 13, 20, 44]
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
        ws.freeze_panes = "A2"

        # ---- Manhole schedule ----------------------------------------------------
        ws2 = wb.create_sheet("Manhole Schedule")
        mh_headers = ["Network", DISP.structure_label, "Type*",
                      f"{DISP.cover_label} ({L})*", f"{DISP.invert_label} ({L})*",
                      f"Depth ({L})*", f"Chamber dia ({D})*", "Notes"]
        _style_header(ws2, mh_headers)
        rr = 2
        mh_conflicts = 0
        pit_rows = _pit_rows(rc, ev)
        # cover - invert - depth offsets: a CONSISTENT non-zero offset is a datum convention
        # (not an error), so flag only rows that DEVIATE from the median offset. This ignores
        # a systematic convention but still catches a one-off transcription error.
        offsets = []
        for _n, _r, f, _t in pit_rows:
            cov, inv, dep = _num(f["cl_m"]), _num(f["il_m"]), _num(f["depth_m"])
            if None not in (cov, inv, dep):
                offsets.append(cov - inv - dep)
        med_off = sorted(offsets)[len(offsets) // 2] if offsets else 0.0
        for net, ref, fields, mh_type in pit_rows:
            cl_d, cl_c = _scell(fields["cl_m"])
            il_d, il_c = _scell(fields["il_m"])
            dep_d, dep_c = _scell(fields["depth_m"])
            cd_d, cd_c = _scell(fields["chamber_dia_mm"])
            conflicted_fields = [n for n, c in
                                 (("cover", cl_c), ("invert", il_c), ("depth", dep_c),
                                  ("chamber dia", cd_c)) if c]
            review_fields = [n for n, r in
                             (("cover", _is_review(fields["cl_m"])),
                              ("depth", _is_review(fields["depth_m"])),
                              ("chamber dia", _is_review(fields["chamber_dia_mm"]))) if r]
            notes = []
            if conflicted_fields:
                notes.append("value(s) withheld — conflict in " + ", ".join(conflicted_fields) +
                             "; verify manually")
                mh_conflicts += len(conflicted_fields)
            if review_fields:
                notes.append("review (read from a combined cell): " + ", ".join(review_fields))
            # cross-field sanity vs the DATUM-CONSISTENT median offset (not a fixed 0)
            cov, inv, dep = _num(fields["cl_m"]), _num(fields["il_m"]), _num(fields["depth_m"])
            if None not in (cov, inv, dep) and abs((cov - inv - dep) - med_off) > 0.05:
                notes.append(f"CHECK: cover-invert-depth off by "
                             f"{round((cov - inv - dep) - med_off, 3)} {L} vs the schedule's norm")
            vals = [_net_label(net, ref), ref, _fmt(mh_type), cl_d, il_d, dep_d, cd_d,
                    "; ".join(notes)]
            for col, v in enumerate(vals, 1):
                cell = ws2.cell(row=rr, column=col, value=v)
                cell.border = BORDER
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            for col, conflicted in ((4, cl_c), (5, il_c), (6, dep_c), (7, cd_c)):
                if conflicted:
                    ws2.cell(row=rr, column=col).fill = PatternFill(
                        "solid", fgColor=CONF["observed_conflicting"][1])
            for col, fld in ((4, "cl_m"), (6, "depth_m"), (7, "chamber_dia_mm")):
                if _is_review(fields[fld]):
                    ws2.cell(row=rr, column=col).fill = PatternFill(
                        "solid", fgColor=CONF["observed_single_review"][1])
            rr += 1
        for i, w in enumerate([10, 12, 12, 16, 22, 12, 18, 40], 1):
            ws2.column_dimensions[ws2.cell(row=1, column=i).column_letter].width = w
        ws2.freeze_panes = "A2"

        # ---- Connections (one row per pit/pipe/role — no clipped invert lists) ----
        ws4 = wb.create_sheet("Connections")
        _style_header(ws4, ["Network", DISP.structure_label, "Pipe", "Role",
                            f"Invert ({L})*", f"Dia ({D})*"])
        cr = 2
        for net, pit, link, role, cinv, cdia in _connections(ev):
            for col, v in enumerate([_net_label(net, pit), pit, _fmt(link), _fmt(role),
                                     _fmt(cinv), _fmt(cdia)], 1):
                ws4.cell(row=cr, column=col, value=v).border = BORDER
            cr += 1
        for i, w in enumerate([10, 12, 14, 10, 14, 10], 1):
            ws4.column_dimensions[ws4.cell(row=1, column=i).column_letter].width = w
        ws4.freeze_panes = "A2"

        # ---- Recovered Connections (topology) — inferred layer, ONLY if any exist ----
        recovered = _recovered_connections(rc)
        if recovered:
            ws5 = wb.create_sheet("Recovered (topology)")
            _style_header(ws5, ["Network", "Pipe", "Role", "Recovered node",
                                f"Invert ({L}) — REVIEW", "Corroboration"])
            rr = 2
            for net, link, role, node, inv, oc in recovered:
                for col, v in enumerate([_net_label(net, link), _fmt(link), _fmt(role), _fmt(node),
                                         _fmt(inv), _fmt(oc)], 1):
                    cell = ws5.cell(row=rr, column=col, value=v)
                    cell.border = BORDER
                    cell.fill = PatternFill("solid", fgColor=CONF["derived_ok"][1])  # blue = inferred
                rr += 1
            for i, w in enumerate([10, 14, 10, 18, 20, 14], 1):
                ws5.column_dimensions[ws5.cell(row=1, column=i).column_letter].width = w
            ws5.freeze_panes = "A2"

        # ---- Run Summary ---------------------------------------------------------
        n_pits = rc.execute("SELECT COUNT(*) FROM canonical_pits "
                            "WHERE printed_id IS NOT NULL").fetchone()[0]
        _run_summary(wb, ev, rc, evidence_db, counts, len(pipes), n_pits)

        # ---- Legend / provenance -------------------------------------------------
        ws3 = wb.create_sheet("Legend & Confidence")
        lines = [
            ("Stormwater drainage schedule", True),
            (f"Generated by AutoConst stormwater tool ({SCHEDULE_VERSION})", False),
            ("", False),
            ("INVERT confidence (cross-view reconciled):", True),
            ("  HIGH (green)     both the pipe schedule and manhole connection agree", False),
            ("  MEDIUM (amber)   one witness only — confirm on the other view", False),
            ("  DERIVED (blue)   calculated from geometry to fill a gap — not measured", False),
            ("  CONFLICT (red)   witnesses disagree — value withheld, verify manually", False),
            ("", False),
            ("* Single-source (reconciled within one schedule):", True),
            ("  Fields marked * (diameter, length, gradient, and the manhole", False),
            ("  cover/invert/depth/chamber) are RECONCILED within their authoritative", False),
            ("  schedule source: agreeing duplicates are merged, and a conflicting value", False),
            ("  is WITHHELD (blank, red). They remain single-source (one schedule family),", False),
            ("  so treat as as-drawn until independently cross-checked. Node ids/type are", False),
            ("  printed text context.", False),
            ("", False),
            ("This tool never prints a confident value it could not verify from two", False),
            ("independent sources. Blank invert = withheld on purpose.", False),
        ]
        for i, (txt, bold) in enumerate(lines, 1):
            c = ws3.cell(row=i, column=1, value=txt)
            if bold:
                c.font = Font(bold=True)
        ws3.column_dimensions["A"].width = 78

        wb.save(out_xlsx)
        return {"pipes": len(pipes), "pits": n_pits, **counts, "out": out_xlsx}
    finally:
        ev.close()
        rc.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence_db")
    ap.add_argument("--recon", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    import json
    try:
        result = build_schedule(args.evidence_db, args.recon, args.out)
    except (evidence_gate.EvidenceIncomplete, evidence_gate.ArtifactMismatch,
            evidence_gate.EvidenceProfileError) as e:
        raise SystemExit(f"P5 REFUSED: {e}")
    print("P5 SCHEDULE:", json.dumps(result, indent=2))
