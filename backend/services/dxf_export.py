"""
DXF Export – InfraProfile AI Phase 2
Uses template_engine for layer/style config and block_engine for structure symbols.
"""
import ezdxf
import os, math
from ezdxf.enums import TextEntityAlignment

from services.template_engine import (
    load_template, merge_settings, get_layer_defs,
    get_block_spec, get_crossing_block_spec,
    get_text_height, get_table_rows,
)
from services.block_engine import draw_structure, draw_crossing


def export_dxf(profile, settings, output_dir):
    pts        = profile["points"]
    slopes     = profile.get("slopes", [])
    structures = profile.get("structures", [])
    crossings  = profile.get("crossings", [])

    if not pts:
        raise ValueError("Không có điểm profile")

    tmpl_id  = settings.get("template_name", "drainage_standard")
    template = load_template(tmpl_id)
    template = merge_settings(template, settings)
    drawing  = template["drawing"]
    h_scale  = float(drawing.get("horizontal_scale", 1000))
    v_scale  = float(drawing.get("vertical_scale",   100))
    slope_unit = drawing.get("slope_unit", "permille")

    doc = ezdxf.new(dxfversion="R2018")
    doc.units = 6
    doc.header["$INSUNITS"] = 6

    for lt in ["CENTER2", "DASHED2", "HIDDEN2", "PHANTOM2", "DASHED", "PHANTOM"]:
        try:
            doc.linetypes.new(lt, dxfattribs={"description": lt})
        except:
            pass

    for name, color, linetype, lineweight in get_layer_defs(template):
        try:
            doc.layers.new(name, dxfattribs={"color": color, "lineweight": lineweight, "linetype": "CONTINUOUS"})
        except:
            pass

    for sname, sspec in template.get("text_styles", {}).items():
        try:
            doc.styles.new(sname, dxfattribs={"font": sspec.get("font","romans.shx"), "height": 0})
        except:
            pass

    msp = doc.modelspace()

    stations = [p["station"] for p in pts]
    s0 = stations[0]

    all_elvs = [p[f] for p in pts
                for f in ["ground_elev","design_elev","groundwater_elev","foundation_elev"]
                if p.get(f) is not None]
    e_min = min(all_elvs) - 0.5 if all_elvs else 0
    e_max = max(all_elvs) + 1.0 if all_elvs else 10

    def sx(station):
        return (station - s0) / h_scale * 1000

    def sy(elev):
        return (elev - e_min) / v_scale * 1000

    x_left  = sx(stations[0])
    x_right = sx(stations[-1])
    y_bot   = sy(e_min)
    y_top   = sy(e_max)

    _draw_grid(msp, pts, sx, sy, e_min, e_max, x_left, x_right,
               get_text_height(template, "elev_label"))

    msp.add_lwpolyline(
        [(x_left,y_bot),(x_right,y_bot),(x_right,y_top),(x_left,y_top),(x_left,y_bot)],
        dxfattribs={"layer":"PROFILE_GRID","color":256,"lineweight":25})

    _draw_profile_lines(msp, pts, sx, sy)

    th_slope = get_text_height(template, "slope_label")
    _draw_slope_labels(msp, pts, slopes, sx, sy, e_max, slope_unit, th_slope)

    th_st = get_text_height(template, "station_label")
    _draw_station_labels(msp, pts, sx, sy, e_min, th_st)

    th_id  = get_text_height(template, "struct_id")
    th_inv = get_text_height(template, "invert_elev")
    for s in structures:
        if s.get("station") is None:
            continue
        x    = sx(s["station"])
        spec = get_block_spec(template, s.get("type","MANHOLE"))
        if spec is None:
            continue
        top_y = sy(s["top_elev"])    if s.get("top_elev")    is not None else y_top
        bot_y = sy(s["invert_elev"]) if s.get("invert_elev") is not None else y_bot
        draw_structure(msp, doc, s, spec, x, top_y, bot_y, th_id, th_inv)

    for cr in crossings:
        if cr.get("station") is None:
            continue
        x    = sx(cr["station"])
        spec = get_crossing_block_spec(template, cr.get("type","OTHER"))
        top_y = sy(cr["top_elev"])    if cr.get("top_elev")    is not None else y_top
        bot_y = sy(cr["bottom_elev"]) if cr.get("bottom_elev") is not None else y_bot
        draw_crossing(msp, cr, spec, x, top_y, bot_y, th_inv)

    table_rows = get_table_rows(template)
    th_tbl     = get_text_height(template, "table_data")
    th_hdr     = get_text_height(template, "table_header")
    _draw_data_table(msp, pts, slopes, table_rows, sx, y_bot, th_tbl, th_hdr)

    _draw_title_block(msp, profile, template, settings)

    out_path = os.path.join(output_dir, "infraprofile_output.dxf")
    doc.saveas(out_path)
    return out_path


def _draw_grid(msp, pts, sx, sy, e_min, e_max, x_left, x_right, th):
    e_step = _nice_step((e_max - e_min) / 8)
    eg = math.floor(e_min / e_step) * e_step
    while eg <= e_max + e_step * 0.01:
        y = sy(eg)
        msp.add_line((x_left, y), (x_right, y),
                     dxfattribs={"layer":"PROFILE_GRID","color":256})
        msp.add_text(f"{eg:.2f}", dxfattribs={
            "layer":"PROFILE_TEXT","height":th,"color":256
        }).set_placement((x_left - th*2.5, y), align=TextEntityAlignment.RIGHT)
        eg = round(eg + e_step, 6)
    tick_every = max(1, len(pts) // 25)
    for p in pts[::tick_every]:
        x = sx(p["station"])
        msp.add_line((x, sy(e_min)), (x, sy(e_max)),
                     dxfattribs={"layer":"PROFILE_GRID","color":256})


def _draw_profile_lines(msp, pts, sx, sy):
    def _pl(field, layer, lw):
        plist = [(sx(p["station"]), sy(p[field])) for p in pts if p.get(field) is not None]
        if len(plist) >= 2:
            msp.add_lwpolyline(plist, dxfattribs={"layer":layer,"color":256,"lineweight":lw})
    _pl("ground_elev",      "PROFILE_GROUND",    25)
    _pl("design_elev",      "PROFILE_DESIGN",    50)
    _pl("groundwater_elev", "PROFILE_GW",        18)
    _pl("foundation_elev",  "PROFILE_FOUNDATION",25)


def _draw_slope_labels(msp, pts, slopes, sx, sy, e_max, slope_unit, th):
    # Only draw slope label if segment is wide enough to fit text
    min_seg_w = th * 8  # need at least 8× text height to fit "-10.00‰"
    for seg in slopes:
        seg_w = sx(seg["to_station"]) - sx(seg["from_station"])
        if seg_w < min_seg_w:
            continue  # skip - too narrow, would overlap
        mx = sx(seg["mid_station"])
        seg_pts = [p for p in pts
                   if seg["from_station"] <= p["station"] <= seg["to_station"]
                   and p.get("design_elev") is not None]
        my = (max(sy(p["design_elev"]) for p in seg_pts) + th*2) if seg_pts else sy(e_max)-th
        msp.add_text(seg["slope_str"], dxfattribs={
            "layer":"PROFILE_SLOPE_LABEL","height":th,"color":256
        }).set_placement((mx, my), align=TextEntityAlignment.CENTER)


def _draw_station_labels(msp, pts, sx, sy, e_min, th):
    # Select stations with minimum spacing so labels don't overlap
    # Station label "0+280.000" rotated 90° needs ~th*7 height = ~th*7 horizontal space
    min_spacing = max(th * 8, 10.0)
    y_tick = sy(e_min)
    last_x = float('-inf')
    filtered = []
    for p in pts:
        x = sx(p["station"])
        if x - last_x >= min_spacing:
            filtered.append(p)
            last_x = x
    if pts[-1] not in filtered:
        filtered.append(pts[-1])
    for p in filtered:
        x = sx(p["station"])
        msp.add_line((x, y_tick), (x, y_tick - th),
                     dxfattribs={"layer":"ALIGNMENT_STATION","color":256})
        msp.add_text(p["station_label"], dxfattribs={
            "layer":"PROFILE_TEXT","height":th*0.8,"color":256,"rotation":90
        }).set_placement((x, y_tick - th*1.5), align=TextEntityAlignment.TOP_CENTER)


def _draw_data_table(msp, pts, slopes, table_rows, sx, y_top, th, th_hdr):
    row_h = max(th * 4.0, 7.0)  # min 7mm row height
    lbl_w = 55.0

    # ── Smart tick selection: ensure minimum column width so text fits ────────
    # Minimum column width = enough to fit the widest expected value
    # A 7-char number at height th*0.8 needs ~th*0.8*0.7*7 ≈ th*4 wide
    min_col_w = max(th * 5.0, 8.0)  # at least 8mm or 5× text height

    tick_pts = [pts[0]]
    for p in pts[1:]:
        col_w = sx(p["station"]) - sx(tick_pts[-1]["station"])
        if col_w >= min_col_w:
            tick_pts.append(p)
    # Always include last point
    if tick_pts[-1] is not pts[-1]:
        tick_pts.append(pts[-1])

    y = y_top - th
    for field, label in table_rows:
        y_bot = y - row_h
        x_start = sx(tick_pts[0]["station"])
        msp.add_lwpolyline(
            [(x_start-lbl_w,y_bot),(x_start,y_bot),(x_start,y),(x_start-lbl_w,y),(x_start-lbl_w,y_bot)],
            dxfattribs={"layer":"TABLE_BORDER","color":256})
        msp.add_text(label, dxfattribs={
            "layer":"TABLE_HEADER","height":th_hdr*0.75,"color":256
        }).set_placement((x_start - lbl_w + th, y - row_h/2),
                         align=TextEntityAlignment.LEFT)
        for i, p in enumerate(tick_pts):
            x   = sx(p["station"])
            nxt = tick_pts[i+1] if i+1 < len(tick_pts) else None
            cw  = sx(nxt["station"]) - x if nxt else lbl_w
            msp.add_line((x, y_bot), (x, y),
                         dxfattribs={"layer":"TABLE_BORDER","color":256})
            val = _get_table_val(p, slopes, field)
            if val and val != "–":
                msp.add_text(str(val), dxfattribs={
                    "layer":"TABLE_TEXT","height":th*0.8,"color":256,
                    "rotation": 90 if field=="station_label" else 0,
                }).set_placement(
                    (x+cw/2, y_bot+(th if field=="station_label" else row_h/2)),
                    align=TextEntityAlignment.BOTTOM_CENTER if field=="station_label"
                           else TextEntityAlignment.CENTER)
        msp.add_line((x_start, y_bot), (sx(tick_pts[-1]["station"]), y_bot),
                     dxfattribs={"layer":"TABLE_BORDER","color":256})
        y = y_bot


def _get_table_val(p, slopes, field):
    if field == "slope_label":
        for seg in slopes:
            if seg["from_station"] <= p["station"] <= seg["to_station"]:
                return seg["slope_str"]
        return "–"
    v = p.get(field)
    if v is None:
        return "–"
    if field == "station_label":
        return str(v)
    try:
        return f"{float(v):.3f}"
    except:
        return str(v)


def _draw_title_block(msp, profile, template, settings):
    stats  = profile.get("stats", {})
    tb     = template.get("title_block", {})
    tw     = tb.get("width", 180)
    th_blk = tb.get("height", 55)
    meta   = template.get("title_meta", {})
    x0, y0 = -60, -th_blk - 20

    msp.add_lwpolyline(
        [(x0,y0),(x0+tw,y0),(x0+tw,y0+th_blk),(x0,y0+th_blk),(x0,y0)],
        dxfattribs={"layer":"TITLE_BLOCK","color":256,"lineweight":50})
    msp.add_text("InfraProfile AI", dxfattribs={"layer":"TITLE_TEXT","height":5.0,"color":256}
    ).set_placement((x0+5, y0+th_blk-10))
    msp.add_text(f"Template: {template.get('name','')}", dxfattribs={
        "layer":"TITLE_TEXT","height":2.5,"color":256
    }).set_placement((x0+5, y0+th_blk-18))

    for i, line in enumerate([
        f"Chiều dài: {stats.get('total_length',0):.1f}m",
        f"Điểm: {stats.get('point_count',0)}  Dốc: {stats.get('slope_count',0)}",
        f"Ngang 1:{int(settings.get('horizontal_scale',1000))}  Dọc 1:{int(settings.get('vertical_scale',100))}",
    ]):
        msp.add_text(line, dxfattribs={"layer":"TITLE_TEXT","height":2.2,"color":256}
        ).set_placement((x0+5, y0+th_blk-26-i*5))

    for fd in tb.get("fields", []):
        val = meta.get(fd.get("key",""), "")
        if val:
            msp.add_text(f"{fd.get('label','')}: {val}", dxfattribs={
                "layer":"TITLE_TEXT","height":fd.get("height",2.2),"color":256
            }).set_placement((x0+fd.get("x",5), y0+fd.get("y",5)))

    msp.add_text("Generated by InfraProfile AI – Phase 2", dxfattribs={
        "layer":"TITLE_TEXT","height":1.8,"color":8
    }).set_placement((x0+5, y0+3))


def _nice_step(approx):
    for s in [0.05,0.1,0.2,0.25,0.5,1,2,2.5,5,10,20,50]:
        if s >= approx:
            return s
    return 10.0
