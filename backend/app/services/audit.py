"""审计写入（M4a，权限矩阵 §2.3）：`audit_logs` 的唯一写入口。

两条纪律：
1) **独立事务**：即使业务事务回滚，denied 记录也必须落库（否则越权探测无痕）；
   因此所有调用点都放在业务 `with session_scope()` 块之外——SQLite 同文件双连接
   在写锁上会互相等待，嵌套写入不是慢，是死锁风险。
2) **best-effort**：审计自身失败不反噬主流程（登录路径上库都坏了，用户拿不到
   401 之外的额外信息；记日志留痕即可）。`detail` 必须脱敏：不存密码、token、
   正文、完整本地路径。
"""

import logging
from typing import Optional

from app.db.engine import session_scope
from app.db.models import AuditLog

logger = logging.getLogger("workai.audit")


def record(
    action: str,
    *,
    result: str = "ok",
    actor_id: Optional[int] = None,
    actor_name: Optional[str] = None,
    target_type: Optional[str] = None,
    target_id: object = None,
    detail: Optional[str] = None,
) -> None:
    """写一条审计；失败只记日志。action 约定 `<域>.<动作>`，如 auth.login / auth.refresh_replay。"""
    try:
        with session_scope() as session:
            session.add(
                AuditLog(
                    actor_id=actor_id,
                    actor_name=actor_name,
                    action=action,
                    result=result,
                    target_type=target_type,
                    target_id=None if target_id is None else str(target_id),
                    detail=(detail or "")[:500] or None,
                )
            )
    except Exception:  # noqa: BLE001 —— 审计失败绝不允许打断主流程
        logger.exception("审计写入失败 action=%s result=%s", action, result)
