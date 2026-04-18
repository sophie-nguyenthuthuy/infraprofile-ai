import numpy as np
from scipy.interpolate import CubicSpline
from typing import List, Dict, Any

def interpolate_linear(stations, values, new_stations):
    return list(np.interp(new_stations, stations, values))

def interpolate_spline(stations, values, new_stations):
    if len(stations) < 3:
        return interpolate_linear(stations, values, new_stations)
    try:
        cs = CubicSpline(stations, values, bc_type='natural')
        return [float(v) for v in cs(new_stations)]
    except:
        return interpolate_linear(stations, values, new_stations)

def detect_slopes(stations, elevations, unit="permille"):
    segments = []
    for i in range(1, len(stations)):
        dL = stations[i] - stations[i-1]
        dH = elevations[i] - elevations[i-1]
        if dL <= 0:
            continue
        slope_fraction = dH / dL
        if unit == "permille":
            slope_val = round(slope_fraction * 1000, 2)
            slope_str = f"{slope_val}‰"
        else:
            slope_val = round(slope_fraction * 100, 3)
            slope_str = f"{slope_val}%"
        segments.append({
            "from_station": stations[i-1],
            "to_station": stations[i],
            "length": round(dL, 3),
            "delta_h": round(dH, 3),
            "slope_value": slope_val,
            "slope_str": slope_str,
            "slope_unit": unit,
            "mid_station": round((stations[i-1] + stations[i]) / 2, 3),
            "warning": abs(slope_fraction) > 0.1 or (i > 1 and _is_abrupt_change(segments, slope_fraction)),
        })
    return segments

def _is_abrupt_change(segments, new_slope):
    if not segments:
        return False
    prev = segments[-1]["slope_value"] / (1000 if "‰" in segments[-1]["slope_str"] else 100)
    return abs(new_slope - prev) > 0.05

def build_profile(data: Dict) -> Dict:
    alignment = data["alignment"]
    structures = data.get("structures", [])
    crossings = data.get("crossings", [])
    settings = data.get("settings", {})
    method = settings.get("interpolation_method", "linear")
    step = float(settings.get("interpolation_step_m", 5))
    slope_unit = settings.get("slope_unit", "permille")

    if not alignment:
        raise ValueError("Không có dữ liệu alignment")

    # Extract raw arrays
    raw_stations = [r["station"] for r in alignment]
    def extract(field):
        vals = [r.get(field) for r in alignment]
        return vals

    raw_ground   = extract("ground_elev")
    raw_design   = extract("design_elev")
    raw_gw       = extract("groundwater_depth")
    raw_fd       = extract("foundation_depth")
    break_flags  = [r.get("is_break", False) for r in alignment]

    # Split into break segments, interpolate within each
    break_indices = [i for i, f in enumerate(break_flags) if f]
    break_indices = sorted(set([0] + break_indices + [len(raw_stations)-1]))

    all_pts = []
    seg_start = 0
    for bi in break_indices[1:]:
        seg_end = bi + 1
        seg_stations = raw_stations[seg_start:seg_end]
        if len(seg_stations) < 1:
            seg_start = bi
            continue
        _add_segment(all_pts, seg_stations, raw_ground, raw_design, raw_gw, raw_fd,
                     seg_start, seg_end, step, method)
        seg_start = bi

    # If no breaks, process all
    if not all_pts:
        _add_segment(all_pts, raw_stations, raw_ground, raw_design, raw_gw, raw_fd,
                     0, len(raw_stations), step, method)

    # Deduplicate and sort
    seen = set()
    unique_pts = []
    for p in sorted(all_pts, key=lambda x: x["station"]):
        k = round(p["station"], 3)
        if k not in seen:
            seen.add(k)
            unique_pts.append(p)

    final_stations = [p["station"] for p in unique_pts]
    final_design   = [p.get("design_elev") for p in unique_pts]
    
    # Slope on design line (fallback to ground)
    slope_elev = [p.get("design_elev") or p.get("ground_elev") for p in unique_pts]
    valid_pairs = [(s, e) for s, e in zip(final_stations, slope_elev) if e is not None]
    slopes = []
    if len(valid_pairs) >= 2:
        vs, ve = zip(*valid_pairs)
        slopes = detect_slopes(list(vs), list(ve), slope_unit)

    # Cover depth (ground - design)
    for p in unique_pts:
        g = p.get("ground_elev")
        d = p.get("design_elev")
        if g is not None and d is not None:
            p["cover_depth"] = round(g - d, 3)
        else:
            p["cover_depth"] = None

    # Summary stats
    ground_vals = [p["ground_elev"] for p in unique_pts if p.get("ground_elev") is not None]
    design_vals = [p["design_elev"] for p in unique_pts if p.get("design_elev") is not None]
    total_len = max(final_stations) - min(final_stations) if final_stations else 0

    return {
        "points": unique_pts,
        "slopes": slopes,
        "structures": structures,
        "crossings": crossings,
        "stats": {
            "total_length": round(total_len, 2),
            "point_count": len(unique_pts),
            "ground_min": round(min(ground_vals), 3) if ground_vals else None,
            "ground_max": round(max(ground_vals), 3) if ground_vals else None,
            "design_min": round(min(design_vals), 3) if design_vals else None,
            "design_max": round(max(design_vals), 3) if design_vals else None,
            "slope_count": len(slopes),
        },
        "settings": settings,
    }

def _add_segment(out, all_stations, raw_ground, raw_design, raw_gw, raw_fd,
                 seg_start, seg_end, step, method):
    seg_st = all_stations[seg_start:seg_end]
    if len(seg_st) < 2:
        # Single point - just add it
        i = seg_start
        out.append(_make_point(all_stations[i], raw_ground[i], raw_design[i], raw_gw[i], raw_fd[i]))
        return

    seg_g  = raw_ground[seg_start:seg_end]
    seg_d  = raw_design[seg_start:seg_end]
    seg_gw = raw_gw[seg_start:seg_end]
    seg_fd = raw_fd[seg_start:seg_end]

    start, end = seg_st[0], seg_st[-1]
    new_stations = list(np.arange(start, end + step/2, step))
    if end not in new_stations:
        new_stations.append(end)
    new_stations = sorted(set(new_stations + seg_st))

    interp = interpolate_spline if method == "spline" else interpolate_linear

    def interp_field(vals):
        valid = [(s, v) for s, v in zip(seg_st, vals) if v is not None]
        if not valid:
            return {s: None for s in new_stations}
        vs, vv = zip(*valid)
        if len(vs) < 2:
            return {s: vv[0] for s in new_stations}
        res = interp(list(vs), list(vv), new_stations)
        return {s: round(r, 4) for s, r in zip(new_stations, res)}

    g_map  = interp_field(seg_g)
    d_map  = interp_field(seg_d)
    gw_map = interp_field(seg_gw)
    fd_map = interp_field(seg_fd)

    for s in sorted(new_stations):
        out.append(_make_point(s, g_map.get(s), d_map.get(s), gw_map.get(s), fd_map.get(s)))

def _make_point(station, ground, design, gw_depth, fd_depth):
    p = {
        "station": round(float(station), 3),
        "station_label": _fmt_station(float(station)),
        "ground_elev": round(float(ground), 4) if ground is not None else None,
        "design_elev": round(float(design), 4) if design is not None else None,
    }
    if ground is not None and gw_depth is not None:
        p["groundwater_elev"] = round(float(ground) - float(gw_depth), 4)
    else:
        p["groundwater_elev"] = None
    if design is not None and fd_depth is not None:
        p["foundation_elev"] = round(float(design) - float(fd_depth), 4)
    else:
        p["foundation_elev"] = None
    return p

def _fmt_station(m):
    km = int(m // 1000)
    rem = m - km * 1000
    return f"{km}+{rem:06.2f}".rstrip("0").rstrip(".")
