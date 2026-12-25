import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import ExitStack, asynccontextmanager, closing
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Annotated

import psycopg
from fastapi import (
    Depends,
    FastAPI,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, StringConstraints
from starlette.types import ASGIApp, Receive, Scope, Send

from sop_rag.adapters import ask_logs, db, document_store, embedding, llm
from sop_rag.adapters.document_store import StoredDocument
from sop_rag.config import get_settings
from sop_rag.domain.ask_log import (
    AGENT,
    ASK,
    TAIWAN,
    AskContext,
    AskLog,
    UsageSummary,
    summarize_usage,
    window_start,
)
from sop_rag.domain.auth import (
    CREATE_WORK_ORDERS,
    MANAGE_DOCUMENTS,
    PERMISSION_LABELS,
    ROLE_LABELS,
    ROLE_PERMISSIONS,
    VIEW_USAGE,
    InvalidAudienceError,
    User,
    can,
    document_audience,
)
from sop_rag.domain.conversation import MAX_HISTORY_ANSWER_CHARS, MAX_HISTORY_TURNS, HistoryTurn
from sop_rag.domain.events import (
    AgentToolStep,
    AnswerCitations,
    AnswerDelta,
    AnswerEvent,
    FaithfulnessChecked,
    FaithfulnessFailed,
    FaithfulnessStarted,
    QuestionRewritten,
)
from sop_rag.domain.login_rate_limit import client_address
from sop_rag.domain.prompting import Citation
from sop_rag.domain.work_orders import (
    InvalidWorkOrderError,
    NewWorkOrder,
    WorkOrder,
    new_work_order,
)
from sop_rag.parsers import UnsupportedFormatError
from sop_rag.services import auth
from sop_rag.services.agent import AgentChat, build_agent_chat, run_agent
from sop_rag.services.answering import answer_question
from sop_rag.services.aoi_reports import AoiReports, build_aoi_reports
from sop_rag.services.ask_logging import AskLogSaver, build_ask_log_saver, with_ask_log
from sop_rag.services.auth import EntraLogin, build_entra_login
from sop_rag.services.generation import (
    Generator,
    build_checker,
    build_generator,
    build_rewriter,
    model_name,
)
from sop_rag.services.ingestion import (
    Embedder,
    InvalidDocumentError,
    clean_filename,
    ingest_document,
)
from sop_rag.services.login_rate_limit import LoginRateLimiter
from sop_rag.services.retrieval import Reranker, build_reranker
from sop_rag.services.tools import available_specs, build_executor, draft_order
from sop_rag.services.work_orders import WorkOrderRejectedError, open_work_order


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # 單一登入的設定錯了（GUID 打錯、只填一半、ENTRA_ROLE_MAP 格式不對）就讓行程起不來；
    # 等到有人登入才發現，看起來會像是「Microsoft 登入不見了」
    get_entra_login()
    get_login_limiter()
    yield


app = FastAPI(title="SOP 文件問答助理", lifespan=lifespan)
# auto_error=False：沒帶 token 時由我們自己回 401 與中文訊息
bearer = HTTPBearer(auto_error=False)


def get_conn() -> Iterator[psycopg.Connection]:
    with db.connect(get_settings().database_url) as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


def unauthorized() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, "請先登入", headers={"WWW-Authenticate": "Bearer"}
    )


def verified_username(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    """只驗 token 的簽章與到期時間，不碰資料庫。"""
    if credentials is None:
        raise unauthorized()
    try:
        return auth.token_subject(
            token=credentials.credentials, key=auth.signing_key(get_settings().auth_secret)
        )
    except auth.InvalidTokenError as error:
        raise unauthorized() from error


VerifiedUsername = Annotated[str, Depends(verified_username)]


def get_user_conn(_: VerifiedUsername, conn: Conn) -> psycopg.Connection:
    """需要登入的路由一律用這個拿連線：先驗過 token 簽章才開連線，帶假 token 來打不會佔資料庫。

    依賴照宣告的順序解析，而且同一個請求裡 get_conn 只會建一次（current_user 也用這個），
    所以不論路由參數怎麼排，開連線都在驗簽章之後。
    """
    return conn


UserConn = Annotated[psycopg.Connection, Depends(get_user_conn)]


def current_user(username: VerifiedUsername, conn: UserConn) -> User:
    try:
        return auth.user_named(conn=conn, username=username)
    except auth.InvalidTokenError as error:
        raise unauthorized() from error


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
UsageViewer = Annotated[User, Depends(require(VIEW_USAGE))]


def get_embedder() -> Embedder:
    model_name = get_settings().embedding_model
    return lambda texts: embedding.embed_texts(model_name=model_name, texts=texts)


def get_reranker() -> Reranker:
    return build_reranker(get_settings())


def get_generator() -> Generator:
    return build_generator(get_settings())


def get_rewriter() -> Generator:
    return build_rewriter(get_settings())


def get_checker() -> Generator:
    return build_checker(get_settings())


def get_aoi_reports() -> AoiReports | None:
    return build_aoi_reports(get_settings())


Aoi = Annotated[AoiReports | None, Depends(get_aoi_reports)]


@lru_cache
def get_entra_login() -> EntraLogin | None:
    # 整個行程只建一次：用過的 nonce 記在裡面，每個請求各建一個就擋不住重放
    return build_entra_login(get_settings())


Entra = Annotated[EntraLogin | None, Depends(get_entra_login)]


@lru_cache
def get_login_limiter() -> LoginRateLimiter:
    # 整個行程共用一份計數；每個請求各建一個就等於沒有限流
    return LoginRateLimiter(limit=get_settings().login_rate_limit_per_minute)


# 不用登入的登入端點；一次 Microsoft 登入用掉 2 次（nonce＋換 token）
LOGIN_PATHS = frozenset({"/auth/login", "/auth/entra", "/auth/entra/nonce"})


class LoginRateLimit:
    """登入端點依來源 IP 限流：擋暴力猜密碼，也擋拿大量假 token 來耗驗簽章的 CPU。

    依 IP 不依帳號：依帳號的話，任何人都能故意打錯別人的密碼把對方鎖住。
    做成最外層的 ASGI middleware 而不是路由的依賴：FastAPI 在跑依賴之前就讀完並解析 JSON body，
    放在依賴裡的話，被擋下的來源送格式錯的 body 還是會拿到 422，而且每次都付了解析的成本。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] not in LOGIN_PATHS:
            await self.app(scope, receive, send)
            return
        retry_after = get_login_limiter().admit(login_source(Request(scope)))
        if retry_after is None:
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": f"登入嘗試太多次，請 {retry_after} 秒後再試"},
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
        )
        await response(scope, receive, send)


def login_source(request: Request) -> str:
    settings = get_settings()
    return client_address(
        # 拿不到連線對方的位址（例如走 unix socket）時全部算同一桶
        peer=request.client.host if request.client else "unknown",
        # 同一個標頭帶好幾行時接成一串，最後一個仍是最靠近我們的代理附加的
        forwarded_for=",".join(request.headers.getlist("x-forwarded-for")),
        trusted=settings.trusted_proxy_networks,
        hops=settings.trusted_proxy_hops,
    )


app.add_middleware(LoginRateLimit)


def get_agent_chat(user: CurrentUser, aoi: Aoi) -> AgentChat:
    return build_agent_chat(
        settings=get_settings(),
        user=user,
        specs=available_specs(aoi),
        today=datetime.now(TAIWAN).date(),
    )


def get_ask_log_saver() -> AskLogSaver:
    return build_ask_log_saver(get_settings().database_url)


def get_cleanup() -> Iterator[ExitStack]:
    """回應結束時要收拾的東西，不論正常送完還是使用者中途斷線。

    斷線時框架只是不再往下取串流，沒有人關掉產生器，要等垃圾回收才會發現；
    在這裡明確關掉，中斷的問答才會馬上留下紀錄。
    """
    with ExitStack() as cleanup:
        yield cleanup


Cleanup = Annotated[ExitStack, Depends(get_cleanup)]
SaveAskLog = Annotated[AskLogSaver, Depends(get_ask_log_saver)]
Embed = Annotated[Embedder, Depends(get_embedder)]
Rerank = Annotated[Reranker, Depends(get_reranker)]


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    # 不用 Conn 依賴：在依賴裡開連線失敗會直接變成 500，走不到這裡回報「資料庫連不上」
    try:
        with db.connect(get_settings().database_url) as conn:
            is_alive = db.is_alive(conn)
    except psycopg.Error:
        is_alive = False
    if not is_alive:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    state = "ok" if is_alive else "error"
    return {"status": state, "database": state}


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


class EntraLoginIn(BaseModel):
    # Entra 的 ID token 通常 1～2 KB；設上限避免拿超大的字串來耗 CPU
    id_token: Annotated[str, StringConstraints(min_length=1, max_length=16_000)]


@app.post("/auth/entra")
def login_with_entra(body: EntraLoginIn, conn: Conn, entra: Entra) -> LoginOut:
    """用 Microsoft 登入拿到的 ID token 換本系統的 token。"""
    if entra is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "沒有啟用 Microsoft 登入")
    settings = get_settings()
    try:
        token, user = auth.login_with_entra(
            conn=conn,
            id_token=body.id_token,
            entra_login=entra,
            key=auth.signing_key(settings.auth_secret),
            valid_for=timedelta(minutes=settings.auth_token_minutes),
        )
    except auth.InvalidTokenError as error:
        # 不說是哪一項沒過（簽章、aud、iss、過期…），免得幫人一項一項試
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Microsoft 登入驗證失敗") from error
    except auth.IdentityProviderUnavailableError as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "暫時無法連線 Microsoft，請稍後再試"
        ) from error
    return LoginOut(token=token, user=UserOut.of(user))


class EntraNonceOut(BaseModel):
    nonce: str


@app.get("/auth/entra/nonce")
def entra_nonce(entra: Entra) -> EntraNonceOut:
    """開 Microsoft 登入視窗前先拿一個 nonce；一次性、10 分鐘內有效。"""
    if entra is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "沒有啟用 Microsoft 登入")
    return EntraNonceOut(nonce=auth.issue_entra_nonce(entra))


class EntraSettingsOut(BaseModel):
    enabled: bool
    client_id: str | None
    authority: str | None


class AuthConfigOut(BaseModel):
    entra: EntraSettingsOut


@app.get("/auth/config")
def auth_config(entra: Entra) -> AuthConfigOut:
    """登入畫面要的公開設定；前端從這裡讀，同一份 build 換環境不必重新打包。"""
    if entra is None:
        return AuthConfigOut(entra=EntraSettingsOut(enabled=False, client_id=None, authority=None))
    return AuthConfigOut(
        entra=EntraSettingsOut(
            enabled=True, client_id=entra.config.client_id, authority=entra.config.authority
        )
    )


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
    conn: UserConn,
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
    # 連線的收尾在回應送出之後才跑；等到那時才提交，提交失敗使用者也已經看到「成功」
    conn.commit()
    return DocumentOut.of(document)


@app.get("/documents")
def list_documents(conn: UserConn, user: CurrentUser) -> list[DocumentOut]:
    return [
        DocumentOut.of(document)
        for document in document_store.list_documents(conn=conn, role=user.role)
    ]


@app.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: int, conn: UserConn, _: DocumentManager) -> Response:
    if not document_store.delete_document(conn=conn, document_id=document_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "找不到這份文件")
    conn.commit()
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
def create_work_order(body: WorkOrderIn, conn: UserConn, user: OrderCreator) -> WorkOrderOut:
    """使用者確認助理準備的草稿後呼叫；真正寫入維修單的只有這裡（與 MCP server）。"""
    try:
        order = new_work_order(**body.model_dump())
        created = open_work_order(conn=conn, order=order, created_by=user.username)
    except InvalidWorkOrderError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except WorkOrderRejectedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    return WorkOrderOut.of(created)


Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class HistoryTurnIn(BaseModel):
    question: Question
    # 回答被截斷的長度跟 render_history 一致；更長的直接擋下，不默默截掉使用者送來的內容
    answer: Annotated[str, StringConstraints(max_length=MAX_HISTORY_ANSWER_CHARS)]


class AskIn(BaseModel):
    question: Question
    # 之前幾輪的問答，舊的在前。後端不存對話，追問要看的前文由前端每次帶來
    history: Annotated[list[HistoryTurnIn], Field(max_length=MAX_HISTORY_TURNS)] = []

    def history_turns(self) -> tuple[HistoryTurn, ...]:
        return tuple(HistoryTurn(question=t.question, answer=t.answer) for t in self.history)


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
    conn: UserConn,
    embed: Embed,
    rerank: Rerank,
    user: CurrentUser,
    generate: Annotated[Generator, Depends(get_generator)],
    rewrite: Annotated[Generator, Depends(get_rewriter)],
    check: Annotated[Generator, Depends(get_checker)],
    save_log: SaveAskLog,
    cleanup: Cleanup,
) -> Iterator[ServerSentEvent]:
    """SSE：有歷史時先送 rewritten（改寫後拿去檢索的問題），接著一連串 delta（回答文字）、
    一個 citations（引用的切塊），最後是 faithfulness（checking → checked 或 failed，
    拒答時不送）；回答途中出錯時送 error。"""
    settings = get_settings()
    events = answer_question(
        conn=conn,
        question=body.question,
        history=body.history_turns(),
        embed=embed,
        generate=generate,
        rewrite=rewrite,
        check=check,
        rerank=rerank,
        role=user.role,
        top_k=settings.retrieval_top_k,
        min_score=settings.min_relevance_score,
    )
    # 端點本身要是 generator，FastAPI 才會當成 SSE 串流處理
    logged = _logged(events=events, user=user, mode=ASK, question=body.question, save=save_log)
    yield from _as_sse(cleanup.enter_context(closing(logged)))


@app.post("/agent", response_class=EventSourceResponse)
def agent(
    body: AskIn,
    conn: UserConn,
    embed: Embed,
    rerank: Rerank,
    user: CurrentUser,
    aoi: Aoi,
    chat: Annotated[AgentChat, Depends(get_agent_chat)],
    save_log: SaveAskLog,
    cleanup: Cleanup,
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
    events = run_agent(
        question=body.question, history=body.history_turns(), chat=chat, execute=execute
    )
    logged = _logged(events=events, user=user, mode=AGENT, question=body.question, save=save_log)
    yield from _as_sse(cleanup.enter_context(closing(logged)))


def _logged(
    *, events: Iterator[AnswerEvent], user: User, mode: str, question: str, save: AskLogSaver
) -> Iterator[AnswerEvent]:
    settings = get_settings()
    context = AskContext(
        asked_at=datetime.now(UTC),
        username=user.username,
        role=user.role,
        mode=mode,
        provider=settings.llm_provider,
        model=model_name(settings),
        question=question,
    )
    return with_ask_log(events=events, context=context, clock=time.monotonic, save=save)


def _proposal(order: NewWorkOrder | None) -> dict[str, str] | None:
    return None if order is None else vars(order)


def _as_sse(events: Iterator[AnswerEvent]) -> Iterator[ServerSentEvent]:
    try:
        for event in events:
            match event:
                case AnswerDelta(text=text):
                    yield ServerSentEvent(event="delta", data={"text": text})
                case QuestionRewritten(question=question):
                    yield ServerSentEvent(event="rewritten", data={"question": question})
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
                case FaithfulnessStarted():
                    yield ServerSentEvent(event="faithfulness", data={"status": "checking"})
                case FaithfulnessChecked(report=report):
                    yield ServerSentEvent(
                        event="faithfulness",
                        data={
                            "status": "checked",
                            "sentences": len(report.sentences),
                            # start／end 是 UTF-16 單位的位置，前端直接拿來切回答字串
                            "unsupported": [
                                {
                                    "text": s.text,
                                    "cited": list(s.cited or s.context),
                                    "start": s.start,
                                    "end": s.end,
                                }
                                for s in report.unsupported
                            ],
                        },
                    )
                case FaithfulnessFailed(message=message):
                    yield ServerSentEvent(
                        event="faithfulness", data={"status": "failed", "message": message}
                    )
    except llm.LlmError as error:
        # 串流已經開始，HTTP 狀態碼改不了，只能用事件告訴前端
        yield ServerSentEvent(event="error", data={"message": str(error)})


class ToolUseOut(BaseModel):
    name: str
    is_error: bool


class FaithfulnessOut(BaseModel):
    status: str
    sentences: int | None
    unsupported: int | None
    ms: int
    input_tokens: int | None
    output_tokens: int | None
    error: str | None


class AskLogOut(BaseModel):
    asked_at: datetime
    username: str
    role_label: str
    mode: str
    provider: str
    model: str
    question: str
    status: str
    error: str | None
    total_ms: int
    first_text_ms: int | None
    llm_calls: int
    tools: list[ToolUseOut]
    input_tokens: int | None
    output_tokens: int | None
    rewritten_question: str | None
    faithfulness: FaithfulnessOut | None

    @classmethod
    def of(cls, log: AskLog) -> "AskLogOut":
        return cls(
            **{
                **vars(log.context),
                **vars(log),
                "role_label": ROLE_LABELS[log.context.role],
                "tools": [vars(tool) for tool in log.tools],
                "faithfulness": vars(log.faithfulness) if log.faithfulness else None,
            }
        )


class AskLogPageOut(BaseModel):
    total: int
    items: list[AskLogOut]


@app.get("/ask-logs")
def list_ask_logs(
    conn: UserConn,
    _: UsageViewer,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AskLogPageOut:
    logs = ask_logs.find_page(conn=conn, limit=page_size, offset=(page - 1) * page_size)
    return AskLogPageOut(total=ask_logs.count(conn), items=[AskLogOut.of(log) for log in logs])


class ToolStatsOut(BaseModel):
    name: str
    calls: int
    errors: int


class DailyCountOut(BaseModel):
    day: date
    count: int


class UsageSummaryOut(BaseModel):
    total: int
    not_found: int
    errors: int
    p50_ms: int | None
    p95_ms: int | None
    average_input_tokens: float | None
    average_output_tokens: float | None
    tools: list[ToolStatsOut]
    daily: list[DailyCountOut]

    @classmethod
    def of(cls, summary: UsageSummary) -> "UsageSummaryOut":
        return cls(
            **{
                **vars(summary),
                "tools": [vars(tool) for tool in summary.tools],
                "daily": [vars(day) for day in summary.daily],
            }
        )


@app.get("/ask-logs/summary")
def ask_log_summary(
    conn: UserConn, _: UsageViewer, days: Annotated[int, Query(ge=1, le=90)] = 7
) -> UsageSummaryOut:
    """最近幾天（含今天，台灣日期）的使用狀況。"""
    since = window_start(now=datetime.now(UTC), days=days)
    return UsageSummaryOut.of(summarize_usage(ask_logs.find_since(conn=conn, since=since)))
