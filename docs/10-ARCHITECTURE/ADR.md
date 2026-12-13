# 架构决策记录（ADR）

> 编号被代码注释引用（`ADR-003/004/007/011/012`），**只增不改号**。
> 推翻既有决策请新增一条并写 `Supersedes ADR-xxx`，旧条目状态改为 `Superseded`。

| ID | 决策 | 状态 |
| --- | --- | --- |
| 001 | 前端保留 Vue 3，不迁移 React | Accepted |
| 002 | 内部模块化 `modules/ + shared/`，顶层目录名不动 | Accepted |
| 003 | SQLAlchemy 2 + Alembic；SQLite(WAL) 为主、PG 可切换 | Accepted |
| 004 | 同步 = 变更流 + 幂等 + 乐观锁 + 冲突留存 | Accepted（**M0-A 后端 + M0-C 前端已全链路对齐**） |
| 005 | 一个用例 = 一个 UnitOfWork = 一个事务；单 Engine 连接池 | Accepted |
| 006 | 迁移只复制不删除 + legacy 护栏，旧表 M6 退役 | Accepted |
| 007 | 身份表先就位，真实登录 M4 启用 | Accepted |
| 008 | 本地工作区桥以 Electron 为唯一特权层 | Proposed（M2） |
| 009 | AI = 上下文装配 + 工具调用 + provider 抽象 | Proposed（M1/M5） |
| 010 | 离线 outbox + 3-2-1 备份 + 恢复演练 | Accepted（协议 + 前端 outbox，M0-C 实跑）/ Proposed（备份执行 M5） |
| 011 | 模型基线与时间/patch/JSON 约定 | Accepted |
| 012 | 统一响应包裹 + 结构化错误码（`detail` 过渡兼容） | Accepted |
| 013 | M0 冻结新功能一周专打地基（拆 M0-A/B/C） | Accepted（执行顺序按用户拍板 2-B：A → C → B） |
| 014 | 冒烟脚本即回归基线；M1 起强制后端测试 | Accepted |
| 015 | 配置驱动 IA：导航/路由/命令面板同源于 `config/nav.ts`，未就绪页面走占位 | Accepted（M0-C 落地） |
| 016 | 视觉升级选型：GSAP + ECharts + three.js（三级降级） | Accepted（M1 视觉轮落地） |
| 017 | 总览布局语言：驾驶舱三层表面（自由设计轮） | Accepted（M1 视觉十三轮落地） |
| 018 | 模块化落地节奏：绞杀者模式（修订 ADR-002 执行边界） | Accepted（B7-α 落地） |

---

## ADR-001 前端保留 Vue 3

- **背景**：需求 17 要求重新决策 Vue3 vs React。现有 5 视图、设计系统（tokens/glass/effects）、桌面精灵、Capacitor 工程全部基于 Vue 3.5 + Vite。
- **决策**：继续 Vue 3，不重写为 React；把工程能力（模块化、类型化 API 层、测试）补上而不是换框架。
- **代价**：团队若未来引入 React 生态组件需要包装层。
- **复评条件**：出现必须依赖 React 独有能力（如某编辑器内核）的板块时。

## ADR-002 内部模块化，顶层不动

- **决策**：`backend/app/modules/<上下文>` + `shared/`；`frontend/src/modules/<上下文>` + `shared/`。顶层 `backend/ frontend/ desktop/ docs/` 目录名保持不变。
- **理由**：Docker/CI/部署脚本与已有文档都引用顶层路径；重构风险要可控（需求 1、15）。
- **执行边界**：路由文件数 >8 时才把 `api/v1/*.py` 迁入 `api/v1/routers/`；M1 只做 work/sync 两个模块的迁移作为样板。
- **节奏修订（ADR-018，2026-12-05）**：路由 >8 的条件已由 B7-α 兑现（12 个业务路由迁入 `api/v1/routers/`）；「M1 做 work/sync 样板」修订为「M2 首个新模块即样板、存量按需迁入（绞杀者）」，详见 ADR-018。

## ADR-003 数据层：SQLite(WAL) 为主，PG 可切换

- **决策**：`DATABASE_URL` 为空时用 `sqlite:///backend/data/worklog_data.db` 并强制 `journal_mode=WAL / synchronous=NORMAL / foreign_keys=ON / busy_timeout=5000`；上云直接切 PostgreSQL，模型不使用任何方言私有语法。
- **理由**：本地优先（需求 12）+ 零运维；同时满足需求 13 的崩溃安全（WAL 保证断电后库可打开）。
- **代价**：SQLite 单写者，高并发写需短事务与重试。
- **注意**：`alembic.ini` 必须纯 ASCII（中文 Windows 以 GBK 读 ini 会 `UnicodeDecodeError`）。

## ADR-004 同步协议 v2

- **决策**：
  1. `change_log` 是**唯一事实流**，自增 id 即游标，业务写与变更写同事务；
  2. 客户端 push 带 `Idempotency-Key`(=`client_op_id`，唯一约束) + `base_version`(乐观锁) + `client_uuid`(离线新建映射)；
  3. pull 用 `GET /sync/changes?since=<cursor>`；
  4. 版本不符 → 409 **且**在独立短事务落 `sync_conflicts`（回滚也不能丢），由用户在「数据管理」选择 保留本地/采用服务器/合并。
- **理由**：根治需求 13「断网不清数据」与旧实现的静默丢弃（D1/D2）。
- **代价**：每次写多一行变更，需定期压缩（保留删除标记 + 最新全量快照）。
- **落地现状（M0-C，2026-12-01）**：
  1. `POST /sync/push` 已接路由，**逐条独立事务**（坏数据不连累整批，避免客户端重放进死循环），整批永远返回 200，逐条给 `applied/duplicate/conflict/failed + details`；
  2. `GET /sync/state` 提供 `server_cursor / open_conflicts / server_time` 供游标对比；
  3. 前端 `IndexedDB` 升到 v2（`ops` + `meta`），**旧 `queue` 无损迁移**（升级不能清空用户手上未补传的写）；
  4. 前端旧语义「重放 HTTP + 4xx 丢弃」**已废除**，改为变更集状态机，`conflict/failed` 残留在面板等人处理；
  5. 已知边界：只有 `/tasks*` 完成协议化，其它实体走 legacy 原样重放（TD-12）。

## ADR-005 事务与连接

- **决策**：`get_uow()` 依赖提供请求级 `UnitOfWork`（tasks/projects/changes/conflicts 仓储共享同一 Session）；`session_scope()` 用于后台作业与独立写入；进程内单 Engine + 连接池。
- **理由**：修 D3（多步写半途失败）与 D4（每请求新建连接）。

## ADR-006 迁移与旧数据桥接

- **决策**：`0001_baseline` 用 `create_all` 建领域表；`0002_data_bridge` 把 `log_entries` → `projects/tasks/task_subtasks/time_entries` 并补写 change_log；**旧表一律保留不删**；`env.py` 的 `include_object` 屏蔽 legacy 表且禁止对「库里有、模型没有」的表生成 DROP。
- **理由**：迁移必须可回滚、可随时对照旧数据（需求 13）。
- **旧列映射**：`type→status`、`duration_min→spent_min`（明细进 `time_entries`）、`start/end_time→started_at/ended_at`、`project(串)→project_id`、`date→work_date`。
- **退役计划**：M6 确认无引用后，旧表转只读归档并移出主库。

## ADR-007 身份后置但不缺位

- **决策**：M0 建好 `users/groups/group_members/audit_logs` 与全部 `owner_id`；未开启鉴权前统一归属虚拟用户 `local`（`is_virtual=True`，角色 `super_admin`，由 `core/deps._local_user_id()` 惰性写入）。M4 引入 `AUTH_ENABLED` + JWT 换真实登录，`get_current_user_id()` 签名不变，路由零改动。
- **理由**：避免后期补 owner 造成历史数据无法归属；同时不阻塞本地阶段进度。
- **权限模型**：平台角色（member/leader/boss/admin/super_admin）× 数据范围（self/group/all）× 细粒度权限点；组长的「组内成员每日任务完成情况 / 工作记录分析 / 动态提示建议」= `data_scope=group` + 分析类权限点（需求 9）。

## ADR-008 本地工作区桥（需求 2 的核心）

- **状态**：Proposed，M2 实施。
- **决策**：只有 Electron 主进程持有文件系统特权（`shell.openPath` / `showItemInFolder` / 受控读取），Web 端通过 IPC 桥调用；根目录白名单由用户显式登记；`PathGuard` 拒绝 `..`、符号链接逃逸、UNC 路径；数据库只存**路径引用**（`projects.root_path`、`file_refs`），绝不复制文件内容；每次打开动作写 `audit_logs`（不记正文与完整路径）。
- **理由**：把「集中电脑操作」做在工作台内，同时守住需求 14 的安全边界。

## ADR-009 AI 架构 v2

- **状态**：Proposed，M1 起步（上下文装配）、M5 完整（工具调用）。
- **决策**：`assistant` 上下文负责把「今日任务 + 项目 + 复盘 + 资料摘要」装配成受控上下文；provider 层保持 mock/真实透明切换；长任务走 SSE 流式；工具调用只能调用已注册的只读/低风险用例；AI 产出的建议落 `notifications` 或草稿，不直接改用户数据（除非用户确认）。
- **理由**：避免"AI 只是聊天框"，且不引入不可控写操作。

## ADR-010 离线与备份

- **决策**：前端 outbox（IndexedDB）承载断网写操作，恢复后按序重放并携带 `Idempotency-Key`；后端每日快照 + `sha256` 清单 + 异地/云副本（3-2-1）；每季度做一次**恢复演练**并记录到 `docs/iterations/`。
- **禁止**：任何「清空本地数据重新同步」的逻辑；冲突时以合并为主、覆盖为辅且需用户确认。
- **落地现状（M0-C）**：outbox 侧已实现并实跑证明（断网 50 条 → reload 不丢 → 恢复后自动补传 → 服务端 50 条无重复）；备份与恢复演练仍属 M5。

## ADR-011 模型与数据约定

- **基线 Mixin**：`TimestampMixin`（created/updated）+ `OwnerMixin` + `SoftDeleteMixin` + `VersionMixin` + `ExtMixin` = `Baseline`，业务表一律继承。
- **时间**：时间戳存 **UTC naive**（SQLite 不支持 tz-aware）；业务日历日存 `Date` 不做时区换算。
- **patch 语义**：字段出现即赋值，`null` = 显式清空；`NOT_NULLABLE` 集合内的字段禁止清空并报错（修 D8）。
- **NOT NULL 列必须同时有 `server_default`**：Python 端 `default` 只在走 ORM 时生效，迁移/导入/恢复走 raw SQL 必崩（M0 实跑踩坑，`tasks.plan_min`）。
- **JSON 列**：统一由 `create_engine(json_serializer=...)` 序列化，`ensure_ascii=False` 且 date/datetime/Decimal/UUID/set 全部兜底可落盘。
- **命名避让**：新表不得与 legacy 表同名 —— 子任务表因此命名为 `task_subtasks`（旧库已有 `subtasks`）。

## ADR-012 API 与错误规范

- **决策**：新接口统一 `ApiResponse[T]`（`data/meta/detail/error`）；错误走 `AppError` 家族 → 结构化 `{code:"{DOMAIN}_{REASON}", message, details}`，同时保留 `detail` 字段兼容旧 `api/client.ts`（M1 前端切完移除）。
- **理由**：改造期间新旧路由共存，不能让前端拦截器失明。

## ADR-013 M0 冻结新功能

- **决策**：M0 一周不新增业务功能，拆成 M0-A 后端地基（数据层/模型/仓储/服务/路由规范/迁移）、M0-B 质量与规范（lint/type/测试骨架/文档基线）、M0-C 前端地基（模块化骨架 + outbox 协议对齐）。
- **理由**：地基不稳时叠加六大板块会指数级放大返工（需求 12 的「先本地」阶段就是用来打地基的）。
- **执行顺序调整（2026-11-30 用户拍板 2-B）**：实际按 **M0-A → M0-C → M0-B** 推进。理由：M0-A 只堵住了服务端丢数据，前端 outbox 仍是旧语义（重放 HTTP + 4xx 丢弃），需求 13 的缺口只修了一半；先把不可逆的数据风险关掉，再补测试与 CI。本 ADR 的「冻结新功能」约束仍然成立。

## ADR-014 质量与可观测

- **决策**：`/health`（存活）与 `/health/ready`（真实 `SELECT 1` + journal_mode + `alembic_version` 与迁移 head 一致性核对：未纳管/落后/未知版本 → 503，实时判断免重启恢复；全新空库首启由 create_all 建成后自动 stamp head 纳管；启动自检不一致打 warning，见 `app/db/migration_status.py`）；结构化日志 `workai.<domain>`；`scripts/smoke_api.py` 作为**每次发布的回归基线**（覆盖幂等/冲突/软删/变更流/旧接口回归）；`scripts/check_db.py` 作为迁移后体检；M1 起新服务层必须带单测。
- **理由**：本地长期运行形态下，问题只能靠自检发现，没有人盯着控制台。

## ADR-015 配置驱动 IA（M0-C 落地）

- **背景**：需求 3 定了六大板块，但现有侧栏、路由表、命令面板是三份手写的列表。新 IA 一旦上纸，三处很容易失同步；而未实现的板块如果不出现在导航里，用户看不清产品方向。
- **决策**：
  1. `frontend/src/config/nav.ts` 是**唯一来源**：`NAV_SECTIONS` 同时生成侧栏、路由表与命令面板导航项；
  2. 每项声明 `ready / milestone / planned / action`：已就绪的挂真视图，未就绪的统一挂 `PlaceholderView`（写明所属板块、里程碑与 P0/P1 清单），操作类（命令面板、报告、同步面板）走 `action` 而不是路由；
  3. 旧路径（`/logs`、`/ai`）以 `LEGACY_REDIRECTS` 重定向，**不砍**；
  4. 新增/改导航只能改 `nav.ts`，不允许在组件里再写一份菜单（评审卡点）。
- **理由**：把「需求 3 的六大板块」从文档约定变成代码里可执行的单一事实源；占位页让方向可见，又不伪装成功能已完成。
- **代价**：菜单多一层间接；`planned` 文案需随矩阵刷（已与 [FEATURE-MATRIX.md](../20-PLANNING/FEATURE-MATRIX.md) 路径对齐）。
- **复评条件**：M1 目录重组到 `modules/` 时，`nav.ts` 应随上下文拆分（每模块导出自己的入口）。

## ADR-016 视觉升级选型：GSAP + ECharts + three.js（三级降级）

- **背景**：全站视觉原为纯 CSS 特效 + 手绘 SVG 图表，用户要求更科技化、层次分明的动效体系；候选库包括 GSAP、AntV G2Plot、L7Plot、ECharts、three.js。产品形态是本地优先离线 PWA + Android + Electron，所有依赖必须 npm 本地打包，体积直接影响 precache 与低端设备体验。
- **决策**：
  1. 选 **GSAP（含 ScrollTrigger）+ ECharts（按需注册）+ three.js** 三件套；**弃 G2Plot / L7Plot**——G2Plot 与 ECharts 功能重叠（统计图表只需一套），L7Plot 是地理可视化库而本产品无地图场景，白白 +1.5MB 体积。
  2. **三级特效策略**：`full`（three.js 粒子星云 + GSAP 全量）→ `lite`（GSAP + 现有 CSS Aurora）→ `off`（纯静态）。自动判级依据 `prefers-reduced-motion`（→ off）、`hardwareConcurrency ≤ 4` / `deviceMemory ≤ 4` / WebGL 不可用（→ lite）；SettingsView 提供 auto/full/lite/off 手动覆盖（localStorage `workai:fx-tier`，广播事件即时生效），`html[data-fx]` 属性供 CSS 兜底静止所有循环动画。
  3. **单一入口** `src/utils/motion.ts`（GSAP 注册、判级、缓动/时长常量、Transition JS 钩子）；特效颜色一律读 CSS 变量（`chartTheme.ts` 监听 `data-theme`），双主题自动适配。
  4. **性能分层**：three 与 echarts 均动态 import 懒加载（ECharts 经 `echartsSetup.ts` 静态具名注册保证 tree-shaking），vite `manualChunks` 拆 `vendor-three` / `vendor-echarts` / `vendor-gsap`；首屏关键路径只增加 GSAP（gzip ≈45KB）。粒子 DPR ≤1.5、`visibilitychange` 暂停 RAF、卸载完整 dispose；GSAP 一律 `gsap.context` / `revert` 清理。
  5. 旧手绘 SVG 图表冻结于 `src/components/legacy/`（TrendChartSvg / TypeDonutSvg），新 ECharts 组件对外 props 接口不变。
- **理由**：动效（GSAP）、图表（ECharts）、氛围背景（three.js）各取领域最成熟且可 tree-shake 的一套，职责不重叠；本地打包总体积可控（vendor-three gzip ≈193KB、vendor-echarts ≈178KB，均懒加载不进首屏），PWA precache 上限调至 4MB 覆盖。
- **代价**：新增三个运行时依赖与一层判级间接；WebGL 失败或降级态回落 CSS Aurora，视觉表现分层不一致（可接受，功能无损）。
- **复评条件**：若后续出现地理/地图需求再评 L7Plot；若 Electron/Android 实测掉帧，收紧 `full` 判级阈值或下调粒子数。

## ADR-017 总览布局语言：驾驶舱三层表面（自由设计轮）

- **背景**：视觉升级与 Bento 重排两轮后用户仍不满意——根因不是密度而是「所有区块都是同一种玻璃方卡」的仪表盘模板感：无视觉锚点、无层级、空态死板。用户授权自由设计。
- **决策**：
  1. **三层表面层级**取代均质卡片：甲板（无卡片，直接坐在背景上）> 馈流面板（glass-1 浅玻璃）> 功能面板（glass-2 重玻璃）；弹窗仍 glass-3。
  2. **视觉锚点 = 今日完成率大环**（148px SVG，渐变描边 + GSAP dashoffset + 中心百分比滚动）配五组遥测数据带（状态色圆点 + 大数字 + 占比微条），替代五张 StatCard；StatCard 组件保留供其他视图。
  3. **任务区 = 时间线馈流**：左侧渐变轨道线 + 按状态着色节点，行内复用 LogCard 不重写；空态用雷达脉冲扫描（CSS 同心圆 ping）替代静态大图标。
  4. **分析区合并**：趋势 + 状态分布同卡内分栏（竖分隔线），一屏一块「本周脉搏」而非两张独立卡；分区头统一 `.zone-head`（渐变刻度条 + 标题 + 元信息）。
  5. **外壳**：侧栏贴左全高（仅右侧圆角），从「浮动组件」变「应用壳」；主区 padding 收紧。
- **理由**：层级与锚点是「越用越喜欢」的关键——首屏有焦点（环）、有叙事（问候→遥测→任务→脉搏），表面深浅表达信息主次；全部新装饰走 CSS 变量与 motion.ts 判级，双主题与三级降级自动适配。
- **代价**：总览模板与样式块（index.css 驾驶舱段 ≈340 行）为专用实现，其他视图未同步重塑（继承外壳与 tokens）；甲板在 <1200px 折为单列。
- **复评条件**：M1 工作中心卡片接入后若甲板信息过载，遥测带可收进可展开抽屉；若用户反馈馈流节点与 LogCard 图标语义重复，去掉节点只留轨道线。

## ADR-018 模块化落地节奏：绞杀者模式

- **背景**：ADR-002 定「内部模块化 `modules/` + `shared/`，顶层不动」，执行边界写「M1 只做 work/sync 两个模块迁移作为样板」。B7 取证（[B7-STRUCTURE.md](../20-PLANNING/B7-STRUCTURE.md)）实测：全量收敛 500+ 文件、500+ 处 import，M1 末做大搬迁红灯难归因、收益到 M2 才显现；2026-12-05 用户拍板方案 α+β。
- **决策**：
  1. **不改 ADR-002 的方向**（`modules/` + `shared/`，顶层目录不动），只修订落地节奏：**绞杀者模式**——新域一律直接按 modules 结构落位（M2 首个新模块即样板），存量域不主动搬迁，仅因功能改动必须触碰时顺带迁入，一次一个域、独立 commit。
  2. **执行边界收窄**：B7 只做已触发的硬条件——`api/v1/*.py` → `api/v1/routers/`（12 个业务路由，>8 已满足）+ 两端 `modules/README.md` 约定；`work`/`sync` 样板不在 M1 补搬（β 保留为可选项，见 B7-STRUCTURE §3.3）。
  3. **models 永不迁入 modules**：业务表模型均在 `app/db/models/`——`Base.metadata`、Alembic 迁移链、`init_models`、admin 接管按 metadata 枚举全表，models 是数据层公共资产。
  4. 落位约定以两端 `modules/README.md` 为准（backend：service/repositories/schemas 域内聚，跨域只调 service 或只读投影；frontend：views/components/stores/api 按域，`shared/` 承载 ui/utils/types/composables）。
- **落地现状（2026-12-05，B7-β）**：`modules/work/`（task_service→service.py、task_repo、task→schemas.py）与 `shared/sync/`（sync_service→service.py、changelog/conflict_repo、sync→schemas.py）两个样板域已迁移成型；models 全部原地未动（边界兑现）；`app/repositories/__init__` 仅剩未迁域（project）。样板可选项悬念关闭——已执行。
- **理由**：让目录演进跟着真实改动走（绞杀者），而不是为「补搬老代码」单开批次；M1 收尾风险最小化，M2 以真实新模块验证同一套约定。
- **代价**：过渡期目录形态混合（旧平铺 + 新 modules），评审需按 README 约定判断新代码落位。
- **复评条件**：M2 首个 modules 域落地后回看约定是否够用；若旧域触碰频率高（每迭代 ≥3 域），可在 M3 评估一次集中搬迁。
