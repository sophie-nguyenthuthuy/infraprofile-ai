"""Auto-design: synthesize a design invert line from ground + constraints.

Problem: given the natural ground line and a target cover depth, produce a
design invert line that:
  - stays at least `min_cover` below ground (prefers `target_cover`)
  - respects min/max slope between stations
  - respects max cover (avoid impossibly deep excavation)

Approach: a simple forward sweep.
  1. Seed d[0] = ground[0] - target_cover
  2. For each station i, start with candidate = d[i-1] + slope_preferred * L
     where slope_preferred leans on target_cover (tries to follow ground)
  3. Clamp the new elevation so that:
       ground[i] - max_cover <= d[i] <= ground[i] - min_cover
     and slope in [min_slope, max_slope]
  4. Post-pass: smooth via simple forward pass re-respecting constraints.

The output is slightly conservative — it aims to produce a valid starter design
that engineers can hand-tune. It is NOT an optimizer.
"""
from typing import List, Dict, Any
import math


def auto_design_invert(
    profile: Dict[str, Any],
    target_cover_m: float = 1.5,
    min_cover_m: float = 0.7,
    max_cover_m: float = 6.0,
    min_slope_permille: float = 3.0,
    max_slope_permille: float = 50.0,
    flow_direction: str = "forward",  # or "reverse"
) -> Dict[str, Any]:
    """Compute a design invert series from ground elevations + constraints.

    Returns {
        points: [{station, ground_elev, design_elev, cover_depth}],
        slopes: [{from_station, to_station, length, slope_value, slope_unit}],
        diagnostics: {adjusted_points, infeasible_segments, target_cover, ...}
    }
    """
    pts = profile.get("points") or []
    if not pts:
        raise ValueError("Profile không có điểm")

    # Extract ground series
    rows = []
    for p in pts:
        g = p.get("ground_elev")
        if g is None:
            continue
        rows.append({
            "station": float(p["station"]),
            "station_label": p.get("station_label"),
            "ground_elev": float(g),
            "orig_design": p.get("design_elev"),
        })
    if len(rows) < 2:
        raise ValueError("Cần ít nhất 2 điểm có cao độ đất tự nhiên")

    rows.sort(key=lambda r: r["station"])
    if flow_direction == "reverse":
        rows = list(reversed(rows))

    s_min = min_slope_permille / 1000.0
    s_max = max_slope_permille / 1000.0

    diagnostics = {
        "adjusted_points": 0,
        "infeasible_segments": [],
        "target_cover_m": target_cover_m,
        "min_cover_m": min_cover_m,
        "max_cover_m": max_cover_m,
        "min_slope_permille": min_slope_permille,
        "max_slope_permille": max_slope_permille,
        "flow_direction": flow_direction,
    }

    # Seed: first point tries target cover, clamped by max cover
    g0 = rows[0]["ground_elev"]
    rows[0]["design_elev"] = g0 - min(max(target_cover_m, min_cover_m), max_cover_m)

    for i in range(1, len(rows)):
        prev, cur = rows[i - 1], rows[i]
        L = abs(cur["station"] - prev["station"])
        if L <= 0:
            cur["design_elev"] = prev["design_elev"]
            continue

        # Preferred design keeps target cover below ground
        preferred = cur["ground_elev"] - target_cover_m
        # Slope constraints (flow downhill => design drops as we move forward)
        d_drop_min = s_min * L
        d_drop_max = s_max * L
        # Valid design band from slope
        d_from_slope_hi = prev["design_elev"] - d_drop_min  # shallowest legal drop
        d_from_slope_lo = prev["design_elev"] - d_drop_max  # steepest legal drop

        # Valid design band from cover
        d_from_cover_hi = cur["ground_elev"] - min_cover_m
        d_from_cover_lo = cur["ground_elev"] - max_cover_m

        # Intersect
        lo = max(d_from_slope_lo, d_from_cover_lo)
        hi = min(d_from_slope_hi, d_from_cover_hi)

        if lo > hi:
            # Infeasible at this point — pick the least-bad compromise:
            # prefer to respect cover (safety) over slope (can re-slope later)
            chosen = max(d_from_cover_lo, min(preferred, d_from_cover_hi))
            diagnostics["infeasible_segments"].append({
                "from_station": prev["station"],
                "to_station": cur["station"],
                "length": L,
                "slope_band": [d_from_slope_lo, d_from_slope_hi],
                "cover_band": [d_from_cover_lo, d_from_cover_hi],
                "chosen": chosen,
                "reason": "Không có giao giữa ràng buộc độ dốc và chiều sâu",
            })
            cur["design_elev"] = chosen
            diagnostics["adjusted_points"] += 1
        else:
            # Clamp preferred to valid band
            chosen = max(lo, min(preferred, hi))
            if abs(chosen - preferred) > 1e-6:
                diagnostics["adjusted_points"] += 1
            cur["design_elev"] = chosen

    if flow_direction == "reverse":
        rows = list(reversed(rows))

    # Build output points (preserve station_label)
    out_pts = []
    for r in rows:
        d = r["design_elev"]
        g = r["ground_elev"]
        out_pts.append({
            "station": r["station"],
            "station_label": r["station_label"],
            "ground_elev": round(g, 3),
            "design_elev": round(d, 3),
            "cover_depth": round(g - d, 3),
        })

    # Build slope segments
    out_slopes = []
    for i in range(len(out_pts) - 1):
        a, b = out_pts[i], out_pts[i + 1]
        L = abs(b["station"] - a["station"])
        if L <= 0:
            continue
        dh = b["design_elev"] - a["design_elev"]
        slope_permille = -dh / L * 1000  # positive = downhill in direction of travel
        out_slopes.append({
            "from_station": a["station"],
            "to_station": b["station"],
            "length": round(L, 3),
            "slope_value": round(slope_permille, 2),
            "slope_str": f"{slope_permille:.2f}‰",
            "slope_unit": "permille",
            "mid_station": (a["station"] + b["station"]) / 2,
            "delta_h": round(dh, 3),
            "warning": abs(slope_permille / 1000) > 0.05,
        })

    # Stats
    covers = [p["cover_depth"] for p in out_pts]
    slopes_v = [abs(s["slope_value"]) for s in out_slopes]
    stats = {
        "point_count": len(out_pts),
        "total_length": round(out_pts[-1]["station"] - out_pts[0]["station"], 3),
        "ground_min": round(min(p["ground_elev"] for p in out_pts), 3),
        "ground_max": round(max(p["ground_elev"] for p in out_pts), 3),
        "design_min": round(min(p["design_elev"] for p in out_pts), 3),
        "design_max": round(max(p["design_elev"] for p in out_pts), 3),
        "cover_min": round(min(covers), 3) if covers else 0,
        "cover_max": round(max(covers), 3) if covers else 0,
        "cover_avg": round(sum(covers) / len(covers), 3) if covers else 0,
        "slope_min_permille": round(min(slopes_v), 2) if slopes_v else 0,
        "slope_max_permille": round(max(slopes_v), 2) if slopes_v else 0,
    }

    # Merge onto original profile: update design_elev on existing points, keep structures/crossings
    updated_profile = dict(profile)
    new_points = []
    design_by_st = {round(p["station"], 3): p["design_elev"] for p in out_pts}
    cover_by_st = {round(p["station"], 3): p["cover_depth"] for p in out_pts}
    for p in pts:
        np = dict(p)
        key = round(float(p["station"]), 3)
        if key in design_by_st:
            np["design_elev"] = design_by_st[key]
            np["cover_depth"] = cover_by_st[key]
        new_points.append(np)
    updated_profile["points"] = new_points
    updated_profile["slopes"] = out_slopes
    existing_stats = dict(updated_profile.get("stats", {}))
    existing_stats.update({
        "design_min": stats["design_min"],
        "design_max": stats["design_max"],
    })
    updated_profile["stats"] = existing_stats

    return {
        "profile": updated_profile,
        "design_points": out_pts,
        "slopes": out_slopes,
        "stats": stats,
        "diagnostics": diagnostics,
    }
