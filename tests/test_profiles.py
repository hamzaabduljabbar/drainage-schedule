"""Locale-profile tests (US profile foundation). UK must be identity; US converts
feet/inches/percent to the canonical metric internals, and maps US vocabulary/ids."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import header_profiles as HP  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _close(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def test_uk_is_identity():
    print("UK profile: canonical_value is identity (values already metric / slope_1x):")
    HP.set_profile("uk")
    check("level unchanged", _close(HP.canonical_value("il_m", 250.75), 250.75))
    check("diameter unchanged", _close(HP.canonical_value("dia_mm", 150.0), 150.0))
    check("slope_1x unchanged (already a 1:X denominator)",
          _close(HP.canonical_value("slope_1x", 60.0), 60.0))
    check("None passes through", HP.canonical_value("il_m", None) is None)


def test_us_unit_conversion():
    print("US profile: feet->m, inches->mm, percent->slope_1x:")
    HP.set_profile("us")
    check("100 ft invert -> 30.48 m", _close(HP.canonical_value("il_m", 100.0), 30.48))
    check("250 ft rim -> 76.2 m", _close(HP.canonical_value("cl_m", 250.0), 76.2))
    check("12 in pipe -> 304.8 mm", _close(HP.canonical_value("dia_mm", 12.0), 304.8))
    check("length 40 ft -> 12.192 m", _close(HP.canonical_value("length_m", 40.0), 12.192))
    check("0.5% slope -> 1:200 (slope_1x 200)", _close(HP.canonical_value("slope_1x", 0.5), 200.0))
    check("1.0% slope -> 1:100", _close(HP.canonical_value("slope_1x", 1.0), 100.0))
    check("0% slope refused (no fabricated value)", HP.canonical_value("slope_1x", 0.0) is None)
    HP.set_profile("uk")   # restore isolation


def test_us_vocabulary_and_ids():
    print("US profile: rim/invert/structure headers + US id patterns map correctly:")
    HP.set_profile("us")
    pit = HP.map_columns(["Structure No", "Rim Elevation", "Invert Elevation", "Depth"],
                         "manhole_schedule")
    check("'Structure No' -> node", pit.get("node") == 0)
    check("'Rim Elevation' -> cover", pit.get("cl_m") == 1)
    check("'Invert Elevation' -> invert", pit.get("il_m") == 2)
    pipe = HP.map_columns(["Pipe No", "Length", "Slope", "Pipe Size"], "pipeline_schedule")
    check("'Pipe No' -> link", pipe.get("link") == 0)
    check("'Slope' -> slope_1x", pipe.get("slope_1x") == 2)
    check("'Pipe Size' -> dia", pipe.get("dia_mm") == 3)
    nre = HP.id_regex("manhole_schedule")
    check("US structure ids match (MH-1, CB-3, STM-12)",
          all(nre.match(x) for x in ("MH-1", "CB-3", "STM-12", "S-4")))
    lre = HP.id_regex("pipeline_schedule")
    check("US pipe ids match (P-1, L-12)", all(lre.match(x) for x in ("P-1", "L-12", "PIPE-3")))
    check("US structure schedule classified from title", HP.classify(
        ["Structure No", "Rim Elevation", "Invert Elevation"], "STORM STRUCTURE SCHEDULE")
        == "manhole_schedule")
    check("sanitary title -> foul network", HP.network_from_title("SANITARY SEWER SCHEDULE") == "foul")
    check("storm title -> surface network", HP.network_from_title("STORM DRAIN SCHEDULE") == "surface")
    HP.set_profile("uk")


def test_profile_selection_guardrails():
    print("profile selection is explicit + validated:")
    check("default active is uk", HP.set_profile("uk").name == "uk")
    check("us selectable", HP.set_profile("us").name == "us")
    bad = False
    try:
        HP.set_profile("france")
    except ValueError:
        bad = True
    check("unknown profile rejected", bad)
    HP.set_profile("uk")
    check("uk id regex still matches UK ids (PN1.0 / S1)",
          bool(HP.id_regex("pipeline_schedule").match("PN1.0"))
          and bool(HP.id_regex("manhole_schedule").match("S1")))


def test_us_network_classification():
    print("US network classification is phrase-ordered + conflict-aware (review finding 3):")
    HP.set_profile("us")
    check("'storm sewer' -> surface (NOT foul)",
          HP.network_from_title("PROPOSED STORM SEWER STRUCTURE SCHEDULE") == "surface")
    check("'sanitary sewer' -> foul",
          HP.network_from_title("SANITARY SEWER SCHEDULE") == "foul")
    check("'storm drain' -> surface", HP.network_from_title("STORM DRAIN SCHEDULE") == "surface")
    check("'stormwater' -> surface", HP.network_from_title("STORMWATER SCHEDULE") == "surface")
    check("mixed sanitary+storm -> None (ambiguous, withheld)",
          HP.network_from_title("SANITARY AND STORM SEWER SCHEDULE") is None)
    check("no network keyword -> None", HP.network_from_title("STRUCTURE SCHEDULE") is None)
    HP.set_profile("uk")
    check("UK 'foul' -> foul", HP.network_from_title("Foul Water Manhole Schedule") == "foul")
    check("UK 'surface' -> surface",
          HP.network_from_title("Surface Water Manhole Schedule") == "surface")


def test_config_fingerprint_identifies_profile_and_scope():
    print("ingest config fingerprint identifies profile + page scope (review finding 2):")
    import phase1_ingest as PI
    HP.set_profile("uk")
    uk_hash, uk_payload = PI._config_hash(profile_meta=PI._profile_fingerprint(),
                                          page_scope={"mode": "full", "requested_pages_1indexed": None})
    HP.set_profile("us")
    us_hash, us_payload = PI._config_hash(profile_meta=PI._profile_fingerprint(),
                                          page_scope={"mode": "full", "requested_pages_1indexed": None})
    check("UK and US runs have DIFFERENT config fingerprints", uk_hash != us_hash)
    check("payload names the active profile (us)", us_payload["profile"]["name"] == "us")
    check("payload carries US table settings (lines_strict)",
          us_payload["profile"]["table_settings"].get("vertical_strategy") == "lines_strict")
    # changing page scope alone must change the fingerprint
    us_scoped, _ = PI._config_hash(profile_meta=PI._profile_fingerprint(),
                                   page_scope={"mode": "scoped", "requested_pages_1indexed": [4, 5]})
    check("changing page scope changes the fingerprint", us_scoped != us_hash)
    HP.set_profile("uk")


def test_page_filter_validation():
    print("--pages validation rejects invalid scopes (review finding 4):")
    import phase1_ingest as PI

    def rejects(spec):
        try:
            PI._parse_pages(spec); return False
        except ValueError:
            return True
    check("page 0 rejected (1-indexed)", rejects("0"))
    check("negative page rejected", rejects("-3"))
    check("descending range rejected", rejects("6-4"))
    check("malformed range rejected", rejects("4-"))
    check("non-integer rejected", rejects("4,x"))
    check("valid scope parses to 0-indexed set", PI._parse_pages("4,5") == {3, 4})
    check("valid range parses inclusive", PI._parse_pages("4-6") == {3, 4, 5})
    check("None (no filter) -> None", PI._parse_pages(None) is None)


if __name__ == "__main__":
    test_uk_is_identity()
    test_us_unit_conversion()
    test_us_vocabulary_and_ids()
    test_profile_selection_guardrails()
    test_us_network_classification()
    test_config_fingerprint_identifies_profile_and_scope()
    test_page_filter_validation()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
