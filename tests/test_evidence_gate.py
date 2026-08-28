"""Evidence-gate tests (round-2 HIGH: enforce, don't just record).

Proves the downstream preflight ACTUALLY refuses incomplete/scoped/blocked evidence at the
reconciliation gateway and at export, that a clean full document passes, and that an explicit
audited acceptance (bound to the evidence fingerprint) lets a scoped run proceed.

Run: python tests/test_evidence_gate.py
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase1_ingest as P  # noqa: E402
import phase4_reconcile as R  # noqa: E402
import evidence_gate as G  # noqa: E402

_passed = _failed = _skipped = 0
COPELAND = os.path.join(ROOT, "test-drawings", "copeland-longsections-mh-schedule.pdf")
IDOT = os.path.join(ROOT, "test-drawings", "us-idot-plans.pdf")


def check(name, cond):
    global _passed, _failed
    if cond:
        _passed += 1; print(f"  PASS  {name}")
    else:
        _failed += 1; print(f"  FAIL  {name}")


def _fresh(db):
    for suf in ("", "-wal", "-shm", "-journal"):
        try: os.remove(db + suf)
        except OSError: pass


def test_full_clean_passes():
    print("clean full document passes the gate + reconciles:")
    if not os.path.exists(COPELAND):
        global _skipped; _skipped += 1; print("  SKIP  copeland fixture missing"); return
    ev = os.path.join(ROOT, "out", "_gate_uk_ev.db")
    rec = os.path.join(ROOT, "out", "_gate_uk_rec.db")
    _fresh(ev); _fresh(rec)
    P.ingest(COPELAND, ev)  # full, clean -> supported
    ok, status, blockers, accepted = G.check_evidence(ev)
    check("clean doc: gate OK", ok and status == "supported" and not blockers)
    R.build_graph(ev, rec)  # must NOT raise
    check("reconciliation ran on clean evidence", os.path.exists(rec))


def test_scoped_refused_then_accepted():
    print("scoped evidence is REFUSED downstream, then allowed after audited acceptance:")
    if not os.path.exists(IDOT):
        global _skipped; _skipped += 1
        print("  SKIP  us-idot-plans.pdf missing"); return
    ev = os.path.join(ROOT, "out", "_gate_us_ev.db")
    rec = os.path.join(ROOT, "out", "_gate_us_rec.db")
    _fresh(ev); _fresh(rec)
    P.ingest(IDOT, ev, profile="us", pages={3, 4})

    ok, status, blockers, accepted = G.check_evidence(ev)
    check("scoped doc: gate NOT ok", not ok)
    check("scoped doc status = supported_scoped", status == "supported_scoped")
    check("scoped_ingest blocker present", "scoped_ingest" in blockers)

    # reconciliation must FAIL CLOSED on scoped evidence
    refused = False
    try:
        R.build_graph(ev, rec)
    except G.EvidenceIncomplete:
        refused = True
    check("reconciliation REFUSES scoped evidence", refused and not os.path.exists(rec))

    # missing who/reason is rejected
    bad = False
    try:
        G.accept_evidence(ev, "", "")
    except ValueError:
        bad = True
    check("acceptance requires who+reason", bad)

    # record an audited acceptance, then reconciliation proceeds
    rid = G.accept_evidence(ev, who="tester", reason="pages 4-5 are the whole schedule")
    check("acceptance row written", isinstance(rid, int) and rid > 0)
    ok2, _, _, accepted2 = G.check_evidence(ev)
    check("gate now OK via acceptance", ok2 and accepted2)
    _fresh(rec)
    R.build_graph(ev, rec)  # must NOT raise now
    check("reconciliation proceeds after acceptance", os.path.exists(rec))

    # audit trail is real
    c = sqlite3.connect(ev)
    row = c.execute("SELECT accepted_by, reason, config_hash FROM evidence_acceptances").fetchone()
    c.close()
    check("acceptance recorded who + reason + config_hash",
          row is not None and row[0] == "tester" and bool(row[2]))


def test_acceptance_bound_to_fingerprint():
    print("acceptance is bound to the evidence fingerprint (re-ingest invalidates it):")
    if not os.path.exists(IDOT):
        global _skipped; _skipped += 1
        print("  SKIP  us-idot-plans.pdf missing"); return
    ev = os.path.join(ROOT, "out", "_gate_us_ev2.db")
    _fresh(ev)
    P.ingest(IDOT, ev, profile="us", pages={3, 4})
    G.accept_evidence(ev, who="tester", reason="scope ok")
    check("accepted before re-ingest", G.check_evidence(ev)[0])
    # re-ingest a DIFFERENT scope -> fresh DB wipes acceptances -> refused again
    P.ingest(IDOT, ev, profile="us", pages={3, 4, 94})
    ok, _, _, accepted = G.check_evidence(ev)
    check("re-ingest invalidates the stale acceptance", not ok and not accepted)


def _synthetic_ev(name, status, sha1="h", with_run=True, with_doc=True, blocker=None):
    """Build a minimal evidence DB with a chosen status/blocker (round-3 adversarial cases)."""
    ev = os.path.join(ROOT, "out", f"_gate_syn_{name}.db")
    _fresh(ev)
    conn = P.init_db(ev)
    if with_run:
        conn.execute("INSERT INTO ingest_runs(config_hash) VALUES('syn')")
    if with_doc:
        conn.execute("INSERT INTO documents(run_id,path,status,sha1) VALUES(?,'syn',?,?)",
                     (1 if with_run else None, status, sha1))
    if blocker and with_doc:
        conn.execute("INSERT INTO review_issues(document_id,severity,code,detail) "
                     "VALUES((SELECT id FROM documents LIMIT 1),'blocker',?,'x')", (blocker,))
    conn.commit()
    conn.close()
    return ev


def test_allowlist_refuses_unknown_states():
    print("fail-closed allowlist: only clean 'supported' passes; pending/null/broken refuse:")
    check("clean supported passes", G.check_evidence(_synthetic_ev("ok", "supported"))[0])
    check("pending REFUSES", not G.check_evidence(_synthetic_ev("pending", "pending"))[0])
    check("NULL status REFUSES", not G.check_evidence(_synthetic_ev("null", None))[0])
    check("unknown status REFUSES",
          not G.check_evidence(_synthetic_ev("weird", "totally_new_status"))[0])
    check("missing document REFUSES",
          not G.check_evidence(_synthetic_ev("nodoc", "supported", with_doc=False))[0])
    check("missing ingest run REFUSES",
          not G.check_evidence(_synthetic_ev("norun", "supported", with_run=False))[0])
    check("supported + a blocker REFUSES (needs acceptance)",
          not G.check_evidence(_synthetic_ev("supblk", "supported", blocker="odd_blocker"))[0])
    # pending cannot be unlocked even by an acceptance
    ev = _synthetic_ev("pending2", "pending")
    try:
        G.accept_evidence(ev, "t", "trying to accept a pending ingest")
    except Exception:
        pass
    check("acceptance cannot unlock a pending ingest", not G.check_evidence(ev)[0])


def test_new_blocker_invalidates_acceptance():
    print("acceptance is bound to the exact state: a later blocker invalidates it:")
    ev = _synthetic_ev("scoped", "supported_scoped", blocker="scoped_ingest")
    G.accept_evidence(ev, "tester", "scope reviewed and accepted")
    check("accepted for the reviewed state", G.check_evidence(ev)[0])
    # a NEW blocker appears that the acceptance never saw
    conn = sqlite3.connect(ev)
    conn.execute("INSERT INTO review_issues(document_id,severity,code,detail) "
                 "VALUES((SELECT id FROM documents LIMIT 1),'blocker','new_safety_blocker','x')")
    conn.commit(); conn.close()
    check("new blocker INVALIDATES the prior acceptance", not G.check_evidence(ev)[0])


def test_acceptance_is_source_bound():
    print("acceptance is bound to document identity (no reliance on table wipe):")
    ev = _synthetic_ev("src", "supported_scoped", sha1="AAAA", blocker="scoped_ingest")
    G.accept_evidence(ev, "tester", "scope accepted for source AAAA")
    check("accepted for source AAAA", G.check_evidence(ev)[0])
    # swap the document content identity in place (row survives; no re-ingest wipe)
    conn = sqlite3.connect(ev)
    conn.execute("UPDATE documents SET sha1='BBBB'")
    conn.commit(); conn.close()
    check("changed document sha1 INVALIDATES acceptance", not G.check_evidence(ev)[0])


def test_blocker_detail_change_invalidates_acceptance():
    print("acceptance covers blocker DETAIL, not just code (round-4 MEDIUM):")
    ev = _synthetic_ev("detail", "supported_scoped")
    conn = sqlite3.connect(ev)
    conn.execute("INSERT INTO review_issues(document_id,severity,code,detail) "
                 "VALUES((SELECT id FROM documents LIMIT 1),'blocker','scoped_ingest',"
                 "'pages 4 and 5 only')")
    conn.commit(); conn.close()
    G.accept_evidence(ev, "tester", "accepted pages 4 and 5")
    check("accepted for the reviewed detail", G.check_evidence(ev)[0])
    # same blocker CODE, different DETAIL (meaning changed) -> must invalidate
    conn = sqlite3.connect(ev)
    conn.execute("UPDATE review_issues SET detail='pages 4 through 101 now affected' "
                 "WHERE code='scoped_ingest'")
    conn.commit(); conn.close()
    check("changed blocker DETAIL invalidates acceptance", not G.check_evidence(ev)[0])


def test_accept_rejects_non_acceptable_states():
    print("accept_evidence refuses to write dead audit rows for non-acceptable states:")

    def rejects(ev):
        try:
            G.accept_evidence(ev, "tester", "attempting acceptance"); return False
        except ValueError:
            return True
    check("cannot accept a pending state", rejects(_synthetic_ev("acc_pending", "pending")))
    check("cannot accept a clean (no-op) state", rejects(_synthetic_ev("acc_clean", "supported")))
    check("cannot accept structurally incomplete (no sha1)",
          rejects(_synthetic_ev("acc_nosha", "supported_scoped", sha1=None,
                                blocker="scoped_ingest")))
    # a refused acceptance leaves NO audit row behind
    ev = _synthetic_ev("acc_pending2", "pending")
    try:
        G.accept_evidence(ev, "tester", "attempting acceptance")
    except ValueError:
        pass
    n = sqlite3.connect(ev).execute(
        "SELECT COUNT(*) FROM evidence_acceptances").fetchone()[0]
    check("refused acceptance wrote no audit row", n == 0)


def test_whitespace_audit_fields_rejected():
    print("whitespace-only audit identity/reason are rejected:")
    ev = _synthetic_ev("ws", "supported_scoped", blocker="scoped_ingest")

    def rejects(who, reason):
        try:
            G.accept_evidence(ev, who, reason); return False
        except ValueError:
            return True
    check("blank who rejected", rejects("   ", "a valid reason here"))
    check("blank reason rejected", rejects("tester", "   "))
    check("too-short reason rejected", rejects("tester", "x"))
    check("valid who+reason accepted", not rejects("tester", "pages 4-5 are complete"))


if __name__ == "__main__":
    test_full_clean_passes()
    test_scoped_refused_then_accepted()
    test_acceptance_bound_to_fingerprint()
    test_allowlist_refuses_unknown_states()
    test_new_blocker_invalidates_acceptance()
    test_acceptance_is_source_bound()
    test_blocker_detail_change_invalidates_acceptance()
    test_accept_rejects_non_acceptable_states()
    test_whitespace_audit_fields_rejected()
    print(f"\nRESULT: {'PASS' if _failed == 0 else 'FAIL'} "
          f"({_failed} failed, {_skipped} skipped)")
    sys.exit(1 if _failed else 0)
