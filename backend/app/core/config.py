"""全局配置：从环境变量 / .env 读取。"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录：config.py -> core -> app -> backend
BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "WorkAi API"
    # 全仓版本号的**唯一真源**（TD-10）：另有 7 处手抄落点，清单见 docs/RELEASE.md 步骤 3。
    # 刻意不进 .env.example——允许环境覆盖等于多一个隐形落点，漂移就是这么来的。
    app_version: str = "1.0.1"

    # ---------- 时间基准（TD-26：D-1「今日/本周」按本地日历日）----------
    # 时间戳存 UTC（ADR-011），但「今天」是本地概念：服务层用 core/clock.py
    # 把本地日换算成 UTC 半开区间再查库，禁止 SQL 里 CURRENT_DATE / func.now()。
    local_timezone: str = "Asia/Shanghai"

    # ---------- 数据层（ADR-003：SQLite 为主，PostgreSQL 可切换）----------
    database_path: str = "data/worklog_data.db"
    database_url: str = ""  # 显式 URL 优先，例：postgresql+psycopg://user:pw@host:5432/workai
    db_echo: bool = False
    db_auto_create: bool = True  # 开发期建表兜底；生产以 alembic upgrade head 为准
    sqlite_busy_timeout_ms: int = 5000
    sqlite_cache_size_kb: int = 20000

    # ---------- AI ----------
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-3.5-turbo"
    ai_timeout_sec: float = 20.0
    ai_max_retries: int = 2
    # AI 工具调用频控（TD-43）：滚动窗口内每会话提议上限 / 每用户执行上限；
    # 窗口长度（分钟）。任一 limit <= 0 或窗口 <= 0 关闭对应频控。
    # 计数账本 = assistant_messages 本身（tool_call_id 非空=提议；executed 按 updated_at）。
    ai_tool_propose_limit: int = 20
    ai_tool_execute_limit: int = 10
    ai_tool_rate_window_min: int = 60

    # ---------- 本地工作区桥（M2 启用）----------
    workspace_scan_allowed: bool = True
    workspace_scan_interval_min: int = 30

    # ---------- 同步 / 备份 ----------
    sync_batch_limit: int = 500
    backup_dir: str = "data/backups"
    backup_keep_daily: int = 14

    # ---------- 可观测与容量（M5-E / PROD §5.5）----------
    # 慢请求 WARNING 阈值（毫秒）：读（GET/HEAD/OPTIONS）与写分开判；0 = 关闭告警。
    # 取值留在 NFR 目标（读 P95 < 80ms / 写 P95 < 150ms）之上，避免把正常波动打成告警。
    slow_request_read_ms: int = 200
    slow_request_write_ms: int = 500
    # change_log 压缩保留窗口（天）：scripts/compact_changelog.py 每日 cron 用；
    # 窗口内全部行 + 每实体最新一条 + 全部 delete 墓碑始终保留，窗口外旧行删除并推进 min_cursor。
    changelog_retention_days: int = 180

    # ---------- 安全 ----------
    # 登录总开关（M4a，权限矩阵 §2.1）：false = 单机 local 形态；true = 启用 JWT 登录全套。
    auth_enabled: bool = False
    jwt_secret: str = ""  # M4 启用真实登录时必填
    # 登录安全（权限矩阵 §2.1 / §8.4）：token 有效期与失败锁定策略。
    # 消费方：services/auth_service.py（login/refresh）；pwd_min_len 留给改密/建用户路由。
    access_token_ttl_min: int = 30
    refresh_token_ttl_days: int = 14
    pwd_min_len: int = 10
    login_fail_limit: int = 5
    login_lock_minutes: int = 15
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # 桌面精灵（Electron file:// → origin 为 null）与 Capacitor APP（https://localhost）直连放行
    cors_origin_regex: str = r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|capacitor://localhost|null)$"
    # 信任的反代地址（逗号分隔；M5-B 消费：uvicorn --proxy-headers / --forwarded-allow-ips
    # 与 X-Forwarded-For 解析共用）。空 = 不信任任何代理头（默认，防直连伪造 XFF）；
    # 生产 = compose.prod.yml 固定子网 172.28.0.0/24（见 .env.prod.example）。
    trusted_proxy_ips: str = ""

    # ---------- 派生属性 ----------
    @property
    def sqlite_abspath(self) -> Path:
        """统一解析到 backend/ 下，避免 cwd 不同导致「两个数据库文件」。"""
        path = Path(self.database_path)
        return path if path.is_absolute() else BACKEND_ROOT / path

    @property
    def sqlalchemy_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.sqlite_abspath.as_posix()}"

    @property
    def is_sqlite(self) -> bool:
        return self.sqlalchemy_url.startswith("sqlite")

    @property
    def backup_abspath(self) -> Path:
        path = Path(self.backup_dir)
        return path if path.is_absolute() else BACKEND_ROOT / path


@lru_cache
def get_settings() -> Settings:
    return Settings()
