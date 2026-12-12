"""数据导出 / 导入（AI助手与数据管理 §6.3，M4b-D）。

导出白名单固定九张主表（顺序即外键依赖序）：projects → tasks → captures →
materials → recurrences → events → reviews → documents → experience。子表（subtasks /
time_entries / report_comments 等）不进导出——契约只保「人可读的核心业务数据」。
（TD-37：recurrences 是 events 系列行的真源，放 events 之前导出/导入。）

导出跳过软删行（deleted_at 非空）；JSON 为唯一可导入格式，CSV 只出不进
（CSV 丢类型与结构，回灌必然失真）。导入纪律：
- schema_version 必须精确等于 1（本系统自产文件才认）；
- 按主键 id merge：默认 skip 已存在行，显式 mode=overwrite 才整行覆盖；
- 外键清洗：行内 FK 值在目标侧不存在时，owner_id 归导入者，其余置 NULL；
- 审计 data.import（块外独立事务）；search 索引不进导入，走 /search/reindex 兜底。
"""

import csv
import io
import json
from datetime import date, datetime
from typing import Iterable, Iterator, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.schema import Column, Table

from app.core.errors import ConflictError, ValidationError
from app.db.engine import session_scope
from app.db.models import User
from app.services import audit

SCHEMA_VERSION = 1
# 顺序 = 外键依赖序（父在前）：导入按同序执行，tasks.project_id 能命中刚导入的项目
EXPORT_TABLES = (
    "projects",
    "tasks",
    "captures",
    "materials",
    "recurrences",
    "events",
    "reviews",
    "documents",
    "experience",
)


def _table_map() -> dict[str, Table]:
    from app.db.models import Base

    return {table.name: table for table in Base.metadata.sorted_tables}


def _value_out(column: Column, value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _value_in(column: Column, value):
    if not isinstance(value, str):
        return value
    from sqlalchemy import Date, DateTime

    if isinstance(column.type, DateTime):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return value  # 手工改动过的脏值：交给 SQLite 兜底，别在导入前整批失败
    if isinstance(column.type, Date):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return value
    return value


def export_payload() -> dict:
    """构建导出内容（九表全量、跳过软删行、按主键升序）。"""
    from app.core.config import get_settings

    tables = _table_map()
    payload = {
        "schema_version": SCHEMA_VERSION,
        "app_version": get_settings().app_version,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "tables": {},
    }
    with session_scope() as session:
        for name in EXPORT_TABLES:
            table = tables[name]
            stmt = select(table).order_by(table.c.id)
            if "deleted_at" in table.c:
                stmt = stmt.where(table.c.deleted_at.is_(None))
            rows = session.execute(stmt).mappings().all()
            payload["tables"][name] = [
                {key: _value_out(table.c[key], value) for key, value in row.items()}
                for row in rows
            ]
    return payload


def export_json_stream() -> Iterator[str]:
    """JSON 分块输出（StreamingResponse）：iterencode 不拼一次性大字符串。"""
    encoder = json.JSONEncoder(ensure_ascii=False)
    yield from encoder.iterencode(export_payload())


def export_csv(table_name: str) -> str:
    """单表 CSV（只出不进）：JSON 列序列化为字符串，其余按文本输出。"""
    if table_name not in EXPORT_TABLES:
        raise ValidationError(f"CSV 导出仅支持：{'/'.join(EXPORT_TABLES)}")
    table = _table_map()[table_name]
    stmt = select(table).order_by(table.c.id)
    if "deleted_at" in table.c:
        stmt = stmt.where(table.c.deleted_at.is_(None))
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    columns = [column.name for column in table.columns]
    writer.writerow(columns)
    with session_scope() as session:
        for row in session.execute(stmt).mappings():
            values = []
            for column_name in columns:
                value = row[column_name]
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False)
                elif isinstance(value, (datetime, date)):
                    value = value.isoformat()
                values.append("" if value is None else value)
            writer.writerow(values)
    return buffer.getvalue()


def _fk_allowed_ids(
    session, table_map: dict[str, Table], payload_tables: dict
) -> dict[tuple[str, str], set]:
    """(table, column) → 目标表可接受的 id 集（库内 ∪ 本次将导入的）。"""
    cache: dict[tuple[str, str], set] = {}
    for name in EXPORT_TABLES:
        table = table_map.get(name)
        if table is None:
            continue
        for column in table.columns:
            fks = list(column.foreign_keys)
            if not fks:
                continue
            key = (name, column.name)
            if key in cache:
                continue
            target = fks[0].column.table
            ids = set(session.execute(select(target.c.id)).scalars())
            for row in payload_tables.get(target.name) or []:
                if isinstance(row, dict) and isinstance(row.get("id"), int):
                    ids.add(row["id"])
            cache[key] = ids
    return cache


def _clean_row(
    session,
    table: Table,
    source: dict,
    fk_sets: dict[tuple[str, str], set],
    importer_id: int,
) -> Optional[dict]:
    """源行 → 可写行：类型还原 + 外键清洗。返回 None 表示该行无法导入。"""
    row: dict = {}
    for column in table.columns:
        if column.name not in source:
            continue
        value = _value_in(column, source[column.name])
        if column.foreign_keys and value is not None:
            allowed = fk_sets.get((table.name, column.name), set())
            if value not in allowed:
                if column.name == "owner_id":
                    value = importer_id  # owner 缺失归导入者（§6.3）
                elif column.nullable:
                    value = None
                else:
                    return None
        row[column.name] = value
    if not isinstance(row.get("id"), int):
        return None  # 无主键行无法 merge，直接丢弃
    return row


def import_payload(payload: dict, *, actor: User, mode: str = "merge") -> dict:
    """导入本系统导出的 JSON（§6.3）。返回逐表统计。"""
    if not isinstance(payload, dict):
        raise ValidationError("导入内容必须是本系统导出的 JSON 对象")
    version = payload.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValidationError(f"不支持的导出格式版本：{version}（期望 {SCHEMA_VERSION}）")
    payload_tables = payload.get("tables")
    if not isinstance(payload_tables, dict) or not payload_tables:
        raise ValidationError("导入文件缺少 tables 数据")
    mode = (mode or "merge").strip().lower()
    if mode not in ("merge", "overwrite"):
        raise ValidationError("mode 只能是 merge（跳过已存在）或 overwrite（整行覆盖）")

    report: dict[str, dict] = {}
    try:
        with session_scope() as session:
            table_map = _table_map()
            fk_sets = _fk_allowed_ids(session, table_map, payload_tables)
            for name in EXPORT_TABLES:
                rows = payload_tables.get(name) or []
                if not isinstance(rows, list) or not rows:
                    report[name] = {"imported": 0, "skipped": 0, "overwritten": 0, "dropped": 0}
                    continue
                table = table_map[name]
                stats = {"imported": 0, "skipped": 0, "overwritten": 0, "dropped": 0}
                candidate_ids = [row.get("id") for row in rows if isinstance(row, dict)]
                existing = set(
                    session.execute(
                        select(table.c.id).where(
                            table.c.id.in_([i for i in candidate_ids if isinstance(i, int)])
                        )
                    ).scalars()
                )
                for source in rows:
                    if not isinstance(source, dict):
                        stats["dropped"] += 1
                        continue
                    row = _clean_row(session, table, source, fk_sets, int(actor.id))
                    if row is None:
                        stats["dropped"] += 1
                        continue
                    if row["id"] in existing:
                        if mode == "overwrite":
                            session.execute(
                                table.update().where(table.c.id == row["id"]).values(**row)
                            )
                            stats["overwritten"] += 1
                        else:
                            stats["skipped"] += 1
                    else:
                        session.execute(table.insert().values(**row))
                        existing.add(row["id"])
                        stats["imported"] += 1
                report[name] = stats
    except IntegrityError as exc:
        # 唯一约束/外键等结构性冲突：整体回滚，提示先清理再导入（数据不乱）
        raise ConflictError(f"导入失败（约束冲突，事务已回滚）：{exc.orig}") from None

    audit.record(
        "data.import",
        actor_id=actor.id,
        actor_name=actor.username,
        target_type="database",
        target_id="json",
        detail="mode=" + mode + ";" + ";".join(
            f"{name}:i{stats['imported']}/o{stats['overwritten']}/s{stats['skipped']}/d{stats['dropped']}"
            for name, stats in report.items()
        ),
    )
    totals = {
        "imported": sum(item["imported"] for item in report.values()),
        "overwritten": sum(item["overwritten"] for item in report.values()),
        "skipped": sum(item["skipped"] for item in report.values()),
        "dropped": sum(item["dropped"] for item in report.values()),
    }
    return {"mode": mode, "report": report, "totals": totals}


def import_summary_text(report: dict) -> str:
    """审计 detail 的简短摘要（导入端点复用于响应 message）。"""
    parts: Iterable[str] = (
        f"{name} +{stats['imported']}/~{stats['overwritten']}/跳过{stats['skipped']}"
        for name, stats in report.items()
        if stats["imported"] or stats["overwritten"] or stats["skipped"] or stats["dropped"]
    )
    return "；".join(parts) or "无数据"