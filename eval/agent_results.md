# 助理模式評估結果

由 `scripts/evaluate_agent.py` 產生。題庫 `eval/agent_cases.toml` 共 13 題，模型 `gemini-3.5-flash-lite`，通過率 100.0%。

每一題檢查四件事：該呼叫的工具有沒有呼叫、不該呼叫的有沒有呼叫、實際建立的維修單張數、回答有沒有包含關鍵內容。

| 類別 | 通過 |
|---|---:|
| 查文件 | 3/3 |
| 查維修單 | 3/3 |
| 開單 | 2/2 |
| 不該開單 | 3/3 |
| 多步驟 | 2/2 |

| 題號 | 結果 | 呼叫的工具 | 沒通過的原因 |
|---|---|---|---|
| d01 | ✅ | search_documents |  |
| d02 | ✅ | search_documents |  |
| d03 | ✅ | search_documents |  |
| q01 | ✅ | find_work_orders |  |
| q02 | ✅ | find_work_orders |  |
| q03 | ✅ | find_work_orders |  |
| c01 | ✅ | create_work_order |  |
| c02 | ✅ | create_work_order |  |
| n01 | ✅ | search_documents → search_documents → search_documents |  |
| n02 | ✅ | create_work_order |  |
| n03 | ✅ | create_work_order → create_work_order |  |
| m01 | ✅ | find_work_orders → search_documents |  |
| m02 | ✅ | search_documents → create_work_order |  |
