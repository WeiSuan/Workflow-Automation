# Stage 6：Comprehension Test 審查報告

* **審查對象**：[local-financial-rag-learning.md](file:///c:/Users/Weihsuan/Desktop/LangChain/docs/designs/local-financial-rag-learning.md)
* **審查視角**：`egm-comprehension`（零假設背景知識之可理解性與自足性測試）
* **審查日期**：2026-11-23

---

### What this proposes (本文件提案內容)

本文件提出建置一套專為金融風險管理從業者設計的本地端 LangChain RAG 學習與驗證專案，運行於 16 GB RAM、無獨立 GPU 的純 CPU Windows Server，並完全透過本機 Ollama（`qwen2.5:1.5b` / `qwen2.5:3b` 與 `bge-m3`）執行推論與向量化。專案將自行撰寫兩份繁體中文模擬金融授信法規（Markdown 為主來源，並轉存 PDF 作為切塊差異對照），透過 `MarkdownHeaderTextSplitter` 依條文標題進行原子切分以保留完整「主文與但書」，再結合 Chroma 向量檢索與輕量中文斷詞的 BM25 關鍵字檢索。線上問答採用透明的 LCEL 管線（`RunnableParallel` / `RunnableLambda`）取代黑盒式的 `RetrievalQA`，在終端機印出並儲存四階段完整 I/O Trace（Query → 檢索 Chunks 與分數 → 完整 Prompt → 模型輸出與耗時）。最後透過 `tests/golden_set.json` 與 `src/evaluate.py` 執行自動化雙層驗證，分別量測條號檢索命中率（Hit Rate@K）以及回覆引用／拒答合規性。

### How the existing system works, per this document (依本文件所述之現有系統運作方式)

依據本文件內容，目前**尚無任何已實作的現有系統或程式碼庫**（`Target Files to Create` 中列出的 12 個檔案皆標示為 `Create`）。文件僅在「The Problem」與「Alternatives Considered」中描述了業界常見的外部替代做法（例如使用舊版 `RetrievalQA` 黑盒封裝、僅以 `PyPDFLoader` 解析 PDF、純向量檢索或部署 7B–8B 模型），並說明為何本專案選擇不採用這些做法。

---

### 審查發現 (Findings)

1. **Severity**: Major
   **Affected Scope**: 系統架構圖 `EnsembleRetriever` vs. `src/retriever.py` (`HybridPolicyRetriever.retrieve_with_scores`)（Lines 77, 100, 189–191）
   **Discrepancy Description & Rationale**:
   架構圖（Line 77）標示線上檢索層使用 LangChain 的 `EnsembleRetriever`，但詳細設計（Lines 189–191）卻要求實作自訂的 `HybridPolicyRetriever.retrieve_with_scores`，直接分別呼叫 `Chroma.similarity_search_with_relevance_scores` 與 `BM25` 並進行「加權融合排序」，同時回傳包含 `vector_score`、`bm25_score`、`combined_score` 的 `RetrievedChunk`。`EnsembleRetriever` 本身採用 Reciprocal Rank Fusion (RRF) 且不會直接暴露個別檢索器的原始分數與融合分數；此外，文件未定義 `bm25_score` 的正規化方式、`combined_score` 的加權公式與權重參數（`AppConfig` 中亦未列出權重設定）。新進成員在實作時將無法判斷應採用 `EnsembleRetriever` 還是自訂融合邏輯。

2. **Severity**: Major
   **Affected Scope**: 條文 Metadata 比對與負向測試驗證規則（`src/ingest.py`、`tests/golden_set.json`、`src/evaluate.py`，Lines 182, 205, 210–212）
   **Discrepancy Description & Rationale**:
   `src/ingest.py`（Line 182）依 `### 第Y條 條文標題` 切分並寫入 `metadata["article"]`，而 `src/evaluate.py`（Lines 210–211）檢查 `expected_articles` 是否命中 `RetrievedChunk.article` 及模型回覆是否包含預期條號。然而文件未明確定義以下介面細節：
   * **條號比對粒度與跨法規歧義**：兩份模擬法規（《企業授信風險管理準則》與《利害關係人授信限額規範》）皆可能存在相同條號（例如各自的「第 3 條」），`expected_articles` 是否需綁定 `policy` 名稱？比對時是完整比對 `###` 標題字串（含條文標題）還是僅比對「第Y條」？
   * **負向測試（`is_negative_case=true`）的計分與檢查規則**：未說明負向題是否應從 `Retrieval Hit Rate@K` 的分母中排除；同時「檢查是否包含拒答關鍵詞且未編造條號」未定義具體的拒答關鍵詞清單（是否僅限 Line 108 提到的「查無相關規範」？）以及判定「未編造條號」的規則（例如是否以正則表達式檢查回覆中不得出現任何 `第X條`）。

3. **Severity**: Major
   **Affected Scope**: 前置執行順序與環境相依假設（CUJ 1 Line 42、`src/generate_pdfs.py` Line 173、Verification Plan Line 217）
   **Discrepancy Description & Rationale**:
   Verification Plan（Line 217）直接指示執行 `python -m src.ingest --compare-pdf` 以對照 PDF 斷行結果，但未先指示執行 `python -m src.generate_pdfs` 產出 PDF 檔案（Line 184 的 `ingest.py` 亦未說明會自動觸發 PDF 生成）。若初次接觸專案的開發者依 Verification Plan 順序操作，將因 `./data/policies/*.pdf` 尚未建立而失敗。此外，`src/generate_pdfs.py`（Line 173）假設 Windows 系統存在繁體中文字型（微軟正黑體或 Noto Sans TC），卻未說明字型路徑探索或找不到字型時的 fallback 機制。

4. **Severity**: Nit
   **Affected Scope**: 離線索引流程一致性（架構圖 Line 73 vs. `src/ingest.py` Line 183 & `src/retriever.py` Line 190）
   **Discrepancy Description & Rationale**:
   架構圖（Line 73）在離線管線標示 Chunks 經「分詞序列化」寫入 BM25 索引，但 `src/ingest.py`（Line 183）實際上是將切分後的 `Document` 清單直接儲存至 `./storage/bm25_docs.json`，再由 `src/retriever.py`（Line 190）透過輕量斷詞函式供 `BM25Retriever` 使用。建議統一說明斷詞是在離線序列化階段還是線上載入階段執行。

5. **Severity**: Nit
   **Affected Scope**: `src/cli.py` 操作介面與未定義縮寫（Lines 50, 144, 197, 201, 223）
   **Discrepancy Description & Rationale**:
   * CUJ 2（Line 50）提到輸出「可選擇存檔」，`run_query_with_trace`（Line 197）亦有 `save_trace=True` 參數，但 `src/cli.py`（Line 201）未說明是否有對應的 CLI 旗標（如 `--no-save`），也未說明「互動迴圈模式」的結束指令（如 `exit` / `quit`）。
   * Line 144 使用 `7B Q4 模型`，未簡短註明 `Q4` 為 4-bit 量化規格；Line 223 結尾 `*Drafted with EGM*` 中的 `EGM` 未在文件內定義（對系統實作無影響，但對新進讀者屬於未定義縮寫）。
