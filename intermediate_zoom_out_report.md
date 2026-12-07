# Stage 8：Intermediate Zoom Out Review 審查報告

* **審查對象**：[local-financial-rag-learning.md](file:///c:/Users/Weihsuan/Desktop/LangChain/docs/designs/local-financial-rag-learning.md)（並交叉評估 `zoom_out_report.md`、`comprehension_report.md`、`critic_report.md`）
* **審查視角**：`egm-zoom-out`（架構極簡性與過度工程過濾）
* **審查日期**：2026-11-23

---

## 一、現行文件極簡性評估

**結論：目前尚未通過極簡度審查（因 Stage 5–7 發現尚未套用至設計文件）。**
現行文件仍保留三項待簡化項目：
1. PDF 合成與對照實驗支線（`src/generate_pdfs.py`、`fpdf2`、`pypdf`、`--compare-pdf`）。
2. 混合檢索圖文矛盾（`EnsembleRetriever` vs. 手寫融合）與冗餘的 `./storage/bm25_docs.json` 持久化。
3. 學習型專案模組過度拆分為 7 個 `src/*.py` 檔案（建議收斂為 `ingest.py`、`query.py`、`evaluate.py` 三支核心腳本）。

---

## 二、Stage 6 與 Stage 7 建議修正之取捨原則

### A. 應採納（Essential — 解決真實矛盾且維持極簡）
1. **統一混合檢索與分數觀測**：移除架構圖中的 `EnsembleRetriever` 與 `bm25_docs.json`；改為直接呼叫 `Chroma.similarity_search_with_relevance_scores()` 搭配記憶體內 BM25，並以簡潔 RRF 函式合併排名。
2. **輕量級檢索門檻熔斷與正則驗證**：最高相似度低於門檻時直接回傳標準拒答（省去無效 CPU 推論）；`evaluate.py` 明確定義詞邊界正則（`(?<!\d)第\s*7\s*條`）、`policy + article` 綁定比對與負向測試計分規則。
3. **精簡 `Risks & Mitigations` 與格式修正**：補齊小模型限制（Instruction Drift、跨條文參照盲區）、調降 `num_ctx=2048`，修正 Mermaid 連線方向、`Alternatives Considered` 反引號格式與未校準效能斷言。

### B. 應拒絕或降級（Bloat / Overengineering — 避免重新膨脹）
1. **拒絕為 PDF 對照實驗開發「Windows 字型探索與 Fallback 機制」**：直接移除 PDF 生成支線，改以文字說明或 `RecursiveCharacterTextSplitter` 對照固定字數切分即可。
2. **拒絕複雜繁中斷詞與 IDF 保護演算法**：對數十條模擬法規而言，空白切分＋簡易雙字元（Bigram）已足夠。
3. **拒絕實作程式層「動態 Token 預算守衛」與 KV Cache / HNSW 動態記憶體模型**：只要規範每條模擬法規在 500 字內並設 `num_ctx=2048`，即不會觸發靜默截斷。
4. **拒絕程式層偵測「但書結論反轉（Logic Inversion）」**：需要 NLI 或二次 LLM 審核屬於過度工程；歸類為小模型限制的教學觀察對象即可。
5. **拒絕設定生產級「延遲 SLA」**：僅需在實作後記錄 CPU 推論秒數作為觀察指標。
