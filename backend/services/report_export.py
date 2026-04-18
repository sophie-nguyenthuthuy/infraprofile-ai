"""Unified Excel report export — one xlsx with all engineer-facing data.

Sheets:
  1. Tổng quan        – project metadata + summary stats
  2. Điểm             – full point-by-point table
  3. Độ dốc           – slope segments
  4. Cấu kiện         – structures (manholes)
  5. Giao cắt         – crossings
  6. Thủy lực         – hydraulics (if computed)
  7. Cảnh báo         – validation issues (if validated)
"""
from typing import Dict, Any, List, Optional
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from datetime import datetime


_HEADER_FILL = PatternFill("solid", fgColor="534AB7")
_HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
_TITLE_FONT = Font(bold=True, size=14, color="534AB7")
_SUBTITLE_FONT = Font(italic=True, color="666666", size=10)
_BORDER = Border(*[Side(style="thin", color="DDDDDD")] * 4)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)


def _write_header(ws, row: int, cols: List[str]):
    for i, c in enumerate(cols, 1):
        cell = ws.cell(row=row, column=i, value=c)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = _CENTER
        cell.border = _BORDER


def _autosize(ws, min_w: int = 10, max_w: int = 40):
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        longest = min_w
        for cell in col:
            if cell.value is not None:
                longest = max(longest, min(max_w, len(str(cell.value)) + 2))
        ws.column_dimensions[letter].width = longest


def _sheet_overview(wb: Workbook, profile: Dict, meta: Optional[Dict]):
    ws = wb.active
    ws.title = "Tổng quan"
    ws["A1"] = "BÁO CÁO TRẮC DỌC"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = f"Xuất lúc: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    ws["A2"].font = _SUBTITLE_FONT
    ws["A3"] = "Powered by InfraProfile AI"
    ws["A3"].font = _SUBTITLE_FONT

    stats = profile.get("stats", {}) or {}
    meta = meta or {}
    rows = [
        ("", ""),
        ("Thông tin dự án", ""),
        ("Tên dự án", meta.get("project_name", "")),
        ("Chủ đầu tư", meta.get("owner", "")),
        ("Đơn vị thiết kế", meta.get("designer", "")),
        ("Tuyến", meta.get("route_name", "")),
        ("Ngày lập", meta.get("date", datetime.now().strftime("%Y-%m-%d"))),
        ("", ""),
        ("Tổng kết", ""),
        ("Chiều dài tuyến (m)", stats.get("total_length", 0)),
        ("Số điểm", stats.get("point_count", len(profile.get("points", [])))),
        ("Số đoạn dốc", len(profile.get("slopes", []))),
        ("Số cấu kiện", len(profile.get("structures", []))),
        ("Số giao cắt", len(profile.get("crossings", []))),
        ("", ""),
        ("Cao độ đất – min (m)", stats.get("ground_min")),
        ("Cao độ đất – max (m)", stats.get("ground_max")),
        ("Cao độ TK – min (m)", stats.get("design_min")),
        ("Cao độ TK – max (m)", stats.get("design_max")),
    ]
    for i, (k, v) in enumerate(rows, start=5):
        ws.cell(row=i, column=1, value=k)
        ws.cell(row=i, column=2, value=v)
        if k in ("Thông tin dự án", "Tổng kết"):
            ws.cell(row=i, column=1).font = Font(bold=True, color="534AB7")
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 32


def _sheet_points(wb: Workbook, profile: Dict):
    ws = wb.create_sheet("Điểm")
    cols = ["STT", "Lý trình", "Ga", "C.Đ đất (m)", "C.Đ TK (m)",
            "Chiều sâu (m)", "M.N ngầm (m)", "Đáy móng (m)", "Ghi chú"]
    _write_header(ws, 1, cols)
    for i, p in enumerate(profile.get("points", []), 1):
        ws.cell(row=i + 1, column=1, value=i)
        ws.cell(row=i + 1, column=2, value=p.get("station_label") or p.get("station"))
        ws.cell(row=i + 1, column=3, value=p.get("station"))
        ws.cell(row=i + 1, column=4, value=p.get("ground_elev"))
        ws.cell(row=i + 1, column=5, value=p.get("design_elev"))
        ws.cell(row=i + 1, column=6, value=p.get("cover_depth"))
        ws.cell(row=i + 1, column=7, value=p.get("groundwater_elev"))
        ws.cell(row=i + 1, column=8, value=p.get("foundation_elev"))
        ws.cell(row=i + 1, column=9, value=p.get("note") or p.get("annotation") or "")
    ws.freeze_panes = "A2"
    _autosize(ws)


def _sheet_slopes(wb: Workbook, profile: Dict):
    ws = wb.create_sheet("Độ dốc")
    cols = ["STT", "Từ lý trình", "Đến lý trình", "Chiều dài (m)",
            "Độ dốc", "Đơn vị", "Δh (m)"]
    _write_header(ws, 1, cols)
    for i, s in enumerate(profile.get("slopes", []), 1):
        ws.cell(row=i + 1, column=1, value=i)
        ws.cell(row=i + 1, column=2, value=s.get("from_station"))
        ws.cell(row=i + 1, column=3, value=s.get("to_station"))
        ws.cell(row=i + 1, column=4, value=s.get("length"))
        ws.cell(row=i + 1, column=5, value=s.get("slope_value"))
        ws.cell(row=i + 1, column=6, value=s.get("slope_unit", "permille"))
        ws.cell(row=i + 1, column=7, value=s.get("delta_h"))
    ws.freeze_panes = "A2"
    _autosize(ws)


def _sheet_structures(wb: Workbook, profile: Dict):
    ws = wb.create_sheet("Cấu kiện")
    cols = ["STT", "Mã", "Loại", "Lý trình", "C.Đ đỉnh (m)",
            "C.Đ đáy (m)", "Đường kính", "Block CAD", "Ghi chú"]
    _write_header(ws, 1, cols)
    for i, s in enumerate(profile.get("structures", []), 1):
        ws.cell(row=i + 1, column=1, value=i)
        ws.cell(row=i + 1, column=2, value=s.get("id"))
        ws.cell(row=i + 1, column=3, value=s.get("type"))
        ws.cell(row=i + 1, column=4, value=s.get("station"))
        ws.cell(row=i + 1, column=5, value=s.get("top_elev"))
        ws.cell(row=i + 1, column=6, value=s.get("invert_elev"))
        ws.cell(row=i + 1, column=7, value=s.get("diameter"))
        ws.cell(row=i + 1, column=8, value=s.get("cad_block"))
        ws.cell(row=i + 1, column=9, value=s.get("note"))
    ws.freeze_panes = "A2"
    _autosize(ws)


def _sheet_crossings(wb: Workbook, profile: Dict):
    ws = wb.create_sheet("Giao cắt")
    cols = ["STT", "Mã", "Loại", "Lý trình", "C.Đ trên (m)",
            "C.Đ dưới (m)", "Đơn vị quản lý", "Ghi chú"]
    _write_header(ws, 1, cols)
    for i, c in enumerate(profile.get("crossings", []), 1):
        ws.cell(row=i + 1, column=1, value=i)
        ws.cell(row=i + 1, column=2, value=c.get("id"))
        ws.cell(row=i + 1, column=3, value=c.get("type"))
        ws.cell(row=i + 1, column=4, value=c.get("station"))
        ws.cell(row=i + 1, column=5, value=c.get("top_elev"))
        ws.cell(row=i + 1, column=6, value=c.get("bottom_elev"))
        ws.cell(row=i + 1, column=7, value=c.get("owner"))
        ws.cell(row=i + 1, column=8, value=c.get("note"))
    ws.freeze_panes = "A2"
    _autosize(ws)


def _sheet_hydraulics(wb: Workbook, hyd: Dict):
    ws = wb.create_sheet("Thủy lực")
    p = hyd.get("params", {})
    s = hyd.get("summary", {})
    ws["A1"] = "THỦY LỰC MANNING"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = (f"D = {p.get('pipe_diameter_mm')}mm · "
                f"Vật liệu: {p.get('material')} · n = {p.get('manning_n')} · "
                f"Chế độ: {p.get('design_flow_mode')}")
    ws["A2"].font = _SUBTITLE_FONT
    ws["A3"] = (f"TCVN: v ≥ {p.get('v_min_required')} m/s, "
                f"v ≤ {p.get('v_max_allowed')} m/s, h/D ≤ {p.get('h_over_D_max')}")
    ws["A3"].font = _SUBTITLE_FONT
    ws["A4"] = f"Tổng kết: ĐẠT {s.get('pass',0)} · CẢNH BÁO {s.get('warn',0)} · VI PHẠM {s.get('fail',0)} / {s.get('total',0)}"
    ws["A4"].font = Font(bold=True)

    cols = ["Từ lý trình", "Đến lý trình", "Chiều dài (m)", "Độ dốc",
            "Q đầy (L/s)", "v đầy (m/s)", "h/D", "v thực (m/s)",
            "Tình trạng", "Ghi chú"]
    _write_header(ws, 6, cols)
    status_txt = {"pass": "ĐẠT", "warn": "CẢNH BÁO", "fail": "VI PHẠM"}
    status_fill = {
        "pass": PatternFill("solid", fgColor="E1F5EE"),
        "warn": PatternFill("solid", fgColor="FAEEDA"),
        "fail": PatternFill("solid", fgColor="FEE4E4"),
    }
    for i, seg in enumerate(hyd.get("segments", []), 1):
        r = 6 + i
        ws.cell(row=r, column=1, value=seg.get("from_station"))
        ws.cell(row=r, column=2, value=seg.get("to_station"))
        ws.cell(row=r, column=3, value=seg.get("length"))
        slope_str = f"{seg.get('slope')}{'‰' if seg.get('slope_unit')=='permille' else '%'}"
        ws.cell(row=r, column=4, value=slope_str)
        ws.cell(row=r, column=5, value=seg.get("Q_full_lps"))
        ws.cell(row=r, column=6, value=seg.get("v_full"))
        ws.cell(row=r, column=7, value=seg.get("h_over_D"))
        ws.cell(row=r, column=8, value=seg.get("v_actual"))
        st = seg.get("status", "pass")
        stc = ws.cell(row=r, column=9, value=status_txt.get(st, st))
        stc.fill = status_fill.get(st, PatternFill())
        ws.cell(row=r, column=10, value="; ".join(seg.get("issues", []) or []))
    ws.freeze_panes = "A7"
    _autosize(ws)


def _sheet_warnings(wb: Workbook, validation: Dict):
    ws = wb.create_sheet("Cảnh báo")
    s = validation.get("summary", {})
    ws["A1"] = "KIỂM TRA TCVN"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = f"Tiêu chuẩn: {validation.get('standard','')}"
    ws["A2"].font = _SUBTITLE_FONT
    passed = validation.get("passed", False)
    ws["A3"] = ("✓ PROFILE ĐẠT" if passed else "✗ PROFILE CHƯA ĐẠT") + \
               f" · Critical {s.get('critical',0)} · Warning {s.get('warning',0)} · Info {s.get('info',0)}"
    ws["A3"].font = Font(bold=True, color="1D9E75" if passed else "C02020")

    cols = ["Mức", "Mã", "Mô tả", "Lý trình", "Giá trị", "Ngưỡng", "Cách khắc phục"]
    _write_header(ws, 5, cols)
    sev_fill = {
        "critical": PatternFill("solid", fgColor="FEE4E4"),
        "warning":  PatternFill("solid", fgColor="FAEEDA"),
        "info":     PatternFill("solid", fgColor="E1ECF5"),
    }
    sev_txt = {"critical": "CRITICAL", "warning": "WARNING", "info": "INFO"}
    for i, iss in enumerate(validation.get("issues", []), 1):
        r = 5 + i
        sev = iss.get("severity", "info")
        ws.cell(row=r, column=1, value=sev_txt.get(sev, sev))
        ws.cell(row=r, column=1).fill = sev_fill.get(sev, PatternFill())
        ws.cell(row=r, column=2, value=iss.get("code"))
        ws.cell(row=r, column=3, value=iss.get("message"))
        ws.cell(row=r, column=4, value=iss.get("station"))
        ws.cell(row=r, column=5, value=iss.get("value"))
        ws.cell(row=r, column=6, value=iss.get("limit"))
        ws.cell(row=r, column=7, value=iss.get("fix"))
    ws.freeze_panes = "A6"
    _autosize(ws, max_w=60)


def export_report_xlsx(
    output_path: str,
    profile: Dict,
    hydraulics: Optional[Dict] = None,
    validation: Optional[Dict] = None,
    meta: Optional[Dict] = None,
):
    wb = Workbook()
    _sheet_overview(wb, profile, meta)
    _sheet_points(wb, profile)
    if profile.get("slopes"):
        _sheet_slopes(wb, profile)
    if profile.get("structures"):
        _sheet_structures(wb, profile)
    if profile.get("crossings"):
        _sheet_crossings(wb, profile)
    if hydraulics:
        _sheet_hydraulics(wb, hydraulics)
    if validation:
        _sheet_warnings(wb, validation)
    wb.save(output_path)
    return output_path
