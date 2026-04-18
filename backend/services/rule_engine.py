"""
Rule Engine – InfraProfile AI Phase 4
Technical validation according to Vietnamese standards (TCVN/QCVN).

Checks:
  - TCVN 7957:2023  Thoát nước – mạng lưới và công trình bên ngoài
  - TCVN 4513:1988  Cấp nước nội thất
  - TCVN 4054:2005  Đường ô tô – yêu cầu thiết kế
  - General engineering rules for slopes, cover depth, structure conflicts
"""

from typing import List, Dict, Any, Optional
import math


# ── SEVERITY LEVELS ──────────────────────────────────────────────────────────
CRITICAL = "critical"   # blocks export
WARNING  = "warning"    # shown in UI, export allowed
INFO     = "info"       # informational


# ══════════════════════════════════════════════════════════════════════════════
# STANDARDS DEFINITIONS
# ══════════════════════════════════════════════════════════════════════════════

STANDARDS = {
    "drainage_standard": {
        "name": "TCVN 7957:2023 – Thoát nước",
        "min_cover_m":          0.70,   # minimum cover depth
        "max_cover_m":          6.00,
        "min_slope_permille":   2.0,    # i_min for gravity drainage
        "max_slope_permille":   100.0,
        "abrupt_slope_delta":   20.0,   # permille change triggering warning
        "min_manhole_spacing_m":10.0,
        "max_manhole_spacing_m":50.0,
        "gw_clearance_m":       0.30,   # pipe must be this far above GW
        "frost_clearance_m":    0.30,
        "max_design_above_ground": 0.0, # design must not be above ground
    },
    "water_supply": {
        "name": "TCVN 4513:1988 – Cấp nước",
        "min_cover_m":          0.80,
        "max_cover_m":          5.00,
        "min_slope_permille":   None,   # pressure pipe – slope not critical
        "max_slope_permille":   None,
        "abrupt_slope_delta":   None,
        "min_manhole_spacing_m":None,
        "max_manhole_spacing_m":None,
        "gw_clearance_m":       0.50,
        "frost_clearance_m":    0.50,
        "max_design_above_ground": 0.0,
    },
    "road": {
        "name": "TCVN 4054:2005 – Đường ô tô",
        "min_cover_m":          None,
        "max_cover_m":          None,
        "min_slope_permille":   None,
        "max_slope_permille":   None,
        "min_slope_percent":    0.3,    # road uses percent
        "max_slope_percent":    8.0,    # max longitudinal slope (flat terrain)
        "abrupt_slope_delta":   2.0,    # percent change
        "min_manhole_spacing_m":None,
        "max_manhole_spacing_m":None,
        "gw_clearance_m":       0.50,
        "frost_clearance_m":    0.60,
        "max_design_above_ground": 2.0, # embankment allowed
    },
}


# ══════════════════════════════════════════════════════════════════════════════
# MAIN VALIDATOR
# ══════════════════════════════════════════════════════════════════════════════

def validate_profile(profile: Dict, settings: Dict = None) -> Dict:
    """
    Run all rule checks on a profile and return structured results.

    Returns {
        issues: [{severity, code, message, station, value, limit, fix}],
        summary: {critical:n, warning:n, info:n, total:n},
        standard: str,
        passed: bool,
    }
    """
    tmpl = (settings or {}).get("template_name", "drainage_standard")
    std  = STANDARDS.get(tmpl, STANDARDS["drainage_standard"])
    pts  = profile.get("points", [])
    slopes    = profile.get("slopes", [])
    structs   = profile.get("structures", [])
    crossings = profile.get("crossings", [])

    issues = []

    # ── DATA QUALITY ──────────────────────────────────────────────────────────
    issues += _check_data_quality(pts)

    # ── COVER DEPTH ───────────────────────────────────────────────────────────
    if std.get("min_cover_m") is not None:
        issues += _check_cover_depth(pts, std["min_cover_m"], std.get("max_cover_m", 999))

    # ── DESIGN vs GROUND ──────────────────────────────────────────────────────
    max_above = std.get("max_design_above_ground", 0.0)
    issues += _check_design_above_ground(pts, max_above)

    # ── GROUNDWATER CLEARANCE ─────────────────────────────────────────────────
    if std.get("gw_clearance_m") is not None:
        issues += _check_gw_clearance(pts, std["gw_clearance_m"])

    # ── FROST CLEARANCE ───────────────────────────────────────────────────────
    issues += _check_frost(pts, std.get("frost_clearance_m", 0))

    # ── SLOPE RULES ───────────────────────────────────────────────────────────
    slope_unit = (settings or {}).get("slope_unit", "permille")
    if tmpl == "road":
        issues += _check_slopes_percent(slopes, std)
    else:
        if std.get("min_slope_permille") is not None:
            issues += _check_slopes_permille(slopes, std)

    # ── STRUCTURE RULES ───────────────────────────────────────────────────────
    issues += _check_structure_elevations(structs)
    issues += _check_manhole_spacing(structs, std)
    issues += _check_structure_conflicts(structs, crossings)

    # ── CROSSING CONFLICTS ────────────────────────────────────────────────────
    issues += _check_crossing_conflicts(pts, crossings)

    # ── STATION CONTINUITY ───────────────────────────────────────────────────
    issues += _check_station_continuity(pts)

    # ── SUMMARY ───────────────────────────────────────────────────────────────
    counts = {CRITICAL:0, WARNING:0, INFO:0}
    for iss in issues:
        counts[iss["severity"]] = counts.get(iss["severity"],0) + 1

    return {
        "issues":  issues,
        "summary": {**counts, "total": len(issues)},
        "standard": std["name"],
        "passed":  counts[CRITICAL] == 0,
    }


# ══════════════════════════════════════════════════════════════════════════════
# INDIVIDUAL CHECK FUNCTIONS
# ══════════════════════════════════════════════════════════════════════════════

def _check_data_quality(pts: List[Dict]) -> List[Dict]:
    issues = []
    if not pts:
        return [_iss(CRITICAL, "NO_DATA", "Không có điểm profile", None, None, None,
                     "Upload dữ liệu Excel hoặc DXF")]
    # Station monotonicity
    for i in range(1, len(pts)):
        if pts[i]["station"] <= pts[i-1]["station"]:
            issues.append(_iss(CRITICAL, "STATION_REVERSE",
                f"Lý trình không tăng dần tại {pts[i]['station_label']}",
                pts[i]["station"], pts[i]["station"], ">"+str(pts[i-1]["station"]),
                "Sắp xếp lại theo thứ tự lý trình tăng dần"))
    # Missing design elev
    missing_design = [p for p in pts if p.get("design_elev") is None]
    if len(missing_design) > len(pts) * 0.5:
        issues.append(_iss(WARNING, "MISSING_DESIGN",
            f"{len(missing_design)} điểm ({len(missing_design)*100//len(pts)}%) thiếu cao độ thiết kế",
            None, len(missing_design), f"<{len(pts)//2}",
            "Bổ sung cột design_elev trong Excel hoặc TEXT ▽ trong DXF"))
    # Missing ground elev
    missing_ground = [p for p in pts if p.get("ground_elev") is None]
    if len(missing_ground) > len(pts) * 0.3:
        issues.append(_iss(WARNING, "MISSING_GROUND",
            f"{len(missing_ground)} điểm thiếu cao độ mặt đất",
            None, len(missing_ground), f"<{len(pts)*3//10}",
            "Bổ sung khảo sát địa hình hoặc lấy từ DEM"))
    return issues


def _check_cover_depth(pts, min_cover, max_cover) -> List[Dict]:
    issues = []
    for p in pts:
        cd = p.get("cover_depth")
        if cd is None:
            continue
        if cd < min_cover:
            issues.append(_iss(
                CRITICAL if cd < min_cover * 0.5 else WARNING,
                "COVER_TOO_SHALLOW",
                f"Chiều sâu đặt ống {cd:.3f}m < min {min_cover}m tại {p['station_label']}",
                p["station"], cd, f">={min_cover}",
                f"Hạ thấp cao độ thiết kế hoặc kiểm tra lại mặt đất"))
        elif cd > max_cover:
            issues.append(_iss(WARNING, "COVER_TOO_DEEP",
                f"Chiều sâu {cd:.3f}m > max {max_cover}m tại {p['station_label']}",
                p["station"], cd, f"<={max_cover}",
                "Xem xét thay đổi tuyến hoặc dùng kết cấu đặc biệt"))
    return issues


def _check_design_above_ground(pts, max_above) -> List[Dict]:
    issues = []
    for p in pts:
        g = p.get("ground_elev"); d = p.get("design_elev")
        if g is None or d is None:
            continue
        diff = d - g
        if diff > max_above + 0.01:
            issues.append(_iss(
                CRITICAL if diff > 0.5 else WARNING,
                "DESIGN_ABOVE_GROUND",
                f"Cao độ TK ({d:.3f}m) cao hơn mặt đất ({g:.3f}m) tại {p['station_label']} — chênh {diff:.3f}m",
                p["station"], diff, f"<={max_above}",
                "Kiểm tra lại cao độ khảo sát hoặc điều chỉnh thiết kế"))
    return issues


def _check_gw_clearance(pts, min_clearance) -> List[Dict]:
    issues = []
    for p in pts:
        gw = p.get("groundwater_elev"); d = p.get("design_elev")
        if gw is None or d is None:
            continue
        gap = d - gw
        if gap < min_clearance:
            issues.append(_iss(
                WARNING if gap >= 0 else CRITICAL,
                "GW_INTRUSION",
                f"Ống cách MNN {gap:.3f}m < yêu cầu {min_clearance}m tại {p['station_label']}",
                p["station"], gap, f">={min_clearance}",
                "Xem xét tăng chiều sâu đặt ống hoặc biện pháp chống thấm"))
    return issues


def _check_frost(pts, frost_clearance) -> List[Dict]:
    if not frost_clearance:
        return []
    issues = []
    for p in pts:
        if p.get("foundation_elev") is None or p.get("ground_elev") is None:
            continue
        frost_line = p["ground_elev"] - frost_clearance
        if p["foundation_elev"] > frost_line - 0.01:
            issues.append(_iss(INFO, "FROST_RISK",
                f"Đáy móng ({p['foundation_elev']:.3f}m) gần độ sâu băng tại {p['station_label']}",
                p["station"], p["foundation_elev"], f"<{frost_line:.3f}",
                "Kiểm tra yêu cầu cách nhiệt"))
    return issues


def _check_slopes_permille(slopes, std) -> List[Dict]:
    issues = []
    min_s = std.get("min_slope_permille", 2.0)
    max_s = std.get("max_slope_permille", 100.0)
    delta = std.get("abrupt_slope_delta", 20.0)
    prev_val = None

    for seg in slopes:
        sv = abs(seg["slope_value"])
        st_label = f"{seg['from_station']:.0f}m→{seg['to_station']:.0f}m"

        if seg["slope_value"] > 0.1:  # uphill pipe — warning for gravity drainage
            issues.append(_iss(WARNING, "SLOPE_UPHILL",
                f"Ống dốc ngược (+{seg['slope_value']:.1f}‰) tại {st_label}",
                seg["mid_station"], seg["slope_value"], "≤0",
                "Ống thoát nước trọng lực cần dốc xuôi (âm)"))

        if sv < min_s and sv > 0.01:
            issues.append(_iss(
                CRITICAL if sv < min_s * 0.5 else WARNING,
                "SLOPE_TOO_FLAT",
                f"Độ dốc {seg['slope_str']} < min {min_s}‰ tại {st_label}",
                seg["mid_station"], sv, f">={min_s}",
                f"Tăng chênh cao thiết kế để đạt tốc độ tự làm sạch ≥0.7m/s"))

        if sv > max_s:
            issues.append(_iss(WARNING, "SLOPE_TOO_STEEP",
                f"Độ dốc {seg['slope_str']} > max {max_s}‰ tại {st_label}",
                seg["mid_station"], sv, f"<={max_s}",
                "Xem xét cống chịu lực hoặc tiêu năng"))

        if prev_val is not None and delta:
            change = abs(sv - abs(prev_val))
            if change > delta:
                issues.append(_iss(WARNING, "SLOPE_ABRUPT",
                    f"Đổi dốc đột ngột {change:.1f}‰ tại {st_label}",
                    seg["mid_station"], change, f"<{delta}",
                    "Xem xét cấu tạo hố ga chuyển dốc"))
        prev_val = seg["slope_value"]

    return issues


def _check_slopes_percent(slopes, std) -> List[Dict]:
    issues = []
    min_s = std.get("min_slope_percent", 0.3)
    max_s = std.get("max_slope_percent", 8.0)
    delta = std.get("abrupt_slope_delta", 2.0)
    prev = None

    for seg in slopes:
        sv_pm = abs(seg["slope_value"])
        sv_pc = sv_pm / 10  # convert permille → percent
        st_label = f"{seg['from_station']:.0f}m→{seg['to_station']:.0f}m"

        if sv_pc < min_s and sv_pc > 0.01:
            issues.append(_iss(WARNING, "ROAD_SLOPE_FLAT",
                f"Dốc dọc {sv_pc:.2f}% < min {min_s}% tại {st_label} — nguy cơ đọng nước",
                seg["mid_station"], sv_pc, f">={min_s}",
                "Tăng độ dốc dọc hoặc bố trí rãnh thoát nước ngang"))

        if sv_pc > max_s:
            issues.append(_iss(
                CRITICAL if sv_pc > max_s * 1.5 else WARNING,
                "ROAD_SLOPE_STEEP",
                f"Dốc dọc {sv_pc:.2f}% > max {max_s}% tại {st_label}",
                seg["mid_station"], sv_pc, f"<={max_s}",
                "Điều chỉnh đường đỏ hoặc bổ sung đường leo dốc"))

        if prev is not None and delta:
            change_pc = abs(sv_pc - abs(prev)/10)
            if change_pc > delta:
                issues.append(_iss(WARNING, "ROAD_SLOPE_ABRUPT",
                    f"Đổi dốc dọc {change_pc:.2f}% tại {st_label} — cần đường cong đứng",
                    seg["mid_station"], change_pc, f"<{delta}",
                    f"Thiết kế đường cong đứng R ≥ 500m"))
        prev = seg["slope_value"]

    return issues


def _check_structure_elevations(structs) -> List[Dict]:
    issues = []
    for s in structs:
        top = s.get("top_elev"); inv = s.get("invert_elev")
        sid = s.get("id","?")
        if top is not None and inv is not None:
            if inv > top:
                issues.append(_iss(CRITICAL, "STRUCT_ELEV_INVERT",
                    f"Hố ga {sid}: đáy cống ({inv:.3f}m) > đỉnh ({top:.3f}m)",
                    s.get("station"), inv, f"<={top}",
                    "Kiểm tra lại số liệu cao độ hố ga"))
            if top - inv > 5.0:
                issues.append(_iss(WARNING, "STRUCT_DEPTH_LARGE",
                    f"Hố ga {sid} sâu {top-inv:.1f}m — cần kết cấu đặc biệt",
                    s.get("station"), top-inv, "≤5.0",
                    "Xem xét tường vây hoặc phương pháp đào đặc biệt"))
        if inv is not None and inv < 0:
            issues.append(_iss(WARNING, "STRUCT_NEGATIVE_ELEV",
                f"Hố ga {sid}: đáy cống âm ({inv:.3f}m ASL)",
                s.get("station"), inv, ">=0",
                "Kiểm tra lại hệ cao độ chuẩn quốc gia"))
    return issues


def _check_manhole_spacing(structs, std) -> List[Dict]:
    issues = []
    min_sp = std.get("min_manhole_spacing_m")
    max_sp = std.get("max_manhole_spacing_m")
    if not min_sp and not max_sp:
        return []
    mh = [s for s in structs if "MANHOLE" in str(s.get("type","")).upper()
          and s.get("station") is not None]
    mh.sort(key=lambda s: s["station"])
    for i in range(1, len(mh)):
        sp = mh[i]["station"] - mh[i-1]["station"]
        if min_sp and sp < min_sp:
            issues.append(_iss(WARNING, "MH_TOO_CLOSE",
                f"Hố ga {mh[i-1]['id']}–{mh[i]['id']}: cách nhau {sp:.1f}m < min {min_sp}m",
                (mh[i-1]["station"]+mh[i]["station"])/2, sp, f">={min_sp}",
                "Xem xét bỏ bớt hố ga trung gian"))
        if max_sp and sp > max_sp:
            issues.append(_iss(WARNING, "MH_TOO_FAR",
                f"Hố ga {mh[i-1]['id']}–{mh[i]['id']}: cách nhau {sp:.1f}m > max {max_sp}m",
                (mh[i-1]["station"]+mh[i]["station"])/2, sp, f"<={max_sp}",
                f"Bổ sung hố thăm tại ~{(mh[i-1]['station']+mh[i]['station'])/2:.0f}m"))
    return issues


def _check_structure_conflicts(structs, crossings) -> List[Dict]:
    issues = []
    all_entities = structs + crossings
    for i, a in enumerate(all_entities):
        for j, b in enumerate(all_entities):
            if j <= i or a.get("station") is None or b.get("station") is None:
                continue
            dist = abs(a["station"] - b["station"])
            if dist < 0.5:
                issues.append(_iss(WARNING, "ENTITY_OVERLAP",
                    f"Xung đột vị trí: {a.get('id','?')} và {b.get('id','?')} cách {dist:.2f}m",
                    a["station"], dist, "≥0.5m",
                    "Điều chỉnh vị trí một trong hai cấu kiện"))
    return issues


def _check_crossing_conflicts(pts, crossings) -> List[Dict]:
    issues = []
    for cr in crossings:
        st = cr.get("station")
        if st is None:
            continue
        # Find design elev at crossing station
        nearest = min(pts, key=lambda p: abs(p["station"]-st), default=None)
        if nearest and nearest.get("design_elev") and cr.get("bottom_elev"):
            clearance = cr["bottom_elev"] - nearest["design_elev"]
            if clearance < 0.10:
                issues.append(_iss(
                    CRITICAL if clearance < 0 else WARNING,
                    "CROSSING_CONFLICT",
                    f"Giao cắt {cr.get('id','?')} ({cr.get('type','')}) tại {st:.0f}m: "
                    f"khoảng hở {clearance:.3f}m < 0.10m",
                    st, clearance, "≥0.10m",
                    "Hạ thấp tuyến thiết kế hoặc điều chỉnh cao độ giao cắt"))
    return issues


def _check_station_continuity(pts) -> List[Dict]:
    issues = []
    if len(pts) < 2:
        return issues
    s0 = pts[0]["station"]; s1 = pts[-1]["station"]
    total = s1 - s0
    for i in range(1, len(pts)):
        gap = pts[i]["station"] - pts[i-1]["station"]
        if gap > total * 0.3 and gap > 20:
            issues.append(_iss(INFO, "DATA_GAP",
                f"Khoảng trống dữ liệu {gap:.1f}m từ {pts[i-1]['station_label']} đến {pts[i]['station_label']}",
                (pts[i-1]["station"]+pts[i]["station"])/2, gap, f"<{total*0.3:.0f}m",
                "Bổ sung điểm khảo sát trung gian"))
    return issues


# ── HELPER ────────────────────────────────────────────────────────────────────

def _iss(severity, code, message, station, value, limit, fix="") -> Dict:
    return {
        "severity": severity,
        "code":     code,
        "message":  message,
        "station":  station,
        "value":    value,
        "limit":    limit,
        "fix":      fix,
    }
