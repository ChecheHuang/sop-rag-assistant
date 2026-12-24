#!/bin/sh
set -e
# 先把 bge-m3（約 2GB）下載到 volume 再啟動 API：第一次啟動會等比較久，
# 但之後的請求不會卡在下載上；已下載過的會直接略過
python -c "
from huggingface_hub import snapshot_download
from sop_rag.config import get_settings
snapshot_download(get_settings().embedding_model)
"
# 資料庫還沒有文件時匯入預設資料（samples/ 與 library/，由 compose 掛進來）
python -m sop_rag.seed
# --no-proxy-headers 是保險：uvicorn 預設只相信 127.0.0.1（或 FORWARDED_ALLOW_IPS）送來的 X-Forwarded-For，
# Nginx 不是 127.0.0.1，本來就不會被採信。明確關掉，request.client 一定是連線的對方，
# 來源 IP 只由登入限流自己判斷（domain/login_rate_limit.py），不會因為有人設了 FORWARDED_ALLOW_IPS 就改變
exec uvicorn sop_rag.api.main:app --host 0.0.0.0 --port 8080 --no-proxy-headers
