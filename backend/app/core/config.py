"""全局配置：从环境变量 / .env 读取。"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录：config.py -> core -> app -> backend
BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "WorkAi API"
    # 与 frontend/package.json、docker-compose tag、CHANGELOG 保持同步（见 docs/RELEASE.md），
    # M0 收尾时统一 bump 到 0.6.0，避免中途出现版本漂移
    app_version: str = "0.5.0"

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

    # ---------- 本地工作区桥（M2 启用）----------
    workspace_scan_allowed: bool = True
    workspace_scan_interval_min: int = 30

    # ---------- 同步 / 备份 ----------
    sync_batch_limit: int = 500
    backup_dir: str = "data/backups"
    backup_keep_daily: int = 14

    # ---------- 安全 ----------
    jwt_secret: str = ""  # M4 启用真实登录时必填
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # 桌面精灵（Electron file:// → origin 为 null）与 Capacitor APP（https://localhost）直连放行
    cors_origin_regex: str = (
        r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|capacitor://localhost|null)$"
    )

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
