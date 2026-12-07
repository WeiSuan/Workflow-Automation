"""不依賴 Ollama 的離線單元測試：驗證斷詞、條號擷取、RRF 融合與正則檢核。"""

from langchain_core.documents import Document

from src.evaluate import check_article_in_text, evaluate_single_case
from src.ingest import extract_article_id, load_and_split_markdown
from src.query import rrf_fuse, tokenize_zh


def test_extract_article_id() -> None:
    assert extract_article_id("第2條 單一企業授信限額") == "第2條"
    assert extract_article_id("第 12 條 附則") == "第12條"


def test_markdown_split_preserves_headers_and_exceptions() -> None:
    docs = load_and_split_markdown()
    assert len(docs) == 11  # 6 條企業授信 + 5 條利害關係人
    for doc in docs:
        assert "policy" in doc.metadata
        assert "article_id" in doc.metadata
        assert doc.metadata["article_id"] in doc.page_content


def test_tokenize_zh_preserves_articles_and_numbers() -> None:
    tokens = tokenize_zh("第2條 無擔保授信上限 15% 與 LTV 70%")
    assert "第2條" in tokens
    assert "15%" in tokens
    assert "ltv" in tokens


def test_rrf_fuse_handles_zero_bm25_scores() -> None:
    d1 = Document(page_content="條文一", metadata={"policy": "A", "article_id": "第1條", "article": "第1條"})
    d2 = Document(page_content="條文二", metadata={"policy": "A", "article_id": "第2條", "article": "第2條"})
    chunks = rrf_fuse([(d1, 0.8), (d2, 0.4)], [d1, d2], [0.0, 0.0], top_k=2)
    assert len(chunks) == 2
    assert chunks[0].article_id == "第1條"
    assert chunks[0].bm25_score == 0.0


def test_word_boundary_article_regex() -> None:
    assert check_article_in_text("第7條", "依據第7條規定辦理")
    assert not check_article_in_text("第7條", "依據第17條規定辦理")


def test_negative_case_evaluation() -> None:
    case = {
        "id": "neg1",
        "category": "negative_refusal",
        "expected_policy": "",
        "expected_articles": [],
        "expected_keywords": ["查無相關規範"],
        "is_negative_case": True,
    }
    res_ok = evaluate_single_case(case, [], "查無相關規範：未包含此規定。")
    assert res_ok["generation_pass"] is True

    res_fab = evaluate_single_case(case, [], "查無相關規範，但可參考第2條。")
    assert res_fab["generation_pass"] is False
