"""Alembic 环境。

URL 来自 app.core.config（避免密钥写进 alembic.ini）；
SQLite 自动启用 batch 模式（改列需要）；
include_object 护栏：库里有、模型没有的旧表**绝不生成 DROP**（过渡期共存）。
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings
from app.db.models import Base

config = context.config
if config.config_file_name is not None:
    # disable_existing_loggers=False：应用进程内调用 command.*（启动自动 stamp、
    # pytest）时不得把 workai.* 等已存在的 logger 永久禁用——那会让后续日志
    # （含启动自检的 warning）静默失踪；CLI 独立进程行为不变。
    fileConfig(config.config_file_name, disable_existing_loggers=False)

config.set_main_option("sqlalchemy.url", get_settings().sqlalchemy_url)
target_metadata = Base.metadata

# 旧 Streamlit 时代遗留表，M1 结束再评估清理；autogenerate 不得碰它们
LEGACY_TABLES = {"log_entries", "subtasks", "templates", "workflow_rules", "workflow_events"}


def include_object(obj, name, type_, reflected, compare_to):
    if type_ == "table":
        if name in LEGACY_TABLES:
            return False
        # reflected=True 且 compare_to is None → 库里有、模型里没有 → 跳过，避免误 DROP
        if reflected and compare_to is None:
            return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            render_as_batch=connection.dialect.name == "sqlite",
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
