from typing import List, Optional

from pydantic import BaseModel


# ── 通用对话 ──────────────────────────────────────────────────────────────────

class Message(BaseModel):
    role: str
    content: str


class Conversation(BaseModel):
    messages: List[Message]


class ConversationResponseUsage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ConversationResponseChoice(BaseModel):
    index: int
    message: Message
    finish_reason: Optional[str]


class ConversationResponse(BaseModel):
    id: str
    object: str
    created: int
    model: str
    system_fingerprint: str = ''
    choices: List[ConversationResponseChoice]
    usage: ConversationResponseUsage


# ── 文档处理 ──────────────────────────────────────────────────────────────────

class ProcessRequest(BaseModel):
    doc_id: int
    file_path: str


class ProcessResponse(BaseModel):
    doc_id: int
    chunk_count: int


# ── RAG 问答 ──────────────────────────────────────────────────────────────────

class Reference(BaseModel):
    text: str
    page: int
    chunk_idx: int
    relevance_score: Optional[float] = None


class RAGChatRequest(BaseModel):
    messages: List[Message]
    top_k: int = 10
    top_n: int = 3
    filter_refs: bool = False      # 粗检索后过滤参考文献片段
    inject_abstract: bool = False  # 精排后若无第1页内容则注入摘要兜底


class RAGChatResponse(BaseModel):
    answer: str
    references: List[Reference]
