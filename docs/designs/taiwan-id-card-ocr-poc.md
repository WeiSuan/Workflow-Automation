# 台灣國民身分證地端離線 OCR 基準評測 POC 設計文件

*   **Author:** weihsuan, hsieh
*   **Status:** Approved
*   **Date:** 2026-12-08

--------------------------------------------------------------------------------

## Overview

本專案設計一套可於本機純 CPU 環境（Windows、Intel Xeon Platinum 8370C 2 核心 / 4 執行緒、16 GB RAM、無 GPU、Python 3.11.9）執行的台灣國民身分證（正面與反面）地端離線 OCR 技術調研 POC。系統以單張影像與明確的正反面參數（`--side front|back`）作為輸入，輸出包含全部 11 個固定欄位的結構化 JSON（正面：`姓名`、`出生年月日`、`性別`、`統一編號`、`發證日期`；反面：`父`、`母`、`配偶`、`役別`、`出生地`、`住址`）。

除了單張推論管線外，本 POC 針對「4 種免訓練／預訓練邊界與欄位定位方法」、「5 種影像前處理策略」以及「4 套支援繁體中文的本地 OCR 引擎（`RapidOCR`、`PaddleOCR`、`Tesseract`、`EasyOCR`）」進行分階段控制變數評測，並透過固定種子的合成擾動組緩解僅有兩張實體樣本（`Sample1(正面）.jpg`、`Sample2(反面）.jpg`）的測試侷限，最終交付可重現的執行程式、使用說明 `readme.md` 與具個資遮罩保護的量化比較報告 `result.md`。

## The Problem

在評估地端離線台灣身分證 OCR 方案（為未來一次性大量批次辨識身分證圖檔做技術選型）時，面臨五項核心技術限制與評估挑戰：

1. **硬體與離線限制**：目標環境僅有 2 核心純 CPU 與 16 GB RAM、無 GPU，且因涉及真實個人身分證影像，推論階段不可呼叫任何雲端 OCR 或雲端 LLM API。重型視覺語言模型（VLM）與自訓 YOLO 模型在 2 核心純 CPU、16 GB RAM 與 2 張樣本條件下超出算力與資料預算（詳見 Alternatives A、E）。
2. **台灣身分證版面與印製干擾多**：卡片常置於透明護貝套內（邊框與反光干擾外框偵測），版面具彩色防偽浮雕底紋、微縮字線與全像條紋；`統一編號` 以紅墨印製、`姓名`／`父`／`母` 具寬字距、`住址` 跨多行、`配偶` 可能為空白，且通用簡體中文 OCR 權重常錯誤簡化或誤認繁體字（如 `臺`、`麗`、`縣`、`換`、`發`）。
3. **缺乏公平可比對的選型依據**：不同定位、前處理與 OCR 引擎的適用條件差異大；若直接做 `5×4×4` 全排列笛卡兒積在 2 核心 CPU 上耗時過長，且在同一個 Python 程序中載入多套深度學習框架容易發生原生 DLL 衝突與記憶體膨脹。
4. **樣本數少導致過度擬合風險**：目前僅有正反面各一張清晰實體圖，若未搭配受控的幾何與光度擾動測試，容易讓寫死座標或單一閾值在原圖上呈現虛假高分。
5. **真實個資外洩風險**：兩張測試範例為真實個人資料，若直接將未遮罩的辨識文字寫入報告或提交至版本控制，將違反個資保護原則。

本設計透過「先定位後增強的分階段控制變數評測 + 評測期獨立子程序引擎隔離 + 明確 11 欄位 JSON 契約 + 強制個資遮罩與 `.gitignore` 防護」，針對上述限制提供可量化的技術選型證據與風險緩解機制，同時保留未來擴充至一次性大量批次處理的介面基礎。

## Goals

*   **離線推論**：安裝準備階段允許從網路下載開源預訓練權重至本機 `./models/` 目錄；推論與評測階段須完全離線執行（以 Windows 實機斷網依序對全部 4 套引擎執行 `pipeline.py` 驗收）。
*   **11 欄位結構化 JSON 契約**：單張正／反面輸入皆輸出一致且可驗證的 JSON 結構，明確區分 `extracted`（成功擷取）、`blank_on_card`（可空白欄位無字，如無配偶）、`ocr_failed`（必填欄位辨識失敗）、`invalid`（未通過格式或校驗碼驗證）與 `not_applicable`（非該面欄位）；`發證日期` 保留完整字串（含縣市與初／補／換發字樣）。
*   **4 種免訓練／預訓練定位方法比較**：實作並量化比較 (A) `contour_roi`（護貝感知 OpenCV 輪廓 + 透視校正 + ISO ID-1 固定比例 ROI）、(B) `feature_homography_roi`（AKAZE/ORB 特徵點 Homography 對齊 + 固定比例 ROI）、(C) `dbnet_anchor`（RapidOCR `det+rec` 全圖偵測 + 印刷欄位標籤空間錨點配對）、(D) `hybrid_rectify_anchor`（外框透視校正 + 印刷標籤錨點動態切框）。
*   **5 種影像前處理策略比較**：於定位與裁切後實作並量化比較常見光度前處理策略（`raw`、`clahe_lab`、`denoise_sharpen`、`adaptive_binarize`、以及針對紅墨 `統一編號` 的 `field_chromatic` 分色通道萃取）。
*   **4 套本地繁體中文 OCR 引擎比較**：於評測期獨立子程序（`crop` 與 `full` 分開執行）與統一 CPU 執行緒上限下，量化比較 `RapidOCR (ONNX)`、`PaddleOCR (CPU)`、`Tesseract (chi_tra)`、`EasyOCR (ch_tra)` 的逐欄 Exact Match（EM）、CER、空白欄正確率、領域校驗通過率、冷啟動延遲、熱推論延遲（p50/p95）與峰值記憶體（Windows `peak_wset`）。
*   **可重現的壓力測試與雙重指標**：建立固定種子的合成擾動壓力測試集（旋轉、透視傾斜、反光貼片、模糊、背景替換），並在報告中嚴格分列「實體原圖基準（Clean Baseline）」與「合成壓力測試（Synthetic Stress Suite）」、以及「原始 OCR（Raw）」與「領域校驗／後處理（Post-processed）」分數。
*   **完整文件與個資防護**：產出可照表操作重現的 `readme.md` 與具備量化數據表、優缺點對照與適用場景建議的 `result.md`；`result.md` 一律對真實個資強制遮罩並在寫出前執行全文明文外洩掃描，並以 `.gitignore` 排除原始圖檔、真值檔與所有暫存輸出。

## Non-Goals

*   **不自行標註或訓練深度學習模型**：不進行客製化 YOLO、DBNet 或辨識模型的訓練與微調。
*   **不做自動正反面分類**：本次 POC 由 CLI 參數 `--side front|back` 明確指定影像為正面或反面。
*   **不建置正式生產系統**：不實作後端 API 伺服器、Web UI、資料庫、權限管理、JSON Schema 版本控管或分散式批次排程系統（僅透過引擎生命週期介面保留未來批次擴充性）。
*   **不使用雲端服務或高資源本地模型**：排除所有雲端 OCR/LLM API，亦排除超出 2 核心純 CPU 延遲／記憶體預算的本地 VLM 與重型端到端 Transformer OCR 模型（如 Qwen2-VL、GOT-OCR、TrOCR）。
*   **不支援台灣國民身分證以外證件**：不處理護照、駕照、居留證或外國證件。

## Open Questions

*   目前無未決項目。

## Critical User Journeys (CUJs)

### CUJ 1：一次性離線環境與開源權重準備

*   **Given**：使用者位於 Windows、Python 3.11.9、2 核心 CPU / 16 GB RAM 的開發機上，目前可連線網際網路，且專案目錄包含 `requirements.txt` 與準備腳本。
*   **When**：使用者依 `readme.md` 安裝 Python 相依套件（含 CPU 版 PyTorch 與衝突處理後的 OpenCV）與 Windows `tesseract.exe`，並執行 `python scripts/setup_models.py` 下載權重與檢核環境。
*   **Then**：4 套 OCR 引擎所需的繁體中文開源權重皆下載並儲存至本機 `./models/` 固定子目錄，`setup_models.py --verify-only` 確認 `tesseract.exe`、權重檔案與各引擎載入測試皆就緒，之後即可斷網進行離線推論。

### CUJ 2：單張身分證離線辨識並產出結構化 JSON

*   **Given**：本機已具備離線權重，且工作區內有身分證影像（含中文與全形括號檔名，例如 `Sample1(正面）.jpg` 或 `Sample2(反面）.jpg`）。
*   **When**：使用者透過 CLI 指定影像路徑、正反面（`--side front` 或 `--side back`）以及欲使用的定位／前處理／OCR 組合執行單張推論。
*   **Then**：系統在完全斷網環境下完成定位、前處理與單一引擎辨識（跨框架組合時自動複用 `worker.py` 避免 DLL 衝突），預設將符合 11 欄位契約的 JSON 輸出至 `outputs/`（含原始文字、標準化值、欄位狀態、信心值與台灣身分證檢查碼／民國日期校驗結果），且能正確處理空白 `spouse`（配偶）欄與雙行 `address`（住址）。

### CUJ 3：執行分階段基準評測並完成遮罩選型報告

*   **Given**：使用者已完成離線環境準備，且依 `readme.md` 內嵌範例備妥本機 `ground_truth.local.json`（含兩張原圖的欄位真值與 4 角點像素座標，位於 `.gitignore` 保護範圍內）。
*   **When**：使用者執行 `python -m src.benchmark` 跑完 Stage 1（4 種定位方法比較）、Stage 2（5 種前處理消融）與 Stage 3（4 套 OCR 引擎獨立子程序比較，涵蓋實體原圖與固定種子 12 張合成壓力測試）。
*   **Then**：系統輸出經個資遮罩且通過明文外洩掃描的量化數據表（`outputs/masked_tables.md`），供開發者整合撰寫含優缺點對照與適用場景建議的 `result.md`，並以 `python -m src.utils --scan-pii result.md --gt ground_truth.local.json` 完成未遮罩真值明文檢核。

--------------------------------------------------------------------------------

## Technical Plan (Architecture)

### 1. 整體管線與執行隔離架構

為消除「前處理破壞定位器（例如二值化抹除 HSV 護貝特徵）」與「`field_chromatic` 必須先得知欄位才能分色」的結構矛盾，管線嚴格採用 **先定位校正（固定接收原圖 BGR）→ 再對校正圖或各欄位 ROI 套用 OCR 增強前處理** 的順序。

在程序隔離策略上，**單張推論 CLI（`src/pipeline.py`）於最頂層 `import` 前注入 CPU 執行緒環境變數，預設直接於程序內執行單一引擎**；僅當定位器使用 ONNX（Method C/D）且 OCR 引擎為 `paddleocr`/`easyocr`（避免同程序混載 OpenMP DLL），或環境變數 `OCR_PYTHON_<ENGINE>` 指定專屬 `.venv` 時，以單一條件分支複用現有 `worker.py` 單次呼叫。**三階段基準評測（`src/benchmark.py`）於 Stage 3 輪巡 4 套框架時，則為每套引擎的 `crop` 模式與 `full` 模式各啟動 1 次短命獨立子程序**，避免全圖偵測模型膨脹 ROI 模式的冷啟動與峰值記憶體數據。

```text
+------------------------------------------------------------------------------+
|                         CLI / Benchmark Orchestrator                         |
|  單張: src.pipeline (--image ... --side front|back --localize --preprocess   |
|                      --ocr ... [--output outputs/...])                       |
|  評測: src.benchmark (Stage 1 定位 -> Stage 2 前處理 -> Stage 3 分模式子程序) |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|  Stage 0: UTF-8 Safe Image Loader (src/utils.py: np.fromfile + cv2.imdecode) |
|  - 避免 Windows 中文與全形括號檔名 (如 Sample1(正面）.jpg) 讀取失敗           |
+--------------------------------------+---------------------------------------+
                                       |  (原圖 BGR)
                                       v
+------------------------------------------------------------------------------+
|  Stage 1: Boundary & Field Localization (4 種免訓練 / 預訓練定位法)           |
|  - Method A (contour_roi)           : 護貝感知輪廓 + 透視校正 (1028x648) ROI |
|  - Method B (feature_homography_roi): AKAZE/ORB RANSAC Homography + ROI      |
|  - Method C (dbnet_anchor)          : RapidOCR det+rec + 無狀態錨點配對      |
|  - Method D (hybrid_rectify_anchor) : 外框透視校正 + RapidOCR det+rec 錨點   |
|  -> 輸出校正圖 / 各欄位標準化裁切圖 (ROI) / 偵測框座標 (TextBox)              |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|  Stage 2: OCR Photometric Preprocessing (套用於校正圖或各欄位 ROI)           |
|  - raw | clahe_lab | denoise_sharpen | adaptive_binarize | field_chromatic   |
|  - 註: field_chromatic 僅適用於 ROI 裁切模式；全圖模式限用前 4 種全局策略     |
+--------------------------------------+---------------------------------------+
                                       |  (單張: 預設程序內 / 跨框架或評測: worker)
                                       v
+------------------------------------------------------------------------------+
|  Stage 3: OCR Inference (統一限制 CPU 執行緒: OMP/MKL/OPENBLAS=2, ORT=2/1)   |
|  - 生命週期: load() -> predict_crop() / predict_full(max_side=1600) -> close()|
|  - 單行欄位跳過偵測；雙行 address 維持框內偵測逐行拼接                        |
|  - 4 套本地離線繁中引擎: rapidocr | paddleocr | tesseract | easyocr          |
|  - 全圖模式輸出標準 List[TextBox]，統一交由 map_textboxes_to_fields() 映射    |
|  - 同步量測: cold_load_ms, warm_inference_ms (p50/p95), peak_wset_mb         |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|  Stage 4: Domain Post-Processor, Validator & PII-Safe Output                 |
|  - 純文字欄位清洗 (寬字距合併、雙行住址拼接、括號正規化、可空白欄位判定)     |
|  - 台灣身分證規則校驗 (^[A-Z][12]\d{8}$ + mod-10、性別一致性、西元閏年檢核)  |
|  - 輸出: 11 欄位結構化 JSON + 經強制遮罩與明文外洩掃描的評測數據表            |
+------------------------------------------------------------------------------+
```

### 2. 影像讀寫、標準幾何與核心資料契約（Stage 0）

*   **Windows UTF-8 安全 I/O**：全專案禁止直接呼叫 `cv2.imread()` 與 `cv2.imwrite()`，統一由 `src/utils.py` 透過 `np.fromfile(path, dtype=np.uint8)` + `cv2.imdecode(...)` 讀取，並以 `cv2.imencode(...)` + `.tofile(...)` 寫入。呼叫 `pytesseract` 時一律傳入記憶體中的 `PIL.Image` 物件，並透過設定 `tempfile.tempdir` 與 `os.environ["TEMP"]`/`"TMP"` 綁定至純 ASCII 暫存目錄。
*   **標準校正解析度與全圖上限**：依台灣國民身分證 ISO/IEC 7810 ID-1 實體比例（85.6 × 53.98 mm ≈ `1.586`），透視校正後的標準卡片平面固定為 **`1028 × 648` 像素**，所有固定比例 ROI 以歸一化座標 `[0.0, 1.0]` 定義。全圖模式（`predict_full` / Method C）強制將輸入影像長邊等比例縮放至上限 **`max_side=1600` 像素**（推論後將 `TextBox` 多邊形座標按比例還原回原圖尺度），避免高解析手機原圖在 2 核心 CPU 上造成 EasyOCR CRAFT 記憶體飆升或逾時。
*   **標準化 `TextBox` 跨程序契約**（定義於 `src/utils.py`）：
    ```json
    { "polygon": [[x1, y1], [x2, y2], [x3, y3], [x4, y4]], "text": "範例", "confidence": 0.96 }
    ```
*   **`ground_truth.local.json` 契約**（範例內嵌於 `readme.md`，本機填寫不進 Git）：
    ```json
    {
      "front": {
        "image": "Sample1(正面）.jpg",
        "corners": [[x_tl, y_tl], [x_tr, y_tr], [x_br, y_br], [x_bl, y_bl]],
        "fields": { "name": "...", "birth_date": "...", "gender": "...", "id_number": "...", "issue_date": "..." }
      },
      "back": {
        "image": "Sample2(反面）.jpg",
        "corners": [[x_tl, y_tl], [x_tr, y_tr], [x_br, y_br], [x_bl, y_bl]],
        "fields": { "father": "...", "mother": "...", "spouse": "", "military_service": "...", "birthplace": "...", "address": "..." }
      }
    }
    ```
    *   `corners` 為原圖像素座標，固定依順時針 `TL → TR → BR → BL` 排列；空白欄位真值固定為 `""`。

### 3. 4 種免訓練／預訓練邊界與欄位定位方法（Stage 1）

所有定位器實作統一介面 `BaseLocalizer.localize(image_bgr, side) -> LocalizationResult`（回傳 `localized: bool`、校正後影像、各欄位裁切 ROI 或 `list[TextBox]`、卡片四頂點（若適用）及定位耗時）。另將「印刷標籤空間錨點配對與多框合併」抽離為無狀態純函式 `map_textboxes_to_fields(boxes: list[TextBox], side)`，供 Method C 與 Stage 3 各引擎 `predict_full()` 共用。

| 代號 | ID | 核心機制 | 回退與評測備註 |
| :--- | :--- | :--- | :--- |
| Method A | `contour_roi` | HSV 飽和度／亮度分離卡片與透明護貝套 → Canny + 四邊形（長寬比 `1.45`–`1.72`）透視校正至 `1028×648` → 歸一化固定 ROI | 找不到四邊形時改試 `minAreaRect`；仍失敗則 `localized=False` 退回原圖歸一化裁切。 |
| Method B | `feature_homography_roi` | AKAZE/ORB 特徵點匹配參考模板 + Lowe's ratio test + RANSAC Homography 對齊至 `1028×648` → 歸一化固定 ROI | 參考模板由 `benchmark.py` 依 `ground_truth.local.json` 四頂點校正原圖寫入 `outputs/cache/templates/{front,back}.png`（不進 Git）；單張 CLI 透過 `--template <path>` 或預設路徑載入，**缺檔時 fail-fast 明確報錯**；Clean Baseline 標記 `N/A` 不參與排名，並於 `result.md` 明載合成壓力測試之同源特徵洩漏限制。 |
| Method C | `dbnet_anchor` | 以本機 RapidOCR ONNX **`det+rec`**（套用 ORT `intra=2/inter=1`、`max_side=1600`）偵測全圖文字框並辨識印刷標籤，交由 `map_textboxes_to_fields()` 界定值域並合併多框 | 因 DBNet 僅輸出多邊形不輸出字元，此法須同時執行 `rec` 辨識標籤並計入 Stage 1 耗時（於 `result.md` 註記對 RapidOCR 辨識器之耦合）；不做外框四邊形偵測，故 **角點／比例誤差標記 `N/A`**；透過區間聚合與排除區座標，預期可處理寬字距、雙行住址與空白配偶欄，並過濾條碼、綠色空白證號與防偽條。 |
| Method D | `hybrid_rectify_anchor` | 先以 Method A 校正傾斜與透視至 `1028×648`，再於正向平面呼叫本機 RapidOCR ONNX **`det+rec`** 定位固定印刷標籤錨點，動態微調各欄位裁切框（個別標籤漏檢時以其他已檢出錨點加 ID-1 標準偏移量回退） | 輸出幾何校正且去除標籤區域的單欄裁切圖，供全部 4 套 OCR 引擎在一致輸入下評測；Stage 1 耗時包含正向平面標籤錨點辨識成本。 |

### 4. 5 種影像前處理策略（Stage 2：定位後套用）

| 策略 ID | 機制說明 | 適用範圍與評估目的 |
| :--- | :--- | :--- |
| `raw` | 保持原始 BGR/RGB | 深度學習 OCR 的基準線，驗證保留自然紋理是否優於濾波增強。 |
| `clahe_lab` | 轉 CIELAB，對 `L` 亮度通道套用 CLAHE 再轉回 BGR | 改善護貝反光、陰影與曝光不均，同時保留紅墨色彩資訊。 |
| `denoise_sharpen` | 雙邊濾波（Bilateral Filter）搭配非銳化遮罩（Unsharp Mask） | 抑制背景防偽底紋與高頻雜訊，維持繁體中文筆畫邊緣。 |
| `adaptive_binarize` | 灰階化後套用純 OpenCV 高斯自適應二值化（`cv2.ADAPTIVE_THRESH_GAUSSIAN_C`，不依賴 `scikit-image`） | 傳統 OCR（Tesseract）常用前處理基準，亦用於量化防偽底紋與微縮字線在二值化後的干擾。 |
| `field_chromatic` | **依欄位分色萃取（限 ROI 模式）**：黑墨中文欄位取紅通道（或 `L`-CLAHE）壓制暖黃底紋；紅墨 `id_number` 區域改取 CIELAB `a*` 或綠通道反相增強 | 解決紅墨 `統一編號` 灰階化後對比流失問題，獨立量化欄位分色增益。 |

### 5. 4 套地端繁體中文 OCR 引擎規格與離線控管（Stage 3）

每套引擎實作統一生命週期介面 `BaseOCREngine`（`load()`、`predict_crop(image, field_name)`、`predict_full(image) -> list[TextBox]`、`close()`）。**在 `predict_crop` 模式下，所有單行欄位強制跳過文字偵測以大幅降低 2 核心 CPU 延遲；但針對雙行 `address`（住址）欄位，3 套深度學習引擎（CRNN/SVTR 嚴格單行辨識頭）必須維持框內偵測（`use_det=True` / `det=True` / `readtext()`）逐行辨識後由上至下拼接**，避免兩行文字被壓扁重疊產生亂碼。

| 引擎 ID | 鎖定套件版本與執行時期 | 固定本地權重子目錄（`./models/`） | ROI 單行／雙行規則、離線與 CPU 防護設定 |
| :--- | :--- | :--- | :--- |
| `rapidocr` | `rapidocr-onnxruntime>=1.3.24,<2.0` (ONNX Runtime CPU) | `./models/rapidocr/`：`ch_PP-OCRv4_det_infer.onnx`、`chinese_cht_PP-OCRv3_rec_infer.onnx`、`chinese_cht_dict.txt`、`ch_ppocr_mobile_v2.0_cls_infer.onnx` | 單行 `predict_crop` 設 `use_det=False, use_cls=False`；`address` 設 `use_det=True`；初始化必傳本地絕對路徑含 `rec_keys_path`；`intra_op_num_threads=2, inter_op_num_threads=1`。 |
| `paddleocr` | `paddleocr==2.9.1` + `paddlepaddle==2.6.2`（鎖定 2.x API，`numpy==1.26.4`） | `./models/paddleocr/{det,rec,cls}/` + `chinese_cht_dict.txt` | 單行 `predict_crop` 設 `det=False, cls=False`；`address` 設 `det=True`；固定 `use_gpu=False, enable_mkldnn=False, show_log=False`，並明確傳入本地 `det_model_dir`/`rec_model_dir`/`cls_model_dir`/`rec_char_dict_path`。 |
| `tesseract` | `pytesseract>=0.3.10,<1.0` + Windows UB-Mannheim `tesseract.exe` 5.x | `./models/tessdata/`：`chi_tra.traineddata`、`eng.traineddata`（`tessdata_best`） | 以 `os.environ["TESSDATA_PREFIX"]`（絕對 ASCII 路徑）指定權重目錄，避免 `--tessdata-dir` 在 Windows 反斜線被 `shlex.split` 破壞；綁定 `tempfile.tempdir` 至純 ASCII 目錄；單行 `--psm 7`、`address` 用 `--psm 6`、`id_number` 設英數白名單；`OMP_THREAD_LIMIT=2`。 |
| `easyocr` | `easyocr>=1.7.1,<2.0` + CPU-only `torch>=2.2,<2.6`（`whl/cpu`） | `./models/easyocr/`：**`craft_mlt_25k.pth`** + **`chinese.pth`（`zh_tra_g1`）** | 單行 `predict_crop` 呼叫 `reader.recognize(img)` 跳過 CRAFT；`address` 呼叫 `reader.readtext(img)`；固定 `gpu=False, download_enabled=False, model_storage_directory=<abs_path>`、`torch.set_num_threads(2)`。 |

*   **執行緒、逾時與相依衝突防護**：
    *   CPU 執行緒環境變數（`OMP_NUM_THREADS=2`、`OMP_THREAD_LIMIT=2`、`MKL_NUM_THREADS=2`、`OPENBLAS_NUM_THREADS=2`）於 `pipeline.py` 頂層（`import` 前）設定，評測期則由父程序透過 `subprocess.run(..., env=...)` 注入；Stage 1 主程序使用 ONNX 時亦套用相同 ORT 執行緒上限。
    *   因 Windows 無 `signal.SIGALRM`，評測期硬性逾時由父程序 `subprocess.run(..., timeout=...)` 控管：明定 `cold_budget = 120` 秒，**`crop` 子程序上限 `120 + 15 * num_crop` 秒，`full` 子程序上限 `120 + 60 * num_full` 秒**；逾時終止子程序並記錄 `timeout`。
    *   僅在 Windows 單一 `.venv` 發生套件衝突時，父程序（`benchmark.py` / `pipeline.py`）可透過環境變數 `OCR_PYTHON_<ENGINE>`（如 `OCR_PYTHON_PADDLEOCR`）覆寫子程序 `sys.executable`，不額外引入設定檔抽象。
*   **Worker 子程序 IPC 契約（評測期與跨框架單張使用）**：
    *   CLI：`python -m src.ocr.worker --manifest <json> --output <json>`（引擎 ID 統一由 manifest 單一來源指定）。
    *   `--manifest <json>`：`{ "engine": "<id>", "tasks": [{ "task_id": "...", "mode": "crop"|"full", "image_path": "<abs_path>", "field_name": "<key|null>" }] }`
    *   `--output <json>`：`{ "engine": "<id>", "cold_load_ms": float, "peak_wset_mb": float, "results": [{ "task_id": "...", "warm_inference_ms": float, "text": str|null, "confidence": float|null, "boxes": [TextBox], "error": str|null }] }`
    *   記憶體量測於 Windows 讀取 `psutil.Process().memory_info().peak_wset`，並於 `result.md` 註記 `pytesseract` 另啟外部 `tesseract.exe` 行程會使 Python worker 的 `peak_wset` 低估實際總記憶體。

### 6. 11 欄位結構化 JSON 輸出契約

單張推論輸出遵循以下固定鍵名 JSON（範例皆採虛構假資料；非當前處理面的欄位狀態標記為 `not_applicable`）：

```json
{
  "image_path": "Sample1(正面）.jpg",
  "card_side": "front",
  "pipeline": {
    "localizer": "hybrid_rectify_anchor",
    "preprocess": "clahe_lab",
    "ocr_engine": "rapidocr"
  },
  "localized": true,
  "timing_ms": {
    "cold_load": 1420.5,
    "localize": 64.7,
    "preprocess": 18.2,
    "ocr": 312.3,
    "postprocess": 1.4,
    "total_warm": 396.6
  },
  "peak_wset_mb": 342.6,
  "fields": {
    "name": {
      "label": "姓名",
      "raw_text": "陳 大 明",
      "value": "陳大明",
      "status": "extracted",
      "confidence": 0.96,
      "validation_errors": []
    },
    "birth_date": {
      "label": "出生年月日",
      "raw_text": "民國 80 年 1 月 1 日",
      "value": "民國80年1月1日",
      "status": "extracted",
      "confidence": 0.94,
      "validation_errors": []
    },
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

*   **欄位狀態列舉（`status`）**：
    *   `extracted`：成功擷取且通過領域校驗。
    *   `blank_on_card`：`localized=True` 且 OCR 回傳空字串時，針對**可空白欄位**（`spouse`、`military_service`）標記為此狀態，`value` 為 `""`（維持 `postprocess.py` 為純文字邏輯）。
    *   `ocr_failed`：定位異常或必填欄位 OCR 回傳空字串，`value` 為 `null`。
    *   `invalid`：有擷取文字但未通過領域規則，保留 `value` 並於 `validation_errors` 列出原因。
    *   `not_applicable`：屬於另一面的欄位，`value` 為 `null`。

### 7. 領域後處理、校驗規則與強制個資遮罩（Stage 4）

*   **文字正規化**：移除姓名（`name`、`father`、`mother`、`spouse`）中的寬字距空白；合併雙行 `address` 並統一半形數字；保留 `issue_date` 完整字串（含縣市與初／補／換發）並統一全／半形括號為半形 `()`；禁止在後處理階段加入簡轉繁轉換，以保留引擎真實的繁體中文辨識表現。
*   **領域校驗規則**：
    *   `id_number`：正則鎖定為 **`^[A-Z][12]\d{8}$`** 並驗證內政部官方英數權重 mod-10 檢查碼（避免性別碼 `1`/`2` 被誤認成 `8`/`9` 仍通過）。
    *   跨欄一致性：驗證 `id_number` 第 2 碼（`1` 為男、`2` 為女）與 `gender` 是否相符；民國日期以 `datetime.date(roc_year + 1911, month, day)` 驗證合法性與閏年，並檢核 `issue_date > birth_date`。
*   **11 欄位強制個資遮罩（`src/utils.py`）**：僅套用於輸出至 `outputs/masked_tables.md` 與 `result.md`（本機計算 EM／CER 仍對比未遮罩真值），且**依欄位鍵強制同時遮罩 `raw_text` 與 `value`**，嚴禁於報告輸出原始 `boxes` 文字：
    *   `name`、`father`、`mother`、`spouse`：保留姓氏，其餘字元替換為 `○`（例如 `陳○○`）。
    *   `id_number`：僅保留前 2 碼，後 8 碼替換為 `*`（例如 `A1********`）。
    *   `birth_date`、`issue_date`：固定遮罩月與日為 `○月○日`（保留民國年份與 `issue_date` 之發證縣市／初補換發類型）。
    *   `address`：保留縣市與鄉鎮市區，鄰里路號全部替換為 `○`。
    *   `gender`、`military_service`、`birthplace`：屬低再識別屬性欄位，維持原樣保留。
    *   **寫出前全文明文外洩掃描**：提供 `python -m src.utils --scan-pii <file> --gt ground_truth.local.json`，比對完整敏感真值、姓名／住址拆解子字串（如不含縣市的路段門牌、名字後半段）以及身分證號正則 `[A-Z][12]\d{8}`，檢出任一命中即拋出例外並中止寫入。

### 8. 分階段基準評測與合成壓力測試設計

為在 2 核心 CPU 上將完整重跑控制在約 10–25 分鐘內並維持公平對照，採三階段控制變數評測，並由 `benchmark.py` 僅產出遮罩後的量化數據表（質性優缺點與適用場景由工程師判讀數據後撰寫至 `result.md`）：

*   **測試資料集（14 張影像，嚴格分組計分）**：
    *   **Clean Baseline（2 張）**：`Sample1(正面）.jpg`、`Sample2(反面）.jpg`。
    *   **Synthetic Stress Suite（12 張，固定種子 `seed=42`）**：正反面各生成 6 組受控擾動——旋轉 `+7°`、旋轉 `-12°`、透視傾斜變形、局部高光反光貼片、高斯模糊 + 低對比偏移、淺色／雜亂背景替換（背景替換使用 `ground_truth.local.json` 四頂點座標裁切貼上，避免與 Method A 輪廓偵測產生循環偏差）。
*   **三階段實驗流程**：
    *   **Stage 1（4 種定位方法比較）**：固定輸入 `raw` 原圖 BGR 與 `rapidocr`，於 14 張圖比較 Method A / B / C / D 的定位成功率、角點／比例誤差（Method C 標記 `N/A`；Method B 於 Clean 標記 `N/A` 不參與排名）、耗時與端到端欄位擷取準確率。
    *   **Stage 2（5 種前處理消融）**：固定 Stage 1 選出之最佳 ROI 定位器（預設 `hybrid_rectify_anchor`）+ `rapidocr`，比較 5 種前處理策略（於 `result.md` 註記單一引擎篩選可能具引擎條件偏差），選出 **Top-1** 前處理（若 Top-1 為僅限 ROI 的 `field_chromatic`，同時記錄最佳全局前處理供全圖模式使用）。
    *   **Stage 3（4 套 OCR 引擎評測）**：每套引擎將 **(a) ROI 裁切模式**（以 Stage 2 Top-1 前處理比較全部 4 套引擎，並對 Tesseract 額外加測 `adaptive_binarize` 對照列）與 **(b) 全圖錨點模式**（RapidOCR / PaddleOCR / EasyOCR 使用 Stage 2 最佳全局前處理輸出標準 `TextBox` 經共用 `map_textboxes_to_fields()` 映射）**拆分為兩個獨立子程序**各自量測。分別紀錄 **Raw OCR** 與 **Post-processed** 的逐欄 EM、CER、空白欄正確率、校驗通過率、冷啟動延遲、熱推論延遲（中位數與 p95，註記 `N=2`/`N=12`）與 `peak_wset_mb`。

--------------------------------------------------------------------------------

## Alternatives Considered

### Alternative A：客製化訓練 YOLO 進行身分證外框與 11 欄位偵測

*   **Pros**：若有足夠標註資料與 GPU，單一物件偵測模型可同時輸出卡片外框與各欄位邊界框，推論管線較為單純。
*   **Cons**：需要數百至數千張不同光線、角度、背景與發證年份的台灣身分證標註影像，以及 GPU 訓練算力；僅以 2 張樣本微調會高度過度擬合且缺乏泛化能力。
*   **Reason for Rejection**：因作者決策與硬體限制否決 — 僅有正反面各 1 張實體樣本且本機為無 GPU 的 2 核心 CPU 環境，無法訓練具泛化能力的 YOLO 模型；改採 4 種免訓練／開源預訓練定位方法比較。

### Alternative B：執行完整 `5×4×4` 笛卡兒積全排列評測

*   **Pros**：理論上可窮舉所有「前處理 × 定位 × OCR 引擎」交叉組合的表現。
*   **Cons**：在 2 核心純 CPU 上跑完 `5×4×4` 組合乘上 14 張測試圖（上千次推論）將耗時數小時，且會強行配對結構不相容的組合（例如對未裁切帶防偽底紋的原圖直接執行 Tesseract）。
*   **Reason for Rejection**：因 2 核心 CPU 算力預算與結構不相容否決 — 改採三階段控制變數評測並快取中繼產物，將完整重跑時間控制在約 10–25 分鐘內。

### Alternative C：以 Windows 內建離線 OCR（`Windows.Media.Ocr`）取代開源引擎

*   **Pros**：低 RAM 佔用、無需下載權重，原生支援離線繁體中文（`zh-Hant`）。
*   **Cons**：高度綁定 Windows 作業系統與語言包設定，無法跨平台遷移（例如未來移至 Linux 容器批次處理），且不屬於開源可調校之 OCR 堆疊。
*   **Reason for Rejection**：因作者決策否決 — 作者選定保留 4 套跨平台開源本地引擎（`RapidOCR (ONNX)`、`PaddleOCR (CPU)`、`Tesseract (chi_tra)`、`EasyOCR (ch_tra)`）進行直接基準比較。

### Alternative D：於 `result.md` 直接輸出未遮罩的範例辨識原文

*   **Pros**：肉眼可直接逐字核對範例圖上每一個字元的辨識差異。
*   **Cons**：`Sample1(正面）.jpg` 與 `Sample2(反面）.jpg` 經確認為真實個人資料，未遮罩輸出至報告檔案會造成個資外洩與法遵風險（特別是在提交至遠端 Git 倉庫時）。
*   **Reason for Rejection**：因個資審查後作者決策否決 — 改採在 `result.md` 強制套用依欄位鍵個資遮罩與寫出前明文外洩掃描，並以 `.gitignore` 隔離原始圖檔、本機真值檔與整個 `outputs/` 目錄。

### Alternative E：採用本地視覺語言模型（VLM，如 Qwen2-VL / MiniCPM-V）端到端輸出 JSON

*   **Pros**：無需撰寫規則型欄位定位與後處理，直接以提示詞輸出結構化 JSON。
*   **Cons**：即便使用 4-bit 量化模型，在 2 核心純 CPU / 16 GB RAM 環境下單張推論仍需數十秒至數分鐘，記憶體接近上限，無法滿足未來大量批次處理的吞吐需求。
*   **Reason for Rejection**：因硬體限制否決 — 在現有純 CPU 硬體下延遲與記憶體成本超出預算。

### Alternative F：評測階段於單一 Python 程序內同時載入全部 4 套 OCR 引擎

*   **Pros**：無需撰寫子程序呼叫與中繼 manifest 序列化邏輯。
*   **Cons**：在 Windows 下同時載入 PaddlePaddle、PyTorch 與 ONNX Runtime 容易引發 `libiomp5md.dll` OpenMP 衝突與原生 DLL 崩潰，且各框架釋放記憶體不完全會導致後續引擎量測的峰值記憶體失真甚至 OOM。
*   **Reason for Rejection**：因 Windows 原生 DLL 衝突與記憶體風險否決 — 評測輪巡多引擎與單張跨框架組合時採獨立短命子程序執行（單張同框架維持程序內直接執行）。

### Alternative G：自動正反面分類、拆解 `發證日期`、`socket` Monkey-Patch 離線驗證、或逐筆 JSONL 串流 IPC

*   **Pros**：可省去 `--side` 參數、提供發證子欄位、嘗試以程式攔截 Python socket，或對子程序逐筆做細粒度逾時。
*   **Cons**：自動分類與子欄位拆解增加 POC 複雜度；主程序 `socket` monkey-patch 無法跨 Windows 子程序亦無法攔截 C++；Windows 上實作 `Popen` 逐筆 JSONL 串流 IPC 需背景執行緒輪詢且易引發 pipe 死鎖。
*   **Reason for Rejection**：因作者決策與複雜度控制否決 — 維持 `--side front|back`、完整 `issue_date` 字串、實機斷網測 4 引擎離線驗收，以及 `crop`/`full` 兩次獨立 `subprocess.run` 逾時控管。

--------------------------------------------------------------------------------

## Non-Functional Requirements

*   **Security & Privacy（真實個資防護）**：
    *   `.gitignore` 排除 `outputs/`、`*.jpg`、`*.jpeg`、`*.png`、`*.webp`、`*.bmp`、`*.local.*`、`models/`、`.venv/` 與 `__pycache__/`，防止真實影像與未遮罩辨識結果進入 Git 歷史。
    *   `pipeline.py` `--output` 預設寫入 `outputs/`；`result.md` 量化數據表強制經過 `src/utils.py` 依欄位鍵遮罩，並在寫出前執行明文外洩掃描（完整真值 + 子字串 + `[A-Z][12]\d{8}` 正則）；所有單元測試與文件範例一律使用虛構假資料。
*   **Offline Compliance（離線推論合規）**：
    *   僅 `scripts/setup_models.py` 允許連線網路下載權重至 `./models/`；推論與評測腳本強制傳入本地模型絕對路徑並關閉自動下載，最終以 Windows 實機斷網依序測通全部 4 套引擎驗收。
*   **Performance & Compute Budget（2 核心 CPU / 16 GB RAM 限制）**：
    *   所有推論與評測執行期統一限制 CPU 執行緒數（`OMP_NUM_THREADS=2`、`OMP_THREAD_LIMIT=2`、`MKL_NUM_THREADS=2`、`OPENBLAS_NUM_THREADS=2`、ORT `intra=2/inter=1`、`torch.set_num_threads(2)`），確保在 `import` 前注入。
    *   全圖模式強制 `max_side=1600`；評測期 `crop`/`full` 子程序由父程序分別以 `120 + 15 * num_crop` 秒與 `120 + 60 * num_full` 秒防止子程序無回應逾時；分開紀錄冷啟動延遲、熱推論延遲（p50/p95）與 Windows `peak_wset_mb`。

--------------------------------------------------------------------------------

## Future Improvements

*   **一次性大量批次處理模式**：因引擎已採 `load() -> predict() -> close()` 狀態介面，後續可新增批次目錄掃描與 JSONL／CSV 串流輸出包裝器，以單次載入模型連續處理數百至數千張圖檔。
*   **反面 Code 39 條碼交叉比對**：反面左下角條碼編碼內容為持卡人 `統一編號`，未來成對處理正反面時可加入本機條碼解碼（如 `pyzbar` / OpenCV）與正面 `統一編號` 做雙重驗證。
*   **自動正反面與 0°/90°/180°/270° 方向偵測**：未來大量批次輸入若未預先分類正反面與旋轉方向，可於 Stage 0 前新增輕量關鍵字方向分類器。

--------------------------------------------------------------------------------

## Detailed Implementation Plan

本 POC 共規劃 **16 個檔案**：

### Target Files to Create/Modify

#### 1. `.gitignore` (Create)

*   **Type / Scope**: Git 安全與個資隔離設定
*   **Proposed Changes**: 忽略 `outputs/`、`*.jpg`、`*.jpeg`、`*.png`、`*.webp`、`*.bmp`、`*.local.*`、`models/`、`.venv/` 與 `__pycache__/`，防止真實身分證影像、本機真值、中繼快取與離線權重進入版本控制。

#### 2. `requirements.txt` (Create)

*   **Type / Scope**: Python 3.11.9 純 CPU 相依套件清單
*   **Proposed Changes**: 鎖定相容版本（`numpy==1.26.4`、`opencv-contrib-python-headless`、`Pillow`、`psutil`、`rapidocr-onnxruntime>=1.3.24,<2.0`、`paddlepaddle==2.6.2`、`paddleocr==2.9.1`、`pytesseract>=0.3.10,<1.0`、`easyocr>=1.7.1,<2.0`、`pytest`），並於檔案開頭註明安裝步驟：先以 `--index-url https://download.pytorch.org/whl/cpu` 安裝純 CPU 版 `torch`/`torchvision`；若 `paddleocr` 連帶安裝 `opencv-python` 與 `opencv-contrib-python`，須同時移除兩者後以 `pip install --force-reinstall --no-deps opencv-contrib-python-headless` 修復 `cv2/` 並確認 `numpy==1.26.4`。

#### 3. `scripts/setup_models.py` (Create)

*   **Type / Scope**: 一次性聯網權重下載與離線環境檢核腳本
*   **Proposed Changes**: 下載 4 套引擎鎖定的繁體中文開源權重至固定子目錄（`./models/rapidocr/`、`./models/paddleocr/{det,rec,cls}/`、`./models/tessdata/`、`./models/easyocr/`），並提供 `--verify-only` 離線模式檢查本機 `tesseract.exe`、權重檔案與各引擎子程序載入測試是否正常。

#### 4. `src/utils.py` (Create)

*   **Type / Scope**: Windows UTF-8 安全影像 I/O、資料契約、個資遮罩與明文掃描工具
*   **Proposed Changes**: 提供 `load_image_bgr`（`np.fromfile` + `cv2.imdecode`）、`save_image_bgr`（`cv2.imencode` + `.tofile`）、`bgr_to_pil` 與建立純 ASCII 暫存目錄輔助函式；定義 11 欄位契約、`FieldStatus` 與 `TextBox`（`polygon`/`text`/`confidence`）；實作依欄位鍵強制遮罩 `raw_text`/`value` 與明文外洩掃描 CLI（`python -m src.utils --scan-pii <file> --gt ground_truth.local.json`，涵蓋完整真值、子字串與 `[A-Z][12]\d{8}` 正則）。

#### 5. `src/localization/roi_templates.py` (Create)

*   **Type / Scope**: ISO ID-1 歸一化版面模板與無狀態錨點映射函式
*   **Proposed Changes**: 定義 `1028 × 648` 歸一化 `[0.0, 1.0]` 正反面 11 欄位 ROI 座標、印刷標籤錨點關鍵字與非目標排除區（條碼、綠色空白證號、垂直全像條）；實作無狀態純函式 `map_textboxes_to_fields(boxes: list[TextBox], side)` 供 Method C 與 Stage 3 全圖模式共用。

#### 6. `src/localization/localizers.py` (Create)

*   **Type / Scope**: 4 種免訓練／預訓練邊界與欄位定位器（Stage 1）
*   **Proposed Changes**: 定義 `BaseLocalizer` 與 `LocalizationResult`，一律接收原圖 BGR，實作 `ContourROILocalizer`（Method A）、`FeatureHomographyLocalizer`（Method B，載入 `outputs/cache/templates/{front,back}.png` 或 `--template`，缺檔時 fail-fast 報錯）、`DBNetAnchorLocalizer`（Method C，呼叫 RapidOCR ONNX `det+rec`、`max_side=1600`、ORT `intra=2/inter=1` 並呼叫 `map_textboxes_to_fields`）與 `HybridRectifyAnchorLocalizer`（Method D，外框校正後呼叫 RapidOCR `det+rec` 動態錨點微調），統一紀錄 `localized`、四頂點與耗時。

#### 7. `src/preprocessing.py` (Create)

*   **Type / Scope**: 定位後 OCR 光度前處理模組（Stage 2，5 組對照策略）
*   **Proposed Changes**: 提供 `apply_preprocess(image_bgr, strategy, field_name=None) -> np.ndarray`，實作 `raw`、`clahe_lab`、`denoise_sharpen`、`adaptive_binarize`（純 OpenCV `ADAPTIVE_THRESH_GAUSSIAN_C`）與 `field_chromatic`（限 ROI 模式，黑墨欄位紅通道／`L`-CLAHE，紅墨 `id_number` 取 CIELAB `a*` 或綠通道反相增強）。

#### 8. `src/ocr/engines.py` (Create)

*   **Type / Scope**: `BaseOCREngine` 介面與 4 套地端繁中 OCR 引擎實作
*   **Proposed Changes**: 定義 `BaseOCREngine`（`load()`、`predict_crop(image, field_name)`、`predict_full(image)`、`close()`）與執行緒限制輔助函式；實作 `RapidOCREngine`（必傳 `rec_keys_path`、單行 `use_det=False`、`address` 維持 `use_det=True`）、`PaddleOCREngine`（2.9.1 `use_gpu=False, enable_mkldnn=False`、顯式 `rec_char_dict_path`、單行 `det=False`、`address` 設 `det=True`）、`TesseractOCREngine`（`os.environ["TESSDATA_PREFIX"]`、綁定 `tempfile.tempdir` 至 ASCII 目錄、記憶體 `PIL.Image`、`--psm 7`/`6`、白名單）與 `EasyOCREngine`（`craft_mlt_25k.pth` + `chinese.pth`、單行呼叫 `recognize()`、`address` 呼叫 `readtext()`、`download_enabled=False`）。

#### 9. `src/ocr/worker.py` (Create)

*   **Type / Scope**: 評測期與跨框架單張用獨立短命 OCR 子程序執行器
*   **Proposed Changes**: 提供 CLI `python -m src.ocr.worker --manifest <json> --output <json>`（引擎 ID 由 manifest 指定），接收由父程序預先注入執行緒上限的環境，單次載入 1 套引擎批次處理 manifest 中所有同模式任務（`crop` 或 `full`），量測 `cold_load_ms`、逐筆 `warm_inference_ms` 與 Windows `peak_wset_mb`，輸出 JSON 後立即退出釋放記憶體。

#### 10. `src/postprocess.py` (Create)

*   **Type / Scope**: 純文字欄位清洗與台灣身分證領域校驗模組
*   **Proposed Changes**: 實作寬字距空白合併、雙行 `address` 拼接與半形數字正規化、`issue_date` 完整字串保留與半形括號統一；以純文字規則區分 `blank_on_card`（可空白欄 `spouse`/`military_service`）與 `ocr_failed`（必填欄）；實作 `^[A-Z][12]\d{8}$` + mod-10 檢查碼、性別一致性與 `datetime.date(roc_year + 1911, m, d)` 民國日期閏年校驗。

#### 11. `src/synthetic_stress.py` (Create)

*   **Type / Scope**: 固定種子合成壓力測試生成器
*   **Proposed Changes**: 以固定種子（`seed=42`）搭配 `ground_truth.local.json` 原圖四頂點座標，針對正反面各生成 6 組受控擾動圖（旋轉 `+7°`/`-12°`、透視傾斜、局部反光貼片、模糊+低對比、雜亂背景替換），輸出參數紀錄至 `outputs/cache/stress/manifest.json`。

#### 12. `src/pipeline.py` (Create)

*   **Type / Scope**: 單張身分證離線辨識 CLI 主程式
*   **Proposed Changes**: 於頂層 `import` 前注入 CPU 執行緒環境變數；提供單張推論入口 `python -m src.pipeline --image <path> --side front|back [--localize ...] [--preprocess ...] [--ocr ...] [--template <path>] [--output outputs/<name>.json] [--mask]`，預設程序內執行單一引擎（跨框架組合或設定 `OCR_PYTHON_<ENGINE>` 時自動複用 `worker.py` 單次呼叫），輸出符合 11 欄位契約之 JSON。

#### 13. `src/benchmark.py` (Create)

*   **Type / Scope**: 三階段控制變數評測編排器與量化數據表輸出器
*   **Proposed Changes**: 讀取本機 `ground_truth.local.json`（並由其四頂點產製 Method B 模板至 `outputs/cache/templates/`），依序執行 Stage 1（4 種定位，原圖輸入）、Stage 2（5 種前處理消融，選出 Top-1 與最佳全局策略）與 Stage 3（將 4 套引擎的 `crop` 與 `full` 拆為獨立子程序執行，父程序控管執行緒 `env` 與分段 `timeout`）。分組計算 Clean（2 張）與 Stress（12 張）的 Raw / Post-processed EM、CER、空白欄正確率、校驗通過率、冷啟動延遲、熱推論延遲（p50/p95）與 `peak_wset_mb`，經強制遮罩與全文明文外洩掃描後輸出 `outputs/masked_tables.md`。

#### 14. `tests/test_core.py` (Create)

*   **Type / Scope**: 核心模組單元測試（全採虛構假資料）
*   **Proposed Changes**: 驗證 Windows 中文／全形括號路徑安全讀寫、`^[A-Z][12]\d{8}$` + mod-10 檢查碼正反例、性別一致與民國閏年日期校驗、寬字距合併、`issue_date` 括號正規化與 `spouse` 空白狀態分類、`map_textboxes_to_fields` 空間區間聚合，以及依欄位鍵遮罩與明文外洩斷言（確認輸出不含原始測試字串與身分證正則）。

#### 15. `readme.md` (Create)

*   **Type / Scope**: 專案使用手冊與環境重現指南
*   **Proposed Changes**: 撰寫專案範圍、先定位後增強管線圖、Windows Python 3.11.9 環境安裝步驟（含 CPU 版 PyTorch、`tesseract.exe`、OpenCV 衝突修復、`setup_models.py`）、內嵌 `ground_truth.local.json` 範例（含四頂點座標順序）、11 欄位 JSON 契約、單張 CLI 範例（含中文／全形括號檔名引號說明）與評測重現指令。

#### 16. `result.md` (Create)

*   **Type / Scope**: 基準評測結果、優缺點對照與適用場景報告
*   **Proposed Changes**: 整合 `src/benchmark.py` 產出的遮罩量化數據表，包含測試環境與 N=2 樣本限制聲明、Stage 1–3 比較數據、冷熱延遲與 `peak_wset_mb`（附 Tesseract 外部行程註記）、統一維度的優缺點對照表與各應用情境推薦組合（適用場景），且嚴禁出現原始 `boxes` 或未遮罩個資。

### Verification Plan

*   **環境與個資隔離檢查**：執行 `python scripts/setup_models.py --verify-only` 確認 4 套引擎本地權重、`tesseract.exe` 與載入測試全數通過；執行 `git status` 確認 `.gitignore` 已排除所有圖檔、`ground_truth.local.json` 與 `outputs/`。
*   **單元測試**：執行 `pytest tests/test_core.py`，驗證 Windows 非 ASCII 路徑 I/O、台灣身分證校驗碼與閏年日期規則、`spouse` 空白狀態分類、錨點映射與個資遮罩／明文外洩斷言全數通過。
*   **實機離線驗證**：於 Windows 關閉網路連線，分別對 `Sample1(正面）.jpg`（`--side front`）與 `Sample2(反面）.jpg`（`--side back`）依序以全部 4 套引擎執行 `python -m src.pipeline`，確認零網路錯誤、輸出符合 11 欄位 JSON 契約、雙行 `address` 正確拼接、且反面空白 `spouse`（配偶）標記為 `blank_on_card` 並排除條碼與綠色空白證號。
*   **完整三階段基準評測與未遮罩真值明文檢核**：執行 `python -m src.benchmark` 跑完 Clean Baseline（2 張）與 Synthetic Stress Suite（12 張），整合產出 `result.md`，並執行 `python -m src.utils --scan-pii result.md --gt ground_truth.local.json` 確認 `result.md` 不含任一未遮罩真值字串或身分證號正則且所有量化指標完整填入。

--------------------------------------------------------------------------------

<!-- Provenance: Approved design document finalized after two-pass EGM Goldfish review. -->

*Drafted and approved with EGM*
