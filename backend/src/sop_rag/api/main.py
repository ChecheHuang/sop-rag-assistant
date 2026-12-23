from collections.abc import Iterator
from datetime import datetime
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Response, UploadFile, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, StringConstraints

from sop_rag.adapters import db, document_store, embedding, llm
from sop_rag.adapters.document_store import StoredDocument
from sop_rag.config import get_settings
from sop_rag.domain.prompting import Citation
from sop_rag.parsers import UnsupportedFormatError
from sop_rag.services.agent import (
    AgentChat,
    AgentEvent,
    AgentToolStep,
    build_agent_chat,
    run_agent,
)
from sop_rag.services.answering import AnswerCitations, AnswerDelta, answer_question
from sop_rag.services.generation import Generator, build_generator
from sop_rag.services.ingestion import (
    Embedder,
    InvalidDocumentError,
    clean_filename,
    ingest_document,
)
from sop_rag.services.tools import build_executor

app = FastAPI(title="SOP 文件問答助理")


class DocumentOut(BaseModel):
    id: int
    filename: str
    format: str
    uploaded_at: datetime
    chunk_count: int

    @classmethod
    def of(cls, document: StoredDocument) -> "DocumentOut":
        return cls(**vars(document))


def get_conn() -> Iterator[psycopg.Connection]:
    with db.connect(get_settings().database_url) as conn:
        yield conn


def get_embedder() -> Embedder:
    model_name = get_settings().embedding_model
    return lambda texts: embedding.embed_texts(model_name=model_name, texts=texts)


def get_generator() -> Generator:
    return build_generator(get_settings())


def get_agent_chat() -> AgentChat:
    return build_agent_chat(get_settings())


Conn = Annotated[psycopg.Connection, Depends(get_conn)]
Embed = Annotated[Embedder, Depends(get_embedder)]


@app.get("/health")
def health(conn: Conn) -> dict[str, str]:
    return {"status": "ok", "database": "ok" if db.is_alive(conn) else "error"}


# 用同步 def：向量化吃 CPU、psycopg 是同步連線，FastAPI 會丟到 thread pool 執行，不卡住事件迴圈
@app.post("/documents", status_code=status.HTTP_201_CREATED)
def upload_document(file: UploadFile, conn: Conn, embed: Embed) -> DocumentOut:
    max_bytes = get_settings().max_upload_bytes
    # 多讀 1 byte 就能判斷是否超過上限，不必把超大檔案整個讀進記憶體
    data = file.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"檔案超過 {max_bytes // 1024 // 1024} MB 上限"
        )
    try:
        filename = clean_filename(file.filename)
        document = ingest_document(conn=conn, filename=filename, data=data, embed=embed)
    except (UnsupportedFormatError, InvalidDocumentError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    return DocumentOut.of(document)


@app.get("/documents")
def list_documents(conn: Conn) -> list[DocumentOut]:
    return [DocumentOut.of(document) for document in document_store.list_documents(conn)]


@app.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: int, conn: Conn) -> Response:
    if not document_store.delete_document(conn=conn, document_id=document_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "找不到這份文件")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class AskIn(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class CitationOut(BaseModel):
    number: int
    chunk_id: int
    document_id: int
    filename: str
    location: str
    source: dict[str, object]
    content: str

    @classmethod
    def of(cls, citation: Citation) -> "CitationOut":
        hit = citation.hit
        return cls(
            number=citation.number,
            chunk_id=hit.chunk_id,
            document_id=hit.document_id,
            filename=hit.filename,
            location=citation.location,
            source=dict(hit.source),
            content=hit.content,
        )


@app.post("/ask", response_class=EventSourceResponse)
def ask(
    body: AskIn, conn: Conn, embed: Embed, generate: Annotated[Generator, Depends(get_generator)]
) -> Iterator[ServerSentEvent]:
    """SSE：一連串 delta（回答文字），最後一個 citations（引用的切塊）；出錯時送 error。"""
    settings = get_settings()
    events = answer_question(
        conn=conn,
        question=body.question,
        embed=embed,
        generate=generate,
        top_k=settings.retrieval_top_k,
        min_score=settings.min_relevance_score,
    )
    # 端點本身要是 generator，FastAPI 才會當成 SSE 串流處理
    yield from _as_sse(events)


@app.post("/agent", response_class=EventSourceResponse)
def agent(
    body: AskIn, conn: Conn, embed: Embed, chat: Annotated[AgentChat, Depends(get_agent_chat)]
) -> Iterator[ServerSentEvent]:
    """SSE：delta 與 tool（每呼叫完一個工具）交錯，最後一個 citations；出錯時送 error。"""
    settings = get_settings()
    execute = build_executor(
        conn=conn,
        embed=embed,
        top_k=settings.retrieval_top_k,
        min_score=settings.min_relevance_score,
    )
    yield from _as_sse(run_agent(question=body.question, chat=chat, execute=execute))


def _as_sse(events: Iterator[AgentEvent]) -> Iterator[ServerSentEvent]:
    try:
        for event in events:
            match event:
                case AnswerDelta(text=text):
                    yield ServerSentEvent(event="delta", data={"text": text})
                case AgentToolStep(call=call, summary=summary, is_error=is_error):
                    yield ServerSentEvent(
                        event="tool",
                        data={
                            "name": call.name,
                            "arguments": dict(call.arguments),
                            "summary": summary,
                            "is_error": is_error,
                        },
                    )
                case AnswerCitations(citations=citations):
                    yield ServerSentEvent(
                        event="citations", data=[CitationOut.of(c).model_dump() for c in citations]
                    )
    except llm.LlmError as error:
        # 串流已經開始，HTTP 狀態碼改不了，只能用事件告訴前端
        yield ServerSentEvent(event="error", data={"message": str(error)})
