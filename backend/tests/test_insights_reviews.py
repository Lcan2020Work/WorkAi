"""M4b-C 组长看板 / 周报提交批注 / 每日作业用例。

三块被测面（AI助手与数据管理 §5.1 / §5.2 / §5.3）：
1. `GET /insights/members/today`：范围复用 `scope_owner_ids`、数字复用 /overview 谓词、
   leader 无组 → 空列表 + `meta.note='no_group'`（绝不退化成全员）、member → 403；
2. 周报状态机 draft → final → submitted → reviewed：submit 仅本人 + 仅 final +
   强制 team 可见 + 通知组长；批注仅组长可写、首条自动置 reviewed；审计三件套
   `report.submit` / `report.review` / `report.comment` 逐条断言；
3. 每日作业：09:30 逾期提醒 / 18:30 复盘提醒的本人通知 + 组长摘要、同日幂等
   （`app_settings['job_done:<name>:<date>']`）与 run_due 到点判定。

口径纪律：逾期 = `open_until` 的 overdue_count（未完结且 work_date < today）；
完成 = `done_between`（COALESCE(completed_at, updated_at) 半开区间）；复盘成稿 =
daily status ∈ final/submitted/reviewed——全部与生产谓词同源，不在这里另立 SQL。
"""

from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy import select

from app.core import clock, security
from app.db.engine import session_scope
from app.db.models import (
    AuditLog,
    ChangeLog,
    Group,
    GroupMember,
    Notification,
    Review,
    Task,
    User,
)
from app.db.models.base import now_utc
from app.services import jobs

PASSWORD = "Passw0rd-123"


# ── 公共零件（与 test_permissions.py 同款，避免两套夹具漂移）────────────
def _create_user(username="alice", role="member", **overrides) -> int:
    with session_scope() as session:
        user = User(
            username=username,
            display_name=username.title(),
            role=role,
            password_hash=security.hash_password(PASSWORD),
            **overrides,
        )
        session.add(user)
        session.flush()
        return int(user.id)


def _login(client, username="alice"):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD, "device_name": "pytest"},
    ).json()["data"]["access_token"]


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_group(name: str, leader_id: Optional[int], member_ids: list[int]) -> int:
    with session_scope() as session:
        group = Group(name=name, leader_id=leader_id)
        session.add(group)
        session.flush()
        for uid in ([leader_id] if leader_id else []) + member_ids:
            session.add(
                GroupMember(
                    group_id=group.id,
                    user_id=uid,
                    role_in_group="leader" if uid == leader_id else "member",
                )
            )
        return int(group.id)


def _make_task(
    owner_id: int,
    title: str,
    *,
    status: str = "todo",
    work_date: Optional[date] = None,
    spent_min: int = 0,
    completed_at: Optional[datetime] = None,
) -> int:
    with session_scope() as session:
        task = Task(
            title=title,
            owner_id=owner_id,
            status=status,
            work_date=work_date or clock.local_today(),
            spent_min=spent_min,
            completed_at=completed_at,
        )
        session.add(task)
        session.flush()
        return int(task.id)


def _make_review(
    owner_id: int,
    *,
    kind: str = "weekly",
    status: str = "final",
    visibility: str = "private",
    day: Optional[date] = None,
) -> int:
    day = day or clock.local_today()
    with session_scope() as session:
        row = Review(
            owner_id=owner_id,
            kind=kind,
            period_start=day,
            period_end=day,
            sections={"one_line": "一句话"},
            content="正文",
            visibility=visibility,
            status=status,
            source="manual",
            submitted_at=now_utc() if status in ("submitted", "reviewed") else None,
        )
        session.add(row)
        session.flush()
        return int(row.id)


def _audits(*, result: Optional[str] = None, action: Optional[str] = None):
    with session_scope() as session:
        stmt = select(AuditLog).order_by(AuditLog.id)
        if result:
            stmt = stmt.where(AuditLog.result == result)
        if action:
            stmt = stmt.where(AuditLog.action == action)
        return list(session.execute(stmt).scalars())


def _notifications(*, user_id: Optional[int] = None, source_type: Optional[str] = None):
    with session_scope() as session:
        stmt = select(Notification).order_by(Notification.id)
        if user_id is not None:
            stmt = stmt.where(Notification.user_id == user_id)
        if source_type:
            stmt = stmt.where(Notification.source_type == source_type)
        return list(session.execute(stmt).scalars())


# ── 1. 看板 /insights/members/today ──────────────────────────────────
def test_insights_member_forbidden(auth_env, client):
    """member 无 insight:* → 403 ACL_DENIED + denied 审计（action=声明序第一个权限点）。"""
    member_id = _create_user(username="m4c_member", role="member")
    headers = _bearer(_login(client, "m4c_member"))

    resp = client.get("/api/v1/insights/members/today", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ACL_DENIED"

    denied = _audits(result="denied", action="insight:view(group)")
    assert any(a.actor_id == member_id for a in denied)


def test_insights_leader_no_group_returns_note(auth_env, client):
    """leader 无组可依 → 空列表 + meta.note='no_group'（不退化成自己的单人视图）。"""
    _create_user(username="m4c_solo_leader", role="leader")
    headers = _bearer(_login(client, "m4c_solo_leader"))

    resp = client.get("/api/v1/insights/members/today", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"] == []
    assert body["meta"]["note"] == "no_group"


def test_insights_leader_scope_counts(auth_env, client):
    """leader 看板：组内成员逐个套 /overview 谓词；跨组不出现；数字与口径一致。"""
    leader = _create_user(username="m4c_leader", role="leader")
    li = _create_user(username="m4c_li", role="member")
    wu = _create_user(username="m4c_wu", role="member")
    zhao = _create_user(username="m4c_zhao", role="member")
    _make_group("m4c-研发组", leader, [li, wu])
    _make_group("m4c-市场组", None, [zhao])

    today = clock.local_today()
    yesterday = today - timedelta(days=1)
    # li：今日完成 1 + 逾期 1 + 专注 25 分钟 + 今日 daily 已定稿
    _make_task(li, "今天做完的", status="done", completed_at=now_utc())
    _make_task(li, "昨天欠的", status="todo", work_date=yesterday)
    _make_task(li, "专注的花生", status="todo", spent_min=25)
    _make_review(li, kind="daily", status="final")
    # 跨组逾期：不得计入任何组内成员
    _make_task(zhao, "跨组欠账", status="todo", work_date=yesterday)

    headers = _bearer(_login(client, "m4c_leader"))
    resp = client.get("/api/v1/insights/members/today", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["meta"] is None  # 有组 → 无 note
    rows = {item["user_id"]: item for item in body["data"]}
    assert set(rows) == {leader, li, wu}  # 跨组 zhao 不出现（含 leader 自己）

    li_row = rows[li]
    assert li_row["done_today"] == 1
    assert li_row["open_overdue"] == 1
    assert li_row["focus_min_today"] == 25
    assert li_row["review_submitted_today"] is True
    assert li_row["last_activity_at"] is not None

    wu_row = rows[wu]
    assert wu_row["done_today"] == 0
    assert wu_row["open_overdue"] == 0
    assert wu_row["focus_min_today"] == 0
    assert wu_row["review_submitted_today"] is False
    assert wu_row["last_activity_at"] is None


def test_insights_boss_sees_all_active(auth_env, client):
    """boss（all 范围）→ 全员 active 且非 virtual；virtual 占位账号不发看板行。"""
    boss = _create_user(username="m4c_boss", role="boss")
    m1 = _create_user(username="m4c_m1", role="member")
    m2 = _create_user(username="m4c_m2", role="leader")
    _create_user(username="m4c_local", role="super_admin", is_virtual=True)

    headers = _bearer(_login(client, "m4c_boss"))
    resp = client.get("/api/v1/insights/members/today", headers=headers)
    assert resp.status_code == 200
    ids = {item["user_id"] for item in resp.json()["data"]}
    assert ids == {boss, m1, m2}


# ── 2. 周报提交状态机 ────────────────────────────────────────────────
def test_submit_requires_final_kind_and_owner(auth_env, client):
    """submit 三道闸：仅周/月报（daily 422）、仅 final（draft 409）、仅作者本人（403+审计）。"""
    author = _create_user(username="m4c_author", role="member")
    other = _create_user(username="m4c_other", role="member")
    _create_user(username="m4c_leader", role="leader")

    draft_id = _make_review(author, kind="weekly", status="draft")
    daily_id = _make_review(author, kind="daily", status="final")

    headers = _bearer(_login(client, "m4c_author"))
    resp = client.post(f"/api/v1/reviews/{draft_id}/submit", headers=headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "REVIEW_SUBMIT_REQUIRES_FINAL"

    resp = client.post(f"/api/v1/reviews/{daily_id}/submit", headers=headers)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "REVIEW_SUBMIT_KIND"

    other_headers = _bearer(_login(client, "m4c_other"))
    resp = client.post(f"/api/v1/reviews/{draft_id}/submit", headers=other_headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ACL_DENIED"
    denied = _audits(result="denied", action="report:submit")
    assert any(a.actor_id == other and a.target_id == str(draft_id) for a in denied)


def test_submit_success_team_visibility_notify_idempotent(auth_env, client):
    """final → submitted：强制 team 可见 + submitted_at + version+1 + 通知组长 +
    审计 report.submit + change_log；重复提交幂等（不改事实、不重复通知）。"""
    author = _create_user(username="m4c_author", role="member")
    leader = _create_user(username="m4c_leader", role="leader")
    _make_group("m4c-研发组", leader, [author])
    review_id = _make_review(author, kind="weekly", status="final", visibility="private")

    headers = _bearer(_login(client, "m4c_author"))
    before = client.get(f"/api/v1/reviews/{review_id}", headers=headers).json()["data"]

    resp = client.post(f"/api/v1/reviews/{review_id}/submit", headers=headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["status"] == "submitted"
    assert data["visibility"] == "team"  # 提交即组内可见（private 边界不破）
    assert data["submitted_at"] is not None
    assert data["version"] == before["version"] + 1

    # 通知：组长的收件箱出现一条 review 通知
    leader_notes = _notifications(user_id=leader, source_type="review")
    assert len(leader_notes) == 1
    assert "周报" in leader_notes[0].title

    # 审计 + change_log（状态机字段进 sync，D-24）
    ok = _audits(action="report.submit", result="ok")
    assert any(a.actor_id == author and a.target_id == str(review_id) for a in ok)
    with session_scope() as session:
        log = session.execute(
            select(ChangeLog).where(
                ChangeLog.entity_type == "review",
                ChangeLog.entity_id == str(review_id),
                ChangeLog.op == "update",
            )
        ).scalar_one()
        assert log.patch["status"] == "submitted"
        assert log.patch["visibility"] == "team"
        assert log.actor_id == author

    # 幂等：再提交不改 submitted_at / version，也不重复通知
    again = client.post(f"/api/v1/reviews/{review_id}/submit", headers=headers)
    assert again.status_code == 200
    assert again.json()["data"]["submitted_at"] == data["submitted_at"]
    assert again.json()["data"]["version"] == data["version"]
    assert len(_notifications(user_id=leader, source_type="review")) == 1


def test_review_status_permission_matrix(auth_env, client):
    """标记已阅：member/boss → 403+denied；leader 组内 → 200 幂等 + 审计 report.review。"""
    author = _create_user(username="m4c_author", role="member")
    leader = _create_user(username="m4c_leader", role="leader")
    _create_user(username="m4c_boss", role="boss")
    _make_group("m4c-研发组", leader, [author])
    review_id = _make_review(author, kind="weekly", status="submitted", visibility="team")

    payload = {"status": "reviewed"}
    for username in ("m4c_author", "m4c_boss"):
        headers = _bearer(_login(client, username))
        resp = client.patch(f"/api/v1/reviews/{review_id}/status", json=payload, headers=headers)
        assert resp.status_code == 403, username
        assert resp.json()["error"]["code"] == "ACL_DENIED"
    assert _audits(result="denied", action="report:review(group)")

    leader_headers = _bearer(_login(client, "m4c_leader"))
    resp = client.patch(
        f"/api/v1/reviews/{review_id}/status", json=payload, headers=leader_headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "reviewed"
    ok = _audits(action="report.review", result="ok")
    assert any(a.actor_id == leader and a.target_id == str(review_id) for a in ok)

    # 幂等：重复标记 200 且状态不变
    again = client.patch(
        f"/api/v1/reviews/{review_id}/status", json=payload, headers=leader_headers
    )
    assert again.status_code == 200
    assert again.json()["data"]["status"] == "reviewed"


# ── 3. 批注流 ────────────────────────────────────────────────────────
def test_comment_flow_leader_only_and_auto_reviewed(auth_env, client):
    """批注：仅组长可写（作者/boss 403）；首条自动置 reviewed；作者可读、组外成员 403、
    boss 只读可见；每条批注通知作者 + 审计 report.comment。"""
    author = _create_user(username="m4c_author", role="member")
    leader = _create_user(username="m4c_leader", role="leader")
    _create_user(username="m4c_outsider", role="member")
    _create_user(username="m4c_boss", role="boss")
    _make_group("m4c-研发组", leader, [author])
    review_id = _make_review(author, kind="weekly", status="submitted", visibility="team")

    # 非组长写批注：作者本人（无权限点）与 boss（只读）都 403
    for username in ("m4c_author", "m4c_boss"):
        headers = _bearer(_login(client, username))
        resp = client.post(
            f"/api/v1/reviews/{review_id}/comments", json={"body": "灌水"}, headers=headers
        )
        assert resp.status_code == 403, username
        assert resp.json()["error"]["code"] == "ACL_DENIED"

    # 组长第一条批注：201 + 状态自动 submitted → reviewed
    leader_headers = _bearer(_login(client, "m4c_leader"))
    resp = client.post(
        f"/api/v1/reviews/{review_id}/comments",
        json={"body": "本周推进清晰，下周把评审前置"},
        headers=leader_headers,
    )
    assert resp.status_code == 201
    first = resp.json()["data"]
    assert first["body"] == "本周推进清晰，下周把评审前置"
    assert first["author_name"] == "M4C_Leader"
    state = client.get(f"/api/v1/reviews/{review_id}", headers=_bearer(_login(client, "m4c_author")))
    assert state.json()["data"]["status"] == "reviewed"

    # 第二条批注：状态保持 reviewed（version 不再变），批注按 id 升序
    resp = client.post(
        f"/api/v1/reviews/{review_id}/comments",
        json={"body": "补充：周报模板可复用"},
        headers=leader_headers,
    )
    assert resp.status_code == 201
    listed = client.get(
        f"/api/v1/reviews/{review_id}/comments", headers=_bearer(_login(client, "m4c_author"))
    )
    assert listed.status_code == 200
    items = listed.json()["data"]
    assert [c["body"] for c in items] == ["本周推进清晰，下周把评审前置", "补充：周报模板可复用"]
    assert [c["id"] for c in items] == sorted(c["id"] for c in items)

    # 通知作者两条 + 审计两条
    author_notes = _notifications(user_id=author, source_type="review")
    assert len(author_notes) == 2
    assert all("批注" in n.title for n in author_notes)
    ok = _audits(action="report.comment", result="ok")
    assert len([a for a in ok if a.target_id == str(review_id)]) == 2

    # 读权限：boss（report:read(all)）只读可见；组外 member → 403 + denied
    boss_view = client.get(
        f"/api/v1/reviews/{review_id}/comments", headers=_bearer(_login(client, "m4c_boss"))
    )
    assert boss_view.status_code == 200
    outsider_view = client.get(
        f"/api/v1/reviews/{review_id}/comments",
        headers=_bearer(_login(client, "m4c_outsider")),
    )
    assert outsider_view.status_code == 403
    assert outsider_view.json()["error"]["code"] == "ACL_DENIED"
    assert _audits(result="denied", action="report:read(body)")

    # 不能批注自己：组长自己的已提交周报
    own_id = _make_review(leader, kind="weekly", status="submitted", visibility="team")
    self_resp = client.post(
        f"/api/v1/reviews/{own_id}/comments", json={"body": "自评"}, headers=leader_headers
    )
    assert self_resp.status_code == 422
    assert self_resp.json()["error"]["code"] == "REVIEW_COMMENT_SELF"


def test_comment_requires_team_visibility(auth_env, client):
    """未提交（final/private）的复盘不允许批注：409 REVIEW_COMMENT_REQUIRES_TEAM。"""
    author = _create_user(username="m4c_author", role="member")
    leader = _create_user(username="m4c_leader", role="leader")
    _make_group("m4c-研发组", leader, [author])
    review_id = _make_review(author, kind="weekly", status="final", visibility="private")

    leader_headers = _bearer(_login(client, "m4c_leader"))
    resp = client.post(
        f"/api/v1/reviews/{review_id}/comments", json={"body": "越早越好"}, headers=leader_headers
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "REVIEW_COMMENT_REQUIRES_TEAM"


# ── 4. 每日作业（services/jobs.py）──────────────────────────────────
def test_jobs_overdue_alerts_idempotent(db):
    """09:30 逾期提醒：本人汇总 + 组长摘要；同日重跑 already_done 不重复发。"""
    leader = _create_user(username="m4c_leader", role="leader")
    li = _create_user(username="m4c_li", role="member")
    _make_group("m4c-研发组", leader, [li])
    today = clock.local_today()
    _make_task(li, "昨天欠的", status="todo", work_date=today - timedelta(days=1))

    first = jobs.run("overdue_alerts", today)
    assert first["status"] == "done"
    assert first["members_notified"] == 1
    assert first["leaders_notified"] == 1

    second = jobs.run("overdue_alerts", today)
    assert second["status"] == "already_done"

    # 本人 1 条 + 组长 1 条摘要，重跑后条数不变
    li_notes = _notifications(user_id=li, source_type="job")
    leader_notes = _notifications(user_id=leader, source_type="job")
    assert len(li_notes) == 1
    assert "1 项逾期" in li_notes[0].title
    assert len(leader_notes) == 1
    assert "逾期提醒" in leader_notes[0].title


def test_jobs_review_reminder_skips_final(db):
    """18:30 复盘提醒：成稿者（final/submitted/reviewed）不发；未写者本人 + 组长摘要。"""
    leader = _create_user(username="m4c_leader", role="leader")
    li = _create_user(username="m4c_li", role="member")
    wu = _create_user(username="m4c_wu", role="member")
    _make_group("m4c-研发组", leader, [li, wu])
    today = clock.local_today()
    _make_review(wu, kind="daily", status="final", day=today)  # wu 已定稿

    result = jobs.run("review_reminder", today)
    assert result["status"] == "done"
    # 未写者 = li + leader（leader 自己也要写复盘）
    assert result["members_notified"] == 2

    assert len(_notifications(user_id=li, source_type="job")) == 1
    assert _notifications(user_id=wu, source_type="job") == []  # 成稿者不打扰
    leader_notes = [n for n in _notifications(user_id=leader, source_type="job") if "未写" in n.title]
    assert len(leader_notes) == 1  # 组长摘要（覆盖 li；leader 自己自救不发）


def test_run_due_respects_schedule(db):
    """keeper 巡检：未到点不跑；09:30 后补 overdue；同日已跑不重复。

    TD-37 起第三作业 recurrence_topup（固定 00:05）也在 JOB_NAMES 里：
    00:01 未到点不跑，10:00 与 overdue 同轮补跑。
    """
    li = _create_user(username="m4c_li", role="member")
    today = clock.local_today()
    _make_task(li, "昨天欠的", status="todo", work_date=today - timedelta(days=1))

    assert jobs.run_due(now=datetime.combine(today, time(0, 1))) == []

    at_ten = jobs.run_due(now=datetime.combine(today, time(10, 0)))
    assert [item["job"] for item in at_ten] == ["overdue_alerts", "recurrence_topup"]
    assert at_ten[0]["status"] == "done"

    # 已跑过的作业不再执行；18:30 未到，复盘提醒仍不跑
    assert jobs.run_due(now=datetime.combine(today, time(10, 1))) == []
    at_night = jobs.run_due(now=datetime.combine(today, time(19, 0)))
    assert [item["job"] for item in at_night] == ["review_reminder"]