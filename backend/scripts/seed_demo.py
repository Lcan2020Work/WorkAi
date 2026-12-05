"""M1 前端开发用示例数据（M0-B 交付项）。

用法：
    python scripts/seed_demo.py                  # 干跑（默认）：只打印计划，不写库
    python scripts/seed_demo.py --apply          # 真的写入
    python scripts/seed_demo.py --apply --count 60
    python scripts/seed_demo.py --purge          # 清掉示例数据（走协议，留墓碑）
    python scripts/seed_demo.py --purge --hard   # 再物理删掉示例任务本体

**为什么默认是干跑**：`backend/data/worklog_data.db` 是真实工作库，不是可以随手灌水的
测试库。任何写动作都必须由 `--apply` 显式点出来。

**可识别、可回收**：所有示例行走 `client_uuid = "demo:<key>"`、标题前缀「【示例】」、
`change_log.device_id = "demo-seed"`。三个标记任选其一都能把它们整体筛出来。

**不会污染漂移对账**：`log_bridge.drift()` 只认 `legacy:%`，`demo:%` 既不算 missing
也不算 orphan，所以造完数据 `quality_gate.py` 仍然是绿的。

**走服务层写，不拼 SQL**：这样 `change_log` 与 `tasks` 天然同事务，示例数据也就顺带
验证了一次写入路径。直接 INSERT 会让变更流看不见这批数据，等于给自己造了个假库。
"""

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.deps import get_current_user_id  # noqa: E402
from app.db.models import Subtask, Task  # noqa: E402
from app.db.uow import UnitOfWork  # noqa: E402
from app.modules.work import service as task_service  # noqa: E402

SEED_PREFIX = "demo:"
SEED_DEVICE = "demo-seed"

# 三个示例项目，循环分配；名字带「示例」前缀，删起来不会误伤真项目
PROJECTS = ("示例·客户交付", "示例·内部平台", "示例·个人成长")

# 12 种任务形态，够把 M1 卡片要的状态/优先级/逾期/子任务/工时组合都铺满。
# 刻意不用随机：随机数会让「重跑一次」得到不同数据集，M1 的前端走查没法复现。
SHAPES = (
    {
        "slug": "req-review",
        "title": "评审需求说明书",
        "status": "doing",
        "priority": "urgent",
        "tags": ["评审", "客户"],
        "subs": [("确认边界条款", 1), ("补估算工时", 0)],
        "focus": 45,
        "day": 0,
        "due": 1,
        "link": "https://example.com/spec",
    },
    {
        "slug": "api-contract",
        "title": "对齐接口契约字段",
        "status": "todo",
        "priority": "important",
        "tags": ["接口"],
        "subs": [("列出必填项", 0)],
        "focus": 0,
        "day": 0,
        "due": 3,
        "link": None,
    },
    {
        "slug": "bug-triage",
        "title": "排查同步游标错位",
        "status": "blocked",
        "priority": "urgent",
        "tags": ["缺陷", "同步"],
        "subs": [],
        "focus": 25,
        "day": -1,
        "due": -2,
        "link": None,
    },
    {
        "slug": "weekly-report",
        "title": "写本周周报",
        "status": "done",
        "priority": "normal",
        "tags": ["复盘"],
        "subs": [("汇总数字", 1), ("提炼风险", 1)],
        "focus": 60,
        "day": -1,
        "due": 0,
        "link": None,
    },
    {
        "slug": "db-backup",
        "title": "核对备份与恢复步骤",
        "status": "todo",
        "priority": "important",
        "tags": ["运维", "备份"],
        "subs": [],
        "focus": 0,
        "day": 0,
        "due": 5,
        "link": None,
    },
    {
        "slug": "doc-sync",
        "title": "更新架构文档口径",
        "status": "doing",
        "priority": "normal",
        "tags": ["文档"],
        "subs": [("技术债台账", 0), ("ADR 补编号", 0)],
        "focus": 30,
        "day": -2,
        "due": 2,
        "link": None,
    },
    {
        "slug": "study-sync",
        "title": "读变更流压缩方案",
        "status": "note",
        "priority": "low",
        "tags": ["学习"],
        "subs": [],
        "focus": 15,
        "day": -3,
        "due": None,
        "link": "https://example.com/notes",
    },
    {
        "slug": "ui-walkthrough",
        "title": "走查总览卡片亮暗主题",
        "status": "doing",
        "priority": "important",
        "tags": ["前端", "设计"],
        "subs": [("暗色对比度", 1)],
        "focus": 40,
        "day": 0,
        "due": 1,
        "link": None,
    },
    {
        "slug": "perf-profile",
        "title": "跑重放压测取基线",
        "status": "todo",
        "priority": "urgent",
        "tags": ["性能"],
        "subs": [],
        "focus": 0,
        "day": 0,
        "due": -1,
        "link": None,
    },
    {
        "slug": "meeting-minutes",
        "title": "整理会议纪要",
        "status": "done",
        "priority": "normal",
        "tags": ["会议"],
        "subs": [("待办归档", 1)],
        "focus": 20,
        "day": -4,
        "due": 0,
        "link": None,
    },
    {
        "slug": "cleanup-legacy",
        "title": "清理旧表冗余字段",
        "status": "blocked",
        "priority": "low",
        "tags": ["运维"],
        "subs": [],
        "focus": 0,
        "day": -5,
        "due": 7,
        "link": None,
    },
    {
        "slug": "plan-next",
        "title": "排下一迭代目标",
        "status": "todo",
        "priority": "important",
        "tags": ["计划", "复盘"],
        "subs": [("拆任务", 0), ("估工时", 0)],
        "focus": 35,
        "day": 0,
        "due": 4,
        "link": None,
    },
)


def _plan(count: int) -> list[dict]:
    """把 12 种形态铺成 count 条，日期沿周期偏移，保证既有今日也有逾期。"""
    today = date.today()
    rows = []
    for i in range(count):
        shape = SHAPES[i % len(SHAPES)]
        project = PROJECTS[(i // len(SHAPES)) % len(PROJECTS)]
        work = today + timedelta(days=shape["day"] - (i // len(SHAPES)))
        due = today + timedelta(days=shape["due"]) if shape["due"] is not None else None
        rows.append(
            {
                "key": f"{shape['slug']}-{i:03d}",
                "title": f"【示例】{shape['title']}",
                "detail": f"seed_demo.py 生成，形态 {shape['slug']}；可随时用 --purge 清理。",
                "project": project,
                "status": shape["status"],
                "priority": shape["priority"],
                "tags": list(shape["tags"]),
                "subtasks": list(shape["subs"]),
                "focus": shape["focus"],
                "work_date": work,
                "due_date": due,
                "link": shape["link"],
            }
        )
    return rows


def _seed(rows: list[dict], owner_id: int, apply: bool) -> tuple[int, int]:
    created = existed = 0
    with UnitOfWork() as uow:
        for row in rows:
            key = f"{SEED_PREFIX}{row['key']}"
            if uow.tasks.get_by_client_uuid(key, owner_id) is not None:
                existed += 1
                continue
            if not apply:
                created += 1
                continue
            task = task_service.create_from_raw(
                uow,
                owner_id,
                {
                    k: row[k]
                    for k in ("title", "detail", "status", "priority", "work_date", "due_date", "link")
                }
                | {"client_uuid": key, "tags": row["tags"], "project": row["project"], "source": "manual"},
                client_op_id=key,
                device_id=SEED_DEVICE,
            )
            created += 1
            if row["subtasks"]:
                # 子任务不是 tasks 的列，照桥接的写法单独补一条聚合变更，对端才拉得到
                row_task = uow.session.get(Task, int(task["id"]))
                for order, (title, done) in enumerate(row["subtasks"], start=1):
                    row_task.subtasks.append(
                        Subtask(title=title, done=bool(done), sort_order=order, owner_id=owner_id)
                    )
                row_task.version += 1
                uow.session.flush()
                uow.changes.record(
                    "task",
                    row_task.id,
                    "update",
                    owner_id=owner_id,
                    actor_id=owner_id,
                    patch={
                        "subtasks": [
                            {"title": s.title, "done": s.done, "sort_order": s.sort_order}
                            for s in row_task.subtasks
                        ]
                    },
                    version_after=row_task.version,
                    device_id=SEED_DEVICE,
                )
            if row["focus"]:
                # add_focus 把明细落在今天（TimeEntry.day 是写死的），
                # 所以「按日工时分布」类卡片的多日数据要靠前端切 work_date 看，别指望这里
                task_service.add_focus(
                    uow, owner_id, int(task["id"]), row["focus"], kind="focus", device_id=SEED_DEVICE
                )
    return created, existed


def _purge(owner_id: int, hard: bool) -> tuple[int, int]:
    with UnitOfWork() as uow:
        demo = uow.session.query(Task).filter(Task.client_uuid.like(f"{SEED_PREFIX}%")).all()
        ids = [t.id for t in demo]
        alive = [t for t in demo if t.deleted_at is None]
        for task in alive:
            task_service.delete_task(uow, owner_id, task.id, device_id=SEED_DEVICE)
        removed = 0
        if hard and ids:
            # 只删本体，change_log 保留：它是追加型事实流，删行会让已拉过游标的端对不上号。
            # 流本身的瘦身属于 M5 的压缩作业（见 DOMAIN-MODEL §六），不在这里越权。
            from sqlalchemy import delete

            from app.db.models import TimeEntry

            uow.session.execute(delete(Subtask).where(Subtask.task_id.in_(ids)))
            uow.session.execute(delete(TimeEntry).where(TimeEntry.task_id.in_(ids)))
            uow.session.execute(delete(Task).where(Task.id.in_(ids)))
            removed = len(ids)
    return len(alive), removed


def _stream_size() -> int:
    import sqlite3

    from app.core.config import get_settings

    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        return conn.execute("SELECT COUNT(*) FROM change_log WHERE device_id = ?", (SEED_DEVICE,)).fetchone()[
            0
        ]
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="M1 前端开发用示例数据")
    parser.add_argument("--count", type=int, default=30, help="造多少条（默认 30，循环 12 种形态）")
    parser.add_argument("--apply", action="store_true", help="真正写入（不加就只打印计划）")
    parser.add_argument("--purge", action="store_true", help="清理示例数据（软删 + 墓碑）")
    parser.add_argument("--hard", action="store_true", help="与 --purge 连用：再物理删掉任务本体")
    args = parser.parse_args()

    if args.count < 1 or args.count > 500:
        print("--count 需在 1~500 之间（更多条数请直接用压测脚本，见 quality_gate 说明）")
        return 1

    owner_id = get_current_user_id()

    if args.purge:
        if not args.hard:
            print("提示：默认只做软删（留墓碑，符合协议）。要连本体一起删掉加 --hard。")
        tombstoned, removed = _purge(owner_id, args.hard)
        print(
            f"清理：墓碑 {tombstoned} 条，物理删除 {removed} 条；"
            f"change_log 里属于示例数据的 {_stream_size()} 条按追加流原则保留"
        )
        return 0

    rows = _plan(args.count)
    mode = "写入" if args.apply else "干跑（未写库，加 --apply 才写）"
    print(f"模式：{mode}  owner_id={owner_id}  计划 {len(rows)} 条")
    for row in rows[:5]:
        print(
            f"  {row['key']:<24} {row['status']:<8} {row['priority']:<10} "
            f"work={row['work_date']} due={row['due_date']} {row['project']}"
        )
    if len(rows) > 5:
        print(f"  ...（其余 {len(rows) - 5} 条同理循环这 12 种形态）")

    created, existed = _seed(rows, owner_id, args.apply)
    print(f"结果：{'将新建' if not args.apply else '新建'} {created} 条，已存在跳过 {existed} 条")
    if args.apply:
        print(f"变更流中示例数据条目：{_stream_size()}（quality_gate 的漂移对账不受影响，只认 legacy:*）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
