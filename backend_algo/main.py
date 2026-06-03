from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import requests

import schemas
import doc_utils
import vector_store
from vector_store import DASHSCOPE_API_KEY, DASHSCOPE_BASE_URL

app = FastAPI()

URL = DASHSCOPE_BASE_URL
MODEL = 'qwen-turbo'
AUTH_HEADERS = {"Authorization": f"Bearer {DASHSCOPE_API_KEY}"}


# ── 原有单轮/流式对话接口（保持不变）────────────────────────────────────────────

@app.post("/chat/stream/")
async def chat_stream(conversation: schemas.Conversation):

    def generator():
        with requests.post(f'{URL}/chat/completions', headers=AUTH_HEADERS, json={
            'model': MODEL,
            'stream': True,
            'messages': [m.model_dump() for m in conversation.messages],
        }, stream=True, timeout=60) as resp:
            for raw_line in resp.iter_lines():
                line = raw_line.decode('utf-8').strip()
                if line == '':
                    continue
                if line.startswith('data: '):
                    line = line[len('data: '):]
                    if line == '[DONE]':
                        yield raw_line + b'\n'
                        break
                else:
                    yield raw_line + b'\n'
                    break
                yield raw_line + b'\n'

    return StreamingResponse(generator())


@app.post("/chat/", response_model=schemas.ConversationResponse)
async def chat(conversation: schemas.Conversation):
    resp = requests.post(f'{URL}/chat/completions', headers=AUTH_HEADERS, json={
        'model': MODEL,
        'stream': False,
        'messages': [m.model_dump() for m in conversation.messages],
    }, stream=False, timeout=60)
    return resp.json()


# ── 标题生成接口 ──────────────────────────────────────────────────────────────

class TitleRequest(BaseModel):
    message: str

class TitleResponse(BaseModel):
    title: str

@app.post("/generate/title", response_model=TitleResponse)
async def generate_title(req: TitleRequest):
    """用 LLM 对用户第一条消息生成一个简短的对话标题。"""
    prompt = (
        f"Summarize the following question in no more than 15 words. "
        f"Respond in the same language as the question. "
        f"Output only the summary, no extra explanation or prefix:\n{req.message}"
    )
    try:
        resp = requests.post(
            f'{URL}/chat/completions',
            headers=AUTH_HEADERS,
            json={
                'model': MODEL,
                'stream': False,
                'messages': [{'role': 'user', 'content': prompt}],
            },
            timeout=30,
        )
        resp.raise_for_status()
        title = resp.json()['choices'][0]['message']['content'].strip()
        # 保险截断
        if len(title) > 20:
            title = title[:20] + '…'
    except Exception:
        title = req.message[:20] + ('…' if len(req.message) > 20 else '')
    return TitleResponse(title=title)


# ── 文档处理接口 ──────────────────────────────────────────────────────────────

@app.post("/documents/process", response_model=schemas.ProcessResponse)
async def process_document(req: schemas.ProcessRequest):
    """
    提取文档文本、分块、向量化并存入 ChromaDB。
    由业务层在文件上传后调用，传入本地文件路径。
    """
    try:
        chunks = doc_utils.extract_and_chunk(req.file_path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文档解析失败: {e}")

    if not chunks:
        raise HTTPException(status_code=422, detail="文档内容为空，无法处理")

    try:
        vector_store.add_document(req.doc_id, chunks)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"向量存储失败: {e}")

    return schemas.ProcessResponse(doc_id=req.doc_id, chunk_count=len(chunks))


@app.post("/documents/{doc_id}/chat", response_model=schemas.RAGChatResponse)
async def rag_chat(doc_id: int, req: schemas.RAGChatRequest):
    """
    针对已上传文档的多轮 RAG 问答。
    流程：向量粗检索 → Rerank 精排 → 组合 Prompt → LLM 生成答案。
    """
    # 取最新一条用户消息作为检索 query
    user_message = next(
        (m for m in reversed(req.messages) if m.role == "user"), None
    )
    if not user_message:
        raise HTTPException(status_code=400, detail="消息列表中没有用户消息")

    query = user_message.content

    # 向量粗检索
    try:
        candidates = vector_store.search(doc_id, query, top_k=req.top_k)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"向量检索失败: {e}")

    if not candidates:
        raise HTTPException(status_code=404, detail="未找到该文档的向量数据，请重新上传")

    # 过滤参考文献片段（粗检索后、rerank 前）
    if req.filter_refs:
        candidates = vector_store.filter_reference_chunks(candidates)

    # Rerank 精排
    try:
        references = vector_store.rerank(query, candidates, top_n=req.top_n)
    except Exception as e:
        references = candidates[:req.top_n]

    # 摘要兜底（rerank 后）
    if req.inject_abstract:
        references = vector_store.inject_abstract_if_needed(references, doc_id, query, req.top_n)

    # 构建含参考片段的 system prompt
    ref_text = "\n\n".join(
        f"[{i + 1}] (第 {r['page']} 页)\n{r['text']}"
        for i, r in enumerate(references)
    )
    system_prompt = (
        "You are a paper reading assistant. Answer the user's question based on the following paper excerpts.\n"
        "If the answer is not found in the excerpts, say so honestly.\n"
        "Use [1][2] etc. to cite the excerpt numbers you referenced.\n"
        "IMPORTANT: Always respond in the same language the user used to ask the question.\n\n"
        f"Paper excerpts:\n{ref_text}"
    )

    # 构建完整消息列表（system + 历史对话）
    messages = [{"role": "system", "content": system_prompt}]
    messages += [m.model_dump() for m in req.messages]

    # 调用 LLM
    try:
        resp = requests.post(
            f'{URL}/chat/completions',
            headers=AUTH_HEADERS,
            json={'model': MODEL, 'stream': False, 'messages': messages},
            timeout=120,
        )
        resp.raise_for_status()
        answer = resp.json()['choices'][0]['message']['content']
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"模型调用失败: {e}")

    return schemas.RAGChatResponse(
        answer=answer,
        references=[
            schemas.Reference(
                text=r['text'],
                page=r['page'],
                chunk_idx=r['chunk_idx'],
                relevance_score=r.get('relevance_score'),
            )
            for r in references
        ],
    )


@app.post("/documents/{doc_id}/chat/stream")
async def rag_chat_stream(doc_id: int, req: schemas.RAGChatRequest):
    """
    流式 RAG 问答。
    SSE 格式：先发一条 references 事件，再流式输出 LLM tokens。
    """
    import json as _json

    user_message = next(
        (m for m in reversed(req.messages) if m.role == "user"), None
    )
    if not user_message:
        raise HTTPException(status_code=400, detail="消息列表中没有用户消息")

    query = user_message.content

    try:
        candidates = vector_store.search(doc_id, query, top_k=req.top_k)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"向量检索失败: {e}")

    if not candidates:
        raise HTTPException(status_code=404, detail="未找到该文档的向量数据，请重新上传")

    if req.filter_refs:
        candidates = vector_store.filter_reference_chunks(candidates)

    try:
        references = vector_store.rerank(query, candidates, top_n=req.top_n)
    except Exception:
        references = candidates[:req.top_n]

    if req.inject_abstract:
        references = vector_store.inject_abstract_if_needed(references, doc_id, query, req.top_n)

    ref_text = "\n\n".join(
        f"[{i + 1}] (第 {r['page']} 页)\n{r['text']}"
        for i, r in enumerate(references)
    )
    system_prompt = (
        "You are a paper reading assistant. Answer the user's question based on the following paper excerpts.\n"
        "If the answer is not found in the excerpts, say so honestly.\n"
        "Use [1][2] etc. to cite the excerpt numbers you referenced.\n"
        "IMPORTANT: Always respond in the same language the user used to ask the question.\n\n"
        f"Paper excerpts:\n{ref_text}"
    )

    messages = [{"role": "system", "content": system_prompt}]
    messages += [m.model_dump() for m in req.messages]

    refs_payload = _json.dumps([
        {"text": r["text"], "page": r["page"],
         "chunk_idx": r["chunk_idx"], "relevance_score": r.get("relevance_score")}
        for r in references
    ], ensure_ascii=False)

    def generator():
        # 第一帧：参考片段
        yield f"event: references\ndata: {refs_payload}\n\n".encode()

        # 后续帧：LLM 流式 tokens
        with requests.post(
            f'{URL}/chat/completions',
            headers=AUTH_HEADERS,
            json={'model': MODEL, 'stream': True, 'messages': messages},
            stream=True,
            timeout=120,
        ) as resp:
            for raw_line in resp.iter_lines():
                line = raw_line.decode('utf-8').strip()
                if not line:
                    continue
                if line.startswith('data: '):
                    yield raw_line + b'\n\n'
                    if line == 'data: [DONE]':
                        break

    return StreamingResponse(generator(), media_type="text/event-stream")


@app.delete("/documents/{doc_id}")
async def delete_document(doc_id: int):
    """删除文档在向量库中的所有数据。"""
    vector_store.delete_document(doc_id)
    return {"message": f"文档 {doc_id} 的向量数据已删除"}
