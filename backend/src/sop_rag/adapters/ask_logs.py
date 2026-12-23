"""問答紀錄的讀寫。"""

from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from sop_rag.domain.ask_log import AskContext, AskLog, FaithfulnessLog, ToolUse

CONTEXT_COLUMNS = "asked_at, username, role, mode, provider, model, question"
RESULT_COLUMNS = (
    "status, error, total_ms, first_text_ms, llm_calls, tools, input_tokens, output_tokens,"
    " rewritten_question, faithfulness"
)


def insert(*, conn: psycopg.Connection, log: AskLog) -> None:
    conn.execute(
        f"INSERT INTO ask_logs ({CONTEXT_COLUMNS}, {RESULT_COLUMNS})"
        " VALUES (%(asked_at)s, %(username)s, %(role)s, %(mode)s, %(provider)s, %(model)s,"
        " %(question)s, %(status)s, %(error)s, %(total_ms)s, %(first_text_ms)s, %(llm_calls)s,"
        " %(tools)s, %(input_tokens)s, %(output_tokens)s, %(rewritten_question)s,"
        " %(faithfulness)s)",
        {
            **vars(log.context),
            **vars(log),
            "tools": Jsonb([vars(tool) for tool in log.tools]),
            "faithfulness": Jsonb(vars(log.faithfulness)) if log.faithfulness else None,
        },
    )


def find_page(*, conn: psycopg.Connection, limit: int, offset: int) -> list[AskLog]:
    rows = conn.execute(
        f"SELECT {CONTEXT_COLUMNS}, {RESULT_COLUMNS} FROM ask_logs"
        " ORDER BY asked_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()
    return [_ask_log(row) for row in rows]


def find_since(*, conn: psycopg.Connection, since: datetime) -> list[AskLog]:
    rows = conn.execute(
        f"SELECT {CONTEXT_COLUMNS}, {RESULT_COLUMNS} FROM ask_logs WHERE asked_at >= %s",
        (since,),
    ).fetchall()
    return [_ask_log(row) for row in rows]


def count(conn: psycopg.Connection) -> int:
    return conn.execute("SELECT count(*) FROM ask_logs").fetchone()[0]


def _ask_log(row: tuple) -> AskLog:
    context_size = len(CONTEXT_COLUMNS.split(", "))
    status, error, total_ms, first_text_ms, llm_calls, tools, *tokens = row[context_size:]
    input_tokens, output_tokens, rewritten_question, faithfulness = tokens
    return AskLog(
        context=AskContext(*row[:context_size]),
        status=status,
        error=error,
        total_ms=total_ms,
        first_text_ms=first_text_ms,
        llm_calls=llm_calls,
        tools=tuple(ToolUse(**tool) for tool in tools),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        rewritten_question=rewritten_question,
        faithfulness=FaithfulnessLog(**faithfulness) if faithfulness else None,
    )
