"""線上混合檢索、LCEL 問答管線與四階段 I/O Trace 模組 (Query & Trace)。

功能說明：
1. 從本地 Chroma 載入向量索引與文件，於記憶體內建構 BM25Okapi 關鍵字索引。
2. 執行混合檢索（Chroma cosine 相關性分數 + BM25 分數），以 RRF 融合排序。
3. 檢索前熔斷機制：若最高向量相關性低於門檻，直接回傳標準拒答，避免小模型幻覺。
4. 透過透明 LCEL 管線串接 ChatPromptTemplate 與 ChatOllama，收集並印出 4 階段 I/O Trace。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda, RunnableParallel
from langchain_ollama import ChatOllama, OllamaEmbeddings
from rank_bm25 import BM25Okapi

from src.ingest import CHROMA_DIR, COLLECTION_NAME, DEFAULT_EMBED_MODEL, DEFAULT_OLLAMA_URL

BASE_DIR = Path(__file__).resolve().parent.parent
TRACES_DIR = BASE_DIR / "traces"

DEFAULT_LLM_MODEL = "qwen2.5:3b"
DEFAULT_NUM_CTX = 2048
DEFAULT_TOP_K = 4
DEFAULT_SCORE_THRESHOLD = 0.25
RRF_K = 60
REFUSAL_PHRASE = "查無相關規範"

SYSTEM_PROMPT = """你是金融機構授信風險管理合規助理。請嚴格依據下方【檢索法規條文】回答問題，禁止使用未檢索到的外部知識或自行編造條號與數字。

請固定依以下四個標題依序輸出：
【適用法規與條號】列出引用的法規名稱與條號（例如：《企業授信風險管理準則》第2條）。
【原則規定】說明一般情況下的額度上限、成數或規範。
【但書／例外檢核】檢查條文中是否包含「但」、「惟」等例外條件；若無則寫「無例外但書」。
【綜合結論】針對問題給出明確結論。

若【檢索法規條文】中完全沒有與問題相關的依據，請只回答：「查無相關規範：現有模擬法規未包含此議題之規定。」"""

HUMAN_PROMPT = """【檢索法規條文】
{context}

【使用者問題】
{question}"""


@dataclass
class RetrievedChunk:
    """單筆混合檢索結果與各階段分數紀錄。"""

    rank: int
    policy: str
    chapter: str
    article: str
    article_id: str
    vector_score: float
    bm25_score: float
    rrf_score: float
    content: str


@dataclass
class TraceRecord:
    """四階段 Input/Output Trace 完整紀錄。"""

    timestamp: str
    llm_model: str
    embed_model: str
    step1_query: dict[str, Any] = field(default_factory=dict)
    step2_retrieval: list[dict[str, Any]] = field(default_factory=list)
    step3_prompt: list[dict[str, str]] = field(default_factory=list)
    step4_output: dict[str, Any] = field(default_factory=dict)
    timings_ms: dict[str, float] = field(default_factory=dict)


def tokenize_zh(text: str) -> list[str]:
    """輕量繁中＋英數斷詞器：保留英數/百分比與條號 token，並對中文產生字元 bigram。"""
    tokens: list[str] = []
    # 1. 擷取「第X條」完整條號（去除空白）
    for art in re.findall(r"第\s*\d+\s*條", text):
        tokens.append(re.sub(r"\s+", "", art))
    # 2. 擷取英文縮寫與數字（含小數與百分比）
    for alnum in re.findall(r"[A-Za-z0-9]+(?:[.,][0-9]+)*%?", text):
        tokens.append(alnum.lower())
    # 3. 針對中文連續字元產生 unigram 與 bigram
    for seg in re.findall(r"[\u4e00-\u9fff]+", text):
        tokens.extend(list(seg))
        if len(seg) >= 2:
            tokens.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    return tokens


def rrf_fuse(
    vector_results: list[tuple[Document, float]],
    bm25_docs: list[Document],
    bm25_raw_scores: list[float],
    top_k: int = DEFAULT_TOP_K,
) -> list[RetrievedChunk]:
    """將向量檢索與 BM25 分數透過 Reciprocal Rank Fusion (RRF) 融合排序。"""
    max_bm25 = max(bm25_raw_scores) if bm25_raw_scores else 0.0
    norm_bm25_scores = [
        (s / max_bm25) if max_bm25 > 0 else 0.0 for s in bm25_raw_scores
    ]

    # 建立以 (policy, article_id) 為鍵的索引映射
    doc_map: dict[tuple[str, str], dict[str, Any]] = {}

    for rank_idx, (doc, vec_score) in enumerate(vector_results, start=1):
        key = (
            str(doc.metadata.get("policy", "")),
            str(doc.metadata.get("article_id", "")),
        )
        entry = doc_map.setdefault(
            key,
            {
                "doc": doc,
                "vector_score": 0.0,
                "bm25_score": 0.0,
                "vec_rank": None,
                "bm25_rank": None,
            },
        )
        entry["vector_score"] = max(entry["vector_score"], float(vec_score))
        if entry["vec_rank"] is None or rank_idx < entry["vec_rank"]:
            entry["vec_rank"] = rank_idx

    # 依 BM25 分數由高到低排名（僅納入分數 > 0 者）
    bm25_indexed = sorted(
        enumerate(norm_bm25_scores),
        key=lambda item: item[1],
        reverse=True,
    )
    bm25_rank_counter = 0
    for doc_idx, norm_score in bm25_indexed:
        doc = bm25_docs[doc_idx]
        key = (
            str(doc.metadata.get("policy", "")),
            str(doc.metadata.get("article_id", "")),
        )
        if norm_score > 0:
            bm25_rank_counter += 1
            entry = doc_map.setdefault(
                key,
                {
                    "doc": doc,
                    "vector_score": 0.0,
                    "bm25_score": 0.0,
                    "vec_rank": None,
                    "bm25_rank": None,
                },
            )
            entry["bm25_score"] = max(entry["bm25_score"], float(norm_score))
            if entry["bm25_rank"] is None:
                entry["bm25_rank"] = bm25_rank_counter

    scored_entries: list[tuple[float, dict[str, Any]]] = []
    for entry in doc_map.values():
        rrf = 0.0
        if entry["vec_rank"] is not None:
            rrf += 1.0 / (RRF_K + entry["vec_rank"])
        if entry["bm25_rank"] is not None:
            rrf += 1.0 / (RRF_K + entry["bm25_rank"])
        scored_entries.append((rrf, entry))

    scored_entries.sort(
        key=lambda item: (item[0], item[1]["vector_score"]),
        reverse=True,
    )

    chunks: list[RetrievedChunk] = []
    for final_rank, (rrf, entry) in enumerate(scored_entries[:top_k], start=1):
        doc: Document = entry["doc"]
        chunks.append(
            RetrievedChunk(
                rank=final_rank,
                policy=str(doc.metadata.get("policy", "")),
                chapter=str(doc.metadata.get("chapter", "")),
                article=str(doc.metadata.get("article", "")),
                article_id=str(doc.metadata.get("article_id", "")),
                vector_score=round(entry["vector_score"], 4),
                bm25_score=round(entry["bm25_score"], 4),
                rrf_score=round(rrf, 6),
                content=doc.page_content,
            )
        )
    return chunks


class HybridPolicyRetriever:
    """結合本地 Chroma 與記憶體內 BM25Okapi 的可觀測混合檢索器。"""

    def __init__(
        self,
        embed_model: str = DEFAULT_EMBED_MODEL,
        ollama_url: str = DEFAULT_OLLAMA_URL,
    ) -> None:
        if not CHROMA_DIR.exists():
            raise FileNotFoundError(
                f"找不到向量資料庫目錄 {CHROMA_DIR}，請先執行：python -m src.ingest"
            )
        self.embeddings = OllamaEmbeddings(model=embed_model, base_url=ollama_url)
        self.vectorstore = Chroma(
            collection_name=COLLECTION_NAME,
            embedding_function=self.embeddings,
            persist_directory=str(CHROMA_DIR),
            collection_metadata={"hnsw:space": "cosine"},
        )
        stored = self.vectorstore.get(include=["documents", "metadatas"])
        raw_docs = stored.get("documents") or []
        raw_metas = stored.get("metadatas") or []
        if not raw_docs:
            raise RuntimeError("Chroma 向量庫為空，請先執行：python -m src.ingest")

        self.all_docs = [
            Document(page_content=txt, metadata=meta or {})
            for txt, meta in zip(raw_docs, raw_metas)
        ]
        tokenized_corpus = [tokenize_zh(doc.page_content) for doc in self.all_docs]
        self.bm25 = BM25Okapi(tokenized_corpus)

    def retrieve_with_scores(
        self,
        query: str,
        top_k: int = DEFAULT_TOP_K,
    ) -> list[RetrievedChunk]:
        candidate_k = min(max(top_k * 2, 8), len(self.all_docs))
        vector_results = self.vectorstore.similarity_search_with_relevance_scores(
            query, k=candidate_k
        )
        bm25_scores = list(self.bm25.get_scores(tokenize_zh(query)))
        return rrf_fuse(vector_results, self.all_docs, bm25_scores, top_k=top_k)


def format_context(chunks: list[RetrievedChunk]) -> str:
    """將檢索片段格式化為附帶法規名稱與條號的 Prompt Context。"""
    blocks = []
    for c in chunks:
        blocks.append(f"[{c.policy} | {c.article_id}]\n{c.content}")
    return "\n\n---\n\n".join(blocks)


def run_query_with_trace(
    query: str,
    retriever: HybridPolicyRetriever | None = None,
    llm_model: str = DEFAULT_LLM_MODEL,
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    top_k: int = DEFAULT_TOP_K,
    score_threshold: float = DEFAULT_SCORE_THRESHOLD,
    num_ctx: int = DEFAULT_NUM_CTX,
    save_trace: bool = True,
) -> TraceRecord:
    """執行透明 LCEL RAG 管線並收集四階段 I/O Trace。"""
    if retriever is None:
        retriever = HybridPolicyRetriever(embed_model=embed_model, ollama_url=ollama_url)

    trace = TraceRecord(
        timestamp=datetime.now().strftime("%Y%m%d_%H%M%S"),
        llm_model=llm_model,
        embed_model=embed_model,
        step1_query={"question": query, "top_k": top_k, "score_threshold": score_threshold},
    )

    # Step 2: 混合檢索
    t_ret_start = time.perf_counter()
    chunks = retriever.retrieve_with_scores(query, top_k=top_k)
    t_ret_ms = (time.perf_counter() - t_ret_start) * 1000
    trace.timings_ms["retrieval_ms"] = round(t_ret_ms, 2)
    trace.step2_retrieval = [asdict(c) for c in chunks]

    max_vec_score = max((c.vector_score for c in chunks), default=0.0)

    # 檢索前熔斷檢查：向量相似度過低時不呼叫 LLM，直接拒答
    if max_vec_score < score_threshold:
        refusal_msg = (
            f"{REFUSAL_PHRASE}：檢索結果最高向量相關性（{max_vec_score:.4f}）"
            f"低於設定門檻（{score_threshold:.4f}），已略過模型推論以避免幻覺。"
        )
        trace.step3_prompt = []
        trace.step4_output = {
            "answer": refusal_msg,
            "circuit_breaker_triggered": True,
        }
        trace.timings_ms["llm_ms"] = 0.0
        trace.timings_ms["total_ms"] = trace.timings_ms["retrieval_ms"]
        if save_trace:
            _save_trace_json(trace)
        return trace

    # Step 3 & Step 4: 透過 LCEL RunnableParallel 攔截完整 PromptValue 並呼叫 ChatOllama
    prompt_template = ChatPromptTemplate.from_messages(
        [("system", SYSTEM_PROMPT), ("human", HUMAN_PROMPT)]
    )
    llm = ChatOllama(
        model=llm_model,
        base_url=ollama_url,
        temperature=0.0,
        num_ctx=num_ctx,
    )
    parser = StrOutputParser()

    lcel_chain = (
        RunnableLambda(
            lambda x: {
                "question": x["question"],
                "context": format_context(x["chunks"]),
            }
        )
        | prompt_template
        | RunnableParallel(
            prompt_value=RunnableLambda(lambda pv: pv),
            answer=llm | parser,
        )
    )

    t_llm_start = time.perf_counter()
    result = lcel_chain.invoke({"question": query, "chunks": chunks})
    t_llm_ms = (time.perf_counter() - t_llm_start) * 1000

    prompt_messages = [
        {"role": msg.type, "content": str(msg.content)}
        for msg in result["prompt_value"].to_messages()
    ]
    trace.step3_prompt = prompt_messages
    trace.step4_output = {
        "answer": result["answer"],
        "circuit_breaker_triggered": False,
    }
    trace.timings_ms["llm_ms"] = round(t_llm_ms, 2)
    trace.timings_ms["total_ms"] = round(t_ret_ms + t_llm_ms, 2)

    if save_trace:
        _save_trace_json(trace)
    return trace


def _save_trace_json(trace: TraceRecord) -> Path:
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    out_path = TRACES_DIR / f"trace_{trace.timestamp}.json"
    out_path.write_text(
        json.dumps(asdict(trace), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return out_path


def print_trace(trace: TraceRecord) -> None:
    """在終端機格式化印出四階段 I/O Trace。"""
    sep = "=" * 72
    print(f"\n{sep}")
    print(f"[Step 1: Query 輸入] ({trace.timestamp} | LLM: {trace.llm_model})")
    print(f"  問題：{trace.step1_query.get('question')}")

    print(f"\n[Step 2: 混合檢索結果] (耗時 {trace.timings_ms.get('retrieval_ms', 0):.1f} ms)")
    for item in trace.step2_retrieval:
        print(
            f"  #{item['rank']} [{item['policy']} | {item['article_id']}] "
            f"vec={item['vector_score']:.4f}, bm25={item['bm25_score']:.4f}, rrf={item['rrf_score']:.6f}"
        )
        preview = item["content"].replace("\n", " ")[:110]
        print(f"     內容摘要：{preview}...")

    print("\n[Step 3: 組裝後完整 Prompt]")
    if not trace.step3_prompt:
        print("  （已觸發檢索門檻熔斷，未組裝 Prompt 送往模型）")
    else:
        for msg in trace.step3_prompt:
            print(f"  --- {msg['role'].upper()} ---")
            print(msg["content"])

    print(f"\n[Step 4: 模型輸出] (LLM 耗時 {trace.timings_ms.get('llm_ms', 0):.1f} ms)")
    print(trace.step4_output.get("answer", ""))
    print(f"{sep}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="金融法規 RAG 問答與全鏈路 Trace CLI")
    parser.add_argument("--query", "-q", type=str, help="單次查詢問題")
    parser.add_argument("--model", "-m", default=DEFAULT_LLM_MODEL, help="Ollama LLM 模型名稱")
    parser.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL, help="Ollama Embedding 模型名稱")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="檢索回傳條文數")
    parser.add_argument("--threshold", type=float, default=DEFAULT_SCORE_THRESHOLD, help="向量相似度熔斷門檻")
    parser.add_argument("--no-save", action="store_true", help="不將 Trace 儲存為 JSON 檔")
    args = parser.parse_args()

    try:
        retriever = HybridPolicyRetriever(embed_model=args.embed_model)
    except Exception as exc:
        print(f"[錯誤] 無法初始化檢索器：{exc}", file=sys.stderr)
        sys.exit(1)

    if args.query:
        trace = run_query_with_trace(
            query=args.query,
            retriever=retriever,
            llm_model=args.model,
            embed_model=args.embed_model,
            top_k=args.top_k,
            score_threshold=args.threshold,
            save_trace=not args.no_save,
        )
        print_trace(trace)
        return

    print(f"已進入互動模式（模型：{args.model}），輸入 exit 或 quit 離開。")
    while True:
        try:
            q = input("\n請輸入金融法規問題 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已結束互動模式。")
            break
        if not q:
            continue
        if q.lower() in {"exit", "quit"}:
            print("已結束互動模式。")
            break
        trace = run_query_with_trace(
            query=q,
            retriever=retriever,
            llm_model=args.model,
            embed_model=args.embed_model,
            top_k=args.top_k,
            score_threshold=args.threshold,
            save_trace=not args.no_save,
        )
        print_trace(trace)


if __name__ == "__main__":
    main()
