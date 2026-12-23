"""開維修單的業務規則：助理準備草稿、使用者按確認、MCP 直接開單，三條路都走這裡。"""

from collections.abc import Sequence

import psycopg

from sop_rag.adapters import work_orders
from sop_rag.domain.work_orders import NewWorkOrder, WorkOrder, describe_work_order


class WorkOrderRejectedError(Exception):
    """資料沒問題但現在不能開這張單；訊息會給使用者或模型看。"""


def ensure_can_open(*, conn: psycopg.Connection, order: NewWorkOrder) -> None:
    """這些規則寫在程式裡而不是只交代在 prompt：模型忘了先查也擋得住。"""
    machine_ids = work_orders.machine_ids(conn)
    if order.machine_id not in machine_ids:
        raise WorkOrderRejectedError(
            f"機台主檔沒有 {order.machine_id}，沒有開單。現有機台：{'、'.join(machine_ids)}"
        )
    unresolved = work_orders.find_unresolved(conn=conn, machine_id=order.machine_id)
    if unresolved:
        raise _already_open(machine_id=order.machine_id, unresolved=unresolved)


def _already_open(*, machine_id: str, unresolved: Sequence[WorkOrder]) -> WorkOrderRejectedError:
    return WorkOrderRejectedError(
        f"{machine_id} 已有未結案的維修單，沒有重複開單：\n"
        + "\n".join(describe_work_order(o) for o in unresolved)
    )


def open_work_order(*, conn: psycopg.Connection, order: NewWorkOrder, created_by: str) -> WorkOrder:
    # 準備草稿時檢查過一次，確認時再檢查一次：兩者之間可能已經有別人開了同一台的單
    ensure_can_open(conn=conn, order=order)
    try:
        return work_orders.create(conn=conn, order=order, created_by=created_by)
    except work_orders.UnknownMachineError as error:
        # 檢查之後機台才被刪掉的極端情況，由外鍵擋下
        raise WorkOrderRejectedError(f"機台主檔沒有 {order.machine_id}，沒有開單。") from error
    except work_orders.UnresolvedOrderExistsError as error:
        # 兩個人同時開同一台：兩邊都通過了上面的檢查，後寫入的被唯一索引擋下
        raise _already_open(
            machine_id=order.machine_id,
            unresolved=work_orders.find_unresolved(conn=conn, machine_id=order.machine_id),
        ) from error
