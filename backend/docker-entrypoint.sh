#!/bin/sh
set -e
# 先把 bge-m3（約 2GB）下載到 volume 再啟動 API：第一次啟動會等比較久，
# 但之後的請求不會卡在下載上；已下載過的會直接略過
python -c "
from huggingface_hub import snapshot_download
from sop_rag.config import get_settings
snapshot_download(get_settings().embedding_model)
"
exec uvicorn sop_rag.api.main:app --host 0.0.0.0 --port 8080
