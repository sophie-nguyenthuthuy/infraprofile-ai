"""
CAD Bridge Service – InfraProfile AI Phase 3
─────────────────────────────────────────────
Reads DXF/DWG mặt bằng and produces structured alignment + elevation data
that feeds directly into profile_engine.build_profile().

Pipeline:
  1. parse_dxf()            → raw entity inventory
  2. detect_polylines()     → candidate alignment polylines
  3. build_chainage()       → station → (x,y) map
  4. detect_blocks()        → manhole/structure INSERT entities
  5. detect_text_elevations()→ parse TEXT near the alignment
  6. detect_crossings()     → perpendicular crossing lines
  7. assemble_cad_data()    → final dict compatible with build_profile()
"""

import math, re
from typing import Dict, List, Optional, Tuple, Any
from collections import defaultdict

import ezdxf
from ezdxf.entities import LWPolyline, Insert, Text, MText, Line, Polyline
from shapely.geometry import LineString, Point, MultiLineString
from shapely.ops import nearest_points

# ─── PUBLIC API ───────────────────────────────────────────────────────────────

def parse_dxf_file(path: str) -> Dict:
    """
    Top-level: parse DXF and return a full inventory of useful entities.
    Returns {layers, polylines, inserts, texts, lines, stats}
    """
    try:
        doc = ezdxf.readfile(path)
    except Exception as e:
        raise ValueError(f"Không đọc được DXF: {e}")

    msp = doc.modelspace()
    inventory = _inventory_entities(msp)
    inventory["layer_names"] = sorted({e.dxf.layer for e in msp if hasattr(e.dxf, 'layer')})
    inventory["units"] = doc.units
    return inventory


def detect_alignments(inventory: Dict, config: Dict = None) -> List[Dict]:
    """
    Score and rank polylines as alignment candidates.
    config: {
        preferred_layers: [str],   # e.g. ["TUYEN_CHINH","ALIGNMENT"]
        min_length: float,          # minimum polyline length in DXF units
        max_candidates: int,
    }
    Returns [{id, layer, length, vertex_count, vertices, score}, ...]
    """
    cfg = config or {}
    preferred = [l.upper() for l in cfg.get("preferred_layers", [])]
    min_len = cfg.get("min_length", 5.0)
    max_cands = cfg.get("max_candidates", 10)

    candidates = []
    for i, pl in enumerate(inventory.get("polylines", [])):
        verts = pl["vertices"]
        if len(verts) < 2:
            continue
        length = _polyline_length(verts)
        if length < min_len:
            continue

        score = _score_alignment(pl, length, preferred)
        candidates.append({
            "id": i,
            "layer": pl["layer"],
            "length": round(length, 3),
            "vertex_count": len(verts),
            "vertices": verts,
            "score": score,
        })

    candidates.sort(key=lambda x: -x["score"])
    return candidates[:max_cands]


def build_chainage(vertices: List[Tuple[float,float]],
                   start_station: float = 0.0,
                   units_per_meter: float = 1.0) -> Dict:
    """
    Given polyline vertices, compute cumulative station distances.
    Returns {
        stations: [float],        # station values in metres
        coords:   [(x,y)],        # corresponding XY
        total_length: float,
        shapely_line: LineString,
    }
    """
    pts = [(v[0], v[1]) for v in vertices]
    line = LineString(pts)

    stations, coords = [start_station], [pts[0]]
    cum = start_station
    for i in range(1, len(pts)):
        d = math.hypot(pts[i][0]-pts[i-1][0], pts[i][1]-pts[i-1][1]) / units_per_meter
        cum += d
        stations.append(round(cum, 4))
        coords.append(pts[i])

    return {
        "stations": stations,
        "coords": coords,
        "total_length": round(cum - start_station, 3),
        "shapely_line": line,
    }


def map_station(shapely_line: LineString, x: float, y: float,
                units_per_meter: float = 1.0) -> Optional[float]:
    """
    Project point (x,y) onto the shapely_line and return its station (m).
    Returns None if the point is farther than 50m from the line.
    """
    pt = Point(x, y)
    dist_from_line = shapely_line.distance(pt)
    if dist_from_line / units_per_meter > 50:
        return None
    proj = shapely_line.project(pt)
    return round(proj / units_per_meter, 3)


def detect_structures(inventory: Dict, chainage: Dict,
                      buffer_m: float = 10.0,
                      block_name_map: Dict = None,
                      config: Dict = None) -> List[Dict]:
    """
    Find INSERT entities (blocks) near the alignment and map them to structures.
    block_name_map: {prefix → struct_type}  from template
    Returns [{id, type, station, x, y, top_elev, invert_elev, note, cad_block, cad_layer}, ...]
    """
    line = chainage["shapely_line"]
    bmap = block_name_map or _DEFAULT_BLOCK_MAP
    cfg = config or {}
    struct_layers = [l.upper() for l in cfg.get("structure_layers", [])]

    structures = []
    for ins in inventory.get("inserts", []):
        x, y = ins["x"], ins["y"]
        st = map_station(line, x, y)
        if st is None:
            continue
        # Layer filter if configured
        if struct_layers and ins["layer"].upper() not in struct_layers:
            continue

        struct_type = _resolve_block_type(ins["block_name"], bmap)
        structures.append({
            "id": ins.get("attribs", {}).get("id") or f"{struct_type[:2]}-{len(structures)+1:02d}",
            "type": struct_type,
            "station": st,
            "x": round(x, 3),
            "y": round(y, 3),
            "top_elev": None,     # filled by detect_text_elevations
            "invert_elev": None,  # filled by detect_text_elevations
            "diameter": None,
            "width": None,
            "height": None,
            "note": "",
            "cad_block": ins["block_name"],
            "cad_layer": ins["layer"],
        })

    structures.sort(key=lambda s: s["station"])
    return structures


def detect_text_elevations(inventory: Dict, chainage: Dict,
                           structures: List[Dict],
                           buffer_m: float = 15.0,
                           config: Dict = None) -> Tuple[List[Dict], List[Dict]]:
    """
    Parse TEXT entities near the alignment for:
      - Ground elevation at stations (numeric text near alignment)
      - Structure elevations (± prefix → top, ▽ prefix → invert)
      - Station labels (0+000 format)

    Returns (alignment_points, updated_structures)
    """
    line = chainage["shapely_line"]
    texts = inventory.get("texts", [])
    cfg = config or {}
    elev_layers = [l.upper() for l in cfg.get("elevation_layers", [])]

    station_elev_map: Dict[float, Dict] = {}   # station → {ground, design, ...}
    struct_by_station: Dict[float, Dict] = {round(s["station"],1): s for s in structures}

    for txt in texts:
        x, y = txt["x"], txt["y"]
        st = map_station(line, x, y)
        if st is None:
            continue
        if elev_layers and txt["layer"].upper() not in elev_layers:
            # still try parsing if it looks like a number
            pass

        raw = txt["text"].strip()
        parsed = _parse_elevation_text(raw)
        if parsed is None:
            continue

        kind, value = parsed
        st_key = round(st, 1)
        rec = station_elev_map.setdefault(st_key, {"station": st})

        if kind == "ground":
            rec["ground_elev"] = value
        elif kind == "invert":
            # match to nearest structure
            nearest_s = _nearest_structure(structures, st, max_dist=15)
            if nearest_s:
                nearest_s["invert_elev"] = value
        elif kind == "top":
            nearest_s = _nearest_structure(structures, st, max_dist=15)
            if nearest_s:
                nearest_s["top_elev"] = value
        elif kind == "design":
            rec["design_elev"] = value

    # Build alignment_points list
    alignment_points = []
    for st_key in sorted(station_elev_map.keys()):
        rec = station_elev_map[st_key]
        st = rec["station"]
        # Find XY from chainage
        xy = _station_to_xy(chainage, st)
        pt = {
            "station": st,
            "station_label": _fmt_station(st),
            "x": round(xy[0], 3) if xy else None,
            "y": round(xy[1], 3) if xy else None,
            "ground_elev": rec.get("ground_elev"),
            "design_elev": rec.get("design_elev"),
            "foundation_depth": None,
            "groundwater_depth": None,
            "note": "",
            "is_break": False,
        }
        alignment_points.append(pt)

    alignment_points.sort(key=lambda p: p["station"])

    # Infer design elev from invert on structures if design_elev absent on nearby points
    for s in structures:
        if s.get("invert_elev") is not None:
            st_key = round(s["station"], 1)
            rec = station_elev_map.get(st_key, {})
            if not rec.get("design_elev"):
                # Use invert_elev as design_elev at that station
                for pt in alignment_points:
                    if abs(pt["station"] - s["station"]) < 5:
                        if pt.get("design_elev") is None:
                            pt["design_elev"] = s["invert_elev"]

    return alignment_points, structures


def detect_crossings(inventory: Dict, chainage: Dict,
                     buffer_m: float = 20.0,
                     config: Dict = None) -> List[Dict]:
    """
    Find LINE / LWPOLYLINE entities that cross the alignment (not parallel to it).
    Returns [{id, type, station, top_elev, bottom_elev, owner, note}, ...]
    """
    line = chainage["shapely_line"]
    cfg = config or {}
    crossing_layer_map = cfg.get("crossing_layer_map", _DEFAULT_CROSSING_LAYERS)

    crossings = []
    all_lines = inventory.get("lines", []) + [
        pl for pl in inventory.get("polylines", [])
        if pl["layer"].upper() in [k.upper() for k in crossing_layer_map]
    ]

    for seg in all_lines:
        layer_up = seg["layer"].upper()
        # Only process layers flagged as crossings
        cr_type = None
        for layer_pattern, ctype in crossing_layer_map.items():
            if layer_pattern.upper() in layer_up or layer_up in layer_pattern.upper():
                cr_type = ctype
                break
        if cr_type is None:
            continue

        # Build shapely geometry for this segment
        verts = seg.get("vertices") or seg.get("points", [])
        if len(verts) < 2:
            continue
        seg_line = LineString([(v[0], v[1]) for v in verts])

        # Check intersection with alignment
        if not line.intersects(seg_line):
            # Try buffer intersection
            if not line.buffer(buffer_m).intersects(seg_line):
                continue

        # Get nearest point on alignment to this segment
        p1, p2 = nearest_points(line, seg_line)
        st = map_station(line, p1.x, p1.y)
        if st is None:
            continue

        # Avoid duplicates within 5m
        if any(abs(cr["station"] - st) < 5 and cr["type"] == cr_type for cr in crossings):
            continue

        # Try to extract elevation from nearby text
        top_e, bot_e = _infer_crossing_elevs(inventory, p1.x, p1.y, buffer_m=5.0)

        cr_id = f"CR-{len(crossings)+1:02d}"
        crossings.append({
            "id": cr_id,
            "type": cr_type,
            "station": st,
            "top_elev": top_e,
            "bottom_elev": bot_e,
            "owner": _infer_owner(seg["layer"]),
            "note": seg["layer"],
            "cad_layer": seg["layer"],
        })

    crossings.sort(key=lambda c: c["station"])
    return crossings


def assemble_cad_data(alignment_points: List[Dict],
                      structures: List[Dict],
                      crossings: List[Dict],
                      settings: Dict = None) -> Dict:
    """
    Final assembly: produces a dict compatible with profile_engine.build_profile().
    Fills in missing data with reasonable defaults.
    """
    settings = settings or {}

    # Ensure alignment_points have required fields
    for pt in alignment_points:
        pt.setdefault("foundation_depth", None)
        pt.setdefault("groundwater_depth", None)
        pt.setdefault("is_break", False)

    return {
        "alignment": alignment_points,
        "structures": structures,
        "crossings": crossings,
        "settings": {
            "horizontal_scale": settings.get("horizontal_scale", 1000),
            "vertical_scale": settings.get("vertical_scale", 100),
            "template_name": settings.get("template_name", "drainage_standard"),
            "interpolation_step_m": settings.get("interpolation_step_m", 5),
            "slope_unit": settings.get("slope_unit", "permille"),
            "interpolation_method": settings.get("interpolation_method", "linear"),
            "source": "cad_bridge",
        }
    }


# ─── FULL PIPELINE ────────────────────────────────────────────────────────────

def process_dxf_to_profile(dxf_path: str, user_config: Dict = None) -> Dict:
    """
    Complete pipeline: DXF file → data dict ready for build_profile().
    user_config: {
        alignment_layer: str,        # force specific layer for alignment
        polyline_index: int,         # force specific polyline (0-indexed)
        preferred_layers: [str],
        structure_layers: [str],
        elevation_layers: [str],
        crossing_layer_map: {layer: type},
        block_name_map: {prefix: type},
        buffer_m: float,
        units_per_meter: float,
        start_station: float,
        settings: {...}              # forwarded to assemble_cad_data
    }
    Returns data dict + metadata for frontend
    """
    cfg = user_config or {}
    settings = cfg.get("settings", {})

    # 1. Parse
    inventory = parse_dxf_file(dxf_path)

    # 2. Detect alignments
    align_cfg = {
        "preferred_layers": cfg.get("preferred_layers", _DEFAULT_ALIGNMENT_LAYERS),
        "min_length": cfg.get("min_length", 10.0),
        "max_candidates": 15,
    }
    if cfg.get("alignment_layer"):
        align_cfg["preferred_layers"] = [cfg["alignment_layer"]]

    candidates = detect_alignments(inventory, align_cfg)
    if not candidates:
        raise ValueError("Không tìm thấy polyline tuyến trong file DXF")

    # 3. Select alignment
    idx = cfg.get("polyline_index", 0)
    idx = min(idx, len(candidates) - 1)
    selected = candidates[idx]

    # 4. Chainage
    upm = cfg.get("units_per_meter", 1.0)
    chainage = build_chainage(selected["vertices"],
                              start_station=cfg.get("start_station", 0.0),
                              units_per_meter=upm)

    # 5. Structures
    bmap = cfg.get("block_name_map") or _DEFAULT_BLOCK_MAP
    structs = detect_structures(inventory, chainage,
                                buffer_m=cfg.get("buffer_m", 15.0),
                                block_name_map=bmap, config=cfg)

    # 6. Text elevations
    align_pts, structs = detect_text_elevations(
        inventory, chainage, structs,
        buffer_m=cfg.get("buffer_m", 15.0), config=cfg)

    # 7. Crossings
    crossings = detect_crossings(inventory, chainage,
                                 buffer_m=cfg.get("buffer_m", 20.0), config=cfg)

    # 8. Assemble
    data = assemble_cad_data(align_pts, structs, crossings, settings)

    return {
        "data": data,
        "meta": {
            "alignment": {
                "layer": selected["layer"],
                "length": selected["length"],
                "vertex_count": selected["vertex_count"],
                "index": idx,
            },
            "candidates": [{
                "id": c["id"], "layer": c["layer"],
                "length": c["length"], "vertex_count": c["vertex_count"],
                "score": round(c["score"], 2),
            } for c in candidates],
            "entity_counts": {
                "polylines": len(inventory.get("polylines", [])),
                "inserts": len(inventory.get("inserts", [])),
                "texts": len(inventory.get("texts", [])),
                "lines": len(inventory.get("lines", [])),
            },
            "layer_names": inventory.get("layer_names", []),
            "structures_found": len(structs),
            "crossings_found": len(crossings),
            "alignment_points_extracted": len(align_pts),
        }
    }


# ─── INTERNAL HELPERS ─────────────────────────────────────────────────────────

def _inventory_entities(msp) -> Dict:
    """Walk modelspace and bucket entities by type."""
    polylines, inserts, texts, lines = [], [], [], []

    for ent in msp:
        t = ent.dxftype()
        layer = ent.dxf.layer if hasattr(ent.dxf, 'layer') else "0"

        if t == "LWPOLYLINE":
            with ent.points() as pts:
                verts = [(float(p[0]), float(p[1])) for p in pts]
            polylines.append({"layer": layer, "vertices": verts,
                              "closed": ent.closed, "color": getattr(ent.dxf, 'color', 256)})

        elif t == "POLYLINE":
            try:
                verts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in ent.vertices]
                polylines.append({"layer": layer, "vertices": verts,
                                  "closed": False, "color": getattr(ent.dxf, 'color', 256)})
            except:
                pass

        elif t == "INSERT":
            x = float(ent.dxf.insert.x)
            y = float(ent.dxf.insert.y)
            attribs = {}
            try:
                for a in ent.attribs:
                    attribs[a.dxf.tag.lower()] = a.dxf.text
            except:
                pass
            inserts.append({
                "layer": layer,
                "block_name": ent.dxf.name,
                "x": x, "y": y,
                "attribs": attribs,
                "scale": (getattr(ent.dxf, 'xscale', 1.0),
                          getattr(ent.dxf, 'yscale', 1.0)),
            })

        elif t in ("TEXT", "MTEXT"):
            try:
                if t == "TEXT":
                    x = float(ent.dxf.insert.x)
                    y = float(ent.dxf.insert.y)
                    text = ent.dxf.text
                else:
                    x = float(ent.dxf.insert.x)
                    y = float(ent.dxf.insert.y)
                    text = ent.plain_mtext()
                texts.append({"layer": layer, "text": text.strip(), "x": x, "y": y})
            except:
                pass

        elif t == "LINE":
            try:
                x1, y1 = float(ent.dxf.start.x), float(ent.dxf.start.y)
                x2, y2 = float(ent.dxf.end.x),   float(ent.dxf.end.y)
                lines.append({"layer": layer, "vertices": [(x1,y1),(x2,y2)],
                               "points": [(x1,y1),(x2,y2)]})
            except:
                pass

    return {"polylines": polylines, "inserts": inserts, "texts": texts, "lines": lines}


def _polyline_length(verts) -> float:
    total = 0.0
    for i in range(1, len(verts)):
        total += math.hypot(verts[i][0]-verts[i-1][0], verts[i][1]-verts[i-1][1])
    return total


def _score_alignment(pl: Dict, length: float, preferred_layers: List[str]) -> float:
    """Score a polyline as a likely alignment candidate."""
    score = 0.0
    layer_up = pl["layer"].upper()

    # Preferred layer bonus
    for pref in preferred_layers:
        if pref in layer_up or layer_up == pref:
            score += 100
            break

    # Length bonus (longer = more likely alignment)
    score += min(length * 0.1, 50)

    # Vertex count (alignments have moderate vertex count)
    vc = len(pl["vertices"])
    if 2 <= vc <= 50:
        score += 20
    elif vc > 50:
        score += 5  # might be a hatch or detail

    # Layer name heuristics
    for kw in ["TUYEN", "ALIGN", "TIM", "ROUTE", "CHINH", "CENTER", "CL"]:
        if kw in layer_up:
            score += 30
            break

    # Penalize likely non-alignment layers
    for bad in ["TEXT", "DIM", "HATCH", "GRID", "PHU", "NOTE", "ANNO"]:
        if bad in layer_up:
            score -= 40

    # Color hint: red (1) or green (3) common for alignments
    color = pl.get("color", 256)
    if color in (1, 3):
        score += 10

    return score


# ─── ELEVATION TEXT PARSING ──────────────────────────────────────────────────

_RE_INVERT = re.compile(r'[▽▼∇⊽][\s]*([\d.]+)')
_RE_TOP    = re.compile(r'[±\+△▲⊿][\s]*([\d.]+)')
_RE_PLAIN  = re.compile(r'^([\d]{1,2}\.[\d]{2,4})$')
_RE_STATION = re.compile(r'(\d+)\+(\d+\.?\d*)')

def _parse_elevation_text(raw: str) -> Optional[Tuple[str, float]]:
    """
    Returns (kind, value) or None.
    kind: 'ground' | 'design' | 'invert' | 'top' | 'station'
    """
    raw = raw.strip().replace(',', '.').replace(' ', '')

    # Station label — skip
    if _RE_STATION.match(raw):
        return None

    # Invert elev ▽3.800
    m = _RE_INVERT.search(raw)
    if m:
        try:
            return ('invert', float(m.group(1)))
        except:
            pass

    # Top elev ±5.200 or △5.200
    m = _RE_TOP.search(raw)
    if m:
        try:
            return ('top', float(m.group(1)))
        except:
            pass

    # Plain number like "5.200" → treat as ground elevation
    m = _RE_PLAIN.match(raw)
    if m:
        try:
            v = float(m.group(1))
            if 0.5 < v < 50:   # reasonable elevation range
                return ('ground', v)
        except:
            pass

    return None


def _nearest_structure(structures: List[Dict], station: float, max_dist: float = 10.0):
    best, best_d = None, max_dist
    for s in structures:
        d = abs(s["station"] - station)
        if d < best_d:
            best_d = d
            best = s
    return best


def _station_to_xy(chainage: Dict, station: float) -> Optional[Tuple]:
    """Interpolate XY at a given station along the chainage."""
    stations = chainage["stations"]
    coords = chainage["coords"]
    if station <= stations[0]:
        return coords[0]
    if station >= stations[-1]:
        return coords[-1]
    for i in range(1, len(stations)):
        if stations[i] >= station:
            t = (station - stations[i-1]) / (stations[i] - stations[i-1])
            x = coords[i-1][0] + t * (coords[i][0] - coords[i-1][0])
            y = coords[i-1][1] + t * (coords[i][1] - coords[i-1][1])
            return (x, y)
    return None


def _infer_crossing_elevs(inventory: Dict, cx: float, cy: float,
                           buffer_m: float = 5.0):
    """Try to find top/bottom elevation from nearby TEXT entities."""
    top, bot = None, None
    for txt in inventory.get("texts", []):
        dist = math.hypot(txt["x"] - cx, txt["y"] - cy)
        if dist > buffer_m:
            continue
        parsed = _parse_elevation_text(txt["text"])
        if parsed:
            kind, val = parsed
            if kind in ('top', 'ground') and top is None:
                top = val
            elif kind == 'invert' and bot is None:
                bot = val
    return top, bot


def _infer_owner(layer: str) -> str:
    layer_up = layer.upper()
    if "NUOC" in layer_up or "WATER" in layer_up:
        return "Cấp nước"
    if "DIEN" in layer_up or "POWER" in layer_up or "ELEC" in layer_up:
        return "EVN"
    if "VIEN" in layer_up or "TELECOM" in layer_up or "CABLE" in layer_up:
        return "VNPT/Viettel"
    if "GAS" in layer_up or "KHI" in layer_up:
        return "PV Gas"
    return ""


def _resolve_block_type(block_name: str, bmap: Dict) -> str:
    bn_up = block_name.upper()
    for prefix, stype in bmap.items():
        if bn_up.startswith(prefix.upper()):
            return stype
    # Heuristic
    if any(x in bn_up for x in ("MH", "GA", "MANHOLE", "HT", "IP")):
        return "MANHOLE"
    if any(x in bn_up for x in ("PIPE", "CONG", "ONG")):
        return "PIPE_ROUND"
    if any(x in bn_up for x in ("VAN", "VALVE", "TEE")):
        return "MANHOLE"
    return "MANHOLE"


def _fmt_station(m: float) -> str:
    km = int(m // 1000)
    rem = m - km * 1000
    return f"{km}+{rem:07.3f}"


# ─── DEFAULTS ─────────────────────────────────────────────────────────────────

_DEFAULT_ALIGNMENT_LAYERS = [
    "TUYEN_CHINH", "ALIGNMENT", "TIM_TUYEN", "CL", "CENTERLINE",
    "ROUTE", "ALIGN", "TUYEN", "PIPE_ROUTE", "AXIS",
]

_DEFAULT_BLOCK_MAP = {
    "MH_": "MANHOLE", "HT_": "MANHOLE", "GA_": "MANHOLE",
    "IP_": "INSPECTION_PIT", "HT2_": "INSPECTION_PIT",
    "PIPE_": "PIPE_ROUND", "CONG_": "PIPE_ROUND",
    "BOX_": "PIPE_BOX", "CONG_HOP": "PIPE_BOX",
    "VAN_": "MANHOLE", "VALVE_": "MANHOLE",
    "CABLE_": "INSPECTION_PIT",
}

_DEFAULT_CROSSING_LAYERS = {
    "HTKT_CAP_NUOC": "WATER_PIPE",
    "HTKT_NUOC": "WATER_PIPE",
    "CAP_NUOC": "WATER_PIPE",
    "HTKT_DIEN": "POWER_CABLE",
    "HTKT_DIEN_LUC": "POWER_CABLE",
    "DIEN": "POWER_CABLE",
    "HTKT_VIEN_THONG": "TELECOM",
    "VIEN_THONG": "TELECOM",
    "TELECOM": "TELECOM",
    "HTKT_GAS": "GAS",
    "GAS": "GAS",
    "THOAT_NUOC_HIEN_TRANG": "SEWER",
    "CROSSING": "OTHER",
}
