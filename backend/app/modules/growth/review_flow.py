"""周报提交与批注状态机（M4b-C，AI助手与数据管理 §5.2 / D-33）。

状态机（单向，撤回 = 软删复盘）：

    draft → final → submitted → reviewed（首条批注自动置 reviewed）

纪律：
- 普通 PATCH 不允许触碰 submitted/reviewed（growth/service.py 的
  REVIEW_STATUS_ROUTE_REQUIRED 守卫）；本模块是唯一的专用迁移入口；
- submit 强制 visibility='team'：提交给组长看 = 组内可见（M-06 private 边界不破）；
- 权限点校验在路由层（report:submit / report:review(group)），本模块做资源级
  scope 判定（目标作者是否在可见范围内）；
- 批注不进 sync、不写 change_log（D-28）；批注正文不改 review.version，
  仅状态迁移（submitted→reviewed）随行更新；
- 通知走**同事务** ORM 写入（定向 user_id；与 workflow.py 的 raw SQL 先例不同——
  那里无收件人，这里必须精确投递）：业务回滚则通知一并回滚。
"""

from typing import List, Optional, Sequence, Set

from sqlalchemy import select

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.policies import has_permission
from app.db.models import AuditLog, Group, GroupMember, Notification, ReportComment, User
from app.db.models.base import now_utc
from app.db.uow import UnitOfWork
from app.modules.growth.service import serialize_review
from app.modules.info.service import ForbiddenRead


def _load_review(uow: UnitOfWork, review_id: int):
    row = uow.reviews.get_by_id(review_id)
    if row is None:
        raise NotFoundError("复盘不存在", code="REVIEW_NOT_FOUND")
    return row


def _author_name(uow: UnitOfWork, user_id: Optional[int]) -> str:
    if user_id is None:
        return ""
    user = uow.session.get(User, int(user_id))
    if user is None:
        return ""
    return user.display_name or user.username


def _notify(
    uow: UnitOfWork,
    user_id: Optional[int],
    *,
    title: str,
    body: str,
    source_id: int,
) -> None:
    """同事务写站内通知（定向投递）；收件人缺失直接跳过。"""
    if user_id is None:
        return
    uow.session.add(
        Notification(
            user_id=int(user_id),
            level="info",
            title=title,
            body=body,
            source_type="review",
            source_id=str(source_id),
        )
    )


def _audit_ok(
    uow: UnitOfWork,
    action: str,
    *,
    actor_id: Optional[int],
    actor_name: str,
    review_id: int,
    detail: Optional[str] = None,
) -> None:
    """成功审计与业务**同事务**：业务提交才留痕，回滚则一并消失。

    与 audit.record 的独立事务先例不同：那里用于业务事务之外的 denied/登录场景；
    成功动作的审计若开第二连接会在 SQLite 写锁上互相等待（audit.py 纪律 1），
    同事务写入既无锁风险，也不会出现「审计说成功、业务却回滚」的假痕迹。
    """
    uow.session.add(
        AuditLog(
            actor_id=actor_id,
            actor_name=actor_name,
            action=action,
            result="ok",
            target_type="review",
            target_id=str(review_id),
            detail=(detail or "")[:500] or None,
        )
    )


def _record_status_change(
    uow: UnitOfWork,
    row,
    *,
    actor_id: Optional[int],
    patch: dict,
) -> None:
    """状态机字段进 change_log（reviews 已进 sync，D-24）；submitted_at 不在白名单
    （ReviewRepository.patchable 无此列，sync 回流改不了提交事实，§5.2）。"""
    uow.changes.record(
        "review",
        row.id,
        "update",
        owner_id=row.owner_id,
        actor_id=actor_id,
        patch=patch,
        version_after=row.version,
    )


def _leader_ids_of(uow: UnitOfWork, owner_id: Optional[int]) -> Set[int]:
    """作者的组长集合（所在组的 groups.leader_id）；排除作者自己。"""
    if owner_id is None:
        return set()
    led_by_me = set(
        uow.session.execute(select(Group.id).where(Group.leader_id == owner_id)).scalars()
    )
    joined = set(
        uow.session.execute(
            select(GroupMember.group_id).where(GroupMember.user_id == owner_id)
        ).scalars()
    )
    group_ids = led_by_me | joined
    if not group_ids:
        return set()
    leaders = set(
        uow.session.execute(
            select(Group.leader_id).where(Group.id.in_(group_ids))
        ).scalars()
    )
    leaders.discard(None)
    leaders.discard(int(owner_id))
    return {int(i) for i in leaders}


def _ensure_in_scope(row, scope: Optional[Sequence[int]]) -> None:
    """资源级范围：scope=None（all）放行；否则作者必须在可见成员集合内。"""
    if scope is not None and row.owner_id not in [int(i) for i in scope]:
        raise ForbiddenRead("review")


def serialize_comment(row: ReportComment, author_name: str) -> dict:
    return {
        "id": row.id,
        "review_id": row.review_id,
        "owner_id": row.owner_id,
        "author_name": author_name,
        "body": row.body,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


# ── 状态机 ────────────────────────────────────────────────────────────
def submit_review(uow: UnitOfWork, owner_id: int, review_id: int) -> dict:
    """作者提交周报/月报（final → submitted）：强制 team 可见 + 通知组长。"""
    row = _load_review(uow, review_id)
    if row.owner_id != owner_id:
        raise ForbiddenRead("review")
    if row.status in ("submitted", "reviewed"):
        return serialize_review(row)  # 幂等：重复提交不改事实、不重复通知
    if row.kind not in ("weekly", "monthly"):
        raise ValidationError("仅周报 / 月报可提交给组长", code="REVIEW_SUBMIT_KIND")
    if row.status != "final":
        raise ConflictError(
            "先定稿再提交（draft→final→submitted）",
            code="REVIEW_SUBMIT_REQUIRES_FINAL",
            details={"status": row.status},
        )
    row.status = "submitted"
    row.visibility = "team"  # 提交即组内可见（§5.2）；private 边界不破
    row.submitted_at = now_utc()
    row.version += 1
    author_name = _author_name(uow, row.owner_id)
    _record_status_change(
        uow,
        row,
        actor_id=row.owner_id,
        patch={"status": "submitted", "visibility": "team"},
    )
    _audit_ok(
        uow,
        "report.submit",
        actor_id=row.owner_id,
        actor_name=author_name,
        review_id=row.id,
        detail=f"{row.kind} {row.period_start}~{row.period_end}",
    )
    uow.session.flush()

    label = "周报" if row.kind == "weekly" else "月报"
    body = f"{author_name or '成员'} 提交了 {row.period_start}~{row.period_end} 的{label}，待批注"
    for leader_id in _leader_ids_of(uow, row.owner_id):
        _notify(uow, leader_id, title="收到周报提交", body=body, source_id=row.id)
    return serialize_review(row)


def mark_reviewed(
    uow: UnitOfWork,
    actor: User,
    scope: Optional[Sequence[int]],
    review_id: int,
) -> dict:
    """组长标记已阅（submitted → reviewed，幂等）；不改批注、不发通知。"""
    row = _load_review(uow, review_id)
    _ensure_in_scope(row, scope)
    if row.status == "reviewed":
        return serialize_review(row)
    if row.status != "submitted":
        raise ConflictError(
            "仅已提交的周报可标记已阅",
            code="REVIEW_REVIEW_REQUIRES_SUBMITTED",
            details={"status": row.status},
        )
    row.status = "reviewed"
    row.version += 1
    _record_status_change(
        uow, row, actor_id=actor.id, patch={"status": "reviewed"}
    )
    _audit_ok(
        uow,
        "report.review",
        actor_id=actor.id,
        actor_name=actor.username,
        review_id=row.id,
    )
    uow.session.flush()
    return serialize_review(row)


# ── 批注 ──────────────────────────────────────────────────────────────
def _ensure_readable(row, actor: User, scope: Optional[Sequence[int]]) -> None:
    """批注可见：作者本人 / 组内监督者（report:review(group)+scope）/ 全局只读。
    正文前提 visibility='team'（M-06 private 规则不破）。"""
    if row.owner_id == actor.id:
        return
    if row.visibility != "team":
        raise ForbiddenRead("review")
    if has_permission(actor, "report:read(all)"):
        return
    if has_permission(actor, "report:review(group)"):
        _ensure_in_scope(row, scope)
        return
    raise ForbiddenRead("review")


def list_comments(
    uow: UnitOfWork,
    actor: User,
    scope: Optional[Sequence[int]],
    review_id: int,
) -> List[dict]:
    """线性批注流（按 id 升序；一期不做楼中楼，§三.3）。"""
    row = _load_review(uow, review_id)
    _ensure_readable(row, actor, scope)
    stmt = (
        select(ReportComment)
        .where(
            ReportComment.review_id == review_id,
            ReportComment.deleted_at.is_(None),
        )
        .order_by(ReportComment.id.asc())
    )
    comments = list(uow.session.execute(stmt).scalars().all())
    names = {c.owner_id: _author_name(uow, c.owner_id) for c in comments if c.owner_id}
    return [serialize_comment(c, names.get(c.owner_id, "")) for c in comments]


def add_comment(
    uow: UnitOfWork,
    actor: User,
    scope: Optional[Sequence[int]],
    review_id: int,
    body: str,
) -> dict:
    """组长/批注者写批注（§5.2）：落批注 + 通知作者；首条批注把状态置 reviewed。

    路由层已 require('report:review(group)')（boss/admin 只有只读批注，不在此列）。
    """
    row = _load_review(uow, review_id)
    _ensure_in_scope(row, scope)
    if row.owner_id == actor.id:
        raise ValidationError("不能批注自己的周报", code="REVIEW_COMMENT_SELF")
    if row.visibility != "team":
        raise ConflictError(
            "仅已提交（team 可见）的周报可批注",
            code="REVIEW_COMMENT_REQUIRES_TEAM",
            details={"visibility": row.visibility},
        )
    comment = ReportComment(review_id=row.id, body=body, owner_id=actor.id)
    uow.session.add(comment)
    uow.session.flush()
    if row.status == "submitted":
        # 首条批注 = 已阅（§5.2）；之后的批注不再动状态与 version
        row.status = "reviewed"
        row.version += 1
        _record_status_change(uow, row, actor_id=actor.id, patch={"status": "reviewed"})
    _audit_ok(
        uow,
        "report.comment",
        actor_id=actor.id,
        actor_name=actor.username,
        review_id=row.id,
        detail=f"comment_id={comment.id}",
    )
    _notify(
        uow,
        row.owner_id,
        title="收到周报批注",
        body=f"{_author_name(uow, actor.id) or '组长'}：{body[:120]}",
        source_id=row.id,
    )
    return serialize_comment(comment, _author_name(uow, actor.id))