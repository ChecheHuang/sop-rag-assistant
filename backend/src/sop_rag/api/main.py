from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Form, HTTPException, Response, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, StringConstraints

from sop_rag.adapters import db, document_store, embedding, llm
from sop_rag.adapters.document_store import StoredDocument
from sop_rag.config import get_settings
from sop_rag.domain.auth import (
    CREATE_WORK_ORDERS,
    MANAGE_DOCUMENTS,
    PERMISSION_LABELS,
    ROLE_LABELS,
    ROLE_PERMISSIONS,
    InvalidAudienceError,
    User,
    can,
    document_audience,
)
from sop_rag.domain.prompting import Citation
from sop_rag.domain.work_orders import (
    InvalidWorkOrderError,
    NewWorkOrder,
    WorkOrder,
    new_work_order,
)
from sop_rag.parsers import UnsupportedFormatError
from sop_rag.services import auth
from sop_rag.services.agent import (
    AgentChat,
    AgentEvent,
    AgentToolStep,
    build_agent_chat,
    run_agent,
)
from sop_rag.services.answering import AnswerCitations, AnswerDelta, answer_question
from sop_rag.services.aoi_reports import AoiReports, build_aoi_reports
from sop_rag.services.generation import Generator, build_generator
from sop_rag.services.ingestion import (
    Embedder,
    InvalidDocumentError,
    clean_filename,
    ingest_document,
)
from sop_rag.services.retrieval import Reranker, build_reranker
from sop_rag.services.tools import available_specs, build_executor, draft_order
from sop_rag.services.work_orders import WorkOrderRejectedError, open_work_order

app = FastAPI(title="SOP 文件問答助理")
# auto_error=False：沒帶 token 時由我們自己回 401 與中文訊息
bearer = HTTPBearer(auto_error=False)
# 使用者說的「今天」「上週」是台灣日期，伺服器（容器）的時區通常是 UTC
TAIWAN = timezone(timedelta(hours=8))


def get_conn() -> Iterator[psycopg.Connection]:
    with db.connect(get_settings().database_url) as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


def current_user(
    conn: Conn, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> User:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "請先登入",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    try:
        return auth.authenticate(
            conn=conn,
            token=credentials.credentials,
            key=auth.signing_key(get_settings().auth_secret),
        )
    except auth.InvalidTokenError as error:
        raise unauthorized from error


CurrentUser = Annotated[User, Depends(current_user)]


def require(permission: str) -> Callable[[User], User]:
    """路由的依賴：登入者沒有這項權限就回 403。"""

    def allowed_user(user: CurrentUser) -> User:
        if not can(user, permission):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"{ROLE_LABELS[user.role]}沒有{PERMISSION_LABELS[permission]}的權限",
            )
        return user

    return allowed_user


DocumentManager = Annotated[User, Depends(require(MANAGE_DOCUMENTS))]
OrderCreator = Annotated[User, Depends(require(CREATE_WORK_ORDERS))]


def get_embedder() -> Embedder:
    model_name = get_settings().embedding_model
    return lambda texts: embedding.embed_texts(model_name=model_name, texts=texts)


def get_reranker() -> Reranker:
    return build_reranker(get_settings())


def get_generator() -> Generator:
    return build_generator(get_settings())


def get_aoi_reports() -> AoiReports | None:
    return build_aoi_reports(get_settings())


Aoi = Annotated[AoiReports | None, Depends(get_aoi_reports)]


def get_agent_chat(user: CurrentUser, aoi: Aoi) -> AgentChat:
    return build_agent_chat(
        settings=get_settings(),
        user=user,
        specs=available_specs(aoi),
        today=datetime.now(TAIWAN).date(),
    )


Embed = Annotated[Embedder, Depends(get_embedder)]
Rerank = Annotated[Reranker, Depends(get_reranker)]


@app.get("/health")
def health(conn: Conn) -> dict[str, str]:
    return {"status": "ok", "database": "ok" if db.is_alive(conn) else "error"}


class LoginIn(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class UserOut(BaseModel):
    username: str
    display_name: str
    role: str
    role_label: str
    # 前端依它決定要不要顯示上傳、開單這些操作；真正的把關仍在後端
    permissions: list[str]

    @classmethod
    def of(cls, user: User) -> "UserOut":
        return cls(
            **vars(user),
            role_label=ROLE_LABELS[user.role],
            permissions=sorted(ROLE_PERMISSIONS[user.role]),
        )


class LoginOut(BaseModel):
    token: str
    user: UserOut


@app.post("/auth/login")
def login(body: LoginIn, conn: Conn) -> LoginOut:
    settings = get_settings()
    try:
        token, user = auth.login(
            conn=conn,
            username=body.username,
            password=body.password,
            key=auth.signing_key(settings.auth_secret),
            valid_for=timedelta(minutes=settings.auth_token_minutes),
        )
    except auth.InvalidCredentialsError as error:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "帳號或密碼不正確") from error
    return LoginOut(token=token, user=UserOut.of(user))


@app.get("/auth/me")
def me(user: CurrentUser) -> UserOut:
    return UserOut.of(user)


class DocumentOut(BaseModel):
    id: int
    filename: str
    format: str
    uploaded_at: datetime
    chunk_count: int
    # 限定可看的角色；null 代表所有登入者
    allowed_roles: list[str] | None

    @classmethod
    def of(cls, document: StoredDocument) -> "DocumentOut":
        return cls(**vars(document))


# 用同步 def：向量化吃 CPU、psycopg 是同步連線，FastAPI 會丟到 thread pool 執行，不卡住事件迴圈
@app.post("/documents", status_code=status.HTTP_201_CREATED)
def upload_document(
    file: UploadFile,
    conn: Conn,
    embed: Embed,
    _: DocumentManager,
    allowed_roles: Annotated[list[str] | None, Form()] = None,
) -> DocumentOut:
    max_bytes = get_settings().max_upload_bytes
    # 多讀 1 byte 就能判斷是否超過上限，不必把超大檔案整個讀進記憶體
    data = file.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"檔案超過 {max_bytes // 1024 // 1024} MB 上限"
        )
    try:
        document = ingest_document(
            conn=conn,
            filename=clean_filename(file.filename),
            data=data,
            embed=embed,
            allowed_roles=document_audience(allowed_roles),
        )
    except (UnsupportedFormatError, InvalidDocumentError, InvalidAudienceError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    return DocumentOut.of(document)


@app.get("/documents")
def list_documents(conn: Conn, user: CurrentUser) -> list[DocumentOut]:
    return [
        DocumentOut.of(document)
        for document in document_store.list_documents(conn=conn, role=user.role)
    ]


@app.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: int, conn: Conn, _: DocumentManager) -> Response:
    if not document_store.delete_document(conn=conn, document_id=document_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "找不到這份文件")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class WorkOrderIn(BaseModel):
    # 內容的規則（格式、長度、優先度）由 new_work_order 驗證，跟助理的工具走同一套
    machine_id: str
    description: str
    priority: str = "normal"


class WorkOrderOut(BaseModel):
    order_no: str
    machine_id: str
    description: str
    priority: str
    status: str
    created_at: datetime
    created_by: str

    @classmethod
    def of(cls, order: WorkOrder) -> "WorkOrderOut":
        return cls(**vars(order))


@app.post("/work-orders", status_code=status.HTTP_201_CREATED)
def create_work_order(body: WorkOrderIn, conn: Conn, user: OrderCreator) -> WorkOrderOut:
    """使用者確認助理準備的草稿後呼叫；真正寫入維修單的只有這裡（與 MCP server）。"""
    try:
        order = new_work_order(**body.model_dump())
        created = open_work_order(conn=conn, order=order, created_by=user.username)
    except InvalidWorkOrderError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except WorkOrderRejectedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    return WorkOrderOut.of(created)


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
    body: AskIn,
    conn: Conn,
    embed: Embed,
    rerank: Rerank,
    user: CurrentUser,
    generate: Annotated[Generator, Depends(get_generator)],
) -> Iterator[ServerSentEvent]:
    """SSE：一連串 delta（回答文字），最後一個 citations（引用的切塊）；出錯時送 error。"""
    settings = get_settings()
    events = answer_question(
        conn=conn,
        question=body.question,
        embed=embed,
        generate=generate,
        rerank=rerank,
        role=user.role,
        top_k=settings.retrieval_top_k,
        min_score=settings.min_relevance_score,
    )
    # 端點本身要是 generator，FastAPI 才會當成 SSE 串流處理
    yield from _as_sse(events)


@app.post("/agent", response_class=EventSourceResponse)
def agent(
    body: AskIn,
    conn: Conn,
    embed: Embed,
    rerank: Rerank,
    user: CurrentUser,
    aoi: Aoi,
    chat: Annotated[AgentChat, Depends(get_agent_chat)],
) -> Iterator[ServerSentEvent]:
    """SSE：delta 與 tool（每呼叫完一個工具）交錯，最後一個 citations；出錯時送 error。"""
    settings = get_settings()
    execute = build_executor(
        conn=conn,
        embed=embed,
        rerank=rerank,
        user=user,
        submit_order=draft_order(conn=conn),
        aoi=aoi,
        top_k=settings.retrieval_top_k,
        min_score=settings.min_relevance_score,
    )
    yield from _as_sse(run_agent(question=body.question, chat=chat, execute=execute))


def _proposal(order: NewWorkOrder | None) -> dict[str, str] | None:
    return None if order is None else vars(order)


def _as_sse(events: Iterator[AgentEvent]) -> Iterator[ServerSentEvent]:
    try:
        for event in events:
            match event:
                case AnswerDelta(text=text):
                    yield ServerSentEvent(event="delta", data={"text": text})
                case AgentToolStep(
                    call=call, summary=summary, is_error=is_error, proposal=proposal
                ):
                    yield ServerSentEvent(
                        event="tool",
                        data={
                            "name": call.name,
                            "arguments": dict(call.arguments),
                            "summary": summary,
                            "is_error": is_error,
                            "proposal": _proposal(proposal),
                        },
                    )
                case AnswerCitations(citations=citations):
                    yield ServerSentEvent(
                        event="citations", data=[CitationOut.of(c).model_dump() for c in citations]
                    )
    except llm.LlmError as error:
        # 串流已經開始，HTTP 狀態碼改不了，只能用事件告訴前端
        yield ServerSentEvent(event="error", data={"message": str(error)})
