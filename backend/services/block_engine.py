"""
Block Engine – InfraProfile AI Phase 2
Draws all structure symbols (hố ga, cống, giao cắt, van...) into ezdxf modelspace.
Each symbol_type maps to a precise CAD drawing routine.
"""
import math
import ezdxf
from ezdxf.enums import TextEntityAlignment
from typing import Dict, Any, Optional, Tuple


# ─── MAIN ENTRY POINT ─────────────────────────────────────────────────────────

def draw_structure(msp, doc, struct: Dict, block_spec: Dict,
                   sx: float, top_y: float, bot_y: float,
                   text_height: float = 2.0, elev_text_h: float = 1.5):
    """
    Draw a single structure symbol into modelspace.

    Args:
        msp:        ezdxf modelspace
        doc:        ezdxf document (for block definitions)
        struct:     structure dict {id, type, station, top_elev, invert_elev, diameter, ...}
        block_spec: from template_engine.get_block_spec()
        sx:         screen X coordinate (in DXF model units)
        top_y:      screen Y for top_elev
        bot_y:      screen Y for invert_elev / bottom
        text_height: height for ID label
        elev_text_h: height for elevation annotations
    """
    sym_type = block_spec.get("symbol_type", "rectangle_with_cross")
    layer    = block_spec.get("layer", "STRUCT_MANHOLE")
    txt_layer = block_spec.get("text_layer", "PROFILE_TEXT")

    # Ensure block definition exists in the document
    _ensure_block_def(doc, block_spec)

    fn = _SYMBOL_DISPATCH.get(sym_type, _draw_rectangle_with_cross)
    fn(msp, struct, block_spec, sx, top_y, bot_y, layer, txt_layer,
       text_height, elev_text_h)


def draw_crossing(msp, crossing: Dict, block_spec: Dict,
                  sx: float, top_y: float, bot_y: float,
                  elev_text_h: float = 1.5):
    """Draw a crossing infrastructure symbol."""
    sym_type = block_spec.get("symbol_type", "crossing_generic")
    layer    = block_spec.get("layer", "STRUCT_CROSSING")
    txt_layer = block_spec.get("text_layer", "PROFILE_TEXT")

    fn = _CROSS_DISPATCH.get(sym_type, _draw_crossing_generic)
    fn(msp, crossing, block_spec, sx, top_y, bot_y, layer, txt_layer, elev_text_h)


# ─── STRUCTURE SYMBOL RENDERERS ───────────────────────────────────────────────

def _draw_rectangle_with_cross(msp, s, spec, sx, top_y, bot_y,
                                layer, txt_layer, th, eth):
    """Standard manhole: filled rectangle + diagonal cross inside."""
    w = spec.get("width", 1.2) * 2   # half-width each side in model units
    # Outer box
    pts = [(sx-w, bot_y),(sx+w, bot_y),(sx+w, top_y),(sx-w, top_y),(sx-w, bot_y)]
    msp.add_lwpolyline(pts, dxfattribs={"layer": layer, "color": 256, "lineweight": 35})

    # Diagonal cross inside
    msp.add_line((sx-w, bot_y), (sx+w, top_y),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    msp.add_line((sx+w, bot_y), (sx-w, top_y),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 18})

    # Hatch fill (gray solid)
    try:
        hatch = msp.add_hatch(color=8, dxfattribs={"layer": "STRUCT_HATCH"})
        hatch.paths.add_polyline_path(
            [(sx-w, bot_y),(sx+w, bot_y),(sx+w, top_y),(sx-w, top_y)],
            is_closed=True)
        hatch.set_solid_fill()
    except:
        pass

    _add_struct_labels(msp, s, spec, sx, top_y, bot_y, txt_layer, th, eth)


def _draw_circle(msp, s, spec, sx, top_y, bot_y,
                 layer, txt_layer, th, eth):
    """Inspection pit: simple circle at invert level."""
    r = spec.get("radius", 0.5) * 2
    cy = bot_y
    msp.add_circle((sx, cy), r,
                   dxfattribs={"layer": layer, "color": 256, "lineweight": 25})
    msp.add_line((sx, cy - r), (sx, top_y),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 25})
    _add_struct_labels(msp, s, spec, sx, top_y, bot_y, txt_layer, th, eth)


def _draw_circle_pipe(msp, s, spec, sx, top_y, bot_y,
                      layer, txt_layer, th, eth):
    """Pipe round: two circles (cross-section view) at invert level."""
    diam_mm = s.get("diameter") or 600
    # Scale diameter to drawing units (assume 1 unit = 1m, diameter in mm)
    r_m = (diam_mm / 1000.0) / 2 * 2   # *2 for DXF scale exaggeration
    cy = bot_y + r_m
    # Outer circle
    msp.add_circle((sx, cy), r_m,
                   dxfattribs={"layer": layer, "color": 256, "lineweight": 35})
    # Inner circle (wall thickness ~10%)
    msp.add_circle((sx, cy), r_m * 0.85,
                   dxfattribs={"layer": layer, "color": 256, "lineweight": 9})

    # Crown line up to design level if different
    if top_y < cy - r_m - 0.1:
        msp.add_line((sx, cy + r_m), (sx, top_y),
                     dxfattribs={"layer": layer, "color": 256, "lineweight": 18})

    # Diameter annotation
    if spec.get("show_diameter", True) and diam_mm:
        msp.add_text(f"Ø{int(diam_mm)}", dxfattribs={
            "layer": txt_layer, "height": eth, "color": 256
        }).set_placement((sx, cy - r_m - eth * 2),
                         align=TextEntityAlignment.CENTER)

    _add_struct_labels(msp, s, spec, sx, top_y, bot_y, txt_layer, th, eth)


def _draw_rectangle_pipe(msp, s, spec, sx, top_y, bot_y,
                         layer, txt_layer, th, eth):
    """Box culvert: rectangle cross-section."""
    w_m = (s.get("width") or 1.0) * 2
    h_m = (s.get("height") or 1.0) * 2
    # Outer box
    pts = [(sx-w_m/2, bot_y),(sx+w_m/2, bot_y),
           (sx+w_m/2, bot_y+h_m),(sx-w_m/2, bot_y+h_m),(sx-w_m/2, bot_y)]
    msp.add_lwpolyline(pts, dxfattribs={"layer": layer, "color": 256, "lineweight": 35})
    # Inner box (wall)
    wall = 0.1
    pts2 = [(sx-w_m/2+wall, bot_y+wall),(sx+w_m/2-wall, bot_y+wall),
            (sx+w_m/2-wall, bot_y+h_m-wall),(sx-w_m/2+wall, bot_y+h_m-wall),
            (sx-w_m/2+wall, bot_y+wall)]
    msp.add_lwpolyline(pts2, dxfattribs={"layer": layer, "color": 256, "lineweight": 9})
    if spec.get("show_dimensions", True):
        msp.add_text(f"{int(s.get('width',1)*1000)}×{int(s.get('height',1)*1000)}",
                     dxfattribs={"layer": txt_layer, "height": eth, "color": 256}
        ).set_placement((sx, bot_y - eth*2.5), align=TextEntityAlignment.CENTER)
    _add_struct_labels(msp, s, spec, sx, top_y, bot_y, txt_layer, th, eth)


def _draw_diamond(msp, s, spec, sx, top_y, bot_y,
                  layer, txt_layer, th, eth):
    """Valve box: diamond symbol (water supply)."""
    sz = spec.get("size", 1.5) * 2
    cx, cy = sx, (top_y + bot_y) / 2
    pts = [(cx, cy+sz), (cx+sz/2, cy), (cx, cy-sz), (cx-sz/2, cy), (cx, cy+sz)]
    msp.add_lwpolyline(pts, dxfattribs={"layer": layer, "color": 256, "lineweight": 35})
    msp.add_line((cx-sz/2, cy), (cx+sz/2, cy),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    # Vertical stem
    if top_y < cy - sz - 0.5:
        msp.add_line((cx, cy+sz), (cx, top_y),
                     dxfattribs={"layer": layer, "color": 256, "lineweight": 25})
    _add_struct_labels(msp, s, spec, sx, top_y, bot_y, txt_layer, th, eth)


def _draw_triangle_up(msp, s, spec, sx, top_y, bot_y,
                      layer, txt_layer, th, eth):
    """Air valve / exhaust: upward triangle."""
    sz = spec.get("size", 1.0) * 2
    cy = bot_y
    pts = [(sx, cy+sz), (sx+sz/2, cy), (sx-sz/2, cy), (sx, cy+sz)]
    msp.add_lwpolyline(pts, dxfattribs={"layer": layer, "color": 256, "lineweight": 25})
    _add_struct_labels(msp, s, spec, sx, cy+sz+1, bot_y, txt_layer, th, eth)


def _draw_circle_with_line(msp, s, spec, sx, top_y, bot_y,
                           layer, txt_layer, th, eth):
    """Road culvert inlet: circle with vertical centerline."""
    w = spec.get("width", 1.5) * 2
    cy = (top_y + bot_y) / 2
    r = abs(top_y - bot_y) / 2
    msp.add_circle((sx, cy), r,
                   dxfattribs={"layer": layer, "color": 256, "lineweight": 35})
    msp.add_line((sx, bot_y), (sx, top_y),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    msp.add_line((sx-r, cy), (sx+r, cy),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    _add_struct_labels(msp, s, spec, sx, top_y, bot_y, txt_layer, th, eth)


# ─── CROSSING RENDERERS ───────────────────────────────────────────────────────

def _draw_crossing_pipe(msp, cr, spec, sx, top_y, bot_y,
                        layer, txt_layer, eth):
    """Water/sewer pipe crossing: double line with hatching."""
    pipe_h = max(0.3, abs(top_y - bot_y))
    # Two parallel lines representing pipe walls
    msp.add_line((sx, bot_y), (sx, top_y),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 35})
    # Side markers (short horizontal ticks)
    tick = 1.2
    for y in [top_y, bot_y, (top_y+bot_y)/2]:
        msp.add_line((sx-tick, y), (sx+tick, y),
                     dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    # Label
    _add_crossing_label(msp, cr, sx, top_y, bot_y, txt_layer, eth)


def _draw_crossing_cable(msp, cr, spec, sx, top_y, bot_y,
                         layer, txt_layer, eth):
    """Power/telecom cable crossing: dashed line with X markers."""
    # Dashed central line
    msp.add_line((sx, bot_y), (sx, top_y),
                 dxfattribs={"layer": layer, "color": 256,
                             "lineweight": 25, "linetype": "DASHED"})
    # X symbol at mid point
    mid = (top_y + bot_y) / 2
    sz = 0.8
    msp.add_line((sx-sz, mid-sz), (sx+sz, mid+sz),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    msp.add_line((sx+sz, mid-sz), (sx-sz, mid+sz),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    _add_crossing_label(msp, cr, sx, top_y, bot_y, txt_layer, eth)


def _draw_crossing_generic(msp, cr, spec, sx, top_y, bot_y,
                            layer, txt_layer, eth):
    """Generic crossing: simple dashed line."""
    msp.add_line((sx, bot_y), (sx, top_y),
                 dxfattribs={"layer": layer, "color": 256, "lineweight": 25})
    tick = 1.0
    for y in [top_y, bot_y]:
        msp.add_line((sx-tick, y), (sx+tick, y),
                     dxfattribs={"layer": layer, "color": 256, "lineweight": 18})
    _add_crossing_label(msp, cr, sx, top_y, bot_y, txt_layer, eth)


# ─── LABEL HELPERS ────────────────────────────────────────────────────────────

def _add_struct_labels(msp, s, spec, sx, top_y, bot_y,
                       txt_layer, th, eth):
    """Add ID label above, invert elevation below, top elevation if needed."""
    struct_id = str(s.get("id", ""))
    if spec.get("show_id", True) and struct_id:
        msp.add_text(struct_id, dxfattribs={
            "layer": txt_layer, "height": th, "color": 256
        }).set_placement((sx, top_y + th * 1.5),
                         align=TextEntityAlignment.CENTER)

    if spec.get("show_invert_elev", True) and s.get("invert_elev") is not None:
        msp.add_text(f"▽{s['invert_elev']:.3f}", dxfattribs={
            "layer": txt_layer, "height": eth, "color": 256
        }).set_placement((sx, bot_y - eth * 2.2),
                         align=TextEntityAlignment.CENTER)

    if spec.get("show_top_elev", False) and s.get("top_elev") is not None:
        msp.add_text(f"△{s['top_elev']:.3f}", dxfattribs={
            "layer": txt_layer, "height": eth, "color": 256
        }).set_placement((sx + 0.8, top_y + eth * 0.5),
                         align=TextEntityAlignment.LEFT)


def _add_crossing_label(msp, cr, sx, top_y, bot_y, txt_layer, eth):
    """Add crossing type + owner label."""
    ctype = str(cr.get("type","CR"))[:8]
    owner = str(cr.get("owner",""))[:10]
    note  = str(cr.get("note",""))[:12]
    label = f"{ctype}"
    if owner and owner not in ("nan","None","–"):
        label += f"\n{owner}"
    # Multi-line via MTEXT
    mid_y = (top_y + bot_y) / 2
    msp.add_text(ctype, dxfattribs={
        "layer": txt_layer, "height": eth, "color": 256, "rotation": 90
    }).set_placement((sx + 1.0, mid_y), align=TextEntityAlignment.BOTTOM_LEFT)
    if owner and owner not in ("nan","None","–",""):
        msp.add_text(owner, dxfattribs={
            "layer": txt_layer, "height": eth * 0.85, "color": 256, "rotation": 90
        }).set_placement((sx + 1.0 + eth * 1.5, mid_y),
                         align=TextEntityAlignment.BOTTOM_LEFT)


# ─── BLOCK DEFINITION CACHE ───────────────────────────────────────────────────

_DEFINED_BLOCKS = set()

def _ensure_block_def(doc, spec: Dict):
    """
    Register the block definition in the DXF document once.
    Subsequent calls for the same block_name are no-ops.
    """
    bname = spec.get("block_name", "STRUCT_BLOCK")
    if bname in _DEFINED_BLOCKS:
        return
    try:
        if bname not in doc.blocks:
            blk = doc.blocks.new(bname)
            # Minimal block: just an attribute placeholder at origin
            blk.add_circle((0,0), 0.01,
                            dxfattribs={"layer": spec.get("layer","0"), "color": 256})
        _DEFINED_BLOCKS.add(bname)
    except:
        pass


# ─── DISPATCH TABLES ──────────────────────────────────────────────────────────

_SYMBOL_DISPATCH = {
    "rectangle_with_cross": _draw_rectangle_with_cross,
    "circle":               _draw_circle,
    "circle_pipe":          _draw_circle_pipe,
    "rectangle_pipe":       _draw_rectangle_pipe,
    "diamond":              _draw_diamond,
    "triangle_up":          _draw_triangle_up,
    "circle_with_line":     _draw_circle_with_line,
}

_CROSS_DISPATCH = {
    "crossing_pipe":    _draw_crossing_pipe,
    "crossing_cable":   _draw_crossing_cable,
    "crossing_generic": _draw_crossing_generic,
}
