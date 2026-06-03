import os
import re
from typing import List, Dict, Optional

import requests
import chromadb
import chromadb.utils.embedding_functions as embedding_functions

DASHSCOPE_API_KEY = os.environ["BAILIAN_API_KEY"]
DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"

EMBED_MODEL = "text-embedding-v4"
RERANK_MODEL = "qwen3-rerank"
RERANK_URL = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
CHROMA_HOST = "localhost"
CHROMA_PORT = 8002

openai_ef = embedding_functions.OpenAIEmbeddingFunction(
    api_key=DASHSCOPE_API_KEY,
    api_base=DASHSCOPE_BASE_URL,
    model_name=EMBED_MODEL,
)

client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT)


def _collection_name(doc_id: int) -> str:
    return f"doc_{doc_id}"


def add_document(doc_id: int, chunks: List[Dict]) -> None:
    """
    将文档分块向量化并存入 ChromaDB。
    chunks: [{chunk_idx, text, page}, ...]
    如果该文档已存在，先删除再重建。
    """
    name = _collection_name(doc_id)
    try:
        client.delete_collection(name)
    except Exception:
        pass

    collection = client.create_collection(name=name, embedding_function=openai_ef)

    ids = [str(c["chunk_idx"]) for c in chunks]
    documents = [c["text"] for c in chunks]
    metadatas = [{"page": c["page"], "chunk_idx": c["chunk_idx"]} for c in chunks]

    # DashScope text-embedding-v3 每批最多 10 条
    batch_size = 10
    for i in range(0, len(chunks), batch_size):
        collection.add(
            ids=ids[i:i + batch_size],
            documents=documents[i:i + batch_size],
            metadatas=metadatas[i:i + batch_size],
        )


def search(doc_id: int, query: str, top_k: int = 10) -> List[Dict]:
    """
    向量检索，返回与 query 最相关的 top_k 个分块。
    返回 [{text, page, chunk_idx, distance}, ...]
    """
    name = _collection_name(doc_id)
    collection = client.get_collection(name=name, embedding_function=openai_ef)
    total = collection.count()
    if total == 0:
        return []

    n = min(top_k, total)
    results = collection.query(query_texts=[query], n_results=n)

    docs = results["documents"][0]
    metas = results["metadatas"][0]
    distances = results["distances"][0]

    return [
        {
            "text": d,
            "page": m["page"],
            "chunk_idx": m["chunk_idx"],
            "distance": dist,
        }
        for d, m, dist in zip(docs, metas, distances)
    ]


def rerank(query: str, candidates: List[Dict], top_n: int = 3) -> List[Dict]:
    """
    对粗检索结果精排，返回相关性最高的 top_n 个分块。
    candidates: [{text, page, chunk_idx, ...}, ...]
    返回添加了 relevance_score 字段的列表。
    """
    if not candidates:
        return []

    documents = [c["text"] for c in candidates]
    resp = requests.post(
        RERANK_URL,
        headers={"Authorization": f"Bearer {DASHSCOPE_API_KEY}"},
        json={
            "model": RERANK_MODEL,
            "input": {
                "query": query,
                "documents": documents,
            },
            "parameters": {
                "top_n": min(top_n, len(documents)),
                "return_documents": False,
            },
        },
        timeout=30,
    )
    resp.raise_for_status()

    body = resp.json()
    results = body.get("output", {}).get("results")
    if not results:
        raise RuntimeError(f"rerank 响应格式异常: {body}")
    return [
        {**candidates[r["index"]], "relevance_score": r["relevance_score"]}
        for r in results
    ]


def _is_reference_chunk(text: str) -> bool:
    """
    判断一段文本是否属于参考文献段落，采用多重规则：
    1. 含有 "References" / "Bibliography" 标题行（单独成行）
    2. chunk 内以 "[N]" 开头的非空行占比超过 15%（降低阈值适应换行情况）
    3. 连续出现 3 条及以上 "[N]" 开头的行
    """
    ref_line_pattern = re.compile(r"^\s*\[\d+\]")
    header_pattern   = re.compile(r"^\s*(references|bibliography)\s*$", re.IGNORECASE)

    lines     = text.splitlines()
    non_empty = [l for l in lines if l.strip()]
    if not non_empty:
        return False

    # 规则 1：标题行
    if any(header_pattern.match(l) for l in non_empty):
        return True

    ref_lines = [l for l in non_empty if ref_line_pattern.match(l)]

    # 规则 2：占比超过 15%
    if len(ref_lines) / len(non_empty) > 0.15:
        return True

    # 规则 3：连续出现 3+ 条 "[N]" 行
    consecutive = 0
    for l in non_empty:
        if ref_line_pattern.match(l):
            consecutive += 1
            if consecutive >= 3:
                return True
        else:
            consecutive = 0

    return False


def filter_reference_chunks(chunks: List[Dict]) -> List[Dict]:
    """过滤参考文献类片段，返回过滤后的列表和被过滤的数量。"""
    return [c for c in chunks if not _is_reference_chunk(c["text"])]


def get_best_abstract_chunk(doc_id: int, query: str) -> Optional[Dict]:
    """
    在第 1 页的所有 chunk 中，找到与 query 向量距离最近的一个。
    返回 None 表示第 1 页无 chunk 或检索失败。
    """
    name = _collection_name(doc_id)
    try:
        collection = client.get_collection(name=name, embedding_function=openai_ef)
        results = collection.query(
            query_texts=[query],
            n_results=1,
            where={"page": {"$eq": 1}},
        )
    except Exception:
        return None

    if not results["documents"][0]:
        return None

    return {
        "text":            results["documents"][0][0],
        "page":            results["metadatas"][0][0]["page"],
        "chunk_idx":       results["metadatas"][0][0]["chunk_idx"],
        "distance":        results["distances"][0][0],
        "relevance_score": None,
    }


def inject_abstract_if_needed(
    reranked: List[Dict],
    doc_id: int,
    query: str,
    top_n: int,
) -> List[Dict]:
    """
    若 reranked 中没有任何来自第 1 页的 chunk，则注入摘要兜底：
    - 若 len(reranked) >= top_n：淘汰最后一条，补入第 1 页最近 chunk
    - 若 len(reranked) < top_n：直接追加，不淘汰
    chunk 已在 reranked 中则跳过（不重复注入）。
    """
    if any(c.get("page") == 1 for c in reranked):
        return reranked

    best = get_best_abstract_chunk(doc_id, query)
    if best is None:
        return reranked

    existing = {c["chunk_idx"] for c in reranked}
    if best["chunk_idx"] in existing:
        return reranked

    if len(reranked) >= top_n:
        return reranked[:-1] + [best]
    else:
        return reranked + [best]


def delete_document(doc_id: int) -> None:
    """删除文档在 ChromaDB 中的所有向量数据。"""
    name = _collection_name(doc_id)
    try:
        client.delete_collection(name)
    except Exception:
        pass
