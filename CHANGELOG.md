# Changelog · WorkAi 版本迭代史

版本流程规范见 [docs/RELEASE.md](docs/RELEASE.md)，周路线图见 [docs/ROADMAP.md](docs/ROADMAP.md)。

## Unreleased（M1 工作中心 · 进行中）

> 开工文档：[docs/30-PRODUCT/工作中心.md](docs/30-PRODUCT/工作中心.md)（2026-12-02 建立：需求 10 的 P0 卡片数据契约、`/overview` 聚合口径、D-1～D-4 已定案）。

- **修 TD-25（M1 首项）**：`TaskRepository.list_page()` 的 `total` 原只带 `owner_id + deleted_at`，**任何过滤下的「共 N 条」其实都在数全库**——首屏卡片与明细页必然对不上（[工作中心.md §八.2](docs/30-PRODUCT/工作中心.md) 一致性验收的阻塞项）。现把谓词收成一个 `where` 列表供列表与 `total` 共用，游标只翻页、不进 `total`；同时补上契约要的 `open` / `work_date_from` / `work_date_to` / `exclude_status`（`/api/v1/tasks` 同步透出，日期声明为 `date` 由 FastAPI 挡 422，非法值在仓储层抛 `ValueError` 而不是打折成「不过滤」）；`OPEN` 集合落为常量 `app.db.models.OPEN_STATUSES`。新增 `backend/tests/test_task_repo.py` **23 例**（18 个参数化过滤用例逐条与一条手写 SQL 的 count 对账 + 分页稳定性 + 端到端 `meta.total` 锚点），用例 **61 → 84**；把 `total` 退回旧写法能精确复现 **18 例红**。真实库实测 `?status=done` 由 `total=3` 变 `total=1`
- **修 TD-27**：`ProjectRepository.stats()` 的 `total` 原用 `func.count()` 数全部可见行，把 `note`（随笔）与 `archived`（归档）算进进度分母 → 项目进度环**系统性虚低**（1 条 done + 1 条随笔会得到 50% 而不是 100%）。现分母改为条件求和排除这两态（落常量 `app.db.models.PROGRESS_EXCLUDED_STATUSES`），并补上契约要的 `progress`（零分母 → `null`，前端显示「—」而不是 0%）与 `overdue_count`（`OPEN` 且 `COALESCE(due_date, work_date) < today`；`today` 由调用方注入，仓储不自己取当前日——SQLite 的 `CURRENT_DATE` 是 UTC、PG 是服务器本地）。`spent_min` 刻意**继续**统计全部可见行：随笔上花的时间是真发生过的，跟着收窄会让「这个项目花了多久」也虚低。`test_project_repo.py` 7 → **19 例**（进度口径 / 墓碑恢复后必须回分母 / 跨 owner 不漏数 / 零分母为 null / 逾期三档边界 / 坏日期抛错），用例 **84 → 96**；把 `total` 退回 `func.count()` 可复现 **4 例红**（报 `6 == 4`）。真实库只读实测：3 条可见任务中 `note`/`archived` = **0**，且 `stats()` 至今无调用方（projects 路由未建）——所以这是一次**预防性修复**，必须在卡片接上数据前修完
- **修 TD-28**：`GET /stats/today` 在**只读接口里写库**——它先调 `ensure_template_instances()`（→ `add_log()` → 双写桥产出 `tasks` + `change_log`）再读。取证时发现了比旧描述更硬的两条：① 桌面精灵每 **60 秒**轮询一次该接口（`frontend/src/pet/PetApp.vue` L116），旧写法的量级是**一天最多 1440 次写尝试**，不是「偶尔刷首屏」；② 异常是从 GET 里冒出来的，模板物化一报错**首屏直接 500**。现新建 `backend/app/services/template_runner.py`，把物化收敛到三个允许写的时机：启动钩子（`lifespan`）、跨日兜底协程 `keeper()`（默认 600s；本地服务常几天不重启，只靠启动钩子会停在「开机那天」）、以及已存在的显式入口 `POST /templates/run`（前端「立即生成」按钮，改 `force=True` 作为换库/还原备份后的逃生口）。当日桩只在跑**成功后**才写（失败不留假桩），底层仍按 `(source_template_id, date)` 幂等所以重启不会生双份；`conftest` 的进程态重置清单从三处变四处（新增日期桩）。新增 `backend/tests/test_template_runner.py` **10 例**（GET 只读指纹不变 / 启动钩子会物化且过桥 / 同日不重建 / `force` 不造重复 / 失败不挂启动 / 兜底协程不因一次异常退出），用例 **96 → 106**；把写挂回 GET 可复现 **3 例红**（含那条 500）。前端与 `smoke_api.py` 无需改（后者只断 `/stats/today` 返回 200）
- **修 TD-26（M1 时间基准）**：两个独立错误源——① `completed_at` 存 UTC naive 而「今日」按本地日历日算，UTC+8 下本地 00:00–08:00 的完成会归到前一天；② 桥接行 `status='done'` 却 `completed_at IS NULL`（0002 只在旧记录有 `end_time` 时才写，实测本机 `tasks.id=2`）。现新增 `backend/app/core/clock.py` 作**时间基准唯一入口**（`local_today` / `to_local_date` / `day_bounds_utc` / `week_start`）：`Settings.local_timezone`（默认 `Asia/Shanghai`，进 `.env.example`，Windows 依赖 `tzdata>=2024.1` 已进 requirements）；日界末端 = **次日本地零点**而非「+24h」（DST 日 23/25 小时，用 America/New_York 春拨/秋拨用例锁死）；时区解析失败炸可行动报错，**绝不静默回退 UTC**。新增 `0004_backfill_completed_at` 迁移：纯 SQL 回填 `completed_at=updated_at` + **`change_log` 补记账**（device=`migration-0004`，守住「写 tasks 必进变更流」不变式）+ 审计表 `_migration_0004_backfill` 精确回滚（只回退回填后未被再动的行，downgrade 不留残表）。升级前按 DEPLOYMENT §2 备份 WAL 三件套并验证、`--sql` 离线预览核对（影响面仅 1 行）；经用户确认后生产库 `upgrade head`，实测与预览一致（id=2 回填、version 1→2、change_log 7→8），漂移 0 / quick_check ok；后端重启后连刷两次 `GET /stats/today` change_log 不增长（TD-28 联动验证）。新增 `test_clock.py` **11 例** + `test_migrations.py` **4 例** + 配置对账 1 例，用例 **106 → 122**，闸门四项全绿。另登记 **TD-29**：旧计时器 `start_time/end_time` 写本地时间字符串被桥接当 naive UTC 搬运 → 完成时间系统性快 8 小时，修需洗历史数据、待单独授权
- **修 TD-29（计时器 UTC，方案 A 经用户确认）**：`repository.py` `_now_str()` 原写**本地时间字符串**（start_timer / stop_timer / touch_rule_run 三消费者），被 0002 与运行期桥接当 naive UTC 搬运 → 完成时间系统性快 8 小时（UTC+8）。现 `_now_str()` 改写 UTC，`stop_timer` 时长减法两端同步 UTC（只改一头会错 480 分钟；历史本地串算出负值由 `max(1,…)` 兜底）。排查中另挖出两处真缺陷一并修：① `task_repo` CREATABLE/PATCHABLE 白名单缺 `started_at/ended_at` → 桥接**静默丢弃计时字段**且 `_diff` 每次判「幻影漂移」（已补白名单；测试逼出 `log_bridge` **sticky 语义**：stop 清旧表 `start_time` 是 legacy 语义，`tasks.started_at` 作为历史时间戳省略键保留）；② 前端 `prettyTime` 把 naive UTC 串当浏览器本地解析 → 显示**慢 8 小时**的存量 bug（`date.ts` 新增 `asUtcDate` + `prettyDateTime`，AutomationView 三处改用）。新增 `0005_timer_utc_cleansing` **防御性清洗迁移**：只读检查确认当前生产库 **0 污染行**（计时器从未用过），但旧备份还原重跑迁移链时 0005 兜底——偏移经 `clock.local_tz()` 计算不硬编码（DST 时区按当前偏移有 ±1h 残差已登记取舍），三张审计表 + `change_log` 补记账（device=`migration-0005`，只含实际被转字段）+ **自熄灭幂等**（UPDATE 只选「当前值 IS 审计旧值」的行）+ 精确 downgrade；只动 legacy 行，0004 回填的带微秒 UTC 行天然不匹配。**运维约束：0005 与代码修复同进同退**（只回退迁移而新代码继续跑，重升会误转新 UTC 行）。新增 `test_timer_utc.py` **5 例** + `test_migrations.py` **4 例**（转换/幂等重升/精确回滚/空库 noop），用例 **122 → 131**，闸门 **7/7 全绿**（含前端 type-check/lint/build）。生产库按 DEPLOYMENT §2 备份三件套（`pre-0005-20261202`）+ `--sql` 预览后 `upgrade head`（0 行 no-op 与预览完全一致），漂移 0 / quick_check ok；后端重启后临时记录实测：start/end 落 UTC 窗口、`tasks.started_at/ended_at` 桥接非空、自清理留墓碑无残留
- **闸门口径修正**：`--release` 实际是 **10 项**（不是旧文案的 9 项）——旧数字来自 M0-B 那轮**不含 `--smoke`** 的运行；2026-12-02 重启后端后补跑 `--release`，**10/10 全 PASS，exit 0**
- **全站科技化视觉升级（ADR-016，GSAP + ECharts + three.js）**：新增依赖 `gsap` / `echarts` / `three`（均 npm 本地打包，弃 G2Plot/L7Plot：功能重叠 / 无地理场景）。① **three.js 粒子星云背景** `ParticleNebula.vue`：双层 1200 粒子漂移 + 鼠标视差，颜色读 CSS 变量随主题切换，DPR ≤1.5、页面隐藏暂停 RAF、卸载完整 dispose，WebGL 失败回落 CSS Aurora；② **GSAP 全站编排**：新增 `utils/motion.ts`（判级/缓动/Transition 钩子单一入口）+ `useReveal`（fade+rise+blur 入场 stagger，图表区 ScrollTrigger）+ `useTilt`（指针 3D 倾斜 + 聚光灯高光），覆盖路由过渡、总览/今日任务/占位页入场、弹窗（ReportModal/CommandPalette/SyncPanel/编辑弹窗）scale+blur 入退场、侧栏导航 glider 滑动跟随、StatCard 图标弹跳+边缘流光、FocusTimer 计时环 GSAP 驱动+脉冲辉光、`useCountUp` 改 GSAP snap（对外接口不变）；③ **ECharts 重做两张图表**：TrendChart（平滑曲线+品牌渐变描边/面积+发光 symbol+玻璃拟态 tooltip）与 TypeDonut（分段展开+hover 外扩+中心总数），按需注册 LineChart/PieChart 等控制体积，props 接口不变；旧手绘 SVG 版冻结于 `src/components/legacy/`（TrendChartSvg / TypeDonutSvg）；④ **三级特效策略** full/lite/off：依据 `prefers-reduced-motion`、CPU 核数/内存、WebGL 可用性自动判级，SettingsView 新增手动覆盖卡（localStorage 持久化，背景即时生效），`html[data-fx='off']` + 媒体查询兜底静止全部 CSS 循环动画；⑤ **分包与性能**：vite `manualChunks` 拆 vendor-three / vendor-echarts / vendor-gsap，three（gzip ≈193KB）与 echarts（≈178KB）均懒加载，首屏只增 GSAP（≈45KB）；PWA precache 上限调至 4MB（31 entries ≈2.2MB）。前端 type-check / lint / build 全绿；纯前端视觉层改造，后端接口与数据结构未动
- **页面布局重设计（Bento 工作台 + 侧栏折叠）**：针对「卡片大而空、信息密度低」的重排。① 总览改 12 列 Bento 网格：统计带（StatCard 紧凑化 p-4/24px）→ AI 简报(8列)+番茄钟(4列) → 今日概览(8列跨两行主体)+快速记录(4列)+状态分布(4列) → 全宽趋势收尾；空态紧凑化（padding 48→28）并加「记下第一条」CTA（展开快速记录并聚焦标题，LogForm 暴露 focusTitle）。② 快速记录默认收起：LogForm 新增 `minimal` prop，扩展字段包进 `.form-more` 折叠容器（纯 CSS grid-rows 0fr/1fr 过渡，无需 JS 测高），卡头「更多选项/收起」chevron 切换；编辑弹窗不受影响。③ 侧栏分组可折叠：占位集中的 info/review/me/logout 四组默认收起（折叠态显示项数徽标），状态存 localStorage `workai:nav-collapsed`；路由跳进折叠组自动展开，glider 在折叠组内隐藏；窄屏横条模式忽略折叠；nav.ts 单一事实源不动（ADR-015）。④ 修占位页按钮溢出卡片：data-reveal 从卡内 4 个子元素上移到 GlassCard 整体（子元素 y 偏移不再绘制出卡），卡内改 p-6 统一内边距消除 margin 折叠，限宽 640px 居中紧凑化。⑤ 亮色粒子收敛：opacity 0.45→0.16、尺寸 ×0.65（暗色不变），不再满屏彩点像噪点。⑥ 密度节奏：总览区块 gap-6→gap-4、卡片 p-6→p-5（弹窗不变）、topbar 下距 24→16、新增 `.card-title`（15px）统一卡题；折叠容器与 chevron 在 reduced-motion / data-fx=off 下瞬时切换
- **总览驾驶舱重构（ADR-017，自由设计轮）**：推翻「千篇一律方格卡片」的仪表盘模板感，建立三层表面层级。① **开放式甲板**（无卡片，直接坐在背景上）：148px 今日完成率大环（SVG 渐变描边 + GSAP 驱动 dashoffset + 中心百分比滚动）+ 时段问候/日期 + 动态标语 + 五组遥测数据带（状态色圆点 + 26px 大数字 + 占比微进度条），右侧 AI 简报玻璃卡；② **工作区**：今日任务改时间线馈流（浅玻璃 glass-1 + 左侧渐变轨道线 + 按状态着色的节点圆点），空态换雷达脉冲扫描动画（CSS 同心圆 ping，off/reduced-motion 静止为淡环）；右窄栏快速记录（glass-2 + 顶部渐变发丝线）+ 番茄钟；③ **本周脉搏**：趋势与状态分布合并进同一宽幅面板（内部分栏 + 竖分隔线），不再两张独立卡；④ 分区头统一 `.zone-head`（渐变刻度条 + 标题 + 右侧元信息/链接）；⑤ 外壳重塑：侧栏贴左全高（去浮动边距，仅右侧圆角）、主区 padding 收紧、页题 26→24px。StatCard 退出总览（组件保留供其他视图）；纯前端视觉层，接口与数据未动

## v0.6.0（M0 地基 · ✅ 2026-12-01 收工 · 2026-12-02 打 tag `v0.6.0`，同日挪至 M0 收工点 `ceec159`，未 push）

> M0 拆为 M0-A（后端）/ M0-B（质量与闸门）/ M0-C（前端），执行顺序按用户拍板为 A → C → B。
> 详录：[docs/iterations/M0.md](docs/iterations/M0.md)（M0-A）、[docs/iterations/M0-C.md](docs/iterations/M0-C.md)（M0-C）、[docs/iterations/M0-B.md](docs/iterations/M0-B.md)（M0-B，**两批均已收工**，含 §十一 事故实录）。

- **后端地基（M0-A）**：SQLAlchemy 2 + Alembic 基线（`0001_baseline` / `0002_data_bridge` 旧数据桥接，旧表不删）、单 Engine + WAL + `session_scope` / `UnitOfWork`、统一 `ApiResponse[T]` 包裹与 `{DOMAIN}_{REASON}` 错误码、`/tasks` 新规范路由（游标分页 / 幂等 / 乐观锁 / 软删与恢复 / focus 工时）
- **同步协议 v2**：`change_log` 作为唯一事实流（自增 id 即游标）、`client_op_id` 幂等、`client_uuid` 离线映射、`base_version` 乐观锁、409 冲突在**独立短事务**落 `sync_conflicts`（外层回滚也不丢）
- **批量补传接口（M0-C）**：`POST /sync/push`（变更集批量，**逐条独立事务**，坏数据不连累整批，整批永远 200 并逐条给 `applied/duplicate/conflict/failed + details`）、`GET /sync/state`（`server_cursor / open_conflicts / server_time`）
- **离线队列重写（M0-C，需求 13 的关键闭环）**：IndexedDB 升级到 v2（`ops` 变更集 + `meta` 游标，**旧队列无损迁移**）；前端不再「重放 HTTP + 4xx 丢弃」，改为状态机批量补传，失败与冲突**留在队列等人处理**；同步自身请求标 `__noQueue` 避免自指排队；退避不拦手动“立即同步”
- **六板块 IA（M0-C，ADR-015）**：`src/config/nav.ts` 作为导航单一来源，同时驱动侧栏分组、路由生成与命令面板；未就绪页统一挂占位页并标里程碑；`/` → `/overview`，旧路径 `/logs` → `/tasks/today`、`/ai` → `/assistant` 重定向不砍
- **同步状态面板**：`SyncPanel.vue` + 侧栏/顶栏入口（带待处理角标），展示连接态、本机/服务端游标、待同步 / 失败 / 冲突，逐条可重试 / 丢弃 / 以本地为准 / 用服务端
- **旧写路径双写桥（2026-12-01 收口，需求 13）**：`services/log_bridge.py` 把 `/logs` 及其计时 / 专注 / 子任务写入同步产出 `tasks` + `change_log`，映射键与 0002 迁移同口径（`tasks.client_uuid = "legacy:<log_id>"`）；`repository.py` 9 个写函数在 `commit()` 后挂钩，桥接失败只记日志不影响用户操作；启动时 `resync_links()` 自愈结构性漂移；新增 `scripts/bridge_logs.py`（报漂移 / `--one` / `--all` / `--reconcile`）。修前状态：0002 之后 `tasks`/`change_log` 不再增长，同步世界与真实使用分叉
- **游标不再空推进（TD-14）**：`refreshState()` 拉到远端变更但未落地内容时只报差距、不推进本地游标（原实现会把这批变更对本设备永久划掉）；SyncPanel 补对应说明
- **命令面板导航单源化**：`CommandPalette.vue` 的导航项改为由 `config/nav.ts` 的 `NAV_SECTIONS` 派生，不再硬编码（ADR-015 真正落地）
- **回归与验证**：`scripts/smoke_api.py` 29 → 41 → **51 项断言**（新增批量 push 分桶、部分失败不回滚整批、整批重发幂等、`/sync/state`，以及双写桥 10 项：产出 task / 进 change_log / 重跑幂等不涨版本 / 子任务同步 / 删除墓碑 / 清理无残留）；前端 type-check / lint / build 全绿；浏览器实跑断网 50 条 → 刷新不丢 → 恢复后自动补传 → 服务端 50 条无重复
- **仓库卫生（TD-09，用户拍板 1-A）**：`backend/data/*.db` 移出 Git 跟踪（`.gitignore` 取消注释 + `git rm --cached`，仅留 `.gitkeep`）；**不清 Git 历史**，历史提交与远端仍含旧库文件，彻底清洗需单独授权
- **质量体系（M0-B 首批 · 2026-12-01 从零建起）**：动手前实测**全仓 0 个测试文件、Git 历史从未有过**，唯一回归网是冒烟脚本。新建 `requirements-dev.txt` + `ruff.toml`（只钉 `E9/F/B006`，一次开全量会把真缺陷埋进噪音）+ `pytest.ini` + `tests/conftest.py`（**三道闸隔离临时库**：导入即劫持 `DATABASE_PATH`、写前断言非生产库、每用例重置 engine 单例与 `get_settings`/`_local_user_id` 两处 `lru_cache`）；首批 **28 例** = 双写桥 16（幂等重跑不涨版本 / 原地保存不留变更 / 墓碑不被复活 / 桥接抛错不影响主写且可自愈 / 漂移与 reconcile / 5 组状态映射对齐迁移）+ 同步协议 12（跨批与同批幂等 / 非法 payload 只 fail 自己 / 陈旧 `base_version` 落冲突且外层回滚不丢 / 游标单调不空推进 / 批量上限不丢数据 / 50 条批量重放全 `duplicate`）；实测生产库零污染
- **修协议级缺陷（M0-B 建测时逼出）**：`schemas/sync.py` 的 `entity`/`op` 原用 `Literal` 收窄 → 传一个未接入值即**整批 422**，客户端不敢丢（丢即丢数据）、重发又永远 422，等于在协议入口处重新破坏 DOMAIN-MODEL 不变式 6。改为 `str` + 服务端逐条判 `failed`；批量上限 >200 的 422 保留（那是可拆批重试的显式错误）。已固化为回归用例并写进 [DOMAIN-MODEL §五](docs/10-ARCHITECTURE/DOMAIN-MODEL.md)
- **本地质量闸门（M0-B）**：新增 `backend/scripts/quality_gate.py`（ruff → pytest → 漂移对账 → 库体检 →〔可选冒烟〕→ 前端三项），**刻意不遇错即停**、结尾给 PASS/FAIL 表并以退出码表态；`--quick` 供提交前自查，`--smoke` 需显式点上（会写真实库并自清理）。已替代 [docs/RELEASE.md](docs/RELEASE.md) 步骤 5 原先手抄四条命令的写法。附带修两个 Windows 坑：`subprocess` 传裸名 `npm` 必 `FileNotFoundError`（实为 `npm.CMD`）、无 BOM 的 `.ps1` 被 PowerShell 5.1 按 GBK 解码打断解析 → 改用 Python 重写，并把 `[*.ps1] charset = utf-8-bom` 固化进新增的 `.editorconfig`
- **手册与代码对齐（收口核对）**：移除 README 幻影接口 `/sync/devices`；修正 0002 迁移对 `subtasks` 的错误描述（实际会迁移，`sort_order` 存旧 id）；RELEASE 版本号清单改为 **config.py 单源 + 7 处落点**（旧文案指向 `main.py` 是错的）；M0-B 的 CI 口径改为「本地脚本 + 发布检查单」（仓库无 `.github/`）；修 2 条悬空链接；技术债台账新增 TD-18~21

### M0-B 第二批（2026-12-01 收工）

- **质量工具补齐四项**：`scripts/seed_demo.py`（默认干跑，`--apply` 才写库；`demo:*` / 【示例】前缀 / `demo-seed` 三个标记任选一即可整体清理，`--purge` 走协议留墓碑）；`scripts/load_replay.py`（**1000 条重放压测**，TD-16 销：首轮 5.19s / 193 ops/s，`applied=1000 duplicates=0 failures=0`，整批重放全 `duplicate` 且游标不推进）；`scripts/crash_drill.py`（**M0 红线 4**：写到 124 条时 `TerminateProcess`，`-wal` 残留 4.1 MB 当场被杀 → `quick_check` / `integrity_check` 均 ok，变更流无空洞、幽灵 0、版本错位 0，新进程从 0 拉干 127/127）；`tests/test_config_parity.py`（TD-20，23 例：模板与 `Settings` 双向对账 + 模板值必等于代码默认）
- **版本号 bump 0.6.0**（TD-10 销）：真源 `backend/app/core/config.py:app_version`，7 处落点逐个核过（前后端 `package.json` / compose 两个 image tag / `DefaultLayout.vue` / `SettingsView.vue`）；`APP_VERSION` 刻意不进 `.env`（否则多出隐形落点，TD-10 重演）
- **修五个真缺陷**：① `project_repo.get_or_create_by_name` 在 `projects` 有同名重复行时抛 `MultipleResultsFound` → **该项目每次建单永久 500** 且不自愈（生产库实测；三层修复：`order_by(id).limit(1)` + savepoint、`Project` 补**部分**唯一索引 `uq_project_owner_name_active`、`0003_project_name_unique` 先去重再建索引）；② `smoke_api.py` 清理不在异常路径上，失败一次就把造的数据永久留在**用户真实库**（改 `atexit` + 时间下界）；③ `0002_data_bridge.downgrade()` 在空库上 `no such table: log_entries`，导致标着 ✅ 的 M0 红线 5 其实跑不通（加 `has_table` 护栏 + `tests/test_migrations.py` 自动化）；④ 闸门红灯时子进程输出不进管道、日志里只剩 `exit=1`（`capture_output` + 倒尾部 25 行）；⑤ `scripts/sqlq.py` 的写操作黑名单拿**子串包含**判，`created_at`/`updated_at`/`deleted_at` 全部误判，导致这个只读速查工具几乎从没能查过带时间戳的行（改词边界正则；真正防线本就是 `?mode=ro` 只读连接）
- **数据库迁移**：新增 `0003_project_name_unique`（同名项目去重 + 部分唯一索引）。**只加索引不改列**，可 `downgrade`（已合并的重复行不回退，无回退依据）
- **生产库误删事故（已恢复，用户数据无损）**：排错时误跑 `alembic downgrade base` 打在生产库上，`drop_all` 删光 14 张**派生表**；旧表不在 `Base.metadata` 里所以用户记录未受损，已由 `0002` 全量重建并清理冒烟残留。防线：`0001_baseline.downgrade()` 默认拒绝，需 `ALLOW_DROP_ALL=1`；[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) 新增「备份与库重建」（WAL 三件套 + 同行钉死 `DATABASE_PATH`）；新增 TD-22（`users`↔`groups` FK 环）/ TD-24（无一键备份）。详录 [M0-B.md §十一](docs/iterations/M0-B.md)
- **闸门现状（当时的口径）**：`quality_gate.py` 默认 4 项，加上重放压测 / 崩溃演练 / 前端三项后为 9 项全 PASS（pytest **61 例**）；会写库的 `--smoke` 按用户拍板未在该轮跑，**2026-12-02 重启后端后补跑 `--release` = 10/10 全 PASS**（见上节）
- **M0 收工口径修正（2026-12-01 拍板）**：红线列表原写「全部通过才算 M0 收工」却又把第 7 条（退出登录不清本地库）推到 M4 自动化——**M0 没有登录，该行为根本没有发生入口**，属自相矛盾。现改为「**六条全绿即算收工**」，第 7 条下移为 M4 红线；M0-C 交付的是「约束已写进契约」（`nav.ts` 的 `LOGOUT_HINT` + `/logout` 占位页），不是用例通过。同时修正 `MILESTONES.md` 三处开工文档路径漂移（`20-PRODUCT` → `30-PRODUCT`，以 `docs/README.md` 的 00/10/20/30 分层为准）

## v0.5.0（W4 工作流引擎 + Docker 一键部署）

> 注：截至 2026-12-01 本仓库 **一个 tag 都没打过**（`git tag -l` 为空），v0.1.0~v0.5.0 仅靠本文件的段落标题定年，
> 0.6.0 已在代码里（`core/config.py`）但未发布。**2026-12-02 已补打第一个 tag `v0.6.0`**（原指向 `c53d176`，同日挪至 M0 收工点 `ceec159`，未 push），
> v0.1.0~v0.5.0 仍无 tag（历史清洗按拍板 1-A 不做，需单独授权）。

- **工作流规则引擎（自动化）**：触发器（记录创建 / 记录更新 / 状态流转 / 计时结束 / 专注写入）→ 条件（状态、优先级、标题包含、项目包含、标签、最小专注时长，多条 AND）→ 动作（设置状态、设置优先级、添加标签、添加子任务、创建新记录、发送提醒）
- **接口与可观测性**：`/workflow/rules` 增删改查、`/workflow/dry-run` 用现有记录试运行（不落库）、`/workflow/events` 运行历史与清空；命中即时执行并累计 `run_count` / `last_run_at`，`create_log` 动作不再回灌引擎，天然避免递归
- **前端自动化页**：新增 `/automation` 路由 + 侧栏导航 + 命令面板入口；规则编辑器（条件与动作动态增删）、概览统计（规则数 / 启用中 / 累计触发 / 最近运行）、试运行结果卡片、运行历史时间线
- **Docker 一键部署**：`backend/Dockerfile`（python:3.12-slim）+ `frontend/Dockerfile`（node:20-alpine 构建 → nginx:1.27-alpine 托管）+ `frontend/nginx.conf`（SPA 回退、`/api` 反代、sw.js 与 manifest 禁缓存）+ `docker-compose.yml`（命名卷持久化、健康检查、端口默认只绑 `127.0.0.1`）+ 双 `.dockerignore`（`.env` 与构建产物不入镜像）
- **部署文档**：新增 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)——本地开发、Docker 部署与运维备份、安全与合规要点（回环绑定 / 零外网依赖 / 密钥注入 / 代理环境注意事项）、生产化加强、FAQ
- 数据库增量迁移：新增 `workflow_rules`、`workflow_events` 两张表，旧表结构未改动

## v0.4.0（W3 双端与离线 + 桌面精灵 + 旧代码清理）

- **PWA**：vite-plugin-pwa（manifest + Service Worker autoUpdate），应用可安装；静态壳离线缓存，GET 接口 NetworkFirst 兜底
- **离线同步队列**：写操作断网自动存入 IndexedDB，联网后按序重放（4xx 丢弃防死循环）；侧栏实时显示「离线模式 / N 条待同步」
- **Capacitor Android**：原生工程生成于 `frontend/android/`（appId `com.workai.app`），`cap:sync` / `cap:open` 出 APK；后端 CORS 放行 `capacitor://localhost` / `https://localhost` / `null`
- **桌面精灵（Electron）**：`desktop/` 壳——透明置顶可拖拽特效光球（类 QQ 宠物），单击弹菜单（打开主界面 / 刷新今日进度 / 隐藏 / 退出），今日进度气泡播报，系统托盘，单实例锁
- **品牌图标**：零依赖 Node 脚本生成 192/512/1024 PNG + favicon.svg（`npm run icons`）
- **旧代码删除**：`legacy/` Streamlit 代码与根目录残留（空 package-lock.json、__pycache__）已移除；原 DB 备份迁至 `backend/data/worklog_data.db.bak`

## v0.3.0（记录维度与交互反馈增强）

- 记录维度：计时（start/end/duration_min）、番茄钟专注时长、优先级 + 截止日（逾期脉冲）、标签 + 关联链接、项目 + 子任务清单
- 流转与自动化：看板拖拽 / 列表 / 时间轴三视图；重复任务模板（每日 / 每周，幂等生成）
- AI 与特效：晨间简报（可朗读）、AI 智能填充、日报/周报弹窗、礼花、数字滚动、零依赖 SVG 渐变图表、命令面板（Ctrl+K）
- 后端增量迁移：log_entries 新字段 + subtasks / templates 表；timer / focus / subtasks / templates / stats(week) / ai(briefing·suggest·report) 接口

## v0.2.0（W1 工程化重构）

- 前后端分离：FastAPI + SQLite（repository 模式）/ Vue 3 + Vite + TypeScript strict + Tailwind CSS v4 + Pinia + Vue Router
- 设计系统 v1：双主题 tokens、三级玻璃拟态、Aurora 背景、流光 / 扫光 / stagger / 打字光标等 AI 特效
- 工作记录 CRUD（过滤 / 编辑 / 删除）、今日统计、AI 问答（mock / 真实模型透明切换）
- 旧 Streamlit 代码冻结于 `legacy/`，数据迁移至 `backend/data/worklog_data.db`

## v0.1.0（Streamlit 原型）

- 单文件 `app.py` + SQLite 的工作日志原型（AI 引擎 / 样式 / 数据库模块拆分）
- 已于 v0.4.0 删除源码；原始数据备份保留于 `backend/data/worklog_data.db.bak`

## 规划中

- W5：SSE 流式对话、聊天历史持久化、提醒中心（规则 `notify` 动作接入前端通知与每日推送）
- 每日本地通知（APP 插件）、iOS 打包（待证书）
- 规则引擎增强：OR / 分组条件、定时触发器、动作间条件分支、Webhook 出站动作
