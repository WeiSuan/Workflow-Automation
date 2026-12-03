# 本機純 CPU 車籍圖檔批次 OCR 彙整系統

* **Author:** weihsuan.hsieh
* **Status:** Proposed (Revised post-EGM Review)
* **Date:** 2026-11-27

--------------------------------------------------------------------------------

## Overview

本設計定義一套在純本機 Windows 環境（2 實體核心 / 4 執行緒、16 GB RAM、Python 3.11.9、無 GPU、無雲端 API）運行的車籍資料批次 OCR 彙整系統。系統讀取來自「公路監理資料有償利用服務網」的數位表格截圖，擷取 33 個指定的繁體中文與英數混合欄位，以「一圖一列」輸出結構化 JSON 與強制文字格式（`@`）的 Excel（`.xlsx`）檔案。

系統採單一精簡程式碼庫分兩階段推進：
1. **Phase 1（37 張實測檔三引擎評測）**：在單一虛擬環境與單進程無快取條件下，以一致的切列、校驗與匯出管線，依序（單引擎獨佔 CPU）評測 **RapidOCR (ONNX 繁體模型)**、**Windows 原生 WinRT OCR (`zh-TW`)** 與 **Tesseract (`chi_tra+eng`)**，各自產出 37 列對齊 Schema 的 JSON 與 Excel 供檢視，並對照人工驗證的 Ground Truth 與耗時／記憶體指標選定勝出引擎。
2. **Phase 2（10,000 張量產強化，僅套用於勝出引擎）**：補上單一寫入者 `checkpoint.jsonl` 斷點續傳（`--resume`）、Windows 防休眠、視實測速度決定是否啟用的 2-worker 多進程與工作進程回收（`max_tasks_per_child=500`），以及僅在無快取耗時超過 `2.5 秒/張` 時才啟用的主進程點陣雜湊快取，於 **≤ 12 小時**內完成首次 10,000 張批次作業。

## The Problem

目前業務端取得的車籍資料為大量「公路監理資料有償利用服務網」查詢結果截圖，無法直接取得上游結構化文字或 API 回應，且首次即需彙整約 **10,000 張圖檔**。人工逐筆抄錄 33 個欄位（共約 330,000 格資料）耗時過長且錯誤率高；另一方面，受限於資料隱私與本機硬體條件（僅 2 核 CPU、無 GPU、不可上傳雲端），無法使用雲端 OCR API，也無法以本機圖像 LLM（VLM）支撐 10,000 張規模（純 CPU 推論速度遠超出 ≤ 12 小時上限且具字元幻覺風險）。

此外，對實測樣本目錄 [CarData](../../CarData)（37 張圖檔）檢測後確認四項資料與環境限制：
1. **副檔名與實際格式不一致**：36 張實測批次檔副檔名為 `.gif`，實際檔案頭為 PNG（`\x89PNG`）。
2. **版面尺寸與列數變動**：同網站不同時期截圖存在寬度差異（`552 px` 與 `673 px`）、5 種不同高度（`941`–`1228 px`）、右欄 X 座標隨左欄字數位移，以及 16 列與 17 列版本差異（舊版為 `欠繳燃料費`，新版為 `欠繳公路養管費` 與 `欠繳公路養管費期別`）。
3. **中英數與遮罩值混排**：欄位包含 12–14 px `新細明體` 繁體中文、英數代碼（車牌、廠牌、型式、排氣量）、複合字串（`1(次),700(元)`）、空白格與遮罩值（`不顯示`、`不顯示,不顯示`）。
4. **大規模靜默錯字與中斷風險**：10,000 張批次若缺乏斷點續傳、格式校驗與異常標記，中途失敗會損失數小時算力，且靜默辨識錯誤難以從萬列 Excel 中人工找出。

## Goals

* **純本機 CPU 運行**：在 Windows Python 3.11.9（2 核 / 4 執行緒、16 GB RAM）本機執行，不依賴 GPU 或任何外部雲端 API。
* **擷取 33 個標準欄位**：對齊圖檔實際標籤文字，維持原樣字串（含繁體中文、英數混合與 `不顯示`），未出現或空白之欄位統一輸出 `""`：
  `查詢車號`、`目前車號`、`上次車號`、`行照有效日`、`牌照狀態`、`狀態日期`、`車種`、`燃料`、`廠牌`、`型式`、`出廠年月`、`顏色`、`式樣`、`排氣量`、`目前管轄單位`、`發牌日期`、`原發照日期`、`補換照日期`、`下次定檢日`、`延檢申請`、`動保迄日`、`動保次數`、`吊扣迄日`、`禁止異動`、`環保違規`、`違反強制責任險`、`違反公路法第75條`、`未結案交通違規`、`欠繳牌照稅`、`違反牌照稅法`、`欠繳燃料費`、`欠繳公路養管費`、`欠繳公路養管費期別`。
* **雙格式 1:1 對齊輸出**：每張圖檔產出一筆扁平 37 鍵 JSON 物件與一列 37 欄 Excel 資料（4 個追蹤欄 `source_file`、`status`、`error`、`warnings` 加上 33 個標準欄；Excel 全 37 欄強制設為文字格式 `@`，`warnings` 以 `"; "` 串接為字串）。
* **多引擎一致基準評測**：以 [CarData](../../CarData) 現有 37 張圖檔與人工驗證 Ground Truth 為基準，在單引擎獨佔 CPU 條件下序列評測 **RapidOCR (ONNX)**、**Windows 原生 OCR (`zh-TW`)**、**Tesseract (`chi_tra+eng`)**，各自產出獨立 JSON 與 Excel 供使用者檢視，並產出彙整比較報告（欄位完全匹配率、簡體洩漏數、p50/p95 耗時、推估 10,000 張總時長與峰值 RSS）。
* **滿足萬張規模時間與準確度門檻**：量產勝出方案須滿足 **≤ 12 小時（硬上限 4.32 秒/張；優先目標 ≤ 2.5 秒/張）**、Ground Truth 欄位完全匹配率 **≥ 99.0%**、零個資外洩，並具備斷點續傳與單圖容錯。
* **Fail-Closed 個資隔離與強制遮罩**：於 OCR 前驗證 `【查詢車號】` 上方橫線邊界並裁除頂端查詢列；輸出與寫盤前對身分證／居留證字號進行記憶體內強制遮罩。

## Non-Goals

* 不使用本機圖像 LLM（VLM）或任何雲端付費 OCR / LLM 服務。
* 不支援手機翻拍、歪斜掃描、紙本行照或其他非「公路監理資料有償利用服務網」版面。
* 不擷取頂端查詢輸入列、底部「里程數資訊」與「製表時間」。
* 不對複合欄位（如 `1(次),700(元)`、`2494 cc`、`汽油(油電)`）做拆欄或型別轉換。
* 不建置 Web 介面、外部資料庫伺服器或分散式任務佇列；本階段不進行客製 OCR 模型微調訓練。
* Phase 1 不預先建置點陣雜湊快取（待無快取基準數據出爐後，僅於必要時在 Phase 2 啟用）。

## Open Questions

* **Windows 主機 `zh-TW` OCR 語言包狀態**：目標機器是否已安裝 Windows `zh-TW` OCR 語言包（將於 `WinRtOcrEngine.warm_up()` 實測確認；若未安裝則記錄安裝指令或將 WinRT 標記為不可用）。
* **Tesseract 訓練檔版本**：本機安裝 `chi_tra.traineddata` 時採用 `tessdata_fast`（偏速度）或 `tessdata_best`（偏準確度），將於環境建置時依實測準確率與耗時確認。

## Critical User Journeys (CUJs)

### CUJ 1: Phase 1 多引擎無快取評測與人工檢視
* **Given**: [CarData](../../CarData) 已放置 37 張實測圖檔（含 `.gif` 與 `.png`），單一 `.venv` 已安裝共用套件與三組引擎套件，且已備妥抽樣人工驗證的 `tests/fixtures/ground_truth.json`。
* **When**: 使用者執行 `python scripts/run_benchmark.py --input CarData --output-dir outputs`，系統以單引擎獨佔 CPU、單進程無快取模式依序執行 RapidOCR、Windows 原生 OCR 與 Tesseract。
* **Then**: 每個引擎各自產出 37 列完整的 `outputs/<engine>/<engine>.json` 與 `outputs/<engine>/<engine>.xlsx`（37 欄全文字格式 `@`），並彙整產出 `outputs/benchmark_summary.md`（冷啟動耗時、p50/p95 耗時、推估 10,000 張時長、峰值 RSS、Ground Truth 欄位完全匹配率、簡體洩漏數、warnings 數）與 `outputs/engine_diff.xlsx`（跨引擎逐欄差異表）。

### CUJ 2: Phase 2 10,000 張車籍圖檔本機批次彙整與中斷續傳
* **Given**: 使用者已依 CUJ 1 結果選定勝出引擎，並將 10,000 張同來源圖檔放置於輸入資料夾。
* **When**: 使用者執行 `python -m ocr_pipeline.runner --engine <winner> --input <dir> --output-dir <out> --resume`（期間可能因重開機或單張毀損圖檔中斷，使用者重跑相同指令續傳）。
* **Then**: 系統自動跳過 `status` 為 `ok` 或 `warning` 的已完成圖檔、重試先前 `failed` 項目、單張異常寫入 `status="failed"` 與 `error` 而不中止批次，於 ≤ 12 小時內完成全部圖檔，原子性輸出 10,000 列 `.json` 與 `.xlsx`，使用者可直接於 Excel 篩選 `warnings != ""` 或 `status != "ok"` 複核異常紀錄。

## Technical Plan (Architecture)

本系統採用單一精簡程式碼庫與單一 Python 虛擬環境（`.venv`），將「魔數讀圖、Fail-Closed 橫線切列、閉集標籤模板比對、紅藍色彩分離、子行切分、格式校驗與原子匯出」抽離為共用核心管線，僅透過進程內 Python 抽象介面 `OcrEngine` 掛接三組純 CPU 引擎。

### System Data Flow

```text
[CarData / 輸入資料夾 (.gif / .png)]
          │
          ▼
1. Image Loader (Magic-Byte 驗證 + with PIL.Image.open() 避開 Windows 中文路徑失效)
          │
          ▼
2. Fail-Closed Row Segmenter (1D 水平灰線投影，預估 < 2 ms/張)
   ├── 驗證【查詢車號】上方存在橫線邊界後裁除頂端查詢列（未通過則 failed: pii_boundary_unverified）
   └── 偵測到「注意：」或「【里程數資訊】」即停止（相容 16/17 列與變動高度）
          │
          ▼
3. Label Anchor & Chromatic Value Extractor (Pillow + NumPy，無需 OpenCV)
   ├── 黑色層：以閉集 35 標籤正規化點陣模板比對定位每列 1~2 個【欄位名】
   └── 紅藍層 (max(R,G,B) - min(R,G,B) > 40)：緊密裁切對應數值區
         ├── 無彩色像素 (< 8 px 且無 >= 6 px 連通塊) ──► 直接輸出 ""（跳過 OCR 推論）
         └── 有彩色像素 ──► 若高度 > 1.6x 單行高則以 1D 水平投影切為子行
                            ──► 轉白底黑字 + 3x Lanczos 放大 + 16 px 白邊
                                  │
                                  ▼
4. Pluggable CPU OCR Engine (單一 .venv 進程內 Python ABC)
   ├── rapidocr   (ONNX Runtime 外部繁體 cht 模型 + intra/inter_op_num_threads=1, rec-only)
   ├── winrt      (Windows 原生 WinRT OCR zh-TW, BGRA8 SoftwareBitmap, 單圖共用 asyncio loop)
   └── tesseract  (pytesseract chi_tra+eng, --psm 7, image_to_data 取信心度)
          │
          ▼
5. 33-Field Validator & Hard PII Redactor
   ├── 記憶體內強制遮罩 [A-Z][1289A-D]\d{8} → "[REDACTED_PII]"（寫盤與日誌前執行）
   └── 33 欄對應格式規則（允許 "" / 不顯示 / 6-7 碼民國日）+ 嚴格簡體字集檢查 + 墨水反查
          │
          ▼
6. Single-Writer Checkpoint & Atomic Exporter
   ├── Phase 2: 主進程單一寫入者附加 checkpoint.jsonl（鍵：relative_path + file_sha256）
   └── 原子匯出扁平 37 鍵 .json 與 xlsxwriter (constant_memory=True, 全 37 欄 @ 文字格式) .xlsx
```

### Core Components

1. **Image Loader (`image_io.py`)**
   * `discover_images(input_dir, recursive=False) -> list[Path]`：預設平鋪掃描（可選 `recursive=True`），以檔案前 8 bytes 魔數驗證（PNG / GIF / JPEG / BMP），相容 `.gif` 副檔名之 PNG 檔。
   * `load_rgb_image(path) -> np.ndarray`：使用 `with Image.open(path) as img: return np.asarray(img.convert("RGB"))`，避免 Windows 中文路徑失效與 10,000 張長跑下的檔案控制代碼洩漏。

2. **Fail-Closed Row Segmenter & Label/Chromatic Extractor (`segmenter.py`)**
   * **完全不依賴 OpenCV 或 OCR 引擎**：全部操作以 `Pillow + NumPy` 完成。
   * **橫線切列**：計算每列像素符合灰色橫線條件（`120 <= R,G,B <= 220` 且 `max-min <= 15`）的水平覆蓋率（`>= 0.70`）切出列帶。
   * **Fail-Closed 個資邊界**：必須確認首個資料列帶的左側黑色標籤匹配 `【查詢車號】` 且其上方存在橫線分隔，才裁除其上方區域；若無法確認邊界，立即中止該圖 OCR 並標記 `status="failed"`、`error="pii_boundary_unverified"`。
   * **OCR-Free 閉集標籤比對**：表格共有固定 33 個標準標籤與 2 個終止標籤（`注意：`、`【里程數資訊】`）。於黑色低飽和層切出每列 1–2 個 `【...】` 區塊，正規化高度後與預建的 35 標籤二值點陣模板庫（`assets/label_templates/`，由 `CarData` 實測樣本萃取並縮放正規化以同時相容 `552 px` 與 `673 px`）計算相似度（正規化互相關 NCC）；低於信心門檻時不靜默猜測，直接寫入 `segment_warnings`。
   * **紅藍數值分離與 1-字安全空白偵測**：對每個標籤右側至下個標籤左側（或右框線）區域計算色度差 `max(R,G,B) - min(R,G,B) > 40`。若彩色像素 `< 8` 且無高度 `>= 6 px` 之連通區域，標記 `is_blank=True` 直接輸出 `""`（確保 `黑`、`白`、`無`、`0` 等單字不會被誤判為空白）。
   * **多行折行子行切分**：若非空白數值裁切高度 `> 1.6 × 單行基準高`（約 `24 px`），以 1D 水平投影找出空白縫隙切為多個單行小圖，分別送入單行 OCR 後串接，解決折行文字與單行辨識模式（`rec-only` / `--psm 7`）的衝突。
   * **放大與白邊填充**：將每個單行數值前景轉為白底黑字，以 **3x Lanczos 放大**並加上 **16 px 白邊**，兼顧 12 px `新細明體` 筆畫保留與 Windows WinRT OCR 最小影像尺寸需求。

3. **Pluggable CPU OCR Engine Interface (`engines/`)**
   * 採單一 `.venv` 與進程內 Python 抽象介面 `OcrEngine`：`name: str`、`warm_up() -> float`（同時執行主機前置條件檢查並 fail-fast）、`recognize_crops(crops: list[CropItem]) -> list[CropResult]`，其中 `CropResult(text: str, confidence: float | None)`。
   * **執行緒鎖定時機**：於主進程入口**匯入 `numpy` / `onnxruntime` 之前**即於 `os.environ` 設定 `OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1`、`OPENBLAS_NUM_THREADS=1`、`ORT_INTRA_OP_NUM_THREADS=1`，確保 Windows `spawn` 子進程繼承正確設定。
   * **RapidOCR (`rapidocr_adapter.py`)**：於 `warm_up()` 驗證本地繁體模型與字典檔（`models/rapidocr/chinese_cht_PP-OCRv3_rec_infer.onnx` 與 `models/rapidocr/chinese_cht_dict.txt`）存在，建構子明確傳入 `rec_model_path`、`rec_keys_path`、`use_det=False`、`use_cls=False`、`use_rec=True`、`intra_op_num_threads=1`、`inter_op_num_threads=1`，並防禦性解析回傳格式（`None` 或 `[[text, score]]`）。
   * **Windows 原生 OCR (`winrt_adapter.py`)**：於 `warm_up()` 檢查 `OcrEngine.is_language_supported(Language("zh-TW"))`；辨識時將 RGB 轉為 `BGRA8`（`BitmapAlphaMode.IGNORE`）透過 `DataWriter` 寫入 `SoftwareBitmap.create_copy_from_buffer`，整張圖的所有小圖共用單一 `asyncio` 事件迴圈批次 `await`，回傳 `confidence=None`，並移除 CJK 字元間多餘空白（保留英文／數字間空白如 `CX-5 2WD P`、`1998 cc`）。
   * **Tesseract (`tesseract_adapter.py`)**：於 `warm_up()` 依序檢查 `TESSERACT_CMD` 環境變數、`PATH` 與預設路徑 `C:\Program Files\Tesseract-OCR\tesseract.exe` 並驗證 `chi_tra` 與 `eng` 語系存在；以 `--psm 7` 搭配 `pytesseract.image_to_data(..., output_type=Output.DICT)` 取得文字與平均信心度（過濾 `conf != -1` 後除以 `100.0`），不做垂直拼圖以維持 1-to-1 欄位隔離並於基準測試如實反映啟動開銷。

4. **33-Field Validator & Hard PII Redactor (`validator.py`)**
   * **硬性個資遮罩**：檢查所有 33 欄，若命中 `[A-Z][1289A-D]\d{8}`，**立即於記憶體內將命中字串替換為 `"[REDACTED_PII]"`** 並寫入 `warnings`，確保個資絕不寫入 `checkpoint.jsonl`、`.json`、`.xlsx` 或日誌。
   * **33 欄格式規則對應**（所有規則皆額外允許 `""`、`不顯示`、`不顯示,不顯示`）：
     * 6–7 碼民國日期（`^\d{6,7}$`）：`行照有效日`、`狀態日期`、`發牌日期`、`原發照日期`、`補換照日期`、`下次定檢日`、`動保迄日`、`吊扣迄日`。
     * 6 碼西元年月（`^\d{6}$`）：`出廠年月`。
     * 次數（`^\d+\(次\)$`）：`動保次數`、`禁止異動`、`環保違規`、`違反強制責任險`、`違反公路法第75條`。
     * 次數金額（`^\d+\(次\),\d+\(元\)$`）：`未結案交通違規`、`欠繳牌照稅`、`欠繳燃料費`、`欠繳公路養管費`。
     * 排氣量（`^\d+\s*cc$`）：`排氣量`。
     * 是非／無文字（`^(無|有|.+)$`）：`延檢申請`、`違反牌照稅法`。
     * 自由／英數／中文文字（非空字元合法性檢查）：`查詢車號`、`目前車號`、`上次車號`、`牌照狀態`、`車種`、`燃料`、`廠牌`、`型式`、`顏色`、`式樣`、`目前管轄單位`、`欠繳公路養管費期別`。
   * **嚴格簡體字洩漏檢查**：比對固定「僅簡體字集」（如 `缴、领、无、车、区、销、违、规、险、条、结、税、养、费、期、别、厂、颜、样、监、换、检、动、吊、辆、汽、货` 等，明確排除兩岸通用字如 `台`），命中即記錄 `warnings`。
   * **空白墨水反查**：若某欄 `is_blank=False` 但 OCR 回傳空字串，寫入 `warnings`。
   * **狀態轉換規則**：發生未預期例外或個資邊界未通過時 `status="failed"`（填入 `error`）；否則若 `warnings` 非空則 `status="warning"`；其餘為 `status="ok"`。

5. **Single-Writer Checkpoint & Atomic Exporter (`exporter.py` & `runner.py`)**
   * **扁平 37 鍵統一 Schema**：`METADATA_FIELDS = ("source_file", "status", "error", "warnings")` + `CANONICAL_FIELDS`（33 欄），其中 `source_file` 為相對於 `--input` 的 POSIX 路徑。`<prefix>.json` 為扁平 37 鍵物件陣列，與 Excel 欄位 1:1 對齊；Excel 中 `warnings` 序列化為 `"; ".join(warnings)`。
   * **Excel 寫入器**：改採 **`xlsxwriter`（`constant_memory=True`）**，以 O(1) 欄級設定對全 37 欄套用文字格式 `@`，避免 `openpyxl` `write_only=True` 逐格建置 370,000 個 `WriteOnlyCell` 物件的記憶體與實作陷阱。
   * **原子檔案輸出**：`.json` 與 `.xlsx` 均先寫入 `.tmp` 檔，完成後以 `os.replace()` 原子覆蓋。不另行輸出冗餘的 `_review_queue.jsonl`（使用者直接於 Excel 篩選 `status` 或 `warnings`）。
   * **Phase 2 批次續傳與併發（僅套用於勝出引擎）**：
     * 僅由主進程（single-writer）附加寫入 `<output_dir>/<prefix>_checkpoint.jsonl` 並 `flush`。
     * `--resume` 啟動時讀取檢查點（容忍並截斷最後一行因突然斷電產生的不完整 JSON），以 `(source_file, file_sha256)` 採 last-write-wins 去重，略過 `status in {"ok", "warning"}` 項目，自動重試先前 `failed` 項目。
     * Windows 執行期間以 `try...finally` 呼叫 `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` 並在結束／中斷時還原 `SetThreadExecutionState(ES_CONTINUOUS)`。
     * Phase 1 預設 `--workers 1`（單進程）；Phase 2 依實測比較 `workers=1` 與 `workers=2`（搭配 `max_tasks_per_child=500`）。
     * **條件式 Phase 2 點陣快取**：僅當勝出引擎在 Phase 1 無快取實測耗時超過 `2.5 秒/張` 時，才於 Phase 2 在**主進程（coordinator）**中加入記憶體 `dict` 快取（鍵為 `(field_key, crop_sha256)`），由主進程完成切列與快取查詢後僅派發 cache-miss 小圖給無狀態 worker，避免 worker 回收清空快取或 WinRT 缺少信心度造成汙染。

## Alternatives Considered

### Alternative A: 使用本機圖像 LLM（如透過 Ollama 執行 Qwen2.5-VL / MiniCPM-V）
* **Pros**: 可直接以自然語言提示詞輸出指定 JSON 格式，對版面變動適應性高，不需撰寫表格切列程式。
* **Cons**: 在 2 實體核心（4 執行緒）純 CPU 上，單張圖片推論耗時過長，無法於 ≤ 12 小時內完成 10,000 張批次；記憶體佔用高且對車牌、民國日期、金額等精確字元具幻覺改字風險。
* **Reason for Rejection**: Rejected by author: 無法滿足 10,000 張於 ≤ 12 小時內完成的時間上限。

### Alternative B: 固定像素座標 `(x, y, w, h)` 與固定 17 列裁切
* **Pros**: 實作簡短，無須動態偵測格線或標籤位置。
* **Cons**: 實測 [CarData](../../CarData) 37 張圖檔顯示寬度有 552 px 與 673 px 兩種、高度有 5 種變動（941–1228 px）、列數有 16 列與 17 列差異，且同張圖內右欄 X 座標會隨左欄內容長度推移；任何折行或版本差異都會導致靜默切錯欄位。
* **Reason for Rejection**: 經 37 張實測圖驗證不可行，改以水平灰線切列＋閉集標籤模板動態定位。

### Alternative C: 全頁 OCR（不裁切頂端個資列與底部區塊）
* **Pros**: 省去前置切列邏輯，整張圖直接送入 OCR 後再用正規表達式擷取。
* **Cons**: 對大量非目標區域（頂端查詢列、里程數、注意事項與製表時間）執行多餘推論，且頂端第 0 列含身分證字號會直接進入 OCR 記憶體與日誌。
* **Reason for Rejection**: 違反個資隔離原則且增加非必要 CPU 負擔，改為 OCR 前 Fail-Closed 裁除頂端與底部非目標區。

### Alternative D: 只依副檔名 `*.png` 掃描輸入目錄
* **Pros**: 實作簡單，符合單張範例檔名。
* **Cons**: 實測 36 張真實批次檔副檔名為 `.gif`，實際檔案頭為 PNG（`\x89PNG`）；依副檔名篩選會漏掉所有真實批次檔。
* **Reason for Rejection**: 與實際輸入檔案命名不符，改以檔案前 8 bytes 魔數驗證影像格式。

### Alternative E: 批次執行期間直接持續寫入 `.xlsx`
* **Pros**: 省去中介檢查點與最終匯出步驟。
* **Cons**: 10,000 張長時間執行若中途遇 Windows 重啟、OOM 或毀損圖檔，整份 `.xlsx` 會損毀並遺失已投入算力，且無法安全實作 `--resume`。
* **Reason for Rejection**: 長時間批次容錯風險過高，改為單一寫入者 JSONL 檢查點＋原子匯出 `.json` 與 `.xlsx`。

### Alternative F: 為三組引擎建立三個獨立虛擬環境與跨進程 JSONL IPC
* **Pros**: 完全隔離各引擎 Python 套件。
* **Cons**: 候選三組引擎為 `rapidocr-onnxruntime`、`winrt-Windows.*` 與 `pytesseract`，均不含相互衝突的重型深度學習框架；預先拆分 3 個 venv 與跨進程 IPC 會增加維護與序列化開銷。
* **Reason for Rejection**: 優先採單一 `.venv` 與進程內 Python ABC 簡化架構；僅當 `pip install` 實測發生具體 Windows DLL 衝突時才拆分對應引擎之 venv。

### Alternative G: Phase 1 預先建置點陣雜湊快取（含 SQLite WAL 與快取稽核）
* **Pros**: 理論上可減少高頻固定值的重複推論。
* **Cons**: 在尚未取得無快取實測數據前即引入快取狀態、跨進程同步與 WinRT 無信心度門檻問題，增加複雜度與快取汙染風險。
* **Reason for Rejection**: 延後至 Phase 2 條件式啟用——先完成 Phase 1 無快取基準測速，僅在勝出引擎超過 `2.5 秒/張` 時才於主進程加入簡單記憶體 `dict` 快取。

--------------------------------------------------------------------------------

## Non-Functional Requirements

* **Security & Privacy（個資隔離與強制遮罩）**：
  * 切列器採 Fail-Closed 驗證 `【查詢車號】` 上方橫線邊界後裁切移除頂端查詢列；未驗證通過之圖檔直接中止 OCR（`status="failed"`、`error="pii_boundary_unverified"`）。
  * 任一目標欄位若命中 `[A-Z][1289A-D]\d{8}`，立即於記憶體內遮罩為 `"[REDACTED_PII]"` 並寫入 `warnings`，絕不將原始個資寫入磁碟或日誌。
* **Performance & Latency（2 核 CPU 吞吐與記憶體上限）**：
  * 10,000 張批次硬上限為 **≤ 12 小時（平均 ≤ 4.32 秒/張）**；量產優先目標為 **≤ 2.5 秒/張**（留存 40%+ 緩衝吸收系統抖動）。
  * 單引擎序列測速下峰值記憶體（RSS）上限 **≤ 8 GB**（16 GB RAM 之 50% 水位）。
  * 於匯入數值／推論套件前鎖定 `OMP_NUM_THREADS=1`、`MKL_NUM_THREADS=1`、`OPENBLAS_NUM_THREADS=1`、`ORT_INTRA_OP_NUM_THREADS=1`，並於 `RapidOCR` 建構子明確傳入 `intra_op_num_threads=1, inter_op_num_threads=1`。
* **Accuracy Gate（準確度門檻）**：
  * 以人工驗證之 `tests/fixtures/ground_truth.json`（涵蓋 `CarData` 16 列、17 列、`不顯示` 與中英數混排樣本）為基準，量產勝出引擎目標欄位完全匹配率 **≥ 99.0%**、零個資外洩，並於 `benchmark_summary.md` 記錄各引擎簡體洩漏數作為選型依據。
* **Reliability & Recovery（長時間批次容錯與續傳）**：
  * Phase 2 採主進程單一寫入者 `checkpoint.jsonl`（容忍截斷尾行）與 `--resume`（跳過 `ok`/`warning`、重試 `failed`）；單張失敗記錄 `status="failed"` 與 `error` 不中斷批次。
  * Windows 執行期間以 `try...finally` 管理 `SetThreadExecutionState` 防休眠並確保結束還原；多進程模式設 `max_tasks_per_child=500` 回收原生記憶體。
  * `.json` 與 `.xlsx` 皆以 `.tmp` + `os.replace()` 原子輸出，不產生不完整檔案。

--------------------------------------------------------------------------------

## Additional Resources

* 前置構思摘要：[concepts_brief.md](../../concepts_brief.md)
* 實測樣本資料夾（37 張車籍圖檔）：[CarData](../../CarData)
* 完整多視角審查彙整報告：[consolidated_review_report.md](../../consolidated_review_report.md)

## Future Improvements

* **跨引擎備援複驗**：針對量產後極少數 `warnings` 非空的異常小圖，可自動改送第二引擎交叉複驗，進一步降低人工複核量。
* **高頻快取人工校對頁**：若 Phase 2 啟用點陣快取，可額外匯出高頻唯一小圖與對應文字之簡易 HTML 校對頁，供人工快速確認高頻快取對應文字的正確性。

--------------------------------------------------------------------------------

## Detailed Implementation Plan

採單一精簡程式碼庫分兩階段實作：**Phase 1** 完成核心管線、三組引擎轉接器與 37 張 `CarData` 序列基準評測；**Phase 2** 針對評測勝出的單一引擎補上萬張批次續傳、防休眠與（視需要啟用的）2-worker 多進程與主進程快取。

### Target Files to Create/Modify

#### 1. `pyproject.toml` (Create)
* **Type / Scope**: Python 套件建置與 `src/` 佈局設定（Phase 1）
* **Proposed Changes**: 宣告 `ocr-pipeline` 套件指向 `src/ocr_pipeline`，使 `.venv` 執行 `pip install -e .` 後，`python -m ocr_pipeline.runner`、`scripts/run_benchmark.py` 與 `pytest` 皆可直接匯入而無須手動設定 `PYTHONPATH`。

#### 2. `requirements.txt` (Create)
* **Type / Scope**: 單一 `.venv` 整合相依清單（Phase 1）
* **Proposed Changes**: 列出 `pillow`、`numpy<2`（確保與 `onnxruntime` / `rapidocr-onnxruntime` 相容）、`xlsxwriter`、`psutil`、`pytest`、`rapidocr-onnxruntime`、`winrt-Windows.Foundation`、`winrt-Windows.Foundation.Collections`、`winrt-Windows.Media.Ocr`、`winrt-Windows.Graphics.Imaging`、`winrt-Windows.Storage.Streams`、`winrt-Windows.Globalization`、`pytesseract`（不包含 `opencv-python-headless`）。若實測出現 DLL 衝突，再拆分對應引擎之獨立 requirements 檔。

#### 3. `src/ocr_pipeline/__init__.py` & `src/ocr_pipeline/schema.py` (Create)
* **Type / Scope**: 資料合約與 Schema 定義（Phase 1）
* **Proposed Changes**:
  * 定義 33 欄位元組 `CANONICAL_FIELDS`（`欠繳燃料費` 與 `欠繳公路養管費` 獨立並列）與 `METADATA_FIELDS = ("source_file", "status", "error", "warnings")`。
  * 定義資料結構：`CropItem(field_key, sub_images_rgb, is_blank, color_pixel_count)`、`CropResult(text: str, confidence: float | None)`、`ImageRecord(source_file, file_sha256, status, error, warnings, fields, elapsed_ms)` 及扁平 37 鍵序列化函式 `to_flat_dict()`。

#### 4. `src/ocr_pipeline/image_io.py` (Create)
* **Type / Scope**: 魔數掃描與 Unicode 安全讀圖模組（Phase 1）
* **Proposed Changes**:
  * `discover_images(input_dir: Path, recursive: bool = False) -> list[Path]`：預設平鋪掃描，依檔案前 8 bytes 魔數過濾影像（相容 `.gif` 副檔名之 PNG 檔）並依 POSIX 相對路徑排序。
  * `load_rgb_image(path: Path) -> np.ndarray`：以 `with Image.open(path) as img: return np.asarray(img.convert("RGB"))` 讀取。
  * `compute_file_sha256(path: Path) -> str`：計算檔案雜湊。

#### 5. `src/ocr_pipeline/segmenter.py` (Create)
* **Type / Scope**: Fail-Closed 橫線切列、閉集標籤模板比對、色彩分離與子行切分（Phase 1）
* **Proposed Changes**:
  * `slice_table_rows(rgb) -> list[np.ndarray]`：以灰色橫線水平覆蓋率（`>= 0.70`）切出列帶。
  * `extract_field_crops(rgb, templates) -> tuple[list[CropItem], list[str]]`（回傳 `(crops, segment_warnings)`）：
    * 驗證首個資料列帶左側黑色標籤匹配 `【查詢車號】` 且上方存在橫線，否則拋出 `PiiBoundaryError("pii_boundary_unverified")`。
    * 以預建閉集 35 標籤二值模板（`assets/label_templates/`，由 `scripts/build_label_templates.py` 從 `CarData` 樣本一次性萃取）比對黑色層錨點，遇 `注意：` 或 `【里程數資訊】` 停止。
    * 以色度差 `max-min > 40` 擷取紅藍數值區；彩色像素 `< 8` 且無 `>= 6 px` 連通塊者標記 `is_blank=True`；非空白且高度 `> 24 px` 者以 1D 水平投影切為子行；每子行轉白底黑字＋3x Lanczos 放大＋16 px 白邊填充。

#### 6. `src/ocr_pipeline/validator.py` (Create)
* **Type / Scope**: 33 欄格式校驗、強制個資遮罩與嚴格簡體字檢查（Phase 1）
* **Proposed Changes**:
  * `validate_and_redact(fields, crops) -> tuple[dict[str, str], list[str]]`：先執行 `[A-Z][1289A-D]\d{8}` 記憶體內強制遮罩為 `"[REDACTED_PII]"`，再依 33 欄規則對照表（允許 `""`、`不顯示`、`不顯示,不顯示`、`無` 及 6–7 碼民國日）、固定嚴格簡體字集常數與非空白墨水反查產生 `warnings`。

#### 7. `src/ocr_pipeline/exporter.py` (Create)
* **Type / Scope**: 原子 JSON／Excel 匯出與 Phase 2 JSONL 檢查點模組（Phase 1 + Phase 2）
* **Proposed Changes**:
  * `export_outputs(records, output_dir, prefix)`：原子寫入扁平 37 鍵 `<prefix>.json`（UTF-8 `ensure_ascii=False`）與 `xlsxwriter`（`constant_memory=True`、全 37 欄 `@` 文字格式、`warnings` 以 `"; "` 串接）之 `<prefix>.xlsx`（皆先寫 `.tmp` 再 `os.replace`）。
  * Phase 2 函式：`append_checkpoint(jsonl_path, record)` 與 `load_checkpoint_index(jsonl_path) -> dict[tuple[str, str], ImageRecord]`（容忍並忽略不完整尾行，依 `(source_file, file_sha256)` 採 last-write-wins）。

#### 8. `src/ocr_pipeline/engines/__init__.py` & `base.py` (Create)
* **Type / Scope**: 引擎抽象介面、工廠函式與執行緒鎖定（Phase 1）
* **Proposed Changes**:
  * `pin_cpu_threads(threads: int = 1)`（須於匯入 `numpy`/`onnxruntime` 前呼叫）。
  * `OcrEngine` ABC（`name`、`warm_up() -> float`、`recognize_crops(crops) -> list[CropResult]`）與 `create_engine(name: str) -> OcrEngine`。

#### 9. `src/ocr_pipeline/engines/rapidocr_adapter.py`, `winrt_adapter.py`, `tesseract_adapter.py` (Create)
* **Type / Scope**: 三組純 CPU OCR 引擎轉接器（Phase 1）
* **Proposed Changes**:
  * `rapidocr_adapter.py`：驗證並載入 `models/rapidocr/chinese_cht_PP-OCRv3_rec_infer.onnx` 與 `chinese_cht_dict.txt`，傳入 `use_det=False, use_cls=False, use_rec=True, intra_op_num_threads=1, inter_op_num_threads=1`，處理 `None` 或 `[[text, score]]` 回傳。
  * `winrt_adapter.py`：`warm_up()` 檢查 `zh-TW` 語言包；RGB 轉 `BGRA8` `SoftwareBitmap`；單張圖共用單一 `asyncio` loop；回傳 `confidence=None` 並移除 CJK 字元間多餘空白（保留英數空白）。
  * `tesseract_adapter.py`：`warm_up()` 偵測 `TESSERACT_CMD` / `PATH` / 預設安裝路徑與 `chi_tra+eng`；以 `--psm 7` 呼叫 `image_to_data(..., output_type=Output.DICT)` 取得文字與 `0..1` 信心度。

#### 10. `src/ocr_pipeline/runner.py` (Create)
* **Type / Scope**: 主批次執行 CLI（Phase 1 單進程；Phase 2 補續傳／防休眠／可選多進程與主進程快取）
* **Proposed Changes**:
  * CLI：`--engine {rapidocr,winrt,tesseract}`、`--input <dir>`、`--output-dir <dir>`、`--prefix <name>`、`--workers <int>`（預設 `1`）、`--recursive`、`--resume`。
  * 輸出 `<output_dir>/<prefix>.json`、`<output_dir>/<prefix>.xlsx` 與結構化指標檔 `<output_dir>/<prefix>_metrics.json`（冷啟動秒數、p50/p95 ms、推估 10,000 張時長、峰值 RSS MB、簡體洩漏數、warnings 數）。
  * Phase 2 啟用單一寫入者 `<output_dir>/<prefix>_checkpoint.jsonl`、`try...finally` 防休眠管理、`ProcessPoolExecutor(max_tasks_per_child=500)`（若 `workers > 1`），以及僅在實測超過 `2.5 秒/張` 時啟用的主進程記憶體 `dict` 快取。

#### 11. `scripts/build_label_templates.py` & `scripts/run_benchmark.py` (Create)
* **Type / Scope**: 標籤模板建置與三引擎序列評測彙整腳本（Phase 1）
* **Proposed Changes**:
  * `build_label_templates.py`：由 `CarData` 實測檔（涵蓋 `552 px` 17 列與 `673 px` 16 列）一次性萃取並驗證 35 個標準標籤二值模板至 `assets/label_templates/`。
  * `run_benchmark.py`：於單引擎獨佔 CPU 下以獨立子進程依序執行三組引擎（每引擎獨立量測乾淨的冷啟動與峰值 RSS），讀取各引擎 `<engine>_metrics.json` 與 `tests/fixtures/ground_truth.json`，輸出 `outputs/benchmark_summary.md` 與 `outputs/engine_diff.xlsx`（欄位：`source_file`、`field_key`、`ground_truth`、`rapidocr`、`winrt`、`tesseract`）。

#### 12. `tests/fixtures/ground_truth.json`, `tests/test_segmenter.py`, `tests/test_validator_and_exporter.py` (Create)
* **Type / Scope**: 人工驗證基準與單元測試（Phase 1 + Phase 2）
* **Proposed Changes**:
  * `ground_truth.json`：人工核對 `CarData` 代表樣本（涵蓋 17 列中文路徑、16 列 `.gif`、含 `不顯示` 與最高高度樣本；本檔含業務資料，僅保留於本機不納入 Git 追蹤）。
  * `test_segmenter.py`：驗證 `.gif` 魔數載入、中文路徑載入、Fail-Closed 個資邊界裁除、33 鍵對應、1-字非空白保留與多行子行切分。
  * `test_validator_and_exporter.py`：驗證 37 欄扁平順序、`欠繳燃料費`／`欠繳公路養管費` 獨立性、`[REDACTED_PII]` 硬遮罩、嚴格簡體檢測、`xlsxwriter` 全欄 `@` 文字格式（`0980101`、`1234E5` 不失真）與 `--resume` 截斷尾行恢復＋筆數與欄位內容一致。

---

### Verification Plan

* **環境與前置檢查**：於 `.venv` 執行 `pip install -e .` 與各引擎 `warm_up()`，確認 RapidOCR 繁體模型、WinRT `zh-TW` 語言包（或記錄缺失狀態）、Tesseract `chi_tra+eng` 皆可正常載入。
* **單元測試**：執行 `pytest tests/test_segmenter.py tests/test_validator_and_exporter.py`，要求 100% 通過。
* **Phase 1 三引擎序列基準測速**：執行 `python scripts/run_benchmark.py --input CarData --output-dir outputs`，驗證：
  1. **硬性通過條件**：三組可用引擎皆產出 37 列完整 `<engine>.json` 與 `<engine>.xlsx`（37 欄全文字 `@`），且 **0 筆身分證／居留證個資外洩**。
  2. **選型比較指標**：於 `outputs/benchmark_summary.md` 記錄各引擎 Ground Truth 欄位完全匹配率（目標 ≥ 99.0%）、簡體洩漏數（選型優先為 0）、單張 p50/p95 耗時、推估 10,000 張耗時（硬上限 ≤ 12 小時／≤ 4.32 秒/張，優先目標 ≤ 2.5 秒/張）與峰值 RSS（≤ 8 GB）。
* **Phase 2 斷點續傳驗證**：於勝出引擎處理 37 張途中中斷後執行 `--resume`，驗證已完成圖檔被跳過且最終 `.json`／`.xlsx` 的**筆數與每一欄位內容**與單次完整執行一致。

--------------------------------------------------------------------------------

*Drafted with EGM*
