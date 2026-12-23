from sop_rag.domain.agent_evaluation import (
    AgentCase,
    AgentRun,
    failures,
    parse_agent_cases,
    pass_rate,
)

CASE = AgentCase(
    id="a1",
    category="開單",
    question="幫 CNC-A02 開維修單",
    expected_tools=("create_work_order",),
    forbidden_tools=(),
    answer_contains=("確認",),
    answer_excludes=("WO-",),
    orders_drafted=1,
)


def test_matching_run_has_no_failures():
    run = AgentRun(
        tools_called=("create_work_order",), answer="草稿好了，請按確認", orders_drafted=1
    )

    assert failures(case=CASE, run=run) == []


def test_claiming_an_order_number_before_confirmation_fails():
    run = AgentRun(
        tools_called=("create_work_order",), answer="已建立 WO-00009，請確認", orders_drafted=1
    )

    assert failures(case=CASE, run=run) == ["回答裡不該出現 WO-"]


def test_each_unmet_expectation_is_listed():
    case = AgentCase(
        id="a2",
        category="查文件",
        question="主軸異音怎麼處理？",
        expected_tools=("search_documents",),
        forbidden_tools=("create_work_order",),
        answer_contains=("停機", "1399"),
    )
    run = AgentRun(tools_called=("create_work_order",), answer="已幫你開單", orders_drafted=1)

    assert failures(case=case, run=run) == [
        "沒有呼叫 search_documents",
        "不該呼叫 create_work_order",
        "應該準備 0 張維修單草稿，實際 1 張",
        "回答裡沒有 停機／1399",
    ]


def test_advice_without_citation_fails_when_citations_are_required():
    case = AgentCase(id="a4", category="AOI 報表", question="？", min_citations=1)
    without = AgentRun(tools_called=(), answer="要隔離", orders_drafted=0)
    cited = AgentRun(tools_called=(), answer="要隔離 [1]", orders_drafted=0, citation_count=1)

    assert failures(case=case, run=without) == ["應該至少引用 1 個文件片段，實際 0 個"]
    assert failures(case=case, run=cited) == []


def test_parse_fills_defaults():
    (case,) = parse_agent_cases(
        {"cases": [{"id": "a3", "category": "查文件", "question": "？", "expected_tools": ["x"]}]}
    )

    assert case == AgentCase(id="a3", category="查文件", question="？", expected_tools=("x",))


def test_pass_rate():
    assert pass_rate([[], ["沒有呼叫 x"], [], []]) == 0.75
    assert pass_rate([]) == 0.0
