"""Downstream evidence preflight — the single fail-CLOSED gate that stops incomplete / scoped /
blocked / unfinished evidence from being SILENTLY reconciled or exported.

Design (round-3 hardening):
  * ALLOWLIST, not denylist. WITHOUT an acceptance, the ONLY state that passes is the explicitly
    known-clean one: `documents.status == 'supported'`, no blocker issues, and a structurally
    intact evidence DB (a document row + an ingest run with a config hash). Missing rows, NULL,
    `pending`, misspelled/future statuses, and any schema/query error all REFUSE.
  * Acceptance is bound to the EXACT safety STATE, not to configuration alone. The accepted state
    fingerprint covers config hash + document sha1 + status + page scope + the full sorted blocker
    set. The preflight recomputes it and demands an exact match, so a blocker added after
    acceptance, a status change, or a swapped source all invalidate the prior decision.
  * Only DELIBERATE-incompleteness states can be unlocked by acceptance at all
    (`supported_scoped`, `partial`, `partial_scoped`, `unsupported_raster`, or a clean status that
    unexpectedly carries a blocker). `pending`/unknown/NULL never unlock — they mean the ingest is
    broken/unfinished, not a reviewed scope decision.

Every downstream entry point that opens an evidence DB (reconciliation = the gateway into the
pipeline; P5 = export) calls `require_usable_evidence()` FIRST. Acceptance is written only by
`accept_evidence` (CLI `scripts/accept_evidence.py`); there is deliberately no unaudited `--force`.
"""
import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timezone

import header_profiles as HP

# The locale `profile` block was introduced in the phase 0.3.0 config payload. A config that
# identifies itself as this era (or later) but carries NO profile block is CORRUPT modern
# evidence, not legacy — it must fail closed rather than silently default to UK.
PROFILE_ERA = (0, 3, 0)

CLEAN_STATUS = "supported"
# Deliberate-incompleteness states an explicit acceptance MAY unlock (never pending/unknown/NULL).
ACCEPTABLE_INCOMPLETE = {"supported_scoped", "partial", "partial_scoped", "unsupported_raster"}


class EvidenceIncomplete(Exception):
    """Raised when a downstream stage is pointed at evidence that is not known-clean and has no
    matching audited acceptance. Fail-closed: the stage must not proceed."""


class EvidenceProfileError(Exception):
    """Raised when modern evidence records a config payload whose locale profile is missing,
    malformed, or unknown — fail-closed rather than silently applying the wrong locale grammar."""


class ArtifactMismatch(Exception):
    """Raised when a reconciliation DB was NOT built from the evidence DB it is being paired with
    (different profile/source/ingest run). Fail-closed: never export a mixed artifact."""


def _payload_semver(cfg):
    """Highest (major,minor,patch) among the config's phase1/phase2 version strings, or None if
    the payload carries no recognisable phase version (a minimal/legacy config)."""
    best = None
    for key in ("phase1", "phase2"):
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(cfg.get(key) or ""))
        if m:
            v = tuple(int(x) for x in m.groups())
            best = v if best is None else max(best, v)
    return best


def read_profile_name(conn):
    """The locale profile recorded at ingest, fail-closed. Fallback to 'uk' is allowed ONLY for
    RECOGNISED legacy evidence: no `run_meta` config row, or a config whose phase version predates
    the profile-block era (< 0.3.0) / carries no phase version at all. Evidence that identifies
    itself as the profile era (phase >= 0.3.0) but is MISSING the profile block, or whose profile
    block is malformed / names an unknown profile, RAISES EvidenceProfileError — a lost/corrupt
    profile on modern evidence must never silently apply UK identity + display."""
    try:
        row = conn.execute("SELECT value FROM run_meta WHERE key='config'").fetchone()
    except sqlite3.OperationalError:
        return "uk"   # pre-run_meta schema
    if not row:
        return "uk"   # legacy: no config payload recorded
    try:
        cfg = json.loads(row[0])
    except (ValueError, TypeError):
        raise EvidenceProfileError("evidence config payload is not valid JSON")
    if "profile" not in cfg:
        ver = _payload_semver(cfg)
        if ver is None:
            # a config row EXISTS but has no recognisable phase version and no profile: ambiguous
            # (truncated modern metadata? unsupported shape?). Fail closed rather than guess UK —
            # only a POSITIVELY recognised legacy schema may fall back, and this isn't one.
            raise EvidenceProfileError(
                "evidence config row is present but carries no recognisable phase version and no "
                "profile block — refusing to assume a locale (not a recognised legacy schema)")
        if ver >= PROFILE_ERA:
            raise EvidenceProfileError(
                f"modern evidence (phase {ver}) is missing its locale profile block — refusing to "
                "assume UK; the profile metadata appears lost/corrupt")
        return "uk"   # positively recognised legacy: a config with a phase version < 0.3.0
    name = (cfg.get("profile") or {}).get("name")
    if name not in HP.PROFILES:
        raise EvidenceProfileError(f"evidence names an unknown/malformed profile: {name!r}")
    return name


def read_profile_override(conn):
    """The per-drawing self-tuning override recorded at ingest (or None). Downstream stages
    re-apply it (via HP.set_profile(name, overrides=...)) so the SAME widened id grammar /
    synonyms used at extraction also drive reconciliation identity and P5 display. Read from the
    same config payload the fingerprint covers, so it can never drift from the accepted evidence.
    Returns None for any legacy/override-less config; never fabricates an override."""
    try:
        row = conn.execute("SELECT value FROM run_meta WHERE key='config'").fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    try:
        cfg = json.loads(row[0])
    except (ValueError, TypeError):
        return None
    ov = (cfg.get("profile") or {}).get("override")
    return ov or None


def _sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_reconciliation_match(evidence_db, recon_db):
    """(ok, detail): was `recon_db` built from `evidence_db`? Compares the reconciliation run's
    recorded source linkage (ingest config hash + ingest-run id + evidence content sha1) against
    the evidence DB now. Content sha1 (not path) catches copied/replaced/re-ingested files."""
    ev = sqlite3.connect(evidence_db)
    rc = sqlite3.connect(recon_db)
    try:
        run = ev.execute("SELECT id, config_hash FROM ingest_runs ORDER BY id LIMIT 1").fetchone()
        ev_run_id = run[0] if run else None
        ev_cfg = run[1] if run else None
        try:
            r = rc.execute("SELECT ingest_config_hash, evidence_ingest_run, evidence_sha1 "
                           "FROM reconciliation_runs ORDER BY id DESC LIMIT 1").fetchone()
        except sqlite3.OperationalError:
            return False, "reconciliation DB has no reconciliation_runs table"
        if not r:
            return False, "reconciliation DB has no reconciliation run recorded"
        rc_cfg, rc_run, rc_sha = r
        if not ev_cfg or rc_cfg != ev_cfg:
            return False, f"ingest config-hash mismatch (evidence={ev_cfg!r} vs recon={rc_cfg!r})"
        if rc_run != ev_run_id:
            return False, f"ingest-run id mismatch (evidence={ev_run_id} vs recon={rc_run})"
        if rc_sha != _sha1_file(evidence_db):
            return False, "evidence content sha1 mismatch (evidence changed since reconciliation)"
        return True, "match"
    finally:
        ev.close()
        rc.close()


def require_matching_reconciliation(evidence_db, recon_db):
    """Fail-closed: raise ArtifactMismatch unless `recon_db` was built from `evidence_db`."""
    ok, detail = check_reconciliation_match(evidence_db, recon_db)
    if not ok:
        raise ArtifactMismatch(
            f"Reconciliation DB was not built from this evidence DB: {detail}. Refusing to write "
            "a schedule from mismatched artifacts (the display profile and the engineering values "
            "would come from different projects).")


def _doc_and_run(conn):
    doc = conn.execute("SELECT status, sha1 FROM documents ORDER BY id LIMIT 1").fetchone()
    run = conn.execute("SELECT id, config_hash FROM ingest_runs ORDER BY id LIMIT 1").fetchone()
    return doc, run


def _blocker_codes(conn):
    """Blocker codes only — for human-facing display/messages."""
    return sorted(c for (c,) in conn.execute(
        "SELECT code FROM review_issues WHERE severity='blocker'"))


def _blocker_records(conn):
    """Full normalized blocker records for the state fingerprint: code + severity + detail,
    deterministically sorted. Capturing DETAIL (not just the code) means changing a blocker's
    meaning — e.g. widening the affected page range while keeping the same code — invalidates a
    prior acceptance, matching the 'exact state' guarantee."""
    rows = conn.execute(
        "SELECT code, severity, COALESCE(detail,'') FROM review_issues WHERE severity='blocker'"
    ).fetchall()
    recs = [{"code": c, "severity": s, "detail": d} for (c, s, d) in rows]
    return sorted(recs, key=lambda r: (r["code"], r["detail"]))


def _page_scope(conn):
    r = conn.execute("SELECT value FROM run_meta WHERE key='config'").fetchone()
    if not r:
        return None
    try:
        return json.loads(r[0]).get("page_scope")
    except (ValueError, TypeError):
        return None


def state_fingerprint(conn):
    """(hash, components) of the EXACT safety state under judgement. Immutable: any change to the
    config, source document, status, page scope, or blocker set changes the hash."""
    doc, run = _doc_and_run(conn)
    comp = {
        "config_hash": run[1] if run else None,
        "ingest_run_id": run[0] if run else None,
        "doc_sha1": doc[1] if doc else None,
        "status": doc[0] if doc else None,
        "page_scope": _page_scope(conn),
        "blockers": _blocker_records(conn),   # code + severity + detail, not just code
    }
    h = hashlib.sha1(json.dumps(comp, sort_keys=True).encode()).hexdigest()
    return h, comp


def evidence_state(conn):
    """(doc_status, [blocker_codes]) for the (single) document in an evidence DB."""
    doc, _ = _doc_and_run(conn)
    return (doc[0] if doc else None), _blocker_codes(conn)


def _has_matching_acceptance(conn, state_hash):
    try:
        r = conn.execute(
            "SELECT COUNT(*) FROM evidence_acceptances WHERE state_hash = ?", (state_hash,)
        ).fetchone()
        return bool(r and r[0])
    except sqlite3.OperationalError:
        return False  # acceptance table absent (older DB) -> no acceptance


def check_evidence(evidence_db):
    """Return (ok, status, blockers, accepted). Pure inspection, fail-closed on any error."""
    try:
        conn = sqlite3.connect(evidence_db)
    except sqlite3.Error:
        return False, None, [], False
    try:
        doc, run = _doc_and_run(conn)
        status = doc[0] if doc else None
        blockers = _blocker_codes(conn)
        # structural integrity: a document (with a content sha1) AND an ingest run WITH a config
        # hash must exist. A null document sha1 means no stable evidence identity -> refuse.
        if doc is None or run is None or not run[1] or not doc[1]:
            return False, status, blockers, False
        # known-clean is the ONLY state usable without acceptance
        if status == CLEAN_STATUS and not blockers:
            return True, status, blockers, False
        # only deliberate-incompleteness (or a clean status carrying a blocker) can be unlocked;
        # pending / unknown / NULL statuses are never acceptable
        if status not in ACCEPTABLE_INCOMPLETE and not (status == CLEAN_STATUS and blockers):
            return False, status, blockers, False
        sh, _ = state_fingerprint(conn)
        accepted = _has_matching_acceptance(conn, sh)
        return accepted, status, blockers, accepted
    except sqlite3.OperationalError:
        return False, None, [], False  # schema/query failure -> refuse
    finally:
        conn.close()


def require_usable_evidence(evidence_db):
    """Fail-closed preflight. Returns None if the evidence may be used (known-clean, or explicitly
    accepted for its exact current state); raises EvidenceIncomplete otherwise."""
    ok, status, blockers, _ = check_evidence(evidence_db)
    if ok:
        return
    raise EvidenceIncomplete(
        f"Evidence is not a known-clean document (status={status!r}, blocker(s)={blockers}). "
        f"Downstream stages refuse anything but a complete, clean ingest to avoid silently "
        f"exporting a partial/unfinished schedule.\n"
        f"If this exact scope/state is intended, accept it explicitly (audited):\n"
        f"  python scripts/accept_evidence.py {evidence_db!r} --who <name> --reason <text>")


def accept_evidence(evidence_db, who, reason):
    """Record an audited acceptance bound to the evidence's EXACT current state fingerprint.
    Returns the acceptance row id. Rejects empty/whitespace-only identity or reason."""
    who = (who or "").strip()
    reason = (reason or "").strip()
    if not who:
        raise ValueError("acceptance requires a non-empty --who")
    if len(reason) < 3:
        raise ValueError("acceptance requires a meaningful --reason (>= 3 non-space chars)")
    conn = sqlite3.connect(evidence_db)
    try:
        # Refuse to record an acceptance the gate could never honour, so no confusing dead audit
        # rows accrue for pending/unknown/structurally-incomplete or already-clean evidence.
        doc, run = _doc_and_run(conn)
        status = doc[0] if doc else None
        if doc is None or run is None or not run[1] or not doc[1]:
            raise ValueError("cannot accept structurally incomplete evidence "
                             "(missing document/sha1/ingest run/config hash)")
        blockers = _blocker_codes(conn)
        if status == CLEAN_STATUS and not blockers:
            raise ValueError("evidence is already clean; no acceptance needed")
        if status not in ACCEPTABLE_INCOMPLETE and not (status == CLEAN_STATUS and blockers):
            raise ValueError(f"status {status!r} is not an acceptable state "
                             "(pending/unknown/unfinished ingest cannot be accepted)")
        sh, comp = state_fingerprint(conn)
        cur = conn.execute(
            "INSERT INTO evidence_acceptances(state_hash,config_hash,doc_sha1,doc_status,"
            "page_scope,blockers,accepted_by,reason,accepted_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (sh, comp["config_hash"], comp["doc_sha1"], comp["status"],
             json.dumps(comp["page_scope"]), json.dumps(comp["blockers"]), who, reason,
             datetime.now(timezone.utc).isoformat()))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()
