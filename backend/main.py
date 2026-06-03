import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
import requests
from fastapi import Depends, FastAPI, HTTPException, status, UploadFile, File, BackgroundTasks
from fastapi.responses import StreamingResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel
from sqlalchemy.orm import Session

import crud, models, schemas
from database import SessionLocal, engine
from security import verify_password

SECRET_KEY = "09d25e094faa6ca2556c818166b7a9563b93f7099f6f0f4caa6cf63b88e8d3e7"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

ALGO_URL = "http://localhost:8001"
UPLOAD_DIR = "uploaded_papers"

os.makedirs(UPLOAD_DIR, exist_ok=True)
models.Base.metadata.create_all(bind=engine)


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    username: str | None = None


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

app = FastAPI()
app.mount("/papers/files", StaticFiles(directory=UPLOAD_DIR), name="paper_files")


# ── 依赖 ──────────────────────────────────────────────────────────────────────

def get_session():
    with SessionLocal() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def authenticate_user(db: Session, username: str, password: str):
    user = crud.get_user_by_username(db, username)
    if not user or not verify_password(password, user.hashed_password):
        return False
    return user


def create_access_token(data: dict, expires_delta: timedelta | None = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


async def get_current_user(token: Annotated[str, Depends(oauth2_scheme)], db: SessionDep):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
        token_data = TokenData(username=username)
    except InvalidTokenError:
        raise credentials_exception
    user = crud.get_user_by_username(db, username=token_data.username)
    if user is None:
        raise credentials_exception
    return user


async def get_current_active_user(
    current_user: Annotated[schemas.User, Depends(get_current_user)],
):
    if not current_user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")
    return current_user


# ── 认证 ──────────────────────────────────────────────────────────────────────

@app.post("/token")
async def login_for_access_token(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: SessionDep,
) -> Token:
    user = authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token = create_access_token(
        data={"sub": user.username},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return Token(access_token=access_token, token_type="bearer")


# ── 用户管理 ──────────────────────────────────────────────────────────────────

@app.get("/users/me/", response_model=schemas.User)
async def read_users_me(current_user: Annotated[schemas.User, Depends(get_current_active_user)]):
    return current_user


@app.post("/users/", response_model=schemas.User)
def create_user(user: schemas.UserCreate, db: SessionDep):
    if crud.get_user_by_username(db, user.username):
        raise HTTPException(status_code=400, detail="Username already registered")
    return crud.create_user(db=db, user=user)


@app.get("/users/", response_model=schemas.UserList)
async def read_users(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    db: SessionDep,
    skip: int = 0,
    limit: int = 100,
):
    users = crud.get_users(db, skip=skip, limit=limit)
    return schemas.UserList(total=crud.count_users(db), users=users)


@app.get("/users/{user_id}", response_model=schemas.User)
async def read_user(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    user_id: int,
    db: SessionDep,
):
    db_user = crud.get_user(db, user_id=user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return db_user


@app.delete("/users/{user_id}")
async def delete_user(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    user_id: int,
    db: SessionDep,
):
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="权限不足，仅管理员可删除用户")
    user = crud.get_user(db, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == current_user.id:
        raise HTTPException(status_code=400, detail="不能删除自己的账号")
    crud.delete_user(db, user_id)
    return {"message": "删除成功"}


@app.patch("/users/{user_id}/active", response_model=schemas.User)
async def set_user_active(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    user_id: int,
    is_active: bool,
    db: SessionDep,
):
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="权限不足，仅管理员可修改用户状态")
    user = crud.get_user(db, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == current_user.id:
        raise HTTPException(status_code=400, detail="不能修改自己的状态")
    return crud.set_user_active(db, user_id, is_active)


@app.get("/users/name/{username}", response_model=schemas.User)
async def read_user_by_name(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    username: str,
    db: SessionDep,
):
    db_user = crud.get_user_by_username(db, username=username)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return db_user


# ── 原有单轮对话 ──────────────────────────────────────────────────────────────

@app.post("/chat", response_model=schemas.ChatResponse)
async def chat(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    chat_request: schemas.ChatRequest,
):
    resp = requests.post(f'{ALGO_URL}/chat/', json={
        'messages': [{'role': 'user', 'content': chat_request.prompt}]
    })
    return schemas.ChatResponse(response=resp.json()['choices'][0]['message']['content'])


# ── 论文管理 ──────────────────────────────────────────────────────────────────

def _process_paper_background(paper_id: int, file_path: str, db_url: str):
    """后台任务：调用算法层处理文档（向量化）"""
    import logging
    logger = logging.getLogger("paper_process")
    from database import SessionLocal
    with SessionLocal() as db:
        crud.update_paper_status(db, paper_id, "processing")
        try:
            resp = requests.post(
                f"{ALGO_URL}/documents/process",
                json={"doc_id": paper_id, "file_path": file_path},
                timeout=300,
            )
            resp.raise_for_status()
            crud.update_paper_status(db, paper_id, "ready")
        except Exception as e:
            logger.error(f"处理论文 {paper_id} 失败: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"算法层响应: {e.response.text}")
            crud.update_paper_status(db, paper_id, "error")


@app.post("/papers/upload", response_model=schemas.PaperResponse)
async def upload_paper(
    background_tasks: BackgroundTasks,
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    db: SessionDep,
    file: UploadFile = File(...),
):
    suffix = os.path.splitext(file.filename)[1].lower()
    if suffix not in (".pdf", ".docx", ".doc"):
        raise HTTPException(status_code=400, detail="仅支持 PDF 和 Word 文档")

    # 保存文件到本地磁盘
    save_dir = os.path.join(UPLOAD_DIR, str(current_user.id))
    os.makedirs(save_dir, exist_ok=True)
    save_path = os.path.join(save_dir, file.filename)
    with open(save_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    # 写入数据库（status=pending）
    paper = crud.create_paper(
        db,
        user_id=current_user.id,
        filename=file.filename,
        file_path=os.path.abspath(save_path),
    )

    # 异步调用算法层处理（不阻塞上传接口）
    from database import SQLALCHEMY_DATABASE_URL
    background_tasks.add_task(
        _process_paper_background,
        paper.id,
        paper.file_path,
        SQLALCHEMY_DATABASE_URL,
    )

    return paper


@app.get("/papers/", response_model=schemas.PaperList)
async def list_papers(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    db: SessionDep,
):
    papers = crud.get_papers_by_user(db, current_user.id)
    return schemas.PaperList(total=len(papers), papers=papers)


@app.delete("/papers/{paper_id}")
async def delete_paper(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    paper_id: int,
    db: SessionDep,
):
    paper = crud.get_paper(db, paper_id)
    if paper is None or paper.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="论文不存在")

    # 删除文件
    if os.path.exists(paper.file_path):
        os.remove(paper.file_path)

    # 通知算法层删除向量数据
    try:
        requests.delete(f"{ALGO_URL}/documents/{paper_id}", timeout=10)
    except Exception:
        pass

    crud.delete_paper(db, paper_id)
    return {"message": "删除成功"}


# ── 对话 Session ──────────────────────────────────────────────────────────────

@app.post("/papers/{paper_id}/sessions", response_model=schemas.SessionResponse)
async def create_session(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    paper_id: int,
    body: schemas.SessionCreate,
    db: SessionDep,
):
    paper = crud.get_paper(db, paper_id)
    if paper is None or paper.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="论文不存在")
    if paper.status != "ready":
        raise HTTPException(status_code=409, detail="论文尚未处理完毕，请稍候")
    return crud.create_session(db, current_user.id, paper_id, body.title)


@app.get("/papers/{paper_id}/sessions", response_model=schemas.SessionList)
async def list_sessions(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    paper_id: int,
    db: SessionDep,
):
    paper = crud.get_paper(db, paper_id)
    if paper is None or paper.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="论文不存在")
    sessions = crud.get_sessions_by_paper(db, paper_id, current_user.id)
    return schemas.SessionList(sessions=sessions)


@app.delete("/sessions/{session_id}")
async def delete_session(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    session_id: int,
    db: SessionDep,
):
    session = crud.get_session(db, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="对话不存在")
    crud.delete_session(db, session_id)
    return {"message": "删除成功"}


# ── 消息（多轮 RAG 问答）─────────────────────────────────────────────────────

@app.post("/sessions/{session_id}/messages", response_model=schemas.MessageResponse)
async def send_message(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    session_id: int,
    body: schemas.MessageSend,
    db: SessionDep,
):
    session = crud.get_session(db, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="对话不存在")

    # 保存用户消息
    crud.create_message(db, session_id, "user", body.content)

    # 若是第一条消息，调用 LLM 生成对话标题
    history_before = crud.get_messages_by_session(db, session_id)
    if len(history_before) == 1:
        try:
            title_resp = requests.post(
                f"{ALGO_URL}/generate/title",
                json={"message": body.content},
                timeout=30,
            )
            title = title_resp.json().get("title", body.content[:20])
        except Exception:
            title = body.content[:20] + ("…" if len(body.content) > 20 else "")
        crud.update_session_title(db, session_id, title)

    # 拉取历史消息，构建多轮上下文
    history = crud.get_messages_by_session(db, session_id)
    messages = [{"role": m.role, "content": m.content} for m in history]

    # 调用算法层 RAG 接口
    try:
        resp = requests.post(
            f"{ALGO_URL}/documents/{session.paper_id}/chat",
            json={"messages": messages, "top_k": 10, "top_n": 3},
            timeout=120,
        )
        resp.raise_for_status()
        data = resp.json()
        answer = data["answer"]
        references = data.get("references", [])
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"算法层调用失败: {e}")

    # 保存助手回复（含参考片段）
    assistant_msg = crud.create_message(db, session_id, "assistant", answer, references)

    # 解析 references JSON 用于返回
    refs = [schemas.Reference(**r) for r in references] if references else None
    return schemas.MessageResponse(
        id=assistant_msg.id,
        role="assistant",
        content=answer,
        references=refs,
        created_at=assistant_msg.created_at,
    )


@app.post("/sessions/{session_id}/messages/stream")
async def send_message_stream(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    session_id: int,
    body: schemas.MessageSend,
    db: SessionDep,
):
    """流式 RAG 问答，直接将算法层的 SSE 流代理给前端，结束后写库。"""
    session = crud.get_session(db, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="对话不存在")

    crud.create_message(db, session_id, "user", body.content)

    history_before = crud.get_messages_by_session(db, session_id)
    is_first = len(history_before) == 1

    history = crud.get_messages_by_session(db, session_id)
    messages = [{"role": m.role, "content": m.content} for m in history]

    paper_id = session.paper_id
    collected_tokens: list[str] = []
    collected_refs: list = []

    def generate():
        import json as _json
        pending_refs_data = False

        try:
            resp = requests.post(
                f"{ALGO_URL}/documents/{paper_id}/chat/stream",
                json={"messages": messages, "top_k": 10, "top_n": 3},
                stream=True,
                timeout=120,
            )
            for raw_line in resp.iter_lines():
                line = raw_line.decode("utf-8").strip()
                if not line:
                    continue
                if line == "event: references":
                    pending_refs_data = True
                    yield raw_line + b"\n"
                    continue
                if pending_refs_data and line.startswith("data: "):
                    try:
                        collected_refs.extend(_json.loads(line[6:]))
                    except Exception:
                        pass
                    pending_refs_data = False
                    yield raw_line + b"\n\n"
                    continue
                if line.startswith("data: "):
                    data_str = line[6:]
                    if data_str != "[DONE]":
                        try:
                            token = _json.loads(data_str)["choices"][0]["delta"].get("content", "")
                            if token:
                                collected_tokens.append(token)
                        except Exception:
                            pass
                    yield raw_line + b"\n\n"
                    if data_str == "[DONE]":
                        break
        finally:
            # 流结束后写库
            full_content = "".join(collected_tokens)
            if full_content:
                with SessionLocal() as save_db:
                    crud.create_message(save_db, session_id, "assistant", full_content,
                                        collected_refs if collected_refs else None)
                    if is_first:
                        try:
                            title_resp = requests.post(
                                f"{ALGO_URL}/generate/title",
                                json={"message": body.content},
                                timeout=30,
                            )
                            title = title_resp.json().get("title", body.content[:20])
                        except Exception:
                            title = body.content[:20] + ("…" if len(body.content) > 20 else "")
                        crud.update_session_title(save_db, session_id, title)

    return StreamingResponse(generate(), media_type="text/event-stream")


@app.get("/sessions/{session_id}/messages", response_model=schemas.MessageList)
async def get_messages(
    current_user: Annotated[schemas.User, Depends(get_current_active_user)],
    session_id: int,
    db: SessionDep,
):
    session = crud.get_session(db, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="对话不存在")

    messages = crud.get_messages_by_session(db, session_id)
    result = []
    for m in messages:
        refs = None
        if m.references:
            try:
                refs = [schemas.Reference(**r) for r in json.loads(m.references)]
            except Exception:
                refs = None
        result.append(schemas.MessageResponse(
            id=m.id,
            role=m.role,
            content=m.content,
            references=refs,
            created_at=m.created_at,
        ))
    return schemas.MessageList(messages=result)
