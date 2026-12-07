# 本地輕量級 LangChain 金融授信法規 RAG 學習專案

本專案專為 **16 GB RAM、純 CPU（無獨立 GPU）** 的伺服器環境設計，透過本機 **Ollama（`qwen2.5:3b` / `qwen2.5:1.5b` + `nomic-embed-text`）** 與 **LangChain LCEL** 建立一套透明、可觀測且可自動化驗證的繁體中文金融法規 RAG（檢索增強生成）學習系統。

---

## 1. 專案目錄結構

```text
LangChain/
├── data/policies/
│   ├── corporate_credit_policy.md      # 模擬《企業授信風險管理準則》
│   └── related_party_credit_policy.md  # 模擬《利害關係人授信限額規範》
├── src/
│   ├── ingest.py                       # 離線切塊與 Chroma 向量庫建置
│   ├── query.py                        # 混合檢索 + LCEL 管線 + 4階段 I/O Trace + CLI
│   └── evaluate.py                     # 黃金測試集自動化驗證與效能紀錄
├── tests/
│   ├── golden_set.json                 # 9 題預設問題、預期條號與負向拒答測試集
│   └── test_unit.py                    # 不依賴 Ollama 的離線單元測試
├── requirements.txt
└── README.md
```

---

## 2. 使用工具與 LangChain 核心元件對照

| 專案步驟 | 使用工具 / LangChain 元件 | 在系統中的角色說明 |
| :--- | :--- | :--- |
| 文件切塊 | `MarkdownHeaderTextSplitter` | 依 `#`、`##`、`###` 標題原子切分，設定 `strip_headers=False` 保留條號與「但書」完整性 |
| 向量化 | `OllamaEmbeddings` (`nomic-embed-text` / `bge-m3`) | 將法規條文與問題轉為向量（於本機 Ollama 執行） |
| 向量儲存 | `Chroma` (`hnsw:space="cosine"`) | 本地持久化向量資料庫，回傳 `[0, 1]` 餘弦相關性分數 |
| 關鍵字檢索 | `BM25Okapi` (`rank-bm25`) | 搭配輕量繁中＋條號斷詞器，補強「第X條」與百分比等字面比對 |
| 混合排序 | RRF (`rrf_fuse`) | 結合 Chroma 與 BM25 排名，消除分數尺度差異並去重 |
| 管線串接 | LCEL (`RunnableParallel` / `RunnableLambda`) | 取代黑盒 `RetrievalQA`，在管線中攔截並印出完整 `PromptValue` |
| 本地推論 | `ChatOllama` (`qwen2.5:3b` / `qwen2.5:1.5b`) | 設定 `temperature=0`、`num_ctx=2048`，依四段式合規模板輸出 |

---

## 3. 環境建置與執行流程

### Step 1：建立 Python 虛擬環境並安裝依賴
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Step 2：確認本機 Ollama 服務與模型
```powershell
# 若系統尚未啟動 Ollama 背景服務，可執行：
ollama serve

# 確認已下載模型（本機預設使用 qwen2.5:3b 與 nomic-embed-text）：
ollama list
# 如需更佳中文語意向量檢索，可另行拉取 bge-m3：
# ollama pull bge-m3
```

### Step 3：執行離線單元測試（不需 Ollama）
```powershell
pytest -v
```

### Step 4：建立法規向量索引（可加上 `--compare-split` 觀察固定字數切分對但書的破壞）
```powershell
python -m src.ingest --compare-split
```

### Step 5：執行單題查詢並觀察四階段 I/O Trace
```powershell
python -m src.query --query "單一企業授信限額為何？若信評達 AA 級以上是否有例外？"
# 或進入互動模式（可切換較快的 1.5B 模型）：
python -m src.query --model qwen2.5:1.5b
```

### Step 6：執行黃金測試集自動化驗證
```powershell
python -m src.evaluate --model qwen2.5:3b
```
執行完成後會於終端機顯示正向題檢索命中率（Hit Rate@4）、回答合規率、負向題正確拒答率與平均耗時，並將詳細報告儲存至 `traces/eval_report.json`。
