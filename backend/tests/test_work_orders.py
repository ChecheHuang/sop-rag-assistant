from datetime import UTC, datetime

import pytest

from sop_rag.domain.work_orders import (
    InvalidWorkOrderError,
    WorkOrder,
    describe_work_order,
    new_work_order,
    work_order_filter,
)


def test_new_work_order_normalizes_machine_id_and_trims_description():
    order = new_work_order(machine_id=" cnc-a01 ", description="  主軸有異音  ")

    assert (order.machine_id, order.description, order.priority) == (
        "CNC-A01",
        "主軸有異音",
        "normal",
    )


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"machine_id": "一號機", "description": "主軸有異音"}, "machine_id"),
        ({"machine_id": None, "description": "主軸有異音"}, "machine_id"),
        ({"machine_id": "CNC-A01", "description": "壞了"}, "description"),
        ({"machine_id": "CNC-A01", "description": 123}, "description"),
        ({"machine_id": "CNC-A01", "description": "字" * 501}, "description"),
        ({"machine_id": "CNC-A01", "description": "主軸有異音", "priority": "超急"}, "priority"),
    ],
)
def test_new_work_order_rejects_invalid_arguments(arguments, message):
    with pytest.raises(InvalidWorkOrderError, match=message):
        new_work_order(**arguments)


def test_filter_allows_no_conditions():
    criteria = work_order_filter()

    assert (criteria.order_no, criteria.machine_id, criteria.statuses) == (None, None, None)


def test_filter_expands_unresolved_to_open_and_in_progress():
    assert work_order_filter(status="unresolved").statuses == ("open", "in_progress")
    assert work_order_filter(status="done").statuses == ("done",)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"order_no": "12"}, "order_no"),
        ({"machine_id": "'; DROP TABLE work_orders; --"}, "machine_id"),
        ({"status": "closed"}, "status"),
    ],
)
def test_filter_rejects_invalid_conditions(arguments, message):
    with pytest.raises(InvalidWorkOrderError, match=message):
        work_order_filter(**arguments)


def test_describe_work_order_uses_readable_labels():
    order = WorkOrder(
        order_no="WO-00007",
        machine_id="PRS-C12",
        description="離合器異音",
        priority="urgent",
        status="in_progress",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        created_by="engineer",
    )

    assert describe_work_order(order) == (
        "WO-00007｜機台 PRS-C12｜處理中｜緊急｜2026-12-01 建立｜離合器異音"
    )
