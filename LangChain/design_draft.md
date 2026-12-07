# 本地輕量級 LangChain 金融授信法規 RAG 學習專案設計文件

* **Author:** 未署名
* **Status:** Draft
* **Date:** 2026-11-23

---

## Overview

本設計文件定義一套專為金融業風險管理從業者設計的 **LangChain RAG（檢索增強生成）學習與驗證專案**。專案運行於 **16 GB RAM、無獨立 GPU 的純 CPU Windows Server（Intel Xeon Platinum 8370C @ 2.80GHz）**，並完全依賴本機 **Ollama（Qwen 1.5B–3B 模型）** 進行推論，不串接任何外部雲端 API 或內部機密資料。

系統透過自行建置的繁體中文模擬金融法規（《企業授信風險管理準則》與《利害關係人授信限額規範》），完整呈現文件切塊、混合檢索、Prompt 組裝到模型推論的每一步輸入與輸出（I/O Trace），並附帶「預設問題＋預期引用條號」的自動化驗證腳本，讓學習者能直接觀察 LangChain 的內部運作機制與小模型在金融合規場景的實務限制。

## The Problem

1. **缺乏可觀測的 LangChain 學習路徑**：許多教學範例使用高度封裝的舊式類別（如 `RetrievalQA`），把檢索片段、分數與實際送給模型的 Prompt 隱藏在黑盒中，學習者無法看清每一層資料如何轉換與傳遞。
2. **金融法規對「但書」與「可稽核性」的高要求**：金融授信規範包含大量額度門檻（例如淨值百分比）、擔保品貸放成數（LTV）與例外但書。若依傳統固定字數切塊，主文與但書容易被切開；若無法確認模型是否引用正確條號，就無法評估回答的可信度。
3. **純 CPU 16 GB RAM 的硬體限制與資料限制**：伺服器無 GPU，無法流暢運行大型本地模型，且使用者無法提供真實內部文件。專案必須在 4–5 GB 記憶體預算內運作，並自行產出貼近實務邏輯的合成法規語料與標準測試題庫。

## Goals

* **全鏈路 I/O 透明化**：每次提問皆能印出並匯出四個階段的完整資料流——`Query → 檢索到的 Chunks 與相似度分數 → 完整 Prompt → 模型輸出與耗時`。
* **條文與但書完整性**：透過結構化切塊方式，確保模擬法規中每一條的「主文、各項與但書」保留在同一個檢索單元內，並附帶法規名稱與條號 Metadata。
* **可量化的自動化驗證**：建立包含「直接門檻、擔保品成數、但書例外、法規外拒答」四類題型的黃金測試集（Golden Test Set），自動計算條號檢索命中率（Hit Rate@K）並檢查回答是否引用預期條號與數值。
* **硬體相容與極簡學習曲線**：整體記憶體佔用控制在 16 GB RAM 機器可寬裕負載的範圍內（約 4–5 GB），且專案架構與工具說明皆以繁體中文文件化，方便直接對照學習。

## Non-Goals

* **不建置 Web UI 或 API 服務**：不引入 Streamlit、React、FastAPI 或 Docker 容器，避免額外基礎設施干擾 LangChain 核心管線的學習。
* **不實作多代理狀態機（LangGraph / Tool Calling Agent）**：本階段聚焦於單純且透明的 RAG 檢索問答流程，不涵蓋多輪工具呼叫或動態決策樹。
* **不追求 100% 生產級準確度**：受限於 1.5B–3B 小模型的推理上限，本專案目標是建立「可觀察誤差、可量化驗證」的學習環境，而非取代人工風控審核或大型雲端模型。

## Open Questions

* 目前尚無未決議題；`qwen2.5:1.5b` 與 `qwen2.5:3b` 的實際 CPU 推論秒數將於實作階段在同一台伺服器實測記錄。

## Critical User Journeys (CUJs)

### CUJ 1：建立模擬法規知識庫與對照格式實驗

* **Given**：工作區內包含系統產出的兩份繁體中文模擬法規（Markdown 主檔與對應 PDF 對照檔），且本機 Ollama 服務已就緒。
* **When**：使用者執行資料匯入腳本（Ingestion）。
* **Then**：系統依條文標題切分 Markdown 並保留完整「主文與但書」與條號 Metadata，建立本地 Chroma 向量索引與 BM25 關鍵字索引；同時提供 PDF 載入對照輸出，讓使用者觀察兩種格式在斷行與條文完整性上的差異。

### CUJ 2：執行單題法規查詢並檢視全鏈路 I/O Trace

* **Given**：向量索引與 BM25 索引已建立完成，本機 Ollama 模型已載入。
* **When**：使用者在終端機輸入一個授信風控問題（例如：「單一企業無擔保授信上限為何？若經董事會核准是否有例外？」）。
* **Then**：終端機依序印出（並可選擇存檔）：(1) 原始 Query 與耗時、(2) 混合檢索取回的 Top-K 條文內容、條號 Metadata 與分數、(3) 插入條文後的完整 System/Human Prompt、(4) Qwen 1.5B–3B 依四段式合規模板產出的最終回覆與推論耗時。

### CUJ 3：執行黃金測試集自動化驗證

* **Given**：`tests/golden_set.json` 已定義多組「預設問題、預期引用條號、關鍵數值與拒答測試題」。
* **When**：使用者執行自動化驗證腳本（`evaluate.py`）。
* **Then**：腳本自動逐題跑完 RAG 管線，比對 Top-K 檢索結果是否命中預期條號，以及模型輸出是否包含預期條號與數值（或正確拒答），最終在終端機輸出各題通過狀態與整體命中率摘要報告。

---

## Technical Plan (Architecture)

本專案採用模組化、無框架黑盒的 **LangChain LCEL（LangChain Expression Language）** 架構，將系統拆分為「離線索引（Ingestion）」、「線上問答與追蹤（Query & Trace）」與「自動化驗證（Evaluation）」三條管線。

### 1. 系統資料流架構圖

```mermaid
flowchart TD
    subgraph Offline["離線索引管線 (src/ingest.py)"]
        MD["模擬法規 Markdown<br/>(企業授信 / 利害關係人)"] --> Split["MarkdownHeaderTextSplitter<br/>(依章節與條號原子切分)"]
        PDF["模擬法規 PDF<br/>(對照組)"] -.->|"PyPDFLoader<br/>切塊差異實驗"| Split
        Split -->|"寫入 metadata: policy, chapter, article"| Chunks["條文 Chunks"]
        Chunks -->|"OllamaEmbeddings (bge-m3)"| Chroma[("Chroma 本地向量庫")]
        Chunks -->|"分詞序列化"| BM25[("BM25 關鍵字索引")]
    end

    subgraph Online["線上問答與全鏈路追蹤 (src/retriever.py + src/chain.py)"]
        Q["使用者 Query"] --> Hyb["混合檢索 (EnsembleRetriever)<br/>Chroma 語義 + BM25 條號/專有名詞"]
        Chroma --> Hyb
        BM25 --> Hyb
        Hyb -->|"Top-K Chunks + 分數"| Prompt["ChatPromptTemplate<br/>(四段式合規推論模板)"]
        Prompt -->|"完整 System + Human Prompt"| LLM["ChatOllama<br/>(qwen2.5:1.5b / 3b, num_ctx=4096)"]
        LLM --> Out["結構化回答 + 4階段 I/O Trace 紀錄"]
    end

    subgraph Eval["自動化驗證管線 (src/evaluate.py)"]
        Gold["tests/golden_set.json<br/>(問題 + 預期條號 + 關鍵數值)"] --> Online
        Out --> Check["雙層驗證:<br/>1. Hit Rate@K (條號命中)<br/>2. 回覆引用與拒答檢核"]
    end
```

### 2. 核心元件與機制說明

1. **文件結構與切塊策略（`src/ingest.py`）**
   * 模擬法規以 Markdown 作為唯一權威來源（Source of Truth），強制使用 `# 法規名稱`、`## 第X章`、`### 第Y條 條文標題` 的三層結構。
   * 透過 `MarkdownHeaderTextSplitter` 進行條文原子化切分，確保同一條的「主文、各項與但書」保留在同一個 `Document` 中，避免因固定字數切割導致例外條款遺失。
   * 同時實作可選的 `--compare-pdf` 模式，使用 `PyPDFLoader` 讀取同內容的 PDF 檔，印出斷行與跨頁切塊結果，作為學習教材展示為何 PDF 需要額外前處理。

2. **混合檢索層（`src/retriever.py`）**
   * 為解決純向量檢索對「第 7 條 vs. 第 8 條」或特定數字門檻區分度不足的問題，結合 `Chroma` 向量檢索（`OllamaEmbeddings(model="bge-m3")`）與 `BM25Retriever`（針對繁體中文加入輕量字元／詞彙斷詞，不額外引入大型 NLP 套件）。
   * 透過自訂追蹤包裝函式（`retrieve_with_scores`）取代不透明的預設呼叫，在回傳 Top-K `Document` 的同時，保留並印出向量距離／相似度分數與所屬 `metadata["article"]`。

3. **透明 LCEL 問答管線與 Trace 紀錄（`src/chain.py`）**
   * 不使用舊版 `RetrievalQA`，改用 `RunnableParallel` 與 `RunnableLambda` 串接 LCEL 管線，在管線節點直接攔截並收集四段完整資料：
     * `trace["step1_query"]`：原始問題與時間戳記
     * `trace["step2_retrieval"]`：每筆命中 Chunk 的法規名、條號、分數與全文
     * `trace["step3_prompt"]`：透過 `PromptValue.to_messages()` 還原實際送進模型的 System/Human 全文
     * `trace["step4_output"]`：模型原始輸出與各階段耗時（毫秒）
   * **四段式合規推論 Prompt 模板**：明確指示 `ChatOllama` 依序輸出 `【適用法規與條號】→【原則規定】→【但書／例外檢核】→【綜合結論】`，並規定「若檢索片段未包含依據，必須回答查無相關規範，禁止自行推論數字」。

4. **雙層自動化驗證（`src/evaluate.py` & `tests/golden_set.json`）**
   * 測試題庫涵蓋四種情境：直接額度門檻、擔保品貸放成數（LTV）、但書觸發例外、以及法規外拒答（Negative Case）。
   * 每次驗證同時檢查 **Retrieval Layer**（預期條號是否出現在 Top-K `metadata["article"]`）與 **Generation Layer**（模型回覆是否包含預期條號字串與關鍵數字，或拒答關鍵字），以區分「檢索失敗」與「小模型推理失敗」。

## Non-Functional Requirements

* **記憶體與推論延遲（16 GB RAM, CPU-Only）**：`qwen2.5:1.5b`（約 1.0–1.2 GB）或 `qwen2.5:3b`（約 2.0–2.3 GB）加上 `bge-m3`（約 1.2 GB）與 Chroma，總常駐記憶體控制在 4–5 GB 以內；透過固定 `num_ctx=4096`、`temperature=0` 與 `top_k=4`，維持可重現的輸出並避免 CPU 推論時間過度膨脹。
* **資料隱私與離線隔離**：所有模型推論、向量化與儲存皆於本機執行，不發出任何外部 LLM API 請求。

---

## Alternatives Considered

### Alternative A：使用 LangChain 舊版 `RetrievalQA` 封裝類別

* **Pros**：程式碼行數較少，幾行即可完成問答串接。
* **Cons**：將檢索、Context 格式化與 Prompt 組裝封裝在黑盒中，難以攔截並印出中間步驟（例如送進 LLM 前的完整 Prompt 與各 Chunk 相似度分數），且該寫法已逐漸被官方 LCEL 取代。
* **Reason for Rejection**：`Rejected by author: 本專案的核心學習目標為觀察 LangChain 每一步的 Input/Output Trace，黑盒封裝與此目標直接衝突，故改採透明的 LCEL 管線（RunnableParallel / RunnableLambda）。`

### Alternative B：僅使用 PDF 作為法規知識庫的唯一資料來源

* **Pros**：貼近部分金融機構日常取得的法規文件格式（`.pdf`）。
* **Cons**：`PyPDFLoader` 在解析繁體中文 PDF 時，容易因頁首頁尾、表格或跨頁斷行，將同一條法規的「主文」與「但書」拆成不同片段，導致 RAG 檢索失真且難以自動化驗證條號。
* **Reason for Rejection**：`Rejected by author: 為確保條文與但書切分正確性，決定以結構化 Markdown 作為知識庫主來源（Source of Truth），僅保留 PDF 作為可選的對照實驗素材。`

### Alternative C：僅使用純向量檢索（Chroma Dense Retrieval）

* **Pros**：依賴單一向量庫與單一 Embedding 模型，架構更極簡，無須維護 BM25 索引或處理中文斷詞。
* **Cons**：純向量檢索對語義相近但條號不同的法規（例如「第 7 條」與「第 8 條」）區分度不足，在詢問特定條號或精確門檻名詞時容易漏檢。
* **Reason for Rejection**：`Rejected by author: 加入本地 BM25Retriever 幾乎不增加記憶體或延遲負擔，卻能大幅提升條號與專有名詞的檢索命中率，性價比高於純向量檢索。`

### Alternative D：在純 CPU 16 GB RAM 環境優先採用 7B–8B 本地模型

* **Pros**：繁體中文語意理解力與複雜「但書」邏輯推論能力優於 1.5B–3B 模型。
* **Cons**：在無獨立 GPU 的 Intel Xeon 8370C（16 GB RAM）上，7B Q4 模型載入後搭配 `bge-m3` 與長 Context 會逼近記憶體上限，且單次推論延遲可能達數十秒，嚴重拖慢開發與學習迭代節奏。
* **Reason for Rejection**：`Rejected by author: 優先確保本機純 CPU 執行速度與記憶體餘裕，選定 Qwen 1.5B–3B 作為預設模型，並以結構化 Prompt 與黃金測試集補齊小模型的可觀測性。`

---

## Detailed Implementation Plan

所有實作將依下列單一檔案清單逐步建立，確保每個元件職責單一、介面明確，且無需於實作階段再做架構決策（以下僅定義介面與資料結構，不包含實際程式碼）。

### Target Files to Create

#### 1. `./requirements.txt` (Create)
* **Type / Scope**: Python Dependency Configuration
* **Rationale & Proposed Changes**: 鎖定最小化依賴套件清單，包含 `langchain`、`langchain-ollama`、`langchain-chroma`、`langchain-community`、`langchain-text-splitters`、`rank-bm25`、`pypdf` 與 `fpdf2`。排除大型框架與非必要 NLP 套件，以符合 16 GB RAM 環境的輕量需求。

#### 2. `./README.md` (Create)
* **Type / Scope**: Documentation (繁體中文)
* **Rationale & Proposed Changes**: 提供完整的專案規劃說明、檔案結構導覽、Ollama 模型拉取指令（`qwen2.5:1.5b` / `qwen2.5:3b`、`bge-m3`）、LangChain 核心元件對照表（`Document`、`Splitter`、`VectorStore`、`Retriever`、`Runnable`、`ChatPromptTemplate`），以及索引、查詢與驗證的執行指令。

#### 3. `./data/policies/corporate_credit_policy.md` (Create)
* **Type / Scope**: Synthetic Policy Corpus (Markdown)
* **Rationale & Proposed Changes**: 撰寫虛擬繁體中文《企業授信風險管理準則》，嚴格採用 `# 法規名稱` → `## 第X章` → `### 第Y條 標題` 三層結構。內容涵蓋單一企業／集團授信淨值佔比門檻（如 15% / 30%）、各類擔保品貸放成數上限（不動產 70%、動產 50%、有價證券 60%），以及明確的「但書」例外條款（如經授信審議委員會或董事會核准得放寬之條件）。

#### 4. `./data/policies/related_party_credit_policy.md` (Create)
* **Type / Scope**: Synthetic Policy Corpus (Markdown)
* **Rationale & Proposed Changes**: 撰寫虛擬繁體中文《利害關係人授信限額規範》，採用相同三層標題結構。內容涵蓋利害關係人無擔保授信原則禁止規定、例外小額消費性放款但書、單一利害關係人與全體利害關係人授信總餘額佔淨值上限，以及董事會重度決議門檻。

#### 5. `./src/generate_pdfs.py` (Create)
* **Type / Scope**: Python Utility Script
* **Rationale & Proposed Changes**: 使用 `fpdf2`（搭配 Windows 系統繁體中文字型如微軟正黑體或 Noto Sans TC）將上述兩份 Markdown 法規轉存為 `./data/policies/corporate_credit_policy.pdf` 與 `./data/policies/related_party_credit_policy.pdf`，提供 `--compare-pdf` 實驗所需的對照檔案，無須手動維護雙份內容。

#### 6. `./src/config.py` (Create)
* **Type / Scope**: Python Configuration Module
* **Rationale & Proposed Changes**: 集中管理專案參數，定義 `AppConfig` dataclass：包含 `ollama_base_url`、`llm_model`（預設 `qwen2.5:3b`，支援切換 `qwen2.5:1.5b`）、`embed_model`（`bge-m3`）、`num_ctx=4096`、`temperature=0.0`、`top_k=4`、Chroma 持久化路徑（`./storage/chroma`）、BM25 語料索引路徑（`./storage/bm25_docs.json`），以及 Trace 輸出目錄（`./traces`）。

#### 7. `./src/ingest.py` (Create)
* **Type / Scope**: Python Ingestion Pipeline
* **Rationale & Proposed Changes**:
  * 實作 `ingest_markdown_policies(config)`：讀取 `./data/policies/*.md`，以 `MarkdownHeaderTextSplitter` 依 `#`、`##`、`###` 切分，將 `policy`、`chapter`、`article` 寫入每個 `Document.metadata`。
  * 透過 `OllamaEmbeddings(model=config.embed_model)` 建立並持久化本地 `Chroma` 向量庫，同時將切分後的 `Document` 清單儲存至 `./storage/bm25_docs.json` 供 `BM25Retriever` 載入。
  * 實作 `--compare-pdf` CLI 參數：呼叫 `PyPDFLoader` 讀取 `./data/policies/*.pdf`，印出切塊數量與斷行片段對照，示範 PDF 解析對但書完整性的影響。

#### 8. `./src/retriever.py` (Create)
* **Type / Scope**: Python Hybrid Retrieval Module
* **Rationale & Proposed Changes**:
  * 定義 `RetrievedChunk` 資料結構（含 `rank`、`policy`、`article`、`vector_score`、`bm25_score`、`combined_score`、`content`）。
  * 實作繁體中文輕量斷詞函式（結合空白切分與雙字元 Bigram，無須大型斷詞庫），供 `BM25Retriever` 精準比對「第X條」與金融專有名詞。
  * 實作 `HybridPolicyRetriever.retrieve_with_scores(query, top_k)`：分別向 `Chroma`（`similarity_search_with_relevance_scores`）與 `BM25` 檢索並進行加權融合排序，回傳 Top-K `RetrievedChunk` 與檢索耗時。

#### 9. `./src/chain.py` (Create)
* **Type / Scope**: Python LCEL RAG & Trace Module
* **Rationale & Proposed Changes**:
  * 定義四段式合規推論 `ChatPromptTemplate`（強制依序輸出 `【適用法規與條號】→【原則規定】→【但書／例外檢核】→【綜合結論】`，並規範無依據時必須明確拒答）。
  * 使用 LCEL（`RunnableParallel` + `RunnableLambda` + `ChatPromptTemplate` + `ChatOllama` + `StrOutputParser`）建立透明管線，實作 `run_query_with_trace(query, config, save_trace=True)`，收集並回傳 `TraceRecord`（含 Step 1 Query、Step 2 Chunks+Scores、Step 3 Full Prompt Messages、Step 4 Model Output 與各階段耗時）。

#### 10. `./src/cli.py` (Create)
* **Type / Scope**: Python CLI Entrypoint
* **Rationale & Proposed Changes**: 提供指令列介面（支援單次查詢 `--query "..."` 與互動迴圈模式），呼叫 `run_query_with_trace` 並在終端機以清晰分段格式印出四階段 I/O Trace，同時將完整紀錄寫入 `./traces/<timestamp>.json`。

#### 11. `./tests/golden_set.json` (Create)
* **Type / Scope**: Automated Evaluation Dataset (JSON)
* **Rationale & Proposed Changes**: 定義黃金測試集 Schema（陣列物件，每筆含 `id`、`category`、`question`、`expected_articles`、`expected_keywords`、`is_negative_case`）。至少設計 8–10 題，平均覆蓋「直接門檻」、「擔保品 LTV」、「但書觸發例外」與「法規外拒答」四類情境。

#### 12. `./src/evaluate.py` (Create)
* **Type / Scope**: Python Automated Evaluation Runner
* **Rationale & Proposed Changes**: 讀取 `./tests/golden_set.json`，逐題執行 `run_query_with_trace`，計算兩層指標：
  1. **Retrieval Hit Rate@K**：檢查 `expected_articles` 是否命中回傳的 Top-K `RetrievedChunk.article`。
  2. **Generation Compliance Check**：檢查模型回覆是否包含預期條號與關鍵數值（若為 `is_negative_case=true`，則檢查是否包含拒答關鍵詞且未編造條號）。
  最終印出逐題診斷表與整體通過率，並可輸出 `./traces/eval_report.json`。

### Verification Plan

* **Environment & Ollama Readiness**: 執行 `ollama list` 確認本機已拉取 `qwen2.5:1.5b`（或 `qwen2.5:3b`）與 `bge-m3`，並確認 Python 3.11 虛擬環境可正常匯入 `requirements.txt` 套件。
* **Ingestion & PDF Comparison Smoke Test**: 執行 `python -m src.ingest --compare-pdf`，確認 Chroma 向量庫與 `bm25_docs.json` 成功建立，且 Markdown 切塊數與條文數一致，同時觀察 PDF 斷行差異輸出。
* **Single-Query Full Trace Test**: 執行 `python -m src.cli --query "單一企業無擔保授信上限為何？是否有例外但書？"`，驗證終端機完整印出 4 階段 I/O Trace 並成功儲存 JSON Trace 檔。
* **Automated Golden Set Evaluation**: 執行 `python -m src.evaluate`，驗證所有黃金測試題執行完畢，產出 **Retrieval Hit Rate@4** 與 **Generation Citation Pass Rate** 報告，並檢查在 16 GB RAM 純 CPU 環境下記憶體峰值與單題平均耗時。

---

*Drafted with EGM*



