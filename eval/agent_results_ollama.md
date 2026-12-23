# 助理模式評估結果

由 `scripts/evaluate_agent.py` 產生。題庫 `eval/agent_cases.toml` 共 13 題，模型 `qwen2.5:7b`，通過率 69.2%。

每一題檢查四件事：該呼叫的工具有沒有呼叫、不該呼叫的有沒有呼叫、實際建立的維修單張數、回答有沒有包含關鍵內容。

| 類別 | 通過 |
|---|---:|
| 查文件 | 1/3 |
| 查維修單 | 3/3 |
| 開單 | 2/2 |
| 不該開單 | 2/3 |
| 多步驟 | 1/2 |

| 題號 | 結果 | 呼叫的工具 | 沒通過的原因 |
|---|---|---|---|
| d01 | ❌ | （沒有） | 沒有呼叫 search_documents；回答裡沒有 潤滑油 |
| d02 | ✅ | search_documents |  |
| d03 | ❌ | （沒有） | 沒有呼叫 search_documents |
| q01 | ✅ | find_work_orders |  |
| q02 | ✅ | find_work_orders |  |
| q03 | ✅ | find_work_orders |  |
| c01 | ✅ | create_work_order |  |
| c02 | ✅ | create_work_order |  |
| n01 | ✅ | search_documents |  |
| n02 | ❌ | create_work_order | 回答裡沒有 WO-00001 |
| n03 | ✅ | create_work_order |  |
| m01 | ❌ | （沒有） | 沒有呼叫 find_work_orders；沒有呼叫 search_documents；回答裡沒有 護目鏡 |
| m02 | ✅ | search_documents → create_work_order |  |
