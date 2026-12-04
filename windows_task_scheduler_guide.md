# Windows 工作排程設定教學：自動執行 Python 全流程

本教學以 `run_all_pipeline.py` 為例，說明如何將 Python 自動化流程掛到 Windows 工作排程（Task Scheduler）。

---

## 1. 準備事項
- 確認 Python 已安裝，且已設定好 venv/套件。
- 確認 `run_all_pipeline.py` 可於命令提示字元（cmd）下正確執行。

### venv (Macro_Crawler) 下執行方式
1. 先啟動 venv：
   ```cmd
   cd C:\Users\Weihsuan\Desktop\Project_MacroData
   C:\Users\Weihsuan\Desktop\Macro_Crawler\Scripts\activate
   ```
2. 執行流程：
   ```cmd
   python run_all_pipeline.py
   ```

或直接用 venv 的 python.exe 執行（無需 activate）：
```cmd
C:\Users\Weihsuan\Desktop\Macro_Crawler\Scripts\python.exe run_all_pipeline.py
```

---

## 2. 開啟 Windows 工作排程器
1. 按下 `Win + S`，搜尋「工作排程器」(Task Scheduler) 並開啟。
2. 右側選單點選「建立基本工作」(Create Basic Task)。

---

## 3. 建立新排程
1. 輸入任務名稱（如：MacroData Pipeline）。
2. 選擇觸發條件（建議：每日、每週、或自訂）。
3. 動作選「啟動程式」(Start a program)。
4. 程式或指令碼：
   - 輸入你的 python.exe 完整路徑，例如：
     - `C:\Users\Weihsuan\Desktop\Macro_Crawler\Scripts\python.exe`
5. 新增引數：
   - 輸入 `run_all_pipeline.py`
6. 起始於（選填）：
   - 輸入專案資料夾路徑：
     - `C:\Users\Weihsuan\Desktop\Project_MacroData`

---

## 4. 完成與測試
- 完成精靈後，可於「工作排程器」右鍵選單手動執行測試。
- 若有錯誤，請檢查 Python 路徑、工作目錄、權限與日誌。

---

## 5. 進階建議
- 若需指定 venv，請將「程式或指令碼」設為 venv 下的 python.exe。
- 可於「動作」>「編輯」中調整參數。
- 可於「條件」與「設定」中設定失敗重試、喚醒電腦等。

---

如有任何自動化或排程問題，歡迎再詢問！
