"""projects 同名去重 + 补 (owner_id, name) 部分唯一索引

Revision ID: 0003_project_name_unique
Revises: 0002_data_bridge
Create Date: 2026-12-01

起因（生产库实测）：`project_repo.get_or_create_by_name` 按名取项目，用的却是
`scalar_one_or_none()`；而 projects 表只有 `UNIQUE(code)`，`(owner_id, name)` 没有
任何唯一保证。并发 get-or-create 静默写出两行同名（2026-12-01 生产库 id=7/8
「冒烟项目」，相差 42ms），此后**该项目每一次建单都 500**，不手工改库永远好不了。

本迁移做两件事，顺序不能反：先合并重复行，再建唯一索引——
反了会直接 IntegrityError 建不上。

为什么合并时不补写 change_log：同步层目前只接了 `entity='task'`
（其它实体 push 时报 SYNC_ENTITY_UNSUPPORTED），projects 本身不进变更流；
tasks.project_id 的指向变化属于服务端内部的归属修正，不是一次需要同步的字段写入。
将来 projects 接入同步时，这个迁移需要一并补记，届时请按 change_log 契约重写。
"""

import sqlalchemy as sa
from alembic import context, op

revision = "0003_project_name_unique"
down_revision = "0002_data_bridge"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_project_owner_name_active"


def upgrade() -> None:
    if context.is_offline_mode():
        # 合并重复行要读行、补索引要先 get_indexes，均无法在 MockConnection 上渲染。
        # 干净库在线路径无 DDL / 无数据变更（0001 走 create_all 用当前模型已建出
        # 部分唯一索引，下方 get_indexes 判断会跳过），离线整段跳过与在线干净库结果一致。
        # 已知取舍：从 ≤0002 旧备份预览升级时，离线脚本不含本索引 DDL——在线升级
        # 不受影响（get_indexes 判断照常补建）。--sql 输出仅作预览，不作为执行脚本
        # （套用会让版本 stamp 到 head 而索引永久缺失）。
        return
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("projects"):
        return  # 干净库由 create_all / 0001 基线带上索引，这里无需处理

    # 1) 合并同名重复：最小 id 当存活行（与 get_or_create_by_name 的 order_by(id) 一致，
    #    保证迁移前后「同一个名字落到同一个 id」，不改变已有 task 的归属语义）。
    dup_groups = bind.execute(
        sa.text(
            "SELECT owner_id, name FROM projects WHERE deleted_at IS NULL"
            " GROUP BY owner_id, name HAVING COUNT(*) > 1"
        )
    ).fetchall()

    merged = 0
    for owner_id, name in dup_groups:
        # owner_id 可空，NULL 不参与 `=` 比较，必须单独走 IS NULL 分支
        # （也不能写 `owner_id IS :o`：SQLite 吃，PostgreSQL 不吃，两边要兼容）。
        if owner_id is None:
            owner_clause, owner_params = "owner_id IS NULL", {}
        else:
            owner_clause, owner_params = "owner_id = :o", {"o": owner_id}
        ids = [
            row[0]
            for row in bind.execute(
                sa.text(
                    "SELECT id FROM projects WHERE deleted_at IS NULL"
                    f" AND name = :n AND {owner_clause} ORDER BY id"
                ),
                {"n": name, **owner_params},
            )
        ]
        keeper, losers = ids[0], ids[1:]
        # 逐号命名参数：`text()` 里不能混用 `?` 与 `:name`，也不能把位置参数混进 dict
        ph = ",".join(f":loser{i}" for i in range(len(losers)))
        loser_params = {f"loser{i}": v for i, v in enumerate(losers)}
        # 先改挂再删：tasks.project_id 是 ON DELETE SET NULL，顺序反了会把任务甩成无项目
        bind.execute(
            sa.text(f"UPDATE tasks SET project_id = :keep WHERE project_id IN ({ph})"),
            {"keep": keeper, **loser_params},
        )
        bind.execute(
            sa.text(f"DELETE FROM projects WHERE id IN ({ph})"),
            loser_params,
        )
        merged += len(losers)

    # 2) 补唯一索引：部分索引，只约束未软删的行（软删后重建同名必须允许）。
    # 必须先查存在性：0001 基线走的是 `create_all`，而模型里已经声明了这个索引，
    # 所以 `downgrade base` → `upgrade head` 第二轮时索引已被 0001 建好，
    # 再 create_index 会报“索引已存在”→直接打断 M0 红线用例 5（迁移可反复执行）。
    existing = {ix["name"] for ix in sa.inspect(bind).get_indexes("projects")}
    if INDEX_NAME not in existing:
        op.create_index(
            INDEX_NAME,
            "projects",
            ["owner_id", "name"],
            unique=True,
            sqlite_where=sa.text("deleted_at IS NULL"),
            postgresql_where=sa.text("deleted_at IS NULL"),
        )
    print(
        f"[0003] 合并同名项目重复行 {merged} 条（{len(dup_groups)} 组），"
        f"索引 {INDEX_NAME} {'已存在' if INDEX_NAME in existing else '已新建'}"
    )


def downgrade() -> None:
    if context.is_offline_mode():
        # drop_index 依赖 get_indexes 判断存在性，无法离线求值；与 upgrade 对称跳过。
        return
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("projects"):
        return
    # 索引可安全回退；已合并的重复行不做还原（没有还原依据，硬造反而制造孤儿）
    existing = {ix["name"] for ix in sa.inspect(bind).get_indexes("projects")}
    if INDEX_NAME in existing:
        op.drop_index(INDEX_NAME, table_name="projects")
