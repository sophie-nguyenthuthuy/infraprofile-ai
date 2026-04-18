"""Rainfall → design flow → pipe sizing (rational method).

Rational method:    Q = C · i · A  (metric form: Q in L/s when A in ha, i in mm/hr, C dimensionless)
  Q [L/s] = 2.78 · C · i · A
  Q [m³/s] = Q[L/s] / 1000

Pipe sizing (Manning full flow, inverted):
  Q = (1/n) · A · R^(2/3) · S^(1/2)
For circular pipe running full:
  A = π D²/4     R = D/4
  Q = (π D² / (4·n)) · (D/4)^(2/3) · S^(1/2)
  => D = ((Q · n · 4^(5/3)) / (π · S^(1/2)))^(3/8)
"""
from typing import Dict, Any
import math


STANDARD_DIAMETERS_MM = [200, 300, 400, 500, 600, 700, 800, 1000, 1200, 1500, 2000]


def rational_flow(
    runoff_coefficient: float,
    rainfall_intensity_mm_per_hr: float,
    catchment_area_ha: float,
) -> Dict[str, float]:
    q_l_s = 2.78 * runoff_coefficient * rainfall_intensity_mm_per_hr * catchment_area_ha
    return {
        "Q_L_s": round(q_l_s, 2),
        "Q_m3_s": round(q_l_s / 1000.0, 4),
    }


def size_pipe_from_flow(
    q_m3_s: float,
    slope_permille: float,
    manning_n: float = 0.013,
    fill_ratio_max: float = 0.75,
) -> Dict[str, Any]:
    """Return required diameter for given Q + slope.

    Sizes the pipe so that the design flow occupies ≤ fill_ratio_max of diameter
    (TCVN 7957 recommends h/D ≤ 0.75 for non-pressure sewers).
    """
    if q_m3_s <= 0 or slope_permille <= 0:
        raise ValueError("Q and slope must be positive")

    s = slope_permille / 1000.0
    q_full_required = q_m3_s / _fill_capacity_ratio(fill_ratio_max)

    d_continuous = ((q_full_required * manning_n * (4 ** (5.0 / 3.0))) /
                    (math.pi * math.sqrt(s))) ** (3.0 / 8.0)
    d_cont_mm = d_continuous * 1000.0

    picked = next((d for d in STANDARD_DIAMETERS_MM if d >= d_cont_mm), STANDARD_DIAMETERS_MM[-1])
    d_pick_m = picked / 1000.0

    q_full_pick = (math.pi * d_pick_m ** 2 / 4.0) * (d_pick_m / 4.0) ** (2.0 / 3.0) * math.sqrt(s) / manning_n
    v_full_pick = q_full_pick / (math.pi * d_pick_m ** 2 / 4.0)

    fill_actual = _fill_ratio_from_q(q_m3_s, q_full_pick)
    ok_velocity = 0.7 <= v_full_pick <= 4.0
    ok_fill = fill_actual <= fill_ratio_max

    return {
        "required_diameter_continuous_mm": round(d_cont_mm, 1),
        "recommended_diameter_mm": picked,
        "Q_design_m3_s": round(q_m3_s, 4),
        "Q_full_capacity_m3_s": round(q_full_pick, 4),
        "velocity_full_m_s": round(v_full_pick, 3),
        "fill_ratio_actual": round(fill_actual, 3),
        "slope_permille": slope_permille,
        "manning_n": manning_n,
        "check_velocity": ok_velocity,
        "check_fill": ok_fill,
        "notes": _sizing_notes(ok_velocity, ok_fill, v_full_pick, fill_actual),
    }


def _fill_capacity_ratio(fill_ratio: float) -> float:
    """Ratio of actual flow to Q_full when running at fill_ratio (Camp/Manning partial-full)."""
    if fill_ratio <= 0:
        return 0.0
    if fill_ratio >= 1.0:
        return 1.0
    theta = 2.0 * math.acos(1.0 - 2.0 * fill_ratio)
    A_ratio = (theta - math.sin(theta)) / (2.0 * math.pi)
    P_ratio = theta / (2.0 * math.pi)
    if P_ratio <= 0:
        return 0.0
    R_ratio = A_ratio / P_ratio
    return A_ratio * (R_ratio ** (2.0 / 3.0))


def _fill_ratio_from_q(q: float, q_full: float) -> float:
    """Invert Camp's curve: find h/D such that Q(h)/Q_full equals given ratio."""
    if q_full <= 0:
        return 0.0
    target = min(q / q_full, 1.0)
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2.0
        if _fill_capacity_ratio(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _sizing_notes(ok_v, ok_f, v, f):
    msgs = []
    if not ok_v:
        if v < 0.7:
            msgs.append(f"Vận tốc {v:.2f} m/s < 0.7 m/s — có nguy cơ lắng cặn")
        else:
            msgs.append(f"Vận tốc {v:.2f} m/s > 4.0 m/s — mài mòn đường ống")
    if not ok_f:
        msgs.append(f"h/D = {f:.2f} > 0.75 — quá tải theo TCVN 7957")
    if not msgs:
        msgs.append("Đạt TCVN 7957: vận tốc và độ đầy trong ngưỡng cho phép")
    return msgs


def size_for_catchment(
    runoff_coefficient: float,
    rainfall_intensity_mm_per_hr: float,
    catchment_area_ha: float,
    slope_permille: float,
    manning_n: float = 0.013,
    fill_ratio_max: float = 0.75,
) -> Dict[str, Any]:
    flow = rational_flow(runoff_coefficient, rainfall_intensity_mm_per_hr, catchment_area_ha)
    sizing = size_pipe_from_flow(flow["Q_m3_s"], slope_permille, manning_n, fill_ratio_max)
    return {
        "flow": flow,
        "sizing": sizing,
        "inputs": {
            "runoff_coefficient": runoff_coefficient,
            "rainfall_intensity_mm_per_hr": rainfall_intensity_mm_per_hr,
            "catchment_area_ha": catchment_area_ha,
            "slope_permille": slope_permille,
            "manning_n": manning_n,
            "fill_ratio_max": fill_ratio_max,
        },
    }
