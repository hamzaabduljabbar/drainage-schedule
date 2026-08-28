"""Self-tuning front-door tests — the safety proof of the per-drawing override layer.

The override mechanism (Profile.derive / set_profile(name, overrides=...) / --profile-override)
lets the agent widen the INGEST/DISPLAY front door for a new consultant family at run time.
Its whole safety argument is: an override can ONLY widen id grammar / synonyms / network keywords
/ table strategies / combined-cell split / display labels — it can NEVER touch unit conversion or
the gate/tolerance/confidence model. So a bad or malicious override can only ever cause a value to
be BLANK (the gate withholds anything not cross-verified), never a confident-wrong number.

These tests pin that boundary: forbidden keys are refused, unit factors are unreachable, synonyms
merge ADDITIVELY (never repoint), the fingerprint changes so the gate's acceptance can't carry
across a re-tune, and the base profiles are never mutated by a derive.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import header_profiles as HP  # noqa: E402
import phase1_ingest as PI     # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _raises(fn, exc=ValueError):
    try:
        fn()
        return False
    except exc:
        return True


def test_forbidden_keys_refused():
    print("derive() fails CLOSED on anything that could fabricate a value or relax the gate:")
    us = HP.PROFILES["us"]
    # unit factors would silently rescale every number -> forbidden
    check("length_factor refused", _raises(lambda: us.derive({"length_factor": 1.0})))
    check("dia_factor refused", _raises(lambda: us.derive({"dia_factor": 1.0})))
    check("slope_mode refused", _raises(lambda: us.derive({"slope_mode": "denominator"})))
    # renaming the profile would swap the whole locale behind the gate -> forbidden
    check("name refused", _raises(lambda: us.derive({"name": "uk"})))
    # anything gate/tolerance/confidence-shaped isn't in the allowlist -> refused by omission
    check("tolerance refused", _raises(lambda: us.derive({"level_tol": 999})))
    check("confidence refused", _raises(lambda: us.derive({"confidence": "high"})))
    check("unknown/typo key refused", _raises(lambda: us.derive({"node_id_regex": ".*"})))


def test_unit_conversion_unreachable():
    print("an override cannot change how a printed number becomes an internal value:")
    HP.set_profile("us", overrides={
        "node_id_re": r"^.*$",                       # maximally permissive id grammar
        "pit_synonyms": {"node": ["structure id"]},  # widen synonyms
    })
    # even under a wide-open override, US unit conversion is exactly the base US conversion
    check("100 ft still -> 30.48 m", abs(HP.canonical_value("il_m", 100.0) - 30.48) < 1e-6)
    check("12 in still -> 304.8 mm", abs(HP.canonical_value("dia_mm", 12.0) - 304.8) < 1e-6)
    check("0.5% still -> 1:200", abs(HP.canonical_value("slope_1x", 0.5) - 200.0) < 1e-6)
    check("0% slope still refused", HP.canonical_value("slope_1x", 0.0) is None)
    HP.set_profile("uk")


def test_synonyms_merge_additively():
    print("synonym override is ADDITIVE — widens matching, never repoints an existing field:")
    HP.set_profile("us", overrides={
        "pit_synonyms": {"node": ["dropped structure"]},   # a McHenry-style bare structure label
        "pipe_synonyms": {"link": ["pipe"]},               # the bare PIPE header US base omits
    })
    pit = HP.map_columns(["Dropped Structure", "Rim Elevation", "Invert Elevation"],
                         "manhole_schedule")
    check("new node synonym maps", pit.get("node") == 0)
    # the base US synonyms still work (nothing was removed)
    pit2 = HP.map_columns(["Structure No", "Rim Elevation", "Invert Elevation"], "manhole_schedule")
    check("base 'Structure No' still maps to node", pit2.get("node") == 0)
    pipe = HP.map_columns(["Pipe", "Length", "Slope"], "pipeline_schedule")
    check("bare 'Pipe' now maps to link", pipe.get("link") == 0)
    HP.set_profile("uk")


def test_id_grammar_replace():
    print("id-grammar override replaces the regex (dotted/lettered ids McHenry uses):")
    HP.set_profile("us", overrides={
        "node_id_re": r"^(?:EX-)?(?:ST|SW|CB)-[A-Z]?\.?\d+$",
        "link_id_re": r"^(?:EX-)?(?:P)-[A-Z]?\.?\d+$",
    })
    nre = HP.id_regex("manhole_schedule")
    check("'ST-A.01' matches", bool(nre.match("ST-A.01")))
    check("'SW-512' matches", bool(nre.match("SW-512")))
    lre = HP.id_regex("pipeline_schedule")
    check("'P-A.01' matches", bool(lre.match("P-A.01")))
    HP.set_profile("uk")


def test_base_profiles_not_mutated():
    print("derive() never mutates the shared base profile (isolation):")
    us = HP.PROFILES["us"]
    before_node = dict(us.pit_synonyms["node"] and {"n": list(us.pit_synonyms["node"])})
    n_before = len(us.pit_synonyms["node"])
    us.derive({"pit_synonyms": {"node": ["a brand new synonym"]}})
    check("base node synonyms unchanged after derive",
          len(us.pit_synonyms["node"]) == n_before)
    check("base has no override attached", us.overrides is None)
    _ = before_node  # (structure captured for debugging only)


def test_fingerprint_changes_with_override():
    print("an override changes the extraction fingerprint (gate acceptance cannot carry across):")
    HP.set_profile("us")
    base_hash, _ = PI._config_hash(profile_meta=PI._profile_fingerprint(),
                                   page_scope={"mode": "full", "requested_pages_1indexed": None})
    HP.set_profile("us", overrides={"node_id_re": r"^ST-.*$"})
    tuned_hash, payload = PI._config_hash(profile_meta=PI._profile_fingerprint(),
                                          page_scope={"mode": "full", "requested_pages_1indexed": None})
    check("tuned run has a DIFFERENT fingerprint than untuned", base_hash != tuned_hash)
    check("fingerprint payload records the override",
          payload["profile"]["override"] == {"node_id_re": r"^ST-.*$"})
    # a DIFFERENT override must not collide with this one
    HP.set_profile("us", overrides={"node_id_re": r"^SW-.*$"})
    other_hash, _ = PI._config_hash(profile_meta=PI._profile_fingerprint(),
                                    page_scope={"mode": "full", "requested_pages_1indexed": None})
    check("two different overrides have different fingerprints", other_hash != tuned_hash)
    HP.set_profile("uk")


def test_override_loader():
    print("--profile-override loader: JSON string / @file, rejects malformed + non-object:")
    check("None -> None", PI._load_override(None) is None)
    check("JSON string parses", PI._load_override('{"node_id_re": "^X$"}') == {"node_id_re": "^X$"})
    check("malformed JSON rejected", _raises(lambda: PI._load_override("{not json")))
    check("non-object rejected", _raises(lambda: PI._load_override("[1,2,3]")))
    p = os.path.join(HERE, "_tmp_override.json")
    with open(p, "w", encoding="utf-8") as f:
        f.write('{"link_id_re": "^P-.*$"}')
    try:
        check("@file parses", PI._load_override("@" + p) == {"link_id_re": "^P-.*$"})
    finally:
        os.remove(p)


def test_combined_cell_and_table_strategies_pass_through():
    print("combined-cell rule + table strategies flow through derive to the active profile:")
    rule = {"columns": ["us_node"], "pattern": r"(?P<node>\S+)\s+IE=(?P<invert>-?\d+\.\d+)"}
    HP.set_profile("us", overrides={
        "combined_cell": rule,
        "table_strategies": [{"vertical_strategy": "lines"}],
    })
    check("combined_cell present on active profile", HP.ACTIVE.combined_cell == rule)
    check("table strategy overridden",
          HP.ACTIVE.table_strategies == [{"vertical_strategy": "lines"}])
    # unit factors untouched by these overrides
    check("US length factor intact", HP.ACTIVE.length_factor == 0.3048)
    HP.set_profile("uk")


def test_uk_canary_unaffected_by_mechanism():
    print("with NO override, profiles are byte-identical to before (UK/US regression guard):")
    HP.set_profile("uk")
    check("uk active is the base object (no derive)", HP.ACTIVE is HP.PROFILES["uk"])
    HP.set_profile("us")
    check("us active is the base object (no derive)", HP.ACTIVE is HP.PROFILES["us"])
    HP.set_profile("uk")


if __name__ == "__main__":
    test_forbidden_keys_refused()
    test_unit_conversion_unreachable()
    test_synonyms_merge_additively()
    test_id_grammar_replace()
    test_base_profiles_not_mutated()
    test_fingerprint_changes_with_override()
    test_override_loader()
    test_combined_cell_and_table_strategies_pass_through()
    test_uk_canary_unaffected_by_mechanism()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
