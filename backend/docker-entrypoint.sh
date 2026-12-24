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
# --no-proxy-headers：request.client 保持是連線的對方（Nginx）。X-Forwarded-For 由登入限流自己判斷
# （domain/login_rate_limit.py）：uvicorn 從右往左跳過所有信任的位址，使用者本身在信任網段時
# （例如 Docker Desktop 的閘道）會一路採信到他自己偽造的那個
exec uvicorn sop_rag.api.main:app --host 0.0.0.0 --port 8080 --no-proxy-headers
