# InfraProfile AI – Desktop App v5.0

Ứng dụng desktop tự động dựng trắc dọc, mặt cắt dọc theo tuyến hạ tầng.

## Cài đặt nhanh

### Yêu cầu tối thiểu
- **Python 3.9+** — https://python.org/downloads
- **4GB RAM** — cho xử lý DXF lớn
- Windows 10+ / macOS 11+ / Ubuntu 20.04+

### Chạy ngay (không cần Node.js)

```bash
# 1. Giải nén package
# 2. Cài Python deps (chỉ cần 1 lần)
pip install -r requirements.txt

# 3. Chạy app
python3 launch.py
```

Trình duyệt sẽ tự động mở với giao diện đầy đủ.

---

### Chạy với cửa sổ desktop thực sự (Electron)

```bash
# Cần Node.js 18+ từ https://nodejs.org
npm install
npm start
```

Màn hình splash → cửa sổ desktop riêng biệt, không cần trình duyệt.

---

## Các cách chạy

| Cách | Yêu cầu | Kết quả |
|------|---------|---------|
| `python3 launch.py` | Python 3.9+ | Mở trong trình duyệt |
| `python3 launch.py --no-window` | Python 3.9+ | Server only, tự mở browser |
| `npm start` | Python + Node.js | Cửa sổ Electron độc lập |
| `./run_browser.sh` | Python 3.9+ (Linux/Mac) | Script tự động |
| `run_browser.bat` | Python 3.9+ (Windows) | Script tự động |

---

## Tính năng (Phase 1–5)

### 📊 Phase 1–2: Excel + Templates
- Upload Excel 4-sheet → trắc dọc tự động
- 3 template: Thoát nước, Cấp nước, Giao thông
- Xuất PDF A3, DXF AutoCAD (17 layer), CSV

### 🗺 Phase 3: CAD mặt bằng
- Upload DXF → detect polyline tuyến tự động
- Chainage từ vertices, detect block hố ga
- Parse TEXT ▽/± trong bản vẽ → cao độ
- Detect đường giao cắt theo layer (HTKT_DIEN...)
- Merge DXF + Excel survey

### 🌍 Phase 4: GIS / DEM / OCR
- GeoTIFF DEM → sample cao độ dọc tuyến
- LandXML, GeoJSON, Shapefile
- Scan bản vẽ cũ → OCR (Tesseract / Claude Vision)
- Kiểm tra kỹ thuật TCVN 7957, TCVN 4054

### 📐 Phase 4.5: Khối lượng & Tiên lượng
- Tính khối lượng đào/đắp (prismatoid formula)
- BOQ 5 chương (đất, đệm, ống, hố ga, thử nghiệm)
- Xuất Excel BOQ theo định mức VN

### 👥 Phase 5: Multi-user & Projects
- Đăng ký / đăng nhập (auth PBKDF2)
- Quản lý projects, lưu nhiều version
- So sánh 2 version (diff design_elev)
- Share link với expiry

---

## Cấu trúc file input Excel

Sheet | Cột bắt buộc | Cột tuỳ chọn
------|-------------|-------------
**alignment** | station, ground_elev | x, y, design_elev, foundation_depth, groundwater_depth, note
**structures** | id, type, station | top_elev, invert_elev, diameter
**crossings** | id, type, station | top_elev, bottom_elev, owner
**settings** | key/value | horizontal_scale, vertical_scale, template_name...

**Ghi chú:** Ghi `BREAK` hoặc `HỐ GA` vào cột `note` để đánh dấu điểm không nội suy qua.

---

## Định dạng DXF được nhận diện

```
Layer               → Ý nghĩa
TUYEN_CHINH         → Polyline tuyến chính
MH_*, HT_*, GA_*    → Block hố ga → MANHOLE
HTKT_DIEN           → Giao cắt điện → POWER_CABLE
HTKT_CAP_NUOC       → Giao cắt cấp nước → WATER_PIPE
HTKT_VIEN_THONG     → Giao cắt viễn thông → TELECOM
CAO_DO              → TEXT cao độ (▽ invert, ± top, số thường = ground)
```

---

## API (chạy trên port tự động)

Sau khi khởi động, truy cập `http://127.0.0.1:{PORT}/docs` để xem Swagger UI đầy đủ.

Các endpoint chính:
- `POST /api/upload-excel` — Excel → profile
- `POST /api/upload-dxf` + `POST /api/process-dxf` — CAD pipeline
- `POST /api/merge-cad-excel` — Merge
- `POST /api/upload-gis` — GeoJSON / LandXML / CSV
- `POST /api/upload-image-ocr` — OCR scan
- `POST /api/validate` — Kiểm tra TCVN
- `POST /api/generate-boq` — Tính tiên lượng
- `POST /api/export-pdf` / `dxf` / `boq-excel`
- `POST /api/auth/register` / `login`
- `GET/POST /api/projects` + versions + diff

---

## Xử lý file dữ liệu thực (TD_Tuyến_1.xls)

File theo định dạng **segment-based** (mỗi row = một đoạn ống):

```
Col 0,1 → Tên điểm đầu/cuối (1.1 → 1.2)
Col 2   → Chiều dài đoạn (m)
Col 3   → Chiều dài cộng dồn → station
Col 5   → Đường kính D (m)
Col 6,7 → Cao độ đáy ống đầu/cuối
Col 8   → Cao độ mặt đất tự nhiên
Col 27  → Cao độ mặt đất thiết kế
```

---

## Troubleshooting

**"ModuleNotFoundError"** → `pip install -r requirements.txt`

**Port bị chiếm** → `python3 launch.py --port 8800`

**DXF không detect tuyến** → Kiểm tra layer polyline có chứa TUYEN, ALIGN, TIM, CL không

**OCR kết quả kém** → Tăng DPI scan (≥300dpi), dùng backend Claude Vision

---

## License
MIT — sử dụng tự do cho mục đích thương mại và học thuật.
