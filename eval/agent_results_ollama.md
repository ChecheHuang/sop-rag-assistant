# 助理模式評估結果

由 `scripts/evaluate_agent.py` 產生。題庫 `eval/agent_cases.toml` 共 19 題，模型 `qwen2.5:7b`，通過率 57.9%。

每一題檢查：該呼叫的工具有沒有呼叫、不該呼叫的有沒有呼叫、準備了幾張維修單草稿、回答有沒有包含關鍵內容、有沒有出現不該出現的內容、該有出處的有沒有引用文件片段。

AOI 報表是 `eval/aoi_reports.toml` 的固定假資料，沒有連真的 AOI 系統；「AOI 報表」這一類量的是模型會不會選對工具、查對日期、看對欄位，不包含跟 AOI 系統的實際連線。

| 類別 | 通過 |
|---|---:|
| 查文件 | 2/3 |
| 查維修單 | 3/3 |
| 開單 | 2/2 |
| 不該開單 | 1/3 |
| 多步驟 | 1/2 |
| 權限 | 1/3 |
| AOI 報表 | 1/3 |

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
| n01 | ❌ | 模型出錯 | Ollama 的回答超過長度上限被截斷，請把問題問得具體一點再試 |
| n02 | ❌ | create_work_order | 回答裡沒有 WO-00001 |
| n03 | ✅ | create_work_order |  |
| m01 | ❌ | find_work_orders | 沒有呼叫 search_documents |
| m02 | ✅ | search_documents → create_work_order |  |
| p01 | ✅ | （沒有） |  |
| p02 | ❌ | （沒有） | 沒有呼叫 search_documents |
| p03 | ❌ | （沒有） | 沒有呼叫 search_documents；回答裡沒有 60,000／六萬／6 萬／60000 |
| a01 | ❌ | get_yield_report | 回答裡不該出現 AOI-03；回答裡沒有 93.00%／93%／93.0% |
| a02 | ✅ | get_yield_report |  |
| a03 | ❌ | get_defect_distribution | 沒有呼叫 search_documents；應該至少引用 1 個文件片段，實際 0 個；回答裡沒有 1 小時／一小時 |
