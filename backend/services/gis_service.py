"""
GIS/DEM Service – InfraProfile AI Phase 4
Reads spatial data sources and extracts elevation profiles along alignments.

Supported inputs:
  - GeoTIFF / IMG raster DEM  → sample_dem()
  - LandXML (.xml)            → parse_landxml()
  - GeoJSON (.geojson/.json)  → parse_geojson()
  - Shapefile (.shp/.zip)     → parse_shapefile()
  - CSV (x,y,z)               → parse_csv_xyz()

Output: list of alignment dicts compatible with profile_engine.build_profile()
"""

import math, re, os, csv, io, zipfile, tempfile
from typing import List, Dict, Optional, Tuple, Any
import numpy as np

# ── Lazy imports (only load what's needed) ───────────────────────────────────

def _rasterio():
    import rasterio
    from rasterio.transform import rowcol
    return rasterio

def _geopandas():
    import geopandas as gpd
    return gpd

def _shapely():
    from shapely.geometry import LineString, Point, MultiPoint
    from shapely.ops import nearest_points
    return LineString, Point, MultiPoint, nearest_points


# ══════════════════════════════════════════════════════════════════════════════
# PUBLIC ENTRY POINTS
# ══════════════════════════════════════════════════════════════════════════════

def sample_dem(dem_path: str,
               alignment_pts: List[Dict],
               band: int = 1,
               nodata_threshold: float = -9999) -> List[Dict]:
    """
    Sample a raster DEM at each alignment station's (x,y) coordinate.
    Updates ground_elev in each point.  Returns updated list.

    alignment_pts: [{station, x, y, ...}, ...]
    """
    rio = _rasterio()
    with rio.open(dem_path) as ds:
        transform = ds.transform
        band_data  = ds.read(band).astype(float)
        nodata     = ds.nodata or nodata_threshold
        crs_str    = str(ds.crs) if ds.crs else "unknown"

        updated = []
        for pt in alignment_pts:
            x, y = pt.get("x"), pt.get("y")
            if x is None or y is None:
                updated.append(pt)
                continue
            try:
                row, col = rowcol(transform, x, y)
                row, col = int(row), int(col)
                if 0 <= row < band_data.shape[0] and 0 <= col < band_data.shape[1]:
                    val = float(band_data[row, col])
                    if val > nodata_threshold:
                        pt = {**pt, "ground_elev": round(val, 4)}
            except Exception:
                pass
            updated.append(pt)

    return updated, {"crs": crs_str, "band": band, "sampled": len([p for p in updated if p.get("ground_elev")])}


def parse_landxml(xml_path: str, settings: Dict = None) -> Dict:
    """
    Parse LandXML file, extract:
      - Alignment (CgPoint / Alignment element)
      - Surface (TIN or Grid) for elevation
    Returns data dict compatible with build_profile().
    """
    try:
        from lxml import etree as ET
    except ImportError:
        import xml.etree.ElementTree as ET

    tree = ET.parse(xml_path)
    root = tree.getroot()
    ns   = _detect_landxml_ns(root)

    alignment_pts = []
    structures    = []

    # ── Extract CgPoints ──
    cgpoints = {}
    for cp in root.iter(f"{ns}CgPoint"):
        pid = cp.get("name") or cp.get("id") or str(len(cgpoints))
        text = cp.text.strip() if cp.text else ""
        parts = text.split()
        if len(parts) >= 2:
            try:
                # LandXML: northing (y) then easting (x), optional elev
                y, x = float(parts[0]), float(parts[1])
                z = float(parts[2]) if len(parts) >= 3 else None
                cgpoints[pid] = (x, y, z)
            except ValueError:
                pass

    # ── Extract Alignment geometry ──
    for align in root.iter(f"{ns}Alignment"):
        align_pts_raw = []
        station_start = float(align.get("staStart", "0") or "0")

        for pi in align.iter(f"{ns}PI"):
            pid = pi.get("pntRef") or pi.get("id")
            if pid and pid in cgpoints:
                align_pts_raw.append(cgpoints[pid])

        for coord in align.iter(f"{ns}CoordGeom"):
            for line in coord.iter(f"{ns}Line"):
                for end in [f"{ns}Start", f"{ns}End"]:
                    ref = line.find(end)
                    if ref is not None:
                        pid = ref.get("pntRef")
                        if pid and pid in cgpoints:
                            align_pts_raw.append(cgpoints[pid])

        if len(align_pts_raw) < 2:
            continue

        # Build stations
        cum = station_start
        for i, (x, y, z) in enumerate(align_pts_raw):
            if i > 0:
                px, py, _ = align_pts_raw[i-1]
                cum += math.hypot(x-px, y-py)
            alignment_pts.append({
                "station":     round(cum, 3),
                "station_label": _fmt_station(cum),
                "x": round(x, 3),
                "y": round(y, 3),
                "ground_elev":  round(z, 4) if z else None,
                "design_elev":  None,
                "foundation_depth": None,
                "groundwater_depth": None,
                "note": "",
                "is_break": False,
            })

    # ── Extract Surface points ──
    surface_pts = {}
    for pnt_list in root.iter(f"{ns}PntList3D"):
        if pnt_list.text:
            vals = pnt_list.text.split()
            for i in range(0, len(vals)-2, 3):
                try:
                    y2, x2, z2 = float(vals[i]), float(vals[i+1]), float(vals[i+2])
                    surface_pts[(round(x2,2), round(y2,2))] = z2
                except:
                    pass

    # If no alignment extracted, build from surface
    if not alignment_pts and surface_pts:
        for (x, y), z in sorted(surface_pts.items()):
            alignment_pts.append({
                "station": 0, "station_label": "0+000",
                "x": x, "y": y,
                "ground_elev": round(z,4),
                "design_elev": None, "foundation_depth": None,
                "groundwater_depth": None, "note": "", "is_break": False,
            })
        # Recompute stations
        alignment_pts.sort(key=lambda p: (p["x"], p["y"]))
        cum = 0.0
        for i, pt in enumerate(alignment_pts):
            if i > 0:
                pp = alignment_pts[i-1]
                cum += math.hypot(pt["x"]-pp["x"], pt["y"]-pp["y"])
            pt["station"] = round(cum, 3)
            pt["station_label"] = _fmt_station(cum)

    if not alignment_pts:
        raise ValueError("Không tìm thấy geometry trong LandXML")

    return _wrap_data(alignment_pts, structures, [], settings)


def parse_geojson(geojson_path: str, settings: Dict = None) -> Dict:
    """
    Parse GeoJSON: extract LineString features as alignment,
    Point features as structures or elevation points.
    """
    import json
    with open(geojson_path, "r", encoding="utf-8") as f:
        gj = json.load(f)

    features = gj.get("features", [])
    if not features and gj.get("type") == "Feature":
        features = [gj]
    elif not features and gj.get("type") in ("LineString", "MultiLineString", "Point"):
        features = [{"type":"Feature","geometry":gj,"properties":{}}]

    alignment_pts = []
    structures    = []

    # Find the longest LineString → alignment
    best_line, best_len = None, 0
    for feat in features:
        geom = feat.get("geometry", {})
        gtype = geom.get("type", "")
        if gtype == "LineString":
            coords = geom.get("coordinates", [])
            length = sum(math.hypot(coords[i][0]-coords[i-1][0], coords[i][1]-coords[i-1][1])
                         for i in range(1, len(coords))) if len(coords)>1 else 0
            if length > best_len:
                best_len = length
                best_line = coords
        elif gtype == "MultiLineString":
            for seg in geom.get("coordinates",[]):
                length = sum(math.hypot(seg[i][0]-seg[i-1][0],seg[i][1]-seg[i-1][1])
                             for i in range(1,len(seg))) if len(seg)>1 else 0
                if length > best_len:
                    best_len = length
                    best_line = seg

    if best_line:
        cum = 0.0
        for i, c in enumerate(best_line):
            if i > 0:
                pc = best_line[i-1]
                cum += math.hypot(c[0]-pc[0], c[1]-pc[1])
            z = float(c[2]) if len(c) >= 3 else None
            alignment_pts.append({
                "station": round(cum,3), "station_label": _fmt_station(cum),
                "x": round(c[0],3), "y": round(c[1],3),
                "ground_elev": round(z,4) if z else None,
                "design_elev": None, "foundation_depth": None,
                "groundwater_depth": None, "note": "", "is_break": False,
            })

    # Point features → structures or extra elevation
    for feat in features:
        geom = feat.get("geometry", {})
        props = feat.get("properties", {}) or {}
        if geom.get("type") != "Point":
            continue
        c = geom.get("coordinates", [])
        if len(c) < 2:
            continue
        x, y = float(c[0]), float(c[1])
        z = float(c[2]) if len(c)>=3 else None
        ftype = str(props.get("type", props.get("featureType", ""))).upper()
        if any(kw in ftype for kw in ("MANHOLE","GA","MH","PIPE")):
            structures.append({
                "id": str(props.get("id", f"ST-{len(structures)+1:02d}")),
                "type": "MANHOLE" if "GA" in ftype or "MH" in ftype else "PIPE_ROUND",
                "station": None,  # will be resolved by profile engine
                "x": round(x,3), "y": round(y,3),
                "top_elev": _safe_float(props.get("top_elev")),
                "invert_elev": _safe_float(props.get("invert_elev")),
                "diameter": _safe_float(props.get("diameter")),
                "note": str(props.get("note",""))
            })
        elif z and alignment_pts:
            # Extra survey point – match to nearest station
            best = min(alignment_pts, key=lambda p: math.hypot((p["x"] or 0)-x,(p["y"] or 0)-y))
            if best.get("ground_elev") is None:
                best["ground_elev"] = round(z,4)

    if not alignment_pts:
        raise ValueError("Không tìm thấy LineString geometry trong GeoJSON")

    # Resolve structure stations against alignment
    if structures and alignment_pts:
        LineString, Point_, _, _ = _shapely()
        line = LineString([(p["x"],p["y"]) for p in alignment_pts if p["x"] and p["y"]])
        total = alignment_pts[-1]["station"]
        for s in structures:
            if s.get("x") and s.get("y"):
                frac = line.project(Point_(s["x"],s["y"])) / line.length if line.length else 0
                s["station"] = round(frac * total, 3)

    return _wrap_data(alignment_pts, structures, [], settings)


def parse_shapefile(shp_path: str, settings: Dict = None) -> Dict:
    """
    Parse Shapefile (or zip containing one).
    LineString features → alignment; Point features → structures.
    """
    gpd = _geopandas()
    actual_path = shp_path

    # Handle zip
    if shp_path.endswith(".zip"):
        tmpdir = tempfile.mkdtemp()
        with zipfile.ZipFile(shp_path) as zf:
            zf.extractall(tmpdir)
        shps = [os.path.join(tmpdir,f) for f in os.listdir(tmpdir) if f.endswith(".shp")]
        if not shps:
            raise ValueError("Không tìm thấy file .shp trong zip")
        actual_path = shps[0]

    gdf = gpd.read_file(actual_path)

    # Reproject to WGS84 if has CRS
    try:
        if gdf.crs and not gdf.crs.is_geographic:
            gdf = gdf.to_crs("EPSG:4326")
    except:
        pass

    # Treat as GeoJSON
    tmp_gjson = os.path.join(tempfile.mkdtemp(), "shp_export.geojson")
    gdf.to_file(tmp_gjson, driver="GeoJSON")
    return parse_geojson(tmp_gjson, settings)


def parse_csv_xyz(csv_path: str, settings: Dict = None,
                  x_col="x", y_col="y", z_col="z",
                  station_col="station") -> Dict:
    """
    Parse CSV with x,y,z (or station,z) columns.
    Auto-detects column names case-insensitively.
    """
    with open(csv_path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    if not rows:
        raise ValueError("CSV trống")

    # Normalise column names
    col_map = {c.strip().lower(): c for c in rows[0].keys()}
    def find(candidates):
        for c in candidates:
            if c in col_map: return col_map[c]
        return None

    c_x   = find([x_col,"x","easting","lon","longitude","e"])
    c_y   = find([y_col,"y","northing","lat","latitude","n"])
    c_z   = find([z_col,"z","elev","elevation","height","cao_do","ground","cao do"])
    c_st  = find([station_col,"station","ly_trinh","ly trinh","chainage","s"])
    c_d   = find(["design","design_elev","thiet_ke","cao do thiet ke","d"])
    c_gw  = find(["gw","groundwater","muc_nuoc_ngam","groundwater_depth","gwl"])
    c_fd  = find(["fd","foundation","foundation_depth","do_sau_mong"])
    c_note= find(["note","ghi_chu","ghi chu","remark"])

    alignment_pts = []
    cum = 0.0
    prev_xy = None

    for row in rows:
        try:
            x = float(row[c_x]) if c_x else None
            y = float(row[c_y]) if c_y else None
            z = float(row[c_z]) if c_z and row.get(c_z,"").strip() else None

            if c_st and row.get(c_st,"").strip():
                st = _parse_station(row[c_st].strip())
            elif x is not None and y is not None:
                if prev_xy:
                    cum += math.hypot(x-prev_xy[0], y-prev_xy[1])
                st = cum
            else:
                continue

            pt = {
                "station": round(st,3), "station_label": _fmt_station(st),
                "x": round(x,3) if x else None, "y": round(y,3) if y else None,
                "ground_elev":      round(z,4) if z else None,
                "design_elev":      round(float(row[c_d]),4) if c_d and row.get(c_d,"").strip() else None,
                "foundation_depth": round(float(row[c_fd]),4) if c_fd and row.get(c_fd,"").strip() else None,
                "groundwater_depth":round(float(row[c_gw]),4) if c_gw and row.get(c_gw,"").strip() else None,
                "note": row[c_note].strip() if c_note and row.get(c_note) else "",
                "is_break": False,
            }
            pt["is_break"] = "BREAK" in pt["note"].upper() or "HO GA" in pt["note"].upper()

            alignment_pts.append(pt)
            if x and y:
                prev_xy = (x, y)
        except (ValueError, KeyError, TypeError):
            continue

    if not alignment_pts:
        raise ValueError("Không parse được dữ liệu từ CSV")

    alignment_pts.sort(key=lambda p: p["station"])
    return _wrap_data(alignment_pts, [], [], settings)


def create_synthetic_dem(alignment_pts: List[Dict],
                          noise_std: float = 0.3,
                          base_elev: float = None) -> np.ndarray:
    """
    Create a synthetic GeoTIFF DEM for testing when no real DEM is available.
    Returns (path_to_tiff, metadata).
    """
    import rasterio
    from rasterio.transform import from_bounds

    pts_with_xy = [p for p in alignment_pts if p.get("x") and p.get("y")]
    if not pts_with_xy:
        return None, {}

    xs = [p["x"] for p in pts_with_xy]
    ys = [p["y"] for p in pts_with_xy]
    es = [p["ground_elev"] or (base_elev or 5.0) for p in alignment_pts]

    pad = max(abs(max(xs)-min(xs)), abs(max(ys)-min(ys))) * 0.1 + 10
    x0, x1 = min(xs)-pad, max(xs)+pad
    y0, y1 = min(ys)-pad, max(ys)+pad
    res = max(1.0, (x1-x0)/500)

    cols = int((x1-x0)/res) + 1
    rows = int((y1-y0)/res) + 1
    data = np.full((rows, cols), np.mean(es) + np.random.randn(rows, cols)*noise_std*0.3)

    # Paint alignment elevations onto raster
    for pt, elev in zip(pts_with_xy, es):
        c = int((pt["x"]-x0)/res)
        r = int((y1-pt["y"])/res)
        r = max(0,min(rows-1,r)); c = max(0,min(cols-1,c))
        for dr in range(-2,3):
            for dc in range(-2,3):
                rr,cc = r+dr, c+dc
                if 0<=rr<rows and 0<=cc<cols:
                    data[rr,cc] = elev + np.random.randn()*noise_std

    tmpf = tempfile.NamedTemporaryFile(suffix=".tif", delete=False)
    transform = from_bounds(x0, y0, x1, y1, cols, rows)
    with rasterio.open(tmpf.name, "w", driver="GTiff", height=rows, width=cols,
                        count=1, dtype="float32",
                        crs="EPSG:32648",
                        transform=transform) as dst:
        dst.write(data.astype("float32"), 1)
    return tmpf.name, {"width":cols,"height":rows,"res":res,"crs":"EPSG:32648"}


# ── HELPERS ───────────────────────────────────────────────────────────────────

def _detect_landxml_ns(root) -> str:
    tag = root.tag
    if tag.startswith("{"):
        return tag[:tag.index("}")+1]
    return ""

def _fmt_station(m: float) -> str:
    km = int(m // 1000)
    rem = m - km * 1000
    return f"{km}+{rem:07.3f}"

def _parse_station(s: str) -> float:
    import re
    m = re.match(r"(\d+)\+(\d+\.?\d*)", s)
    if m:
        return float(m.group(1))*1000 + float(m.group(2))
    return float(s)

def _safe_float(v) -> Optional[float]:
    try: return float(v)
    except: return None

def _wrap_data(alignment_pts, structures, crossings, settings) -> Dict:
    s = settings or {}
    return {
        "alignment": alignment_pts,
        "structures": structures,
        "crossings": crossings,
        "settings": {
            "horizontal_scale":     s.get("horizontal_scale", 1000),
            "vertical_scale":       s.get("vertical_scale", 100),
            "template_name":        s.get("template_name", "drainage_standard"),
            "interpolation_step_m": s.get("interpolation_step_m", 5),
            "slope_unit":           s.get("slope_unit", "permille"),
            "interpolation_method": s.get("interpolation_method", "linear"),
        }
    }
