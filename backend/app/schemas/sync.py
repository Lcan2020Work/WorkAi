"""同步接口 schema（ADR-004 / DOMAIN-MODEL §五）。

批量 push 的语义是「逐条独立事务」：
  - 一条坏数据不能连累整批（否则客户端重放会陷入死循环）；
  - 幂等由 client_op_id 保证，因此客户端可以安全重发整批；
  - 版本冲突不算失败：状态 conflict，服务端已独立落 sync_conflicts，客户端不再丢数据。
"""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SyncEntity = Literal["task"]
SyncOpKind = Literal["create", "update", "delete", "restore", "focus"]
OpStatus = Literal["applied", "duplicate", "conflict", "failed"]


class PushOp(BaseModel):
    """一条离线操作。payload 内容按 op 类型由对应 schema 校验（校验失败=该条 failed，不拒整批）。"""

    client_op_id: str = Field(min_length=1, max_length=64, description="幂等键，客户端生成")
    entity: SyncEntity = "task"
    op: SyncOpKind
    entity_id: Optional[int] = Field(default=None, description="服务端 id；create 时为空")
    ref_uuid: Optional[str] = Field(
        default=None, max_length=36, description="离线新建实体的本地引用，便于回填服务端 id"
    )
    client_uuid: Optional[str] = Field(default=None, max_length=36, description="create 时写入服务端")
    base_version: Optional[int] = Field(default=None, description="乐观锁，update 用")
    payload: Optional[Dict[str, Any]] = None
    minutes: Optional[float] = Field(default=None, description="focus 用")
    kind: Optional[str] = Field(default=None, max_length=16, description="focus 类型")


class PushRequest(BaseModel):
    ops: List[PushOp] = Field(min_length=1, max_length=200)
    device_id: Optional[str] = Field(default=None, max_length=64)


class OpError(BaseModel):
    code: str
    message: str


class OpResult(BaseModel):
    client_op_id: str
    entity: str
    op: str
    status: OpStatus
    entity_id: Optional[int] = None
    ref_uuid: Optional[str] = None
    version: Optional[int] = None
    server_version: Optional[int] = None
    error: Optional[OpError] = None
    details: Optional[Dict[str, Any]] = None


class PushResult(BaseModel):
    results: List[OpResult]
    applied: int = 0
    duplicates: int = 0
    conflicts: int = 0
    failures: int = 0
    server_cursor: int = 0
    open_conflicts: int = 0
    server_time: Optional[str] = None


class SyncState(BaseModel):
    server_cursor: int = 0
    open_conflicts: int = 0
    server_time: Optional[str] = None
