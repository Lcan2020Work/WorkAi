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
- **写串行化（M5-E）**：`get_uow` 是 async generator——非 GET/HEAD/OPTIONS 请求先 `await` 事件循环侧的 `asyncio.Lock` 写闸门（按事件循环惰性建，WeakKeyDictionary 持有），commit/rollback 后 `finally` 释放；读请求不拿闸门（WAL 并发读）。**不要**在数据库连接上装阻塞锁：等待者会占满 anyio 默认 40 线程池令牌，持锁请求的响应校验（`serialize_response → run_in_threadpool`）拿不到令牌就永不 commit，直接互锁（50 并发写压测踩过的根因）。边界：进程内锁（单 worker 部署）；不经 `get_uow` 的写路径（`/sync/push` 逐条事务、assistant tool-call、后台 jobs、设备登记）靠 `busy_timeout`，写事务窗口已压到毫秒级。
- **可观测（M5-E）**：`main.py` 在 CORS 之外再挂 `RequestContextMiddleware`（`app/core/observability.py`）——`X-Request-Id` 白名单 `^[A-Za-z0-9._:-]{1,64}$` 沿用/生成并回写响应头，每请求一行 `workai.access` INFO、慢请求 `workai.http` WARNING（读 200ms / 写 500ms，`SLOW_REQUEST_READ_MS/WRITE_MS`，0 关闭）；`LogRecordFactory` 注入 `record.request_id`，日志格式 `%(levelname)-7s [%(request_id)s] %(name)s` 让全部业务日志自动串链。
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
| Sync 同步与可靠性 | 变更流、设备、冲突、备份 | `change_log` `sync_conflicts`（`sync_devices` 设备登记 M5-E 落地：登录 / `/sync/state` / `/sync/push` 按 `X-Device-Id` upsert，TD-21 销） | `shared/sync` | M0✅ M5 |
| Workspace 本地工作区桥 | 目录白名单、打开路径、文件动作 | `workspaces`（+ Electron 侧 PathGuard） | `desktop/` + `modules/workspace` | M2 |

跨上下文只通过 **领域事件 + 只读投影**，不互相直查表。

## 四、目录规划（需求 1 / 15）

目标形态（顶层目录名不动，内部模块化）：

```
backend/app/
├── api/v1/routers/     # 按上下文分组的业务路由（B7-α：12 文件已迁入；router.py 汇总壳）
├── modules/<ctx>/      # services + repositories + schemas + models 同域内聚
├── shared/             # 跨域：db、events、sync、security、observability
├── core/               # config / deps / errors / logging
└── scripts/            # migrate / seed / backup / smoke / check_db

frontend/src/
├── modules/<ctx>/      # views + components + stores + api 同域内聚
├── shared/             # ui / composables / utils / types / styles
└── app/                # router / layouts / plugins
```

当前状态（2026-12-05，B7-α+β 后）：后端已按 `api / services / repositories / db / schemas / core` 分层，12 个业务路由已迁入 `api/v1/routers/`（`main.py` 零改动）；**样板域已就位**：work（service/task_repo/schemas）→ `modules/work/`、sync（service/changelog_repo/conflict_repo/schemas）→ `shared/sync/`，models 全部原地；其余存量域按绞杀者随功能触碰迁入（两端 `modules/README.md` + ADR-018）。
前端 M0-C 先落了**轻结构**：`config/nav.ts`（IA 单一来源）、`api/sync.ts`、`types/sync.ts`；`views + components + stores` 仍平铺，`modules/` 按绞杀者模式随 M2 首个新域启用（ADR-018，不再做存量大搬迁）。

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

内网虚拟机部署：仅回环/内网绑定 + nginx 反代，凭据走环境注入，不带真实库文件（见 [PRINCIPLES.md](../00-CHARTER/PRINCIPLES.md) §二）。

## 六、NFR 指标（可验证，不写形容词）

| 维度 | 目标 | 验证手段 |
| --- | --- | --- |
| 首屏（总览） | P95 < 1.2s（本地）/ < 2s（线上） | Lighthouse + `/stats` 计时 |
| 接口延迟 | 读 P95 < 80ms，写 P95 < 150ms | 冒烟脚本计时基线；M5-E 起每请求一行 `workai.access`（method/path/status/duration_ms/request_id），读 > 200ms / 写 > 500ms 打 `workai.http` WARNING（`SLOW_REQUEST_READ_MS/WRITE_MS`，0 关闭） |
| 并发写 | 50 并写无 SQLITE_BUSY 报错 | `scripts/concurrent_write.py`（已入闸门 `--load`）：50 并发 × 5 轮 = 250 次 `POST /tasks` **ok 250/250、`SQLITE_BUSY` 0**、4.148s、P50 444.1ms / P95 1164.2ms（`get_uow` 事件循环侧写闸门串行化；修复前基线 181 ok / 69 busy / P95 6854.9ms / 35.1s）；`test_write_serialization.py` 5 例锁定 |
| 同步一致性 | 压缩后全量重拉一致、增量不重不丢、游标单调 | `scripts/sync_consistency.py`（已入闸门 `--load`）：**34/34 PASS**——两设备 20/20 互拉、冲突→详情→merged push→resolve 两端收敛、设备登记、压缩后新设备从 0 全量重建 + 从 `min_cursor` 增量不重不丢 + 新写游标单调；`test_changelog_compaction.py` 7 例 + `test_sync_devices.py` 6 例 |
| 离线补同步 | 1000 条队列重放 < 15s，零丢失 | `scripts/load_replay.py`（已入闸门 `--load`）：实测首轮 **5.19s**，`applied=1000 / duplicates=0 / failures=0`，整批重放全 `duplicate` 且游标不推进（TD-16 已销） |
| 崩溃恢复 | kill -9 后库可打开且 change_log 不错位 | `scripts/crash_drill.py`（已入闸门 `--crash`）：写到 124 条时 `TerminateProcess`，`-wal` 残留 4.1 MB 当场被杀 → `quick_check` / `integrity_check` 均 ok，变更流无空洞、幽灵 0、版本错位 0，新进程从 0 拉干 127/127 |
| 内存 | 后端常驻 < 220MB，Electron < 320MB（24h） | 进程 RSS 曲线：`scripts/collect_rss.py`（宿主 cron 每 5 分钟 `docker stats --no-stream` 采 RSS → CSV；`--report --hours 24 --budget-mb 220` 最近秩 P95 判定，无样本=不通过，退出码 0 达标 / 1 超标或无样本 / 2 采集失败）；线上 24h 实测随 D1 主机部署回填 |
| 可观测 | 每请求可串链（请求 ID + 访问日志）+ 慢请求告警 | `RequestContextMiddleware`：`X-Request-Id` 白名单 `^[A-Za-z0-9._:-]{1,64}$`（与 nginx `map` 同源正则）沿用/回写；`workai.access` 每请求一行、`workai.http` 慢请求 WARNING；`serve.py` 关 uvicorn 自带 access_log；nginx `workai_json` JSON 行 → stdout，compose json-file 10m×5 轮转；`test_observability.py` 10 例 + `test_prod_hardening.py` 3 例 |
| 数据完整性 | `PRAGMA quick_check` = ok；备份 sha256 匹配 | `scripts/check_db.py` |

## 七、技术债台账（M0 复核 · 2026-12-01 刷新）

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
| TD-05 | 旧路由仍直连 `repository.py`，无 owner | `api/v1/logs.py` | **变更流部分已于 M0-C 收口**：旧写路径挂双写桥后，owner 与 `change_log` 已补齐（见 [DOMAIN-MODEL §4.2](DOMAIN-MODEL.md)）；剩下的是把旧路由本身切到 `tasks`，M6 标记 deprecated | ✅ **已销（2026-12-13，TD-32 退役链）**：`/logs` 写路由（含计时/专注/子任务）整体下线，只留 `GET /logs` 只读快照；`tests/test_logs_retired.py` 3 例长期守卫（POST → 405 / PATCH·DELETE·动作 → 404 / 反证不出现 422） |
| TD-06 | 前端无统一 API 契约层，路径/字段散落 | `frontend/src/api/*` | 随 `modules/<ctx>/api` 收敛并生成类型 | ✅ **M2-D（2026-12-07）**：零依赖生成管线落地——`backend/scripts/dump_openapi.py` 导出契约快照 → `frontend/scripts/gen-api-types.mjs`（`npm run api-types`）生成 `types/generated/api-contract.ts`（`API_PATHS` 全端点 + `Schema*` 121 组件字段类型，产物入库，diff 即契约变更史）。存量 `modules/<ctx>/api` 收敛继续按绞杀者节奏（ADR-018），不再阻塞 |
| TD-07 | 自动化 `notify` 动作空转（只写运行历史） | `services/workflow.py` | 接 `notifications` 表 + 前端提醒中心 | ✅ **M2-D（2026-12-07）**：`workflow._push_notification` 落库（legacy sqlite3 连接直插，不混入 UoW 事务）+ `GET /notifications` / 单条已读 / 全部已读三路由 + 前端 `NotificationBell`（拉取式：挂载/打开/动作后刷新；不做定时推送，信息管理 §八口径）+ `tests/test_notifications.py` 2 例 |
| TD-08 | 测试覆盖面仍窄（**已不再是「无测试」**） | `backend/tests/`（**385 例 = 382 passed + 3 skipped**，2026-12-13 实测；覆盖配置单源 / 任务与项目仓储 / 规则引擎 / 旧写路由退役守卫 / push / 迁移链 / 时间基准 / 计时 / 首屏聚合 / 认证权限 / 信息域 / 搜索 / 同步冲突等） | 2026-12-01 已从零建起：`requirements-dev.txt` + `ruff.toml` + `pytest.ini` + `conftest.py`（三道闸隔离临时库，实测生产库零污染）。M1 开工已把 `tasks` 与 `projects` 两个仓储纳入覆盖（旧实现 0 用例，61 → 84 → 96 → 106 → 122 → 131 → 159 → **385**）。剩下两件：① `ruff format` 已由 B8 单独提交（12-05）；② 前端仍靠 `scripts/verify-*.mjs` 浏览器验证，无单元测试框架 | 🟡 体系 ✅ M0-B / 仓储 ✅ M1 / 接口副作用隔离 ✅ M1 / API 行为 ✅ M2–M4（冒烟 169 项兜 HTTP 层）/ 前端单测 ⏳ M7 |
| TD-09 | `backend/data/*.db` 入仓（含真实数据） | `git ls-files backend/data` | 1-A 移出跟踪（`c5f9876`）+ **2026-12-12 用户升级授权执行 `filter-repo` 全历史清洗**（1-A「不清历史」已被取代） | ✅ **已销（2026-12-12）**：跟踪已停（`c5f9876` 已推送）+ 用户授权执行 `git filter-repo --invert-paths --path backend/data`——91 提交重写、`git log --all -- backend/data` 为空、本地 6 个 tag 重写（远端 v0.6.0～v0.9.0 已推送，v1.0.0/v1.0.1 被 immutable release 锁定未动）；镜像备份 `WorkAi-mirror-backup-20261212.git`；**残余暴露（2026-12-13 B1 拍板接受）**：immutable tag v1.0.0/v1.0.1 无法重指向（官方规则：删 Release 后可删 tag，**但同名 tag 永久不可重用**）+ `refs/pull/1/head` 无删除接口——旧历史仅余此三处入口 |
| TD-10 | 版本号漂移（后端 0.5.0，M0 应 bump） | `core/config.py` | M0 收尾统一 bump 0.6.0；真源只有 `core/config.py:app_version` 一处，其余 **6 处手抄**（见 [RELEASE.md](../RELEASE.md) 步骤 3 的 7 行清单）；旧文档写「改 main.py 的 `FastAPI(version=...)`」是错的，已修正。**已 bump 0.6.0**（2026-12-01）：7 处落点逐个核过（config.py 真源 / 前后端 package.json / compose 两个 image tag / DefaultLayout / SettingsView），`/health` 与 `/openapi.json` 是消费者不需手改 | ✅ M0-B 收尾 |
| TD-11 | `_local_user_id()` 用 `lru_cache(maxsize=1)` 缓存归属用户 id，换库/恢复备份后可能拿到陈旧 id → 新数据归属错人 | `core/deps.py:18-34` | **已销（M4a 第 0 步，2026-12-03）**：`deps.py` 重写为请求级 ContextVar 身份（`authenticate` 每请求查库核对 is_active/ver），`_local_user_id()` 刻意不缓存——换库/恢复备份不再存在陈旧 id；恢复语义的 owner 一致性由 M-10 转真（备份→pending→重启应用→行数一致）覆盖 | ✅ M4a |
| TD-12 | 前端 UI 仍以 `/logs` 为主，走的是 legacy **原样重放**通道；协议化 push 只覆盖 `/tasks*` | `stores/offline.ts` `opFromRequest` 对非 `/tasks` 标 `entity:'unknown'` | M1 把日志页切到 `tasks`，旧通道降级为只读兼容（与 TD-05 同批）。注：**服务端侧世界已不分叉**（双写桥），本条现在只是“客户端多一次 legacy 重放”的效率与口径问题，不再是丢数据问题。**12-04 B3 部分收口**（D-8 窄切）：LogsView + 首屏 feed 读写已切 `/tasks`，legacy 重放只剩 FocusTimer（addFocus）/模板；计时/子任务入口下线随 B5，全退役亦随 B5。**12-04 B5 task 侧收口**（D-9/D-10）：计时/子任务五新 op 协议化、FocusTimer 切 tasks、log store/useLogs 全删——legacy task 写调用方清零，原样重放只剩模板 CRUD/run（不属同步范围，协议化属 M2） | ✅ **已销（2026-12-13，TD-32 退役链）**：模板物化直建 `tasks`（不再经 legacy 写），离线重放面只剩 `/tasks*` 与 `/sync/*`；模板 CRUD 是配置面、不产业务数据 |
| TD-13 | 离线新建的实体不会立刻出现在列表（无本地实体缓存），只保证不丢；`update/delete` 依赖已知 `entity_id` | `stores/offline.ts` 无实体投影 | M1 做 optimistic 本地缓存 + `ref_uuid` 间接寻址 | ✅ M1-B6（2026-12-04）：idb **v3** 双键实体缓存（srv/loc）+ 负 id 占位 + 写失败本地应用——离线新建行立即可见可继续编辑/删除（`stores/entityCache.ts`，TD-13/TD-14 同批收口） |
| TD-14 | `pull` 到的远端变更未回写本地缓存 | `refreshState()` | **埋雷已拆**（2026-12-01）：原实现拉到变更后只 `metaSet('cursor')` 不落地内容，等于把这批变更对本设备永久划掉——已改为**只报差距不推进游标**，SyncPanel 同步说明；增量应用（逐条成功才写 cursor）仍属 M1 本地缓存 | ✅ M1-B6：变更流逐条应用成功才推进游标，`entityCache` 承接增量回写 |
| TD-15 | 冲突只有「以本地为准 / 用服务端」二选一，无字段级合并 UI | `SyncPanel.vue` | M1 面板内做字段级选择，M4 移到数据管理页 | ✅ M1-B6：SyncPanel 字段级 diff 合并（`TaskPatch` 白键、聚合字段整字段二选一、先 push 后销账）；M4b 数据管理页保留入口 |
| TD-16 | NFR「1000 条重放 < 15s」未实测，本轮只跑到 50 条 | `scripts/load_replay.py`（已进闸门 `--load`） | **已实测**（2026-12-01）：首轮 5.19s（新建 2.84s、193 ops/s），分桶 `applied=1000 / duplicates=0 / conflicts=0 / failures=0`，id 回填 500/500；整批重放 1.44s 全 `duplicate`，游标 1060 → 1060 不推进。受磁盘缓存冷热影响很大（实测 5.2~22s），所以超预算判 WARN 不判红 | ✅ M0-B（M0-C 新登） |
| TD-17 | `git rm --cached` 变更尚未提交；Git 历史/远端仍含真实库 | `git status` / 远端 master | **已提交并推送**（c5f9876 → origin/master）；2026-12-12 用户授权执行 `filter-repo` 全历史清洗（91 提交重写、零残留） | ✅ **已销（2026-12-12）**：跟踪已停 + 历史清洗已执行并强推（origin/master = `628f86d`）；镜像备份 `WorkAi-mirror-backup-20261212.git`；残余入口见 TD-09（v1.0.0/v1.0.1 immutable tag + PR#1 ref） |
| TD-18 | 双写桥不补 `time_entries` 明细：只在**新建**时写一条 `manual`，后续 `duration_min` 增长只更新 `tasks.spent_min` | `services/log_bridge.py` 模块注释 | 不阻碍 M0（数字总量一致），但“专注分布/工时回放”类卡片在 M1 前不可信；M1 切 `/tasks` 后由 `POST /tasks/{id}/focus` 写明细，桥接保持现状 | 🟡 **部分销（2026-12-12 收口）**：新 API 侧明细写入已核实落地——`POST /tasks/{id}/focus` 与 `timer/stop`（及 sync 同名 op，同源 `modules/work/service.py::add_focus`/`stop_timer`）均插入 `TimeEntry`；本次修两个真缺陷（`add_focus` 补 `exists_op` 幂等早退——此前同键重放撞 `change_log.client_op_id` 唯一约束直接 500（离线队列毒药消息），退回旧写法实测可复现；`day` 由裸 `date.today()` 改走 `clock.local_today()`，对齐 TD-26），并新增 `tests/test_time_entries.py` **6 例**锁定（退回不写明细/不幂等即红）；**剩余**：双写桥 `duration_min` 增长仍不补明细（并入 TD-32 退役链，M5 随 legacy 写路径一并清零）；「专注分布/工时回放」消费端未建（P1 功能，与卡同批做） | ✅ **已销（2026-12-13，TD-32 退役链）**：`log_bridge` 删除后「`duration_min` 增长不补明细」的问题源整体消失（legacy 写路径不存在，新写入只走 `POST /tasks/{id}/focus` / `timer/stop`，均插 `TimeEntry`）；「专注分布/工时回放」消费端未建属 P1 功能、不是债 |
| TD-19 | 内容级漂移无报警：绕过接口直接改库、还原旧备份后，`tasks` 与 `log_entries` 会长期不一致且无人提醒 | `log_bridge.drift()` 只比结构，`reconcile()` 需手动跑 | **已进本地闸门**（2026-12-01）：`scripts/quality_gate.py` 默认路径就跑 `bridge_logs.py`（退出码 2 = 有漂移），已写进 [RELEASE.md](../RELEASE.md) 步骤 5 与 [MILESTONES.md §十一](../20-PLANNING/MILESTONES.md) 固定动作 | ✅ **已销（2026-12-13，TD-32 退役链）**：「漂移的双方」之一已冻结——legacy 写路径退役后 `log_entries`/`subtasks` 是不再变化的只读快照，新写入只落 `tasks`/`change_log`，桥结构对账已无对象；`scripts/bridge_logs.py` 与闸门「双写桥漂移对账」步骤一并删除；索引侧漂移由 `check_search_index.py` 兜底（TD-35） |
| TD-20 | `.env.example` 与 `core/config.py` 脱节：19 个设置键未列（`sync_batch_limit` / `jwt_secret` / `backup_dir` 等），新人照模板配不出真实行为 | `backend/.env.example` vs `app/core/config.py` | M0-B 做“配置项单源”检查：从 `Settings` 反推模板，缺失则报失败（归入发布检查单或一个 pytest 用例）。**已做**（2026-12-01）：`tests/test_config_parity.py` 23 例双向对账——缺项 / 幻影键（`extra="ignore"` 会把多余键静默吞掉）/ 模板值必等于代码默认 / 豁免名单自身防漂移，随闸门默认路径跑 | ✅ M0-B（2026-12-01 核对新增） |
| TD-21 | `sync_devices` 表与设备接口不同步：表已建但**无写入方**，README 旧版曾把它列为已有接口 | `models/sync.py:77`；`git grep sync_devices` 仅模型/schema/注释命中 | 幻影接口已从 README 移除并在 DOMAIN-MODEL 标注现状；设备清单与游标登记随 M1 多用户一起做 | ✅ **已销（2026-12-31，M5-E）**：`app/shared/sync/device_repo.py` 为唯一写入方——登录成功（`POST /auth/login` 带 `X-Device-Id`）、`/sync/state` 与 `/sync/push` 按 `device_key` upsert（首见建行：UA→platform electron/android/web、name 取 UA 前 80 字符；再见刷新 `last_seen_at` / `last_cursor` 只增 / `last_pushed_at`）；`/sync/state` 与 `/sync/push` 响应回本设备 `device`，不新建对外设备接口；`register_device` 独立事务失败只 warn 不阻断登录；`test_sync_devices.py` 6 例 + `sync_consistency.py` 设备段锁定 |
| TD-22 | `users` ↔ `groups` 存在 FK 环，`drop_all` / `create_all` 的表顺序不确定 | `0001_baseline.downgrade` 曾报 `SAWarning: Can't sort tables for DROP`（`users.primary_group_id` → `groups.id`，`groups.leader_id` → `users.id`） | ✅ 已销（2026-12-13）：`groups.leader_id` 的 FK 加 `use_alter=True` + 显式约束名 `fk_groups_leader_id_users`。探针实测修正了原判断——**SQLite 方言会把 use_alter FK 照常内联**（「SQLite 不可用」不成立：约束不丢、`drop_all` 警告消失）；PG 路径由「环两侧退化为匿名 ALTER + 启发式顺序」变为确定性「先建 groups → 再建 users → 命名 `ALTER TABLE groups ADD CONSTRAINT`」，约束可精确 DROP。无新迁移、现有库 DDL 不变；`test_migrations.py` 两条 TD-22 用例锁双方言（PG mock 用 `to_metadata` 拷贝隔离跨方言语句缓存串扰） | ✅ 已销（2026-12-13，迁 PG 前置就绪） |
| TD-23 | `projects` 同名重复行一旦产生，该项目的每次建单**永久 500** 且不自愈 | 生产库实测：`sqlalchemy.exc.MultipleResultsFound`，`projects` id=7/8 同名「冒烟项目」，相差 42ms。`get_or_create_by_name` 按名取却只有 `UNIQUE(code)` | 三层修复（2026-12-01）：① `order_by(id).limit(1)` + savepoint 托住竞态；② `Project` 补**部分**唯一索引 `uq_project_owner_name_active`（不能用 `UniqueConstraint`：Project 带软删）；③ `0003_project_name_unique` 先去重再建索引。`tests/test_project_repo.py` 项目去重 7 例，摘掉 `limit(1)` 可精确复现原报错 | ✅ M0-B（2026-12-01 事故新增） |
| TD-24 | 备份只能手工复制文件，WAL 模式下漏 `-wal` 就是个落后的旧库 | 实测踩过：`Copy-Item` 只拷主文件得到的 `.bak` 主文件停在 16:20，而 `-wal` 已 4 MB | [DEPLOYMENT.md](../DEPLOYMENT.md) §2「备份与库重建」已写三件套口径与验证步骤；一键 `scripts/backup_db.py`（用 SQLite `Backup` API 而不是拷文件）随 M5 备份恢复流程一起做 | ✅ **M4b-D（2026-12-09）销账**：`services/backup_service.py` 用 SQLite Backup API（工作库 → 独立备份文件，WAL 内容天然一致）+ `workai-<ts>.db.sha256.json` 清单（sha256/size/version/alembic_head）+ 保留 14 份自动清理；恢复两段式 pending（校验清单+quick_check+版本锚点 → 重启钩子应用并自动 pre-restore 备份）；M-10 由 skip 转真 |
| TD-25 | `TaskRepository.list_page()` 的 `total` **忽略全部过滤条件**（只带 `owner_id + deleted_at`），明细页「共 N 条」与总览卡片数字必然不一致 | `repositories/task_repo.py`（`total_stmt` 未复用列表 `stmt` 的 where） | **已修**（2026-12-02）：谓词收敛成一个 `where` 列表，列表与 `total` 共用；游标只翻页、**不进 `total`**；顺手补上契约要的 `open` / `work_date_from` / `work_date_to` / `exclude_status`（`/api/v1/tasks` 同步透出，日期参数声明为 `date` 由 FastAPI 挡 422）；`OPEN_STATUSES` 落为 `app.db.models` 常量供 M1 其他卡片复用。`tests/test_task_repo.py` 23 例——把 `total` 退回旧写法能精确复现 **18 例红**；真实库实测 `?status=done` 由 `total=3` 变 `total=1` | ✅ M1 首项（2026-12-02） |
| TD-26 | 「今日完成」有两个独立错误源：① `completed_at` 存 UTC naive 而 `today` 是本地日历日，UTC+8 下**本地 00:00–08:00 完成的任务归到前一天**；② 桥接行 `status='done'` 却 `completed_at IS NULL`（实测本机 `tasks.id=2`） | `models/base.py:3-6`（两套时间口径）、`0002_data_bridge.py:145`（只在有 `end_time` 时写） | M1 修：`Settings` 新增 `local_timezone`，在服务层把本地边界换算成 UTC 半开区间后下推 SQL（不用 `date(tz(col))`，否则用不上 `ix_tasks_owner_completed`）+ `0004` 一次性回填 `completed_at=updated_at`；读路径过渡期用 `COALESCE`。契约与可复现算例见 [工作中心.md §四.3](../30-PRODUCT/工作中心.md)。**代码已落（2026-12-02）**：`app/core/clock.py`（时间基准唯一入口，日界末端=次日本地零点，DST 日 23/25h；时区解析失败炸可行动报错不静默回退 UTC）+ `LOCAL_TIMEZONE`/tzdata + 0004（`change_log` 补记账 device=`migration-0004` + 审计表精确 downgrade，备份三件套已验、`--sql` 预览已核）；`test_clock.py` 11 例 + `test_migrations.py` 4 例，闸门四项全绿（122 例）。生产库经用户确认已升级（id=2 回填、change_log 7→8、漂移 0），后端已重启并实测 TD-28 GET 只读生效 | ✅ **M1（2026-12-02）** |
| TD-27 | `ProjectRepository.stats()` 的分母含 `note`/`archived` 任务，项目进度环**系统性虚低** | `repositories/project_repo.py:107-116` | 修分母为 `status NOT IN ('note','archived')`，配单测（1 done + 1 note → `progress == 1.0`） | ✅ **M1（2026-12-02）**：落 `PROGRESS_EXCLUDED_STATUSES` 常量，并补 `progress`/`overdue_count` + 12 例 |
| TD-28 | `GET /stats/today` 在**只读接口里写库**：它调 `ensure_template_instances()` → `add_log()` → 双写桥产出 `tasks` + `change_log`。量级不是「偶尔刷首屏」：桌面精灵每 **60 秒**轮询一次该接口（`frontend/src/pet/PetApp.vue` L116），一天最多 **1440 次**写尝试；而且物化一旦报错，异常直接从 GET 冒出来把首屏打成 **500** | `api/v1/stats.py:12` + `repository.py:147`（桥接钩子）+ `repository.py:539-567` | **已修**（2026-12-02）：新增 `app/services/template_runner.py`，把物化收敛到三个允许写的时机——① 启动钩子（`lifespan`）、② 跨日兜底协程 `keeper()`（本地服务常几天不重启，只靠启动钩子会停在「开机那天」）、③ 显式 `POST /templates/run`（已存在的前端「立即生成」按钮，改 `force=True`）。当日桩只在**跑成功后**才写，失败不留假桩；测试需重置的进程态从三处变四处（已加进 `conftest._reset_process_state`）。`tests/test_template_runner.py` 10 例；把写挂回 GET 可复现 **3 例红**（两条「GET 只读」+ 一条「物化坏了不能把读接口打成 500」） | ✅ **M1（2026-12-02）** |
| TD-29 | 旧计时器把 `start_time/end_time` 写成**本地时间字符串**（`repository.py` `_now_str()`），而 `0002_data_bridge` 与运行期 `log_bridge` 把它们当 naive UTC 搬运 → 桥接来的完成时间**系统性快 8 小时**（UTC+8）。0004 只回填 `completed_at IS NULL` 的行，**不修此偏移** | `db/repository.py`（`_now_str()`）、`0002_data_bridge.py:117-118/145`、`services/log_bridge.py` | **已修（2026-12-02，方案 A 经用户确认）**：`_now_str()` 改 UTC + `stop_timer` 时长减法同步 UTC；新发现两处一并修——① `task_repo` CREATABLE/PATCHABLE 补 `started_at/ended_at`（原白名单静默丢弃 → 幻影漂移）+ `log_bridge` sticky（stop 不清 `tasks.started_at`）；② 前端 `date.ts` `asUtcDate`/`prettyDateTime`（原 `prettyTime` 把 UTC 串当本地解析显示慢 8h）+ AutomationView 三处。`0005_timer_utc_cleansing` 防御性清洗（生产库 0 污染行 no-op；偏移经 `clock.local_tz()` 计算、审计表自熄灭幂等、补记账 device=`migration-0005`、精确 downgrade；**0005 与代码修复必须同进同退**，只回退迁移会被重升误转新 UTC 行）。`test_timer_utc.py` 5 例 + 迁移 4 例（122 → 131），闸门 7/7 含前端三项；生产库备份 + 预览后 upgrade，重启实测通过 | ✅ **M1（2026-12-02）** |
| TD-30 | `schemas/task.TaskOut` 与 `task_service.serialize()` **两套字段清单靠人对齐**：serialize 输出了 `outcome_flags`，模型里没有 → FastAPI 按 `response_model` **静默过滤**，PATCH 打完标回不到前端（不报错、只是字段不见）。同类缺失：`started_at` / `ended_at`（TD-29 已把它们进 `CREATABLE`，模型仍未露出） | 2026-12-03 写 `test_overview.py` 时 `KeyError: 'outcome_flags'` 暴露；`schemas/task.py:TaskOut` vs `services/task_service.py:serialize()` 逐项对比 | **单一出口已收敛（2026-12-07 M2-D）**：`serialize()` 改为 `TaskOut.model_validate(raw).model_dump(mode="json")`——字段清单唯一、缺失即建不起来（不再有「响应里悄悄少一列」）；date/datetime 由 `mode="json"` 统一 ISO 化、`tags` 兜 `[]` 防 None。`test_task_repo.py` 两条用例锁「响应键集 == `TaskOut.model_fields` 恒等」（单条 + 列表两个出口）与日期/`tags` 形态 | ✅ **M2-D（2026-12-07）**（字段露出 ✅ M1 / 单一出口 ✅ M2-D） |
| TD-31 | §四.7 承诺的「可手动换一条」**在现契约下不可实现**：`quote` 卡只下发**当日那一条** `{text, day, source, index, count}`，前端能算出下一个序号 `(index+1)%count`，却**没有承载全部文本的数组**可取——按钮做出来是假动作（点了还是同一句） | 契约原文见 [工作中心.md §四.7](../30-PRODUCT/工作中心.md) 表第 2 行；实现在 `backend/app/services/overview_service.py`（只回 `quotes[index]`）；`frontend/src/views/DashboardView.vue` 的 `motto` 注释已就地声明「刻意不做换一条按钮」以免后来者以为漏了功能 | **定案 (i)，已落地（2026-12-07 M2-D）**：`QuoteCard` 增 `items: List[str]` 全量下发（63 条约几 KB；离线可用、零新接口），前端本地 `(index+1) % items.length` 轮换。`test_overview.py::test_quote_items_carry_full_list_for_local_rotation` 锁「与文案库全量一致（含顺序）+ index 自洽 + len==count」 | ✅ **M2-D（2026-12-07）** |
| TD-32 | 双写桥与新 API 对同一桥接任务的写权冲突：`_sync_subtasks` 以 `sort_order=legacy id` 为键全量对账、**键不命中即删行**——新 API 子任务会被桥接任务上任一 legacy 写清掉；legacy 字段映射还会回滚新 API 写的 `spent_min/ended_at` | 2026-12-04 B5 取证 `services/log_bridge.py` 删除语义时撞出（契约与守卫见 [工作中心.md §四.11](../30-PRODUCT/工作中心.md)） | 守卫已落（B5，`API_SUBTASK_ORDER_BASE` 键空间隔离 + 删循环跳过）。**M2-D 根治评估结论（2026-12-07）：暂不退役，触发条件未满足**——legacy `/logs` 仍有两条活写路径：① 模板物化 `POST /templates/run` → `template_runner` → `repo.add_log` → 桥；② 自动化规则五个 trigger（`log_created` 等）挂在 `/logs` 写路由的 `evaluate` 上，规则引擎与桥同生共死。退役路径（明确可执行）：模板物化改走 `task_service.create_from_raw(source='template', source_ref=<template_id>)` + 规则 trigger 迁 `task_created/task_updated` + `/logs` 写路由降只读（前端 B5 后已零调用）→ 桥可整体退役。排期建议随 M3 automation 模块化一并做（单独立项会增加一次双轨期）。当前残余风险仍由「前端无 legacy task 写调用方」兜底；索引侧漂移由 `POST /search/reindex` 兜底（TD-35） | ✅ **已销（2026-12-13，退役链五步全落地）**：① 模板物化直建 `tasks`（`template_runner` 不再走 `repo.add_log`）；② 规则 trigger 五词迁任务事件（`task_created/task_updated/status_changed/timer_stopped/focus_added`，迁移 `0012` 幂等改写存量规则）；③ `/logs` 写路由降只读（只留 GET）；④ `services/log_bridge.py` + `scripts/bridge_logs.py` + 启动 `resync_links()` + 闸门对账步骤整体删除，`repository.py` 写函数/桥挂钩瘦身约 270 行；⑤ 前端词表同步（`types/workflow.ts`/`AutomationView`/dry-run `task_id` 全量改 tasks 口径）。桥专属测试 **24 例**删除、UTC 守卫迁 `test_workflow_engine.py`、新增 `test_logs_retired.py` 3 例；pytest **405 → 382 passed / 3 skipped** 全绿，ruff 全绿。守卫常量 `API_SUBTASK_ORDER_BASE` 保留为数据契约（历史镜像行键空间隔离） |
| TD-33 | 文件名索引全量 diff：大目录（10k+ 文件）每次扫描重复读目录 | M2 开工登记（[LOCAL-BRIDGE.md §十三](LOCAL-BRIDGE.md)） | **已销（2026-12-13，P1）**：目录 mtime 游标剪枝——增量轮仍下钻所有子目录（每目录 stat 一次），mtime 未变复用缓存文件条目（不 readdir、不逐文件 stat），变了才重扫并与缓存对比产出 changed/removed（含整棵被删子树；根目录剪枝会漏后代变更故不做）；缓存落 `userData/scan-cache/<rootId>.json`（version + realpath 校验，坏则回退全量）；第九通道 `fs:scan-commit` 防缓存前移（全部页提交成功才落盘，截断/取消/失败不推进）；后端 `FileIndexSubmit.mode/removed`（incremental 的 final 跳过全量 diff，只应用显式 removed；缺省 full 兼容旧客户端）；entries 与 removed 同窗口分页。实测 10k 文件 + 1040 目录 NTFS 热态 **556ms → 38ms（14.6x）**；已知取舍：纯内容修改不 bump 目录 mtime → size/mtime 列滞后到目录下次条目变化（两列当前无消费方）；`scan.test.cjs` 6 例 + `test_files_bridge.py` +2 例，pytest 394 passed / 3 skipped | ✅ 已销（2026-12-13） |
| TD-34 | 多设备 `file_roots` 冲突：两台机器同一路径字符串含义不同 | M2 开工登记（[LOCAL-BRIDGE.md §十三](LOCAL-BRIDGE.md)） | 随 M4b 多设备同步设计裁决；M2 单机形态不阻塞。**M4b 评估（2026-12-09）：不改模型、无新增约束** | ✅ **已销（2026-12-31，M5-E 裁决确认）**：维持「不改模型」——`file_roots` 是本机白名单登记（桌面桥主进程 `file-roots.json` 为真源），跨设备同路径字符串本就无语义、不参与同步一致性；PROD §5.5 正式确认，无代码改动 |
| TD-35 | `search_index` 由服务层钩子维护，绕过服务的直写（迁移/脚本）不进索引 | M2 开工登记（[信息管理.md §十一](../30-PRODUCT/信息管理.md)） | **reindex 兜底已落地（2026-12-07 M2-D）**：`POST /search/reindex` 全量重建（七实体）。**闸门对账已落地（2026-12-13 本轮销）**：`search_service.audit()` id 级对账（missing=实体在索引缺→搜索丢结果 / orphan=幽灵行→幽灵命中 / malformed=脏 entity_id；表名与软删列从模型推导，`experience` 单数、`file_nodes` 无 deleted_at 自吸收），`scripts/check_search_index.py` 接入 `quality_gate.py` 默认路径（退出码 2=漂移 → 闸门 FAIL；原先排在被删的桥漂移对账之后，TD-32 后直接接库体检），`--fix` 走 reindex_all 全量收敛；`test_search_gate.py` 3 例锁判定与修复闭环。落地当日清掉 M2-D 遗留 8 条幽灵（task 4 / capture 3 / material 1，missing 全空），pytest 372 passed / 3 skipped | ✅ 已销（2026-12-13） |
| TD-36 | `materials.tags` 逗号字符串与 `tags` 表双轨 | M2 开工登记（[信息管理.md §十一](../30-PRODUCT/信息管理.md)） | **已销（2026-12-13）**：三域（material/document/experience）并轨 `*_tags` 关联表——迁移 0013 存量回填（trim/去空/去重保序/截断 40/上限 12）后原生 DROP COLUMN（downgrade 从关联表拼回）；实体 `tags` 变只读 property，API/schema 统一 `List[str]`（`TagListCompat` 兼容离线队列残留旧串；PATCH `[]`=清空、缺省=不动）；关键字搜索改 EXISTS 子查询、三域 tags 并入 FTS 正文；repo `sync_row_tags` 与 task 域共用清洗；前端表单逗号串输入不变（提交 split / 回填 join / 多 chip），旧缓存与旧变更流装载归一 | ✅ 已销（2026-12-13） |
| TD-37 | 日程无重复规则（recurrence）表，`events` 只能单条录入 | M2 开工登记（[信息管理.md §十一](../30-PRODUCT/信息管理.md)） | **已销（2026-12-13，P1）**：`recurrences` 规则表（迁移 0011；`events` 补 `recurrence_id` / `occurrence_date` + 部分唯一索引 `uq_event_recurrence_occurrence`，软删不挡重建），服务层**物化展开**未来 90 天为普通 events 行（daily / weekly / monthly，星期/月日钳制齐备，`_MAX_OCCURRENCES=200` 保险丝；occurrence 时刻按规则 `start_at` 的本地时钟平移，ADR-011），查询/同步/离线缓存零改动；`/recurrences` CRUD（权限沿用 `task:read`/`task:write`，**不进 sync 协议** → 离线置灰），改系列先软删今天起 planned 再重建（单条例外重置、done 保留），删系列 `future`（保留历史）/`all` 两档；每日 00:05 `recurrence_topup` 作业幂等补齐窗口（软删 occurrence 不复活；`entity_id_of_op` 预检挡 change_log 唯一约束重放）；导出清单九表含 recurrences；前端新建重复选择器 + 行「重复」徽标进系列弹窗；`test_schedule_recurrences.py` 12 例，pytest 384 passed / 3 skipped | ✅ 已销（2026-12-13） |
| TD-38 | `documents` / `document_versions` / `document_stats` / `ranking_snapshot` 不进同步协议（多端离线编辑会丢稿） | M3 新登（[知识库与度量.md §十四](../30-PRODUCT/知识库与度量.md)）；M4b-F 补录 | 在线写 + 离线置灰明示（M3-D 已落地）；协议化或 CRDT 在多端同步设计时评估 | ✅ **已销（2026-12-31，M5-E 裁决确认）**：维持「在线写 + 离线置灰明示」——长文离线合并成本高、琐碎对话不撑变更流（`conversations`/对话域同口径）；协议化/CRDT 与向量 RAG 留 M6；PROD §5.5 正式确认，无代码改动 |
| TD-39 | `visitor_hash` 依赖 `request.client.host`，反代部署后 IP 失真（去重失效/误并） | M3 新登（知识库与度量 §十四）；M4b-F 补录 | **已销（2026-12-31，M5-B）**：后端容器入口改 `app/serve.py`——把 `Settings.trusted_proxy_ips`（生产 `172.28.0.0/24,127.0.0.1`：compose 固定子网内的 nginx peer + Caddy→回环端口后 nginx 追加的 `$remote_addr` 跳）传给 uvicorn `proxy_headers` + `forwarded_allow_ips`（0.54 原生 CIDR，按 XFF 链从右向左剥离可信跳取真实 IP）；`_visitor_hash` 仍只读 `request.client.host`、不自行解析 XFF（不可信来源伪造头被忽略）；`test_prod_hardening.py` 用 uvicorn 真中间件锁可信/伪造两路 + serve 单源回归 | ✅ 已销（2026-12-31） |
| TD-40 | 排名历史快照不随当日数据自动刷新（只有读时按周期惰性重算） | M3 新登（知识库与度量 §十四）；M4b-F 补录 | `POST /ranking/recompute` 兜底；M6 排周期作业 | ⏳ M6 |
| TD-41 | AI 对话消息无保留策略（一期仅手动删会话，长期膨胀靠分页兜底） | M4b 新登（[AI助手与数据管理.md §十三](../30-PRODUCT/AI助手与数据管理.md)） | 列表/消息均游标分页；保留策略（按天数/容量清理）随 M5 备份保留策略一起定 | ⏳ M5 |
| TD-42 | SSE 经 nginx 反代时若缓冲未关，流式会退化为整段回复 | M4b 新登（AI助手与数据管理 §十三） | **配置与用例已交付（2026-12-31，M5-B）**：nginx `/api/`、`/api/v1/auth/`、`/api/v1/setup/` 三条 location 共用 `snippets/api-proxy.conf`（`proxy_buffering off; proxy_cache off;`）+ 后端 SSE 响应头 `X-Accel-Buffering: no` / `no-cache`（`test_assistant.py` 断言锁定）；实机 nginx 断线重连随 D1 主机部署复核 | 🟡 配置已交付（2026-12-31），实机复核待 D1 |
| TD-43 | 工具调用无频控（模型幻觉或误触发可能连续 propose/confirm） | M4b 新登（AI助手与数据管理 §十三） | **已销（2026-12-13，P1）**：滚动窗口频控——propose 每**会话**上限（默认 20 次/60min：超额降级普通对话 + 正文提示 + `ai.tool.rate_limited` denied 审计，target=conversation）、confirm 每**用户**执行上限（默认 10 次/60min：超额 429 `TOOL_RATE_LIMITED`，工具保持 proposed 可稍后重试）；计数账本 = `assistant_messages` 本身（不新建限流表），幂等重放 / expired / rejected 不占额度；三键配置 `AI_TOOL_PROPOSE_LIMIT` / `AI_TOOL_EXECUTE_LIMIT` / `AI_TOOL_RATE_WINDOW_MIN`（limit≤0 或窗口≤0 关闭对应频控，.env.example 同步）；`test_assistant_rate_limit.py` 5 例，pytest 392 passed / 3 skipped | ✅ 已销（2026-12-13） |
| TD-44 | `secret:rotate` 的 override 存 `app_settings`，随库备份一起含密钥（内网可接受） | M4b 新登（AI助手与数据管理 §十三） | 备份目录仅本机回环运维可见；M5 评估密文存储（与 AI key 密文一起） | ⏳ M5 |
| TD-45 | `db:reset` 不清桌面桥 `file-roots.json` 副本（重启后根显示 stale） | M4b 新登（AI助手与数据管理 §十三） | **已销（2026-12-13）**：`db:reset` 成功后桌面端逐根 `roots:remove`（扫描缓存随根删除，toast 带清根数；Web/APP no-op）；`/files` 对「本机已登记、后端在线却无副本」的根加「副本缺失」中性 badge + 移除重登记指引 | ✅ 已销（2026-12-13） |

## 八、接口规范（新接口一律遵守）

- 前缀 `/api/v1`，资源名复数，动作后置子路径（`/tasks/{id}/restore`、`/tasks/{id}/focus`）。
- 列表：游标分页 `?cursor=&size=`，响应 `meta:{total,next_cursor,page_size,server_time}`。
- 写操作 Header：`Idempotency-Key`（可选，重试必备）、`X-Device-Id`（可选）。
- 响应头 `X-Request-Id`：每响应必有（沿用合法入站值，缺失/非法回退 32 hex），与 `workai.access` / 业务日志里的 request_id 同值（M5-E）。
- 错误码：`{DOMAIN}_{REASON}`，例如 `TASK_VERSION_CONFLICT`、`TASK_NOT_FOUND`、`VALIDATION_ERROR`。
- 增量：`GET /sync/changes?since=<cursor>` 返回 `changes[] + next_cursor + has_more + min_cursor`；`cursor < min_cursor` 说明错过已压缩段，客户端走全量基线（`entityCache.rebaseline`，不清本地库）。
- 批量补传：`POST /sync/push` 接收变更集（≤ 200 条/批），**整批永远 200**，逐条给 `applied/duplicate/conflict/failed` + `details`；失败条不回滚整批。
- 同步概览：`GET /sync/state`（带 `X-Device-Id` 时登记本设备）返回 `server_cursor / min_cursor / open_conflicts / server_time / device`，供前端游标对比、跳窗判定与面板展示。
