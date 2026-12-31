# 领域模型与数据字典（Architecture · Domain）

> 对应需求 3–10、13。决策依据见 [ADR-003/006/011](ADR.md)。
> 代码即事实：模型在 `backend/app/db/models/`，迁移在 `backend/app/db/migrations/versions/`。
> 本文与代码不一致时**以代码为准并立即修订本文**。

## 一、边界与现状

M0-A 起步时只有三个上下文的最小必要表（Identity 结构、Execution 主体、Sync 协议）；截至 M4b（2026-12-09）全部上下文的表已落地：

| 上下文 | 已就位 | 计划新增（里程碑） |
| --- | --- | --- |
| Identity | `users` `groups` `group_members` `audit_logs` `refresh_tokens` `app_settings` | — |
| Execution | `projects` `tasks` `task_subtasks` `tags` `task_tags` `time_entries` | `outcomes`（M1，或先由 `tasks.outcome_flags` 投影） |
| Sync | `change_log` `sync_conflicts` `sync_devices` `notifications` | `backup_snapshots`（M5） |
| Schedule | `events` | `recurrences`（M2 未单独立表：周期规则以 `events.ext` 承载） |
| Capture | `captures` | — |
| Knowledge | `materials` `file_roots` `file_nodes` `documents` `document_versions` `document_stats` + FTS5 `search_index*` | `document_shares`（M6，按需） |
| Review | `reviews`（四态） `report_comments` `experience` `ranking_snapshot` | `reports`（未单独立表，周报即 `reviews.kind=weekly`） |
| Assistant | `conversations` `assistant_messages` | — |
| Automation | legacy `workflow_rules` `workflow_events` | 迁入作业引擎 v2（`app/services/jobs.py`，**无 `jobs` 表**，幂等键落 `app_settings`） |
| Workspace | `projects.root_path/open_command` `file_roots` | — |

当前库内共 **35 张业务表**（30 张 ORM 模型表 + 5 张 legacy），不含 `alembic_version`/`sqlite_sequence` 与 6 张 FTS5 `search_index*` 影子表；2026-12-09 真库升级至 `0010_users_ext` 后实测。5 张 legacy：`log_entries` `subtasks` `templates` `workflow_rules` `workflow_events`。

## 二、Baseline：所有业务表的统一骨架

```python
class Baseline(TimestampMixin, OwnerMixin, SoftDeleteMixin, VersionMixin, ExtMixin): ...
```

| 字段 | 类型 | 为什么必须有 |
| --- | --- | --- |
| `created_at` / `updated_at` | DateTime（UTC naive）：ORM 写入走 `now_utc()`，**带微秒**；`server_default=CURRENT_TIMESTAMP` 只兜 raw SQL（秒精度） | 增量同步与排序；UTC 统一避免多端时区错乱。比较时间戳时不能假设两边精度一致 |
| `owner_id` | FK→users.id（SET NULL） | 需求 9 的多用户隔离；**第一张表就带**，避免历史数据无法归属（ADR-007） |
| `deleted_at` | DateTime，可空 | 软删除 → 撤销、回收站、同步墓碑；删除也是"变更"而非消失（需求 13） |
| `version` | Integer，默认 1 | 乐观锁 → 冲突检测（`base_version` 不符即 409） |
| `ext` | JSON | 模块私有扩展位，避免小字段频繁改表 |

非 Baseline 表（`tags` `users` `groups` `group_members` `audit_logs` `sync_*` `change_log` `notifications`）只继承 `TimestampMixin` 或裸 `Base`，因为它们不是用户拥有的可同步业务实体（或本身是基础设施流水）。

### 三条硬约定（M0 实跑换来的）

1. **NOT NULL 列必须同时有 `server_default`**。Python 端 `default` 只在走 ORM 时生效；迁移/导入/备份恢复走 raw SQL 会直接崩（`NOT NULL constraint failed: tasks.plan_min`）。
2. **JSON 列统一由引擎级 `json_serializer=json_dumps` 序列化**（`ensure_ascii=False`，date/datetime/Decimal/UUID/set 全部兜底）。SQLAlchemy 2.0 已把 serializer 从类型构造参数移到引擎级，写在 `JSON(...)` 上会 `TypeError`。
3. **新表不得与 legacy 表同名**。旧库已有 `subtasks(log_id)`，新子任务表叫 `task_subtasks`；`env.py` 的 `include_object` 屏蔽 legacy 表，且禁止对「库里有、模型没有」的表生成 DROP。
   > 更根本的一层保护：这五张旧表**根本不在 `Base.metadata` 里**（它们由 `repository.init_db()` 用裸 sqlite3 建，模型只有 14 张表），所以连 `drop_all` 都碰不到它们——2026-12-01 那次误跑 `downgrade base` 时用户数据得以无损，靠的是这一点，不是 `include_object`（后者只挡 alembic 自动生成那条路）。

## 三、表清单与关键字段

### 3.1 执行域

**`projects`**（Project）
`name`(120,idx) · `code`(32,uniq) · `description` · `status`(idx,默认 active) · `color` · `start_date`/`target_date` · **`root_path`(500) / `open_command`(300) / `owner_name`** ← 需求 2 的落点：只存路径引用，绝不复制文件内容 · +Baseline
> **`(owner_id, name)` 部分唯一索引 `uq_project_owner_name_active`**（0003，2026-12-01）：`get_or_create_by_name` 按名取，没有这个保证时同名两行会直接 `MultipleResultsFound` → 该项目**每次建单永久 500**（TD-23）。
> 为何是**部分**索引而不是 `UniqueConstraint`：Project 带软删，软掉后重建同名必须允许（`tags` 能用普通约束是因为它没有软删列）。
> 已知边界：`owner_id` 可空而唯一索引默认 NULLS DISTINCT，所以 `owner_id IS NULL` 的行不受保护（单用户本地不会走到；多人共库应先改 `owner_id NOT NULL`，属 M4）。

**`tasks`**（Task）——取代 `log_entries`
| 字段 | 说明 |
| --- | --- |
| `title`(300,NN) · `detail` | 正文 |
| `status` | `todo/doing/blocked/done/note/archived`（NN，默认 todo） |
| `priority` | `urgent/important/normal/low`（NN，默认 normal） |
| `work_date`(NN) / `due_date` | 归属工作日 / 截止日；`Date` 存日历日不做时区换算 |
| `project_id` | FK→projects（SET NULL） |
| `source` / `source_ref` / `link` / `external_ref` | `manual/template/ai/capture/recur`；`external_ref` 是文件/URL/目录引用 |
| `plan_min` / `spent_min` / `started_at` / `ended_at` / `completed_at` | 计划与实际工时（明细另存 `time_entries`） |
| `is_key` / `sort_order` | 今日重点（总览卡片）/ 手动排序 |
| `outcome_flags` | JSON，如 `{"report": true, "customer": false}` → 驱动「今日工作成果」聚合 |
| `client_uuid`(36,idx) | 离线创建的本地 id ↔ 服务端 id 映射（修 D2） |
| 索引 | `(owner_id,status)` `(owner_id,work_date)` `(owner_id,completed_at)` `(project_id)` `(due_date)` |

**`task_subtasks`**：`task_id`(CASCADE) · `title` · `done` · `sort_order` · `completed_at` · +Baseline
**`tags`**：`name`(40) · `color` · `kind` · `owner_id`；唯一约束 `(owner_id,name)`
**`task_tags`**：复合主键 `(task_id,tag_id)`，纯关联表
**`time_entries`**：`task_id` · `kind`(`timer/focus/pomodoro/manual`) · `minutes`(Float) · `day`(NN) · `started_at`/`ended_at` · `note` · +Baseline；索引 `(owner_id,day)`
> 工时不再只是 `log_entries.duration_min` 一个数字，而是可审计、可回放、可算专注分布的明细流。

### 3.2 身份与组织

**`users`**：`username`(uniq) · `display_name` · `email` · `phone` · `password_hash` · `role`(idx) · `job_title` · `primary_group_id` · `avatar` · `is_active` · **`is_virtual`**（M0/M1 的本地占位账号 `local`，M4 换真实登录时不改表） · `last_login_at` · **`must_change_password` / `failed_count` / `locked_until`**（M4a 0006：首登强制改密与失败锁定） · **`ext`**(JSON，M4b-E 0010：个人偏好三键白名单 `default_page`/`theme`/`notify_enabled`，`user_prefs.normalize` 收敛；登录令牌 `user.preferences` 直达默认首屏)
**`groups`**：`name`(uniq) · `code`(uniq) · `leader_id` · `description` · `is_active`
**`group_members`**：`group_id` × `user_id`（唯一） · `role_in_group`
**`audit_logs`**：`actor_id` · `actor_name` · `action`(idx) · `target_type` · `target_id` · `result`(`ok/denied/error`) · `detail`(≤500，**必须脱敏**：不存正文与完整本地路径) · `ip`
**`refresh_tokens`**（M4a 0006）：`user_id`(CASCADE,idx) · `token_hash`(uniq，**只存 sha256**) · `issued_at` · `expires_at` · `revoked_at` · `device_name`；轮换 + 撤销语义见 [权限矩阵 §2.1](../30-PRODUCT/权限矩阵.md)

角色枚举 `Role`：`member / leader / boss / admin / super_admin`
数据范围 `DATA_SCOPE`：`self / group / all`（映射见 [SECURITY.md](SECURITY.md)）

### 3.3 同步与可靠性

**`change_log`**——唯一事实流
| 字段 | 说明 |
| --- | --- |
| `id` | **自增即同步游标**，客户端持久化它做增量拉取 |
| `entity_type` / `entity_id` / `op` | `create/update/delete/restore` |
| `owner_id` / `actor_id` | 数据归属 / 实际操作人（多人后区分代填） |
| `patch` | JSON 增量；**删除只写摘要，不写正文**（避免正文随同步扩散） |
| `version_after` | 与服务端实体版本对齐，供客户端判定新旧 |
| `device_id` / `client_op_id` | 来源设备 / 幂等键（**唯一约束 `uq_change_log_client_op`**，NULL 互不冲突） |
| `ts` | UTC，idx |
| 索引 | `(entity_type,entity_id)` `(owner_id,id)` |
> **压缩与水位（M5-E）**：`scripts/compact_changelog.py` 每日 cron 压缩——保留 = 窗口（`CHANGELOG_RETENTION_DAYS`，默认 180 天）内全部行 ∪ 每实体最新一条 ∪ 全部 delete 墓碑；被删最大 id 写 `app_settings['sync.min_cursor']`，删除不重置自增序列（游标单调）。`/sync/state`、`/sync/changes`、`/sync/push` 均返回 `min_cursor`；客户端 `cursor < min_cursor` 时走全量基线重拉（前端 `entityCache.rebaseline` 重建 srv 行、**不清本地库**，loc: 离线行原样保留）。

**`sync_conflicts`**：`entity_type` · `entity_id` · **`owner_id`**（TD-04：冲突必须按人隔离） · `device_id` · `client_op_id` · `reason`(默认 `version_mismatch`) · `base_version` · `local_patch` · `server_snapshot` · `resolution`(`local/remote/merged/discarded`) · `resolved_at`；索引 `(owner_id,resolved_at)`
> 写入必须走独立短事务（`ConflictRepository.record_durable`）——409 会让外层 UoW 回滚，同事务写的冲突记录会跟着消失，重新变成"静默丢数据"。

**`sync_devices`**：`device_key`(uniq) · `name` · `platform`(`web/electron/android/server`) · `user_id` · `last_cursor` · `last_pushed_at` · `last_seen_at`
> **写入方（2026-12-31，M5-E / TD-21 销）**：`app/shared/sync/device_repo.py` 是唯一写入方——登录成功（`POST /auth/login` 带 `X-Device-Id`）、`/sync/state` 与 `/sync/push`（带 `X-Device-Id`）按 `device_key` upsert：首见建行（`platform` 由 UA 推断 `electron/android/web`，`name` 取 UA 前 80 字符），再见刷新 `last_seen_at` / `last_cursor`（只增）/ `last_pushed_at`；`/sync/state` 与 `/sync/push` 响应回本设备 `device`（不新建对外设备接口）；设备登记失败只记 warning，不阻断登录/同步（`test_sync_devices.py` 6 例锁定）。
**`notifications`**：`user_id` · `level`(`info/warn/success`) · `title` · `body` · `source_type/source_id` · `read_at`；索引 `(user_id,read_at)`
> 这是自动化 `notify` 动作的真实落点（修 TD-07 空转）。

### 3.4 AI 助手与周报批注（M4b：0009 一迁移四件事 + M4a 0006 口径）

**`conversations`**（Assistant）：`title`(120) · `last_message_at`(idx) · +Baseline（软删 = 会话删除）
> 对话**不进 sync、不写 change_log**（在线写、离线置灰明示；防琐碎闲聊撑爆变更流，TD-38 同精神）。

**`assistant_messages`**：`conversation_id`(CASCADE,idx) · `role`(`user/assistant/tool`) · `content` · `tool_calls`(JSON) · `usage`(JSON) · `seq`(会话内序号) · +TimestampMixin/OwnerMixin
> SSE 一回合落一条 user + 一条 assistant（流完再写）；工具调用状态存 `tool_calls[].status`（proposed/executed/rejected/expired，confirm 为 CAS 幂等）。

**`report_comments`**（Review）：`review_id`(CASCADE,idx) · `body`(2000) · +Baseline；线性批注流（一期不做楼中楼）
> 首条批注把 review 置 reviewed（§5.2）；通知作者 + 审计 `report.comment`；正文前提 `reviews.visibility='team'`。

**`reviews` 扩列（0009）**：`status` 扩为 `draft|final|submitted|reviewed`（应用层校验）+ `submitted_at`(DATETIME NULL；提交事实，sync 回流不可改，不在 PATCHABLE 白名单)
> 状态迁移只走专用路由（`/reviews/{id}/submit`、`PATCH /reviews/{id}/status`）；普通 PATCH 改状态被服务层拦（`REVIEW_STATUS_ROUTE_REQUIRED`）。

### 3.5 legacy 表（写面已退役）

`log_entries` · `subtasks` · `templates` · `workflow_rules` · `workflow_events`
→ 一律**只复制不删除**（ADR-006）。自 TD-32 退役链（2026-12-13）起分两类：
> - **冻结只读快照**：`log_entries` / `subtasks`——无任何写入口（HTTP 只留 `GET /logs` 只读），表内数据停止变化；
> - **活表**：`templates` / `workflow_rules` / `workflow_events`——模板 CRUD、规则引擎与运行历史仍读写它们，但**不再镜像**到 `tasks`/`change_log`（模板物化直接建 `tasks`，规则引擎挂在任务事件上，见 §四）。

## 四、旧数据桥接（0002 一次性迁移；运行期双写桥已退役）

### 4.1 一次性迁移（`0002_data_bridge`）

`log_entries` → 新模型字段映射：

| 旧列 | 新落点 |
| --- | --- |
| `type` | `tasks.status` |
| `duration_min` | `tasks.spent_min` + 一条 `time_entries(kind=manual)` |
| `start_time` / `end_time` | `tasks.started_at` / `ended_at` |
| `project`（字符串） | `projects.name` → `tasks.project_id`（不存在则建，重跑去重） |
| `date` | `tasks.work_date`（NULL 时兜底为当前日期） |
| `content` | `tasks.title`（空则 `（旧记录无标题）`，截断 300）+ `detail` |
| `id`（旧主键） | `tasks.sort_order` 与 `tasks.client_uuid = "legacy:<id>"`（**桥接唯一键**） |
| `subtasks`（旧表） | **已迁移** → `task_subtasks`，`sort_order` 存旧 `subtasks.id` 作为幂等键（0002 第 176-190 行）。本文旧版写「不迁移」与代码不符，2026-12-01 核对修正 |

桥接同时为每条搬运结果补写 `change_log`，且**可重跑**（先查存在再插，不产生重复项目）。
实测结果（本机库，2026-12-01 库重建后）：3 条 `log_entries` → 3 条可见 `tasks`（另有 2 条冒烟残留的墓碑）/ 2 `projects` / 7 `change_log`（含 2 条删除墓碑）/ 1 `users(is_virtual)`，`PRAGMA quick_check` = ok，`bridge_logs.py` 漂移 0（对账脚本已随 TD-32 删除）。
> 2026-12-13 前，派生表（`tasks` / `projects` / `change_log` …）可由 `0002_data_bridge` 从 `log_entries` 重建；**TD-32 之后不再成立**——新写入只落 `tasks`（主数据面），`log_entries`/`subtasks` 已冻结。库重建（`downgrade base` → `upgrade head`）只恢复 2026-12-13 前的历史任务，之后的必须靠备份恢复，流程见 [DEPLOYMENT.md §2](../DEPLOYMENT.md)。

### 4.2 运行期双写桥（2026-12-01 交付，**2026-12-13 TD-32 退役**）

**为什么曾经需要**：0002 只搬走当时那批数据，此后 UI 的主写入仍只落 `log_entries`——「总览/统计/AI 看到的世界」与「同步协议看到的世界」会当场分叉。桥在 2026-12-01 ~ 2026-12-13 期间承担「legacy 写 → `tasks`/`change_log` 镜像」。

**退役前提是旧的活写路径清零，落地顺序（TD-32 退役链）**：

| 原活写路径 | 退役后的落点 |
| --- | --- |
| 模板物化 `template_runner → repo.add_log → 桥` | 直接 `task_service.create_from_raw(source='template', source_ref=<template_id>)` |
| 自动化规则五 trigger（`log_created` 等）挂在 `/logs` 写路由 | trigger 迁任务事件词表（`task_created/task_updated/status_changed/timer_stopped/focus_added`），迁移 `0012` 幂等改写存量规则 |
| `/logs` 写路由（建/改/删/计时/专注/子任务） | 路由整体下线，只留 `GET /logs` 只读快照（写 → 405/404） |

`services/log_bridge.py`、`scripts/bridge_logs.py`、启动 `resync_links()` 自愈、闸门「双写桥漂移对账」步骤、桥专属测试（24 例）一并删除；历史机制细节（九个挂钩点、幂等键 `tasks.client_uuid = "legacy:<log_id>"`、失败不回滚语义）留档于 [SYSTEM.md §七 TD-32](SYSTEM.md)。守卫常量 `API_SUBTASK_ORDER_BASE = 10^9` 保留为**数据契约**：历史镜像行的 `sort_order` 是旧 `subtasks.id` 小整数，键空间隔离仍需防新旧行 id 相撞。

已知取舍（历史）：`time_entries` 只在新建时补一条 `manual` 明细，后续 `duration_min` 增长只更新 `tasks.spent_min`——该问题源随桥删除（TD-18 销账）；新 API 侧 `POST /tasks/{id}/focus` / `timer/stop` 始终写明细。

## 五、同步协议时序（ADR-004，M0-A 后端 + M0-C 前端已对齐）

```
客户端（离线）                         服务端
  │ 用户操作 → 写 IndexedDB ops（client_op_id / ref_uuid / entity / op / payload）
  │ 网络恢复，按实体批量 push（单批 ≤ 200 条）
  ├─▶ POST /api/v1/sync/push
  │     { ops:[{client_op_id, entity, op, entity_id|ref_uuid, client_uuid,
  │             base_version, payload, minutes, kind}], device_id? }
  │     Header: X-Device-Id（可选，也可放 body.device_id）
  │     服务端**逐条独立事务**：
  │       1) client_op_id 已存在于 change_log → status=duplicate，回发既有 entity_id/version（幂等）
  │       2) base_version != 当前 version → 独立短事务写 sync_conflicts(owner_id,...) → status=conflict（**不算 failed**）
  │       3) 字段不合法 / 未接入的实体 → status=failed + error.code(SYNC_OP_INVALID / SYNC_OP_INTERNAL)
  │       4) 其余 → 业务写 + change_log 同事务提交 → status=applied
  │ ◀── 200（**整批永远 200，绝不因为一条坏数据整体 4xx/5xx**）
  │     { results:[{client_op_id,status,entity_id,version,error?,details?}],
  │       applied, duplicates, conflicts, failures,
  │       server_cursor, min_cursor, open_conflicts, server_time, device? }
  │ 客户端按结果结算：applied/duplicate 出队并把 ref_uuid → entity_id 回填；
  │ conflict/failed **留在队列**等人在同步面板处理（重试/丢弃/以本地为准/用服务端）
  │ GET /api/v1/sync/state → { server_cursor, min_cursor, open_conflicts, server_time, device? }
  │   （游标对比；cursor < min_cursor 说明错过已压缩段 → 走全量基线重拉，不清本地库）
  │ GET /api/v1/sync/changes?since=<cursor>&size=
  │ ◀── { changes:[...], next_cursor, has_more, min_cursor } → 本地按 entity_type upsert（回写缓存属 M1，TD-14）
  │     ⚠ 内容未落地前**不得**推进本地游标：拉了却不应用又存档游标，等于把这批变更对本设备永久划掉。
  │     M0-C 收口时已去掉空推进（只报差距），M1 做本地实体缓存后改成「逐条应用成功才写 cursor」。
```

不变式（任何一条被破坏都算缺陷，不是"小问题"）：

1. 业务写与 `change_log` **同事务**——否则其它端增量拉取漏数据。
2. 同一 `client_op_id` 重放 **结果相同**——否则断网重连后重复成堆。
3. 版本不符 **既不覆盖也不丢弃**——必须留冲突并交给用户裁决。
4. 删除产生**墓碑变更**（`op=delete`，tombstone，patch 只带摘要）——否则下游永远删不掉。
5. 任何情况下**不得**因同步失败清空本地数据（需求 13）。
6. `push` **逐条独立事务且整批不 4xx**——一条坏数据回退整批会让客户端重放进入死循环，
   且会惩罚“诚实重发”；幂等靠不变式 2 保证，不靠拒绝整批。（M0-C 实现口径，路由因此不注入 `get_uow`）
   > **落地约束（M0-B 补，已踩过）**：入参 schema 里的 `entity` / `op` **不得用 `Literal` 收窄**，
   > 必须收为 `str` 再由服务端逐条判 `failed`。一个尚未接入的值（如 `entity: 'capture'`）只要
   > 让 pydantic 校验失败，就是**整批 422**：客户端不敢丢（丢即丢数据）、重发又永远 422，
   > 相当于在协议入口处把本条不变式重新破坏一次。
   > 回归用例：`backend/tests/test_sync_push.py::test_unsupported_entity_and_op_fail_instead_of_422`。
   > 区分：**批量上限**（>200）依旧返回 422 是可以的——它是客户端能识别、可拆批重试的显式错误，
   > 不属于“单条脏数据卡死整批”。
7. 前端**不得**因 HTTP 状态码（含 4xx）自动丢弃待处理操作——只能人推。旧实现已废除（D1）。

## 六、数据保留与增长

| 项 | 策略 | 状态 |
| --- | --- | --- |
| `change_log` | 保留窗口（`CHANGELOG_RETENTION_DAYS`，默认 180 天）内全部行 ∪ 每实体最新一条 ∪ 全部 delete 墓碑；窗口外旧行由 `scripts/compact_changelog.py` 每日 cron 删除并推进 `sync.min_cursor`（删除不重置自增序列；`--dry-run` 只统计） | ✅ M5-E（2026-12-31）：`app/shared/sync/compaction.py` + CLI + `/sync/state`/`/sync/changes`/`/sync/push` 暴露 `min_cursor` + 前端 `entityCache.rebaseline` 跳窗重建（不清本地库）；`test_changelog_compaction.py` 7 例 + `sync_consistency.py` 压缩协同段 34/34 |
| `sync_conflicts` | 已解决保留 90 天 | ⏳ M5 |
| `audit_logs` | 保留 180 天，越权/危险操作类不删 | ⏳ M5（M4 未实现保留策略；当前只增不删） |
| 软删数据 | 30 天后可物理清理（回收站） | ⏳ M5（M4 未实现；软删墓碑保留） |
| 附件/正文 | 不入 `change_log.patch`；正文只在实体表 | ✅ 约定 |
