"""Manhole placement advisor.

Given a profile, suggest manhole stations following TCVN 7957:2023 rules:
  - At every slope change (break in gradient)
  - At minimum spacing per pipe diameter (default 40m for small pipes)
  - At every pipe junction / direction change (assumed present as structures)
  - At endpoints (start + end)

Returns a list of suggested stations with reasons. Engineers can apply all,
apply selected, or dismiss.
"""
from typing import List, Dict, Any


MAX_SPACING_BY_DIAMETER_M = {
    # pipe diameter (mm) → max spacing (m), per TCVN 7957:2023 Table 6
    0:    40,
    400:  50,
    700:  75,
    1000: 100,
    1500: 150,
}

SLOPE_BREAK_THRESHOLD_PERMILLE = 5.0  # ‰ — break below this is not "significant"


def _max_spacing(diameter_mm: float) -> float:
    d = int(diameter_mm or 0)
    for limit in sorted(MAX_SPACING_BY_DIAMETER_M.keys(), reverse=True):
        if d >= limit:
            return MAX_SPACING_BY_DIAMETER_M[limit]
    return 40.0


def advise_manholes(
    profile: Dict[str, Any],
    pipe_diameter_mm: float = 500,
    slope_break_threshold_permille: float = SLOPE_BREAK_THRESHOLD_PERMILLE,
    max_spacing_override_m: float = None,
) -> Dict[str, Any]:
    pts = profile.get("points") or []
    slopes = profile.get("slopes") or []
    structs = profile.get("structures") or []
    if len(pts) < 2:
        return {"suggestions": [], "stats": {}, "existing_manholes": []}

    max_spacing = max_spacing_override_m or _max_spacing(pipe_diameter_mm)

    existing_stations = []
    for s in structs:
        t = str(s.get("type", "")).upper()
        if "MANHOLE" in t or "HỐ" in t or t == "MH":
            st = s.get("station")
            if st is not None:
                existing_stations.append(float(st))

    suggestions: List[Dict[str, Any]] = []
    seen = set()

    def add(station, reason, priority):
        key = round(float(station), 2)
        if key in seen:
            return
        if any(abs(key - e) < 0.5 for e in existing_stations):
            return
        seen.add(key)
        suggestions.append({
            "station": key,
            "reason": reason,
            "priority": priority,
        })

    add(pts[0]["station"], "Điểm đầu tuyến", "high")
    add(pts[-1]["station"], "Điểm cuối tuyến", "high")

    for i in range(1, len(slopes)):
        a, b = slopes[i - 1], slopes[i]
        d = abs((b.get("slope_value") or 0) - (a.get("slope_value") or 0))
        if d >= slope_break_threshold_permille:
            st = b.get("from_station")
            if st is not None:
                add(st, f"Đổi độ dốc {a.get('slope_value',0):.1f}‰ → {b.get('slope_value',0):.1f}‰ (Δ={d:.1f}‰)", "high")

    total_len = pts[-1]["station"] - pts[0]["station"]
    if total_len > 0:
        n_spaced = int(total_len // max_spacing)
        for k in range(1, n_spaced + 1):
            st = pts[0]["station"] + k * max_spacing
            if st < pts[-1]["station"] - 0.5:
                add(st, f"Khoảng cách tối đa {max_spacing:.0f}m (D{int(pipe_diameter_mm)})", "medium")

    suggestions.sort(key=lambda s: s["station"])

    return {
        "suggestions": suggestions,
        "existing_manholes": sorted(existing_stations),
        "stats": {
            "total_length_m": round(total_len, 2),
            "max_spacing_m": max_spacing,
            "pipe_diameter_mm": pipe_diameter_mm,
            "existing_count": len(existing_stations),
            "suggested_count": len(suggestions),
            "slope_break_threshold_permille": slope_break_threshold_permille,
        },
    }
