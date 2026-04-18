"""
OCR Service – InfraProfile AI Phase 4
Extracts elevation data, station labels, and structure info
from scanned/rasterised engineering drawings.

Two backends:
  1. Tesseract (local, fast, free)      - structured text detection
  2. Anthropic Claude Vision (API call) - understands drawing context,
                                          handles handwriting, complex layouts

Pipeline:
  preprocess_image() → extract_text_regions() → parse_engineering_text()
  → classify_values() → build_alignment_from_ocr()
"""

import re, os, io, math, base64, tempfile
from typing import List, Dict, Optional, Tuple, Any
from PIL import Image, ImageFilter, ImageEnhance, ImageOps
import numpy as np


# ── REGEX PATTERNS ────────────────────────────────────────────────────────────

_RE_INVERT   = re.compile(r'[▽▼∇][\\s]*([0-9]{1,2}[.,][0-9]{2,4})')
_RE_TOP      = re.compile(r'[±+△][\\s]*([0-9]{1,2}[.,][0-9]{2,4})')
_RE_ELEV     = re.compile(r'\b([0-9]{1,2}[.,][0-9]{3,4})\b')
_RE_STATION  = re.compile(r'\b([0-9]{1,3})[+]([0-9]{3}(?:[.,][0-9]{1,3})?)\b')
_RE_DIAMETER = re.compile(r'[ØDd][\\s]*([0-9]{2,4})')
_RE_SLOPE    = re.compile(r'i[\\s]*=[\\s]*([0-9]+[.,]?[0-9]*)[%‰]?')


# ══════════════════════════════════════════════════════════════════════════════
# IMAGE PREPROCESSING
# ══════════════════════════════════════════════════════════════════════════════

def preprocess_image(img_path: str) -> Image.Image:
    """
    Standard preprocessing pipeline for engineering drawing scans.
    Returns PIL Image ready for OCR.
    """
    img = Image.open(img_path)

    # Convert to grayscale
    if img.mode != "L":
        img = img.convert("L")

    # Auto-rotate based on EXIF
    try:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(img)
    except:
        pass

    # Increase contrast
    enhancer = ImageEnhance.Contrast(img)
    img = enhancer.enhance(2.0)

    # Sharpen
    img = img.filter(ImageFilter.SHARPEN)

    # Binarise (Otsu-like threshold)
    arr = np.array(img)
    thresh = arr.mean() * 0.9
    arr = (arr > thresh).astype(np.uint8) * 255
    img = Image.fromarray(arr)

    return img


def preprocess_image_enhanced(img_path: str) -> Image.Image:
    """Enhanced preprocessing for low-quality scans."""
    img = Image.open(img_path).convert("L")

    # Denoise
    img = img.filter(ImageFilter.MedianFilter(size=3))

    # Adaptive contrast
    enhancer = ImageEnhance.Contrast(img)
    img = enhancer.enhance(2.5)
    enhancer2 = ImageEnhance.Sharpness(img)
    img = enhancer2.enhance(1.8)

    # Scale up small images
    w, h = img.size
    if w < 800:
        scale = 800 / w
        img = img.resize((int(w*scale), int(h*scale)), Image.LANCZOS)

    arr = np.array(img)
    # Local normalisation
    from scipy.ndimage import gaussian_filter
    blurred = gaussian_filter(arr.astype(float), sigma=15)
    arr = np.clip(arr.astype(float) - blurred + 128, 0, 255).astype(np.uint8)
    thresh = arr.mean() * 0.85
    arr = (arr > thresh).astype(np.uint8) * 255
    return Image.fromarray(arr)


# ══════════════════════════════════════════════════════════════════════════════
# TESSERACT OCR BACKEND
# ══════════════════════════════════════════════════════════════════════════════

def ocr_tesseract(img: Image.Image,
                   lang: str = "vie+eng",
                   config: str = "--oem 3 --psm 6") -> List[Dict]:
    """
    Run Tesseract on preprocessed image.
    Returns list of {text, x, y, w, h, conf} word boxes.
    """
    try:
        import pytesseract
        data = pytesseract.image_to_data(
            img, lang=lang, config=config,
            output_type=pytesseract.Output.DICT
        )
        words = []
        for i, text in enumerate(data["text"]):
            text = text.strip()
            if not text or data["conf"][i] < 20:
                continue
            words.append({
                "text": text,
                "x":    data["left"][i],
                "y":    data["top"][i],
                "w":    data["width"][i],
                "h":    data["height"][i],
                "conf": data["conf"][i],
            })
        return words
    except Exception as e:
        return [{"text": f"OCR_ERROR:{e}", "x":0,"y":0,"w":0,"h":0,"conf":0}]


def ocr_tesseract_string(img: Image.Image, lang="vie+eng") -> str:
    try:
        import pytesseract
        return pytesseract.image_to_string(img, lang=lang, config="--oem 3 --psm 6")
    except:
        return ""


# ══════════════════════════════════════════════════════════════════════════════
# ANTHROPIC VISION BACKEND
# ══════════════════════════════════════════════════════════════════════════════

def ocr_anthropic_vision(img_path: str,
                          prompt_context: str = "drainage profile drawing",
                          api_key: str = None) -> Dict:
    """
    Use Claude Vision to extract structured data from engineering drawings.
    Far more accurate than Tesseract for complex drawings.

    Returns {
        alignment_points: [...],
        structures: [...],
        crossings: [...],
        slopes: [...],
        raw_response: str
    }
    """
    try:
        import anthropic
    except ImportError:
        return {"error": "anthropic SDK not installed", "alignment_points":[], "structures":[], "crossings":[]}

    # Encode image
    with open(img_path, "rb") as f:
        img_data = f.read()

    # Detect mime type
    ext = os.path.splitext(img_path)[1].lower()
    mime_map = {".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png",
                ".tif":"image/tiff",".tiff":"image/tiff",".bmp":"image/bmp"}
    mime = mime_map.get(ext, "image/jpeg")

    img_b64 = base64.standard_b64encode(img_data).decode("utf-8")

    SYSTEM_PROMPT = """Bạn là kỹ sư phân tích bản vẽ xây dựng/hạ tầng. 
Từ ảnh bản vẽ trắc dọc hoặc mặt bằng tuyến, hãy trích xuất:
1. Các điểm lý trình và cao độ (ground_elev, design_elev)  
2. Hố ga/cống: id, lý trình, cao độ đỉnh (±), cao độ đáy (▽)
3. Giao cắt hạ tầng: loại, lý trình, cao độ
4. Độ dốc đường ống

Trả về JSON hợp lệ, không có text thêm. Format:
{
  "alignment_points": [{"station_m": 0, "ground_elev": 5.20, "design_elev": 3.80}],
  "structures": [{"id": "MH-01", "type": "MANHOLE", "station_m": 20, "top_elev": 5.10, "invert_elev": 3.70}],
  "crossings": [{"type": "WATER_PIPE", "station_m": 60, "top_elev": 4.80, "bottom_elev": 4.40}],
  "slopes": [{"from_m": 0, "to_m": 20, "value": -4.5, "unit": "permille"}],
  "notes": "bất kỳ quan sát nào"
}"""

    client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    try:
        response = client.messages.create(
            model="claude-opus-4-5",
            max_tokens=2000,
            system=SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": mime, "data": img_b64}},
                    {"type": "text", "text": f"Đây là bản vẽ {prompt_context}. Hãy trích xuất tất cả dữ liệu kỹ thuật."}
                ]
            }]
        )
        raw = response.content[0].text

        # Parse JSON response
        import json
        raw_clean = raw.strip()
        if raw_clean.startswith("```"):
            raw_clean = re.sub(r"```[a-z]*\n?", "", raw_clean).strip().rstrip("`")

        result = json.loads(raw_clean)
        result["raw_response"] = raw
        result["backend"] = "anthropic_vision"
        return result

    except Exception as e:
        return {
            "error": str(e),
            "alignment_points": [], "structures": [], "crossings": [],
            "raw_response": "", "backend": "anthropic_vision"
        }


# ══════════════════════════════════════════════════════════════════════════════
# TEXT PARSING ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def parse_engineering_text(words: List[Dict]) -> Dict:
    """
    Parse raw OCR word list into engineering values.
    Returns {stations, ground_elevs, invert_elevs, top_elevs, diameters, slopes}
    """
    stations     = []
    ground_elevs = []
    invert_elevs = []
    top_elevs    = []
    diameters    = []
    slopes       = []

    full_text = " ".join(w["text"] for w in words)

    # Pass 1: station labels
    for w in words:
        m = _RE_STATION.search(w["text"])
        if m:
            st = float(m.group(1))*1000 + float(m.group(2).replace(",","."))
            stations.append({"station": st, "x": w["x"], "y": w["y"]})

    # Pass 2: elevation values with context
    for i, w in enumerate(words):
        text = w["text"].replace(",", ".")
        ctx_before = words[i-1]["text"] if i > 0 else ""
        ctx_after  = words[i+1]["text"] if i < len(words)-1 else ""
        ctx = (ctx_before + " " + text + " " + ctx_after).lower()

        # Invert elev (▽ or 'inv' or 'invert' nearby)
        m = _RE_INVERT.search(text)
        if m or any(kw in ctx for kw in ("▽","inv","invert","inv.")):
            val = _RE_ELEV.search(text)
            if val:
                v = float(val.group(1).replace(",","."))
                if 0 < v < 50:
                    invert_elevs.append({"value": v, "x": w["x"], "y": w["y"]})
            continue

        # Top elev (± or 'top')
        m = _RE_TOP.search(text)
        if m or any(kw in ctx for kw in ("±","top","đỉnh","crown")):
            val = _RE_ELEV.search(text)
            if val:
                v = float(val.group(1).replace(",","."))
                if 0 < v < 50:
                    top_elevs.append({"value": v, "x": w["x"], "y": w["y"]})
            continue

        # Diameter
        m = _RE_DIAMETER.search(text)
        if m:
            diameters.append({"value": int(m.group(1)), "x": w["x"], "y": w["y"]})
            continue

        # Slope
        m = _RE_SLOPE.search(text)
        if m:
            slopes.append({"value": float(m.group(1).replace(",",".")), "x": w["x"], "y": w["y"]})
            continue

        # Plain elevation (numeric 1-49.xxx)
        m = _RE_ELEV.search(text)
        if m:
            v = float(m.group(1).replace(",","."))
            if 1.0 < v < 49.9 and len(m.group(1)) >= 4:
                ground_elevs.append({"value": v, "x": w["x"], "y": w["y"]})

    return {
        "stations":     stations,
        "ground_elevs": ground_elevs,
        "invert_elevs": invert_elevs,
        "top_elevs":    top_elevs,
        "diameters":    diameters,
        "slopes":       slopes,
    }


# ══════════════════════════════════════════════════════════════════════════════
# ALIGNMENT BUILDER FROM OCR RESULTS
# ══════════════════════════════════════════════════════════════════════════════

def build_alignment_from_ocr(parsed: Dict,
                              img_width: int,
                              img_height: int,
                              settings: Dict = None) -> Dict:
    """
    Convert OCR-parsed values into alignment_points and structures.
    Uses spatial proximity (pixel positions) to associate elevations with stations.
    """
    stations     = parsed.get("stations", [])
    ground_elvs  = parsed.get("ground_elevs", [])
    invert_elvs  = parsed.get("invert_elevs", [])
    top_elvs     = parsed.get("top_elevs", [])

    if not stations:
        # No station labels found – synthesise from elevation count
        stations = [{"station": i * 20, "x": i * (img_width // max(len(ground_elvs),1)),
                     "y": img_height // 2}
                    for i in range(len(ground_elvs))]

    alignment_pts = []
    for st_info in sorted(stations, key=lambda s: s["station"]):
        st = st_info["station"]
        sx = st_info["x"]

        # Find nearest ground elev by x-proximity
        ground = _nearest_by_x(ground_elvs, sx, tolerance=img_width*0.08)
        invert = _nearest_by_x(invert_elvs, sx, tolerance=img_width*0.10)
        top    = _nearest_by_x(top_elvs,    sx, tolerance=img_width*0.10)

        pt = {
            "station":     round(st, 3),
            "station_label": _fmt_station(st),
            "x": None, "y": None,
            "ground_elev":  ground["value"] if ground else None,
            "design_elev":  invert["value"] if invert else None,
            "foundation_depth": None,
            "groundwater_depth": None,
            "note": "",
            "is_break": False,
        }
        # Top elev → structure
        if top:
            pass  # handled as structure below

        alignment_pts.append(pt)

    # Structures: pair top + invert at same x
    structures = []
    for te in top_elvs:
        nearest_inv = _nearest_by_x(invert_elvs, te["x"], tolerance=img_width*0.05)
        nearest_st  = _nearest_by_x(stations, te["x"], tolerance=img_width*0.08)
        if nearest_st:
            structures.append({
                "id": f"MH-{len(structures)+1:02d}",
                "type": "MANHOLE",
                "station": nearest_st["station"],
                "top_elev": te["value"],
                "invert_elev": nearest_inv["value"] if nearest_inv else None,
                "diameter": None, "note": "OCR-detected",
            })

    if not alignment_pts:
        raise ValueError("OCR không trích xuất được đủ dữ liệu alignment")

    return _wrap_data_gis(alignment_pts, structures, [], settings)


def _nearest_by_x(items: List[Dict], x: float, tolerance: float) -> Optional[Dict]:
    best, bd = None, tolerance
    for item in items:
        d = abs(item["x"] - x)
        if d < bd:
            bd = d
            best = item
    return best


def _wrap_data_gis(alignment_pts, structures, crossings, settings) -> Dict:
    s = settings or {}
    return {
        "alignment":  alignment_pts,
        "structures": structures,
        "crossings":  crossings,
        "settings": {
            "horizontal_scale":     s.get("horizontal_scale", 1000),
            "vertical_scale":       s.get("vertical_scale", 100),
            "template_name":        s.get("template_name", "drainage_standard"),
            "interpolation_step_m": s.get("interpolation_step_m", 5),
            "slope_unit":           s.get("slope_unit", "permille"),
            "interpolation_method": s.get("interpolation_method", "linear"),
            "source": "ocr",
        }
    }


# ══════════════════════════════════════════════════════════════════════════════
# FULL OCR PIPELINE
# ══════════════════════════════════════════════════════════════════════════════

def process_image_to_profile(img_path: str,
                              backend: str = "tesseract",
                              settings: Dict = None,
                              anthropic_api_key: str = None) -> Dict:
    """
    Complete OCR pipeline: image → data dict for build_profile().

    backend: "tesseract" | "anthropic" | "auto"
             "auto" tries anthropic first, falls back to tesseract
    """
    if backend == "anthropic" or backend == "auto":
        result = ocr_anthropic_vision(img_path, api_key=anthropic_api_key)
        if not result.get("error") and result.get("alignment_points"):
            # Convert Anthropic format → profile format
            data = _anthropic_result_to_profile(result, settings)
            return {"data": data, "meta": {"backend":"anthropic_vision",
                    "points_extracted": len(data["alignment"]),
                    "structures_found": len(data["structures"])}}
        if backend == "anthropic":
            if result.get("error"):
                raise ValueError(f"Anthropic Vision error: {result['error']}")

    # Tesseract pipeline
    img = preprocess_image(img_path)
    words = ocr_tesseract(img)
    if not words or all(w["conf"] < 30 for w in words):
        img = preprocess_image_enhanced(img_path)
        words = ocr_tesseract(img)

    parsed = parse_engineering_text(words)
    w, h = img.size
    data = build_alignment_from_ocr(parsed, w, h, settings)

    return {
        "data": data,
        "meta": {
            "backend": "tesseract",
            "words_detected": len(words),
            "stations_found": len(parsed["stations"]),
            "ground_elevs_found": len(parsed["ground_elevs"]),
            "invert_elevs_found": len(parsed["invert_elevs"]),
            "structures_found": len(data["structures"]),
        }
    }


def _anthropic_result_to_profile(result: Dict, settings: Dict = None) -> Dict:
    """Convert Anthropic Vision JSON output to profile_engine format."""
    alignment_pts = []
    for ap in result.get("alignment_points", []):
        st = float(ap.get("station_m", ap.get("station", 0)))
        alignment_pts.append({
            "station": round(st, 3),
            "station_label": _fmt_station(st),
            "x": None, "y": None,
            "ground_elev":  _sf(ap.get("ground_elev")),
            "design_elev":  _sf(ap.get("design_elev")),
            "foundation_depth": None,
            "groundwater_depth": None,
            "note": "", "is_break": False,
        })

    structures = []
    for s in result.get("structures", []):
        st = float(s.get("station_m", s.get("station", 0)))
        structures.append({
            "id":          str(s.get("id", f"ST-{len(structures)+1:02d}")),
            "type":        str(s.get("type", "MANHOLE")),
            "station":     round(st, 3),
            "top_elev":    _sf(s.get("top_elev")),
            "invert_elev": _sf(s.get("invert_elev")),
            "diameter":    _sf(s.get("diameter")),
            "note":        "OCR-Anthropic",
        })

    crossings = []
    for c in result.get("crossings", []):
        st = float(c.get("station_m", c.get("station", 0)))
        crossings.append({
            "id":           f"CR-{len(crossings)+1:02d}",
            "type":         str(c.get("type", "OTHER")),
            "station":      round(st, 3),
            "top_elev":     _sf(c.get("top_elev")),
            "bottom_elev":  _sf(c.get("bottom_elev")),
            "owner":        str(c.get("owner", "")),
            "note":         "OCR-Anthropic",
        })

    if not alignment_pts:
        raise ValueError("Anthropic Vision không trích xuất được alignment points")

    return _wrap_data_gis(alignment_pts, structures, crossings, settings)


def _sf(v):
    try: return round(float(v), 4)
    except: return None

def _fmt_station(m: float) -> str:
    km = int(m // 1000); rem = m - km * 1000
    return f"{km}+{rem:07.3f}"
