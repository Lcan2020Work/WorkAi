"""执行域：项目 / 任务 / 子任务 / 标签 / 工时。

tasks 取代旧 log_entries（迁移见 0002_data_bridge），字段映射：
    type          → status
    duration_min  → spent_min（明细另存 time_entries，可审计可回放）
    start_time / end_time → started_at / ended_at（DateTime）
    project(串)   → project_id(FK)
    date          → work_date
注意：子任务表名为 task_subtasks —— 旧库已有 subtasks(log_id) 表，
若同名会让 create_all(checkfirst) 静默跳过建表并在写入时崩，故更名避让。
"""

from datetime import date as date_type
from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, relationship, mapped_column

from app.db.models.base import Base, Baseline, TimestampMixin

TASK_STATUSES = ("todo", "doing", "blocked", "done", "note", "archived")
# 「未完结」集合：待办类统计的唯一口径（docs/30-PRODUCT/工作中心.md §四.1）。
# 刻意不含 note（随笔）与 archived（归档）——把它们算进待办会让首屏数字系统性偏高，
# 用户看到的「今日待办 5」里有两条其实压根不是任务。
OPEN_STATUSES = ("todo", "doing", "blocked")
# 不进「进度 / 完成率分母」的状态（docs/30-PRODUCT/工作中心.md §四.4、§四.5）。
# note=随笔、archived=归档：项目里只有 1 条 done + 1 条随笔时进度就该是 100%，
# 把随笔算进分母会得到 50% —— 用户看到的是进度环系统性虚低（TD-27 的成因）。
# 与 OPEN_STATUSES 刻意分开：done 是分子所以不在 OPEN，但它在分母里所以不在这里。
PROGRESS_EXCLUDED_STATUSES = ("note", "archived")
# 驾驶舱「状态分布」的五态（docs/30-PRODUCT/工作中心.md §四.8，D-7）。
# 排除 archived（与 legacy /stats 的 by_type 同五态，切换期数字可对照）。
# 与 OPEN_STATUSES / PROGRESS_EXCLUDED_STATUSES 刻意分开：这是「分布展示」集合，
# 不是待办谓词也不是进度分母——三者各司其职，不得合并。
WORK_STATUSES = ("todo", "doing", "blocked", "done", "note")
TASK_PRIORITIES = ("urgent", "important", "normal", "low")
# 新 API 子任务的 sort_order 起点（TD-32，工作中心 §四.11）：双写桥用
# sort_order=legacy subtask id 作键全量对账、键不命中即删行。legacy 自增 id
# 达不到 10^9，两个键空间由此隔离：桥只管小键行，新 API 行不会被桥清掉。
# 根治（退役双写桥）属 M2；改这里必须同时改 log_bridge._sync_subtasks 的守卫。
API_SUBTASK_ORDER_BASE = 1_000_000_000
# 今日工作成果分类（第 10 点：由支持的功能统一调度更新状态）
OUTCOME_KINDS = ("report", "material", "content", "customer", "experience")


class Project(Base, Baseline):
    __tablename__ = "projects"
    __table_args__ = (
        # 同一用户名下「活跃项目」同名只能有一个。get_or_create_by_name 的正确性
        # 完全依赖这个前提，没有索引时并发 get-or-create 会静默写出两行，
        # 从此该项目的每次建单都 500（2026-12-01 生产库实测踩过）。
        # 为什么是部分索引而不是 UniqueConstraint：Project 带软删（Tag 没有，
        # 所以 Tag 能用普通唯一约束）——软掉一个项目后用户再建同名必须允许。
        # 已知边界：owner_id 可空，而 SQLite/PG 的唯一索引默认 NULLS DISTINCT，
        # 所以 owner_id IS NULL 的行不受这个索引保护。单用户本地部署不会走到，
        # 真要多人共库时应先把 owner_id 改 NOT NULL（属于 M2 鉴权接入的范围）。
        Index(
            "uq_project_owner_name_active",
            "owner_id",
            "name",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    code: Mapped[Optional[str]] = mapped_column(String(32), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(16), default="active", server_default=text("'active'"), index=True
    )
    color: Mapped[Optional[str]] = mapped_column(String(16))

    # ── 本地工作区桥（第 2 点核心理念）：只存路径引用，不复制文件 ──
    root_path: Mapped[Optional[str]] = mapped_column(String(500))
    open_command: Mapped[Optional[str]] = mapped_column(String(300))
    owner_name: Mapped[Optional[str]] = mapped_column(String(64))
    start_date: Mapped[Optional[date_type]] = mapped_column(Date)
    target_date: Mapped[Optional[date_type]] = mapped_column(Date)
    # 离线创建时的前端本地 id → 服务端 id 映射（M2-A 项目写接口接入 sync 后必需，
    # 与 Task.client_uuid 同口径；旧库由 0007 迁移补列）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    tasks: Mapped[List["Task"]] = relationship(back_populates="project")


class Task(Base, Baseline):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_owner_status", "owner_id", "status"),
        Index("ix_tasks_owner_work_date", "owner_id", "work_date"),
        Index("ix_tasks_owner_completed", "owner_id", "completed_at"),
        Index("ix_tasks_project", "project_id"),
        Index("ix_tasks_due", "due_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    detail: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(16), default="todo", server_default=text("'todo'"), nullable=False
    )
    priority: Mapped[str] = mapped_column(
        String(16), default="normal", server_default=text("'normal'"), nullable=False
    )
    work_date: Mapped[date_type] = mapped_column(
        Date, default=date_type.today, server_default=text("CURRENT_DATE"), nullable=False
    )
    due_date: Mapped[Optional[date_type]] = mapped_column(Date)

    project_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    source: Mapped[str] = mapped_column(
        String(24), default="manual", server_default=text("'manual'")
    )  # manual/template/ai/capture/recur
    source_ref: Mapped[Optional[str]] = mapped_column(String(120))
    link: Mapped[Optional[str]] = mapped_column(String(500))
    external_ref: Mapped[Optional[str]] = mapped_column(String(300))  # 文件/URL/项目目录引用

    plan_min: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    spent_min: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    is_key: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # 今日重点
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # 成果标记，驱动 outcomes 聚合（如 {"report": true, "customer": false}）
    outcome_flags: Mapped[Optional[dict]] = mapped_column(JSON)
    # 离线创建时的前端本地 id → 服务端 id 映射（修复技术债 D2）
    client_uuid: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    project: Mapped[Optional["Project"]] = relationship(back_populates="tasks")
    subtasks: Mapped[List["Subtask"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="Subtask.sort_order"
    )
    task_tags: Mapped[List["TaskTag"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    time_entries: Mapped[List["TimeEntry"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )

    @property
    def tags(self) -> List[str]:
        return [tt.tag.name for tt in self.task_tags if tt.tag is not None]


class Subtask(Base, Baseline):
    __tablename__ = "task_subtasks"
    __table_args__ = (Index("ix_task_subtasks_task", "task_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    done: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    task: Mapped["Task"] = relationship(back_populates="subtasks")


class Tag(Base, TimestampMixin):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_tag_owner_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(40), index=True)
    color: Mapped[Optional[str]] = mapped_column(String(16))
    kind: Mapped[Optional[str]] = mapped_column(String(16))
    owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)


class TaskTag(Base):
    __tablename__ = "task_tags"

    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)

    task: Mapped["Task"] = relationship(back_populates="task_tags")
    tag: Mapped[Optional["Tag"]] = relationship()


class TimeEntry(Base, Baseline):
    """工时/专注明细：取代旧 duration_min 单字段累计，可审计、可回放、可算专注分布。"""

    __tablename__ = "time_entries"
    __table_args__ = (Index("ix_time_entries_owner_day", "owner_id", "day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[Optional[int]] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(
        String(16), default="focus", server_default=text("'focus'")
    )  # timer/focus/pomodoro/manual
    minutes: Mapped[float] = mapped_column(Float, default=0, server_default=text("0"))
    day: Mapped[date_type] = mapped_column(
        Date, default=date_type.today, server_default=text("CURRENT_DATE"), nullable=False
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    note: Mapped[Optional[str]] = mapped_column(String(200))

    task: Mapped[Optional["Task"]] = relationship(back_populates="time_entries")
