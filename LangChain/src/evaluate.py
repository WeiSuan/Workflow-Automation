"""黃金測試集自動化驗證腳本 (Evaluation Runner)。

功能說明：
1. 讀取 tests/golden_set.json 預設題庫。
2. 逐題執行混合檢索與 LCEL 問答（關閉單題 Trace 存檔）。
3. 分別計算：
   - 正向題 Retrieval Hit Rate@K（比對 policy 與 article_id）
   - 正向題 Generation Compliance Pass Rate（詞邊界正則比對條號 + 關鍵數值）
   - 負向題 Refusal Pass Rate（包含拒答關鍵詞且未編造任何條號）
4. 量測並紀錄記憶體峰值（tracemalloc）與單題平均耗時，輸出 traces/eval_report.json。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tracemalloc
from pathlib import Path
from typing import Any

from src.query import (
    DEFAULT_EMBED_MODEL,
    DEFAULT_LLM_MODEL,
    DEFAULT_SCORE_THRESHOLD,
    DEFAULT_TOP_K,
    REFUSAL_PHRASE,
    TRACES_DIR,
    HybridPolicyRetriever,
    run_query_with_trace,
)

BASE_DIR = Path(__file__).resolve().parent.parent
GOLDEN_SET_PATH = BASE_DIR / "tests" / "golden_set.json"


def check_article_in_text(article_id: str, text: str) -> bool:
    """使用詞邊界正則檢查回答是否包含指定條號（避免 '第7條' 誤判為 '第17條'）。"""
    num_match = re.search(r"\d+", article_id)
    if not num_match:
        return article_id in text
    num = num_match.group(0)
    pattern = rf"(?<!\d)第\s*{num}\s*條"
    return re.search(pattern, text) is not None


def evaluate_single_case(case: dict[str, Any], retrieval: list[dict[str, Any]], answer: str) -> dict[str, Any]:
    """對單一測試案例執行檢索層與生成層判定。"""
    is_neg = bool(case.get("is_negative_case", False))
    expected_policy = case.get("expected_policy", "")
    expected_articles: list[str] = case.get("expected_articles", [])
    expected_keywords: list[str] = case.get("expected_keywords", [])

    if is_neg:
        has_refusal = REFUSAL_PHRASE in answer
        fabricated_article = re.search(r"第\s*\d+\s*條", answer) is not None
        gen_pass = has_refusal and not fabricated_article
        return {
            "id": case["id"],
            "category": case["category"],
            "is_negative_case": True,
            "retrieval_hit": None,
            "generation_pass": gen_pass,
            "has_refusal": has_refusal,
            "fabricated_article": fabricated_article,
        }

    retrieved_pairs = {
        (item.get("policy", ""), item.get("article_id", ""))
        for item in retrieval
    }
    retrieval_hit = all(
        (expected_policy, art) in retrieved_pairs for art in expected_articles
    )

    articles_in_answer = all(
        check_article_in_text(art, answer) for art in expected_articles
    )
    keywords_in_answer = all(kw in answer for kw in expected_keywords)
    no_false_refusal = REFUSAL_PHRASE not in answer
    gen_pass = articles_in_answer and keywords_in_answer and no_false_refusal

    return {
        "id": case["id"],
        "category": case["category"],
        "is_negative_case": False,
        "retrieval_hit": retrieval_hit,
        "generation_pass": gen_pass,
        "articles_in_answer": articles_in_answer,
        "keywords_in_answer": keywords_in_answer,
        "retrieved_articles": [
            f"{item.get('policy')}#{item.get('article_id')}(vec={item.get('vector_score')})"
            for item in retrieval
        ],
    }


def run_evaluation(
    llm_model: str = DEFAULT_LLM_MODEL,
    embed_model: str = DEFAULT_EMBED_MODEL,
    top_k: int = DEFAULT_TOP_K,
    score_threshold: float = DEFAULT_SCORE_THRESHOLD,
) -> dict[str, Any]:
    cases = json.loads(GOLDEN_SET_PATH.read_text(encoding="utf-8"))
    retriever = HybridPolicyRetriever(embed_model=embed_model)

    tracemalloc.start()
    results: list[dict[str, Any]] = []
    total_ms_list: list[float] = []

    print(f"開始執行黃金測試集驗證（共 {len(cases)} 題 | LLM: {llm_model} | Embed: {embed_model} | top_k={top_k}）\n")
    for idx, case in enumerate(cases, start=1):
        trace = run_query_with_trace(
            query=case["question"],
            retriever=retriever,
            llm_model=llm_model,
            embed_model=embed_model,
            top_k=top_k,
            score_threshold=score_threshold,
            save_trace=False,
        )
        answer = trace.step4_output.get("answer", "")
        eval_res = evaluate_single_case(case, trace.step2_retrieval, answer)
        eval_res["total_ms"] = trace.timings_ms.get("total_ms", 0.0)
        eval_res["answer_preview"] = answer.replace("\n", " ")[:140]
        results.append(eval_res)
        total_ms_list.append(eval_res["total_ms"])

        status = "PASS" if eval_res["generation_pass"] else "FAIL"
        ret_str = "N/A(neg)" if eval_res["is_negative_case"] else ("HIT" if eval_res["retrieval_hit"] else "MISS")
        print(f"[{idx}/{len(cases)}] {case['id']} | 檢索={ret_str} | 生成={status} | 耗時={eval_res['total_ms']:.0f} ms")

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    pos_cases = [r for r in results if not r["is_negative_case"]]
    neg_cases = [r for r in results if r["is_negative_case"]]

    retrieval_hit_rate = (
        sum(1 for r in pos_cases if r["retrieval_hit"]) / len(pos_cases)
        if pos_cases else 0.0
    )
    pos_gen_rate = (
        sum(1 for r in pos_cases if r["generation_pass"]) / len(pos_cases)
        if pos_cases else 0.0
    )
    neg_refusal_rate = (
        sum(1 for r in neg_cases if r["generation_pass"]) / len(neg_cases)
        if neg_cases else 0.0
    )

    summary = {
        "llm_model": llm_model,
        "embed_model": embed_model,
        "top_k": top_k,
        "score_threshold": score_threshold,
        "total_cases": len(results),
        "positive_retrieval_hit_rate": round(retrieval_hit_rate, 4),
        "positive_generation_pass_rate": round(pos_gen_rate, 4),
        "negative_refusal_pass_rate": round(neg_refusal_rate, 4),
        "avg_latency_ms": round(sum(total_ms_list) / len(total_ms_list), 2) if total_ms_list else 0.0,
        "python_peak_tracemalloc_mb": round(peak_bytes / (1024 * 1024), 2),
        "details": results,
    }

    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    report_path = TRACES_DIR / "eval_report.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 驗證摘要報告 ===")
    print(f"正向題檢索命中率 (Hit Rate@{top_k})：{summary['positive_retrieval_hit_rate'] * 100:.1f}%")
    print(f"正向題回答合規率 (條號+關鍵數值)：{summary['positive_generation_pass_rate'] * 100:.1f}%")
    print(f"負向題正確拒答率 (Refusal Rate) ：{summary['negative_refusal_pass_rate'] * 100:.1f}%")
    print(f"平均單題耗時：{summary['avg_latency_ms']:.1f} ms | Python tracemalloc 峰值：{summary['python_peak_tracemalloc_mb']} MB")
    print(f"詳細報告已寫入：{report_path}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="執行金融法規 RAG 黃金測試集自動化驗證")
    parser.add_argument("--model", "-m", default=DEFAULT_LLM_MODEL, help="Ollama LLM 模型名稱")
    parser.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL, help="Ollama Embedding 模型名稱")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="檢索回傳條文數")
    parser.add_argument("--threshold", type=float, default=DEFAULT_SCORE_THRESHOLD, help="向量相似度熔斷門檻")
    args = parser.parse_args()

    try:
        run_evaluation(
            llm_model=args.model,
            embed_model=args.embed_model,
            top_k=args.top_k,
            score_threshold=args.threshold,
        )
    except Exception as exc:
        print(f"[錯誤] 自動化驗證執行失敗：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
