"""P4.0 — canonical slope/level units and the derivation relation.

Fixes the v1 plan's unit bug: the evidence stores `slope_1x` (the 1:X denominator),
NOT a percentage. Copeland `slope_1x = 20.7` means 1:20.7 ≈ 4.83%, not 20.7%.

Canonical internal representation is `grade_ratio` (dimensionless = fall/length).
The pipe geometric relation ties three quantities:

    fall        = il_us - il_ds          (m, > 0 for downstream flow)
    grade_ratio = fall / length          (dimensionless)
    => length   = fall / grade_ratio
    => fall     = grade_ratio * length

Recovering an invert additionally needs the OTHER invert (fall = il_us - il_ds).
So a value is derivable only from THREE independent inputs, never two.

Every function is total and validates its inputs; ambiguous/degenerate cases return
None with a reason rather than a wrong number.
"""

import math

FORMULA_VERSION = "units-1.0.1"


def _finite(*vals):
    """True only if every value is a finite real number (rejects NaN/inf/non-numeric)."""
    for v in vals:
        if v is None or not isinstance(v, (int, float)) or not math.isfinite(v):
            return False
    return True


# ---- representation conversions (all reversible, documented) ----
def slope_1x_to_ratio(slope_1x):
    """1:X denominator -> grade_ratio. slope_1x must be finite and > 0."""
    if not _finite(slope_1x) or slope_1x <= 0:
        return None
    return 1.0 / slope_1x


def ratio_to_slope_1x(grade_ratio):
    if not _finite(grade_ratio) or grade_ratio <= 0:
        return None
    return 1.0 / grade_ratio


def ratio_to_percent(grade_ratio):
    if not _finite(grade_ratio) or grade_ratio < 0:
        return None
    return 100.0 * grade_ratio


def percent_to_ratio(grade_percent):
    if not _finite(grade_percent) or grade_percent < 0:
        return None
    return grade_percent / 100.0


# ---- the four derivations (each needs 3 inputs, validated) ----
def derive_ds_invert(il_us, length, grade_ratio):
    """il_ds = il_us - grade_ratio*length. Needs upstream invert, length, slope."""
    if not _finite(il_us, length, grade_ratio) or length <= 0 or grade_ratio <= 0:
        return None
    return round(il_us - grade_ratio * length, 3)


def derive_us_invert(il_ds, length, grade_ratio):
    """il_us = il_ds + grade_ratio*length."""
    if not _finite(il_ds, length, grade_ratio) or length <= 0 or grade_ratio <= 0:
        return None
    return round(il_ds + grade_ratio * length, 3)


def derive_grade_ratio(il_us, il_ds, length):
    """grade_ratio = (il_us - il_ds)/length. Rejects zero/negative fall or length."""
    if not _finite(il_us, il_ds, length) or length <= 0:
        return None
    fall = il_us - il_ds
    if fall <= 0:            # zero or backfall — not a valid downstream grade
        return None
    return round(fall / length, 6)


def derive_length(il_us, il_ds, grade_ratio):
    """length = (il_us - il_ds)/grade_ratio."""
    if not _finite(il_us, il_ds, grade_ratio) or grade_ratio <= 0:
        return None
    fall = il_us - il_ds
    if fall <= 0:
        return None
    return round(fall / grade_ratio, 3)


# ---- depth semantics: never assume; the reference must be named ----
DEPTH_REFERENCES = ("invert", "soffit", "base")


def derive_depth(cover_level, reference_level, reference_kind):
    """depth = cover_level - reference_level. reference_kind names WHAT reference
    (invert/soffit/base) so a generic depth_m is never fabricated."""
    if reference_kind not in DEPTH_REFERENCES:
        return None
    if not _finite(cover_level, reference_level):
        return None
    d = cover_level - reference_level
    if d <= 0:
        return None
    return round(d, 3)
