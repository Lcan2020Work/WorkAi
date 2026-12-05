"""工作流规则引擎的请求与响应模型。"""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.log import LogType, Priority

TriggerType = Literal["log_created", "log_updated", "type_changed", "timer_stopped", "focus_added"]
ActionKind = Literal["set_type", "set_priority", "add_tag", "add_subtask", "create_log", "notify"]


class RuleConditions(BaseModel):
    """全部条件为 AND 关系；留空表示不限制。"""

    type: Optional[LogType] = None
    priority: Optional[Priority] = None
    project_contains: Optional[str] = None
    title_contains: Optional[str] = None
    tag: Optional[str] = None
    min_duration_min: Optional[int] = Field(default=None, ge=0)


class RuleAction(BaseModel):
    kind: ActionKind
    # set_type / set_priority / add_tag / add_subtask / notify 的取值或文案
    value: str = ""
    # create_log 专用
    title: Optional[str] = None
    type: Optional[LogType] = None
    project: Optional[str] = None


class RuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    trigger: TriggerType
    conditions: RuleConditions = RuleConditions()
    actions: list[RuleAction] = Field(min_length=1)


class RuleUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    trigger: Optional[TriggerType] = None
    conditions: Optional[RuleConditions] = None
    actions: Optional[list[RuleAction]] = None
    active: Optional[bool] = None


class RuleOut(BaseModel):
    id: int
    name: str
    trigger: str
    conditions: dict
    actions: list[dict]
    active: int
    run_count: int = 0
    last_run_at: Optional[str] = None
    created_at: str


class WorkflowEventOut(BaseModel):
    id: int
    rule_id: Optional[int] = None
    rule_name: Optional[str] = None
    message: str
    created_at: str


class DryRunRequest(BaseModel):
    """用现有记录试运行规则，不落库。"""

    rule: RuleCreate
    log_id: Optional[int] = None


class DryRunResponse(BaseModel):
    matched: bool
    sample_log_id: Optional[int] = None
    sample_log_title: Optional[str] = None
    actions: list[str] = []
    reason: str = ""
