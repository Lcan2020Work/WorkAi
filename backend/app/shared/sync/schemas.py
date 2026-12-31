"""同步接口 schema（ADR-004 / DOMAIN-MODEL §五）。

批量 push 的语义是「逐条独立事务」：
  - 一条坏数据不能连累整批（否则客户端重放会陷入死循环）；
  - 幂等由 client_op_id 保证，因此客户端可以安全重发整批；
  - 版本冲突不算失败：状态 conflict，服务端已独立落 sync_conflicts，客户端不再丢数据。
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

# 已接入同步的实体 / 操作类型，供客户端探测能力边界。
# M2-A 起接入五个实体：task + capture / material / event / project（各 create/update/delete，
# task 另有 restore/focus/计时/子任务 op）。
# 这里刻意**不用 Literal 约束入参**：一条未接入的 entity/op 如果让 pydantic 直接 422，
# 就会把整批卡死——客户端不敢丢（丢了就是丢数据）、重发又永远 422，构成死循环，
# 直接违反 DOMAIN-MODEL §五 不变式 6「整批永远 200、逐条给结果」。
# 正确入口在 service._apply_one：未接入的返回 status=failed + SYNC_ENTITY_UNSUPPORTED，
# 未支持的动作返回 SYNC_OP_UNSUPPORTED，其余条照常应用。（M0-B 首批用例锁住）
SUPPORTED_ENTITIES = ("task", "capture", "material", "event", "project")
SyncEntity = str
SyncOpKind = str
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


class SyncDeviceOut(BaseModel):
    """本设备登记信息（M5-E / TD-21）：/sync/state 与 push 响应里的 device 字段。"""

    device_key: str
    name: Optional[str] = None
    platform: Optional[str] = None
    last_cursor: int = 0
    last_pushed_at: Optional[str] = None
    last_seen_at: Optional[str] = None


class PushResult(BaseModel):
    results: List[OpResult]
    applied: int = 0
    duplicates: int = 0
    conflicts: int = 0
    failures: int = 0
    server_cursor: int = 0
    min_cursor: int = 0
    open_conflicts: int = 0
    server_time: Optional[str] = None
    device: Optional[SyncDeviceOut] = None


class SyncState(BaseModel):
    server_cursor: int = 0
    # M5-E：change_log 压缩水位；客户端 cursor < min_cursor 时走全量基线（不清本地库）
    min_cursor: int = 0
    open_conflicts: int = 0
    server_time: Optional[str] = None
    device: Optional[SyncDeviceOut] = None


# 冲突销账四值，与 `SyncConflict.resolution` 列注释一一对应（models/sync.py）。
ConflictResolution = Literal["local", "remote", "merged", "discarded"]


class ResolveRequest(BaseModel):
    """冲突销账入参（B6 / §四.12 D-12）。

    与文件头「push 入参刻意不用 Literal」相反，这里**该**用：resolve 是单条同步请求，
    422 会当场回到调用方，不存在批量路径那种「客户端不敢丢、重发又永远 422」的死循环。
    """

    resolution: ConflictResolution
