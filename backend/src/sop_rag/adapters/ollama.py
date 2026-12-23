"""呼叫本機或內網的 Ollama（地端 LLM）。介面與 claude.py、gemini.py 相同，用 LLM_PROVIDER 切換。

用地端模型時，問題與文件片段都不會離開自己的網路。
Ollama 的 /api/chat 是一行一個 JSON 的串流，標準函式庫就能處理，不必多裝一個 SDK。
"""

import http.client
import json
from collections.abc import Iterator, Mapping, Sequence, Set
from contextlib import contextmanager
from urllib import error, request

from sop_rag.adapters.llm import LlmError
from sop_rag.domain.tools import ModelTurn, TokenUsage, ToolCall, ToolOutcome, ToolSpec

HTTP_NOT_FOUND = 404
# 第一次呼叫要把幾 GB 的模型載入記憶體，沒有顯示卡時更久；逾時是「等下一段輸出」的上限
READ_TIMEOUT_SECONDS = 300
# 依片段回答要的是照文件講，不要發揮；溫度調低，同一題的工具選擇也比較穩定
TEMPERATURE = 0.1
# Ollama 預設的 context 很小（數千 token），超過的 prompt 會從前面默默截掉，系統提示就不見了；
# 六個切塊加工具規格與幾輪工具結果會超過，所以明確指定。8GB 顯示卡跑 7B 模型還放得下
CONTEXT_TOKENS = 8192
# 小模型偶爾會陷入重複輸出，不設上限就一直跑到逾時；正常的回答與工具呼叫遠低於這個數字
MAX_OUTPUT_TOKENS = 2048


def stream_answer(
    *,
    base_url: str,
    model: str,
    system: str,
    user_message: str,
    max_tokens: int = MAX_OUTPUT_TOKENS,
) -> Iterator[str | TokenUsage]:
    """碰到 max_tokens 會丟 LlmError（見 _chat）。

    小模型陷入重複輸出時，截斷的內容不能當成正常結果。
    """
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user_message}]
    for chunk in _chat(
        base_url=base_url, model=model, messages=messages, tools=(), max_tokens=max_tokens
    ):
        text = chunk.get("message", {}).get("content")
        if text:
            yield text
        if chunk.get("done"):
            yield _usage(chunk)


def start_chat(question: str) -> list[dict]:
    return [{"role": "user", "content": question}]


def stream_turn(
    *, base_url: str, model: str, system: str, tools: Sequence[ToolSpec], history: Sequence
) -> Iterator[str | ModelTurn]:
    """助理模式的一輪：送出這一輪的文字，最後送出要呼叫的工具。

    跟雲端兩家不同，這裡整輪收完才送文字：小模型偶爾會把工具呼叫寫成一般文字
    （例如少了開頭的 <tool_call>），Ollama 解析不出來。先收完才能判斷那段文字其實是工具呼叫，
    不會把一串 JSON 當成回答顯示給使用者。代價是助理模式用地端模型時，文字是一輪一輪出現。
    """
    messages = [{"role": "system", "content": system}, *history]
    texts: list[str] = []
    raw_calls: list[Mapping] = []
    usage = TokenUsage()
    for chunk in _chat(base_url=base_url, model=model, messages=messages, tools=tools):
        message = chunk.get("message", {})
        raw_calls.extend(message.get("tool_calls") or [])
        texts.append(message.get("content") or "")
        if chunk.get("done"):
            usage = _usage(chunk)
    text = "".join(texts)
    if not raw_calls:
        raw_calls = leaked_tool_calls(text, known={t.name for t in tools})
        text = "" if raw_calls else text
    if text:
        yield text
    calls = tuple(
        # Ollama 不給呼叫編號，自己依順序編；回傳結果時靠工具名稱與順序對應
        ToolCall(
            id=f"call_{index}",
            name=raw["function"]["name"],
            arguments=_arguments(raw["function"].get("arguments")),
        )
        for index, raw in enumerate(raw_calls)
    )
    yield ModelTurn(
        tool_calls=calls,
        message={"role": "assistant", "content": text, "tool_calls": raw_calls},
        usage=usage,
    )


def extend_chat(*, history: Sequence, turn: ModelTurn, outcomes: Sequence[ToolOutcome]) -> list:
    # Ollama 的工具結果沒有 is_error 欄位，失敗只能寫在內容裡讓模型看得出來
    results = [
        {
            "role": "tool",
            "tool_name": outcome.call.name,
            "content": f"工具執行失敗：{outcome.content}" if outcome.is_error else outcome.content,
        }
        for outcome in outcomes
    ]
    return [*history, turn.message, *results]


def leaked_tool_calls(text: str, *, known: Set[str]) -> list[Mapping]:
    """從文字裡找出寫成 {"name": ..., "arguments": {...}} 的工具呼叫；工具名稱要是我們有的才算。"""
    decoder = json.JSONDecoder()
    candidates = (_decoded(decoder, text[start:]) for start, char in enumerate(text) if char == "{")
    return [
        {"function": {"name": c["name"], "arguments": c.get("arguments") or {}}}
        for c in candidates
        if isinstance(c, dict) and c.get("name") in known
    ]


def _usage(last_chunk: Mapping) -> TokenUsage:
    # 只有最後一段（done）帶用量；沒給的欄位維持 None
    return TokenUsage(
        input_tokens=last_chunk.get("prompt_eval_count"),
        output_tokens=last_chunk.get("eval_count"),
    )


def _decoded(decoder: json.JSONDecoder, text: str) -> object:
    try:
        return decoder.raw_decode(text)[0]
    except json.JSONDecodeError:
        return None


def _arguments(raw: object) -> Mapping[str, object]:
    # 多數模型給物件；少數會給 JSON 字串。解不出來就當成沒給引數，由工具的驗證回報錯誤
    if isinstance(raw, Mapping):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, Mapping) else {}
    return {}


def _chat(
    *,
    base_url: str,
    model: str,
    messages: Sequence[Mapping],
    tools: Sequence[ToolSpec],
    max_tokens: int = MAX_OUTPUT_TOKENS,
) -> Iterator[Mapping]:
    payload = {
        "model": model,
        "messages": list(messages),
        "stream": True,
        "options": {
            "temperature": TEMPERATURE,
            "num_ctx": CONTEXT_TOKENS,
            "num_predict": max_tokens,
        },
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": dict(t.input_schema),
                },
            }
            for t in tools
        ],
    }
    http_request = request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with (
        _translated_errors(base_url=base_url, model=model),
        request.urlopen(http_request, timeout=READ_TIMEOUT_SECONDS) as response,
    ):
        for line in response:
            if not line.strip():
                continue
            chunk = json.loads(line)
            if "error" in chunk:
                raise LlmError(f"Ollama 回報錯誤：{chunk['error']}")
            if chunk.get("done_reason") == "length":
                # 寫到一半被截斷的步驟看起來像完整的回答，不能當成正常結束
                raise LlmError("Ollama 的回答超過長度上限被截斷，請把問題問得具體一點再試")
            yield chunk


@contextmanager
def _translated_errors(*, base_url: str, model: str) -> Iterator[None]:
    try:
        yield
    except error.HTTPError as http_error:
        if http_error.code == HTTP_NOT_FOUND:
            raise LlmError(
                f"Ollama 沒有 {model} 這個模型，請先下載：ollama pull {model}"
            ) from http_error
        detail = http_error.read().decode(errors="replace")[:200]
        raise LlmError(f"Ollama 錯誤（HTTP {http_error.code}）：{detail}") from http_error
    except json.JSONDecodeError as format_error:
        raise LlmError("Ollama 的回應格式不正確（可能中途斷線）") from format_error
    except (http.client.HTTPException, ConnectionError) as dropped:
        raise LlmError("Ollama 回應到一半斷線了") from dropped
    except TimeoutError as timeout:
        # 連上了但等不到輸出：模型還在載入，或這台機器跑不動
        raise LlmError("Ollama 太久沒有回應，請稍後再試") from timeout
    except error.URLError as connection_error:
        raise LlmError(
            f"連不上 Ollama（{base_url}）：請確認已啟動，"
            "Docker 用 `docker compose --profile local-llm up -d`"
        ) from connection_error
