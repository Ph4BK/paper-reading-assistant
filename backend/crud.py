import json
from sqlalchemy.orm import Session

import models, schemas
from security import get_password_hash


# ── 用户 ──────────────────────────────────────────────────────────────────────

def get_user(db: Session, user_id: int):
    return db.query(models.User).filter(models.User.id == user_id).first()


def get_user_by_username(db: Session, username: str):
    return db.query(models.User).filter(models.User.username == username).first()


def get_user_by_email(db: Session, email: str):
    return db.query(models.User).filter(models.User.email == email).first()


def get_users(db: Session, skip: int = 0, limit: int = 100):
    return db.query(models.User).offset(skip).limit(limit).all()


def count_users(db: Session):
    return db.query(models.User).count()


def delete_user(db: Session, user_id: int):
    user = get_user(db, user_id)
    if user:
        db.delete(user)
        db.commit()
    return user


def set_user_active(db: Session, user_id: int, is_active: bool):
    user = get_user(db, user_id)
    if user:
        user.is_active = is_active
        db.commit()
        db.refresh(user)
    return user


def create_user(db: Session, user: schemas.UserCreate):
    hashed_password = get_password_hash(user.password)
    db_user = models.User(
        username=user.username,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        hashed_password=hashed_password,
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user


# ── 论文 ──────────────────────────────────────────────────────────────────────

def create_paper(db: Session, user_id: int, filename: str, file_path: str):
    paper = models.Paper(user_id=user_id, filename=filename, file_path=file_path)
    db.add(paper)
    db.commit()
    db.refresh(paper)
    return paper


def get_papers_by_user(db: Session, user_id: int):
    return db.query(models.Paper).filter(models.Paper.user_id == user_id).all()


def get_paper(db: Session, paper_id: int):
    return db.query(models.Paper).filter(models.Paper.id == paper_id).first()


def update_paper_status(db: Session, paper_id: int, status: str):
    paper = get_paper(db, paper_id)
    if paper:
        paper.status = status
        db.commit()
        db.refresh(paper)
    return paper


def delete_paper(db: Session, paper_id: int):
    paper = get_paper(db, paper_id)
    if paper:
        db.delete(paper)
        db.commit()
    return paper


# ── 对话 Session ──────────────────────────────────────────────────────────────

def create_session(db: Session, user_id: int, paper_id: int, title: str = "新对话"):
    session = models.ChatSession(user_id=user_id, paper_id=paper_id, title=title)
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def get_sessions_by_paper(db: Session, paper_id: int, user_id: int):
    return (
        db.query(models.ChatSession)
        .filter(
            models.ChatSession.paper_id == paper_id,
            models.ChatSession.user_id == user_id,
        )
        .order_by(models.ChatSession.created_at.desc())
        .all()
    )


def get_session(db: Session, session_id: int):
    return db.query(models.ChatSession).filter(models.ChatSession.id == session_id).first()


def update_session_title(db: Session, session_id: int, title: str):
    session = get_session(db, session_id)
    if session:
        session.title = title
        db.commit()
        db.refresh(session)
    return session


def delete_session(db: Session, session_id: int):
    session = get_session(db, session_id)
    if session:
        db.delete(session)
        db.commit()
    return session


# ── 消息 ──────────────────────────────────────────────────────────────────────

def create_message(
    db: Session,
    session_id: int,
    role: str,
    content: str,
    references: list | None = None,
):
    refs_json = json.dumps(references, ensure_ascii=False) if references else None
    msg = models.ChatMessage(
        session_id=session_id,
        role=role,
        content=content,
        references=refs_json,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg


def get_messages_by_session(db: Session, session_id: int):
    return (
        db.query(models.ChatMessage)
        .filter(models.ChatMessage.session_id == session_id)
        .order_by(models.ChatMessage.created_at)
        .all()
    )
