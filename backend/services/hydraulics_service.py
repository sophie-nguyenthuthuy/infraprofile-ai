"""Manning hydraulics for circular pipes.

Per TCVN 7957:2023 / TCVN 4513:1988:
  - Self-cleaning velocity v ≥ 0.7 m/s
  - Max fill ratio h/D ≤ 0.75 (for gravity sewer)
  - Max velocity v ≤ 4.0 m/s (PVC/HDPE), ≤ 8.0 m/s (concrete)

Uses Manning's equation:
  Q = (1/n) * A * R^(2/3) * S^(1/2)

For partial-full circular pipe with fill angle θ (radians):
  A = (D²/8) * (θ - sin θ)        # flow area
  P = (D/2) * θ                   # wetted perimeter
  R = A / P                       # hydraulic radius
  h = (D/2) * (1 - cos(θ/2))      # flow depth
"""
from math import sqrt, sin, cos, pi, acos
from typing import List, Dict, Any, Optional


# Default Manning roughness coefficient (s·m^(-1/3))
DEFAULT_N = {
    "concrete":  0.013,
    "pvc":       0.010,
    "hdpe":      0.009,
    "cast_iron": 0.012,
    "ductile":   0.011,
    "steel":     0.011,
    "brick":     0.016,
}

# Self-cleaning velocity threshold per pipe type (m/s)
V_MIN_SELFCLEAN = 0.7
# Max safe velocity by material (m/s)
V_MAX_BY_MATERIAL = {
    "concrete":  4.0,
    "pvc":       4.0,
    "hdpe":      4.0,
    "cast_iron": 6.0,
    "ductile":   6.0,
    "steel":     8.0,
    "brick":     3.0,
}
# Max fill ratio h/D for gravity sewer
FILL_MAX = 0.75


def manning_full_pipe(diameter_m: float, slope: float, n: float) -> Dict[str, float]:
    """Flow characteristics when pipe is running full (h/D = 1.0)."""
    if diameter_m <= 0 or slope <= 0 or n <= 0:
        return {"Q_full": 0.0, "v_full": 0.0, "A_full": 0.0}
    D = diameter_m
    A = pi * D * D / 4.0
    P = pi * D
    R = A / P  # = D/4 for full circle
    v = (1.0 / n) * (R ** (2 / 3)) * (slope ** 0.5)
    Q = v * A
    return {"Q_full": Q, "v_full": v, "A_full": A}


def manning_partial(diameter_m: float, slope: float, n: float, Q_target: float) -> Dict[str, float]:
    """Solve for flow depth given target flow Q using bisection on fill angle θ."""
    D = diameter_m
    if D <= 0 or slope <= 0 or n <= 0:
        return {"h": 0.0, "h_over_D": 0.0, "v": 0.0, "A": 0.0, "theta": 0.0}

    def Q_at_theta(theta: float) -> float:
        if theta <= 0:
            return 0.0
        A = (D * D / 8.0) * (theta - sin(theta))
        P = (D / 2.0) * theta
        if P <= 0:
            return 0.0
        R = A / P
        v = (1.0 / n) * (R ** (2 / 3)) * (slope ** 0.5)
        return v * A

    # Bisection on θ ∈ (0, 2π)
    lo, hi = 1e-4, 2 * pi - 1e-4
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if Q_at_theta(mid) < Q_target:
            lo = mid
        else:
            hi = mid
    theta = (lo + hi) / 2.0
    A = (D * D / 8.0) * (theta - sin(theta))
    P = (D / 2.0) * theta
    R = A / P if P > 0 else 0
    v = (1.0 / n) * (R ** (2 / 3)) * (slope ** 0.5)
    h = (D / 2.0) * (1 - cos(theta / 2.0))
    return {
        "h": h,
        "h_over_D": h / D,
        "v": v,
        "A": A,
        "theta": theta,
    }


def compute_hydraulics(
    profile: Dict[str, Any],
    pipe_diameter_mm: float = 500,
    material: str = "concrete",
    manning_n: Optional[float] = None,
    design_flow_lps: Optional[float] = None,
    design_flow_mode: str = "full",  # "full" (run pipe full) or "target" (use design_flow_lps)
) -> Dict[str, Any]:
    """Compute hydraulics for every slope segment in the profile.

    Returns per-segment Q_full, v_full, h/D for design flow, and a summary with
    pass/warn/fail flags per TCVN checks.
    """
    slopes = profile.get("slopes", [])
    if not slopes:
        return {"segments": [], "summary": _empty_summary(), "params": {}}

    n = float(manning_n) if manning_n is not None else DEFAULT_N.get(material, 0.013)
    D = float(pipe_diameter_mm) / 1000.0
    v_max = V_MAX_BY_MATERIAL.get(material, 4.0)

    segments = []
    for seg in slopes:
        # slope_value is in ‰ or %, convert to dimensionless fraction
        unit = seg.get("slope_unit", "permille")
        raw = seg.get("slope_value", 0)
        if unit == "permille":
            S = abs(raw) / 1000.0
        else:
            S = abs(raw) / 100.0
        # Direction of flow — negative slopes mean flow is downhill (normal); treat abs for capacity
        if S <= 0:
            # Flat or adverse — skip capacity calc, flag issue
            segments.append({
                "from_station": seg["from_station"],
                "to_station": seg["to_station"],
                "length": seg["length"],
                "slope": raw,
                "slope_unit": unit,
                "Q_full_lps": 0.0,
                "v_full": 0.0,
                "h_over_D": None,
                "v_actual": 0.0,
                "status": "fail",
                "issues": ["Độ dốc = 0 — không tự chảy được"],
            })
            continue

        full = manning_full_pipe(D, S, n)
        Q_full_lps = full["Q_full"] * 1000  # m³/s → L/s
        v_full = full["v_full"]

        # Actual flow for h/D calculation
        if design_flow_mode == "target" and design_flow_lps:
            Q_target = float(design_flow_lps) / 1000.0
            part = manning_partial(D, S, n, Q_target)
            h_over_D = part["h_over_D"]
            v_actual = part["v"]
        else:
            # Capacity mode: report full-pipe values; h/D is not meaningful here
            h_over_D = None
            v_actual = v_full

        issues = []
        status = "pass"
        if v_full < V_MIN_SELFCLEAN:
            issues.append(f"v = {v_full:.2f} m/s < 0.7 m/s (không tự làm sạch)")
            status = "fail"
        if v_full > v_max:
            issues.append(f"v = {v_full:.2f} m/s > {v_max} m/s (vượt ngưỡng {material})")
            status = "fail"
        if h_over_D is not None and h_over_D > FILL_MAX:
            issues.append(f"h/D = {h_over_D:.2f} > 0.75 (quá đầy)")
            if status == "pass":
                status = "warn"

        segments.append({
            "from_station": seg["from_station"],
            "to_station": seg["to_station"],
            "length": seg["length"],
            "slope": raw,
            "slope_unit": unit,
            "Q_full_lps": round(Q_full_lps, 2),
            "v_full": round(v_full, 3),
            "h_over_D": round(h_over_D, 3) if h_over_D is not None else None,
            "v_actual": round(v_actual, 3),
            "status": status,
            "issues": issues,
        })

    # Summary
    pass_n = sum(1 for s in segments if s["status"] == "pass")
    warn_n = sum(1 for s in segments if s["status"] == "warn")
    fail_n = sum(1 for s in segments if s["status"] == "fail")
    v_values = [s["v_full"] for s in segments if s["v_full"] > 0]
    q_values = [s["Q_full_lps"] for s in segments if s["Q_full_lps"] > 0]

    summary = {
        "pass": pass_n,
        "warn": warn_n,
        "fail": fail_n,
        "total": len(segments),
        "v_min": round(min(v_values), 3) if v_values else 0,
        "v_max": round(max(v_values), 3) if v_values else 0,
        "v_avg": round(sum(v_values) / len(v_values), 3) if v_values else 0,
        "Q_avg_lps": round(sum(q_values) / len(q_values), 2) if q_values else 0,
        "Q_max_lps": round(max(q_values), 2) if q_values else 0,
    }

    return {
        "segments": segments,
        "summary": summary,
        "params": {
            "pipe_diameter_mm": pipe_diameter_mm,
            "material": material,
            "manning_n": n,
            "v_min_required": V_MIN_SELFCLEAN,
            "v_max_allowed": v_max,
            "h_over_D_max": FILL_MAX,
            "design_flow_mode": design_flow_mode,
            "design_flow_lps": design_flow_lps,
        },
    }


def _empty_summary():
    return {"pass": 0, "warn": 0, "fail": 0, "total": 0,
            "v_min": 0, "v_max": 0, "v_avg": 0, "Q_avg_lps": 0, "Q_max_lps": 0}
