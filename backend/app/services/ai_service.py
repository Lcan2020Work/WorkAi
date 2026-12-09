"""AI 服务：OpenAI 兼容协议 provider 抽象，无 key 时回退本地规则分析。"""

import json
import re
from datetime import date
from typing import Any, Optional

from app.core.config import get_settings


def _context_text(context_logs: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"日期: {log['date']} | 状态: {log['type']} | 项目: {log.get('project') or '无'} | 事项: {log['title']}"
        for log in context_logs
    )


def _model_chat(system: str, user: str) -> Optional[str]:
    """调用 OpenAI 兼容接口；未配置或失败返回 None（由调用方回退 mock）。

    M4b：显式限时（`ai_timeout_sec`，默认 20s）—— SDK 默认超时是分钟级，
    SSE 场景下会让心跳线程干等，契约要求 60s 内必须降级（§4.5）。
    """
    settings = get_settings()
    if not settings.openai_api_key:
        return None
    try:
        from openai import OpenAI

        client = OpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            timeout=settings.ai_timeout_sec,
        )
        response = client.chat.completions.create(
            model=settings.openai_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        return response.choices[0].message.content or ""
    except Exception:
        return None


def _mock_reply(query: str, context_logs: list[dict[str, Any]]) -> str:
    done_count = sum(1 for log in context_logs if log["type"] == "done")
    todo_count = sum(1 for log in context_logs if log["type"] == "todo")
    blocked_count = sum(1 for log in context_logs if log["type"] == "blocked")
    return (
        "*(当前为本地规则分析。在 backend/.env 配置 OPENAI_API_KEY 后可接入真实大模型。)*\n\n"
        "根据你提供的数据，我为你进行了初步分析：\n"
        f"1. **进度概览**：在最近的记录中，你完成了 **{done_count}** 项任务，"
        f"还有 **{todo_count}** 项待办、**{blocked_count}** 项阻塞。\n"
        f"2. **针对你的问题**：“{query}”\n"
        "   - 从数据来看，你的工作节奏保持得不错。\n"
        "   - 建议：请优先处理高优先级的 `blocked` 或 `todo` 事项。\n\n"
        "需要我为你生成一份详细的周报草稿吗？"
    )


def chat(
    query: str,
    context_logs: list[dict[str, Any]],
    *,
    extra_context: str = "",
    history: Optional[list[dict[str, str]]] = None,
) -> tuple[str, str]:
    """返回 (reply, source)，source 为 model 或 mock。

    `extra_context`：RAG 检索片段（§4.4，空串不注入）；
    `history`：前几轮对话 [{"role", "content"}]（不含本轮 query）。
    """
    parts = [
        "你是一个专业的工作效率助手。以下是用户最近的工作记录：",
        _context_text(context_logs),
    ]
    if extra_context.strip():
        parts += ["", "以下是知识库检索片段（可用则引用，不可用则忽略）：", extra_context.strip()]
    if history:
        lines = []
        for item in history[-10:]:
            who = "用户" if item.get("role") == "user" else "助手"
            text = str(item.get("content") or "").strip()
            if text:
                lines.append(f"{who}：{text[:500]}")
        if lines:
            parts += ["", "近期对话：", *lines]
    parts += [
        "",
        f"用户的问题是：{query}",
        "请根据上述记录，用简洁、专业的语气回答用户的问题，并给出建议。",
    ]
    prompt = "\n".join(parts)
    reply = _model_chat("你是一个专业的工作效率助手。", prompt)
    if reply is not None:
        return reply, "model"
    return _mock_reply(query, context_logs), "mock"


# ==========================================
# 晨间简报
# ==========================================
def _mock_briefing(open_logs: list[dict[str, Any]]) -> str:
    blocked = [l for l in open_logs if l["type"] == "blocked"]
    doing = [l for l in open_logs if l["type"] == "doing"]
    todo = [l for l in open_logs if l["type"] == "todo"]
    overdue = [
        l for l in open_logs if l.get("due_date") and l["due_date"] < date.today().strftime("%Y-%m-%d")
    ]

    lines = ["早上好！基于未完结事项，今日重点建议："]
    idx = 1
    if blocked:
        names = "、".join(f"「{l['title']}」" for l in blocked[:3])
        lines.append(f"{idx}. 先解阻塞：{names} —— 阻塞不解除，下游都会等待。")
        idx += 1
    if overdue:
        names = "、".join(f"「{l['title']}」" for l in overdue[:3])
        lines.append(f"{idx}. 已逾期需收口：{names}。")
        idx += 1
    if doing:
        names = "、".join(f"「{l['title']}」" for l in doing[:3])
        lines.append(f"{idx}. 推进进行中：{names} —— 争取今天关掉 1-2 件。")
        idx += 1
    if todo:
        lines.append(f"{idx}. 待办池还有 {len(todo)} 项，挑最重要的 1 项启动，其余暂缓。")
        idx += 1
    if idx == 1:
        lines.append("1. 当前没有未完结事项，状态极佳！建议规划本周下一个关键目标。")
    lines.append("\n保持节奏：先做难而重要的事，碎片时间处理备注类事项。")
    return "\n".join(lines)


def briefing(open_logs: list[dict[str, Any]]) -> tuple[str, str]:
    context = "\n".join(
        f"日期: {l['date']} | 状态: {l['type']} | 截止: {l.get('due_date') or '无'} | 事项: {l['title']}"
        for l in open_logs
    )
    reply = _model_chat(
        "你是一个专业的工作效率助手，擅长制定每日计划。",
        "以下是用户尚未完结的工作事项：\n"
        f"{context or '（无）'}\n\n"
        "请生成一份简明的今日重点建议（不超过 5 条，按优先级排序），语气专业且鼓舞人心。",
    )
    if reply is not None:
        return reply, "model"
    return _mock_briefing(open_logs), "mock"


# ==========================================
# 自动打标建议
# ==========================================
_TAG_RULES = (
    (("会议", "评审", "对齐"), "会议"),
    (("api", "接口", "后端", "服务"), "后端"),
    (("ui", "界面", "设计", "视觉", "前端"), "设计"),
    (("bug", "修复", "缺陷", "报错"), "bugfix"),
    (("文档", "方案", "spec"), "文档"),
    (("测试", "联调", "验收"), "测试"),
    (("部署", "上线", "发布"), "发布"),
)


def _mock_suggest(title: str, detail: str) -> tuple[list[str], str, str]:
    text = f"{title} {detail}".lower()
    tags: list[str] = []
    for keys, tag in _TAG_RULES:
        if any(k in text for k in keys):
            tags.append(tag)
    log_type = "doing"
    if any(k in text for k in ("计划", "规划", "待", "准备")):
        log_type = "todo"
    elif any(k in text for k in ("完成", "已", "搞定")):
        log_type = "done"
    elif any(k in text for k in ("阻塞", "卡", "等待")):
        log_type = "blocked"
    project = ""
    m = re.search(r"(?:项目|模块)[::]\s*([\w\u4e00-\u9fa5-]+)", text)
    if m:
        project = m.group(1)
    return tags[:4], project, log_type


def suggest(title: str, detail: str) -> tuple[list[str], str, str, str]:
    """返回 (tags, project, type, source)。"""
    reply = _model_chat(
        "你是工作记录分类助手，只输出 JSON。",
        f"为以下工作记录建议标签(最多4个中文短词)、所属项目(可空字符串)、状态(done/doing/todo/blocked/note)。\n"
        f"标题：{title}\n描述：{detail or '无'}\n"
        '只输出形如 {"tags": [], "project": "", "type": "todo"} 的 JSON。',
    )
    if reply is not None:
        try:
            data = json.loads(re.sub(r"```(?:json)?|```", "", reply).strip())
            tags = [str(t) for t in data.get("tags", [])][:4]
            project = str(data.get("project", "") or "")
            log_type = data.get("type", "todo")
            if log_type not in ("done", "doing", "todo", "blocked", "note"):
                log_type = "todo"
            return tags, project, log_type, "model"
        except (json.JSONDecodeError, AttributeError):
            pass
    tags, project, log_type = _mock_suggest(title, detail)
    return tags, project, log_type, "mock"


# ==========================================
# 日报 / 周报
# ==========================================
def _mock_report(range_: str, logs: list[dict[str, Any]], focus_total: int) -> str:
    today = date.today().strftime("%Y-%m-%d")
    title = f"# 工作{'日报' if range_ == 'day' else '周报'}（{today}）"
    done = [l for l in logs if l["type"] == "done"]
    doing = [l for l in logs if l["type"] == "doing"]
    todo = [l for l in logs if l["type"] == "todo"]
    blocked = [l for l in logs if l["type"] == "blocked"]

    def fmt(items: list[dict[str, Any]]) -> str:
        if not items:
            return "- （无）"
        return "\n".join(
            f"- {l['title']}" + (f"（{l['project']}）" if l.get("project") else "") for l in items
        )

    hours = focus_total // 60
    mins = focus_total % 60
    focus_text = f"{hours} 小时 {mins} 分钟" if hours else f"{mins} 分钟"

    return (
        f"{title}\n\n"
        "## 一、概览\n"
        f"- 记录总数：{len(logs)}｜完成 {len(done)}｜进行中 {len(doing)}｜待办 {len(todo)}｜阻塞 {len(blocked)}\n"
        f"- 累计专注时长：{focus_text}\n\n"
        "## 二、已完成\n"
        f"{fmt(done)}\n\n"
        "## 三、进行中 / 待办\n"
        f"{fmt(doing + todo)}\n\n"
        "## 四、风险与阻塞\n"
        f"{fmt(blocked)}\n\n"
        "---\n*由 WorkAi AI 生成（本地规则分析）*"
    )


def report(range_: str, logs: list[dict[str, Any]], focus_total: int) -> tuple[str, str]:
    reply = _model_chat(
        "你是专业的工作汇报撰写助手，输出 Markdown。",
        "以下是用户的工作记录：\n"
        f"{_context_text(logs)}\n\n"
        f"累计专注时长 {focus_total} 分钟。请生成一份结构化的工作{'日报' if range_ == 'day' else '周报'}"
        "（Markdown，含概览 / 已完成 / 进行中 / 风险与阻塞 / 下一步计划）。",
    )
    if reply is not None:
        return reply, "model"
    return _mock_report(range_, logs, focus_total), "mock"


def report_from_facts(kind_label: str, facts: str) -> Optional[str]:
    """M3-C：由任务事实 + 复盘摘录生成报告正文（新口径，替代 legacy logs 源）。

    返回 None = 未配置模型 / 调用失败，由调用方（growth.report_service）回落本地规则。
    """
    return _model_chat(
        "你是专业的工作汇报撰写助手，输出 Markdown。",
        f"以下是用户的工作事实与复盘摘录：\n{facts}\n\n"
        f"请生成一份结构化的工作{kind_label}（Markdown，含概览 / 已完成 / 进行中 / 风险与阻塞 / 下一步计划）。",
    )
