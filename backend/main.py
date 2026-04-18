"""InfraProfile AI – Complete Backend API (Phases 1-5)"""
from fastapi import FastAPI, UploadFile, File, HTTPException, Body, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
import tempfile, os, asyncio, json, re, pathlib

from services.excel_parser   import parse_excel
from services.profile_engine import build_profile
from services.cad_bridge     import parse_dxf_file, detect_alignments, process_dxf_to_profile
from services.dxf_export     import export_dxf
from services.pdf_export     import export_pdf
from services.template_engine import list_templates, load_template, save_custom_template
from services.gis_service    import parse_csv_xyz, parse_geojson, parse_landxml, sample_dem
from services.ocr_service    import process_image_to_profile
from services.rule_engine    import validate_profile
from services.volume_engine  import compute_earthwork, generate_boq, export_boq_excel, compute_slope_table
from services.project_store  import (
    init_db, register_user, login, verify_token, logout,
    create_project, list_projects, get_project, update_project, delete_project,
    save_version, list_versions, get_version, diff_versions,
    share_project, get_project_by_share_token,
    create_snapshot_share, get_snapshot_share, delete_snapshot_share,
)
from services.hydraulics_service import compute_hydraulics
from services.auto_design import auto_design_invert
from services.report_export import export_report_xlsx
from services.manhole_advisor import advise_manholes
from services.drainage_flow import rational_flow, size_pipe_from_flow, size_for_catchment

app = FastAPI(title="InfraProfile AI", version="5.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
UPLOAD_DIR = tempfile.mkdtemp()
EXPORT_DIR = tempfile.mkdtemp()

# ── File download store ───────────────────────────────────────────────────────
import secrets as _secrets
_FILE_STORE: dict = {}   # {id: (filepath, filename)}

def _store_file(path: str, filename: str) -> str:
    fid = _secrets.token_urlsafe(16)
    _FILE_STORE[fid] = (path, filename)
    return fid

@app.get("/download/{file_id}")
async def download_file(file_id: str):
    """Serve export file with headers that macOS Chrome will download."""
    from fastapi.responses import Response
    entry = _FILE_STORE.get(file_id)
    if not entry:
        raise HTTPException(404, "File không tìm thấy")
    path, filename = entry
    if not os.path.exists(path):
        raise HTTPException(404, "File đã bị xoá")
    ext = filename.rsplit(".",1)[-1].lower()
    mime_map = {
        "pdf":  "application/pdf",
        "dxf":  "application/octet-stream",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "csv":  "text/csv",
    }
    mime = mime_map.get(ext, "application/octet-stream")
    data = open(path, "rb").read()
    # RFC 5987 encoded filename for non-ASCII support
    import urllib.parse
    fname_encoded = urllib.parse.quote(filename, safe="")
    return Response(
        content=data,
        media_type=mime,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{fname_encoded}",
            "Content-Length": str(len(data)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Expose-Headers": "Content-Disposition",
        }
    )

# Locate frontend directory relative to this file
_THIS_DIR    = pathlib.Path(__file__).parent
_FRONTEND    = _THIS_DIR.parent / "frontend"
_INDEX_HTML  = _FRONTEND / "index.html"

@app.on_event("startup")
async def startup(): await init_db()

def _serve_frontend_html():
    """Serve frontend with API pointing to same-origin (empty string = relative URLs)."""
    if not _INDEX_HTML.exists():
        raise HTTPException(404, f"Frontend not found at {_INDEX_HTML}")
    html = _INDEX_HTML.read_text(encoding="utf-8")
    # Force API to be same-origin (relative) - eliminates cross-origin download issues
    html = re.sub(
        r"const API = 'http://[^']*'",
        "const API = ''",
        html
    )
    return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})

@app.get("/", response_class=HTMLResponse)
async def serve_root(): return _serve_frontend_html()

@app.get("/app", response_class=HTMLResponse)
async def serve_app(): return _serve_frontend_html()

# ── Auth ──────────────────────────────────────────────────────────────────────
async def require_user(authorization: str = Header(default="")):
    token = authorization.removeprefix("Bearer ").strip()
    if not token: raise HTTPException(401, "Cần đăng nhập")
    u = await verify_token(token)
    if not u: raise HTTPException(401, "Token hết hạn")
    return u

def _save(file, content): 
    p = os.path.join(UPLOAD_DIR,(file.filename or "f").replace("/","_"))
    open(p,"wb").write(content); return p

def _merge_elevs(cad_pts, excel_pts):
    em = {}
    for p in excel_pts:
        for f in ["ground_elev","design_elev","groundwater_depth","foundation_depth"]:
            if p.get(f) is not None: em.setdefault(round(p["station"],0),{})[f]=p[f]
    for p in cad_pts:
        for f,v in em.get(round(p["station"],0),{}).items():
            if p.get(f) is None: p[f]=v

# ── Phase 1+2: Excel + Templates ──────────────────────────────────────────────
@app.post("/api/upload-excel")
async def upload_excel(file: UploadFile = File(...)):
    p=_save(file,await file.read())
    try:
        d=parse_excel(p); pr=build_profile(d)
        return {"status":"ok","profile":pr,"settings":d.get("settings",{})}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/export-pdf")
async def ep(payload:dict=Body(...)):
    try:
        sheet_len = payload.get("sheet_length_m")
        try:
            sheet_len = float(sheet_len) if sheet_len not in (None,"","0",0) else None
        except Exception:
            sheet_len = None
        p=export_pdf(payload["profile"],payload.get("settings",{}),EXPORT_DIR,sheet_length_m=sheet_len)
        name = "infraprofile_trachdoc_multisheet.pdf" if sheet_len else "infraprofile_trachdoc.pdf"
        fid = _store_file(p,name)
        return {"status":"ok","download_id":fid,"filename":name}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/hydraulics")
async def hyd(payload:dict=Body(...)):
    try:
        return compute_hydraulics(
            payload["profile"],
            pipe_diameter_mm=payload.get("pipe_diameter_mm",500),
            material=payload.get("material","concrete"),
            manning_n=payload.get("manning_n"),
            design_flow_lps=payload.get("design_flow_lps"),
            design_flow_mode=payload.get("design_flow_mode","full"),
        )
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/share")
async def create_share(payload:dict=Body(...)):
    try:
        r = await create_snapshot_share(
            payload["profile"],
            settings=payload.get("settings",{}),
            title=payload.get("title","Trắc dọc"),
            days_valid=int(payload.get("days_valid",30)),
            meta=payload.get("meta",{}),
        )
        return r
    except Exception as e: raise HTTPException(400,str(e))

@app.get("/api/share/{token}")
async def get_share(token:str):
    d = await get_snapshot_share(token)
    if not d: raise HTTPException(404,"Link đã hết hạn hoặc không tồn tại")
    return d

@app.delete("/api/share/{token}")
async def del_share(token:str):
    ok = await delete_snapshot_share(token)
    return {"status":"ok" if ok else "not_found"}

@app.get("/s/{token}", response_class=HTMLResponse)
async def serve_share_page(token:str):
    share_html = _FRONTEND / "share.html"
    if not share_html.exists(): raise HTTPException(404,"share.html không tìm thấy")
    return HTMLResponse(content=share_html.read_text(encoding="utf-8"))

@app.post("/api/export-dxf")
async def ed(payload:dict=Body(...)):
    try:
        p=export_dxf(payload["profile"],payload.get("settings",{}),EXPORT_DIR)
        fid = _store_file(p,"infraprofile_trachdoc.dxf")
        return {"status":"ok","download_id":fid,"filename":"infraprofile_trachdoc.dxf"}
    except Exception as e: raise HTTPException(400,str(e))

@app.get("/api/templates")
def gtmpls(): return list_templates()

@app.get("/api/templates/{tid}")
def gtmpl(tid:str):
    try: return load_template(tid)
    except Exception as e: raise HTTPException(404,str(e))

@app.post("/api/templates/{tid}")
async def ctmpl(tid:str,data:dict=Body(...)):
    try: save_custom_template(tid,data); return {"status":"ok"}
    except Exception as e: raise HTTPException(400,str(e))

# ── Phase 3: CAD ──────────────────────────────────────────────────────────────
@app.post("/api/upload-dxf")
async def udxf(file:UploadFile=File(...)):
    p=_save(file,await file.read())
    try:
        inv=parse_dxf_file(p); cands=detect_alignments(inv)
        return {"status":"ok","file_path":p,"layer_names":inv["layer_names"],
                "entity_counts":{k:len(v) for k,v in inv.items() if isinstance(v,list) and k!="layer_names"},
                "candidates":[{"id":c["id"],"layer":c["layer"],"length":round(c["length"],2),"vertex_count":c["vertex_count"],"score":round(c["score"],1)} for c in cands]}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/process-dxf")
async def pdxf(payload:dict=Body(...)):
    fp=payload.get("file_path","")
    if not fp or not os.path.exists(fp): raise HTTPException(400,"file_path không hợp lệ")
    try:
        r=process_dxf_to_profile(fp,payload.get("config",{}))
        pr=build_profile(r["data"])
        return {"status":"ok","profile":pr,"settings":r["data"]["settings"],"meta":r["meta"],"source":"cad_bridge"}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/merge-cad-excel")
async def mce(dxf_file:UploadFile=File(...),excel_file:UploadFile=File(...)):
    dp=_save(dxf_file,await dxf_file.read()); xp=_save(excel_file,await excel_file.read())
    try:
        cad=process_dxf_to_profile(dp); cd=cad["data"]
        xd=parse_excel(xp)
        _merge_elevs(cd["alignment"],xd.get("alignment",[])); cd["structures"].extend(xd.get("structures",[])); cd["crossings"].extend(xd.get("crossings",[]))
        if xd.get("settings"): cd["settings"].update(xd["settings"])
        pr=build_profile(cd)
        return {"status":"ok","profile":pr,"settings":cd["settings"],"meta":cad["meta"],"source":"cad_excel_merge",
                "merge_stats":{"cad_pts":len(cad["data"]["alignment"]),"excel_pts":len(xd.get("alignment",[])),"structures_total":len(cd["structures"]),"crossings_total":len(cd["crossings"])}}
    except Exception as e: raise HTTPException(400,str(e))

# ── Phase 4: GIS / DEM / OCR / Validation ────────────────────────────────────
@app.post("/api/upload-gis")
async def ugis(file:UploadFile=File(...),settings:str="{}"):
    p=_save(file,await file.read()); s=json.loads(settings); fn=(file.filename or "").lower()
    try:
        if fn.endswith(".csv"): d=parse_csv_xyz(p,settings=s)
        elif fn.endswith(".geojson") or fn.endswith(".json"): d=parse_geojson(p,settings=s)
        elif fn.endswith(".xml"): d=parse_landxml(p,settings=s)
        else: raise ValueError(f"Định dạng chưa hỗ trợ: {fn.split('.')[-1]}")
        pr=build_profile(d)
        return {"status":"ok","profile":pr,"settings":d["settings"],"source":"gis","point_count":len(d["alignment"])}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/upload-image-ocr")
async def uocr(file:UploadFile=File(...),backend:str="tesseract",settings:str="{}"):
    p=_save(file,await file.read()); s=json.loads(settings)
    try:
        r=process_image_to_profile(p,backend=backend,settings=s)
        pr=build_profile(r["data"])
        return {"status":"ok","profile":pr,"settings":r["data"]["settings"],"source":"ocr","meta":r["meta"]}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/validate")
async def validate(payload:dict=Body(...)):
    try: return validate_profile(payload["profile"],payload.get("settings",{}))
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/export-report-xlsx")
async def export_report(payload:dict=Body(...)):
    """Unified Excel report: overview + points + slopes + structures + crossings + hydraulics + warnings."""
    try:
        out = os.path.join(EXPORT_DIR, "infraprofile_report.xlsx")
        export_report_xlsx(
            out,
            profile=payload["profile"],
            hydraulics=payload.get("hydraulics"),
            validation=payload.get("validation"),
            meta=payload.get("meta"),
        )
        fid = _store_file(out, "infraprofile_baocao.xlsx")
        return {"status":"ok","download_id":fid,"filename":"infraprofile_baocao.xlsx"}
    except Exception as e: raise HTTPException(400, str(e))

@app.post("/api/auto-design")
async def auto_design(payload:dict=Body(...)):
    """Synthesize design invert from ground + target cover constraints."""
    try:
        return auto_design_invert(
            payload["profile"],
            target_cover_m=float(payload.get("target_cover_m", 1.5)),
            min_cover_m=float(payload.get("min_cover_m", 0.7)),
            max_cover_m=float(payload.get("max_cover_m", 6.0)),
            min_slope_permille=float(payload.get("min_slope_permille", 3.0)),
            max_slope_permille=float(payload.get("max_slope_permille", 50.0)),
            flow_direction=payload.get("flow_direction", "forward"),
        )
    except Exception as e: raise HTTPException(400, str(e))

# ── Phase 4.5: Volume + BOQ ───────────────────────────────────────────────────
@app.post("/api/compute-earthwork")
async def ew(payload:dict=Body(...)):
    try: return compute_earthwork(payload["profile"],pipe_diameter_mm=payload.get("pipe_diameter_mm",500),soil_type=payload.get("soil_type","medium"),pipe_bedding_m=payload.get("pipe_bedding_m",0.10))
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/generate-boq")
async def gboq(payload:dict=Body(...)):
    try:
        pr=payload["profile"]; ew2=compute_earthwork(pr,pipe_diameter_mm=payload.get("pipe_diameter_mm",500),soil_type=payload.get("soil_type","medium"))
        boq=generate_boq(pr,ew2,pipe_diameter_mm=payload.get("pipe_diameter_mm",500),unit_rates=payload.get("unit_rates"),project_meta=payload.get("project_meta"))
        boq["_segments"]=ew2.get("segments",[]); return {"earthwork":ew2,"boq":boq}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/export-boq-excel")
async def eboq(payload:dict=Body(...)):
    try:
        out=os.path.join(EXPORT_DIR,"boq.xlsx"); export_boq_excel(payload["boq"],out)
        fid = _store_file(out,"infraprofile_boq.xlsx")
        return {"status":"ok","download_id":fid,"filename":"infraprofile_boq.xlsx"}
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/manhole-advisor")
async def mh_advise(payload:dict=Body(...)):
    """Suggest manhole stations per TCVN spacing + slope breaks."""
    try:
        return advise_manholes(
            payload["profile"],
            pipe_diameter_mm=float(payload.get("pipe_diameter_mm", 500)),
            slope_break_threshold_permille=float(payload.get("slope_break_threshold_permille", 5.0)),
            max_spacing_override_m=payload.get("max_spacing_override_m"),
        )
    except Exception as e: raise HTTPException(400, str(e))

@app.post("/api/drainage-flow")
async def drainage(payload:dict=Body(...)):
    """Rational-method flow + pipe sizing (Manning)."""
    try:
        if "catchment_area_ha" in payload and "slope_permille" in payload:
            return size_for_catchment(
                runoff_coefficient=float(payload["runoff_coefficient"]),
                rainfall_intensity_mm_per_hr=float(payload["rainfall_intensity_mm_per_hr"]),
                catchment_area_ha=float(payload["catchment_area_ha"]),
                slope_permille=float(payload["slope_permille"]),
                manning_n=float(payload.get("manning_n", 0.013)),
                fill_ratio_max=float(payload.get("fill_ratio_max", 0.75)),
            )
        if "Q_m3_s" in payload:
            return {"sizing": size_pipe_from_flow(
                q_m3_s=float(payload["Q_m3_s"]),
                slope_permille=float(payload["slope_permille"]),
                manning_n=float(payload.get("manning_n", 0.013)),
                fill_ratio_max=float(payload.get("fill_ratio_max", 0.75)),
            )}
        return {"flow": rational_flow(
            runoff_coefficient=float(payload["runoff_coefficient"]),
            rainfall_intensity_mm_per_hr=float(payload["rainfall_intensity_mm_per_hr"]),
            catchment_area_ha=float(payload["catchment_area_ha"]),
        )}
    except Exception as e: raise HTTPException(400, str(e))

@app.post("/api/slope-table")
async def stbl(payload:dict=Body(...)): 
    try: return compute_slope_table(payload["profile"])
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/export-csv")
async def export_csv_route(payload:dict=Body(...)):
    """Accept CSV text from frontend, save to file, return download_id."""
    try:
        csv_data = payload.get("csv_data","")
        filename = payload.get("filename","infraprofile.csv")
        out = os.path.join(EXPORT_DIR, filename)
        with open(out,"w",encoding="utf-8-sig") as f:
            f.write(csv_data)
        fid = _store_file(out, filename)
        return {"status":"ok","download_id":fid,"filename":filename}
    except Exception as e: raise HTTPException(400,str(e))

# ── Phase 5: Auth + Projects + Versions ──────────────────────────────────────
@app.post("/api/auth/register")
async def areg(payload:dict=Body(...)):
    try: return await register_user(payload["username"],payload["email"],payload["password"],payload.get("full_name",""),payload.get("role","engineer"))
    except ValueError as e: raise HTTPException(400,str(e))
    except KeyError as e: raise HTTPException(400,f"Thiếu trường bắt buộc: {e.args[0]}")

@app.post("/api/auth/login")
async def alog(payload:dict=Body(...)):
    try: return await login(payload["username"],payload["password"])
    except ValueError as e: raise HTTPException(401,str(e))
    except KeyError as e: raise HTTPException(400,f"Thiếu trường bắt buộc: {e.args[0]}")

@app.post("/api/auth/logout")
async def algt(user=Depends(require_user),authorization:str=Header(default="")):
    await logout(authorization.removeprefix("Bearer ").strip()); return {"status":"ok"}

@app.get("/api/auth/me")
async def ame(user=Depends(require_user)): return user

@app.post("/api/projects")
async def cpj(payload:dict=Body(...),user=Depends(require_user)):
    try: return await create_project(user["id"],payload["name"],payload.get("description",""),payload.get("project_type","drainage"),payload.get("template_name","drainage_standard"),payload.get("tags",[]))
    except Exception as e: raise HTTPException(400,str(e))

@app.get("/api/projects")
async def lpj(user=Depends(require_user)): return await list_projects(user["id"])

@app.get("/api/projects/{pid}")
async def gpj(pid:str,user=Depends(require_user)):
    p=await get_project(pid,user["id"])
    if not p: raise HTTPException(404,"Project không tìm thấy")
    return p

@app.patch("/api/projects/{pid}")
async def upj(pid:str,payload:dict=Body(...),user=Depends(require_user)):
    await update_project(pid,payload); return {"status":"ok"}

@app.delete("/api/projects/{pid}")
async def dpj(pid:str,user=Depends(require_user)):
    await delete_project(pid); return {"status":"ok"}

@app.post("/api/projects/{pid}/versions")
async def svr(pid:str,payload:dict=Body(...),user=Depends(require_user)):
    try: return await save_version(pid,user["id"],payload["profile"],payload.get("settings",{}),payload.get("label",""),payload.get("change_summary",""))
    except Exception as e: raise HTTPException(400,str(e))

@app.get("/api/projects/{pid}/versions")
async def lvr(pid:str,user=Depends(require_user)): return await list_versions(pid)

@app.get("/api/versions/{vid}")
async def gvr(vid:str,user=Depends(require_user)):
    v=await get_version(vid)
    if not v: raise HTTPException(404,"Version không tìm thấy")
    return v

@app.get("/api/versions/{va}/diff/{vb}")
async def dvr(va:str,vb:str,user=Depends(require_user)):
    try: return await diff_versions(va,vb)
    except Exception as e: raise HTTPException(400,str(e))

@app.post("/api/projects/{pid}/share")
async def spj(pid:str,payload:dict=Body(...),user=Depends(require_user)):
    return await share_project(pid,payload.get("shared_with_id"),payload.get("permission","view"),payload.get("days_valid",30))

@app.get("/api/shared/{token}")
async def gsh(token:str):
    p=await get_project_by_share_token(token)
    if not p: raise HTTPException(404,"Link chia sẻ hết hạn")
    return p

@app.get("/health")
def health(): return {"status":"running","version":"5.0",
    "phases":["excel","templates","cad","gis","ocr","validation","volumes","boq","auth","projects","versions"]}
