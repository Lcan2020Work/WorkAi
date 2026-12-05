"""五角色演示种子（M4a 第 2 步，权限矩阵 §6.1）：7 账号 × 2 组，幂等。

用途：M4b 组长场景走查（L-00~L-12）的登录环境。账号表照 §6.1 原文固定；
密码每次运行随机生成并只打印一次，所有新建账号 must_change_password=true，
首登必须走 /auth/change-password——顺带把改密闭环真实走一遍。

安全断言（启动即查，干跑同样生效）：
1) 目标是生产库 `backend/data/worklog_data.db` → 拒绝；确认该库专用于演示后
   加 `--allow-auth-db` 双确认放行（路径 + 参数两道）；
2) `AUTH_ENABLED=false` → 拒绝：seed 出来的是登录账号，单机形态用不上，
   大概率是环境/库配错了。

TD-22（`users ↔ groups` FK 环）写入顺序，禁止「先填环再修环」：
  ① 建组时 `leader_id=NULL` → ② 建人时 `primary_group_id=NULL`
  → ③ 回填 `groups.leader_id` + `users.primary_group_id` + `group_members`。
组长的组内身份两处同步：`groups.leader_id` 与 `group_members.role_in_group='leader'`。

用法：
    python scripts/seed_roles_demo.py                    # 干跑（默认）：只打印计划
    python scripts/seed_roles_demo.py --apply            # 写入演示库
    python scripts/seed_roles_demo.py --apply --allow-auth-db   # 生产库双确认放行

推荐演示库单独指：
    DATABASE_PATH=backend/data/demo_auth.db  AUTH_ENABLED=true
"""

import argparse
import secrets
import sqlite3
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.engine import session_scope  # noqa: E402
from app.db.models import Group, GroupMember, Role, User  # noqa: E402
from app.services import audit  # noqa: E402

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DB = (BACKEND_ROOT / "data" / "worklog_data.db").resolve()

# §6.1 固定账号表：账号 / 角色 / 组 / 用途
GROUPS = (
    {"name": "研发组", "code": "rd"},
    {"name": "市场组", "code": "mkt"},
)

USERS = (
    {
        "username": "zhang.lei",
        "display_name": "张雷",
        "role": Role.LEADER.value,
        "group": "rd",
        "job_title": "研发组长",
    },
    {
        "username": "li.si",
        "display_name": "李四",
        "role": Role.MEMBER.value,
        "group": "rd",
        "job_title": None,
    },
    {
        "username": "wang.wu",
        "display_name": "王五",
        "role": Role.MEMBER.value,
        "group": "rd",
        "job_title": None,
    },
    {
        "username": "zhao.liu",
        "display_name": "赵六",
        "role": Role.MEMBER.value,
        "group": "mkt",
        "job_title": None,
    },
    {
        "username": "wang.zong",
        "display_name": "王总",
        "role": Role.BOSS.value,
        "group": None,
        "job_title": None,
    },
    {
        "username": "admin",
        "display_name": "管理员",
        "role": Role.ADMIN.value,
        "group": None,
        "job_title": None,
    },
    {
        "username": "root",
        "display_name": "超级管理员",
        "role": Role.SUPER_ADMIN.value,
        "group": None,
        "job_title": None,
    },
)

# 组长 → 组（groups.leader_id 与 group_members.role_in_group 两处同步的唯一真源）
GROUP_LEADERS = {"rd": "zhang.lei"}

# 剔除易混淆字符（0/O/1/l/I），演示密码要能手输
_PASSWORD_CHARS = "".join(c for c in string.ascii_letters + string.digits if c not in "0O1lI")


def _demo_password(length: int = 12) -> str:
    return "".join(secrets.choice(_PASSWORD_CHARS) for _ in range(length))


def _schema_ready(path: Path) -> bool:
    """目标库是否已有应用表结构：干跑不建表（不写库），apply 前补一次 init。"""
    if not path.exists():
        return False
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        return bool(row and row[0])
    finally:
        conn.close()


def _guard_target(allow_auth_db: bool) -> Path:
    """两道断言：生产库拒绝 + 登录形态要求（干跑同样执行，尽早暴露配错环境）。"""
    settings = get_settings()
    path = Path(settings.sqlite_abspath).resolve()
    if path == PRODUCTION_DB and not allow_auth_db:
        raise SystemExit(
            f"拒绝向生产库 seed 演示账号：{path}\n"
            "  - 演示账号只应进专门的演示库：DATABASE_PATH=backend/data/demo_auth.db\n"
            "  - 确认该库就是演示专用后，加 --allow-auth-db 再跑。"
        )
    if not settings.auth_enabled:
        raise SystemExit(
            "目标环境未开启登录形态（AUTH_ENABLED=false）：\n"
            "  演示账号是登录账号，单机形态用不上——大概率是环境配错了。\n"
            "  先设置 AUTH_ENABLED=true（与 DATABASE_PATH 指向同一演示库）再跑。"
        )
    return path


def _seed(password: str, apply: bool, schema_ready: bool = True) -> dict:
    """按 TD-22 顺序建组建人再互绑；`apply=False` 只查不写。"""
    stats = {"groups_new": 0, "groups_exist": 0, "users_new": 0, "users_exist": 0, "members_new": 0}
    group_state: dict[str, str] = {}
    user_state: dict[str, str] = {}
    group_ids: dict[str, int] = {}
    user_ids: dict[str, int] = {}

    if not schema_ready:
        # 干跑场景：库还没建表，全部按「将新建」出计划（--apply 会先建表）
        for spec in GROUPS:
            stats["groups_new"] += 1
            group_state[spec["code"]] = "新建"
        for spec in USERS:
            stats["users_new"] += 1
            user_state[spec["username"]] = "新建"
        return {"stats": stats, "groups": group_state, "users": user_state, "root_id": None}

    with session_scope() as session:
        # ① 建组：leader_id 留空（TD-22：环只能先断后连，禁止先填环再修环）
        for spec in GROUPS:
            group = session.execute(select(Group).where(Group.name == spec["name"])).scalar_one_or_none()
            if group is None:
                stats["groups_new"] += 1
                group_state[spec["code"]] = "新建"
                if apply:
                    group = Group(name=spec["name"], code=spec["code"], leader_id=None)
                    session.add(group)
                    session.flush()
            else:
                stats["groups_exist"] += 1
                group_state[spec["code"]] = "已存在"
            if group is not None:
                group_ids[spec["code"]] = int(group.id)

        # ② 建人：primary_group_id 留空；新建账号统一临时密码 + 首登改密标记
        for spec in USERS:
            user = session.execute(select(User).where(User.username == spec["username"])).scalar_one_or_none()
            if user is None:
                stats["users_new"] += 1
                user_state[spec["username"]] = "新建"
                if apply:
                    user = User(
                        username=spec["username"],
                        display_name=spec["display_name"],
                        role=spec["role"],
                        job_title=spec["job_title"],
                        password_hash=hash_password(password),
                        must_change_password=True,
                        primary_group_id=None,
                        is_virtual=False,
                    )
                    session.add(user)
                    session.flush()
            else:
                # 已存在账号一律不动密码/角色——幂等重跑不把演示密码强加给旧账号
                stats["users_exist"] += 1
                user_state[spec["username"]] = "已存在"
            if user is not None:
                user_ids[spec["username"]] = int(user.id)

        if apply:
            # ③ 回填互绑（TD-22 的「先断后连」第二步）+ 组成员关系
            for spec in USERS:
                group_code = spec["group"]
                if group_code is None:
                    continue
                user = session.get(User, user_ids[spec["username"]])
                user.primary_group_id = group_ids[group_code]
                member = session.execute(
                    select(GroupMember).where(
                        GroupMember.group_id == group_ids[group_code],
                        GroupMember.user_id == user.id,
                    )
                ).scalar_one_or_none()
                if member is None:
                    session.add(
                        GroupMember(
                            group_id=group_ids[group_code],
                            user_id=user.id,
                            role_in_group=(
                                Role.LEADER.value
                                if GROUP_LEADERS.get(group_code) == spec["username"]
                                else Role.MEMBER.value
                            ),
                        )
                    )
                    stats["members_new"] += 1
            for code, username in GROUP_LEADERS.items():
                session.get(Group, group_ids[code]).leader_id = user_ids[username]

    return {
        "stats": stats,
        "groups": group_state,
        "users": user_state,
        "root_id": user_ids.get("root") if apply else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="五角色演示种子（权限矩阵 §6.1）")
    parser.add_argument("--apply", action="store_true", help="真正写入（不加就只打印计划）")
    parser.add_argument("--allow-auth-db", action="store_true", help="生产库路径也允许写入（双确认）")
    args = parser.parse_args()

    path = _guard_target(args.allow_auth_db)
    password = _demo_password()

    schema_ready = _schema_ready(path)
    if args.apply and not schema_ready:
        from app.db import repository as repo
        from app.db.engine import init_models

        repo.init_db()
        init_models()
        schema_ready = True
        print("目标库尚未初始化：已按现有迁移/模型建表。")
    elif not schema_ready:
        print("目标库尚未初始化（无 users 表）：--apply 时会先建表再写入。")

    print(f"目标库：{path}")
    print(f"模式：{'写入' if args.apply else '干跑（未写库，加 --apply 才写）'}")
    print(f"演示密码：{password}（仅对本次新建账号生效；已存在账号保持原密码）")

    result = _seed(password, args.apply, schema_ready)
    stats = result["stats"]

    print("组计划：")
    for spec in GROUPS:
        leader = GROUP_LEADERS.get(spec["code"], "—")
        print(f"  {spec['name']}（{spec['code']}） leader={leader}  {result['groups'][spec['code']]}")
    print("账号计划：")
    for spec in USERS:
        group = spec["group"] or "—"
        print(
            f"  {spec['username']:<10} {spec['role']:<11} 组={group:<4} {result['users'][spec['username']]}"
        )

    verb = "新建" if args.apply else "将新建"
    skip = (
        ""
        if not (stats["groups_exist"] or stats["users_exist"])
        else f"，已存在跳过 组 {stats['groups_exist']} / 账号 {stats['users_exist']}"
    )
    print(
        f"结果：{verb}组 {stats['groups_new']} 个、账号 {stats['users_new']} 个"
        f"{'、成员关系 ' + str(stats['members_new']) + ' 条' if args.apply else ''}{skip}"
    )

    if args.apply:
        audit.record(
            "admin.seed_roles",
            actor_id=result["root_id"],
            actor_name="root",
            target_type="users",
            detail=(
                f"五角色演示种子：新建组 {stats['groups_new']} / 账号 {stats['users_new']}"
                f" / 成员关系 {stats['members_new']}；已存在跳过 组 {stats['groups_exist']}"
                f" / 账号 {stats['users_exist']}。全部新建账号首登强制改密。"
            ),
        )
        print("已写入。演示密码只显示本次；忘记后可在演示库重跑并手动重置，或删除演示库重建。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
