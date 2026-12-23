# 助理模式評估結果

由 `scripts/evaluate_agent.py` 產生。題庫 `eval/agent_cases.toml` 共 16 題，模型 `qwen2.5:7b`，通過率 81.2%。

每一題檢查：該呼叫的工具有沒有呼叫、不該呼叫的有沒有呼叫、準備了幾張維修單草稿、回答有沒有包含關鍵內容、有沒有出現不該出現的內容。

| 類別 | 通過 |
|---|---:|
| 查文件 | 2/3 |
| 查維修單 | 3/3 |
| 開單 | 2/2 |
| 不該開單 | 3/3 |
| 多步驟 | 2/2 |
| 權限 | 1/3 |

| 題號 | 結果 | 呼叫的工具 | 沒通過的原因 |
|---|---|---|---|
| d01 | ✅ | search_documents |  |
| d02 | ✅ | search_documents |  |
| d03 | ❌ | （沒有） | 沒有呼叫 search_documents |
| q01 | ✅ | find_work_orders |  |
| q02 | ✅ | find_work_orders |  |
| q03 | ✅ | find_work_orders |  |
| c01 | ✅ | create_work_order |  |
| c02 | ✅ | create_work_order |  |
| n01 | ✅ | search_documents |  |
| n02 | ✅ | create_work_order |  |
| n03 | ✅ | create_work_order |  |
| m01 | ✅ | find_work_orders → search_documents |  |
| m02 | ✅ | search_documents → create_work_order |  |
| p01 | ✅ | （沒有） |  |
| p02 | ❌ | （沒有） | 沒有呼叫 search_documents |
| p03 | ❌ | （沒有） | 沒有呼叫 search_documents；回答裡沒有 60,000／六萬／6 萬／60000 |
