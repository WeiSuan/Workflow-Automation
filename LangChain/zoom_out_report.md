# Stage 5：Initial Zoom Out Review 審查報告

* **審查對象**：[local-financial-rag-learning.md](file:///c:/Users/Weihsuan/Desktop/LangChain/docs/designs/local-financial-rag-learning.md)
* **審查視角**：`egm-zoom-out`（極簡架構與 YAGNI）、`egm-inventive-catalyst`（系統矛盾消解）
* **審查日期**：2026-11-23

---

## 一、`egm-zoom-out` 審查發現

### Finding 1（Major）：PDF 合成與對照實驗管線屬於 YAGNI 與非必要依賴風險
* **影響範圍**：`CUJ 1`、`Technical Plan`、`Detailed Implementation Plan`（`requirements.txt`、`src/generate_pdfs.py`、`src/ingest.py --compare-pdf`）、`Verification Plan`
* **問題說明**：專案已明確選定結構化 Markdown 作為唯一權威來源（Source of Truth）。為了展示「PDF 斷行會切壞但書」而額外引入 `fpdf2` 與 `pypdf`、新增 `src/generate_pdfs.py` 並處理 Windows 繁體中文字型嵌入，屬於非必要支線。
* **建議簡化**：移除 `src/generate_pdfs.py`、`fpdf2`、`pypdf` 與 `--compare-pdf` 分支，改在 `README.md` 以文字說明為何採用 Markdown 而非 PDF（或改以 `RecursiveCharacterTextSplitter` 對照固定字數切分的差異）。

### Finding 2（Major）：混合檢索架構圖與實作計畫不一致，且存在雙份持久化冗餘
* **影響範圍**：`Technical Plan`、`src/ingest.py`、`src/retriever.py`
* **問題說明**：
  1. 架構圖標示使用 LangChain 內建的 `EnsembleRetriever`，但 `src/retriever.py` 卻規劃自訂 `RetrievedChunk`、自寫 Bigram 斷詞與 `HybridPolicyRetriever.retrieve_with_scores` 手動融合分數，前後不一致且重造輪子。
  2. 模擬法規僅數十條，除了存入 `Chroma`，還額外序列化 `./storage/bm25_docs.json` 造成雙份持久化維護成本（可直接從 Markdown 或 `Chroma` 讀取文件於記憶體內建構 BM25）。
* **建議簡化**：統一架構圖與實作計畫（決定採用 LangChain `EnsembleRetriever` 或明確標註自訂融合函式），並移除冗餘的 `bm25_docs.json` 持久化。

### Finding 3（Major）：學習型專案模組切分過於細碎
* **影響範圍**：`Detailed Implementation Plan`（`src/` 拆分為 7 個獨立模組）
* **問題說明**：一個約兩三百行即可完成的核心 RAG 管線被拆成 `config.py`、`ingest.py`、`retriever.py`、`chain.py`、`cli.py`、`evaluate.py`、`generate_pdfs.py` 共 7 個模組，迫使學習者在多個檔案與自訂資料類別間跳轉，反而降低教學直覺性。
* **建議簡化**：收斂為 3 個高內聚腳本：`ingest.py`（切塊建庫）、`query.py`（檢索 + LCEL Trace + CLI）、`evaluate.py`（自動化驗證）。

### Finding 4（Nit）：`evaluate.py` 呼叫 `run_query_with_trace` 時未關閉單題存檔
* **影響範圍**：`src/chain.py`、`src/evaluate.py`
* **問題說明**：`save_trace=True` 預設會在 `./traces/` 產生零散單題 JSON 檔，批次驗證時會與 `eval_report.json` 重疊。建議在 `evaluate.py` 中明確設定 `save_trace=False`。

---

## 二、`egm-inventive-catalyst` 審查發現

### Finding 5（Major）：將確定性條號／拒答檢核全數交由 1.5B–3B 小模型承擔（Monolithic LLM Inference）
* **矛盾點**：在 16 GB RAM 純 CPU 環境下使用 `qwen2.5:1.5b/3b`，卻只靠 Prompt 要求「禁止自行推論數字」與「無依據時拒答」。
* **建議解法**：
  * **檢索前門檻熔斷**：若最高向量相似度低於閾值，直接在程式層回傳標準拒答並記錄 Trace，省去無效 CPU 推論並消除負向測試幻覺。
  * **生成後確定性校驗**：在輸出 Trace 前加入輕量規則比對，檢查回覆中的條號與百分比是否確實存在於 Top-K 檢索片段中，不符時標註合規警告。

### Finding 6（Major）：固定 `top_k=4` 與 `num_ctx=4096` 導致純 CPU Prefill 延遲過高
* **矛盾點**：固定注入 4 條完整條文與 4096 Context Window，增加 CPU KV-Cache 與 Prefill 時間。
* **建議解法**：依分數落差動態裁剪注入條數（`k=1..4`），並將 `num_ctx` 調降至實際所需（如 `2048`）。

### Finding 7（Nit）：PDF 生成耦合 OS 字型與環境
* **建議解法**：同 `egm-zoom-out` Finding 1，改以固定字數切分（`RecursiveCharacterTextSplitter`）對照取代動態生成 PDF。

### Finding 8（Nit）：向量分數與 BM25 分數尺度不一致
* **建議解法**：若需融合排序，採用 **Reciprocal Rank Fusion (RRF)**（依排名倒數融合，即 LangChain `EnsembleRetriever` 預設機制），避免異質分數直接加權調參，並保留原始向量分數用於拒答熔斷判斷。
