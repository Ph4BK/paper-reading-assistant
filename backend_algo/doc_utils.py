from pathlib import Path
from typing import List, Dict


def _clean_text(text: str) -> str:
    """移除 PDF 中的 Unicode surrogate 字符（数学符号等特殊字体产生的非法编码）。"""
    return text.encode("utf-8", errors="ignore").decode("utf-8")


def extract_pdf(path: str) -> List[Dict]:
    """从 PDF 逐页提取文本，返回 [{page, text}, ...]"""
    from pypdf import PdfReader
    reader = PdfReader(path)
    pages = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        text = _clean_text(text).strip()
        if text:
            pages.append({"page": i + 1, "text": text})
    return pages


def extract_docx(path: str) -> List[Dict]:
    """从 Word 文档提取文本，返回 [{page, text}, ...]（docx 无页码概念，统一为第 1 页）"""
    from docx import Document
    doc = Document(path)
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    text = "\n".join(paragraphs)
    return [{"page": 1, "text": text}] if text else []


def chunk_pages(
    pages: List[Dict],
    chunk_size: int = 1000,
    overlap: int = 200,
) -> List[Dict]:
    """
    将页面文本切成固定大小的重叠分块。
    返回 [{chunk_idx, text, page}, ...]
    """
    chunks = []
    for item in pages:
        page = item["page"]
        text = item["text"]
        start = 0
        while start < len(text):
            end = start + chunk_size
            chunk_text = text[start:end].strip()
            if chunk_text:
                chunks.append({
                    "chunk_idx": len(chunks),
                    "text": chunk_text,
                    "page": page,
                })
            if end >= len(text):
                break
            start += chunk_size - overlap
    return chunks


def extract_and_chunk(
    file_path: str,
    chunk_size: int = 1000,
    overlap: int = 200,
) -> List[Dict]:
    """根据文件类型自动提取并分块，返回 [{chunk_idx, text, page}, ...]"""
    suffix = Path(file_path).suffix.lower()
    if suffix == ".pdf":
        pages = extract_pdf(file_path)
    elif suffix in (".docx", ".doc"):
        pages = extract_docx(file_path)
    else:
        raise ValueError(f"不支持的文件类型: {suffix}")
    return chunk_pages(pages, chunk_size=chunk_size, overlap=overlap)
