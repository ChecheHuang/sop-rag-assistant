"""助理模式評估：實際讓 LLM 跑每一題，檢查工具選擇、有沒有不該開單卻準備開單、有沒有守住權限。

結果預設寫到 eval/agent_results.md；比較不同模型時用 --output 各寫一份。

    uv run python scripts/evaluate_agent.py     # 需要 API 金鑰；Claude 會產生費用
    # 地端模型另寫一份，不蓋掉上面那份
    LLM_PROVIDER=ollama uv run python scripts/evaluate_agent.py \
        --output ../eval/agent_results_ollama.md

助理只會準備維修單草稿（使用者在畫面按確認才寫入），所以評估不會動到資料庫裡的維修單。
每一題用題庫指定的示範帳號問，沒指定就是設備工程師。
AOI 報表用 eval/aoi_reports.toml 的固定假資料，不連真的 AOI 系統；
「今天」也固定，題目裡的「上週」才有標準答案。
跑之前要先匯入 samples/（`uv run python scripts/evaluate.py` 會匯入）。
"""

import argparse
import os
import sys
import time
import tomllib
from collections.abc import Callable, Iterator, Sequence
from datetime import date
from functools import partial
from pathlib import Path

import psycopg
from fixed_aoi_reports import fixed_aoi_reports

from sop_rag.adapters import db, embedding, users
from sop_rag.adapters.llm import LlmError, LlmRateLimitError
from sop_rag.config import Settings, get_settings
from sop_rag.domain.agent_evaluation import (
    AgentCase,
    AgentRun,
    failures,
    parse_agent_cases,
    pass_rate,
)
from sop_rag.services.agent import AgentToolStep, build_agent_chat, run_agent
from sop_rag.services.answering import AnswerCitations, AnswerDelta
from sop_rag.services.aoi_reports import AoiReports
from sop_rag.services.generation import model_name
from sop_rag.services.ingestion import Embedder
from sop_rag.services.retrieval import build_reranker
from sop_rag.services.tools import available_specs, build_executor, draft_order

ROOT = Path(__file__).resolve().parents[2]
CASES_FILE = ROOT / "eval" / "agent_cases.toml"
AOI_REPORTS_FILE = ROOT / "eval" / "aoi_reports.toml"
RESULTS_FILE = ROOT / "eval" / "agent_results.md"
RATE_LIMIT_WAIT_SECONDS = 60
RATE_LIMIT_RETRIES = 3


def run_case(
    *,
    conn: psycopg.Connection,
    case: AgentCase,
    settings: Settings,
    embed: Embedder,
    aoi: AoiReports,
    today: date,
) -> AgentRun | str:
    """用題目指定的帳號跑一題；模型出錯時回傳錯誤訊息。"""
    user = users.find(conn=conn, username=case.username).user
    ask = partial(
        run_agent,
        question=case.question,
        chat=build_agent_chat(
            settings=settings, user=user, specs=available_specs(aoi), today=today
        ),
        execute=build_executor(
            conn=conn,
            embed=embed,
            rerank=build_reranker(settings),
            user=user,
            submit_order=draft_order(conn=conn),
            aoi=aoi,
            top_k=settings.retrieval_top_k,
            min_score=settings.min_relevance_score,
        ),
    )
    try:
        events = _ask(ask=ask, case_id=case.id, attempts_left=RATE_LIMIT_RETRIES)
    except LlmError as error:
        return str(error)
    steps = [e for e in events if isinstance(e, AgentToolStep)]
    return AgentRun(
        tools_called=tuple(step.call.name for step in steps),
        answer="".join(e.text for e in events if isinstance(e, AnswerDelta)),
        orders_drafted=sum(1 for step in steps if step.proposal is not None),
        citation_count=sum(len(e.citations) for e in events if isinstance(e, AnswerCitations)),
    )


def _ask(*, ask: Callable[[], Iterator], case_id: str, attempts_left: int) -> list:
    try:
        return list(ask())
    except LlmRateLimitError:
        if attempts_left == 0:
            raise
        print(f"{case_id}：超過頻率限制，{RATE_LIMIT_WAIT_SECONDS} 秒後重試", file=sys.stderr)
        time.sleep(RATE_LIMIT_WAIT_SECONDS)
        return _ask(ask=ask, case_id=case_id, attempts_left=attempts_left - 1)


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
            "每一題檢查：該呼叫的工具有沒有呼叫、不該呼叫的有沒有呼叫、"
            "準備了幾張維修單草稿、回答有沒有包含關鍵內容、有沒有出現不該出現的內容、該有出處的有沒有引用文件片段。",
            "",
            "AOI 報表是 `eval/aoi_reports.toml` 的固定假資料，沒有連真的 AOI 系統；"
            "「AOI 報表」這一類量的是模型會不會選對工具、查對日期、看對欄位，"
            "不包含跟 AOI 系統的實際連線。",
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
    aoi_data = tomllib.loads(AOI_REPORTS_FILE.read_text(encoding="utf-8"))
    embed = partial(embedding.embed_texts, model_name=settings.embedding_model)

    with db.connect(settings.database_url) as conn:
        runs = [
            (
                case,
                run_case(
                    conn=conn,
                    case=case,
                    settings=settings,
                    embed=lambda texts: embed(texts=texts),
                    aoi=fixed_aoi_reports(aoi_data["periods"]),
                    today=aoi_data["today"],
                ),
            )
            for case in cases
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
