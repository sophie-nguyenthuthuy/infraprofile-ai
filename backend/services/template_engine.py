"""
Template Engine – InfraProfile AI Phase 2
Loads JSON templates, validates, merges with user overrides.
"""
import json, os, copy
from typing import Dict, Any, Optional

TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "..", "templates")

_CACHE: Dict[str, Dict] = {}

# ─── PUBLIC API ────────────────────────────────────────────────────────────────

def list_templates() -> list:
    """Return [{id, name, description}] for all available templates."""
    result = []
    for fname in os.listdir(TEMPLATE_DIR):
        if fname.endswith(".json"):
            try:
                t = load_template(fname[:-5])
                result.append({"id": t["id"], "name": t["name"],
                               "description": t.get("description","")})
            except:
                pass
    return result

def load_template(template_id: str) -> Dict:
    """Load and cache a template by id.  Raises ValueError if not found."""
    if template_id in _CACHE:
        return copy.deepcopy(_CACHE[template_id])

    path = os.path.join(TEMPLATE_DIR, f"{template_id}.json")
    if not os.path.exists(path):
        # Fallback to drainage_standard
        path = os.path.join(TEMPLATE_DIR, "drainage_standard.json")

    with open(path, "r", encoding="utf-8") as f:
        tmpl = json.load(f)

    _validate_template(tmpl)
    _CACHE[template_id] = tmpl
    return copy.deepcopy(tmpl)

def merge_settings(template: Dict, user_settings: Dict) -> Dict:
    """
    Merge user overrides into template drawing settings.
    User settings always win for numeric/scale values.
    Returns a flattened settings dict for export engines.
    """
    merged = copy.deepcopy(template)
    drawing = merged.setdefault("drawing", {})

    overridable = ["horizontal_scale","vertical_scale","interpolation_step_m",
                   "slope_unit","interpolation_method","bilingual"]
    for k in overridable:
        if k in user_settings and user_settings[k] is not None:
            drawing[k] = user_settings[k]

    # Merge any user-supplied layer overrides
    if "layer_overrides" in user_settings:
        for layer_name, overrides in user_settings["layer_overrides"].items():
            if layer_name in merged.get("layers", {}):
                merged["layers"][layer_name].update(overrides)

    # Merge title block meta
    if "title_meta" in user_settings:
        merged.setdefault("title_meta", {}).update(user_settings["title_meta"])

    return merged

def get_layer_defs(template: Dict) -> list:
    """Return [(name, color, linetype, lineweight), ...] for ezdxf."""
    result = []
    for name, spec in template.get("layers", {}).items():
        result.append((
            name,
            spec.get("color", 7),
            spec.get("linetype", "CONTINUOUS"),
            spec.get("lineweight", 25),
        ))
    return result

def get_block_spec(template: Dict, struct_type: str) -> Optional[Dict]:
    """
    Return block spec for a structure type string.
    Normalises type → looks up in template.blocks.
    """
    blocks = template.get("blocks", {})
    # Direct match
    if struct_type in blocks:
        return blocks[struct_type]
    # Normalise: PIPE_ROUND → PIPE_ROUND, MANHOLE → MANHOLE, etc.
    t_upper = struct_type.upper()
    for key in blocks:
        if t_upper == key.upper():
            return blocks[key]
    # Fuzzy: starts-with match
    for key in blocks:
        if t_upper.startswith(key.upper().rstrip("_")):
            return blocks[key]
    # Default: MANHOLE for anything with "MANHOLE"/"GA"/"HO"
    if any(x in t_upper for x in ("MANHOLE","GA","HO")):
        return blocks.get("MANHOLE")
    if "PIPE" in t_upper or "CONG" in t_upper:
        return blocks.get("PIPE_ROUND")
    return None

def get_crossing_block_spec(template: Dict, crossing_type: str) -> Dict:
    """Return block spec for a crossing type."""
    ctype_map = template.get("crossing_type_map", {})
    block_key = ctype_map.get(crossing_type.upper(), "CROSSING_OTHER")
    return template.get("blocks", {}).get(block_key, {
        "block_name": "CROSS_X",
        "symbol_type": "crossing_generic",
        "line_color": 3,
        "layer": "STRUCT_CROSSING",
        "text_layer": "PROFILE_TEXT",
    })

def get_pdf_colors(template: Dict) -> Dict:
    return template.get("colors_pdf", {
        "ground":"#1DB896","design":"#D85A30","foundation":"#7C6FE0",
        "groundwater":"#3A8FD4","manhole":"#D85A30","pipe":"#D85A30",
        "crossing":"#1DB896","slope_ok":"#1DB896","slope_warn":"#E8C23A",
        "grid":"#D3D1C7","text":"#2C2C2A","table_hdr":"#3C3489","table_bg":"#F1EFE8",
    })

def get_text_height(template: Dict, key: str) -> float:
    return template.get("text_heights", {}).get(key, 2.0)

def get_table_rows(template: Dict) -> list:
    drawing = template.get("drawing", {})
    fields  = drawing.get("table_rows", ["station_label","ground_elev","design_elev","cover_depth"])
    labels  = drawing.get("table_row_labels", fields)
    return list(zip(fields, labels))

def resolve_block_name_from_cad(template: Dict, cad_block_name: str) -> Optional[str]:
    """
    Given a CAD block name (e.g. 'MH_600'), return the InfraProfile struct type.
    Uses template.block_name_map prefix matching.
    """
    bmap = template.get("block_name_map", {})
    cad_upper = cad_block_name.upper()
    for prefix, struct_type in bmap.items():
        if cad_upper.startswith(prefix.upper()):
            return struct_type
    return None

def save_custom_template(template_id: str, data: Dict) -> str:
    """Save a custom / company template JSON. Returns saved path."""
    if not template_id.replace("_","").replace("-","").isalnum():
        raise ValueError("template_id phải chỉ chứa ký tự, số, _ hoặc -")
    _validate_template(data)
    path = os.path.join(TEMPLATE_DIR, f"{template_id}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    _CACHE.pop(template_id, None)  # invalidate cache
    return path

# ─── INTERNAL ──────────────────────────────────────────────────────────────────

def _validate_template(tmpl: Dict):
    required = ["id", "name", "layers", "blocks"]
    for k in required:
        if k not in tmpl:
            raise ValueError(f"Template thiếu trường bắt buộc: '{k}'")
    # Validate each layer has at least color
    for name, spec in tmpl.get("layers", {}).items():
        if "color" not in spec:
            raise ValueError(f"Layer '{name}' thiếu trường 'color'")
