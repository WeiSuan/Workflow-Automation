# Stage 9：Implementation Readiness Test 審查報告

* **審查對象**：[local-financial-rag-learning.md](file:///c:/Users/Weihsuan/Desktop/LangChain/docs/designs/local-financial-rag-learning.md)（`DetailedRange`：第 149–224 行）
* **審查視角**：`egm-implementation-readiness`（實作就緒度與 Zero-Decision Rule）、`egm-codebase-details`（API 與套件技術細節）、`egm-style`（文體與精確度）
* **審查日期**：2026-11-23

---

## 一、整體結論

**目前結論：未通過（需補充關鍵實作規格與消除架構矛盾）。**
所有引用之 PyPI 套件與 LangChain 類別名稱均驗證存在且拼寫正確，但多處核心演算法、Schema、API 細節與邊界處理未釘死，若直接交付實作將迫使工程師自行做設計決策。

---

## 二、Blocker 等級發現（`egm-implementation-readiness`）

### [Blocker-1] 混合檢索融合公式與 BM25 分數正規化未定義
* **影響範圍**：`./src/retriever.py`（第 186–192 行）、`./src/config.py`（第 175–177 行）
* **問題說明**：未定義融合演算法（線性加權 vs. RRF）、向量／BM25 權重比例、無界 BM25 分數正規化至 `[0, 1]` 的公式（含全零邊界處理）、候選集大小與去重鍵（例如 `(policy, article)`）。

### [Blocker-2] `TraceRecord` Schema、確切 Prompt 模板與 Ollama 錯誤處理未定義
* **影響範圍**：`./src/chain.py`（第 193–198 行，對照第 104–108 行）
* **問題說明**：未定義 `TraceRecord` 型別與確切欄位／耗時單位（`ms` vs. `s`）；未提供 System/Human Prompt 確切文字、Chunk 注入格式與標準拒答關鍵句；未定義 Ollama 未啟動或模型未拉取時的失敗行為。

### [Blocker-3] `golden_set.json` Schema 與 `evaluate.py` 評分判定規則存在歧義
* **影響範圍**：`./tests/golden_set.json`（第 203–205 行）、`./src/evaluate.py`（第 207–212 行）
* **問題說明**：未釘死 `expected_articles` 比對粒度、`category` 枚舉值、多條預期條號採 `any()` 或 `all()`、負向題的拒答關鍵詞與「未編造條號」正則規則，以及 `eval_report.json` Schema。

---

## 三、Major 等級發現

### [Major-1] `Chroma` 缺少 Cosine Distance 集合設定（`egm-codebase-details`）
* **影響範圍**：`./src/ingest.py`（第 183 行）、`./src/retriever.py`（第 191 行）
* **問題說明**：`langchain_chroma.Chroma` 預設使用 L2 distance（`hnsw:space="l2"`），若未設定 `collection_metadata={"hnsw:space": "cosine"}`，`similarity_search_with_relevance_scores()` 可能回傳負數分數並觸發警告。

### [Major-2] `MarkdownHeaderTextSplitter` 預設 `strip_headers=True` 導致條號遺失（`egm-codebase-details` / `egm-implementation-readiness`）
* **影響範圍**：`./src/ingest.py`（第 182–183 行）
* **問題說明**：未明確指定 `headers_to_split_on` 對應表與 `strip_headers=False`，預設會將 `### 第Y條` 從 `page_content` 移除，導致 BM25 無法從內文比對條號；且未說明重複執行 `ingest.py` 時是否清空重建以維持冪等性。

### [Major-3] `BM25Retriever` 無法直接回傳分數，且與架構圖 `EnsembleRetriever` 矛盾（`egm-codebase-details`）
* **影響範圍**：`./src/retriever.py`（第 188–191 行，對照第 77 行）
* **問題說明**：`BM25Retriever.invoke()` 僅回傳 `list[Document]` 而不附帶分數，需明確指定透過 `rank_bm25.BM25Okapi.get_scores` 取得原始分數（或改用 RRF 並移除 `bm25_score`）；同時應統一圖文名稱。

### [Major-4] `cli.py` / `evaluate.py` CLI 參數、PDF 字型 Fallback 與套件版本未釘死（`egm-implementation-readiness`）
* **影響範圍**：`./requirements.txt`、`./src/generate_pdfs.py`、`./src/cli.py`、`./src/evaluate.py`
* **問題說明**：`cli.py` 缺少 `--model`、`--top-k`、`--no-save` 與互動退出指令定義；`requirements.txt` 未鎖定版本範圍；`generate_pdfs.py` 未定義字型路徑與缺失處理（建議依 Stage 5/8 建議直接移除 PDF 支線）。

### [Major-5] 能力宣稱未校準與測試題數定義模糊（`egm-style`）
* **影響範圍**：第 190 行、第 205 行
* **問題說明**：第 190 行「**精準**比對」屬於未校準宣稱（無字典 Bigram 無法保證精準），應改為「字元片段比對」；第 205 行「**至少**設計 **8–10** 題」混用下限與區間，應明確寫為「至少設計 8 題」或「設計 8 至 10 題」。

---

## 四、Nit 等級發現

* **[Nit-1] 顯式依賴與 LCEL `PromptValue` 保留方式（`egm-codebase-details`）**：建議於 `requirements.txt` 顯式列出 `langchain-core`，並說明 `RunnableParallel` 如何保留 `PromptValue` 供 `TraceRecord` 讀取。
* **[Nit-2] 實作分期與離線單元測試（`egm-implementation-readiness`）**：建議切分明確 Phase checkpoints 並加入不依賴 Ollama 的單元測試（斷詞、分數融合、Regex 檢核）。
* **[Nit-3] 冗餘修飾詞與量化門檻（`egm-style`）**：移除「完整的」、「嚴格」、「明確的」、「成功」等冗餘修飾詞，並將第 219 行「檢查記憶體峰值與耗時」改為「量測並紀錄」。
