"""全局配置：从环境变量 / .env 读取。"""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "WorkAi API"
    database_path: str = "data/worklog_data.db"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-3.5-turbo"
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # 桌面精灵（Electron file:// → origin 为 null）与 Capacitor APP（https://localhost）直连放行
    cors_origin_regex: str = (
        r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|capacitor://localhost|null)$"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
