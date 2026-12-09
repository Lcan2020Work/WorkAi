"""工具调用五件套（M4b-A，AI助手与数据管理 §4.3 / D-30）。

两段式：本模块只负责「提议参数校验」与「确认后的执行」；状态机与审计编排在 service。
纪律：
- 一期工具只操作**本人**数据（owner 恒为当前用户，D-30 安全边界）；
- 执行入口一律走既有 service（work / growth / info），不直写表；
- 权限不足抛 `ToolDenied`（**不走** `policies.deny`——confirm 编排在业务事务内，
  审计必须在事务外由调用方补记，避免 SQLite 双连接写锁）。
"""

import re
import uuid
from datetime import date, datetime
from typing import Any, Dict, Optional, Tuple

from app.core import clock
from app.core.errors import ValidationError
from app.core.policies import has_permission
from app.db.models import REVIEW_SECTION_KEYS, TASK_PRIORITIES
from app.db.uow import UnitOfWork
from app.modules.growth import service as growth_service
from app.modules.info import service as info_service
from app.modules.work import service as work_service

TOOL_NAMES = (
    "create_task",
    "update_task_status",
    "write_review_draft",
    "archive_material",
    "query_stats",
)

# 工具 → 业务权限点（§4.3 表；ai:use 已在路由依赖校验，这里叠加领域点）
TOOL_PERMISSIONS = {
    "create_task": "task:write",
    "update_task_status": "task:write",
    "write_review_draft": "review:write",
    "archive_material": "material:*",
    "query_stats": "task:read",
}

# 状态工具允许的目标状态（§4.3：done/doing/todo/blocked）
_STATUS_TARGETS = ("done", "doing", "todo", "blocked")


class ToolDenied(Exception):
    """工具级权限不足：由 service 转 rejected + denied 审计（不在此直接抛 403）。"""

    def __init__(self, permission: str, message: str) -> None:
        super().__init__(message)
        self.permission = permission
        self.message = message


def new_tool_call_id() -> str:
    return str(uuid.uuid4())


def _to_date(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ValidationError(f"非法日期：{value}", code="TOOL_ARGS_INVALID") from None


def _to_int(value: Any, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} 必须是整数", code="TOOL_ARGS_INVALID") from None


def validate_args(name: str, args: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """提议阶段的参数校验（confirm 时同函数二次校验，§4.3「执行前服务层二次校验」）。"""
    if name not in TOOL_NAMES:
        raise ValidationError(f"未知工具：{name}", code="TOOL_UNKNOWN")
    raw = dict(args or {})

    if name == "create_task":
        title = str(raw.get("title") or "").strip()
        if not title:
            raise ValidationError("create_task 缺少 title", code="TOOL_ARGS_INVALID")
        out: Dict[str, Any] = {"title": title[:200]}
        work_date = _to_date(raw.get("work_date"))
        if work_date:
            out["work_date"] = work_date
        due_date = _to_date(raw.get("due_date"))
        if due_date:
            out["due_date"] = due_date
        priority = raw.get("priority")
        if priority is not None:
            if priority not in TASK_PRIORITIES:
                raise ValidationError(f"非法优先级：{priority}", code="TOOL_ARGS_INVALID")
            out["priority"] = priority
        project = str(raw.get("project") or "").strip()
        if project:
            out["project"] = project[:100]
        return out

    if name == "update_task_status":
        task_id = _to_int(raw.get("task_id"), "task_id")
        status = str(raw.get("status") or "").strip()
        if status not in _STATUS_TARGETS:
            raise ValidationError(
                f"状态须为 {'/'.join(_STATUS_TARGETS)} 之一", code="TOOL_ARGS_INVALID"
            )
        return {"task_id": task_id, "status": status}

    if name == "write_review_draft":
        out = {}
        day = _to_date(raw.get("date"))
        if day:
            out["date"] = day.isoformat()
        sections = raw.get("sections")
        if sections is not None:
            if not isinstance(sections, dict):
                raise ValidationError("sections 必须是对象", code="TOOL_ARGS_INVALID")
            unknown = set(sections) - set(REVIEW_SECTION_KEYS)
            if unknown:
                raise ValidationError(
                    f"未知四栏键：{sorted(unknown)}", code="TOOL_ARGS_INVALID"
                )
            out["sections"] = {k: str(v or "") for k, v in sections.items()}
        return out

    if name == "archive_material":
        return {"material_id": _to_int(raw.get("material_id"), "material_id")}

    # query_stats
    period = str(raw.get("period") or "today").strip()
    if period not in ("today", "week"):
        raise ValidationError("period 须为 today/week", code="TOOL_ARGS_INVALID")
    return {"period": period}


def execute(uow: UnitOfWork, user: Any, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """确认后执行（调用方已做 CAS；业务异常向上抛，由编排层落 tool_result.error）。"""
    permission = TOOL_PERMISSIONS[name]
    if not has_permission(user, permission):
        raise ToolDenied(permission, f"缺少权限点 {permission}")
    owner_id = int(user.id)
    data = validate_args(name, args)

    if name == "create_task":
        task = work_service.create_from_raw(uow, owner_id, data, actor_id=owner_id)
        return {"task_id": task["id"], "title": task["title"], "status": task["status"]}

    if name == "update_task_status":
        task = work_service.update_task(
            uow, owner_id, data["task_id"], {"status": data["status"]}
        )
        return {"task_id": task["id"], "title": task["title"], "status": task["status"]}

    if name == "write_review_draft":
        day = _to_date(data.get("date")) or clock.local_today()
        review = growth_service.generate_draft(uow, owner_id, "daily", day)
        if data.get("sections"):
            review = growth_service.update_review(
                uow, owner_id, int(review["id"]), {"sections": data["sections"]}
            )
        return {
            "review_id": review["id"],
            "kind": review["kind"],
            "status": review["status"],
            "period_start": review["period_start"],
        }

    if name == "archive_material":
        material = info_service.update_material(
            uow, owner_id, data["material_id"], {"status": "archived"}
        )
        return {
            "material_id": material["id"],
            "title": material["title"],
            "status": material["status"],
        }

    return _query_stats(uow, owner_id, data["period"])


def _query_stats(uow: UnitOfWork, owner_id: int, period: str) -> Dict[str, Any]:
    today = clock.local_today()
    start = clock.week_start(today) if period == "week" else today
    start_utc, _ = clock.day_bounds_utc(start)
    _, end_utc = clock.day_bounds_utc(today)
    done_count, _ = uow.tasks.done_between(owner_id, start_utc, end_utc, limit=1)
    focus_min = uow.tasks.focus_between(owner_id, start, today)
    open_count, _, _ = uow.tasks.open_until(owner_id, today, limit=1)
    return {
        "period": period,
        "from": start.isoformat(),
        "to": today.isoformat(),
        "done": int(done_count),
        "focus_min": int(focus_min),
        "open": int(open_count),
    }


# ── 意图路由（一期规则：确定性可测；模型函数调用留 M5）──────────────────
_CREATE_TASK_RE = re.compile(
    r"(?:帮我|请|给我|麻烦)?(?:新建|创建|添加|建立|建|加)(?:一个|个|一条)?任务[：:，,\s]*(?P<title>.+)",
    re.S,
)
_TASK_REF_RE = re.compile(r"任务\s*#?(\d+)")
_STATUS_WORD_RE = re.compile(r"(完成|进行中|开始|待办|阻塞|done|doing|todo|blocked)", re.I)
_STATUS_ACTION_RE = re.compile(r"标记|改为|改成|置为|设为|设置|状态")
_STATUS_ALIASES = {
    "完成": "done",
    "done": "done",
    "进行中": "doing",
    "开始": "doing",
    "doing": "doing",
    "待办": "todo",
    "todo": "todo",
    "阻塞": "blocked",
    "blocked": "blocked",
}
_REVIEW_DRAFT_RE = re.compile(r"(?:写|生成|起草|整理|帮我写).{0,8}(?:复盘|日报)")
_ARCHIVE_RE = re.compile(r"(?:归档|存档).{0,6}资料\s*#?(\d+)")
_STATS_RE = re.compile(
    r"(?:今天|今日|本周|这周|这礼拜).{0,10}(?:统计|情况|概览|进展|完成了多少)|查.{0,4}统计"
)


def suggest_tool(query: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """一句话 → (工具名, 参数)。命中不了返回 None（走普通对话）。"""
    text = str(query or "").strip()
    if not text:
        return None

    match = _CREATE_TASK_RE.search(text)
    if match:
        return "create_task", validate_args("create_task", {"title": match.group("title")})

    task_ref = _TASK_REF_RE.search(text)
    status_word = _STATUS_WORD_RE.search(text)
    if task_ref and status_word and _STATUS_ACTION_RE.search(text):
        status = _STATUS_ALIASES[status_word.group(1).lower()]
        return "update_task_status", validate_args(
            "update_task_status", {"task_id": task_ref.group(1), "status": status}
        )

    if _REVIEW_DRAFT_RE.search(text):
        return "write_review_draft", validate_args("write_review_draft", {})

    match = _ARCHIVE_RE.search(text)
    if match:
        return "archive_material", validate_args(
            "archive_material", {"material_id": match.group(1)}
        )

    if _STATS_RE.search(text):
        period = "week" if re.search(r"本周|这周|这礼拜", text) else "today"
        return "query_stats", validate_args("query_stats", {"period": period})

    return None


def propose_text(name: str, args: Dict[str, Any]) -> str:
    """工具提议的自然语言说明（进 assistant 消息正文，确认卡另渲染 args）。"""
    if name == "create_task":
        return f"我可以帮你创建任务「{args['title']}」，确认后立即生效。"
    if name == "update_task_status":
        return f"我可以把任务 #{args['task_id']} 的状态改为 {args['status']}，请确认。"
    if name == "write_review_draft":
        return "我可以为你生成今天的复盘草稿，确认后写入复盘列表。"
    if name == "archive_material":
        return f"我可以把资料 #{args['material_id']} 归档，确认后生效。"
    return f"我可以帮你查询{'本周' if args.get('period') == 'week' else '今日'}统计。"