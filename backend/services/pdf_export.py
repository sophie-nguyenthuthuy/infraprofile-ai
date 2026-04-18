import os, math, pathlib
from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# ── Vietnamese font setup ─────────────────────────────────────────────────────
def _register_viet_fonts():
    """Register fonts with Vietnamese character support."""
    _THIS = pathlib.Path(__file__).parent.parent
    
    # Search order: bundled fonts → system fonts → fallback to Helvetica
    font_candidates = [
        # Bundled in package (highest priority - always works)
        (_THIS / 'fonts' / 'NotoSans-Regular.ttf',     'NotoSans-Bold.ttf'),
        # macOS - Arial (ships with Office/macOS, full Vietnamese)
        (pathlib.Path('/Library/Fonts/Arial.ttf'),                                      'Arial Bold.ttf'),
        (pathlib.Path('/Library/Fonts/Microsoft/Arial.ttf'),                            'Arial Bold.ttf'),
        (pathlib.Path('/System/Library/Fonts/Supplemental/Arial.ttf'),                  'Arial Bold.ttf'),
        # macOS - other Unicode fonts
        (pathlib.Path('/System/Library/Fonts/SFNS.ttf'),                                None),
        (pathlib.Path('/System/Library/Fonts/SFNSText.ttf'),                            None),
        # Anaconda ships with fonts sometimes
        (pathlib.Path(os.environ.get('CONDA_PREFIX','') + '/lib/python3.9/site-packages/reportlab/fonts/Vera.ttf'), None),
        # Linux - DejaVu (good Vietnamese coverage)
        (pathlib.Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),               'DejaVuSans-Bold.ttf'),
        (pathlib.Path('/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'),'LiberationSans-Bold.ttf'),
        (pathlib.Path('/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf'),           'NotoSans-Bold.ttf'),
        # Windows
        (pathlib.Path('C:/Windows/Fonts/arial.ttf'),                                    'arialbd.ttf'),
        (pathlib.Path('C:/Windows/Fonts/calibri.ttf'),                                  'calibrib.ttf'),
    ]
    
    for reg_path, bold_name in font_candidates:
        try:
            if not reg_path.exists():
                continue
            pdfmetrics.registerFont(TTFont('VietFont', str(reg_path)))
            # Bold variant
            if bold_name:
                bold_path = reg_path.parent / bold_name
                if bold_path.exists():
                    pdfmetrics.registerFont(TTFont('VietFont-Bold', str(bold_path)))
                else:
                    pdfmetrics.registerFont(TTFont('VietFont-Bold', str(reg_path)))
            else:
                pdfmetrics.registerFont(TTFont('VietFont-Bold', str(reg_path)))
            return True
        except Exception:
            continue
    return False

_VIET_OK = _register_viet_fonts()
# Font names to use throughout
_F       = 'VietFont'      if _VIET_OK else _F
_F_BOLD  = 'VietFont-Bold' if _VIET_OK else _F_BOLD



# Color palette
C_GROUND    = HexColor("#1D9E75")
C_DESIGN    = HexColor("#D85A30")
C_FOUND     = HexColor("#534AB7")
C_GW        = HexColor("#185FA5")
C_GRID      = HexColor("#D3D1C7")
C_GRID_DARK = HexColor("#888780")
C_TEXT      = HexColor("#2C2C2A")
C_SLOPE_BG  = HexColor("#FAEEDA")
C_SLOPE_FG  = HexColor("#BA7517")
C_MH        = HexColor("#D85A30")
C_CROSS     = HexColor("#1D9E75")
C_TABLE_HDR = HexColor("#3C3489")
C_TABLE_BG  = HexColor("#F1EFE8")

def export_pdf(profile, settings, output_dir, sheet_length_m=None):
    """Export trắc dọc PDF.

    sheet_length_m: if set, splits the profile into multiple A3 sheets,
    each covering at most `sheet_length_m` meters. A match-line marker is
    drawn at each sheet boundary. Sheet index is shown in the title block.
    """
    pts = profile["points"]
    slopes = profile.get("slopes", [])
    structures = profile.get("structures", [])
    crossings = profile.get("crossings", [])
    stats = profile.get("stats", {})

    if not pts:
        raise ValueError("Không có điểm profile")

    # Determine elevation range across the ENTIRE profile so sheets share the same vertical scale
    all_elvs_global = [p[f] for p in pts for f in ["ground_elev","design_elev","groundwater_elev","foundation_elev"]
                        if p.get(f) is not None]
    e_min_g = min(all_elvs_global) - 0.3 if all_elvs_global else 0
    e_max_g = max(all_elvs_global) + 0.5 if all_elvs_global else 10

    # Decide sheet chunks
    s_first, s_last = pts[0]["station"], pts[-1]["station"]
    total_len = s_last - s_first

    if sheet_length_m and sheet_length_m > 0 and total_len > sheet_length_m * 1.05:
        chunks = []
        start = s_first
        while start < s_last:
            end = min(start + sheet_length_m, s_last)
            chunks.append((start, end))
            start = end
    else:
        chunks = [(s_first, s_last)]

    out_name = "infraprofile_output.pdf" if len(chunks) == 1 else "infraprofile_multisheet.pdf"
    out_path = os.path.join(output_dir, out_name)
    c = pdfcanvas.Canvas(out_path, pagesize=landscape(A3))
    c.setTitle("InfraProfile AI – Trắc Dọc")

    for idx, (cs0, cs1) in enumerate(chunks, 1):
        # Select points in range, include one point each side if available for continuity
        chunk_pts = [p for p in pts if cs0 - 1e-6 <= p["station"] <= cs1 + 1e-6]
        if not chunk_pts:
            continue
        chunk_slopes = [s for s in slopes
                        if s["to_station"] > cs0 and s["from_station"] < cs1]
        chunk_structs = [s for s in structures
                         if s.get("station") is not None and cs0 <= s["station"] <= cs1]
        chunk_cross = [cr for cr in crossings
                       if cr.get("station") is not None and cs0 <= cr["station"] <= cs1]

        _draw_single_sheet(
            c, chunk_pts, chunk_slopes, chunk_structs, chunk_cross,
            settings, stats, e_min_g, e_max_g,
            sheet_num=idx, sheet_total=len(chunks),
            station_range=(cs0, cs1), total_length=total_len,
        )
        c.showPage()

    c.save()
    return out_path


def _draw_single_sheet(c, pts, slopes, structures, crossings, settings, stats,
                        e_min_g, e_max_g, sheet_num=1, sheet_total=1,
                        station_range=None, total_length=None):
    """Draw one A3 landscape sheet of the profile."""
    page_w, page_h = landscape(A3)
    margin = 15 * mm
    table_zone = 60 * mm
    title_h = 28 * mm
    profile_h = page_h - margin * 2 - table_zone - title_h

    # Drawing area
    draw_x0 = margin + 35 * mm
    draw_x1 = page_w - margin
    draw_y0 = margin + table_zone
    draw_y1 = draw_y0 + profile_h

    # Use sheet-specific station range (so match lines align with sheet edges)
    s0, s1 = station_range if station_range else (pts[0]["station"], pts[-1]["station"])
    total = s1 - s0 if s1 > s0 else 1

    e_min = e_min_g
    e_max = e_max_g
    e_range = e_max - e_min or 1

    def px(station):
        return draw_x0 + (station - s0) / total * (draw_x1 - draw_x0) if total > 0 else draw_x0

    def py(elev):
        return draw_y0 + (elev - e_min) / e_range * (draw_y1 - draw_y0)

    # ── BACKGROUND ──
    c.setFillColor(HexColor("#FAFAF8"))
    c.rect(0, 0, page_w, page_h, fill=1, stroke=0)

    # ── GRID ──
    e_step = _nice_step(e_range / 8)
    e_grid = math.floor(e_min / e_step) * e_step
    c.setLineWidth(0.3)
    while e_grid <= e_max:
        y = py(e_grid)
        if draw_y0 <= y <= draw_y1:
            c.setStrokeColor(C_GRID)
            c.line(draw_x0, y, draw_x1, y)
            c.setFillColor(C_GRID_DARK)
            c.setFont(_F, 7)
            c.drawRightString(draw_x0 - 2*mm, y - 2.5, f"{e_grid:.2f}")
        e_grid = round(e_grid + e_step, 4)

    # Station grid
    tick_every = max(1, len(pts) // 25)
    tick_pts = pts[::tick_every]
    if pts[-1] not in tick_pts:
        tick_pts.append(pts[-1])
    for p in tick_pts:
        x = px(p["station"])
        c.setStrokeColor(C_GRID)
        c.setLineWidth(0.3)
        c.line(x, draw_y0, x, draw_y1)

    # ── PROFILE BORDER ──
    c.setStrokeColor(C_TEXT)
    c.setLineWidth(0.8)
    c.rect(draw_x0, draw_y0, draw_x1 - draw_x0, draw_y1 - draw_y0, fill=0)

    # ── GROUNDWATER LINE ──
    gw_pts = [(px(p["station"]), py(p["groundwater_elev"]))
              for p in pts if p.get("groundwater_elev") is not None]
    if len(gw_pts) >= 2:
        c.setStrokeColor(C_GW)
        c.setLineWidth(1.0)
        c.setDash([4, 3])
        _draw_polyline(c, gw_pts)
        c.setDash([])

    # ── FOUNDATION LINE ──
    fd_pts = [(px(p["station"]), py(p["foundation_elev"]))
              for p in pts if p.get("foundation_elev") is not None]
    if len(fd_pts) >= 2:
        c.setStrokeColor(C_FOUND)
        c.setLineWidth(1.0)
        c.setDash([6, 2])
        _draw_polyline(c, fd_pts)
        c.setDash([])

    # ── GROUND LINE ── (filled area below)
    g_pts = [(px(p["station"]), py(p["ground_elev"]))
             for p in pts if p.get("ground_elev") is not None]
    if len(g_pts) >= 2:
        # Fill
        fill_path = g_pts + [(g_pts[-1][0], draw_y0), (g_pts[0][0], draw_y0)]
        c.setFillColor(HexColor("#E1F5EE"))
        p_obj = c.beginPath()
        p_obj.moveTo(*fill_path[0])
        for pt in fill_path[1:]:
            p_obj.lineTo(*pt)
        p_obj.close()
        c.drawPath(p_obj, fill=1, stroke=0)
        # Line
        c.setStrokeColor(C_GROUND)
        c.setLineWidth(1.5)
        _draw_polyline(c, g_pts)

    # ── DESIGN LINE ──
    d_pts = [(px(p["station"]), py(p["design_elev"]))
             for p in pts if p.get("design_elev") is not None]
    if len(d_pts) >= 2:
        c.setStrokeColor(C_DESIGN)
        c.setLineWidth(2.5)
        _draw_polyline(c, d_pts)

    # ── SLOPE LABELS ──
    for seg in slopes:
        mx = px(seg["mid_station"])
        seg_d = [(px(p["station"]), py(p.get("design_elev") or p.get("ground_elev", e_min)))
                 for p in pts
                 if seg["from_station"] <= p["station"] <= seg["to_station"]
                 and (p.get("design_elev") or p.get("ground_elev")) is not None]
        if seg_d:
            my = max(y for _, y in seg_d) + 4*mm
        else:
            my = draw_y1 - 5*mm
        my = min(my, draw_y1 - 3*mm)
        bw, bh = 16*mm, 5*mm
        c.setFillColor(C_SLOPE_BG)
        c.setStrokeColor(C_SLOPE_FG)
        c.setLineWidth(0.5)
        c.roundRect(mx - bw/2, my - bh/2, bw, bh, 1.5*mm, fill=1, stroke=1)
        c.setFillColor(C_SLOPE_FG)
        c.setFont(_F_BOLD, 7)
        c.drawCentredString(mx, my - 2, seg["slope_str"])
        if seg.get("warning"):
            c.setFillColor(HexColor("#E24B4A"))
            c.circle(mx + bw/2 + 2*mm, my, 2*mm, fill=1, stroke=0)

    # ── STRUCTURES ──
    for s in structures:
        if s.get("station") is None:
            continue
        x = px(s["station"])
        top_y = py(s["top_elev"]) if s.get("top_elev") is not None else draw_y1
        bot_y = py(s["invert_elev"]) if s.get("invert_elev") is not None else draw_y0
        w = 4*mm
        c.setFillColor(HexColor("#FAECE7"))
        c.setStrokeColor(C_MH)
        c.setLineWidth(1.2)
        c.rect(x - w/2, bot_y, w, top_y - bot_y, fill=1, stroke=1)
        c.setFillColor(C_MH)
        c.setFont(_F_BOLD, 6.5)
        c.drawCentredString(x, top_y + 2*mm, str(s.get("id", "")))
        if s.get("invert_elev") is not None:
            c.setFont(_F, 6)
            c.drawCentredString(x, bot_y - 3*mm, f"▽{s['invert_elev']:.2f}")

    # ── CROSSINGS ──
    for cr in crossings:
        if cr.get("station") is None:
            continue
        x = px(cr["station"])
        top_y = py(cr["top_elev"]) if cr.get("top_elev") is not None else draw_y1
        bot_y = py(cr["bottom_elev"]) if cr.get("bottom_elev") is not None else draw_y0
        c.setStrokeColor(C_CROSS)
        c.setLineWidth(1.8)
        c.setDash([3, 2])
        c.line(x, bot_y, x, top_y)
        c.setDash([])
        c.setFillColor(C_CROSS)
        c.setFont(_F, 6)
        c.drawString(x + 1*mm, (top_y + bot_y)/2, cr.get("type","CR")[:6])

    # ── LEGEND ──
    lx = draw_x0 + 3*mm
    ly = draw_y1 - 6*mm
    legend_items = [
        (C_GROUND, 1.5, False, "Mặt đất tự nhiên"),
        (C_DESIGN, 2.5, False, "Cao độ thiết kế"),
        (C_FOUND,  1.0, True,  "Đáy móng"),
        (C_GW,     1.0, True,  "Mực nước ngầm"),
    ]
    for lc, lw, dashed, label in legend_items:
        c.setStrokeColor(lc)
        c.setLineWidth(lw)
        if dashed:
            c.setDash([4, 2])
        c.line(lx, ly, lx + 10*mm, ly)
        c.setDash([])
        c.setFillColor(C_TEXT)
        c.setFont(_F, 7)
        c.drawString(lx + 11*mm, ly - 2, label)
        lx += 42*mm

    # ── DATA TABLE ──
    _draw_data_table(c, pts, tick_pts, px, draw_y0, margin, draw_x0, draw_x1, table_zone)

    # ── TITLE BLOCK ──
    _draw_title(c, {}, settings, stats, margin, page_w, page_h, title_h,
                sheet_num=sheet_num, sheet_total=sheet_total,
                station_range=station_range, total_length=total_length)

    # ── Y AXIS TITLE ──
    c.saveState()
    c.setFont(_F_BOLD, 8)
    c.setFillColor(C_TEXT)
    c.translate(margin + 5*mm, (draw_y0 + draw_y1) / 2)
    c.rotate(90)
    c.drawCentredString(0, 0, "Cao độ (m)")
    c.restoreState()

    # ── MATCH LINES (for multi-sheet) ──
    if sheet_total > 1:
        _draw_match_lines(c, draw_x0, draw_x1, draw_y0, draw_y1,
                          sheet_num, sheet_total, s0, s1)

def _draw_polyline(c, pts):
    if len(pts) < 2:
        return
    p = c.beginPath()
    p.moveTo(*pts[0])
    for pt in pts[1:]:
        p.lineTo(*pt)
    c.drawPath(p, fill=0, stroke=1)

def _draw_data_table(c, pts, tick_pts, px, draw_y0, margin, draw_x0, draw_x1, table_zone):
    rows = [
        ("Lý trình", "station_label"),
        ("C.Đ mặt đất", "ground_elev"),
        ("C.Đ thiết kế", "design_elev"),
        ("Chiều sâu (m)", "cover_depth"),
        ("M.N ngầm (m)", "groundwater_elev"),
    ]
    row_h = (table_zone - 5*mm) / len(rows)
    label_w = draw_x0 - margin - 2*mm
    y_top = draw_y0 - 1*mm

    c.setFont(_F, 7)
    for i, (row_name, field) in enumerate(rows):
        y = y_top - (i + 1) * row_h
        # header
        c.setFillColor(C_TABLE_HDR)
        c.setStrokeColor(HexColor("#AFA9EC"))
        c.setLineWidth(0.4)
        c.rect(margin, y, label_w, row_h, fill=1, stroke=1)
        c.setFillColor(colors.white)
        c.setFont(_F_BOLD, 6.5)
        c.drawString(margin + 1.5*mm, y + row_h/2 - 2.5, row_name)
        # data cells
        c.setFont(_F, 6.5)
        for p in tick_pts:
            x = px(p["station"])
            val = p.get(field)
            if field == "station_label":
                txt = str(val or "")
            elif isinstance(val, float) and val is not None:
                txt = f"{val:.3f}"
            else:
                txt = "–"
            c.setFillColor(C_TABLE_BG if i % 2 == 0 else colors.white)
            c.setStrokeColor(C_GRID)
            c.setLineWidth(0.3)
            # Compute cell width
            next_ticks = [q for q in tick_pts if q["station"] > p["station"]]
            if next_ticks:
                cw = px(next_ticks[0]["station"]) - x
            else:
                cw = (draw_x1 - draw_x0) / max(len(tick_pts), 1)
            c.rect(x, y, cw, row_h, fill=1, stroke=1)
            c.setFillColor(C_TEXT)
            if field == "station_label":
                c.saveState()
                c.translate(x + cw/2, y + 1.5*mm)
                c.rotate(90)
                c.drawCentredString(0, 0, txt)
                c.restoreState()
            else:
                c.drawCentredString(x + cw/2, y + row_h/2 - 2.5, txt)

def _draw_match_lines(c, x0, x1, y0, y1, sheet_num, sheet_total, s0, s1):
    """Draw match-line markers at left edge (if not first sheet) and right edge (if not last)."""
    def vertical_match(x, label):
        c.setStrokeColor(HexColor("#D85A30"))
        c.setLineWidth(1.2)
        c.setDash([6, 3])
        c.line(x, y0, x, y1)
        c.setDash([])
        # Label box at top
        c.setFillColor(HexColor("#D85A30"))
        c.setStrokeColor(HexColor("#D85A30"))
        c.rect(x - 22*mm, y1 + 2*mm, 44*mm, 5*mm, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont(_F_BOLD, 7)
        c.drawCentredString(x, y1 + 3.5*mm, label)

    if sheet_num > 1:
        vertical_match(x0, f"KHỚP TỜ {sheet_num - 1} tại lý trình {_fmt_sta(s0)}")
    if sheet_num < sheet_total:
        vertical_match(x1, f"KHỚP TỜ {sheet_num + 1} tại lý trình {_fmt_sta(s1)}")


def _fmt_sta(m):
    km = int(m // 1000)
    rem = m - km * 1000
    return f"{km}+{rem:07.2f}"


def _draw_title(c, profile, settings, stats, margin, page_w, page_h, title_h,
                sheet_num=1, sheet_total=1, station_range=None, total_length=None):
    y_top = page_h - margin
    y_bot = y_top - title_h
    template = settings.get("template_name", "drainage_standard")
    TEMPLATE_NAMES = {
        "drainage_standard": "Thoát nước",
        "water_supply": "Cấp nước",
        "road": "Giao thông",
        "cable_underground": "Cáp ngầm",
        "utility_tunnel": "Utility Tunnel",
    }
    tmpl_vn = TEMPLATE_NAMES.get(template, template)

    # Background
    c.setFillColor(HexColor("#F1EFE8"))
    c.setStrokeColor(C_TEXT)
    c.setLineWidth(0.8)
    c.rect(margin, y_bot, page_w - 2*margin, title_h, fill=1, stroke=1)

    # Left: app name + template
    c.setFillColor(HexColor("#3C3489"))
    c.setFont(_F_BOLD, 14)
    c.drawString(margin + 5*mm, y_bot + title_h - 10*mm, "InfraProfile AI")
    c.setFont(_F, 8)
    c.setFillColor(C_TEXT)
    c.drawString(margin + 5*mm, y_bot + title_h - 16*mm, f"Loại công trình: {tmpl_vn}")
    c.drawString(margin + 5*mm, y_bot + title_h - 21*mm, "TRẮC DỌC THEO TUYẾN")
    if sheet_total > 1 and station_range:
        s0, s1 = station_range
        c.setFont(_F_BOLD, 9)
        c.setFillColor(HexColor("#D85A30"))
        c.drawString(margin + 5*mm, y_bot + title_h - 26*mm,
                     f"TỜ {sheet_num}/{sheet_total}  •  {_fmt_sta(s0)} → {_fmt_sta(s1)}")

    # Center stats
    cx = page_w / 2
    c.setFont(_F_BOLD, 8)
    c.setFillColor(C_TABLE_HDR)
    c.drawCentredString(cx, y_bot + title_h - 7*mm, f"Chiều dài tuyến: {stats.get('total_length',0):.1f} m")
    c.setFont(_F, 7.5)
    c.setFillColor(C_TEXT)
    c.drawCentredString(cx, y_bot + title_h - 13*mm,
        f"Cao độ mặt đất: {stats.get('ground_min','–')} ÷ {stats.get('ground_max','–')} m")
    c.drawCentredString(cx, y_bot + title_h - 19*mm,
        f"Cao độ thiết kế: {stats.get('design_min','–')} ÷ {stats.get('design_max','–')} m")
    c.drawCentredString(cx, y_bot + title_h - 25*mm,
        f"Số đoạn dốc: {stats.get('slope_count',0)}  |  Số điểm: {stats.get('point_count',0)}")

    # Right: scales
    rx = page_w - margin - 55*mm
    c.setFont(_F_BOLD, 8)
    c.setFillColor(C_TABLE_HDR)
    c.drawString(rx, y_bot + title_h - 7*mm, "Tỉ lệ bản vẽ")
    c.setFont(_F, 8)
    c.setFillColor(C_TEXT)
    c.drawString(rx, y_bot + title_h - 13*mm,
        f"Ngang: 1:{int(settings.get('horizontal_scale',1000))}")
    c.drawString(rx, y_bot + title_h - 19*mm,
        f"Dọc:   1:{int(settings.get('vertical_scale',100))}")
    c.setFont(_F, 7)
    c.setFillColor(HexColor("#888780"))
    c.drawString(rx, y_bot + 3*mm, "Generated by InfraProfile AI")

def _nice_step(approx):
    steps = [0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 2.5, 5.0, 10.0]
    for s in steps:
        if s >= approx:
            return s
    return 10.0
