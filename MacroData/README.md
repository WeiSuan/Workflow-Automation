# Project_MacroData 台灣總體經濟資料自動化管線使用手冊

本專案用於自動爬取台灣各官方統計網站之總體經濟月資料，進行格式清理與日期標準化（民國年月轉西元 `YYYY-MM`），並將最新月份數據自動更新至「總經資料更新」彙整工作簿。

---

## 目錄

- [1. 系統流程與架構](#1-系統流程與架構)
- [2. 專案目錄結構](#2-專案目錄結構)
- [3. 環境需求與設定](#3-環境需求與設定)
- [4. 快速開始與執行方式](#4-快速開始與執行方式)
- [5. 資料來源與模組對照](#5-資料來源與模組對照)
- [6. 最終整併邏輯與指標對照](#6-最終整併邏輯與指標對照)
- [7. 執行日誌與排程自動化](#7-執行日誌與排程自動化)
- [8. 常見問題與注意事項](#8-常見問題與注意事項)

---

## 1. 系統流程與架構

主控腳本 [`run_all_pipeline.py`](run_all_pipeline.py) 會依序執行以下三個階段（皆以當日日期 `YYYYMMDD` 作為資料夾標籤）：

```text
[1] run_all_scrapers.py
    └─ 透過 Playwright 爬取各官方統計資料
    └─ 產出原始檔至 data/YYYYMMDD/original/
    └─ 記錄日誌至 logs/YYYYMMDD/YYYYMMDD_scrapers_runlog.json
          │
          ▼
[2] run_all_preprocessors.py
    └─ 讀取 original/ 原始檔，清洗表頭、轉換日期為 YYYY-MM、計算衍生欄位
    └─ 產出 *(修正).xlsx 至 data/YYYYMMDD/result/
    └─ 記錄日誌至 logs/YYYYMMDD/YYYYMMDD_processors_runlog.json
          │
          ▼
[3] unified_merge.py
    └─ 讀取 ./data 下最新日期資料夾的 result/*.xlsx
    └─ 整併長表並依指標對照表更新最新 4 個月份至歷史範本工作簿
    └─ 產出 data/YYYYMMDD/總經資料更新_YYYYMMDD.xlsx
```

---

## 2. 專案目錄結構

```text
Project_MacroData/
├── run_all_pipeline.py             # 全流程主控程式（爬蟲 → 前處理 → 整併）
├── run_all_scrapers.py             # 批次執行所有爬蟲模組
├── run_all_preprocessors.py        # 批次執行所有前處理模組
├── unified_merge.py                # 彙整所有結果檔並更新「總經資料更新」Excel
├── oerpate_macro_data.bat          # Windows 手動一鍵執行批次檔
├── windows_task_scheduler_guide.md # Windows 工作排程器設定教學
├── .gitignore                      # 排除 data/、logs/、Macro_Crawler/ 等產出與環境目錄
├── config/                         # 指標設定檔
│   └── indicators.json             # 定義 28 項指標分類、單位、數值格式與來源對應
├── scrapers/                       # 各部會／統計網站爬蟲模組（共 14 支）
│   ├── cpx_ratio_scraper.py
│   ├── dgbas_scraper.py
│   ├── ee520_export_orders_scraper.py
│   ├── moea_scraper.py
│   ├── moeaea_electric_capacity_scraper.py
│   ├── mof_scraper.py
│   ├── moi_scraper.py
│   ├── mol_average_hours_scraper.py
│   ├── mol_query.py
│   ├── mol_reduce_hours_scraper.py
│   ├── mol_unemployment_scraper.py
│   ├── motc_scraper.py
│   ├── ndc_index_scraper.py
│   ├── ndc_nmi_industry_scraper.py
│   └── ndc_pmi_industry_scraper.py
├── processors/                     # 各資料來源前處理模組（共 12 支）
│   ├── preprocess_cpx_ratio.py
│   ├── preprocess_dgbas.py
│   ├── preprocess_ee520.py
│   ├── preprocess_moea.py
│   ├── preprocess_moeaea_electric_capacity.py
│   ├── preprocess_mof.py
│   ├── preprocess_moi.py
│   ├── preprocess_mol.py
│   ├── preprocess_motc.py
│   ├── preprocess_ndc_nmi_industry.py
│   ├── preprocess_ndc_pmi_industry.py
│   └── preprocess_ntc_index.py
├── Macro_Crawler/                  # 本地 Python 虛擬環境（不納入版控）
├── data/                           # 每日爬取與產出檔案 data/YYYYMMDD/（不納入版控）
└── logs/                           # 每日 JSON 執行紀錄 logs/YYYYMMDD/（不納入版控）
```

---

## 3. 環境需求與設定

### 3.1 執行環境
- **作業系統**：Windows（現有批次檔與排程設定針對 Windows 環境設計）
- **Python 版本**：Python 3.13（現有 `Macro_Crawler` 虛擬環境版本為 `3.13.11`）

### 3.2 主要相依套件
現有 `Macro_Crawler` 虛擬環境包含以下核心套件：
- `playwright` (`1.57.0`)：瀏覽器自動化與檔案下載（需搭配 Chromium）
- `pandas` (`3.0.0`)、`numpy` (`2.4.1`)：資料清理與表格轉換
- `openpyxl` (`3.1.5`)：讀寫 `.xlsx` 檔案
- `xlrd` (`2.0.2`)、`pyexcel` (`0.7.4`)、`pyexcel-io` (`0.6.7`)：支援國發會 `.xls` 舊版 Excel 格式讀取

### 3.3 新環境建置（若尚未建立 `Macro_Crawler`）
若在全新機器還原專案（因 `Macro_Crawler/`、`data/`、`logs/` 未納入 Git 版控），可參考下列步驟：

1. 建立並啟用虛擬環境：
   ```cmd
   cd C:\Users\Weihsuan\Desktop\Project_MacroData
   python -m venv Macro_Crawler
   .\Macro_Crawler\Scripts\activate
   ```
2. 安裝相依套件與 Playwright Chromium：
   ```cmd
   pip install playwright pandas openpyxl xlrd pyexcel pyexcel-io
   playwright install chromium
   ```
3. **準備首份歷史範本工作簿（重要）**：
   - `unified_merge.py` 會搜尋 `./data/<YYYYMMDD>/總經資料更新_<YYYYMMDD>.xlsx`（日期小於執行當日）作為範本，保留歷史數值並填入最新 4 個月份。
   - 若 `./data` 為空或沒有任何先前產生的 `總經資料更新_YYYYMMDD.xlsx`，執行 `unified_merge.py` 時會拋出 `FileNotFoundError: No previous 總經資料更新 workbook found`。請先於 `data/<先前記錄日期>/` 放置一份基準範本檔案。

---

## 4. 快速開始與執行方式

> 請一律在專案根目錄（`Project_MacroData`）下執行相關腳本，以確保相對路徑 `./data` 與 `./logs` 對應正確。

### 4.1 執行完整流程（建議）

**方式 A：雙擊批次檔（適合手動執行）**
- 雙擊 [`oerpate_macro_data.bat`](oerpate_macro_data.bat)，會自動切換至專案目錄並使用 `Macro_Crawler\Scripts\python.exe` 執行 `run_all_pipeline.py`（結束時會顯示 `pause` 等待按鍵）。

**方式 B：命令列執行**
```cmd
cd C:\Users\Weihsuan\Desktop\Project_MacroData
.\Macro_Crawler\Scripts\python.exe run_all_pipeline.py
```

### 4.2 分階段執行

**僅執行爬蟲階段 (`run_all_scrapers.py`)**
```cmd
.\Macro_Crawler\Scripts\python.exe run_all_scrapers.py
```
支援參數：
- `--output <路徑>` / `-o <路徑>`：指定根輸出目錄（預設 `.`）。
- `--headful`：將 `keep_browser_open=True` 傳遞給爬蟲模組（受各模組實作與 `run_all_scrapers.py` 內的 `HEADFUL_OVERRIDES` 影響，目前 `mof_scraper`、`ndc_index_scraper` 預設覆寫為 `False`，且部分爬蟲內部固定以 `headless=True` 啟動）。
- `--dry-run`：僅測試匯入各爬蟲模組，不執行實際網路連線與下載。

**僅執行前處理階段 (`run_all_preprocessors.py`)**
```cmd
.\Macro_Crawler\Scripts\python.exe run_all_preprocessors.py
```
支援參數：
- `--output <路徑>` / `-o <路徑>`：指定根輸出目錄（預設 `.`）。
- `--dry-run`：CLI 參數已宣告但目前版本未傳遞至 `run_all()`，執行時仍會直接處理當日資料夾，請留意。

**僅執行最終整併 (`unified_merge.py`)**
```cmd
.\Macro_Crawler\Scripts\python.exe unified_merge.py
```
此腳本會自動尋找 `./data` 下最新 `YYYYMMDD` 資料夾內的 `result/`，並寫出當日的 `data/YYYYMMDD/總經資料更新_YYYYMMDD.xlsx`。

### 4.3 單獨執行特定爬蟲或前處理腳本
各模組皆可直接以 Python 執行以便除錯，例如：
```cmd
.\Macro_Crawler\Scripts\python.exe -m scrapers.dgbas_scraper
.\Macro_Crawler\Scripts\python.exe processors\preprocess_dgbas.py
```
- 單獨執行 `scrapers/*.py` 時，多數腳本預設將檔案輸出至當前目錄 `.`（部分如 `moea_scraper.py`、`mof_scraper.py` 會輸出至 `./YYYYMMDD/`）。
- 單獨執行 `processors/*.py` 時，會讀取 `./data/<當日YYYYMMDD>/original/` 並輸出至 `./data/<當日YYYYMMDD>/result/`（`preprocess_motc.py` 與 `preprocess_ntc_index.py` 於 `__main__` 中亦以當日 `date_tag` 呼叫 `main(date_tag)`）。

---

## 5. 資料來源與模組對照

| 資料來源單位 | 爬蟲模組 (`scrapers/`) | 前處理模組 (`processors/`) | `original/` 原始檔名 (`_YYYYMMDD`) | `result/` 產出檔名 (`_YYYYMMDD(修正).xlsx`) |
| :--- | :--- | :--- | :--- | :--- |
| 交通部統計查詢網 | `motc_scraper.py` | `preprocess_motc.py` | `汽車客貨運量概況_*.pickle`<br>`高速公路計程收費通行量_*.pickle`<br>`國際商港貨櫃裝卸量_*.pickle` | `汽車客貨運量概況_*(修正).xlsx`<br>`高速公路計程收費通行量_*(修正).xlsx`<br>`國際商港貨櫃裝卸量_*(修正).xlsx` |
| 經濟部能源署 | `moea_scraper.py` | `preprocess_moea.py` | `各縣市加油站汽柴油銷售分析表_*.xlsx` | `各縣市加油站汽柴油銷售分析表_*(修正).xlsx` |
| 財政部貿易統計 | `mof_scraper.py` | `preprocess_mof.py` | `機械貨品別出口值_*.xlsx` | `機械貨品別出口值_*(修正).xlsx` |
| 國發會景氣指標 | `ndc_index_scraper.py` | `preprocess_ntc_index.py` | `製造業採購經理人指數PMI_*.xls`<br>`非製造業經理人指數NMI_*.xls`<br>`景氣指標及燈號_*.xls` | `製造業採購經理人指數PMI_*(修正).xlsx`<br>`非製造業經理人指數NMI_*(修正).xlsx`<br>`景氣指標及燈號_*(修正).xlsx` |
| 行政院主計總處 | `dgbas_scraper.py` | `preprocess_dgbas.py` | `營造工程物價指數_*.xlsx` | `營造工程物價指數_*(修正).xlsx` |
| 內政部統計月報 | `moi_scraper.py` | `preprocess_moi.py` | `4.5-辦理建物所有權登記_*.xlsx`<br>`8.1-核發建築物建造執照按用途別分_*.xlsx`<br>`8.5-核發建築物使用執照按用途別分_*.xlsx` | `4.5-辦理建物所有權登記_*(修正).xlsx`<br>`8.1-核發建築物建造執照按用途別分_*(修正).xlsx`<br>`8.5-核發建築物使用執照按用途別分_*(修正).xlsx` |
| 經濟部統計處 (EE520) | `ee520_export_orders_scraper.py` | `preprocess_ee520.py` | `外銷訂單_*.pickle` | `外銷訂單_*(修正).xlsx` |
| 勞動部（平均工時） | `mol_average_hours_scraper.py` | `preprocess_mol.py` | `僱員工每人每月平均工時_*.xlsx` | `僱員工每人每月平均工時_*(修正).xlsx` |
| 勞動部（減少工時） | `mol_reduce_hours_scraper.py` | `preprocess_mol.py` | `勞雇雙方協商減少工時概況_*.xlsx` | `勞雇雙方協商減少工時概況_*(修正).xlsx` |
| 勞動部（失業率） | `mol_unemployment_scraper.py` | `preprocess_mol.py` | `失業率_*.xlsx` | `失業率_*(修正).xlsx` |
| 中央銀行 | `cpx_ratio_scraper.py` | `preprocess_cpx_ratio.py` | `中央銀行五大銀行新承做放款金額與利率依期間_*.json` | `中央銀行五大銀行新承做放款金額與利率依期間_*(修正).xlsx` |
| 經濟部能源署（太陽光電） | `moeaea_electric_capacity_scraper.py` | `preprocess_moeaea_electric_capacity.py` | `全國太陽光電發電裝置容量_*.json` | `全國太陽光電發電裝置容量_*(修正).xlsx` |
| 國發會（產業別 PMI） | `ndc_pmi_industry_scraper.py` | `preprocess_ndc_pmi_industry.py` | `製造業採購經理人指數PMI產業別_*.json` | `製造業採購經理人指數PMI產業別_*(修正).xlsx` |
| 國發會（產業別 NMI） | `ndc_nmi_industry_scraper.py` | `preprocess_ndc_nmi_industry.py` | `非製造業採購經理人指數NMI產業別_*.json` | `非製造業採購經理人指數NMI產業別_*(修正).xlsx` |

### 主要前處理規則摘要
- **日期標準化**：統一轉換民國年月為西元 `YYYY-MM`（欄位名固定為 `日期`）。
- **交通部 (`preprocess_motc.py`)**：高速公路計程收費通行量之數值除以 `10,000` 並加上 `(萬輛)` 後綴。
- **經濟部 EE520 (`preprocess_ee520.py`)**：自動加總「電子產品、資訊與通信產品、光學器材」為 `外銷訂單_電子業`，其餘明細為 `外銷訂單_非電子業`，並驗算 `外銷訂單_合計` 是否相符。
- **內政部 (`preprocess_moi.py`)**：於欄位加上 `移轉登記_`、`建造執照_`、`使用執照_` 等前綴以便區分。
- **勞動部 (`preprocess_mol.py`)**：平均工時篩選保留 `統計期` 與 `加班工時` 並加上 `員工工時_` 前綴；失業率輸出 `失業率_總計`；減少工時輸出 `減少工時_實施人數_月底`。

---

## 6. 最終整併邏輯與報表結構

[`unified_merge.py`](unified_merge.py) 改為由 [`config/indicators.json`](config/indicators.json) 驅動（目前啟用共 **28 項指標**、分為 **6 大分類**）：
1. **歷史銜接與回補**：自動讀取前一期 `總經資料更新_YYYYMMDD.xlsx`（相容新版 `標準長表` 與舊版 `Sheet1` 格式）保留歷史資料，並將最新 `result/` 目錄中自 `history_start_month`（預設 `2025-01`）起的所有有效月份一併回補與覆寫。
2. **純數值與格式化**：自動清理千分位逗號字串並轉為純數值，依設定檔套用各指標專屬小數位與千分位格式；新增或修訂的儲存格會以淺黃底色標示。
3. **多分頁輸出結構**（`data/YYYYMMDD/總經資料更新_YYYYMMDD.xlsx`）：
   - **`最新總覽`**：一指標一列，直接顯示最新資料月、最新數值、上月數值、月變動 / MoM(%)、去年同月、年變動 / YoY(%) 與本次更新狀態（`新月份`、`新指標`、`數值修訂`、`無變動`）。
   - **`月度寬表`**：單一表頭、無重複分隔列，月份採 `YYYY-MM` 由舊到新排列，左側凍結固定欄位並開啟篩選。
   - **`標準長表`**：完全正規化的 `日期 / 公司別 / 分類 / 指標項目 / 細項 / 數值 / 單位 / 資料來源 / 來源欄位`，可直接匯入樞紐分析、Power BI 或 Python。
   - **`指標與更新紀錄`**：列出每項指標的來源對應、歷史起迄月、有效月數與本次來源狀態（如 `已讀取`、`沿用歷史(本次缺檔)`），便於稽核與維護。
4. **後續調整方式**：新增、停用、改單位、改小數位數或調整順序，直接編輯 [`config/indicators.json`](config/indicators.json) 即可，不需修改程式碼或手動調整舊 Excel 範本。

---

## 7. 執行日誌與排程自動化

### 7.1 執行紀錄（Logs）
每次執行 `run_all_scrapers.py` 與 `run_all_preprocessors.py` 時，系統會於每支模組完成後即時寫入 JSON 紀錄：
- `logs/YYYYMMDD/YYYYMMDD_scrapers_runlog.json`
- `logs/YYYYMMDD/YYYYMMDD_processors_runlog.json`

紀錄欄位包含 `module`、`friendly`、`status`（`success` / `failed` / `import-failed` 等）、`elapsed_seconds`、產出檔案清單（`files` / `outputs`），若發生異常則附上 `error` 與 `traceback`。

### 7.2 Windows 工作排程設定
- 詳細步驟請參考 [`windows_task_scheduler_guide.md`](windows_task_scheduler_guide.md)。
- **路徑提醒**：`windows_task_scheduler_guide.md` 內的路徑範例為 `C:\Users\Weihsuan\Desktop\Macro_Crawler\Scripts\python.exe`，實際設定排程時請指向本專案內虛擬環境：
  - **程式或指令碼**：`C:\Users\Weihsuan\Desktop\Project_MacroData\Macro_Crawler\Scripts\python.exe`
  - **新增引數**：`run_all_pipeline.py`
  - **起始於**：`C:\Users\Weihsuan\Desktop\Project_MacroData`
- 建議排程直接呼叫 `python.exe run_all_pipeline.py`，避免呼叫含 `pause` 指令的 `oerpate_macro_data.bat` 而使背景任務無法自動結束。

---

## 8. 常見問題與注意事項

1. **`unified_merge.py` 出現 `FileNotFoundError: No previous 總經資料更新 workbook found`**
   - 表示 `./data/` 底下找不到「日期早於今日」的 `總經資料更新_YYYYMMDD.xlsx` 範本。請確認先前日期資料夾內已有對應檔案，或手動放置一份歷史範本工作簿後再重跑 `unified_merge.py`。
2. **勞動部資料未包含最新月份**
   - 失業率、月底實施減少工時人數及工業及服務業加班工時會各自讀取勞動部統計表的 `maxym`，作為查詢截止月，不需手動更新，也不以執行日推算。最新資料月以目標欄位有數值的最晚月份為準；若落後於 `maxym`，會發出警告，沒有有效月資料時則回報失敗。
3. **個別網站下載失敗或逾時**
   - 政府網站偶有維護、回應較慢或頁面結構微調，請先檢查 `logs/YYYYMMDD/YYYYMMDD_scrapers_runlog.json` 中的 `error` / `traceback` 訊息，確認是單一網站連線逾時還是欄位選擇器變更。
4. **中文欄位名稱或檔名在 Windows Console 顯示亂碼**
   - 若直接以命令提示字元檢視或重定向輸出，建議執行 `chcp 65001` 切換為 UTF-8 編碼，或直接以編輯器開啟 `logs/YYYYMMDD/*.json`（檔案皆以 UTF-8 儲存）。
