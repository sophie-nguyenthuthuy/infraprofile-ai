"""
Volume Engine – InfraProfile AI Phase 4.5
Computes earthwork quantities (cut/fill), pipe quantities,
and generates Bill of Quantities (BOQ) for infrastructure projects.

Methods:
  - Prismatoid formula for earthwork (accurate for trench profiles)
  - Average end area for simple cross-sections
  - Pipe length per segment
  - BOQ table with unit prices (configurable)
"""

import math
from typing import List, Dict, Optional, Tuple, Any


# ── STANDARD TRENCH DIMENSIONS ────────────────────────────────────────────────
# Width at bottom of trench based on pipe diameter (TCVN 7957)
TRENCH_WIDTH_TABLE = {          # pipe OD (mm) → bottom width (m)
    0:    0.60,
    300:  0.80,
    400:  0.90,
    500:  1.00,
    600:  1.10,
    700:  1.20,
    800:  1.40,
    1000: 1.60,
    1200: 1.80,
    1500: 2.20,
}

SLOPE_RATIOS = {               # soil type → slope ratio (H:V)
    "firm":    0.3,
    "medium":  0.5,
    "soft":    0.75,
    "loose":   1.0,
}


# ══════════════════════════════════════════════════════════════════════════════
# EARTHWORK VOLUMES
# ══════════════════════════════════════════════════════════════════════════════

def compute_earthwork(profile: Dict,
                       pipe_diameter_mm: float = 500,
                       soil_type: str = "medium",
                       pipe_bedding_m: float = 0.10,
                       trench_width_override: float = None,
                       include_fill_volume: bool = True) -> Dict:
    """
    Compute trench excavation and backfill volumes along the alignment.

    Returns {
        segments: [{from_st, to_st, length, cover_avg, trench_w, cut_vol, fill_vol, net_vol}],
        totals:   {cut_m3, fill_m3, net_m3, pipe_length_m, manhole_count},
        stats:    {...}
    }
    """
    pts = profile.get("points", [])
    structs = profile.get("structures", [])
    if not pts:
        return {"segments":[], "totals":{}, "stats":{}}

    slope_h = SLOPE_RATIOS.get(soil_type, 0.5)
    trench_w_bottom = trench_width_override or _trench_width(pipe_diameter_mm)
    segments = []

    for i in range(1, len(pts)):
        a, b = pts[i-1], pts[i]
        L = b["station"] - a["station"]
        if L <= 0:
            continue

        # Average cover depth for segment
        cda = a.get("cover_depth") or a.get("ground_elev", 0) - (a.get("design_elev") or 0)
        cdb = b.get("cover_depth") or b.get("ground_elev", 0) - (b.get("design_elev") or 0)
        cover_avg = (cda + cdb) / 2.0

        # Trench depth = cover + pipe diameter + bedding
        pipe_d_m = pipe_diameter_mm / 1000.0
        depth_a = max(0.1, cda + pipe_d_m + pipe_bedding_m)
        depth_b = max(0.1, cdb + pipe_d_m + pipe_bedding_m)

        # Trench width at top (slope-corrected)
        def top_width(depth):
            return trench_w_bottom + 2 * slope_h * depth

        # Prismatoid volume: V = L/6 × (A1 + 4×Am + A2)
        def trap_area(depth):
            w_bot = trench_w_bottom
            w_top = top_width(depth)
            return (w_bot + w_top) / 2 * depth

        depth_m = (depth_a + depth_b) / 2
        A1 = trap_area(depth_a)
        A2 = trap_area(depth_b)
        Am = trap_area(depth_m)
        cut_vol = L / 6 * (A1 + 4*Am + A2)

        # Fill volume = cut - pipe volume
        pipe_vol = math.pi * (pipe_d_m/2)**2 * L
        fill_vol = max(0, cut_vol - pipe_vol) if include_fill_volume else 0

        segments.append({
            "from_station": round(a["station"], 3),
            "to_station":   round(b["station"], 3),
            "from_label":   a["station_label"],
            "to_label":     b["station_label"],
            "length_m":     round(L, 3),
            "cover_avg_m":  round(cover_avg, 3),
            "depth_avg_m":  round(depth_m, 3),
            "trench_w_bot": round(trench_w_bottom, 2),
            "trench_w_top": round(top_width(depth_m), 2),
            "cut_m3":       round(cut_vol, 3),
            "fill_m3":      round(fill_vol, 3),
            "net_m3":       round(cut_vol - fill_vol, 3),
            "design_elev_a": round(a.get("design_elev") or 0, 3),
            "design_elev_b": round(b.get("design_elev") or 0, 3),
        })

    if not segments:
        return {"segments":[], "totals":{}, "stats":{}}

    total_cut  = sum(s["cut_m3"] for s in segments)
    total_fill = sum(s["fill_m3"] for s in segments)
    total_pipe = sum(s["length_m"] for s in segments)
    mh_count   = sum(1 for s in structs if "MANHOLE" in str(s.get("type","")).upper())

    return {
        "segments": segments,
        "totals": {
            "cut_m3":       round(total_cut, 2),
            "fill_m3":      round(total_fill, 2),
            "net_excavation_m3": round(total_cut - total_fill, 2),
            "pipe_length_m": round(total_pipe, 2),
            "manhole_count": mh_count,
            "pipe_diameter_mm": pipe_diameter_mm,
            "soil_type": soil_type,
        },
        "stats": {
            "segment_count": len(segments),
            "avg_cover_m":   round(sum(s["cover_avg_m"] for s in segments)/len(segments), 3),
            "max_depth_m":   round(max(s["depth_avg_m"] for s in segments), 3),
            "min_depth_m":   round(min(s["depth_avg_m"] for s in segments), 3),
        }
    }


# ══════════════════════════════════════════════════════════════════════════════
# SLOPE ANALYSIS TABLE
# ══════════════════════════════════════════════════════════════════════════════

def compute_slope_table(profile: Dict) -> List[Dict]:
    """
    Returns a slope segment table for BOQ (each constant-slope run).
    Groups consecutive segments with similar slope.
    """
    slopes = profile.get("slopes", [])
    if not slopes:
        return []

    MERGE_THRESHOLD = 1.0  # permille – merge if within this range

    merged = []
    current = None
    for seg in slopes:
        if current is None:
            current = dict(seg)
            current["length_m"] = seg["length"]
            current["segments"] = 1
        else:
            if abs(seg["slope_value"] - current["slope_value"]) <= MERGE_THRESHOLD:
                current["to_station"] = seg["to_station"]
                current["length_m"] = round(current["length_m"] + seg["length"], 3)
                current["delta_h"] = round(current.get("delta_h",0) + seg.get("delta_h",0), 3)
                current["slope_value"] = round(
                    (current["slope_value"]*current["segments"] + seg["slope_value"]) / (current["segments"]+1), 2)
                current["slope_str"] = f"{current['slope_value']}{seg['slope_str'][-1]}"
                current["segments"] += 1
            else:
                merged.append(current)
                current = dict(seg)
                current["length_m"] = seg["length"]
                current["segments"] = 1
    if current:
        merged.append(current)

    return [{
        "from_station": s["from_station"],
        "to_station":   s["to_station"],
        "length_m":     s["length_m"],
        "slope_str":    s["slope_str"],
        "slope_value":  s["slope_value"],
        "delta_h_m":    s.get("delta_h", 0),
        "warning":      s.get("warning", False),
    } for s in merged]


# ══════════════════════════════════════════════════════════════════════════════
# BILL OF QUANTITIES
# ══════════════════════════════════════════════════════════════════════════════

# Default unit rates (VND × 1000) — configurable via settings
DEFAULT_UNIT_RATES = {
    "excavation_m3":    250,      # đào đất thường
    "excavation_rock_m3": 850,    # đào đá
    "fill_m3":          180,      # đắp đất đầm chặt
    "pipe_d200_m":      350,      # ống BTCT D200
    "pipe_d300_m":      480,
    "pipe_d400_m":      650,
    "pipe_d500_m":      820,
    "pipe_d600_m":      1050,
    "pipe_d800_m":      1600,
    "pipe_d1000_m":     2400,
    "manhole_ea":       8500,     # hố ga BTCT đúc sẵn
    "bedding_m3":       320,      # lớp đệm cát
    "geotextile_m2":    45,
    "testing_m":        25,       # thử áp, CCTV
}


def generate_boq(profile: Dict,
                  earthwork: Dict,
                  pipe_diameter_mm: float = 500,
                  unit_rates: Dict = None,
                  project_meta: Dict = None) -> Dict:
    """
    Generate complete Bill of Quantities.

    Returns {
        items: [{code, description, unit, quantity, unit_rate, amount}],
        totals: {subtotal, contingency_10pct, vat_10pct, grand_total},
        meta: {...}
    }
    """
    rates = {**DEFAULT_UNIT_RATES, **(unit_rates or {})}
    totals_e = earthwork.get("totals", {})
    stats_e  = earthwork.get("stats", {})
    structs  = profile.get("structures", [])
    pts      = profile.get("points", [])
    meta     = project_meta or {}

    items = []

    # ── A. EARTHWORK ──────────────────────────────────────────────────────────
    items.append(_boq_section("A", "CÔNG TÁC ĐẤT"))

    cut = totals_e.get("cut_m3", 0)
    items.append(_boq_item(
        "A.1", "Đào đất hố móng, đào máng cống (cấp đất II)", "m³",
        round(cut * 0.85, 2), rates["excavation_m3"],
        note=f"H đào trung bình {stats_e.get('avg_cover_m',0):.2f}m"))

    items.append(_boq_item(
        "A.2", "Đào đất cứng, phá đá (cấp III-IV)", "m³",
        round(cut * 0.15, 2), rates["excavation_rock_m3"],
        note="Dự phòng 15% khối lượng đào đá"))

    fill = totals_e.get("fill_m3", 0)
    items.append(_boq_item(
        "A.3", "Đắp đất đầm chặt K=0.95 bằng đầm cóc", "m³",
        round(fill * 0.90, 2), rates["fill_m3"]))

    items.append(_boq_item(
        "A.4", "Vận chuyển đất đổ thải (cự ly ≤5km)", "m³",
        round(cut - fill * 0.90, 2), 95,
        note="Đất thừa sau đắp lại"))

    # ── B. BEDDING & GEOTEXTILE ───────────────────────────────────────────────
    items.append(_boq_section("B", "LỚP ĐỆM VÀ VẬT LIỆU HỖ TRỢ"))

    pipe_len = totals_e.get("pipe_length_m", 0)
    trench_w = earthwork.get("segments", [{}])[0].get("trench_w_bot", 0.8) if earthwork.get("segments") else 0.8
    bedding_vol = pipe_len * trench_w * 0.10

    items.append(_boq_item(
        "B.1", "Lớp đệm cát hạt trung dày 10cm dưới đáy ống", "m³",
        round(bedding_vol, 2), rates["bedding_m3"]))

    items.append(_boq_item(
        "B.2", "Vải địa kỹ thuật dưới đáy hào (2 lớp)", "m²",
        round(pipe_len * (trench_w + 0.5) * 2, 2), rates["geotextile_m2"]))

    # ── C. PIPE & FITTINGS ────────────────────────────────────────────────────
    items.append(_boq_section("C", "ỐNG CỐNG VÀ PHỤ KIỆN"))

    pipe_key = f"pipe_d{int(pipe_diameter_mm)}_m"
    pipe_rate = rates.get(pipe_key, rates["pipe_d500_m"])
    items.append(_boq_item(
        "C.1", f"Ống BTCT ly tâm D{int(pipe_diameter_mm)} theo TCVN 9113", "m",
        round(pipe_len * 1.03, 2), pipe_rate,
        note="Cộng thêm 3% hao hụt, nối bằng gioăng cao su"))

    items.append(_boq_item(
        "C.2", f"Lắp đặt ống D{int(pipe_diameter_mm)} bằng cẩu bánh lốp", "m",
        round(pipe_len, 2), round(pipe_rate * 0.12, 0)))

    # ── D. MANHOLES ───────────────────────────────────────────────────────────
    items.append(_boq_section("D", "HỐ GA / HỐ THĂM"))

    mh_count = totals_e.get("manhole_count", len([s for s in structs if "MANHOLE" in str(s.get("type","")).upper()]))
    if mh_count > 0:
        items.append(_boq_item(
            "D.1", "Hố ga BTCT đúc sẵn (D=600÷1000mm) lắp đặt hoàn chỉnh", "hố",
            mh_count, rates["manhole_ea"]))
        items.append(_boq_item(
            "D.2", "Nắp đậy gang xám D600 tải trọng D400 (16T)", "bộ",
            mh_count, 650))
        items.append(_boq_item(
            "D.3", "Bậc lên xuống thép Ø18, bọc nhựa PE", "bậc",
            round(mh_count * stats_e.get("avg_cover_m", 1.5) / 0.3, 0), 85))

    # ── E. TESTING & COMMISSIONING ────────────────────────────────────────────
    items.append(_boq_section("E", "THỬ NGHIỆM VÀ NGHIỆM THU"))

    items.append(_boq_item(
        "E.1", "Thử kín ống bằng nước áp lực (1.5×Pth), CCTV kiểm tra", "m",
        round(pipe_len, 2), rates["testing_m"]))
    items.append(_boq_item(
        "E.2", "Vệ sinh cống sau lắp đặt bằng xe hút rửa", "m",
        round(pipe_len, 2), 12))
    items.append(_boq_item(
        "E.3", "Hoàn trả mặt đường/vỉa hè sau thi công", "m²",
        round(pipe_len * 2.0, 2), 280,
        note="Ước tính 2m chiều rộng hoàn trả"))

    # ── TOTALS ────────────────────────────────────────────────────────────────
    items_only = [it for it in items if "amount" in it]
    subtotal = sum(it["amount"] for it in items_only)
    contingency = round(subtotal * 0.10, 0)
    vat = round((subtotal + contingency) * 0.10, 0)
    grand_total = subtotal + contingency + vat

    return {
        "items": items,
        "totals": {
            "subtotal":          round(subtotal, 0),
            "contingency_10pct": contingency,
            "vat_10pct":         vat,
            "grand_total":       grand_total,
        },
        "meta": {
            "project_name": meta.get("project_name", "InfraProfile AI – BOQ"),
            "pipe_diameter_mm": pipe_diameter_mm,
            "total_length_m": pipe_len,
            "total_cut_m3":   round(cut, 2),
            "total_fill_m3":  round(fill, 2),
            "manhole_count":  mh_count,
            "currency":       "VND (×1,000)",
            "note":           "Khối lượng tính theo TCVN 7957:2023 và định mức XD VN"
        }
    }


def export_boq_excel(boq: Dict, output_path: str):
    """Export BOQ to formatted Excel file."""
    import openpyxl
    from openpyxl.styles import (Font, PatternFill, Alignment,
                                  Border, Side, numbers)
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bảng tiên lượng"

    # Color palette
    C_HEADER  = "1C3A5E"
    C_SECTION = "2D5A8E"
    C_ALT     = "EFF4FB"
    C_TOTAL   = "0F2A48"

    thin = Side(style="thin", color="CCCCCC")
    brd  = Border(left=thin, right=thin, top=thin, bottom=thin)

    def hdr_font(size=10, bold=True, white=True):
        return Font(name="Arial", size=size, bold=bold, color="FFFFFF" if white else "000000")
    def cell_font(bold=False):
        return Font(name="Arial", size=9, bold=bold)
    def fill(hex_color):
        return PatternFill("solid", fgColor=hex_color)
    def num_fmt(ws, row, col, val, fmt="#,##0"):
        c = ws.cell(row=row, column=col, value=val)
        c.number_format = fmt
        return c

    # ── PROJECT HEADER ────────────────────────────────────────────────────────
    meta = boq.get("meta", {})
    ws.merge_cells("A1:G1")
    ws["A1"] = meta.get("project_name", "BOQ – InfraProfile AI")
    ws["A1"].font = Font(name="Arial", size=14, bold=True, color=C_HEADER)
    ws["A1"].alignment = Alignment(horizontal="center")

    ws.merge_cells("A2:G2")
    ws["A2"] = (f"Ống D{meta.get('pipe_diameter_mm',500)} · "
                f"L={meta.get('total_length_m',0):.1f}m · "
                f"Đào {meta.get('total_cut_m3',0):.0f}m³ · "
                f"{meta.get('manhole_count',0)} hố ga")
    ws["A2"].font = Font(name="Arial", size=9, italic=True, color="555555")
    ws["A2"].alignment = Alignment(horizontal="center")

    # ── COLUMN HEADERS ────────────────────────────────────────────────────────
    headers = ["STT","Mô tả công việc","ĐVT","Khối lượng","Đơn giá (×1000đ)","Thành tiền (×1000đ)","Ghi chú"]
    col_widths = [7, 45, 8, 13, 18, 20, 20]

    for ci, (h, w) in enumerate(zip(headers, col_widths), 1):
        c = ws.cell(row=4, column=ci, value=h)
        c.font = hdr_font(9)
        c.fill = fill(C_HEADER)
        c.alignment = Alignment(horizontal="center", wrap_text=True, vertical="center")
        c.border = brd
        ws.column_dimensions[get_column_letter(ci)].width = w

    ws.row_dimensions[4].height = 30

    # ── DATA ROWS ─────────────────────────────────────────────────────────────
    row = 5
    alt = False
    for item in boq.get("items", []):
        if item.get("_section"):
            # Section row
            ws.merge_cells(f"A{row}:G{row}")
            c = ws.cell(row=row, column=1, value=f"{item['code']}. {item['description']}")
            c.font = hdr_font(9)
            c.fill = fill(C_SECTION)
            c.alignment = Alignment(horizontal="left", vertical="center", indent=1)
            c.border = brd
            ws.row_dimensions[row].height = 18
            row += 1
            alt = False
            continue

        bg = C_ALT if alt else "FFFFFF"
        alt = not alt

        data = [item["code"], item["description"], item["unit"],
                item["quantity"], item["unit_rate"], item["amount"],
                item.get("note","")]
        for ci, val in enumerate(data, 1):
            c = ws.cell(row=row, column=ci, value=val)
            c.font = cell_font()
            c.fill = fill(bg)
            c.border = brd
            c.alignment = Alignment(vertical="center",
                                     horizontal="right" if ci >= 4 else
                                     ("center" if ci == 1 else "left"),
                                     wrap_text=(ci == 2), indent=(1 if ci==2 else 0))
            if ci in (4,5,6):
                c.number_format = "#,##0"
        ws.row_dimensions[row].height = 22
        row += 1

    # ── TOTALS BLOCK ──────────────────────────────────────────────────────────
    t = boq.get("totals", {})
    totals_data = [
        ("Cộng chi phí xây lắp (chưa VAT):", t.get("subtotal",0)),
        ("Dự phòng phí 10%:",                t.get("contingency_10pct",0)),
        ("Thuế GTGT 10%:",                   t.get("vat_10pct",0)),
        ("TỔNG CỘNG (có VAT):",              t.get("grand_total",0)),
    ]
    row += 1
    for label, val in totals_data:
        ws.merge_cells(f"A{row}:E{row}")
        cl = ws.cell(row=row, column=1, value=label)
        cl.font = hdr_font(9, bold=True, white=(label.startswith("TỔNG")))
        cl.alignment = Alignment(horizontal="right", vertical="center", indent=1)
        cl.fill = fill(C_TOTAL if label.startswith("TỔNG") else C_SECTION)
        cl.border = brd
        cv = ws.cell(row=row, column=6, value=val)
        cv.font = hdr_font(10, bold=True, white=(label.startswith("TỔNG")))
        cv.number_format = "#,##0"
        cv.alignment = Alignment(horizontal="right", vertical="center")
        cv.fill = fill(C_TOTAL if label.startswith("TỔNG") else C_SECTION)
        cv.border = brd
        ws.row_dimensions[row].height = 22
        row += 1

    # ── EARTHWORK DETAIL SHEET ────────────────────────────────────────────────
    ws2 = wb.create_sheet("Khối lượng đào đắp")
    ew_headers = ["Từ lý trình","Đến lý trình","Dài (m)","Chiều sâu TB (m)",
                  "R đáy (m)","R mặt (m)","V đào (m³)","V đắp (m³)","V đổ thải (m³)"]
    for ci, h in enumerate(ew_headers, 1):
        c = ws2.cell(row=1, column=ci, value=h)
        c.font = hdr_font(9); c.fill = fill(C_HEADER)
        c.alignment = Alignment(horizontal="center", wrap_text=True, vertical="center")
        c.border = brd
        ws2.column_dimensions[get_column_letter(ci)].width = 14
    ws2.row_dimensions[1].height = 30

    for ri, seg in enumerate(boq.get("_segments", []), 2):
        row_data = [seg.get("from_label",""), seg.get("to_label",""),
                    seg.get("length_m",0), seg.get("depth_avg_m",0),
                    seg.get("trench_w_bot",0), seg.get("trench_w_top",0),
                    seg.get("cut_m3",0), seg.get("fill_m3",0), seg.get("net_m3",0)]
        for ci, val in enumerate(row_data, 1):
            c = ws2.cell(row=ri, column=ci, value=val)
            c.font = cell_font(); c.border = brd
            c.number_format = "#,##0.000" if ci > 2 else "@"
            c.alignment = Alignment(horizontal="right" if ci > 2 else "center")
        ws2.row_dimensions[ri].height = 16

    # Footer note
    footer_row = row + 2
    ws.merge_cells(f"A{footer_row}:G{footer_row}")
    ws.cell(row=footer_row, column=1, value=f"Ghi chú: {meta.get('note','')}").font = \
        Font(name="Arial", size=8, italic=True, color="888888")

    ws.freeze_panes = "A5"
    wb.save(output_path)
    return output_path


# ── HELPERS ───────────────────────────────────────────────────────────────────

def _trench_width(diameter_mm: float) -> float:
    d = int(diameter_mm)
    for limit in sorted(TRENCH_WIDTH_TABLE.keys(), reverse=True):
        if d >= limit:
            return TRENCH_WIDTH_TABLE[limit]
    return 0.60

def _boq_section(code, desc) -> Dict:
    return {"_section": True, "code": code, "description": desc}

def _boq_item(code, desc, unit, qty, rate, note="") -> Dict:
    return {
        "code": code, "description": desc, "unit": unit,
        "quantity": round(qty, 2),
        "unit_rate": round(rate, 0),
        "amount": round(qty * rate, 0),
        "note": note,
    }
