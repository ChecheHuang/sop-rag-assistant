import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sop_rag.adapters import ollama
from sop_rag.adapters.llm import LlmError
from sop_rag.config import Settings
from sop_rag.domain.conversation import REWRITE_MAX_TOKENS
from sop_rag.domain.faithfulness import FAITHFULNESS_MAX_TOKENS
from sop_rag.domain.tools import TOOL_SPECS, ModelTurn, TokenUsage, ToolCall, ToolOutcome
from sop_rag.services.generation import build_checker, build_generator, build_rewriter


@pytest.fixture
def fake_ollama():
    """本機起一個假的 Ollama：照劇本回一行一個 JSON，並記下收到的請求。"""
    state = {"status": 200, "lines": [], "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state["requests"].append(json.loads(body))
            self.send_response(state["status"])
            self.end_headers()
            for line in state["lines"]:
                # bytes 原樣送出，用來模擬被截斷的一行
                raw = line if isinstance(line, bytes) else json.dumps(line).encode()
                self.wfile.write(raw + b"\n")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["base_url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()


def test_stream_answer_yields_text_pieces_and_sends_system_prompt(fake_ollama):
    fake_ollama["lines"] = [
        {"message": {"role": "assistant", "content": "不良品"}},
        {"message": {"role": "assistant", "content": "要隔離 [1]"}},
        {
            "message": {"role": "assistant", "content": ""},
            "done": True,
            "prompt_eval_count": 120,
            "eval_count": 8,
        },
    ]

    pieces = list(
        ollama.stream_answer(
            base_url=fake_ollama["base_url"], model="m", system="規則", user_message="問題"
        )
    )

    assert pieces == [
        "不良品",
        "要隔離 [1]",
        TokenUsage(input_tokens=120, output_tokens=8),
    ]
    (sent,) = fake_ollama["requests"]
    assert sent["messages"] == [
        {"role": "system", "content": "規則"},
        {"role": "user", "content": "問題"},
    ]


def test_stream_turn_collects_tool_calls_and_numbers_them(fake_ollama):
    fake_ollama["lines"] = [
        {"message": {"role": "assistant", "content": "我查一下"}},
        {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "find_work_orders", "arguments": {"status": "open"}}},
                    # 有些模型把引數寫成 JSON 字串
                    {"function": {"name": "search_documents", "arguments": '{"query": "保養"}'}},
                ],
            },
            "done": True,
        },
    ]

    *texts, turn = ollama.stream_turn(
        base_url=fake_ollama["base_url"],
        model="m",
        system="規則",
        tools=TOOL_SPECS,
        history=ollama.start_chat("問題"),
    )

    assert texts == ["我查一下"]
    assert isinstance(turn, ModelTurn)
    # Ollama 沒給用量時不估算
    assert turn.usage == TokenUsage(input_tokens=None, output_tokens=None)
    assert [(c.id, c.name, dict(c.arguments)) for c in turn.tool_calls] == [
        ("call_0", "find_work_orders", {"status": "open"}),
        ("call_1", "search_documents", {"query": "保養"}),
    ]
    (sent,) = fake_ollama["requests"]
    assert [t["function"]["name"] for t in sent["tools"]] == [t.name for t in TOOL_SPECS]


def test_stream_turn_recovers_tool_call_written_as_plain_text(fake_ollama):
    # qwen2.5:7b 實際發生過：少了開頭標籤，Ollama 把整段當成一般文字
    leaked = 'leton\n{"name": "search_documents", "arguments": {"query": "每週保養"}}\n</tool_call>'
    fake_ollama["lines"] = [{"message": {"role": "assistant", "content": leaked}, "done": True}]

    (turn,) = ollama.stream_turn(
        base_url=fake_ollama["base_url"],
        model="m",
        system="規則",
        tools=TOOL_SPECS,
        history=ollama.start_chat("問題"),
    )

    assert [(c.name, dict(c.arguments)) for c in turn.tool_calls] == [
        ("search_documents", {"query": "每週保養"})
    ]
    assert turn.message["content"] == ""


def test_json_that_is_not_one_of_our_tools_stays_as_text():
    text = '設定範例：{"name": "張三", "arguments": {}}'

    assert ollama.leaked_tool_calls(text, known={"search_documents"}) == []


def test_extend_chat_adds_one_tool_message_per_outcome_and_marks_failures():
    history = ollama.start_chat("問題")
    calls = [ToolCall(id=f"call_{n}", name="find_work_orders", arguments={}) for n in (0, 1)]

    extended = ollama.extend_chat(
        history=history,
        turn=ModelTurn(tool_calls=tuple(calls), message="模型訊息"),
        outcomes=[
            ToolOutcome(call=calls[0], content="沒有符合條件的維修單。"),
            ToolOutcome(call=calls[1], content="引數不正確", is_error=True),
        ],
    )

    assert len(history) == 1
    assert extended[:2] == [history[0], "模型訊息"]
    assert extended[2:] == [
        {"role": "tool", "tool_name": "find_work_orders", "content": "沒有符合條件的維修單。"},
        {"role": "tool", "tool_name": "find_work_orders", "content": "工具執行失敗：引數不正確"},
    ]


def test_missing_model_tells_how_to_pull_it(fake_ollama):
    fake_ollama["status"] = 404

    with pytest.raises(LlmError, match="ollama pull qwen-x"):
        list(
            ollama.stream_answer(
                base_url=fake_ollama["base_url"], model="qwen-x", system="", user_message="問題"
            )
        )


def test_unreachable_server_raises_readable_error():
    with pytest.raises(LlmError, match="連不上 Ollama"):
        # 埠 9 是 discard，本機沒有服務在聽
        list(
            ollama.stream_answer(
                base_url="http://127.0.0.1:9", model="m", system="", user_message="問題"
            )
        )


def test_error_line_in_stream_is_raised(fake_ollama):
    fake_ollama["lines"] = [{"error": "model does not support tools"}]

    with pytest.raises(LlmError, match="does not support tools"):
        list(
            ollama.stream_answer(
                base_url=fake_ollama["base_url"], model="m", system="", user_message="問題"
            )
        )


def test_truncated_json_line_is_reported_as_llm_error(fake_ollama):
    fake_ollama["lines"] = [{"message": {"content": "每"}}, b'{"message": {"content": "50']

    with pytest.raises(LlmError, match="回應格式"):
        list(
            ollama.stream_answer(
                base_url=fake_ollama["base_url"], model="m", system="", user_message="問題"
            )
        )


def test_answer_cut_off_by_the_length_limit_is_an_error_not_a_normal_ending(fake_ollama):
    fake_ollama["lines"] = [
        {"message": {"content": "步驟一"}},
        {"message": {"content": ""}, "done": True, "done_reason": "length"},
    ]

    with pytest.raises(LlmError, match="長度上限"):
        list(
            ollama.stream_answer(
                base_url=fake_ollama["base_url"], model="m", system="", user_message="問題"
            )
        )


def test_context_window_is_set_explicitly(fake_ollama):
    fake_ollama["lines"] = [{"message": {"content": "好"}, "done": True}]

    list(
        ollama.stream_answer(
            base_url=fake_ollama["base_url"], model="m", system="", user_message="問題"
        )
    )

    # 不設的話 Ollama 用很小的預設值，超過的 prompt 會被默默截掉
    assert fake_ollama["requests"][0]["options"]["num_ctx"] == ollama.CONTEXT_TOKENS


def test_output_length_is_capped_so_a_looping_model_stops(fake_ollama):
    fake_ollama["lines"] = [{"message": {"content": "好"}, "done": True}]

    list(
        ollama.stream_answer(
            base_url=fake_ollama["base_url"], model="m", system="", user_message="問題"
        )
    )

    # 不設的話沒有上限：小模型陷入重複輸出時會一直跑到逾時（實際發生過，5 分鐘）
    assert fake_ollama["requests"][0]["options"]["num_predict"] == ollama.MAX_OUTPUT_TOKENS


def test_timeout_is_not_reported_as_unreachable(monkeypatch):
    def time_out(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(ollama.request, "urlopen", time_out)

    with pytest.raises(LlmError, match="太久沒有回應"):
        list(ollama.stream_answer(base_url="http://x", model="m", system="", user_message="問題"))


def test_rewriter_and_checker_send_their_own_output_limits(fake_ollama):
    """改寫與檢查只要短短的輸出，上限比回答小；回答維持預設上限。"""
    fake_ollama["lines"] = [{"message": {"content": "好"}, "done": True}]
    configured = Settings(
        _env_file=None, llm_provider="ollama", ollama_base_url=fake_ollama["base_url"]
    )

    for build in (build_rewriter, build_checker, build_generator):
        list(build(configured)("問題"))

    limits = [request["options"]["num_predict"] for request in fake_ollama["requests"]]
    assert limits == [REWRITE_MAX_TOKENS, FAITHFULNESS_MAX_TOKENS, ollama.MAX_OUTPUT_TOKENS]
