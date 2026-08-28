"""P4.0 slope-units + derivation tests (fixes the v1 math bug).

Verifies: slope_1x is a 1:X denominator (not %), the four derivations are mutually
consistent on real Copeland values, and degenerate/adversarial inputs return None.

Run: python tests/test_units.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import units as U  # noqa: E402

_fail = 0


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def approx(a, b, tol=1e-3):
    return a is not None and b is not None and abs(a - b) <= tol


def test_representation():
    print("slope representation (1:X is NOT percent):")
    # Copeland PN1.000: slope_1x = 20.7
    r = U.slope_1x_to_ratio(20.7)
    check("slope_1x 20.7 -> ratio ~0.0483", approx(r, 0.048309, 1e-5))
    check("... -> ~4.83% (NOT 20.7%)", approx(U.ratio_to_percent(r), 4.83, 0.02))
    check("round-trip ratio -> slope_1x", approx(U.ratio_to_slope_1x(r), 20.7, 1e-6))
    check("percent<->ratio round trip", approx(U.percent_to_ratio(U.ratio_to_percent(r)), r, 1e-9))
    check("slope_1x <= 0 -> None", U.slope_1x_to_ratio(0) is None and U.slope_1x_to_ratio(-5) is None)
    inf = float("inf"); nan = float("nan")
    check("NaN/inf conversions -> None",
          U.slope_1x_to_ratio(nan) is None and U.ratio_to_slope_1x(inf) is None
          and U.ratio_to_percent(inf) is None and U.percent_to_ratio(nan) is None)
    check("negative ratio/percent -> None",
          U.ratio_to_percent(-0.1) is None and U.percent_to_ratio(-5) is None)
    check("string input -> None", U.slope_1x_to_ratio("20.7") is None)


def test_four_derivations():
    print("four derivations, mutually consistent (Copeland PN1.000):")
    # us=82.800, ds=81.495, length=27.000, slope_1x=20.7
    il_us, il_ds, length, slope_1x = 82.800, 81.495, 27.000, 20.7
    gr = U.slope_1x_to_ratio(slope_1x)
    # note: printed values are rounded, so allow a small tolerance vs the exact tie
    check("derive_grade_ratio from inverts+length ~ 1:20.7",
          approx(U.ratio_to_slope_1x(U.derive_grade_ratio(il_us, il_ds, length)), 20.69, 0.2))
    check("derive_ds_invert from us+length+slope ~ 81.495",
          approx(U.derive_ds_invert(il_us, length, gr), il_ds, 0.01))
    check("derive_us_invert from ds+length+slope ~ 82.800",
          approx(U.derive_us_invert(il_ds, length, gr), il_us, 0.01))
    check("derive_length from inverts+slope ~ 27.0",
          approx(U.derive_length(il_us, il_ds, gr), length, 0.3))


def test_adversarial():
    print("degenerate / adversarial inputs -> None (never a wrong number):")
    check("zero fall -> no grade", U.derive_grade_ratio(80.0, 80.0, 27.0) is None)
    check("backfall -> no grade", U.derive_grade_ratio(80.0, 80.5, 27.0) is None)
    check("zero length -> no grade", U.derive_grade_ratio(82.8, 81.5, 0) is None)
    check("negative length -> no grade", U.derive_grade_ratio(82.8, 81.5, -3) is None)
    check("missing input -> None", U.derive_ds_invert(None, 27.0, 0.05) is None)
    check("zero slope ratio -> None", U.derive_length(82.8, 81.5, 0) is None)
    check("only two inputs cannot solve (grade needs 3)", U.derive_grade_ratio(82.8, None, 27.0) is None)


def test_depth_semantics():
    print("depth requires a named reference (no generic CL - IL):")
    check("depth_to_invert ok", approx(U.derive_depth(84.460, 82.800, "invert"), 1.660))
    check("unknown reference kind -> None", U.derive_depth(84.460, 82.800, "guess") is None)
    check("negative depth -> None", U.derive_depth(80.0, 81.0, "invert") is None)


if __name__ == "__main__":
    test_representation()
    test_four_derivations()
    test_adversarial()
    test_depth_semantics()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
