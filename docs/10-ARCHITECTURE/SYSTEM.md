# 系统架构（Architecture · System）

> 对应需求 1、2、3、9、15、17。决策理由见 [ADR.md](ADR.md)，数据契约见 [DOMAIN-MODEL.md](DOMAIN-MODEL.md)。
> 现状基线：v0.5.0 代码 + M0-A 后端地基（2026-11-30 实跑通过）+ M0-C 前端地基与 outbox 协议对齐（2026-12-01，冒烟 41/41 + 断网 50 条实跑）。

## 一、技术选型（需求 17 的结论）

| 层 | 选型 | 理由 | 放弃项与原因 |
| --- | --- | --- | --- |
| 前端框架 | **Vue 3.5 + Vite 6 + TS**（保留） | 现有 5 视图 + 设计系统 + 桌面精灵均已 Vue 生态可复用；SFC + Pinia 心智负担低 | React：重写成本高、无收益；Next.js：本地单机形态不需要 SSR |
| 样式 | Tailwind v4 + 设计令牌 | 已有 tokens/glass/effects 体系 | CSS-in-JS：运行时开销、精灵页体积敏感 |
| 状态 | Pinia（store）+ composable | 与现有 `stores/`、`composables/` 一致 | — |
| 后端 | **FastAPI（保留）+ SQLAlchemy 2.0 + Alembic** | 异步友好、类型化、Pydantic 已有；补上 ORM/迁移两块缺失的工程能力 | Django/DRF：与现有 API 形态冲突；Prisma：Python 侧生态弱 |
| 数据库 | **SQLite（WAL）为主，PostgreSQL 可切换** | 本地优先零运维；`DATABASE_URL` 一改即上云 | 纯 MySQL：本地分发不便 |
| 桌面 | Electron（现有 `desktop/`） | 已交付精灵；特权层唯一入口 | Tauri：Rust 学习成本，M7 后再评估 |
| 移动 | Capacitor（现有 `frontend/android`） | 复用 Web 产物 | 原生 Kotlin：双端成本 |

**运行时钉死 Python 3.12**（3.14 无 greenlet / SQLAlchemy 预编译轮子）。

## 二、分层与请求流

```
HTTP ─▶ api/v1/*（路由：参数与 HTTP 语义，不写 SQL）
        │  Depends(get_current_user_id)  身份/数据范围（M4 换 JWT，签名不变）
        │  Depends(get_uow)              一个请求 = 一个 UnitOfWork = 一个事务
        ▼
      services/*（用例编排、业务规则、幂等判定、冲突留存）
        ▼
      repositories/*（Query/Command 落库，唯一写 SQL 的地方）
        ▼
      db/models（SQLAlchemy 声明式，统一 Baseline：owner/时间戳/软删/版本/ext）
        └─▶ change_log（同事务追加，作为唯一同步事实流）
```

约定：
- 写路径必须 `uow.changes.record(...)`，否则该变更不会到达其它设备（评审卡点）。
- 需要「回滚后仍要留下」的记录（冲突、审计）走独立短事务，见 `ConflictRepository.record_durable`。
- **例外：`POST /sync/push` 不注入 `get_uow`**——批量补传是**逐条独立事务**，一条坏数据不能连累整批（否则客户端重放就进死循环）；幂等靠 `client_op_id` 唯一约束保证「重发不会重复生效」。路由上刻意共用一个请求级事务反而会把已落库的结果压在未结束的读事务上，白占 SQLite 连接。
- 错误统一 `AppError` 子类 → `{data, meta, detail, error{code,message,details}}`；`detail` 为旧客户端兼容字段，M1 前端切完移除。

## 三、限界上下文（10 个，功能不重不漏的骨架）

| 上下文 | 职责 | 聚合根 / 主要表 | 位置（目标形态） | 里程碑 |
| --- | --- | --- | --- | --- |
| Identity 身份与组织 | 用户、角色、组、审计 | `users` `groups` `group_members` `audit_logs` | `modules/identity` | M4 |
| Execution 执行 | 项目、任务、子任务、标签、工时、成果 | `projects` `tasks` `task_subtasks` `tags` `time_entries` | `modules/work` | M0✅ M1 |
| Schedule 日程 | 日程、重复规则、提醒 | `events` `recurrences` `notifications` | `modules/schedule` | M2 |
| Capture 收集 | 灵感、待整理收件箱 | `captures` | `modules/capture` | M2 |
| Knowledge 资料与知识 | 资料、文件索引、文档、阅读统计 | `resources` `file_refs` `documents` `document_stats` | `modules/knowledge` | M3/M6 |
| Review 复盘成长 | 日/周/月复盘、经验素材 | `reviews` `lessons` | `modules/review` | M3 |
| Automation 自动化 | 规则引擎、定时作业 | `workflow_rules` `workflow_events` `jobs` | `modules/automation` | 已有，待接新事件 |
| Assistant AI 助手 | 对话、上下文装配、工具调用 | `conversations` `messages` | `modules/assistant` | M1/M5 |
| Sync 同步与可靠性 | 变更流、设备、冲突、备份 | `change_log` `sync_devices` `sync_conflicts` | `shared/sync` | M0✅ M5 |
| Workspace 本地工作区桥 | 目录白名单、打开路径、文件动作 | `workspaces`（+ Electron 侧 PathGuard） | `desktop/` + `modules/workspace` | M2 |

跨上下文只通过 **领域事件 + 只读投影**，不互相直查表。

## 四、目录规划（需求 1 / 15）

目标形态（顶层目录名不动，内部模块化）：

```
backend/app/
├── api/v1/routers/     # 按上下文分组的路由（路由数 >8 时迁入）
├── modules/<ctx>/      # services + repositories + schemas + models 同域内聚
├── shared/             # 跨域：db、events、sync、security、observability
├── core/               # config / deps / errors / logging
└── scripts/            # migrate / seed / backup / smoke / check_db

frontend/src/
├── modules/<ctx>/      # views + components + stores + api 同域内聚
├── shared/             # ui / composables / utils / types / styles
└── app/                # router / layouts / plugins
```

当前状态：后端已按 `api / services / repositories / db / schemas / core` 分层，`modules/` 收敛放到 M1。
前端 M0-C 先落了**轻结构**：`config/nav.ts`（IA 单一来源）、`api/sync.ts`、`types/sync.ts`；`views + components + stores` 仍平铺，`modules/ + shared/` 大搬迁随总览 v2 在 M1 做（现在定不住边界，搬一遍还得再搬一遍）。

## 五、多端形态与数据流向（需求 12）

```
        ┌── Web（PWA，IndexedDB outbox + 变更流增量拉取）
本地 ◀──┼── Electron 精灵（唯一特权层：openPath / showItemInFolder / 白名单）
        └── Android APP（Capacitor，同一 outbox 协议）
                │  push: 批量操作（Idempotency-Key）
                │  pull: GET /sync/changes?since=cursor
                ▼
        FastAPI + SQLite(WAL) ──▶ 线上 PostgreSQL（同模型，Alembic 同一条链）
                └── 备份：每日快照 + sha256 + 异地/云副本 + 恢复演练
```

内网虚拟机部署：仅回环/内网绑定 + nginx 反代，凭据走环境注入，不带真实库文件（见 [PRINCIPLES.md](PRINCIPLES.md) §二）。

## 六、NFR 指标（可验证，不写形容词）

| 维度 | 目标 | 验证手段 |
| --- | --- | --- |
| 首屏（总览） | P95 < 1.2s（本地）/ < 2s（线上） | Lighthouse + `/stats` 计时 |
| 接口延迟 | 读 P95 < 80ms，写 P95 < 150ms | 冒烟脚本计时基线 |
| 并发写 | 50 并写无 SQLITE_BUSY 报错 | 压测脚本（M5） |
| 离线补同步 | 1000 条队列重放 < 15s，零丢失 | outbox 重放测试（**M0-C 已验 50 条零丢失零重复；1000 条量级未测，TD-16 归 M0-B**） |
| 崩溃恢复 | kill -9 后库可打开且 change_log 不错位 | WAL + quick_check |
| 内存 | 后端常驻 < 220MB，Electron < 320MB（24h） | 进程 RSS 曲线 |
| 数据完整性 | `PRAGMA quick_check` = ok；备份 sha256 匹配 | `scripts/check_db.py` |

## 七、技术债台账（M0 复核）

> 编号沿用架构评审时的标记：`D*` 为已在代码注释中引用的历史债；`TD*` 为 M0 复核新增项。

| ID | 现象 | 证据 | 处置 | 状态 |
| --- | --- | --- | --- | --- |
| D1 | 版本冲突时静默丢弃客户端改动 | 旧 `services/workflow.py`/前端 `stores/offline.ts` 4xx 丢弃 | `base_version` 乐观锁 + `sync_conflicts` 独立事务留存；前端改为 **4xx/失败一律留在队列等人处理**，绝不自动丢 | ✅ M0-A（后端）+ M0-C（前端，50 条实跑） |
| D2 | 离线创建的本地 id 与服务端 id 无映射 | `stores/offline.ts` | `client_uuid` 字段 + 幂等重放返回既有实体 | ✅ M0-A |
| D3 | 无事务边界，多步写半途失败 | 旧 `db/repository.py` | `session_scope` + `UnitOfWork` | ✅ M0-A |
| D4 | 每次调用新建 sqlite3 连接 | `db/session.get_connection()` | 单 Engine + 连接池 + WAL PRAGMA | ✅ M0-A（旧 shim 保留给未改造路由） |
| D8 | PATCH 无法把字段置空 | 旧 `schemas/log.py` | `exclude_unset` + `apply_patch` 显式 null 语义 | ✅ M0-A |
| TD-01 | 新表与旧库 `subtasks` 撞名，`create_all(checkfirst)` 会静默跳过建表 | M0 实跑发现 | 子任务表更名 `task_subtasks`；`env.py` 加 legacy 护栏 | ✅ |
| TD-02 | NOT NULL 列只有 Python 端默认，raw SQL（迁移/导入/恢复）必崩 | `NOT NULL constraint failed: tasks.plan_min` | 全表补 `server_default`，迁移侧同时显式给值 | ✅ |
| TD-03 | JSON 列写入 `date` 直接 500 | `Object of type date is not JSON serializable` | 引擎级 `json_serializer`（`ensure_ascii=False` + 兜底 default） | ✅ |
| TD-04 | `sync_conflicts` 无 owner 维度，多人后互相可见 | M0 冒烟发现 | 加 `owner_id` + `(owner_id, resolved_at)` 索引 | ✅ |
| TD-05 | 旧路由仍直连 `repository.py`（无 owner、无变更流） | `api/v1/logs.py` | M1 起 `tasks` 取代 `logs`，旧路由保留只读兼容并在 M6 标记 deprecated | ⏳ M1 |
| TD-06 | 前端无统一 API 契约层，路径/字段散落 | `frontend/src/api/*` | 随 `modules/<ctx>/api` 收敛并生成类型 | ⏳ M1 |
| TD-07 | 自动化 `notify` 动作空转（只写运行历史） | `services/workflow.py` | 接 `notifications` 表 + 前端提醒中心 | ⏳ M2 |
| TD-08 | 无测试（后端 0 用例） | 仓库无 tests/ | M1 起服务层单测 + 冒烟回归纳入发布检查 | ⏳ M1 |
| TD-09 | `backend/data/*.db` 入仓（含真实数据） | `git ls-files backend/data` | **用户拍板 1-A**：`.gitignore` 取消注释 + `git rm --cached`（**不清历史**） | 🟡 已移出跟踪（提交待确认）；**历史与 GitHub 远端仍含真实库**，`filter-repo` 清洗需单独授权 |
| TD-10 | 版本号漂移（后端 0.5.0，M0 应 bump） | `core/config.py` 注释 | M0 收尾统一 bump 0.6.0，同步 4 处（见 RELEASE.md） | ⏳ M0 收尾 |
| TD-11 | `_local_user_id()` 用 `lru_cache(maxsize=1)` 缓存归属用户 id，换库/恢复备份后可能拿到陈旧 id → 新数据归属错人 | `core/deps.py:18-34` | M5 备份恢复流程必须显式清缓存（或改为“查库 + 短 TTL”），并在恢复用例里断言 owner 一致 | ⏳ M5 |
| TD-12 | 前端 UI 仍以 `/logs` 为主，走的是 legacy **原样重放**通道；协议化 push 只覆盖 `/tasks*` | `stores/offline.ts` `opFromRequest` 对非 `/tasks` 标 `entity:'unknown'` | M1 把日志页切到 `tasks`，旧通道降级为只读兼容（与 TD-05 同批） | ⏳ M1（M0-C 新登） |
| TD-13 | 离线新建的实体不会立刻出现在列表（无本地实体缓存），只保证不丢；`update/delete` 依赖已知 `entity_id` | `stores/offline.ts` 无实体投影 | M1 做 optimistic 本地缓存 + `ref_uuid` 间接寻址 | ⏳ M1（M0-C 新登） |
| TD-14 | `pull` 到的远端变更只推进游标与计数，未回写本地缓存 | `refreshState()` | M1 随本地缓存一起做增量应用 | ⏳ M1（M0-C 新登） |
| TD-15 | 冲突只有「以本地为准 / 用服务端」二选一，无字段级合并 UI | `SyncPanel.vue` | M1 面板内做字段级选择，M4 移到数据管理页 | ⏳ M1/M4（M0-C 新登） |
| TD-16 | NFR「1000 条重放 < 15s」未实测，本轮只跑到 50 条 | `iterations/M0-C.md §三` | M0-B 出重放压测脚本并进发布检查 | ⏳ M0-B（M0-C 新登） |
| TD-17 | `git rm --cached` 变更尚未提交；Git 历史/远端仍含真实库 | `git status` / 远端 master | 确认后分两个提交（代码 / git 索引）；历史清洗单独授权 | ⏳ 待确认（M0-C 新登） |

## 八、接口规范（新接口一律遵守）

- 前缀 `/api/v1`，资源名复数，动作后置子路径（`/tasks/{id}/restore`、`/tasks/{id}/focus`）。
- 列表：游标分页 `?cursor=&size=`，响应 `meta:{total,next_cursor,page_size,server_time}`。
- 写操作 Header：`Idempotency-Key`（可选，重试必备）、`X-Device-Id`（可选）。
- 错误码：`{DOMAIN}_{REASON}`，例如 `TASK_VERSION_CONFLICT`、`TASK_NOT_FOUND`、`VALIDATION_ERROR`。
- 增量：`GET /sync/changes?since=<cursor>` 返回 `changes[] + next_cursor + has_more`。
- 批量补传：`POST /sync/push` 接收变更集（≤ 200 条/批），**整批永远 200**，逐条给 `applied/duplicate/conflict/failed` + `details`；失败条不回滚整批。
- 同步概览：`GET /sync/state` 返回 `server_cursor / open_conflicts / server_time`，供前端游标对比与面板展示。
