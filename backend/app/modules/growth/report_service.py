"""报告生成（M3-C，知识库与度量 §五 / 工作中心.md §八.1）：任务事实 + 复盘摘录 → Markdown。

三条口径：
1. **数字只来自 tasks**（§八.1）：`done_between` / `open_until` / `focus_between` 全部复用
   /overview 卡片同款谓词，不另立聚合 SQL——M1 三锚点式的不一致不能再复发；
2. **复盘是摘录不是全文复制**：取同周期 reviews 行（day→daily / week→weekly /
   month→monthly）的 sections + 成稿直接嵌入；没有复盘也能出报告（`has_review=false`
   供前端提示「去补复盘」）；
3. **mock / model 双源**（与 ai_service 同约定）：模型未配置或调用失败 → 本地规则拼装
   （source='mock'）；模型可用走 model。报告**不落库**——复盘已存 reviews，
   报告是事实的即时视图（落库评估留给多端报告历史的需求出现时再做）。
"""

from datetime import date
from typing import Any, Dict, List, Optional

from app.core import clock
from app.core.errors import ValidationError
from app.db.uow import UnitOfWork
from app.services import ai_service

from . import service as growth_service

REPORT_KINDS = ("day", "week", "month")
# kind → (复盘档位, 中文标签)
_KIND_META = {
    "day": ("daily", "日报"),
    "week": ("weekly", "周报"),
    "month": ("monthly", "月报"),
}
_SECTION_LABELS = (
    ("done_right", "做对了"),
    ("improve", "待改进"),
    ("tomorrow", "明日计划"),
    ("one_line", "一句话"),
)


def _project_name(task: Any) -> Optional[str]:
    project = getattr(task, "project", None)
    return getattr(project, "name", None) if project is not None else None


def _task_line(task: Any) -> str:
    project = _project_name(task)
    return f"- {task.title}" + (f"（{project}）" if project else "")


def _focus_text(minutes: int) -> str:
    if minutes >= 60:
        return f"{minutes // 60} 小时 {minutes % 60} 分钟"
    return f"{minutes} 分钟"


def _review_excerpt(review_row: Any) -> List[str]:
    """复盘行 → Markdown 行（sections 小节 + 成稿；空栏目跳过，不输出空标题）。"""
    lines: List[str] = []
    sections = getattr(review_row, "sections", None) or {}
    for key, label in _SECTION_LABELS:
        text = str(sections.get(key) or "").strip()
        if not text:
            continue
        if key == "one_line":
            lines.append(f"**一句话**：{text}")
        else:
            lines.extend([f"### {label}", text, ""])
    content = (getattr(review_row, "content", None) or "").strip()
    if content:
        lines.extend(["### 成稿", content])
    return lines


def _facts_text(done_tasks: List[Any], open_tasks: List[Any], focus_min: int, review_row: Any) -> str:
    """喂给模型的纯文本事实（不预设 Markdown 结构，让模型自己组织）。"""
    parts = [
        "已完成：" + ("、".join(t.title for t in done_tasks) or "无"),
        "进行中/待办：" + ("、".join(t.title for t in open_tasks) or "无"),
        f"专注时长：{focus_min} 分钟",
    ]
    if review_row is not None:
        sections = getattr(review_row, "sections", None) or {}
        for key, label in _SECTION_LABELS:
            text = str(sections.get(key) or "").strip()
            if text:
                parts.append(f"复盘·{label}：{text}")
        content = (getattr(review_row, "content", None) or "").strip()
        if content:
            parts.append(f"复盘成稿：{content}")
    return "\n".join(parts)


def _mock_markdown(
    kind: str,
    start: date,
    end: date,
    *,
    done_count: int,
    done_tasks: List[Any],
    focus_min: int,
    open_count: int,
    overdue_count: int,
    open_tasks: List[Any],
    review_row: Any,
) -> str:
    label = _KIND_META[kind][1]
    lines: List[str] = [f"# 工作{label}（{start.isoformat()}）"]
    if end != start:
        lines.append(f"周期：{start.isoformat()} ～ {end.isoformat()}")
    lines.append("")
    lines.append("## 一、概览")
    summary = (
        f"- 完成任务 {done_count} 项｜专注 {_focus_text(focus_min)}｜进行中待办 {open_count} 项"
        + (f"（其中往日欠账 {overdue_count} 项）" if overdue_count else "")
    )
    lines.append(summary)
    lines.append("")
    lines.append("## 二、已完成")
    lines.extend([_task_line(t) for t in done_tasks] if done_tasks else ["- （无）"])
    lines.append("")
    lines.append("## 三、进行中 / 待办")
    lines.extend([_task_line(t) for t in open_tasks] if open_tasks else ["- （无）"])
    lines.append("")
    excerpt = _review_excerpt(review_row) if review_row is not None else []
    if excerpt:
        lines.append("## 四、复盘摘录")
        lines.extend(excerpt)
        lines.append("")
    lines.append("---")
    lines.append("*由 WorkAi 聚合生成（数据源：任务事实 + 复盘；口径同首屏卡片）*")
    return "\n".join(lines)


def generate_report(
    uow: UnitOfWork,
    owner_id: Optional[int],
    kind: str,
    anchor: Optional[date] = None,
) -> Dict[str, Any]:
    """生成一份报告（不落库）。kind=day/week/month；anchor 缺省 = 本地今天。"""
    if kind not in REPORT_KINDS:
        raise ValidationError(f"非法报告档位：{kind}", code="REPORT_KIND_INVALID")
    # 周期展开复用复盘侧 period_of（只认 daily/weekly/monthly），先做档位映射
    review_kind = _KIND_META[kind][0]
    start, end = growth_service.period_of(review_kind, anchor or clock.local_today())
    range_start, _ = clock.day_bounds_utc(start)
    _, range_end = clock.day_bounds_utc(end)
    done_count, done_tasks = uow.tasks.done_between(owner_id, range_start, range_end, limit=50)
    focus_min = uow.tasks.focus_between(owner_id, start, end)
    open_count, overdue_count, open_tasks = uow.tasks.open_until(owner_id, end, limit=20)

    review_row = uow.reviews.get_by_period(owner_id, review_kind, start)

    model_text = ai_service.report_from_facts(
        _KIND_META[kind][1], _facts_text(done_tasks, open_tasks, focus_min, review_row)
    )
    if model_text is not None:
        markdown, source = model_text, "model"
    else:
        markdown = _mock_markdown(
            kind,
            start,
            end,
            done_count=done_count,
            done_tasks=done_tasks,
            focus_min=focus_min,
            open_count=open_count,
            overdue_count=overdue_count,
            open_tasks=open_tasks,
            review_row=review_row,
        )
        source = "mock"

    return {
        "markdown": markdown,
        "source": source,
        "kind": kind,
        "period_start": start,
        "period_end": end,
        "has_review": review_row is not None,
    }