"""启动自检：库内 alembic_version 与迁移链 head 的一致性核对。

背景（2026-12 事故）：`init_models()` 的 create_all 兜底只建缺失的表，对已存在
的表**不补列**——库版本停在 0010 时 events 永远缺 recurrence_id，overview 的
schedule 卡片被静默降级，且整条链路没有任何告警。此前的治理完全依赖「人记得
跑 alembic upgrade head」，本模块把这个隐形前提变成可观测状态：

- 启动时（lifespan）核对一次，不一致打 warning，不挡启动；
- `/health/ready` 每次实时核对，未纳管 / 落后一律 503（拒绝假健康）。
  实时而非缓存启动结果：运维跑完 `alembic upgrade head` 后无需重启即恢复就绪。

三态（用 `managed` + `current` 表达）：

1) 已纳管且与 head 一致            → ok=True；
2) 已纳管但落后 / 未知版本 / 多行   → ok=False（`detail` 说明差几步）；
3) 未纳管（无 alembic_version 表） → ok=False, managed=False。
   全新空库走 create_all 起服务也归此态：结构与 head 通常一致，但没有版本
   记录就无法证明，按「宁可误报不可漏报」处理。

对应两类「未纳管」的处置不同：
- **全新空库**（零业务表）：create_all 建出的结构 = 当前模型；迁移显式 DDL
  与模型的一致性由 test_migrations.py 的 `command.check` 用例把关（效力边界
  见该用例 docstring），lifespan 在建表后自动 `stamp head` 纳管
  （`adopt_fresh_schema`）——否则 Docker 空卷首启会永远卡在 503，且容器内
  无 alembic.ini 时连修复命令都跑不了；
- **有表但无版本**的历史库：真实结构未知，维持 503 并提示 upgrade head，
  不自动 stamp（那等于把事故同型的「看着纳管了、实际没补列」再演一遍）。

`ScriptDirectory` 用绝对路径从本模块定位，不依赖 cwd（pytest / uvicorn /
docker 的工作目录各不相同，alembic.ini 的 script_location 是相对 cwd 的）。
"""

import logging
from functools import lru_cache
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import get_settings
from app.db.engine import get_engine

# 与 app/main.py 同 logger 名：启动日志归到「workai.startup」一个出口
logger = logging.getLogger("workai.startup")

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
VERSION_TABLE = "alembic_version"


@lru_cache(maxsize=1)
def _script() -> ScriptDirectory:
    """迁移脚本目录（进程内不变，缓存；只依赖 script_location）。"""
    cfg = Config()  # 不读 alembic.ini：其 script_location 相对 cwd，这里必须绝对
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    return ScriptDirectory.from_config(cfg)


def head_revision() -> str:
    return _script().get_current_head()


def read_versions() -> tuple[bool, list[str]]:
    """(alembic_version 表是否存在, 版本行)。表不存在 = 库未被迁移纳管。"""
    engine = get_engine()
    if not sa.inspect(engine).has_table(VERSION_TABLE):
        return False, []
    with engine.connect() as conn:
        rows = conn.execute(sa.text(f"SELECT version_num FROM {VERSION_TABLE}")).fetchall()
    return True, [str(r[0]) for r in rows]


# 全新库探测时忽略的表：alembic 自己的版本表与 SQLite 内部表
_IGNORED_TABLES = {VERSION_TABLE, "sqlite_sequence"}


def is_fresh_db() -> bool:
    """库内没有任何业务表（全新空库）。

    必须在 `repo.init_db()` / `init_models()` **之前**调用：那两步会建出
    legacy 表与模型表，之后再也区分不了「全新库」与「历史空壳库」。
    与 `repo.init_db()` 内建目录同口径：先补父目录再连库——自定义
    `DATABASE_PATH` 指向尚不存在的多级目录时，缺这一步会让探测抛错、
    自动纳管静默退化回「有表无版本」的永久 503。
    """
    get_settings().sqlite_abspath.parent.mkdir(parents=True, exist_ok=True)
    tables = set(sa.inspect(get_engine()).get_table_names()) - _IGNORED_TABLES
    return not tables


def adopt_fresh_schema() -> None:
    """全新空库刚由 create_all 建成当前模型：stamp head 纳入迁移管理。

    须在 `init_models()` 之后调用（表已建齐）。与 `alembic upgrade head` 的
    差别：upgrade 会逐条回放 0001–0013（0001 是 create_all、其余幂等，实际
    全为 no-op），stamp 只写版本行——结果等价，省一次全链回放；迁移显式
    DDL 与模型的一致性由 test_migrations.py 的等价性用例把关（效力边界见
    该用例 docstring）。
    """
    cfg = Config()  # 不读 ini：config_file_name 为 None 时 env.py 会跳过 fileConfig
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    command.stamp(cfg, "head")


def _gap(current: str, head: str) -> int | None:
    """落后步数 = 从 head 沿 down_revision 走到 current 经过的迁移数。

    None 表示 current 不在 head 的祖先链上（库来自更新的服务，或版本号
    指向了本地已删除的迁移）。本项目是线性单链；遇到 merge 节点（tuple
    down_revision）同样按「不在预期内」处理。
    """
    if current == head:
        return 0
    script = _script()
    rev = script.get_revision(head)
    steps = 0
    while rev is not None and rev.revision != current:
        down = rev.down_revision
        if isinstance(down, (tuple, list)):
            return None
        steps += 1
        rev = script.get_revision(down) if down else None
    return steps if rev is not None else None


def schema_status() -> dict:
    """迁移一致性快照（启动自检与就绪探针共用）。

    任何读取失败都收敛为 ok=False + detail，绝不向调用方抛异常——
    自检自身再坏也不能挡住服务启动（与 lifespan 既有纪律一致）。
    """
    try:
        head = head_revision()
    except Exception as exc:  # noqa: BLE001 —— 迁移目录损坏时仍要能起服务
        return {
            "ok": False,
            "managed": None,
            "current": None,
            "head": None,
            "detail": f"读取迁移链失败：{exc}",
        }
    try:
        managed, versions = read_versions()
    except Exception as exc:  # noqa: BLE001 —— 库读不动的诊断路径
        return {
            "ok": False,
            "managed": None,
            "current": None,
            "head": head,
            "detail": f"读取 alembic_version 失败：{exc}",
        }
    if not managed:
        return {
            "ok": False,
            "managed": False,
            "current": None,
            "head": head,
            "detail": "库未被 alembic 纳管（无 alembic_version 表）：执行 python -m alembic upgrade head 纳入管理",
        }
    if not versions:
        return {
            "ok": False,
            "managed": True,
            "current": None,
            "head": head,
            "detail": "alembic_version 表为空：执行 python -m alembic upgrade head 标记版本",
        }
    if len(versions) > 1:
        return {
            "ok": False,
            "managed": True,
            "current": ",".join(versions),
            "head": head,
            "detail": f"alembic_version 有 {len(versions)} 行（多 head 分支），与单链预期不符",
        }
    current = versions[0]
    try:
        gap = _gap(current, head)
    except Exception as exc:  # noqa: BLE001 —— 迁移目录残缺时收敛为未就绪，不发 500
        return {
            "ok": False,
            "managed": True,
            "current": current,
            "head": head,
            "detail": f"迁移链解析失败：{exc}",
        }
    if gap == 0:
        return {"ok": True, "managed": True, "current": current, "head": head, "detail": "与迁移 head 一致"}
    if gap is None:
        return {
            "ok": False,
            "managed": True,
            "current": current,
            "head": head,
            "detail": f"库版本 {current} 不在本地迁移链上（可能来自更新的服务或已删除的迁移）",
        }
    return {
        "ok": False,
        "managed": True,
        "current": current,
        "head": head,
        "detail": f"落后 {gap} 个迁移（{current} → {head}）：执行 python -m alembic upgrade head",
    }


def log_startup_status() -> dict:
    """lifespan 启动自检：状态落日志；不一致打 warning（不挡启动）。"""
    status = schema_status()
    if status["ok"]:
        logger.info("迁移自检通过：schema 版本 %s", status["head"])
    else:
        logger.warning("迁移自检未通过：%s", status["detail"])
    return status