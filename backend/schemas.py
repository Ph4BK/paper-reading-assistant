from typing import List, Optional
from datetime import datetime

from pydantic import BaseModel


# ── 用户 ──────────────────────────────────────────────────────────────────────

class UserBase(BaseModel):
    username: str
    email: str
    first_name: str
    last_name: str


class UserCreate(UserBase):
    password: str


class User(UserBase):
    id: int
    is_active: bool
    is_superuser: bool

    class Config:
        from_attributes = True


class UserList(BaseModel):
    total: int
    users: List[User]


# ── 原有单轮对话 ──────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    prompt: str


class ChatResponse(BaseModel):
    response: str


# ── 论文 ──────────────────────────────────────────────────────────────────────

class PaperBase(BaseModel):
    filename: str


class PaperResponse(PaperBase):
    id: int
    user_id: int
    file_path: str
    status: str
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class PaperList(BaseModel):
    total: int
    papers: List[PaperResponse]


# ── 对话 Session ──────────────────────────────────────────────────────────────

class SessionCreate(BaseModel):
    title: str = "新对话"


class SessionResponse(BaseModel):
    id: int
    paper_id: int
    title: str
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class SessionList(BaseModel):
    sessions: List[SessionResponse]


# ── 对话消息 ──────────────────────────────────────────────────────────────────

class Reference(BaseModel):
    text: str
    page: int
    chunk_idx: int
    relevance_score: Optional[float] = None


class MessageSend(BaseModel):
    content: str


class MessageResponse(BaseModel):
    id: int
    role: str
    content: str
    references: Optional[List[Reference]] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class MessageList(BaseModel):
    messages: List[MessageResponse]
