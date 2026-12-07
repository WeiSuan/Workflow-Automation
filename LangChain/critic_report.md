# Stage 7：Critic Review 審查報告

* **審查對象**：[local-financial-rag-learning.md](file:///c:/Users/Weihsuan/Desktop/LangChain/docs/designs/local-financial-rag-learning.md)（`FeatureRange`：第 1–148 行）
* **審查視角**：`egm-design`（系統架構與風險）、`egm-structural`（結構與標準合規）、`egm-style`（文體與精確度）
* **審查日期**：2026-11-23

---

## 一、Blocker 等級發現

### [Blocker-1] 缺少「Risks & Mitigations」章節且未針對 Qwen 1.5B–3B 金融合規失效模式設防（`egm-design` / `egm-structural`）
* **影響範圍**：`FeatureRange` 全域（第 24–25、32、108、112、114–117 行）
* **問題說明**：
  1. 文件缺少獨立的 `Risks & Mitigations` 章節。
  2. 僅靠 Prompt 要求 `qwen2.5:1.5b/3b` 輸出四段式模板與「禁止自行推論數字」，在實務上容易發生 **Instruction Drift**（遺漏段落標題、混入預訓練的真實台灣《銀行法》限額、或對低相關條文未能拒答）與 **Logic Inversion**（包含正確條號與數字但「但書結論」完全相反）。
* **建議處置**：補齊獨立的 `Risks & Mitigations` 章節；加入「檢索相似度門檻（Score Threshold）先過濾再送 LLM」的防呆機制，並明確定義模板與數值檢查策略。

---

## 二、Major 等級發現

### [Major-1] 混合檢索架構（`EnsembleRetriever`）與「分數可觀測性（`retrieve_with_scores`）」實作矛盾（`egm-design` / `egm-structural`）
* **影響範圍**：`Technical Plan`（第 73、77、98–100 行）
* **問題說明**：
  * 第 77 行 Mermaid 圖標示使用 `EnsembleRetriever`，但第 100 行要求 `retrieve_with_scores` 保留並印出個別向量距離／相似度分數。LangChain `EnsembleRetriever` 採用 RRF 合併並丟棄底層原始分數。
  * 未定義繁中斷詞規則（易切碎 `15%`、`LTV`、`第12條` 或被高頻字稀釋 IDF），亦未說明 JSON 反序列化重建 BM25 與 Chroma 的索引同步保證。
* **建議處置**：統一圖文，改為手動平行呼叫 `Chroma.similarity_search_with_score()` 與自訂 BM25 檢索（保留各自原始分數）再以透明 RRF 函式合併，並明確寫出繁中斷詞規則（regex 保留英數＋中文 n-gram）。

### [Major-2] 純 CPU 16 GB RAM 動態記憶體、Prefill 延遲與靜默截斷風險（`egm-design` / `egm-style`）
* **影響範圍**：`Non-Functional Requirements`（第 116 行）、`Technical Plan`（第 81 行）
* **問題說明**：
  * 未計入 Windows Server OS（3–5 GB）、`num_ctx=4096` KV Cache 與 HNSW 動態開銷，亦未標明記憶體數據為「預估目標（待實測）」。若 `bge-m3` 與 `qwen2.5:3b` 同時常駐可能觸發模型頻繁卸載重載（Model Thrashing）。
  * 未載明伺服器 vCPU 核心數與單題延遲 SLA，且未設 **Token 預算守衛**——若合併後上下文超過 `num_ctx`，Ollama 會靜默截斷（Silent Truncation）System Prompt 或前段條文。

### [Major-3] 切塊策略的擴展性邊界與跨條文參照（Cross-Reference）盲區（`egm-design`）
* **影響範圍**：`src/ingest.py`（第 69、94–95 行）
* **問題說明**：
  * 未設定單條文最大字數上限，若某條過長可能撐爆 `bge-m3` 或 `num_ctx`。
  * 金融法規常見「依第 X 條規定辦理」或「準用前條限額」，單輪單條檢索會遺漏被參照條文的實際數字，應在限制中明確標註為本階段已知局限（Known Limitation）。

### [Major-4] Mermaid 流程圖子圖連線與 PDF 對照流向錯誤（`egm-structural`）
* **影響範圍**：`Technical Plan` 第 1 節（第 70、86–87 行）
* **問題說明**：
  1. 第 70 行將 `PDF` 節點指向 `Split`（`MarkdownHeaderTextSplitter`），誤導為 PDF 也會進入索引（應改為獨立對照分支或依 Zoom Out 建議移除）。
  2. 第 86–87 行 `Gold --> Online` 與 `Out --> Check` 形成子圖層級雙向循環，應改為節點對節點連線（如 `Gold --> Q`）。

### [Major-5] `Alternatives Considered` 拒絕理由格式與標準規範不符（`egm-structural`）
* **影響範圍**：`Alternatives Considered`（第 127、133、139、145 行）
* **問題說明**：四項拒絕理由皆以行內程式碼反引號包裹整段散文（`` `Rejected by author: ...` ``），影響閱讀與換行；建議移除標籤與反引號，改為一般散文直接陳述技術權衡。

### [Major-6] 文體精確度與未校準效能斷言（`egm-style`）
* **影響範圍**：`Overview`（第 11–13 行）、`The Problem`（第 17–19 行）、`Goals`（第 23、26 行）、`Non-Goals`（第 31–32 行）、`Alternatives`（第 137、139、144 行）
* **問題說明**：包含未經實測的效能斷言（「幾乎不增加」、「大幅提升」、「性價比高」）、宣傳性形容詞（「極簡」、「寬裕」、「生產級」、「流暢」）與重複隱喻（「黑盒」、「全鏈路」），應改為客觀中性且可驗證的技術描述。

---

## 三、Nit 等級發現

* **[Nit-1] `evaluate.py` 字串比對盲點與 `Open Questions` 狀態不實（`egm-design` / `egm-style`）**：第 112 行單純字串比對會將「第 17 條」誤判為命中「第 7 條」，應使用正則詞邊界（如 `(?<!\d)第\s*7\s*條`）並區分拒答關鍵詞互斥檢核；第 36 行 `Open Questions` 應將「vCPU 核心數確認」與「可接受的 CPU 延遲上限」列為待確認項目。
* **[Nit-2] 跨章節腳本路徑與排版對稱性（`egm-structural`）**：`CUJ 1/3` 統一使用 `src/ingest.py` 與 `src/evaluate.py`；統一冒號全半形格式與 `---` 分隔線層級。
* **[Nit-3] 冗詞與口語清理（`egm-style`）**：刪去「完全」、「最終」、「跑完」等冗詞或口語。
