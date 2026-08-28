"""US-4 display tests: P5 converts canonical internals (metres / mm / slope_1x) back to the
active profile's print units and labels. UK is identity; US -> feet / inches / percent with US
labels (Structure, Rim/Invert elevation, sanitary/storm).

Run: python tests/test_us_display.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import header_profiles as HP  # noqa: E402
import phase5_schedule as P5  # noqa: E402

_fail = 0
FT = 0.3048


def check(name, cond):
    global _fail
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        _fail += 1


def _close(a, b, tol=1e-3):
    return a is not None and abs(a - b) <= tol


def test_uk_display_is_identity():
    print("UK display: canonical values/labels pass through unchanged:")
    d = P5._Display(HP.UK)
    check("level identity", d.level(84.46) == 84.46)
    check("dia identity", d.dia(150.0) == 150.0)
    check("gradient 1:X unchanged", d.gradient_from_slope1x(200.0) == 200.0)
    check("units are m / mm", d.len_unit == "m" and d.dia_unit == "mm")
    check("cover label 'Cover level'", d.cover_label == "Cover level")
    check("network label unchanged", d.net("foul") == "foul")


def test_us_display_converts():
    print("US display: metres->feet, mm->inches, slope_1x->percent, US labels:")
    d = P5._Display(HP.US)
    check("227.762 m -> 747.25 ft", _close(d.level(747.25 * FT), 747.25, 0.01))
    check("304.8 mm -> 12 in", _close(d.dia(304.8), 12.0, 0.01))
    check("slope_1x 200 -> 0.5 %", _close(d.gradient_from_slope1x(200.0), 0.5))
    check("grade_ratio 0.005 -> 0.5 %", _close(d.gradient_from_grade(0.005), 0.5))
    check("units are ft / in", d.len_unit == "ft" and d.dia_unit == "in")
    check("cover label 'Rim elevation'", d.cover_label == "Rim elevation")
    check("invert label 'Invert elevation'", d.invert_label == "Invert elevation")
    check("structure label 'Structure'", d.structure_label == "Structure")
    check("gradient header '(%)'", d.grad_header == "Gradient (%)")
    check("network surface -> storm", d.net("surface") == "storm")
    check("network foul -> sanitary", d.net("foul") == "sanitary")


def test_disp_scalar_dispatch():
    print("_disp_scalar routes by field class under the active profile:")
    P5.DISP = P5._Display(HP.US)
    check("cl_m routed as level (ft)", _close(P5._disp_scalar("cl_m", 747.25 * FT), 747.25, 0.01))
    check("dia_mm routed as dia (in)", _close(P5._disp_scalar("dia_mm", 304.8), 12.0, 0.01))
    check("slope_1x routed to percent", _close(P5._disp_scalar("slope_1x", 200.0), 0.5))
    check("None passes through", P5._disp_scalar("cl_m", None) is None)
    P5.DISP = P5._Display(HP.UK)   # restore default
    check("UK cl_m identity after restore", P5._disp_scalar("cl_m", 84.46) == 84.46)


def test_profile_name_reader():
    print("_active_profile_name reads the ingest-recorded profile:")
    import sqlite3
    import phase1_ingest as PI
    db = os.path.join(ROOT, "out", "_disp_ev.db")
    for suf in ("", "-journal"):
        try: os.remove(db + suf)
        except OSError: pass
    conn = PI.init_db(db)
    conn.execute("INSERT INTO run_meta(key,value) VALUES('config','{\"profile\":{\"name\":\"us\"}}')")
    conn.commit()
    check("reads 'us' from run_meta config", P5._active_profile_name(conn) == "us")
    # a recognised legacy config (phase < 0.3.0, no profile) still resolves to uk
    conn.execute("UPDATE run_meta SET value='{\"phase1\":\"phase1-0.2.0\"}' WHERE key='config'")
    conn.commit()
    check("recognised legacy config -> 'uk'", P5._active_profile_name(conn) == "uk")
    # an ambiguous present-but-versionless config fails closed (delegated to the shared reader)
    conn.execute("UPDATE run_meta SET value='{}' WHERE key='config'")
    conn.commit()
    import evidence_gate as _G
    raised = False
    try:
        P5._active_profile_name(conn)
    except _G.EvidenceProfileError:
        raised = True
    check("ambiguous versionless config -> RAISE (fail closed)", raised)
    conn.close()


if __name__ == "__main__":
    test_uk_display_is_identity()
    test_us_display_converts()
    test_disp_scalar_dispatch()
    test_profile_name_reader()
    print(f"\nRESULT: {'PASS' if _fail == 0 else 'FAIL'} ({_fail} failed)")
    sys.exit(1 if _fail else 0)
