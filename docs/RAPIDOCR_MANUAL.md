# RapidOCR 車籍圖檔批次彙整系統 — 使用方式手冊

本手冊說明如何在純本機 Windows（純 CPU）環境下建置、執行並維運本專案的 **RapidOCR** 車籍圖檔批次辨識流程，適用於單次處理 10,000 張以上「公路監理資料有償利用服務網」截圖並輸出 JSON 與 Excel（`.xlsx`）。

---

## 1. 系統需求與執行環境

| 項目 | 需求說明 |
| :--- | :--- |
| **作業系統** | Windows 10 / 11 / Windows Server（64-bit） |
| **Python 版本** | Python `3.11.x`（本機實測版本：`3.11.9`） |
| **硬體資源** | 純 CPU 即可（實測環境：2 實體核心 / 4 執行緒 Xeon、16 GB RAM，無需 GPU） |
| **網路需求** | 僅首次建立虛擬環境下載套件時需要網路；完成安裝後**可完全離線執行** |
| **推估效能（10,000 張）** | 單核心無快取平均約 `1.27 秒/張`，推估 10,000 張約 **3.5 小時**，峰值記憶體約 **117 MB** |

---

## 2. 環境建置與套件安裝

### 2.1 若專案內已有 `.venv`（本機已建置完成）
若專案目錄下 `.venv` 已完成所有套件與可編輯安裝，可直接跳至 **[第 3 節：啟用與執行指令](#3-啟用與執行指令)**。

### 2.2 全新機器從零安裝（只裝 RapidOCR 所需最小套件）
若要移轉至其他本機電腦，在專案根目錄開啟 **PowerShell** 執行以下指令：

```powershell
# 1. 建立並啟用虛擬環境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. 安裝 RapidOCR 最小必要套件
pip install "pillow>=10.0.0" "numpy>=1.26.0,<2.0.0" "xlsxwriter>=3.2.0" "psutil>=5.9.0" "rapidocr-onnxruntime>=1.3.24" "opencc-python-reimplemented>=0.1.7"

# 3. 以可編輯模式安裝本專案套件（讓 python -m ocr_pipeline.runner 可直接執行）
pip install -e . --no-deps
```

> 若需要同時保留完整測試與三引擎相依，可改用 `pip install -r requirements.txt` 後再執行 `pip install -e . --no-deps`。

### 2.3 必備專案資源檢查
執行前請確認專案內存在以下目錄與檔案（已隨專案建置完成）：
- `assets/label_templates/manifest.json` 與對應 `tmpl_*.png`（34 組閉集表格標籤點陣模板，供切列與欄位錨點比對）。
- 若需重新由範例圖萃取模板，可執行：
  ```powershell
  .\.venv\Scripts\python.exe scripts/build_label_templates.py
  ```

---

## 3. 啟用與執行指令

### 3.1 基本執行（不需先手動 Activate，直接呼叫 `.venv` 的 Python）

```powershell
.\.venv\Scripts\python.exe -m ocr_pipeline.runner `
  --engine rapidocr `
  --input "CarData" `
  --output-dir "outputs\prod" `
  --prefix "car_data" `
  --resume
```

### 3.2 完整 CLI 參數說明

| 參數 | 必填 | 預設值 | 說明 |
| :--- | :---: | :--- | :--- |
| `--engine` | 是 | 無 | 指定 OCR 引擎，正式量產固定填入 `rapidocr`。 |
| `--input` | 是 | 無 | 放置車籍圖檔的輸入資料夾路徑（支援中文路徑、相對路徑或絕對路徑，含空白時請加雙引號）。 |
| `--output-dir` | 是 | 無 | 輸出結果資料夾路徑，若不存在會自動建立。 |
| `--prefix` | 否 | 同 `--engine` | 輸出檔名前綴。例如設為 `batch_202601`，將產出 `batch_202601.json`、`batch_202601.xlsx` 等檔案。 |
| `--recursive` | 否 | 關閉（僅平鋪掃描） | 加上此旗標後會**遞迴掃描** `--input` 底下所有子資料夾。 |
| `--resume` | 否 | 關閉 | 啟用斷點續傳：自動讀取 `<prefix>_checkpoint.jsonl`，略過已完成（`ok`／`warning`）圖檔，並自動重試先前失敗（`failed`）項目。**處理 1 萬張時強烈建議加上此參數。** |
| `--workers` | 否 | `1` | 執行緒／工作數設定（單進程已可於約 3.5 小時跑完 1 萬張，預設維持 `1` 最穩定）。 |

---

## 4. 讀取 1 萬筆圖檔：路徑指定與輸入格式規範

### 4.1 如何指定 1 萬筆圖檔路徑

* **情境 A：所有 10,000 張圖檔都在同一個資料夾內**（例如 `D:\VehicleImages\Batch01`）
  ```powershell
  .\.venv\Scripts\python.exe -m ocr_pipeline.runner `
    --engine rapidocr `
    --input "D:\VehicleImages\Batch01" `
    --output-dir "D:\VehicleOutputs\Batch01" `
    --prefix "vehicle_10k" `
    --resume
  ```

* **情境 B：10,000 張圖檔分散在多個子資料夾內**（例如 `D:\VehicleImages\202601\...`、`D:\VehicleImages\202602\...`）
  加上 `--recursive` 參數即可自動遞迴讀取，且輸出中的 `source_file` 會保留相對路徑（如 `202601/xxx.gif`）避免跨資料夾同名衝突：
  ```powershell
  .\.venv\Scripts\python.exe -m ocr_pipeline.runner `
    --engine rapidocr `
    --input "D:\VehicleImages" `
    --output-dir "D:\VehicleOutputs\All" `
    --prefix "vehicle_all" `
    --recursive `
    --resume
  ```

### 4.2 支援的圖檔格式與命名規則
1. **依檔案魔數（Magic Bytes）自動辨識，不限副檔名**：
   - 支援 **PNG、GIF、JPEG、BMP**（包含系統實測中「副檔名為 `.gif` 但實際內容為 PNG」的檔案，無須事先改副檔名）。
   - 資料夾內若混有 `.txt`、`.xlsx`、`Thumbs.db` 等非圖片檔案，系統會自動忽略。
2. **完整支援中文檔名與中文資料夾路徑**：底層統一透過 `Pillow` 讀圖，不受 Windows OpenCV 中文路徑失效限制。
3. **版面相容性**：
   - 支援「公路監理資料有償利用服務網」不同時期的 16 列（含 `欠繳燃料費`）與 17 列（含 `欠繳公路養管費` 與 `欠繳公路養管費期別`）截圖，以及不同寬度／高度與含 `不顯示` 之圖檔。
   - 頂端第 0 列（含查詢身分證字號）會於 OCR 前自動驗證並裁除，不寫入任何輸出檔或日誌。

---

## 5. 輸出結果路徑與檔案內容說明

以 `--output-dir "D:\VehicleOutputs\Batch01" --prefix "vehicle_10k"` 為例，執行完成後會在目標目錄產出 4 個檔案：

| 輸出檔案 | 用途與格式說明 |
| :--- | :--- |
| `D:\VehicleOutputs\Batch01\vehicle_10k.xlsx` | **主要彙整 Excel 檔**（工作表名稱 `CarData`）。每張圖檔對應 1 列，共 **37 欄**，全欄位強制設為文字格式（`@`），確保 `0980101` 不被去零、`1234E5` 不被轉為科學記號。 |
| `D:\VehicleOutputs\Batch01\vehicle_10k.json` | **主要彙整 JSON 檔**（UTF-8 編碼）。為扁平物件陣列，鍵名與順序與 Excel 的 37 欄 1:1 完全一致。 |
| `D:\VehicleOutputs\Batch01\vehicle_10k_checkpoint.jsonl` | **即時斷點續傳紀錄檔**。每辨識完 1 張圖即立刻寫入一行並 `flush`，供中斷重跑 `--resume` 使用。 |
| `D:\VehicleOutputs\Batch01\vehicle_10k_metrics.json` | **執行效能與品質統計檔**。記錄總張數、`ok/warning/failed` 筆數、簡體洩漏數、個資遮罩數、平均與 p95 耗時、推估萬張時長與峰值記憶體。 |

### 5.1 輸出 37 個欄位完整對照

**追蹤與品質狀態欄（前 4 欄）：**
1. `source_file`：相對於 `--input` 的圖檔路徑（可用來反查原始圖片）。
2. `status`：`ok`（全部校驗通過）、`warning`（有欄位格式異常或警告，建議複核）、`failed`（讀圖失敗或版面個資邊界驗證失敗）。
3. `error`：`status="failed"` 時記錄失敗原因，其餘為空字串 `""`。
4. `warnings`：異常說明清單（JSON 為字串陣列；Excel 中以 `"; "` 串接為單一字串）。

**車籍標準資料欄（後 33 欄，原樣字串，未出現或空白者一律為 `""`）：**
`查詢車號`、`目前車號`、`上次車號`、`行照有效日`、`牌照狀態`、`狀態日期`、`車種`、`燃料`、`廠牌`、`型式`、`出廠年月`、`顏色`、`式樣`、`排氣量`、`目前管轄單位`、`發牌日期`、`原發照日期`、`補換照日期`、`下次定檢日`、`延檢申請`、`動保迄日`、`動保次數`、`吊扣迄日`、`禁止異動`、`環保違規`、`違反強制責任險`、`違反公路法第75條`、`未結案交通違規`、`欠繳牌照稅`、`違反牌照稅法`、`欠繳燃料費`、`欠繳公路養管費`、`欠繳公路養管費期別`。

---

## 6. 萬張批次作業維運與異常處理

1. **進度監控**：執行過程中每完成 50 張圖檔，終端機會即時印出一行進度（已完成張數、平均耗時 `ms/img`、峰值記憶體 `MB`）。
2. **防系統休眠**：程式啟動後會自動呼叫 Windows `SetThreadExecutionState` 防止電腦在數小時執行期間進入休眠，結束或按下 `Ctrl+C` 中斷時會自動還原。
3. **中斷續傳**：若執行到第 6,000 張時遇停電、重開機或手動 `Ctrl+C`，**直接重新執行原本加上 `--resume` 的同一行指令**即可；程式會自動略過已完成圖檔（並安全忽略斷電造成的最後一行殘缺紀錄），從斷點接續跑完並重新原子產出完整的 `.json` 與 `.xlsx`。
4. **快速人工複核**：批次完成後開啟 `<prefix>.xlsx`，對第 2 欄 `status` 篩選 **`warning`** 與 **`failed`**，即可只針對極少數異常列比對 `source_file` 原始圖片進行複核。
5. **重新完整重跑（不使用舊進度）**：若更換了程式或想全部重新辨識，請先刪除 `<output-dir>\<prefix>_checkpoint.jsonl`，或在執行時移除 `--resume` 參數。

---

## 7. 常見問題排除

* **`ModuleNotFoundError: No module named 'ocr_pipeline'`**
  請確認是使用 `.venv\Scripts\python.exe` 執行，且曾在專案根目錄執行過 `pip install -e . --no-deps`。
* **`Label template manifest not found`**
  請確認 `assets/label_templates/manifest.json` 存在，或執行 `.\.venv\Scripts\python.exe scripts/build_label_templates.py` 重建模板。
* **Excel 檔案無法覆寫（`PermissionError`）**
  請先關閉正在開啟目標 `.xlsx` 的 Microsoft Excel 視窗後再重新執行（若已加 `--resume`，不會重跑已辨識圖片，幾秒內即可重新匯出）。
