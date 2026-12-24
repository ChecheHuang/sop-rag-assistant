from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from sop_rag.domain.login_rate_limit import parse_networks


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 預設值對應 docker-compose.yml 的本機開發資料庫。寫 127.0.0.1 不寫 localhost：
    # Windows 會先試 IPv6 的 ::1，Docker 沒接 IPv6 時每次連線要等約 20 秒逾時才改走 IPv4
    database_url: str = "postgresql://sop_rag:sop_rag@127.0.0.1:5432/sop_rag"
    embedding_model: str = "BAAI/bge-m3"
    max_upload_bytes: int = 20 * 1024 * 1024

    # 回答問題用哪家 LLM；gemini 有免費額度，方便沒有 Claude 金鑰時試用；
    # ollama 是地端模型，問題與文件片段都不離開自己的網路
    llm_provider: Literal["claude", "gemini", "ollama"] = "claude"
    # None 時由 Anthropic SDK 自己找 ANTHROPIC_API_KEY 環境變數
    anthropic_api_key: str | None = None
    # 預設 Haiku（便宜、快）；要更好的回答品質改成 claude-sonnet-5-5
    llm_model: str = "claude-haiku-5-5"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    ollama_base_url: str = "http://127.0.0.1:11434"
    # 要選支援工具呼叫的模型，助理模式才能用
    ollama_model: str = "qwen2.5:7b"
    retrieval_top_k: int = 6
    # 低於這個 cosine 相似度的切塊視為不相關。實測範例文件：相關問題最高分 0.56～0.76，
    # 無關問題 0.44～0.62，兩者重疊，門檻只能濾掉明顯無關的；其餘靠 prompt 要求模型回「找不到」
    min_relevance_score: float = 0.50

    # 重排序模型（例如 BAAI/bge-reranker-v2-m3）；空的代表不重排序。
    # 預設不開：v2-m3 在 CPU 上每題約 16 秒（Recall@1 85.5% → 92.7%），見 eval/results.md
    reranker_model: str = ""

    # 簽登入 token 的金鑰；空的代表每次啟動隨機產生一把（重啟後要重新登入）
    auth_secret: str = ""
    auth_token_minutes: int = 8 * 60
    # Microsoft Entra ID 單一登入；兩個都空的代表不啟用（登入畫面不出現按鈕，/auth/entra 回 404）
    entra_client_id: str = ""
    # 目錄（租用戶）識別碼（GUID）；organizations 是多租用戶（所有人都只會是一般同仁）
    entra_tenant_id: str = ""
    # organizations 時允許登入的租用戶 ID，逗號分隔；不設就拒絕啟動
    # （不設＝任何人自建一個租用戶就能登入）
    entra_allowed_tenants: str = ""
    # 額外的角色對照，例如「SOP.Reviewer=engineer,oid:<使用者物件 ID>=admin」；
    # 預設已有 SOP.Engineer=engineer、SOP.Admin=admin（domain/auth.py 的 ENTRA_APP_ROLES）
    entra_role_map: str = ""
    # MCP server 沒有登入畫面，用這個帳號的身分與權限執行工具。
    # 預設是只能查公開文件的一般同仁；要讓對方的 agent 開單或讀限閱文件，明確改成 engineer
    mcp_username: str = "staff"

    # 登入端點（/auth/login、/auth/entra、/auth/entra/nonce 合計）每個來源 IP 每分鐘最多幾次。
    # 公司對外只有一個 NAT IP 時大家共用一桶，所以不設得太小
    login_rate_limit_per_minute: Annotated[int, Field(gt=0)] = 30
    # 只相信這些網段（反向代理所在的網路）送來的 X-Forwarded-For，CIDR 逗號分隔；
    # 空的代表不信任任何代理，一律用連線的對方當來源 IP
    trusted_proxy_networks: Annotated[tuple[IPv4Network | IPv6Network, ...], NoDecode] = ()
    # 我們前面有幾層會附加 X-Forwarded-For 的代理：只有 Nginx 是 1；Nginx 前面還有 Caddy 是 2
    trusted_proxy_hops: Annotated[int, Field(ge=1, le=5)] = 1

    # AOI 不良品追蹤系統的位址；空的代表沒有接，助理就沒有查報表的工具
    aoi_base_url: str = ""
    # 對方的唯讀帳號；兩個都空代表不登入直接呼叫
    aoi_username: str = ""
    aoi_password: str = ""

    # 預設資料的資料夾，逗號分隔；空的代表不匯入
    seed_dirs: str = ""

    @field_validator("trusted_proxy_networks", mode="before")
    @classmethod
    def _parse_networks(cls, value: object) -> object:
        return parse_networks(value) if isinstance(value, str) else value


@lru_cache
def get_settings() -> Settings:
    return Settings()
