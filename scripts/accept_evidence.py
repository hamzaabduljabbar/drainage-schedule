"""Explicitly accept otherwise-incomplete evidence (e.g. a page-scoped ingest) so downstream
stages may proceed. The acceptance is recorded (who / why / when / config-hash) and is bound to
THIS evidence fingerprint — a re-ingest invalidates it.

    python scripts/accept_evidence.py out/ev.db --who "hamza" --reason "pages 4-5 are the whole schedule"
"""
import argparse

import evidence_gate


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("evidence_db")
    ap.add_argument("--who", required=True, help="who/what is accepting this scope")
    ap.add_argument("--reason", required=True, help="why the scope/state is acceptable")
    args = ap.parse_args()

    ok, status, blockers, accepted = evidence_gate.check_evidence(args.evidence_db)
    if ok and not accepted:
        print(f"Evidence is already complete (status={status!r}); no acceptance needed.")
        return
    rid = evidence_gate.accept_evidence(args.evidence_db, args.who, args.reason)
    print(f"Recorded acceptance #{rid}: status={status!r}, blockers={blockers}, "
          f"by={args.who!r}. Downstream stages may now proceed on this evidence.")


if __name__ == "__main__":
    main()
