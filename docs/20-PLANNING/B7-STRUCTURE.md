# B7 结构收敛 · 取证与开工方案

> 对应需求 1 / 15（工程化与目录分层）、[ADR-002](../10-ARCHITECTURE/ADR.md)（内部模块化）、[SYSTEM.md §四](../10-ARCHITECTURE/SYSTEM.md)（目录规划）、MILESTONES §三 B7、[工作中心.md §四.11](../30-PRODUCT/工作中心.md)（`routers/` 迁移归 B7）。
> 状态：**B7 全部收口，B8 也已收工（2026-12-05，v0.7.0）**：α=`api/v1/routers/` 12 文件迁移 + 两端 `modules/README.md` + ADR-018（`73a02d0`）；β=`modules/work` + `shared/sync` 样板域（`cf67c5f`）；B8 格式化单独提交（`d55677a`）+ 版本 bump 0.7.0 + 两处回写 + tag `v0.7.0`，`--release` **10/10 退出码 0**。P0 回归修复已完成（`c1ff50e`）。收工纪要见 [iterations/M1.md](../iterations/M1.md)。

## 〇、结论先行

1. **当前 HEAD 不是可收工基线**：`pytest` **17 failed / 226 passed / 6 skipped**（249 collected），`vue-tsc` **3 错**。根因是 M1 B5 的两处交付被 12-04/12-05 的提交用旧副本覆盖（后端 `tasks.py`/`task_service.py`、前端 `DashboardView.vue`）。详见 §二。
2. **B7 建议收窄（方案 α）**：只做「后端 `api/v1/*.py` → `api/v1/routers/` 机械迁移 + `modules/` 骨架与目录约定」，**不做全量搬迁**；`work`/`sync` 样板顺延到 M2 首个新模块（届时新目录即样板）。
3. **先修回归（P0），再动结构**。在红基线上做机械迁移，17 个既有红会让所有新红无法归因。
4. **全量 modules 收敛（方案 γ）明确否决**：500+ 文件重命名 / import 变更，收益要到 M2 才显现，与 M1 收尾风险不对称；M2 起用绞杀者模式替代。

## 一、现状取证（2026-12-05，只读）

### 1.1 结构清点

| 层 | 现状 | 数量 |
| --- | --- | --- |
| 后端路由 | `backend/app/api/v1/*.py` 平铺（含 `router.py` 汇总壳） | 13 个 .py（业务路由 12） |
| 后端服务 | `backend/app/services/*.py` 平铺 | 12（含 `__init__`） |
| 后端仓储 | `backend/app/repositories/*.py` | 5（含 `__init__`） |
| 后端 schema | `backend/app/schemas/*.py` | 12（含 `__init__`） |
| 前端视图 | `frontend/src/views/*.vue` 平铺 | 11 |
| 前端组件 | `components/business` + `components/ui` + `components/legacy` | 33 |
| 前端 store / api / composable / util / type | 平铺 | 10 / 11 / 8 / 12 / 11 |
| `modules/`、`shared/` | **两端均不存在**（`Test-Path` 双 False） | — |

### 1.2 迁移爆炸半径（决定 B7 范围的关键数字）

| 指标 | 实测 | 含义 |
| --- | --- | --- |
| 后端 `from app.*` import | **177 处**（`app/` 内） | 全量 modules 搬迁的文件面与 red-line 面 |
| 后端脚本引用 `app.` | 24 处（`scripts/*.py`） | 搬迁需同步改脚本 |
| 前端 `from '@/…'` import | **335 处**；相对导入 **0 处** | 全部走 `@` 别名——移动文件后改的是「路径字符串」，不是相对层级 |
| 路由被外部直接 import | tests 0 处、scripts 0 处（均只打 HTTP） | `routers/` 迁移的外部影响面**为零** |
| work 域 import 引用 | `task_service` 6 文件 32 行；`task_repo` 8 文件；`schemas.task` 2 文件 | 单域样板 ≈ 15 文件、约 50 处 |
| sync 域 import 引用 | `sync_service`/`conflict_repo`/`changelog_repo`/`schemas.sync` 共 8 文件 | 单域样板 ≈ 10 文件 |
| 前端动态路由导入 | `router/index.ts` 11 处 | 视图移位需同步 |

### 1.3 基线（HEAD `c17b0b2`，工作区干净，`origin/master` 同步）

```
cd backend && python -m pytest -q
226 passed, 17 failed, 6 skipped in 23.91s      ← 17 红全部在 tests/test_task_timer_subtasks.py

cd frontend && npm run type-check
src/views/DashboardView.vue(18,25): error TS2307: Cannot find module '@/composables/useLogs'
src/views/DashboardView.vue(191,55): error TS7006: Parameter 'd' implicitly has an 'any' type.
src/views/DashboardView.vue(767,42): error TS7053: Element implicitly has an 'any' type …
```

另核实：B5 `0c27883`、B6 `69dbbec` 均为 `origin/master` 祖先；MILESTONES 原「未 push」陈述已于 2026-12-05 订正为「已 push」。

## 二、P0：M1 回归取证与修复方案（B7 前置，独立提交）

### 2.1 后端：B5 五路由 + 九函数被 `1c0e5de` 覆盖

| 项 | 证据 |
| --- | --- |
| 丢失路由 | `HEAD:backend/app/api/v1/tasks.py` 仅 7 条；B6 版 **12 条**。缺 `timer/start`、`timer/stop`、`subtasks` POST/PATCH/DELETE |
| 丢失服务 | `HEAD:task_service.py` 仅 14 函数；B6 版 23 函数。缺 `_utc_naive`、`_get_task`、`_record_subtasks`、`start_timer`、`stop_timer`、`add_subtask`、`_get_subtask`、`update_subtask`、`delete_subtask` |
| 归因 | `git diff 69dbbec..HEAD`：`tasks.py −142`、`task_service.py −248`，最后一次改这两个文件的提交是 **`1c0e5de`（M4a 第 3 步）**；该提交基于 B5 之前的副本改写 |
| 仍完好的部分 | `schemas/task.py` 的 `Subtask*`/`TimerMark` 类、`sync_service` 五新 op、`log_bridge` TD-32 守卫、`models/work.py` 的 `API_SUBTASK_ORDER_BASE`、前端 `api/tasks.ts` 五个函数、`LogsView` 四 handler、`offline.ts` 五 op |

**连带故障**：`sync_service` 的 `timer_start/timer_stop` 分支调用不存在的 `task_service.start_timer` → 运行时 `AttributeError`（`test_push_new_ops_roundtrip_and_replay` 等 3 例红）；前端调用已有 `startTimer()` 会打 404。

**修复策略（语义合并，不是整文件回滚）**：

1. `tasks.py`：以 B6（`69dbbec`）的 12 路由版本为基，叠加 HEAD 的 M4a 权限层——5 条新路由与既有写路由同口径 `user: User = Depends(require("task:write"))`，服务调用首参 `user.id`；`list/create/patch/delete/restore/focus` 保持 HEAD 的 `require` + `scope_owner_ids` + `actor_id` 写法。
2. `task_service.py`：把上述 9 个函数追加回来（内部 `_get_task(uow, owner_id, task_id)` 语义不变），保留 HEAD 的 `list_tasks(uow, scope, …)` / `get_task(uow, scope, task_id, actor)` / `serialize(owner_id)`。
3. 不动 `schemas`、`sync_service`、`log_bridge`、`repositories`、`models`。

### 2.2 前端：DashboardView 被视觉轮提交覆盖

| 项 | 证据 |
| --- | --- |
| 现象 | HEAD 第 18 行 `import { useLogs } from '@/composables/useLogs'`，而该 composable 与 `stores/log.ts` **已在 B5 删除**（`Test-Path` 双 False） |
| 归因 | `git diff 69dbbec..HEAD -- DashboardView.vue`：`−246 / +135`；B6 版用 `useTaskStore + entityCache + taskAdapter` 接线，HEAD 回到 B3 时代的 `useLogs` 解构，但**同时保留了视觉十一～十三轮新增的 `sound` 新 API 与 `alerts` store**。实测 grep `api/tasks|useTaskStore|entityCache|taskAdapter` 均 **0 命中**——丢失的不只是 B5 四 handler，B2 的 `status_counts` 消费与 B3 的 tasks feed 接线也同样退回了 legacy `stats.by_type` |
| 幸存交付 | `LogsView` 四 handler、`FocusTimer` → `api/tasks`、`SettingsView` → `/overview`、`nav.ts` 的 `/projects` `/outcomes` ready、`router` READY_VIEWS、`api/logs.ts` 仅模板五函数、`LogCard` 无 `showTimer` 开关 |

**修复策略**：以 HEAD 为基（保留视觉轮改动），恢复 B6 的数据接线：
- 删 `useLogs` import 与解构；
- 恢复 `createTask/deleteTask/updateTask/startTimer/stopTimer/addSubtask/updateSubtask/removeSubtask` from `@/api/tasks`；
- 恢复 `useTaskStore` + `useEntityCacheStore, isLocalRow` + `OUTCOME_LABELS` + `createFromLogPayload/patchFromLogPayload/taskToLogEntry`；
- 恢复 `todayLogs = taskStore.todayTasks.map(taskToLogEntry)`、`loading`、`cache` 引用；
- 模板按 B6 版对 `stats/weekStats` 的消费点逐一替换（该段是合并的主要工作量）。

### 2.3 验证与提交

| 项 | 通过标准 |
| --- | --- |
| 后端 | `pytest -q` **249 collected 全绿**（17 红归零） |
| 前端 | `vue-tsc --noEmit` 0 错、`eslint .` 0 错、`vite build` OK |
| 运行期 | 重启后端（**确认 :8000 单 PID**）后冒烟：`timer/start`、`timer/stop`、`subtasks` 写回环 + `push` 三 op |
| Git | 单独 commit：`fix(M1): 恢复 B5 计时/子任务路由与 DashboardView 接线（回归修复）`，**不与 B7 混批** |

### 2.4 记录订正（文档诚信）

`1c0e5de` 与视觉十一～十三轮提交中「闸门全绿 / 196 例全绿」的陈述与 HEAD 事实不符，属「基于旧副本提交」——与 [M0-C.md §六](../iterations/M0-C.md) 记录的 IDE 回退事故同族。本文件与 MILESTONES 一并订正为「取证发现 17 红 + 3 TS 错」，不追溯改写历史提交。

## 三、B7 范围裁决

### 3.1 三个候选

| 方案 | 内容 | 工作量 | 风险 | 结论 |
| --- | --- | --- | --- | --- |
| **α（推荐）** | 后端 `api/v1/*.py` → `api/v1/routers/`（12 文件机械移动）+ `modules/` 骨架与约定（两端 README，不搬存量）+ ADR-018 | ≈ 半天 | 低：外部 import 面已实测为 0，pytest + 冒烟可全量兜底 | ✅ 推荐 |
| β（可选） | α + 后端 `modules/work` + `shared/sync` 两个样板域（≈25 文件、~80 处 import） | ≈ 1～1.5 天 | 中：需过 249 例 + 冒烟 + 脚本导入；models 不动可大幅降险 | ✅ 已拍板加做（12-05） |
| γ（否决） | 前后端全量 modules 收敛（500+ 文件、500+ import） | 3～5 天 | 高：M1 末做大搬迁，红灯难归因；收益在 M2 才显现 | ❌ 不做 |

**拍板记录（2026-12-05）**：用户选 **α+β**——α 为门禁基线（先过 §四 五条），β 紧随其后、单独 commit；两者都以 P0 回归修复为前置。**P0 已于当日修复完成**：后端 `tasks.py` 恢复 12 路由、`task_service.py` 补回 9 函数并叠加 M4a 权限层（逐段 diff 自 `69dbbec`）；前端 `DashboardView.vue` 回 B6 接线并保留视觉轮 sound 音量三档与 alertHistory 改动（删 `useLogs`）；门禁 243 passed + 6 skipped（=249）、vue-tsc/eslint/build 全绿；commit `c1ff50e`。

### 3.2 方案 α 的执行清单

**A. 后端路由目录（ADR-002 执行边界：路由文件 >8 即迁，现 12 条业务路由已满足）**

```
backend/app/api/v1/
├── __init__.py
├── router.py            # 保留为汇总壳：from app.api.v1.routers import (…)
└── routers/
    ├── __init__.py
    ├── admin.py  ai.py  auth.py  logs.py  overview.py  projects.py
    ├── setup.py  stats.py  sync.py  tasks.py  templates.py  workflow.py
```

- `main.py` 零改动（仍 `from app.api.v1.router import api_router`）——回滚半径最小。
- 路由文件之间无互引（已 grep 证实），只需改 `router.py` 一行 import。
- 同步更新 `tasks.py` 头注（「平铺」→「routers/」）与 ADR-002 的落点说明。

**B. `modules/` 骨架与约定（不搬存量）**

- `backend/app/modules/README.md`：新上下文落位规则（`modules/<ctx>/` 内聚 services / repositories / schemas；**models 仍留 `app/db/models/`**——`Base.metadata`、Alembic、`init_models`、admin 接管按 metadata 枚举全表，models 是数据层公共资产）；跨域只调对方 service 或只读投影，禁止直查表。
- `frontend/src/modules/README.md`：新域按 `modules/<ctx>/{views,components,stores,api}` 落位；`shared/` 承载 ui / utils / types / composables；存量不搬，新域先按此结构（绞杀者）；`@` 别名不变。
- 新增 **ADR-018「模块化落地节奏：绞杀者模式」**：ADR-002 的模块化决策不变，仅把「M1 做 work/sync 样板」修订为「M2 首个新模块即样板，存量按需迁移」；ADR-002 原文只加一行指向 ADR-018（不改号、不推翻）。

**C. 文档同步**：`SYSTEM.md §四` 当前状态、`MILESTONES` B7 行、`docs/README.md` 登记本文件、`工作中心.md §七` 的「routers/ 归 B7」改为指向本文件。

### 3.3 方案 β 的增量（✅ 已执行，2026-12-05）

| 域 | 迁入 | 不动 | 关键验证 |
| --- | --- | --- | --- |
| `backend/app/modules/work/` | `services/task_service.py`、`repositories/task_repo.py`、`schemas/task.py` | `models/work.py`（留 db/models） | `tasks.py`、`sync_service`、`log_bridge`、`seed_demo.py`、6 个测试文件的 import 改路径；249 例全绿 |
| `backend/app/shared/sync/` | `services/sync_service.py`、`repositories/{changelog,conflict}_repo.py`、`schemas/sync.py` | `models/sync.py`（留 db/models） | `sync.py`、`uow.py`、`repositories/__init__`、`load_replay.py` 改路径；249 例全绿 |

β 的取舍：能提前验证骨架，但 M2 的首个新模块（`capture`/`schedule`）本来就会验证同一套约定；若 M1 时间紧，α 已足够兑现 ADR-002 的硬触发条件。

### 3.4 明确不做

- OpenAPI → TS 生成（已裁 M2，TD-06 的实质已由 `types/api.ts` 信封层 + 手写契约缓解）。
- `models` 迁出 `app/db/models/`（迁移链 / Alembic / `create_all` 耦合，动它属高风险重构，收益为零）。
- 前端存量 `views` / `components` 重排（335 处 import 全动，收益在 M2 才显现）。
- `ruff format` / `prettier` 存量（B8 单独提交，TD-08）。
- 任何功能变更、口径 SQL、接口契约变更。

## 四、B7 验收口径

1. `pytest` 249 collected 全绿 + 前端三件套全绿 + 重启后端后冒烟全绿（P0 修复后基线）。
2. `git grep "from app.api.v1 import"` 仅剩 `router.py` 汇总壳一处；`git grep "app.api.v1.tasks"` 等外部引用 0 命中。
3. 路由迁移 commit **只含文件移动与 import 行**，无逻辑 diff（`git show --stat` 可核）。
4. `modules/` 两份 README + ADR-018 + SYSTEM/MILESTONES/docs-README/工作中心 五处文档同步。
5. M1 §八 七条验收 + M0 六条红线不回归。

## 五、后续计划（取证结论对排期的影响）

| 顺序 | 批次 | 内容 | 门禁 |
| --- | --- | --- | --- |
| 1 | **P0 回归修复** ✅ `c1ff50e` | §二 全部内容，独立 commit | 249 全绿 + 前端三件套已过；live 冒烟待下次起服补（`Get-NetTCPConnection -LocalPort 8000` 当前无监听，测试已覆盖全路由） |
| 2 | **B7-α+β** | §3.2 + §3.3，α 与 β 分两个 commit | §四 五条（每段各自跑满）——**α ✅（2026-12-05）**：249 例 + 三件套 + 重启后冒烟 **91/91**（含 §11 计时/子任务/五 op 写回环，兼作 P0 遗留 live 冒烟）；起服前发现 dev 库无 `alembic_version` 且缺 0006 `users` 三列（12-03 `create_all` 生成后未跟进迁移）→ 按「SQLite Backup 备份 → `stamp 0005` → `upgrade head`」修复，行数 7/7/7 不变；**β ✅（2026-12-05）**：`modules/work` + `shared/sync` 落地（≈20 文件 import 更替，models 零改动），249 例 + 三件套 + 冒烟 91/91；两段各自独立 commit |
| 3 | **B8 收工** | `ruff format`/prettier 存量单独提交（`d55677a`）；`iterations/M1.md`；REQUIREMENTS 两处回写；CHANGELOG；tag `v0.7.0` | `quality_gate --release` 退出码 0 ✅ **10/10（2026-12-05）** |
| 4 | **M2** | 首个新模块（`capture` 或 `schedule`）直接落 `modules/` 即样板；OpenAPI→TS；events/projects 写；Local Bridge | M2 验收 |

M2 起一律「新模块即样板」：不再为「补搬老代码」单开批次；老模块仅在因功能改动必须触碰时顺带迁入。

## 六、风险登记

| 风险 | 等级 | 缓解 |
| --- | --- | --- |
| P0 修复时二次覆盖（再次基于旧副本合并） | 高 | 只从 `69dbbec` 取函数体与路由，逐段 diff 核对；修完立即跑 249 例并提交，不攒批 |
| 路由迁移打断运行中后端 | 低 | 迁移后必须重启（单 PID 校验）再冒烟；`main.py` 入口不变 |
| `modules/` 约定与代码脱节 | 中 | 约定落 README + ADR-018；M2 首个模块验收时核对 |
| 视觉轮还有其它旧副本覆盖未被发现 | 中 | P0 修复后跑一次全量 `quality_gate --release` + 浏览器走查（键位/空态/离线三脚本） |