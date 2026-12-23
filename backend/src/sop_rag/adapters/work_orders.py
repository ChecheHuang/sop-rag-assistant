"""設備維修單與機台主檔的讀寫。"""

import psycopg
from psycopg import errors

from sop_rag.domain.work_orders import (
    UNRESOLVED_STATUSES,
    NewWorkOrder,
    WorkOrder,
    WorkOrderFilter,
)

COLUMNS = "order_no, machine_id, description, priority, status, created_at"
MAX_RESULTS = 20


class UnknownMachineError(LookupError):
    """機台主檔裡沒有這個編號。"""


def find(*, conn: psycopg.Connection, criteria: WorkOrderFilter) -> list[WorkOrder]:
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM work_orders"
        " WHERE (%(order_no)s::text IS NULL OR order_no = %(order_no)s)"
        "   AND (%(machine_id)s::text IS NULL OR machine_id = %(machine_id)s)"
        "   AND (%(statuses)s::text[] IS NULL OR status = ANY(%(statuses)s))"
        " ORDER BY id DESC LIMIT %(limit)s",
        {
            **vars(criteria),
            "statuses": None if criteria.statuses is None else list(criteria.statuses),
            "limit": MAX_RESULTS,
        },
    ).fetchall()
    return [WorkOrder(*row) for row in rows]


def find_unresolved(*, conn: psycopg.Connection, machine_id: str) -> list[WorkOrder]:
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM work_orders"
        " WHERE machine_id = %s AND status = ANY(%s) ORDER BY id DESC",
        (machine_id, list(UNRESOLVED_STATUSES)),
    ).fetchall()
    return [WorkOrder(*row) for row in rows]


def create(*, conn: psycopg.Connection, order: NewWorkOrder) -> WorkOrder:
    try:
        # 巢狀交易（savepoint）：外鍵檢查失敗只回復這一筆，同一條連線後面還能繼續查詢
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO work_orders (machine_id, description, priority)"
                f" VALUES (%(machine_id)s, %(description)s, %(priority)s) RETURNING {COLUMNS}",
                vars(order),
            ).fetchone()
    except errors.ForeignKeyViolation as error:
        raise UnknownMachineError(order.machine_id) from error
    # 開單成立就立刻提交：模型接下來會告訴使用者單號，不能因為後面串流中斷而回復
    conn.commit()
    return WorkOrder(*row)


def machine_ids(conn: psycopg.Connection) -> list[str]:
    return [row[0] for row in conn.execute("SELECT machine_id FROM machines ORDER BY machine_id")]
