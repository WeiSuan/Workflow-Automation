# 本地輕量級 LangChain 金融授信法規 RAG 學習專案

* **Author:** 未署名
* **Date:** 2026-11-23

## Overview

本專案旨在協助金融業風險管理從業者，於 **16 GB RAM、純 CPU（Intel Xeon Platinum 8370C @ 2.80GHz，無獨立 GPU）** 的 Windows Server 環境下，透過本機 Ollama 執行 **Qwen 1.5B–3B** 模型，建立一套可觀測、可驗證的繁體中文 **LangChain RAG（檢索增強生成）** 學習專案。

由於無法使用真實內部資料，專案將自行建置兩份模擬繁體中文文件——《企業授信風險管理準則》與《利害關係人授信限額規範》（Markdown 為主、另備 PDF 對照），內含明確的授信額度門檻、擔保品貸放成數（LTV）與「但書」例外條款。系統將以透明的 LCEL 管線串接，完整印出每一步的輸入與輸出追蹤（Input/Output Trace），並附帶「預設問題＋預期引用條號」的自動化驗證腳本。

---

## Analysis

經多視角（系統架構、實作細節、極簡主義、認知理解、實作就緒度、結構一致性、創新催化）審查，歸納出以下核心矛盾、技術權衡與解決方案：

### 1. 硬體資源與小模型的結構性風險
* **記憶體與速度配額**：`qwen2.5:1.5b`（約 1.0–1.2 GB RAM）或 `qwen2.5:3b`（約 2.0–2.3 GB RAM）搭配多語向量模型（如 Ollama `bge-m3` 約 1.2 GB RAM）與本地 Chroma/FAISS，總記憶體佔用約 4–5 GB，在 16 GB RAM 純 CPU 伺服器上可穩定執行；但需限制 `num_ctx`（如 2048–4096）與 `top_k`（3–4 筆），避免長上下文拖慢 CPU 推論速度。
* **小模型的「但書遺漏」與「數字幻覺」**：1.5B–3B 模型在面對「原則上不得超過 X%，但經核准且具足額擔保者不在此限」這類雙重條件時，容易只讀取前半段而忽略但書。
* **對策（結構化合規推論模板）**：在 `ChatPromptTemplate` 中強制要求小模型依固定四段式輸出：`【適用法規與條號】→【原則規定】→【但書／例外檢核】→【綜合結論】`，並明確規定檢索內容無依據時必須拒答，以低成本引導模型檢查例外條款。

### 2. 法規條文切塊（Chunking）與精確條號檢索的矛盾
* **切塊邊界破壞**：傳統固定字數切塊（Fixed-size Chunking）容易把同一條法規的「主文」與「但書」拆成兩塊；PDF 解析（`PyPDFLoader`）在跨頁與表格處更容易產生斷行雜訊。
* **對策（條文原子化切塊 + 雙格式對照）**：以 **Markdown 作為結構化主資料源（Source of Truth）**，規範標題層級（`# 法規名稱`、`## 章節`、`### 第X條 標題`），使用 `MarkdownHeaderTextSplitter` 確保「主文 + 各項 + 但書」完整保留在同一 Chunk，並將條號寫入 `metadata["article"]`；PDF 僅作為對照實驗素材，展示實務上 PDF 清洗的痛點。
* **精確條號檢索失準**：純向量檢索對「第 8 條」與「第 7 條」的語義距離極為接近，容易排序錯置。
* **對策（本地混合檢索 Hybrid Search）**：利用 `EnsembleRetriever` 結合 `BM25Retriever`（精準命中條號與金融專有名詞）與 `Chroma` 向量檢索（捕捉語義問法），無需額外 GPU 或外部服務即可修正條號命中率。

### 3. 全鏈路可觀測性（Trace）與雙層自動化驗證
* **四段式 Input/Output Trace**：為讓學習者看懂 LangChain 內部資料流，每次查詢須依序輸出並可存檔（JSON/Markdown）：
  1. **Query 輸入與耗時**
  2. **檢索結果（Retrieval）**：Top-K `Document` 的 `metadata`（法規、章節、條號）、相似度分數與完整 `page_content`
  3. **完整 Prompt 組裝**：渲染後的 System Message 與 Human Message 全文
  4. **LLM 推論輸出與耗時**
* **雙層驗證指標（Golden Test Set）**：`evaluate.py` 針對四類預設題型（直接門檻、擔保品 LTV、但書觸發情境、法規外拒答）執行兩層檢查：
  * **檢索層**：比對預期條號是否命中 Top-K（Hit Rate@K / Recall@K）
  * **生成層**：檢查模型回答是否明確引用預期條號與關鍵數值（避免「檢索抓對但小模型答錯」的盲點）

---

## Goals vs. Non-Goals

* **In-Scope Goals（專案範圍內）：**
  * 產出兩份結構化繁體中文模擬金融法規文件（`.md` 與 `.pdf`）。
  * 建立基於 LCEL 的本地 Ollama（`qwen2.5:1.5b` / `3b`）+ `bge-m3` + `Chroma` + `BM25` 混合檢索 RAG 管線。
  * 實作完整四段式 Input/Output Trace（終端機呈現 + 紀錄匯出）。
  * 建立黃金測試集（`tests/golden_set.json`）與自動化驗證腳本（`src/evaluate.py`）。
  * 提供繁體中文的專案架構、工作流程與 LangChain 工具／元件對照說明。
* **Out-of-Scope Non-Goals（明確排除）：**
  * 不架設網頁前端 UI（Streamlit/React）、API 伺服器（FastAPI）或 Docker 容器，以免模糊 LangChain 核心機制。
  * 不引入 LangGraph 多代理狀態機或複雜 Tool Calling Agent（保留至下一階段學習）。
  * 不串接任何外部雲端 LLM API 或真實金融機構內部資料。

---

## Alternatives Weighed

1. **棄用 `RetrievalQA` 舊版封裝，改採現代 LCEL 管線**：`RetrievalQA` 將 Prompt 組裝與檢索隱藏在黑盒類別中，不利於觀察每一步 Input/Output；改用 `RunnableParallel` / `RunnablePassthrough` 可直接攔截並印出中間狀態。
2. **棄用「純 PDF 作為唯一來源」，改採「Markdown 為主、PDF 為輔」**：純 PDF 在跨頁與條文縮排處易導致「主文與但書分離」；先以 Markdown 確保切塊正確性，再保留 PDF 載入測試以供學習對照。
3. **棄用「純向量檢索」，改採「BM25 + 向量混合檢索」**：純向量檢索對法規條號與數字門檻區分度不足，加入輕量 `BM25Retriever` 幾乎不佔額外記憶體，卻能直接改善條號命中率。

---

## Key Decisions & Staging for Next Steps

### 專案目錄與工具清單（Tool Stack）
* **執行環境**：Python 3.11.9、Ollama 0.31.1（`qwen2.5:1.5b` 或 `qwen2.5:3b`、`bge-m3`）
* **核心套件**：`langchain`、`langchain-ollama`、`langchain-chroma`、`langchain-community`、`langchain-text-splitters`、`rank_bm25`、`pypdf`
* **規劃目錄結構**：
  * `data/policies/`：模擬法規 `.md` 與 `.pdf`
  * `src/ingest.py`：讀取法規、`MarkdownHeaderTextSplitter` 條文切分、建立 Chroma 向量庫
  * `src/retriever.py`：封裝 Chroma 向量檢索 + BM25 混合檢索與分數輸出
  * `src/chain.py`：LCEL 問答管線與四段式 I/O Trace 紀錄器
  * `src/evaluate.py`：讀取 `tests/golden_set.json` 執行自動化檢索與引用驗證
  * `tests/golden_set.json`：預設測試題庫（含預期引用條號與關鍵數值）

### 流程規劃（Workflow）
1. **離線索引流程（Ingestion）**：讀取 Markdown → 依標題與條號切分（保留完整主文與但書）→ 寫入 `metadata`（法規名、條號）→ 透過 `OllamaEmbeddings(bge-m3)` 寫入本地 `Chroma` 目錄並建立 `BM25` 索引。
2. **線上問答與追蹤流程（Query & Trace）**：輸入問題 → 混合檢索取回 Top-K 片段與分數 → 填入四段式合規 `ChatPromptTemplate` → 呼叫 `ChatOllama` 生成回覆 → 印出並儲存完整 4 步驟 Trace。
3. **自動化驗證流程（Evaluation）**：批次執行 `golden_set.json` → 計算條號檢索命中率（Hit Rate@K）→ 檢查回覆是否包含預期條號與數值 → 產出通過／失敗摘要報告。
