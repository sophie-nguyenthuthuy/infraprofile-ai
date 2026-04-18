"""Excel parser with auto-detection for point-based and segment-based formats.

Supported formats:
 1. POINT-BASED: each row = one station with ground/design elev (standard template)
 2. SEGMENT-BASED: each row = pipe segment (start_node, end_node, length, d1, d2, ...)
    Detected from real-world Vietnamese engineering files like TD_Tuyến_1.xls
"""
import pandas as pd
import numpy as np
import re

ALIGNMENT_COLS = {
    "station": ["station", "ly_trinh", "lý trình", "chainage", "cộng dồn", "cong_don", "cumulative"],
    "x": ["x", "toa_do_x", "tọa độ x"],
    "y": ["y", "toa_do_y", "tọa độ y"],
    "ground_elev": ["ground_elev", "cao_do_mat_dat", "cao độ mặt đất", "ground", "mặt đất tự nhiên"],
    "design_elev": ["design_elev", "cao_do_thiet_ke", "cao độ thiết kế", "design", "mặt đất thiết kế"],
    "foundation_depth": ["foundation_depth", "do_sau_mong", "độ sâu móng"],
    "groundwater_depth": ["groundwater_depth", "muc_nuoc_ngam", "mực nước ngầm"],
    "frost_depth": ["frost_depth", "do_sau_bang", "độ sâu băng"],
    "soil_thickness": ["soil_thickness", "chieu_day_dat", "chiều dày đất"],
    "note": ["note", "ghi_chu", "ghi chú"],
}

SEGMENT_COLS = {
    # Node identifiers
    "node_start": ["đầu", "from", "từ", "điểm đầu", "start", "node_start"],
    "node_end":   ["cuối", "to", "đến", "điểm cuối", "end", "node_end"],
    # Length of segment
    "length":     ["chiều dài", "chieu dai", "length", "đoạn"],
    # Cumulative chainage (station at end of segment)
    "cumulative": ["cộng dồn", "cong don", "cumulative", "lý trình", "ly trinh", "chainage"],
    # Pipe diameter
    "diameter":   ["đường kính", "duong kinh", "diameter", "d (m)", "d(m)", "dn", "d"],
    # Invert elevations
    "invert_start": ["đáy đầu", "day dau", "cao độ đáy đầu", "invert_start", "đáy ống đầu"],
    "invert_end":   ["đáy cuối", "day cuoi", "cao độ đáy cuối", "invert_end", "đáy ống cuối"],
    # Surface elevations
    "ground":     ["mặt đất", "mat dat", "tự nhiên", "ground"],
    "design":     ["thiết kế", "thiet ke", "hoàn thiện", "design"],
}


def station_to_meters(val):
    """Convert '0+020' or '0+020.50' or numeric to float meters."""
    if pd.isna(val):
        return None
    s = str(val).strip()
    m = re.match(r"(\d+)\+(\d+\.?\d*)", s)
    if m:
        return float(m.group(1)) * 1000 + float(m.group(2))
    try:
        return float(s)
    except Exception:
        return None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).strip().lower())


def find_col(df, aliases):
    norm_aliases = [_norm(a) for a in aliases]
    for c in df.columns:
        nc = _norm(c)
        for na in norm_aliases:
            if nc == na or (len(na) > 3 and na in nc):
                return c
    return None


def _safe_float(v):
    try:
        if pd.isna(v):
            return None
        f = float(v)
        return f if not (np.isnan(f) or np.isinf(f)) else None
    except Exception:
        return None


def parse_alignment_sheet(df):
    """Point-based parser: each row = one station."""
    col_map = {}
    for field, aliases in ALIGNMENT_COLS.items():
        c = find_col(df, aliases)
        if c is not None:
            col_map[field] = c

    if "station" not in col_map:
        raise ValueError("Không tìm thấy cột lý trình (station) trong sheet alignment")
    if "ground_elev" not in col_map and "design_elev" not in col_map:
        raise ValueError("Cần ít nhất 1 cột cao độ (ground_elev hoặc design_elev)")

    rows = []
    for _, r in df.iterrows():
        st = station_to_meters(r[col_map["station"]])
        if st is None:
            continue
        row = {"station": st, "station_label": str(r[col_map["station"]]).strip()}
        for field in ["x", "y", "ground_elev", "design_elev", "foundation_depth",
                      "groundwater_depth", "frost_depth", "soil_thickness"]:
            row[field] = _safe_float(r[col_map[field]]) if field in col_map else None
        note = str(r[col_map["note"]]).strip() if "note" in col_map else ""
        row["note"] = note
        u = note.upper()
        row["is_break"] = "BREAK" in u or "HO GA" in u or "HỐ GA" in u
        rows.append(row)

    rows.sort(key=lambda x: x["station"])
    return rows


def _detect_segment_format(df) -> float:
    """Score how likely this sheet is in segment-based format (0..1)."""
    if df.empty or len(df) < 2:
        return 0.0

    # Try with first row as header
    score = 0.0
    hits = 0
    required_any = ["length", "cumulative", "invert_start", "invert_end", "diameter"]
    for k in required_any:
        if find_col(df, SEGMENT_COLS[k]) is not None:
            hits += 1
    if hits >= 2:
        score += 0.4 + 0.15 * min(hits, 4)

    # Heuristic: look for "x.y → x.y+1" style node labels
    first_col_vals = df.iloc[:min(10, len(df)), 0].astype(str).tolist()
    node_like = sum(1 for v in first_col_vals
                    if re.match(r"^[A-Z0-9]+\.?\d*$", v.strip()))
    if node_like >= 3:
        score += 0.25

    # Numeric density in middle columns
    if len(df.columns) >= 5:
        numeric_cols = sum(1 for c in df.columns if pd.api.types.is_numeric_dtype(df[c]))
        if numeric_cols >= 4:
            score += 0.15

    return min(score, 1.0)


def parse_segment_sheet(df):
    """Segment-based parser: each row = pipe segment. Convert to point-based."""
    cm = {}
    for field, aliases in SEGMENT_COLS.items():
        c = find_col(df, aliases)
        if c is not None:
            cm[field] = c

    has_cumulative = "cumulative" in cm
    has_length = "length" in cm
    if not (has_cumulative or has_length):
        raise ValueError("Sheet segment cần cột 'chiều dài' hoặc 'lý trình cộng dồn'")

    points = []
    structures = []
    current_station = 0.0
    prev_cum = 0.0

    for idx, r in df.iterrows():
        # Station at end of this segment
        if has_cumulative:
            st_end = _safe_float(r[cm["cumulative"]])
            if st_end is None:
                continue
        else:
            seg_len = _safe_float(r[cm["length"]])
            if seg_len is None:
                continue
            st_end = prev_cum + seg_len

        seg_len = st_end - prev_cum

        ground = _safe_float(r[cm["ground"]]) if "ground" in cm else None
        design = _safe_float(r[cm["design"]]) if "design" in cm else None
        inv_s  = _safe_float(r[cm["invert_start"]]) if "invert_start" in cm else None
        inv_e  = _safe_float(r[cm["invert_end"]])   if "invert_end" in cm else None
        diam   = _safe_float(r[cm["diameter"]]) if "diameter" in cm else None
        node_s = str(r[cm["node_start"]]).strip() if "node_start" in cm else f"N{idx}"
        node_e = str(r[cm["node_end"]]).strip() if "node_end" in cm else f"N{idx+1}"

        # Design elevation = pipe crown = invert + diameter (approx)
        design_from_invert_s = (inv_s + (diam or 0)) if inv_s is not None else None
        design_from_invert_e = (inv_e + (diam or 0)) if inv_e is not None else None

        # First row: add start point
        if not points:
            points.append({
                "station": round(prev_cum, 3),
                "station_label": node_s,
                "ground_elev": ground,
                "design_elev": design if design is not None else design_from_invert_s,
                "invert_elev": inv_s,
                "note": f"HOGA {node_s}",
                "is_break": True,
            })
            if inv_s is not None:
                structures.append({
                    "id": node_s, "type": "MANHOLE",
                    "station": round(prev_cum, 3),
                    "top_elev": ground, "invert_elev": inv_s,
                    "diameter": None, "width": None, "height": None,
                    "note": "",
                })

        # End point of segment
        points.append({
            "station": round(st_end, 3),
            "station_label": node_e,
            "ground_elev": ground,  # segment-level ground — same for both ends in many VN templates
            "design_elev": design if design is not None else design_from_invert_e,
            "invert_elev": inv_e,
            "note": f"HOGA {node_e}",
            "is_break": True,
        })
        if inv_e is not None:
            structures.append({
                "id": node_e, "type": "MANHOLE",
                "station": round(st_end, 3),
                "top_elev": ground, "invert_elev": inv_e,
                "diameter": None, "width": None, "height": None,
                "note": f"D={diam}" if diam else "",
            })

        prev_cum = st_end

    # Dedup structures by station
    seen_st = {}
    for s in structures:
        k = round(s["station"], 1)
        if k not in seen_st:
            seen_st[k] = s

    # Fill x/y/gw/fd with None
    for p in points:
        for f in ["x", "y", "foundation_depth", "groundwater_depth", "frost_depth", "soil_thickness"]:
            p.setdefault(f, None)

    return {
        "alignment": points,
        "structures": list(seen_st.values()),
    }


def parse_structures_sheet(df):
    structs = []
    for _, r in df.iterrows():
        try:
            structs.append({
                "id": str(r.get("id", r.iloc[0])),
                "type": str(r.get("type", r.iloc[1]) if len(r) > 1 else "MANHOLE"),
                "station": station_to_meters(r.get("station", r.iloc[2]) if len(r) > 2 else None),
                "top_elev": _safe_float(r.get("top_elev")),
                "invert_elev": _safe_float(r.get("invert_elev")),
                "diameter": _safe_float(r.get("diameter")),
                "width": _safe_float(r.get("width")),
                "height": _safe_float(r.get("height")),
                "note": str(r.get("note", "")),
            })
        except Exception:
            continue
    return [s for s in structs if s["station"] is not None]


def parse_crossings_sheet(df):
    crossings = []
    for _, r in df.iterrows():
        try:
            crossings.append({
                "id": str(r.iloc[0]),
                "type": str(r.iloc[1]) if len(r) > 1 else "OTHER",
                "station": station_to_meters(r.iloc[2] if len(r) > 2 else None),
                "top_elev": _safe_float(r.iloc[3] if len(r) > 3 else None),
                "bottom_elev": _safe_float(r.iloc[4] if len(r) > 4 else None),
                "owner": str(r.iloc[5]) if len(r) > 5 else "",
                "note": str(r.iloc[6]) if len(r) > 6 else "",
            })
        except Exception:
            continue
    return [c for c in crossings if c["station"] is not None]


def parse_settings_sheet(df):
    settings = {
        "horizontal_scale": 1000,
        "vertical_scale": 100,
        "template_name": "drainage_standard",
        "interpolation_step_m": 5,
        "slope_unit": "permille",
        "interpolation_method": "linear",
    }
    try:
        for _, r in df.iterrows():
            k = str(r.iloc[0]).strip().lower()
            v = r.iloc[1] if len(r) > 1 else None
            if k in settings and v is not None and str(v).strip() not in ("nan", ""):
                try:
                    settings[k] = float(v) if k in ("horizontal_scale", "vertical_scale", "interpolation_step_m") else str(v)
                except Exception:
                    pass
    except Exception:
        pass
    return settings


def _try_read_with_header(path, sheet_name, max_header_search=10):
    """Read sheet trying multiple header rows — returns (df, segment_score).
    Real Vietnamese Excel files often have title rows before the header.
    """
    best = (None, 0.0, 0)
    for header_row in range(max_header_search):
        try:
            df = pd.read_excel(path, sheet_name=sheet_name, header=header_row)
            if df.empty or len(df.columns) < 3:
                continue
            # Drop entirely empty rows
            df = df.dropna(how="all")
            if df.empty:
                continue
            seg_score = _detect_segment_format(df)
            if seg_score > best[1] + 0.05:
                best = (df, seg_score, header_row)
        except Exception:
            continue
    return best  # (df, score, header_row)


def parse_excel(path):
    xf = pd.ExcelFile(path)
    sheets = {s.lower().strip(): s for s in xf.sheet_names}

    result = {"alignment": [], "structures": [], "crossings": [], "settings": {}, "_meta": {}}

    # Priority: a sheet called "v" (clean data in VN templates), else first match
    akey = next((k for k in sheets if k in ("v", "data", "sheet1")), None)
    if not akey:
        akey = next((k for k in sheets if "align" in k or "tuyen" in k or "solieu" in k), None)
    if not akey:
        akey = list(sheets.keys())[0]

    # Auto-detect best header row + format
    df_a, seg_score, header_row = _try_read_with_header(path, sheets[akey])
    if df_a is None:
        # Fallback to header=0
        df_a = pd.read_excel(path, sheet_name=sheets[akey], header=0)
        seg_score = _detect_segment_format(df_a)

    if seg_score >= 0.5:
        # Segment-based format (e.g. TD_Tuyến_1.xls)
        seg_result = parse_segment_sheet(df_a)
        result["alignment"] = seg_result["alignment"]
        result["structures"] = seg_result["structures"]
        result["_meta"]["format"] = "segment-based"
        result["_meta"]["segment_confidence"] = round(seg_score, 2)
        result["_meta"]["header_row"] = header_row
    else:
        result["alignment"] = parse_alignment_sheet(df_a)
        result["_meta"]["format"] = "point-based"
        result["_meta"]["header_row"] = header_row

    result["_meta"]["source_sheet"] = sheets[akey]

    # Structures (if separate sheet exists and we haven't populated from segments)
    skey = next((k for k in sheets if "struct" in k or "cau_kien" in k or "hoga" in k or k == "sheet2"), None)
    if skey and not result["structures"]:
        try:
            df_s = pd.read_excel(path, sheet_name=sheets[skey], header=0)
            result["structures"] = parse_structures_sheet(df_s)
        except Exception:
            pass

    # Crossings
    ckey = next((k for k in sheets if "cross" in k or "giao_cat" in k or k == "sheet3"), None)
    if ckey:
        try:
            df_c = pd.read_excel(path, sheet_name=sheets[ckey], header=0)
            result["crossings"] = parse_crossings_sheet(df_c)
        except Exception:
            pass

    # Settings
    stkey = next((k for k in sheets if "setting" in k or "config" in k or "nhap" in k or k == "sheet4"), None)
    if stkey:
        try:
            df_st = pd.read_excel(path, sheet_name=sheets[stkey], header=None)
            result["settings"] = parse_settings_sheet(df_st)
        except Exception:
            result["settings"] = parse_settings_sheet(pd.DataFrame())
    else:
        result["settings"] = parse_settings_sheet(pd.DataFrame())

    return result
