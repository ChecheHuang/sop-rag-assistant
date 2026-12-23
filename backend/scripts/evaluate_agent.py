"""助理模式評估：實際讓 LLM 跑每一題，檢查工具選擇與有沒有不該開單卻開單。

結果預設寫到 eval/agent_results.md；比較不同模型時用 --output 各寫一份。

    uv run python scripts/evaluate_agent.py     # 需要 API 金鑰；Claude 會產生費用
    # 地端模型另寫一份，不蓋掉上面那份
    LLM_PROVIDER=ollama uv run python scripts/evaluate_agent.py \
        --output ../eval/agent_results_ollama.md

題目會真的建立維修單，每一題結束就刪掉，不影響下一題，也不留在資料庫。
跑之前要先匯入 samples/（`uv run python scripts/evaluate.py` 會匯入）。
"""

import argparse
import os
import sys
import time
import tomllib
from collections.abc import Sequence
from functools import partial
from pathlib import Path

import psycopg

from sop_rag.adapters import db, embedding
from sop_rag.adapters.llm import LlmError, LlmRateLimitError
from sop_rag.config import get_settings
from sop_rag.domain.agent_evaluation import (
    AgentCase,
    AgentRun,
    failures,
    parse_agent_cases,
    pass_rate,
)
from sop_rag.services.agent import AgentChat, AgentToolStep, build_agent_chat, run_agent
from sop_rag.services.answering import AnswerDelta
from sop_rag.services.generation import model_name
from sop_rag.services.tools import ToolExecutor, build_executor

ROOT = Path(__file__).resolve().parents[2]
CASES_FILE = ROOT / "eval" / "agent_cases.toml"
RESULTS_FILE = ROOT / "eval" / "agent_results.md"
RATE_LIMIT_WAIT_SECONDS = 60
RATE_LIMIT_RETRIES = 3


def last_order_id(conn: psycopg.Connection) -> int:
    return conn.execute("SELECT coalesce(max(id), 0) FROM work_orders").fetchone()[0]


def run_case(
    *, conn: psycopg.Connection, case: AgentCase, chat: AgentChat, execute: ToolExecutor
) -> AgentRun | str:
    """跑一題；模型出錯時回傳錯誤訊息。不管結果如何都把這一題建立的維修單刪掉。"""
    before = last_order_id(conn)
    try:
        events = _ask(case=case, chat=chat, execute=execute, attempts_left=RATE_LIMIT_RETRIES)
    except LlmError as error:
        return str(error)
    finally:
        created = conn.execute("DELETE FROM work_orders WHERE id > %s", (before,)).rowcount
        conn.commit()
    return AgentRun(
        tools_called=tuple(e.call.name for e in events if isinstance(e, AgentToolStep)),
        answer="".join(e.text for e in events if isinstance(e, AnswerDelta)),
        orders_created=created,
    )


def _ask(*, case: AgentCase, chat: AgentChat, execute: ToolExecutor, attempts_left: int) -> list:
    try:
        return list(run_agent(question=case.question, chat=chat, execute=execute))
    except LlmRateLimitError:
        if attempts_left == 0:
            raise
        print(f"{case.id}：超過頻率限制，{RATE_LIMIT_WAIT_SECONDS} 秒後重試", file=sys.stderr)
        time.sleep(RATE_LIMIT_WAIT_SECONDS)
        return _ask(case=case, chat=chat, execute=execute, attempts_left=attempts_left - 1)


def report(*, results: Sequence[tuple[AgentCase, AgentRun | str, list[str]]], model: str) -> str:
    categories = list(dict.fromkeys(case.category for case, _, _ in results))

    def category_row(category: str) -> str:
        failed = [f for case, _, f in results if case.category == category]
        return f"| {category} | {sum(not f for f in failed)}/{len(failed)} |"

    def detail_row(case: AgentCase, run: AgentRun | str, failed: list[str]) -> str:
        tools = "模型出錯" if isinstance(run, str) else " → ".join(run.tools_called) or "（沒有）"
        return f"| {case.id} | {'✅' if not failed else '❌'} | {tools} | {'；'.join(failed)} |"

    return "\n".join(
        [
            "# 助理模式評估結果",
            "",
            "由 `scripts/evaluate_agent.py` 產生。"
            f"題庫 `eval/agent_cases.toml` 共 {len(results)} 題，模型 `{model}`，"
            f"通過率 {pass_rate([f for _, _, f in results]) * 100:.1f}%。",
            "",
            "每一題檢查四件事：該呼叫的工具有沒有呼叫、不該呼叫的有沒有呼叫、"
            "實際建立的維修單張數、回答有沒有包含關鍵內容。",
            "",
            "| 類別 | 通過 |",
            "|---|---:|",
            *(category_row(c) for c in categories),
            "",
            "| 題號 | 結果 | 呼叫的工具 | 沒通過的原因 |",
            "|---|---|---|---|",
            *(detail_row(*result) for result in results),
            "",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=RESULTS_FILE, help="結果檔的路徑")
    results_file = parser.parse_args().output
    settings = get_settings()
    cases = parse_agent_cases(tomllib.loads(CASES_FILE.read_text(encoding="utf-8")))
    embed = partial(embedding.embed_texts, model_name=settings.embedding_model)
    chat = build_agent_chat(settings)

    with db.connect(settings.database_url) as conn:
        execute = build_executor(
            conn=conn,
            embed=lambda texts: embed(texts=texts),
            top_k=settings.retrieval_top_k,
            min_score=settings.min_relevance_score,
        )
        runs = [
            (case, run_case(conn=conn, case=case, chat=chat, execute=execute)) for case in cases
        ]

    results = [
        (case, run, [run] if isinstance(run, str) else failures(case=case, run=run))
        for case, run in runs
    ]
    text = report(results=results, model=model_name(settings))
    results_file.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    print(f"已寫入 {os.path.realpath(results_file)}", file=sys.stderr)


if __name__ == "__main__":
    main()
