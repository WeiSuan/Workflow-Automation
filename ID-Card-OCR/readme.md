# 台灣國民身分證地端離線 OCR 基準評測 POC

本專案為台灣國民身分證（正面與反面）地端離線 OCR 技術調研 POC，針對純 CPU 本機環境（Windows、Intel Xeon Platinum 8370C 2 核心 / 4 執行緒、16 GB RAM、無 GPU、Python 3.11.9）建置可重現的單張辨識管線與三階段控制變數基準評測，系統性比較：

* **4 種免訓練／預訓練邊界與欄位定位方法**：`contour_roi`（護貝感知 OpenCV 輪廓 + 透視校正）、`feature_homography_roi`（AKAZE 特徵點 Homography）、`dbnet_anchor`（全圖 `det+rec` + 印刷標籤空間錨點）、`hybrid_rectify_anchor`（外框校正 + 標籤錨點動態切框）。
* **5 種定位後影像前處理策略**：`raw`、`clahe_lab`、`denoise_sharpen`、`adaptive_binarize`（純 OpenCV 高斯自適應二值化）、`field_chromatic`（黑墨紅通道 + 紅墨 `統一編號` CIELAB `a*`／綠通道增強）。
* **4 套本地離線繁體中文 OCR 引擎**：`RapidOCR (ONNX)`、`PaddleOCR (CPU 2.9.1)`、`Tesseract (5.5 chi_tra)`、`EasyOCR (ch_tra / zh_tra_g1)`。
* **固定 11 欄位結構化 JSON 輸出與領域校驗**：
  * 正面（5 欄）：`姓名`（`name`）、`出生年月日`（`birth_date`）、`性別`（`gender`）、`統一編號`（`id_number`）、`發證日期`（`issue_date`，保留完整字串）
  * 反面（6 欄）：`父`（`father`）、`母`（`mother`）、`配偶`（`spouse`）、`役別`（`military_service`）、`出生地`（`birthplace`）、`住址`（`address`）

完整量化數據、優缺點比較表與適用場景建議請見 [result.md](result.md)。

---

## 系統管線架構

```text
UTF-8 Safe Loader (np.fromfile + cv2.imdecode)
   │  (原圖 BGR，解決 Windows 中文／全形括號檔名問題)
   ▼
Stage 1: Boundary & Field Localization (4 種定位法，統一吃原圖 BGR)
   │  contour_roi | feature_homography_roi | dbnet_anchor | hybrid_rectify_anchor
   ▼
Stage 2: OCR Photometric Preprocessing (5 種前處理，套用於校正圖或欄位 ROI)
   │  raw | clahe_lab | denoise_sharpen | adaptive_binarize | field_chromatic
   ▼
Stage 3: Local Offline OCR Inference (CPU 執行緒上限=2；評測期採獨立子程序隔離)
   │  rapidocr | paddleocr | tesseract | easyocr
   │  (單行 ROI 跳過偵測；雙行 address 維持框內偵測；全圖模式上限 max_side=1600)
   ▼
Stage 4: Domain Post-Processing, Validation & PII Masking
   └─ 11 欄位 JSON 契約 + 台灣身分證 mod-10 檢查碼 / 性別一致性 / 民國閏年日期校驗
```

---

## 環境安裝與離線權重準備（Windows / Python 3.11.9）

> [!IMPORTANT]
> 安裝準備階段需要網際網路下載套件與開源預訓練權重至 `./models/`；完成後推論與評測階段可 **100% 斷網離線執行**，零雲端 API 呼叫。

### 1. 建立虛擬環境並安裝純 CPU 相依套件

請依下列順序執行（避免 `easyocr` 預設下載 2.5 GB CUDA 版 PyTorch，並修復 `paddleocr` 連帶安裝 `opencv-python`／`opencv-contrib-python` 造成的 `cv2/` 衝突）：

```powershell
# 1. 建立並啟用 Python 3.11 虛擬環境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. 優先安裝純 CPU 版 PyTorch
pip install --no-cache-dir torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cpu

# 3. 安裝其餘 OCR 與工具套件（含內嵌 libtesseract 5.5 的 tesserocr，免管理員權限安裝外部執行檔）
pip install --no-cache-dir -r requirements.txt

# 4. 移除 paddleocr 連帶安裝的重複 OpenCV 發行版，重裝 headless 版並鎖定 numpy 1.26.4
pip uninstall -y opencv-python opencv-contrib-python
pip install --no-cache-dir --force-reinstall --no-deps opencv-contrib-python-headless==4.10.0.84 numpy==1.26.4
```

*(註：本專案預設使用 `tesserocr` 原生 C++ 綁定執行 Tesseract 5.5，無需管理員權限安裝 `tesseract.exe` 且可於程序內準確量測記憶體；若改用 `pytesseract`，亦可自行安裝 UB-Mannheim Tesseract 5.x 並設定環境變數 `TESSERACT_CMD`。)*

### 2. 下載離線繁體中文權重並驗證

```powershell
# 一次性下載 4 套引擎繁中權重至 ./models/ 並執行獨立子程序載入測試
.\.venv\Scripts\python.exe scripts/setup_models.py

# 之後於離線狀態可隨時執行健康檢查
.\.venv\Scripts\python.exe scripts/setup_models.py --verify-only
```

權重固定儲存於以下子目錄（已加入 `.gitignore`）：
* `./models/rapidocr/`：`ch_PP-OCRv4_det_infer.onnx`、`chinese_cht_PP-OCRv3_rec_infer.onnx`、`chinese_cht_dict.txt`、`ch_ppocr_mobile_v2.0_cls_infer.onnx`
* `./models/paddleocr/{det,rec,cls}/` + `chinese_cht_dict.txt`
* `./models/tessdata/`：`chi_tra.traineddata`、`eng.traineddata`（`tessdata_best`）
* `./models/easyocr/`：`craft_mlt_25k.pth`、`chinese.pth`（`zh_tra_g1`）

---

## 單張身分證離線辨識（CLI 使用方式）

> [!TIP]
> 範例檔名包含中文與混用半形 `(`、全形 `）`（如 `Sample1(正面）.jpg`），於 PowerShell 執行時**務必加上雙引號**。

```powershell
# 正面辨識（預設寫入 outputs/<檔名>_<引擎>.json；加上 --mask 可輸出遮罩版 JSON）
.\.venv\Scripts\python.exe -m src.pipeline `
  --image "Sample1(正面）.jpg" `
  --side front `
  --localize hybrid_rectify_anchor `
  --preprocess raw `
  --ocr rapidocr `
  --mask

# 反面辨識（可切換 --ocr 為 rapidocr / paddleocr / tesseract / easyocr）
.\.venv\Scripts\python.exe -m src.pipeline `
  --image "Sample2(反面）.jpg" `
  --side back `
  --localize hybrid_rectify_anchor `
  --preprocess raw `
  --ocr paddleocr `
  --mask
```

### 常用參數說明
| 參數 | 選項 / 預設值 | 說明 |
| :--- | :--- | :--- |
| `--image` | 必填 | 影像路徑（支援中文與全形符號檔名） |
| `--side` | `front` \| `back`（必填） | 明確指定正面或反面 |
| `--localize` | `contour_roi` \| `feature_homography_roi` \| `dbnet_anchor` \| `hybrid_rectify_anchor`（預設） | 邊界與欄位定位方法 |
| `--preprocess` | `raw`（預設） \| `clahe_lab` \| `denoise_sharpen` \| `adaptive_binarize` \| `field_chromatic` | 定位後前處理策略 |
| `--ocr` | `rapidocr`（預設） \| `paddleocr` \| `tesseract` \| `easyocr` | 本地離線 OCR 引擎 |
| `--template` | 選填 | Method B（`feature_homography_roi`）參考模板路徑（預設 `outputs/cache/templates/{side}.png`） |
| `--output` | 預設 `outputs/<stem>_<ocr>.json` | 輸出 JSON 路徑 |
| `--mask` | 旗標 | 依欄位鍵強制遮罩所有敏感個資欄位 |

---

## 11 欄位結構化 JSON 契約

非當前處理面的欄位 `status` 固定標記為 `not_applicable`；`發證日期`（`issue_date`）保留完整字串（含發證縣市與初／補／換發）。以下以虛構假資料示範正面輸出：

```json
{
  "image_path": "Sample1(正面）.jpg",
  "card_side": "front",
  "pipeline": {
    "localizer": "hybrid_rectify_anchor",
    "preprocess": "raw",
    "ocr_engine": "rapidocr"
  },
  "localized": true,
  "timing_ms": {
    "cold_load": 410.2,
    "localize": 820.5,
    "preprocess": 1.2,
    "ocr": 185.4,
    "postprocess": 0.9,
    "total_warm": 1008.0
  },
  "peak_wset_mb": 218.8,
  "fields": {
    "name": { "label": "姓名", "raw_text": "陳 大 明", "value": "陳大明", "status": "extracted", "confidence": 0.96, "validation_errors": [] },
    "birth_date": { "label": "出生年月日", "raw_text": "民國 80 年 1 月 1 日", "value": "民國80年1月1日", "status": "extracted", "confidence": 0.94, "validation_errors": [] },
    "gender": { "label": "性別", "raw_text": "男", "value": "男", "status": "extracted", "confidence": 0.98, "validation_errors": [] },
    "id_number": { "label": "統一編號", "raw_text": "A123456789", "value": "A123456789", "status": "extracted", "confidence": 0.99, "validation_errors": [] },
    "issue_date": { "label": "發證日期", "raw_text": "民國110年1月1日(北市)換發", "value": "民國110年1月1日(北市)換發", "status": "extracted", "confidence": 0.95, "validation_errors": [] },
    "father": { "label": "父", "raw_text": null, "value": null, "status": "not_applicable", "confidence": null, "validation_errors": [] },
    "mother": { "label": "母", "raw_text": null, "value": null, "status": "not_applicable", "confidence": null, "validation_errors": [] },
    "spouse": { "label": "配偶", "raw_text": null, "value": null, "status": "not_applicable", "confidence": null, "validation_errors": [] },
    "military_service": { "label": "役別", "raw_text": null, "value": null, "status": "not_applicable", "confidence": null, "validation_errors": [] },
    "birthplace": { "label": "出生地", "raw_text": null, "value": null, "status": "not_applicable", "confidence": null, "validation_errors": [] },
    "address": { "label": "住址", "raw_text": null, "value": null, "status": "not_applicable", "confidence": null, "validation_errors": [] }
  },
  "warnings": []
}
```

### 欄位 `status` 狀態說明
* `extracted`：成功擷取且通過領域校驗。
* `blank_on_card`：定位成功且可空白欄位（`spouse`、`military_service`）無有效字元，`value` 為 `""`。
* `ocr_failed`：定位失敗或必填欄位無辨識結果，`value` 為 `null`。
* `invalid`：有擷取文字但未通過領域校驗（如統一編號 mod-10 檢查碼錯誤、性別與第 2 碼不一致、不合法民國日期），詳細原因列於 `validation_errors`。
* `not_applicable`：非當前處理面的欄位，`value` 為 `null`。

---

## 重現三階段基準評測與驗證

### 1. 準備本機真值設定檔（`ground_truth.local.json`，不進 Git）

依下方格式於專案根目錄建立 `ground_truth.local.json`（`corners` 為原圖像素四頂點座標，固定順時針 `TL → TR → BR → BL`；空白欄位填 `""`）：

```json
{
  "front": {
    "image": "Sample1(正面）.jpg",
    "corners": [[122, 206], [1377, 174], [1325, 952], [104, 915]],
    "fields": {
      "name": "陳大明",
      "birth_date": "民國80年1月1日",
      "gender": "男",
      "id_number": "A123456789",
      "issue_date": "民國110年1月1日(北市)換發"
    }
  },
  "back": {
    "image": "Sample2(反面）.jpg",
    "corners": [[60, 138], [1436, 142], [1405, 931], [129, 959]],
    "fields": {
      "father": "陳大海",
      "mother": "林美華",
      "spouse": "",
      "military_service": "常兵備役",
      "birthplace": "臺灣省臺北縣",
      "address": "臺北市大安區古亭里1鄰和平東路100號"
    }
  }
}
```

### 2. 執行單元測試、三階段評測與個資明文檢核

```powershell
# 執行核心單元測試（全採虛構假資料）
.\.venv\Scripts\python.exe -m pytest tests/test_core.py -v

# 執行三階段基準評測（Clean 2 張 + 固定種子 Stress 12 張；產出遮罩量化表至 outputs/masked_tables.md）
.\.venv\Scripts\python.exe -m src.benchmark --gt ground_truth.local.json

# 針對 result.md 執行未遮罩真值明文外洩掃描（確認不含任何真實個資原文或身分證號正則）
.\.venv\Scripts\python.exe -m src.utils --scan-pii result.md --gt ground_truth.local.json
```

---

## 個資保護與版本控制注意事項

* `.gitignore` 已排除所有圖檔（`*.jpg`、`*.jpeg`、`*.png`、`*.webp`、`*.bmp`）、`*.local.*`、`outputs/` 與 `models/`。
* 提交任何文件前，請務必執行 `python -m src.utils --scan-pii result.md --gt ground_truth.local.json` 確認無未遮罩個資殘留。
