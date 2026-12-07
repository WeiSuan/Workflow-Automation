"""離線文件切分與向量索引建置管線 (Ingestion Pipeline)。

功能說明：
1. 讀取 data/policies/*.md 模擬金融法規。
2. 使用 MarkdownHeaderTextSplitter 依「# 法規 / ## 章節 / ### 條文」進行原子切分，
   設定 strip_headers=False 確保條號與「但書」完整保留於內文與 metadata 中。
3. 透過 OllamaEmbeddings(bge-m3) 寫入本地 Chroma 向量庫（使用 cosine 距離空間）。
4. 支援 --compare-split 旗標，示範傳統固定字數切分如何切斷法規「主文」與「但書」。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_ollama import OllamaEmbeddings
from langchain_text_splitters import (
    MarkdownHeaderTextSplitter,
    RecursiveCharacterTextSplitter,
)

BASE_DIR = Path(__file__).resolve().parent.parent
POLICIES_DIR = BASE_DIR / "data" / "policies"
CHROMA_DIR = BASE_DIR / "storage" / "chroma"
COLLECTION_NAME = "financial_policies"
DEFAULT_EMBED_MODEL = "nomic-embed-text"
DEFAULT_OLLAMA_URL = "http://localhost:11434"

HEADERS_TO_SPLIT_ON = [
    ("#", "policy"),
    ("##", "chapter"),
    ("###", "article"),
]


def extract_article_id(article_header: str) -> str:
    """從標題（如 '第2條 單一企業授信限額'）擷取標準條號（如 '第2條'）。"""
    match = re.search(r"第\s*\d+\s*條", article_header)
    if match:
        return re.sub(r"\s+", "", match.group(0))
    return article_header.strip()


def load_and_split_markdown(policies_dir: Path = POLICIES_DIR) -> list[Document]:
    """讀取所有 Markdown 法規並依條文標題進行結構化切分。"""
    md_files = sorted(policies_dir.glob("*.md"))
    if not md_files:
        raise FileNotFoundError(f"找不到任何 Markdown 法規檔案：{policies_dir}")

    splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=HEADERS_TO_SPLIT_ON,
        strip_headers=False,
    )

    all_docs: list[Document] = []
    for md_path in md_files:
        text = md_path.read_text(encoding="utf-8")
        chunks = splitter.split_text(text)
        for doc in chunks:
            # 僅保留包含條文層級的 Chunk（跳過純總標題空段）
            article = doc.metadata.get("article", "")
            if not article:
                continue
            doc.metadata["source_file"] = md_path.name
            doc.metadata["article_id"] = extract_article_id(article)
            all_docs.append(doc)

    return all_docs


def compare_naive_splitting(policies_dir: Path = POLICIES_DIR) -> None:
    """對照實驗：比較結構化條文切分與傳統固定字數切分對「但書」完整性的影響。"""
    md_files = sorted(policies_dir.glob("*.md"))
    naive_splitter = RecursiveCharacterTextSplitter(
        chunk_size=120,
        chunk_overlap=20,
    )

    print("\n=== [對照實驗] 固定字數切分 (chunk_size=120) vs. 條文原子切分 ===")
    for md_path in md_files[:1]:
        text = md_path.read_text(encoding="utf-8")
        naive_chunks = naive_splitter.split_text(text)
        print(f"檔案：{md_path.name} -> 固定字數切分共產生 {len(naive_chunks)} 個片段")
        for idx, chunk in enumerate(naive_chunks[:5], start=1):
            preview = chunk.replace("\n", " ")
            print(f"  [片段 {idx}] {preview}")
        print("  -> 觀察重點：固定字數切分會將同一條的「原則規定」與「但書例外」拆散到不同片段。\n")


def ingest_policies(
    embed_model: str = DEFAULT_EMBED_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
) -> int:
    """建立或重建本地 Chroma 向量資料庫（冪等操作）。"""
    docs = load_and_split_markdown(POLICIES_DIR)
    print(f"已從 {POLICIES_DIR} 切分出 {len(docs)} 條法規條文 Chunk：")
    for doc in docs:
        print(f"  - [{doc.metadata.get('policy')}] {doc.metadata.get('article_id')} ({len(doc.page_content)} 字)")

    CHROMA_DIR.parent.mkdir(parents=True, exist_ok=True)
    embeddings = OllamaEmbeddings(model=embed_model, base_url=ollama_url)

    # 先開啟並清空既有 Collection 以確保重複執行時不產生重複條文
    vectorstore = Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=str(CHROMA_DIR),
        collection_metadata={"hnsw:space": "cosine"},
    )
    existing = vectorstore.get()
    if existing and existing.get("ids"):
        vectorstore.delete(ids=existing["ids"])

    vectorstore.add_documents(docs)
    print(f"\n已完成向量化並寫入本地 Chroma：{CHROMA_DIR}（Collection: {COLLECTION_NAME}，共 {len(docs)} 筆）")
    return len(docs)


def main() -> None:
    parser = argparse.ArgumentParser(description="建立模擬金融法規 Chroma 向量庫")
    parser.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL, help="Ollama Embedding 模型名稱")
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL, help="Ollama 服務位址")
    parser.add_argument("--compare-split", action="store_true", help="印出固定字數切分對照實驗")
    args = parser.parse_args()

    if args.compare_split:
        compare_naive_splitting(POLICIES_DIR)

    try:
        ingest_policies(embed_model=args.embed_model, ollama_url=args.ollama_url)
    except Exception as exc:
        print(f"[錯誤] 向量索引建置失敗：{exc}", file=sys.stderr)
        print("請確認 Ollama 服務已啟動且已下載 Embedding 模型（例如：ollama pull bge-m3）。", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
