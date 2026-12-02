# 迭代纪要 · M0-C 前端地基与 outbox 协议对齐

| 项 | 值 |
| --- | --- |
| 里程碑 | M0（地基，冻结新功能）· 子项 M0-C（用户拍板 **2-B**：优先于 M0-B） |
| 时间 | 2026-11-30 ~ 2026-12-01 |
| 覆盖需求 | 13（断网不清数据，主线）、3、4（六板块 IA）、1、15（目录与分层）、16（本纪要） |
| 相关文档 | [REQUIREMENTS.md](../00-CHARTER/REQUIREMENTS.md) · [SYSTEM.md](../10-ARCHITECTURE/SYSTEM.md) · [ADR.md](../10-ARCHITECTURE/ADR.md) · [MILESTONES.md](../20-PLANNING/MILESTONES.md) · [FEATURE-MATRIX.md](../20-PLANNING/FEATURE-MATRIX.md) · 前序 [M0.md](M0.md) |
| 结论 | 🟡 **部分达成**：`outbox 协议对齐` + `配置驱动导航` 两项已交付并实跑证明（红线用例 1 用真 50 条通过）；`modules/ + shared/` 目录骨架与 `OpenAPI → TS 类型` **未做**，移交 M1（理由见 §七） |

## 一、为什么先做 M0-C（方向，不是待办）

M0-A 把后端改成了「变更集 + 幂等 + 冲突留存」，但前端 `stores/offline.ts` 当时仍是旧语义：
**断网时记原始 HTTP 请求，联网后逐条重放，遇到 4xx 直接丢弃防死循环。**

后果是需求 13 的丢数据路径（D1）只修了后端一半——服务端不再静默丢弃，客户端自己丢。
所以 M0-C 的唯一主线就是把这个缺口闭合，其它（目录重构、类型生成）都可以等 M1。

## 二、本轮做了什么

### 后端（把 push 通道接出来）

| 文件 | 改动 | 为什么 |
| --- | --- | --- |
| `app/api/v1/sync.py` | 新增 `POST /sync/push`、`GET /sync/state`；保留 `/changes`、`/conflicts` | 前端补传需要一个**批量、逐条计分**的入口，而不是让客户端自己拼 N 次单条请求 |
| 同上 | `push` 路由**刻意不注入 `get_uow`** | 批量是逐条独立事务的；挂一个请求级事务会把已落库的结果压在未结束的读事务上，白占 SQLite 连接（单写者形态下尤其贵） |
| `app/services/sync_service.py` | `push_ops` 输出键对齐 schema（`applied/duplicates/conflicts/failures`），尾部复用 `sync_state()` | 原实现返回单数键 `duplicate/conflict/failed`，`response_model` 会**静默丢掉这些字段**——看着 200，计数全空 |
| `app/schemas/sync.py` | `OpResult` 增加 `details` | 校验失败时把 `pydantic.errors` 带回来，否则前端只知道「失败了」不知道为什么 |
| `scripts/smoke_api.py` | 新增第 8 节 12 条 push 断言 | 「坏条不连累好条」「整批重发等价一次」只有端到端断言才拦得住 |

### 前端（M0-C 主体）

| 文件 | 改动 | 为什么 |
| --- | --- | --- |
| `src/types/sync.ts` | 新建，与后端 `schemas/sync.py` 一一对应的 `OutboxOp / PushOp / OpResult / PushResult / SyncState` | 协议对齐的前提是有一处**共享契约**，不是散在拦截器里的字段拼装 |
| `src/utils/idb.ts` | **DB_VERSION 1→2**：`queue` → `ops`（keyPath `client_op_id` + `by_state` 索引）+ `meta`（游标、设备号、上次同步时间）；`onupgradeneeded` 用游标把 v1 条目逐条搬成带 `legacy` 字段的 op 再删旧 store | 老用户手上可能**正躺着未补传的写操作**。升级如果丢队列，等于在最核心的需求上违约，所以是「无损迁移」而不是清空重建 |
| `src/stores/offline.ts` | 重写（约 336 行）：`opFromRequest`（`/tasks*` 协议化成变更集，其它实体标 `entity:'unknown'` 走 legacy）、`toPushOp`、`settle`、`pushTaskOps`（批量）、`replayLegacy`、`flush(force)`、`refreshState`（游标 + 冲突 + 增量）、`retry/forceLocal/acceptRemote/drop`、`init` | 状态机代替「重放 + 丢弃」：`pending → applied/duplicate` 出队；`conflict/failed` **留在队列里等人处理** |
| `src/api/client.ts` | axios 声明合并 `__noQueue`；请求注入 `X-Device-Id`；网络层失败改调 `enqueueRequest`；错误消息优先取服务端 `detail/error.message` | `__noQueue` 是必须的——同步自身的请求若进队列会形成「排队触发同步」的自指循环 |
| `src/api/sync.ts` | 新建，四个同步接口全部 `__noQueue: true` | 同上 |
| `src/config/nav.ts` | 新建（202 行）：六大板块 + 每项 `ready/milestone/planned/action`，路径取 [FEATURE-MATRIX.md](../20-PLANNING/FEATURE-MATRIX.md) 的规范值 | 需求 3 的一级导航必须**只有一个来源**，否则侧栏、路由、命令面板会各说各话 |
| `src/router/index.ts` | 由 `nav.ts` 生成路由：`READY_VIEWS` 命中真视图，未就绪挂 `PlaceholderView`；`LEGACY_REDIRECTS` 保 `/logs→/tasks/today`、`/ai→/assistant`；`afterEach` 写页面标题 | 六板块要现在就在导航里成立（用户能看见方向），但不能因此砍掉旧页面的可用性 |
| `src/components/business/SyncPanel.vue` | 新建（177 行）：连接态、上次同步、本机/服务端游标、待同步/失败/冲突三页签，逐条 `重试/丢弃/以本地为准/用服务端` | 需求 13 的「不丢」必须**可看见**：看不见又回不来的数据比报错更危险，所以代码绝不自动清理 |
| `src/views/PlaceholderView.vue` | 新建：标出所属板块、里程碑与 P0/P1 计划清单 | 占位页要回答「这块什么时候有」，而不是「敬请期待」 |
| `src/layouts/DefaultLayout.vue` | 分组渲染导航；侧栏状态条改成可点击的「N 条待补传 · M 条待处理」；顶栏 `sync-pill` + 角标；挂 `<SyncPanel />` | 同步状态是全局事实，入口也该是全局的 |
| `src/styles/index.css` | 追加 346 行（分组导航 / 同步面板 / 占位页 / `.text-success\|warning\|danger`） | 复用既有 tokens 与 `glass-*/btn-glow/segmented` 约定，不引入新设计语言 |
| `src/components/business/CommandPalette.vue` | 导航项切到新 IA 路径，增「打开：同步状态与离线队列」 | 命令面板必须跟导航同源，否则成新的事实分叉点 |

## 三、实跑结果 / 验收证据

```
命令                                        结果
python scripts/smoke_api.py                 ✅ 41 passed / 0 failed（M0-A 是 29，本轮 +12 条 push 断言）
npm run type-check                          ✅ 无错误
npm run lint                                ✅ 无错误无警告
npm run build                               ✅ 5.58s，PlaceholderView 独立 chunk 正常产出
```

**push 分桶证据**（冒烟第 8 节，一批 4 条：好 create / 缺标题 create / 陈旧 update / 离线 focus）：

```
首推  {"applied":2,"duplicates":0,"conflicts":1,"failures":1}   ← 坏条没连累整批
重发  {"applied":0,"duplicates":2,"conflicts":1,"failures":1}   ← 幂等：已生效的不再二次生效
GET /sync/state  {"server_cursor":12,"open_conflicts":3,"server_time":"2026-11-30T12:18:12"}
清理后  残留 tasks=0 change_log=0
```

### 红线验收用例 1（MILESTONES §二）：断网 50 条 → 恢复 → 服务端 50 条全在

不是推算，是浏览器里真跑（playwright，前端 dev :5173 + 后端 :8000）：

| 步骤 | 动作 | 观测 |
| --- | --- | --- |
| 1 | 拦掉 `/api/*`（只按 pathname 匹配），连续 50 次 `POST /tasks` | `queued:50, ok:0`；IndexedDB `ops` 计 50 条，全部 `task:create:pending`，每条带 `client_op_id` + `ref_uuid` |
| 2 | **仍断着网 reload 页面** | `opsCount:50 states:{pending:50}`；侧栏 `后端已连接 50 条待补传` → 证明落在 IndexedDB 而不是内存 |
| 3 | 开新标签页（网络正常），不做任何手动操作 | 队列自动 `left:0`；侧栏回到 `变更集同步已就位（outbox 已对齐 /sync/push）` |
| 4 | 直接查服务端 | `tasks=50 distinct_titles=50 duplicates=[] change_log=50` → **零丢失、零重复、每条一个变更** |
| 5 | 清理演练数据 | `已清理 50 条，残留 tasks=0 change_log=0`（临时脚本用完已删） |

其它已核：`/projects` 占位页正常渲染；`/logs → /tasks/today`、`/ai → /assistant` 重定向正常；六板块芯片（M1/M2/M3/M4）全部按 [nav.ts](../../frontend/src/config/nav.ts) 渲染。

> **NFR 对照**：[SYSTEM.md §六](../10-ARCHITECTURE/SYSTEM.md) 写的是「1000 条队列重放 < 15s」。本轮实测 50 条，**未达该量级**，1000 条压测归 M0-B。

## 四、发现并修复的缺陷

| ID | 现象 | 根因 | 修复 | 是否登记台账 |
| --- | --- | --- | --- | --- |
| — | 前端补传后服务端计数全空 | `push_ops` 返回单数键，与 `PushResult` 复数字段不符，`response_model` 静默丢字段 | tally 内部计数 + 显式映射输出 | 否（本轮引入本轮修） |
| — | 校验失败只知道「失败了」 | `OpResult` 无 `details` | schema 加 `details`，冒烟回显 `SYNC_OP_INVALID` | 否 |
| — | 手动点「立即同步」没反应 | 网络失败后进入指数退避，把人的显式动作一起挡了 | `flush(force=true)` + `nextRetryAt=0`；`retry/forceLocal` 均走 force | 否 |
| — | 同步请求把自己排进队列，越同步越长 | `GET /sync/*` 失败也触发离线拦截器 | 模块声明合并 `__noQueue`，`api/sync.ts` 全部标记 | 否 |
| — | 侧栏角标存在但 `ref_uuid` 回填只改内存 | `settle` 出队前未把服务端 `entity_id` 落库 | `opsPatch` 同事务写回 | 否 |
| — | 冒烟清理按 `entity_id` 删冲突未带 `entity_type` | `entity_id` 是数字串，跨实体类型会撞 | 加 `entity_type='task'` 条件 | 否（护栏修正） |
| TD-12~15 | 见 §七 | legacy 通道 / 无本地实体缓存 / pull 不回写 / 无合并 UI | 移交 M1 | ✅ 已登记 [SYSTEM.md §七](../10-ARCHITECTURE/SYSTEM.md) |

## 五、本轮决策（前三条来自用户拍板，第四条是执行中立下的架构决策）

1. **1-A（TD-09）**：`backend/data/*.db` 用 `.gitignore` + `git rm --cached` 移出跟踪，**不清理 Git 历史**。
   后果必须写实：*历史提交与 GitHub 远端仍含真实工作记录*。彻底清除需要 `filter-repo` + 强推（历史级破坏操作），**仍待单独授权**。
   未新增 ADR——这是执行方式的选择，不是架构决策；记在 [SYSTEM.md TD-09](../10-ARCHITECTURE/SYSTEM.md) 与本文即可。
2. **2-B（排期）**：M0-C 优先于 M0-B。理由见 §一——先堵丢数据路径，再谈测试与 CI 覆盖。
   代价已知：M0-B 的 pytest / CI / seed_demo 顺延，本轮仍以**冒烟 + 浏览器实跑**作为证据链（ADR-014 允许，M1 起强制单测）。
3. **3-A（组长视角保持在 M4）**：本轮**不**为组长视角提前实现任何看板与聚合，仅在导航与占位页里显式标出「M4」，让用户看得见它在哪。
   已同步到 [SECURITY.md §三](../10-ARCHITECTURE/SECURITY.md)（六项功能仍全部 M4/M6）与 [ADR-007](../10-ARCHITECTURE/ADR.md)。
4. **新增 [ADR-015](../10-ARCHITECTURE/ADR.md) 配置驱动 IA**：导航 / 路由 / 命令面板同源于 `config/nav.ts`，未就绪页面走占位而不是隐藏。这是本轮真正立住的一条结构性决策，值得独立编号。

## 六、踩坑与环境注意（写给下一次开工的人，含未来的自己）

| 坑 | 结论 |
| --- | --- |
| `page.unroute(predicate)` **摘不掉拦截** | 两次调用里的谓词是不同函数实例，Playwright 匹配不上 → 后续所有 `/api/*` 仍被 abort，表现为「恢复网络了但补传一直 Network Error」。**换一个新 page 即可**（route 是 page 级的）。这类假失败先怀疑脚手架，再怀疑代码 |
| `page.route('**/api/**')` 会误拦 vite 模块 | `/src/api/client.ts` 也被吃掉，结果 `#app` 空挂载 + 一堆 `ERR_FAILED`。模拟断网要用谓词：`new URL(url).pathname.startsWith('/api/')` |
| `context.setOffline(true)` + `reload` | dev 模式下 JS 本身要联网拉取，直接 `ERR_INTERNET_DISCONNECTED` 白屏。离线只拦 API 层，别用浏览器级 offline |
| uvicorn **没有 `--reload`** | 改后端必须重启才生效；用 `Get-CimInstance` 看命令行确认，别凭印象 |
| `Start-Process` 起的长驻进程 | 会在工具命令结束时随进程树被清掉；长驻服务一律用 IDE 后台终端（`is_background`） |
| eslint `vue/attributes-order` | `<component>` 上 `:is` 必须排在 `v-for`、`:key` 之前 |
| 基础类名不要凭直觉写 | 按钮是 `btn-glow btn-primary\|btn-ghost\|btn-danger btn-sm`（**没有 `.btn`**）；分段控件是 `.segmented button`（**没有 `.segmented-item`**）；`text-success/warning/danger` 本轮才补进 `index.css` |
| 演练写在真库上 | `backend/data/worklog_data.db` 是生产数据。任何写入型演练都要**按可识别前缀**造数据并当场核验清理（本轮前缀 `离线演练-`），别指望事后手工找 |
| **工作区会被 IDE 回退，不是 git 行为** | 本轮出现过一次：46 个已提交文件被删 + 5 个文件写回旧内容，而 `git reflog` 里**没有任何 reset/checkout**——说明是 IDE 层面的 rollback/local history，不是命令造成的。最危险的是 `.gitignore` 的 `backend/data/*` 保护被写回去，再 commit 一次就把真实库推进公开仓库。处置口径：先 `git diff <旧提交> -- <改动文件>` 证明工作区无独有内容 → 备份到仓库外 → `git restore .` → 重跑冒烟确认地基无损。**不要急着重新写代码** |
| 内存副本会掩盖文件丢失 | uvicorn / vite 跑的是加载进内存的旧代码，文件被删了服务照样绿。发现异常先确认进程启动时间，必要时杀掉重启再测 |

## 七、遗留与下一步

**M0-C 内未做（诚实记一笔）**

- `modules/ + shared/` 目录骨架：本轮只新增了 `config/`、`api/sync.ts`、`types/sync.ts` 三处轻结构，没做大搬迁。理由是 M1 才定得住 work/schedule/capture 的边界，现在搬一遍 M1 还得再搬一遍。→ 并入 M1。
- `OpenAPI → TS 类型` 自动生成：`types/sync.ts` 是手写的，与后端 schema 存在漂移风险 → 并入 M1（TD-06）。

**新登记技术债（[SYSTEM.md §七](../10-ARCHITECTURE/SYSTEM.md)）**

| ID | 现象 | 处置 |
| --- | --- | --- |
| TD-12 | 前端 UI 仍以 `/logs` 为主，走的是 legacy 原样重放通道，协议化 push 只覆盖 `/tasks*` | M1 切 `tasks` 后旧通道降级为只读兼容（与 TD-05 同批） |
| TD-13 | 离线新建的任务不会立刻出现在列表（无本地实体缓存），只保证不丢；`update/delete` 依赖已知 `entity_id` | M1 做 optimistic 本地缓存 + `ref_uuid` 间接寻址 |
| TD-14 | ~~`pull` 到的远端变更只推进游标与计数~~ → 已收口为「只报差距不推进游标」（内容未落地就存档游标 = 把这批变更对本设备永久划掉） | 埋雷已拆 ✅；增量应用仍属 M1 |
| TD-15 | 冲突只有「以本地为准 / 用服务端」二选一，无字段级合并 UI | M1 面板内做，M4 移到数据管理页 |
| TD-16 | 1000 条重放 < 15s 的 NFR 未实测（本轮只到 50 条） | M0-B 出压测脚本 |
| TD-17 | `git rm --cached` 未提交，且 Git 历史/远端仍含真实库 | **已提交并推送**（c5f9876）；清历史按拍板 1-A 不做 |
| TD-18 | 双写桥只在**新建**时补一条 `time_entries`，后续增长只动 `tasks.spent_min` | M1 切 `/tasks` 后由 `/tasks/{id}/focus` 写明细 |
| TD-19 | 内容级漂移不进启动路径，靠手动 `--reconcile`，无人报警 | M0-B 进发布检查单；M5 恢复流程带一次 |
| TD-20 | `.env.example` 缺 19 个设置键，照模板配不出真实行为 | M0-B 做配置项单源检查 |
| TD-21 | `sync_devices` 表已建但无写入方，README 曾把它列为已有接口 | 幻影接口已修；设备登记随 M1 多用户做 |

**下一步（按用户拍板顺序）**

1. **M0-B**：pytest 骨架（把冒烟里的核心判定下沉为 service 单测）+ ruff/black **进本地脚本与发布检查单**（用户拍板 3-A：**不建 `.github/`**，仓库里本来也没有 CI）+ `scripts/seed_demo.py` + 版本 bump 0.6.0（TD-10）+ kill -9 强杀演练（M0 红线用例 4）+ 1000 条重放压测（TD-16）。
2. **M0 收尾**：红线用例 7「退出登录不清本地库」目前只有占位页与约束文案，M4 登录上线时锁成自动化用例。
3. **M1**：工作总览 v2 + 工作中心闭环，顺带清 TD-12/13/14/15 与目录骨架。

**需要用户拍板**（2026-12-01 已全部拍板）

| 事项 | 结论 |
| --- | --- |
| 是否现在提交本轮变更（TD-09 的 `rm --cached` + M0-C 代码 + 文档） | ✅ 已提交并推送（c5f9876 → origin/master）。遗留问题：commit message 复用了上一条文案，与实际内容不符，见 §九 |
| 是否清理 Git 历史里的真实库 | ✅ 拍板 1-A：**不清**，只停跟踪；真要清需单独授权 |
| M0-B 的 CI 落在哪 | ✅ 拍板：**本地脚本 + 发布检查单**，不建 `.github/`（与真实库仍在远端历史的现状匹配） |
| 双写桥是现在做还是 M1 做 | ✅ 拍板：**现在做**，不留到 M1 补历史（越晚洗的分叉越多），见 §九 |

## 八、数据与发布动作

- [x] `CHANGELOG.md`：本轮已记入「Unreleased · M0 地基」段落（后续已随 M0 收工改名为 **v0.6.0** 段）
- [x] 版本号同步按 [RELEASE.md](../RELEASE.md) 的 7 处落点清单：**已由 M0-B 收尾执行**（2026-12-01 bump 0.6.0，旧文案「四处」已修正）
- [x] 打 tag：**已完成（2026-12-02）**——M0 于 2026-12-01 收工（红线口径改为六条全绿，原第 7 条下移 M4）；后端已重启并补跑 `quality_gate.py --release` **10/10 全 PASS**，已打 `v0.6.0`（详 [M0-B.md §八](M0-B.md)）
- [x] 备份：本轮无迁移，未改库结构；演练数据已按前缀精确清理（服务端复核 0 残留）
- [x] 技术债台账已刷新：TD-09 状态更新 + 新增 TD-12~17（收口补丁又补登 TD-18~21，并刷新 TD-05/08/10/12/14/17）
- [x] 文档已同步：MILESTONES / SYSTEM / ADR-004+015 / FEATURE-MATRIX / REQUIREMENTS / SECURITY / README / docs-README

## 九、收口补丁（2026-12-01，提交 c5f9876 之后）

提交后做了一次「代码 vs 手册」全量核对，发现三类问题并当场收口。

### 9.1 核对结论：文档比代码乐观的地方

| 手册说 | 代码实际 | 处置 |
| --- | --- | --- |
| README 有 `/sync/devices` | 无该路由，`sync_devices` 全仓无写入方 | 移除幻影接口，登记 TD-21 |
| 0002 迁移「subtasks 不迁移」 | 0002 第 176-190 行**确实在搬**，`sort_order` 存旧 id | 修正 [DOMAIN-MODEL §4.1](../10-ARCHITECTURE/DOMAIN-MODEL.md) |
| RELEASE 版本号「四处同步，改 main.py」 | 真源是 `config.py:app_version`，实际 **7 处**落点 | 重写清单并标注旧写法是错的 |
| MILESTONES / 本文旧版都写「ruff/black 配置**进 CI**」 | `.github/` **从未存在**（`git log --all -S` 可证），全仓没有任何 CI 工作流 | 口径改为「本地脚本 + 发布检查单」（拍板 3-A） |
| ADR-015 说 nav.ts 同时生成侧栏/路由/**命令面板** | CommandPalette 硬编码 5 条导航 | 已改为 `NAV_SECTIONS` 派生，ADR 不再超卖 |
| 全仓测试 | **0 个测试文件，Git 历史从未有过** | TD-08 整项上提到 M0-B |

### 9.2 双写桥（本轮唯一的功能级缺口，已补）

0002 只搬走当时那批数据，此后 `/logs` 的所有写入仍只落 `log_entries`——`tasks`/`change_log` 不再增长，同步协议看到的世界从那天起就是空的。这直接违背需求 13「本地与线上一致」，所以按拍板现在就补。

- 新增 `backend/app/services/log_bridge.py`：字段映射与 0002 **同口径**（`client_uuid = "legacy:<log_id>"`），先 diff 再下发 patch（`TaskRepository.patch()` 是无条件 `version += 1`）
- `repository.py` 9 个写函数在 `commit()` 之后挂钩；桥接失败只记日志，绝不让用户这次操作报错
- `main.py` lifespan 启动自愈 `resync_links()`（上限 500 条，超了提示跑脚本）
- 新增 `backend/scripts/bridge_logs.py`：默认报漂移（退出码 2 = 有漂移），`--one` / `--all` / `--reconcile`
- `smoke_api.py` 新增第 9 节 10 条断言：`POST /logs` 产出 task 且进 `change_log`、重跑幂等不涨版本、无变化 patch 不涨版本、子任务同步、删除产生墓碑、清理无残留

### 9.3 前端游标埋雷（TD-14 收口）

`refreshState()` 拉到远端变更后只 `metaSet('cursor')` 不落地任何内容——本次只拉 200 条，推进游标等于把剩下的变更对本设备永久划掉。已改为**只算差距不推进游标**，SyncPanel 增加说明性文案。

### 9.4 验收

| 项 | 结果 |
| --- | --- |
| `python scripts/smoke_api.py` | **51 / 51** 全通过，0 失败（原 41 项 + 双写桥 10 项） |
| `python scripts/bridge_logs.py` | 待补桥 0 / 孤儿 0，退出码 0 |
| 冒烟残留 | `tasks=0 change_log=0 log_entries=0`（按前缀 `冒烟桥接-` 精确清理） |
| `npm run type-check` | 绿（无输出，exit 0） |
| `npm run lint` / `npm run build` | 均绿（exit 0）；build 产物 dist/ 正常，PWA 预缓存 25 项 |
| 浏览器回归（只读走查） | 命令面板 **20 条「前往：…」** 导航项（由 `NAV_SECTIONS` 派生，无重复），输入「今日/任务」过滤正常、↑↓ + 回车可跳转（`/overview` → `/tasks/today`）；SyncPanel 亮/暗双主题渲染正常，「落后 3」与「只报差距不推进游标」文案到位；**console error 0 条** |
| 全仓相对链接审计 | 修 2 条断链（SYSTEM→PRINCIPLES、MILESTONES→TEMPLATE），其余全绿 |

### 9.5 仍遗留

- `c5f9876` 的 commit message 复用了上一条的 `feat(workflow): 添加工作流规则引擎与自动化管理页面`，与 M0-C 实际内容（67 files / +6135）不符。**已推远端，不做 force push**，本轮收口单独提交并在 message 里写清。
- 本地游标不再推进 ⇒ 面板会长期显示「落后 N」（本机游标 0）——这是**故意诚实的**，真要实现增量应用要等 M1 本地实体缓存；若要它归零，只能等 M1，不能回到“默默推游标”的老路。
- 双写桥的 `time_entries` 明细粒度（TD-18）与内容级漂移报警（TD-19）本轮不做，分别归 M1 / M0-B 检查单。
