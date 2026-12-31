# 里程碑计划（Planning · Milestones）

> 对应需求 12（顺序不可颠倒：**本地 → 线上 → APP/运维/桌面精灵/内网 VM**）与需求 16（不同时机产出不同文档）。
> 每个里程碑开工前写「设计文档」，收工时写 `docs/iterations/Mx.md` + 更新 CHANGELOG + 打 tag + **发布 GitHub Release**（按 [RELEASE.md](../RELEASE.md) 步骤 9）+ **刷新技术债台账**。
> 合计约 **12 周**；每个节点独立可交付可用，任一节点可暂停不产生半成品（这是排期的硬约束）。

## 一、总览

| M | 周期 | 主题 | 覆盖需求 | 状态 |
| --- | --- | --- | --- | --- |
| **M0** | 1 周 | 地基（冻结新功能） | 1、13、15、17 | ✅ **2026-12-01 收工**（M0-A / M0-B / M0-C 均已交付；六条红线全绿，见 §二） |
| **M1** | 1.5 周 | 工作中心闭环 + 总览 v2 | 3、4、10、11 | ✅ **2026-12-05 收工**（v0.7.0：`/overview` 九卡 + B1～B8 全部落地，`--release` 10/10 退出码 0，见 [iterations/M1.md](../iterations/M1.md)） |
| **M2** | 2 周 | 信息管理 + Local Bridge | 2、5 | ✅ **2026-12-07 收工**（v0.8.0：M2-A～D 四批全部落地——0007 五表 + 三真页 + 桌面桥 + FTS5 搜索 + 提醒中心；pytest 287/6、冒烟 134/134、`--release` 10/10，见 [iterations/M2.md](../iterations/M2.md)） |
| **M3** | 2 周 | 复盘成长 + 知识库 + 运营度量 | 6、10（经营数据） | ✅ **2026-12-08 收工**（v0.9.0：M3-A～F 六批全部落地——0008 七表 + 复盘/报告/知识库/素材库四真页 + 分享短链与计数 + 运营度量自看评分卡；pytest 318/5、冒烟 154/154、`--release` 10/10，见 [iterations/M3.md](../iterations/M3.md)） |
| **M4** | 2 周 | AI v2 + 多用户 RBAC（→ v1.0.0） | 7、9 | ✅ **2026-12-09 收工**（v1.0.0：M4a 认证与权限闭环 + M4b A～F 六批全部交付——AI v2 流式 + 工具两段式 + FTS5 RAG + 管理面/数据管理页 + 走查 76/76；`--release` 通过 + 版本 bump + tag `v1.0.0`。v1.0.0 / v1.0.1 两条 GitHub Release 已于 2026-12-10（UTC）发布并匿名复核，见 [iterations/M4.md](../iterations/M4.md) 与 [RELEASE.md](../RELEASE.md) 步骤 9） |
| **M5** | 1 周 | 线上环境 | 12、13 | 🟡 **进行中**：2026-12-15 开工文档已建（[PROD.md](PROD.md)：目标/范围/开放理由与防火墙清单/批次 M5-A～F/验收十项/待拍板 D1～D5）；2026-12-31 拍板 D2/D3/D4，**M5-A 部署基线与发布脚本 ✅**、**M5-B 反代与安全收敛 ✅**、**M5-E 可观测与容量 ✅**；D1（主机/域名）待给出——仅阻塞云端实机执行（各批交付记录见 [PROD.md §六](PROD.md) 表下引用块） |
| **M6** | 1.5 周 | APP + 桌面精灵 + 内网 VM | 12、14 | ⏳ |
| **M7** | 1 周 | 打磨与走查 | 11 | ⏳ |

## 二、M0 · 地基（✅ 2026-12-01 收工）

拆成三块并行度可控的子迭代（ADR-013）：

| 子项 | 内容 | 状态 |
| --- | --- | --- |
| **M0-A 后端地基** | SQLAlchemy 2 + Alembic 基线、WAL/索引/软删/owner/version、`session_scope` + `UnitOfWork`、同步协议 v2（change_log/幂等/乐观锁/冲突留存）、统一响应与错误码、依赖注入、`tasks`/`sync` 路由样板、旧数据桥接迁移（含 `local` 虚拟用户写入）、冒烟回归 | ✅ **2026-11-30 实跑通过（29/29）**，详见 [iterations/M0.md](../iterations/M0.md) |
| **M0-B 质量与规范** | 后端 pytest 骨架（service 层单测）、ruff/black 配置**进本地脚本与发布检查单**、`requirements` 锁版本复核、版本号统一 bump 0.6.0、`scripts/seed_demo.py`（M1 前端开发用示例数据）、文档基线（本轮 Charter/Architecture/Planning）、**1000 条重放压测（TD-16）**、kill -9 强杀演练 | ✅ **已收口（2026-12-12 回写；首批 2026-12-01 从零建起，详录 [iterations/M0-B.md](../iterations/M0-B.md)）**：`requirements-dev.txt` + `ruff.toml` + `pytest.ini` + `tests/conftest.py`（三道闸隔离临时库）已建，**28 例全绿** = 双写桥 16（含 5 组状态映射参数化）+ push 12；本地闸门 `scripts/quality_gate.py` 已交付并进 [RELEASE.md](../RELEASE.md) 步骤 5；建测过程中**发现并修复了一个真缺陷**（`schemas/sync.py` 用 `Literal` 卡住未接入值 → 整批 422 死循环，违反不变式 6）。**未做**：bump 0.6.0、`seed_demo.py`、1000 条重压测（TD-16）、kill -9 演练（红线 4）、配置项单源检查（TD-20）、`ruff format`（存量 40/47 文件待重排，单独提交）。**🟢 2026-12-01 第二批已收口**：**61 例全绿**（新增配置单源 23 / 项目去重 7 / 迁移链 2），`seed_demo.py` + `load_replay.py`（首轮 5.19s，TD-16 销）+ `crash_drill.py`（红线 4）均已入闸门，版本号已 bump **0.6.0**（7 处落点逐个核过，TD-10 销）。第二批同时修掉 **5** 个真缺陷（同名项目永久 500 / 冒烟清理非异常安全 / 0002 downgrade 空库断裂 / 闸门无诊断输出 / `sqlq.py` 子串黑名单误伤时间戳列），并处置了一起**生产库误删事故**（用户数据无损，详录 [iterations/M0-B.md §九](../iterations/M0-B.md)）。仅剩 `ruff format`——已由 M1 B8 单独提交（`d55677a`，2026-12-05 收工） |
| **M0-C 前端地基** | `modules/ + shared/` 骨架、配置驱动导航（新 IA 六板块路由占位）、API 契约层（由 OpenAPI 生成类型）、outbox 协议对齐（`client_op_id` / `client_uuid` / 游标持久化） | ✅ **已收口（2026-12-12 回写）**：outbox 协议对齐 + 配置驱动导航 + 同步面板已交付并实跑证明（[iterations/M0-C.md](../iterations/M0-C.md)）；收口补丁已完成（命令面板导航改由 nav.ts 派生、旧写路径双写桥、游标不再空推进）。当时未做的两项：OpenAPI→TS 契约生成已由 M2-D 交付（`frontend/scripts/gen-api-types.mjs`，TD-06）；前端 `modules/` 目录骨架只立了约定，存量仍在 `views/components/stores`，按需继续收敛（需求 1） |

**M0 红线验收用例**（2026-12-01 拍板口径：**下列六条全绿即算 M0 收工**；每条均由 M0-A 后端冒烟 / M0-B 自动化用例 / M0-C 浏览器实跑验过，不是手跑一次就记 ✅）：

1. ✅ 断网状态产生 50 条写操作 → 恢复网络重放 → 服务端 50 条全在，无重复、无丢失。（**2026-12-01 浏览器实跑通过**：50 条 `task:create:pending` 入 IndexedDB → 断网 reload 仍存 → 恢复后自动清零 → 服务端 `tasks=50 / distinct=50 / duplicates=[] / change_log=50`，详见 [iterations/M0-C.md §三](../iterations/M0-C.md)）
2. ✅ 同一 `Idempotency-Key` 重放 3 次 → 结果等价于 1 次。（**2026-12-01 已有自动化用例**：`tests/test_sync_push.py` 跨批重放与同批重复各一条，另有 50 条批量重放全 `duplicate`）
3. ✅ 两端并发改同一任务（`base_version` 过期）→ 409 且 `sync_conflicts` 有记录（外层事务回滚也不丢）。（**2026-12-01 已有自动化用例**：含「回滚后冲突仍在」与「游标单调且不空推进」）
4. ✅ 服务进程被强杀（kill -9）→ 重启后 `PRAGMA quick_check` = ok，游标不错位。（**2026-12-01 已自动化**：`scripts/crash_drill.py`（入闸门 `--crash`）在临时库写到 124 条时 `TerminateProcess`（`-wal` 残留 4.1 MB，说明真有未 checkpoint 的数据在门外），随后 `quick_check` / `integrity_check` 均 ok、变更流无空洞、幽灵 0、版本错位 0，新进程从 0 拉干 127/127 且末游标 == MAX(id)）
5. ✅ `alembic downgrade base` → `upgrade head` 可反复执行且桥接幂等。（**2026-12-01 才名副其实**：旧 ✅ 只在**带旧表的生产库**上手跑得出，空库上 `0002_data_bridge.downgrade` 会无条件子查询 `log_entries` → `no such table`，整条链根本跑不通。现已加 `has_table` 护栏并由 `tests/test_migrations.py` 在临时库跑「升→降→升→降」两轮锁死（含断言 downgrade base 不留残表）；`0001_baseline.downgrade` 的 `drop_all` 也已上 `ALLOW_DROP_ALL=1` 闸门，重建流程见 [DEPLOYMENT.md §2](../DEPLOYMENT.md)）
6. ✅ 旧接口（`/logs` `/stats` `/templates` `/workflow` `/ai`）全绿，前端不回归。（**2026-12-01 补强**：`/logs` 写路径已挂双写桥，冒烟新增 10 条双写断言，共 **51/51**）
> **原第 7 条「退出登录不清本地库与 IndexedDB」已于 2026-12-01 下移为 M4 红线**（见 §六）。理由：M0 没有登录，「清不清」这个行为根本没有发生的入口，
> 把它留在 M0 只会造成一条**永远验不了**的红线卡住收工（旧口径写「全部通过才算 M0 收工」，与它自己「M4 登录上线时锁定」的正文直接矛盾）。
> M0-C 实际交付的是**约束已写进契约**（[config/nav.ts](../../frontend/src/config/nav.ts) 的 `LOGOUT_HINT` + `/logout` 占位页），不是用例通过——这个区别必须说清。

## 三、M1 · 工作中心闭环（✅ 2026-12-05 收工）

- **技术任务（2026-12-04 修订，与 [工作中心.md](../30-PRODUCT/工作中心.md) 对齐）**：`tasks` 全栈 CRUD（M0 已备）+ **工作总览 v2 六张 P0 卡**（`/overview` 单事务快照）+ `/projects` **只读** + 成果打标校验（`outcome_flags` 投影，不建表）；今日任务页切 `/tasks`；旧 `logs` 降级只读兼容；后端 `modules/` 收敛；TD-30 收尾。**明确移出 M1**（原稿曾列、现按范围裁决后移）：`events`/`captures`/`outcomes` 表（M2/M3）、`projects` **写**接口（M2，sync 协议只认 `entity:'task'`）、OpenAPI→TS 生成（M2，M1 用手写契约层）、日程视图（M2）。
- **开工文档**：[docs/30-PRODUCT/工作中心.md](../30-PRODUCT/工作中心.md)（含总览卡片数据契约）—— **2026-12-02 已建立**：9 张 P0 卡片逐条定口径（M1 落 6 张，余 3 张依赖 M2 表必须 `available:false` 而非渲染 0），新登 TD-25～TD-28 四条阻塞项，M1 验收七条已可执行化。
- **进度（2026-12-02）**：M0 已重启后端补跑 `--release` **10/10 全 PASS（exit 0）**；tag `v0.6.0` 指向 M0 收工点 `ceec159`（**2026-12-05 B8 复核发现仓库实际无任何 tag，当日补打；原「2026-12-02 已打」记录失真**）；M1 首项 **TD-25 已修**——`list_page` 的 `total` 改为与列表共用同一套谓词，并新增 `open` / `work_date_from` / `work_date_to` / `exclude_status`（§八.2 一致性验收的前置已解除）；`tasks` 仓储从 **0 用例**补到 23 例，全库回归 **61 → 84 例**。同日接着修 **TD-27**——`ProjectRepository.stats()` 的分母改为排除 `note`/`archived`（落常量 `PROGRESS_EXCLUDED_STATUSES`），新增 `progress`（零分母 → `null`）与 `overdue_count`（`today` 由调用方注入），`projects` 仓储 7 → 19 例，回归 **84 → 96 例**（默认闸门四项全绿；`--release` 未跑——本改动无 HTTP 入口，而其中的 `--smoke`/崩溃演练会动到运行中的后端）。接着修 **TD-28**——`GET /stats/today` 不再写库：新建 `app/services/template_runner.py`，把模板物化收到**启动钩子 + 跨日兜底协程（默认 600s）+ 既有 `POST /templates/run`** 三个允许写的时机（取证发现桌面精灵每 60 秒轮询该接口，旧写法量级 1440 次/天，且物化报错会把首屏打成 500），新增 `test_template_runner.py` 10 例（退回旧写法可复现 **3 例红**），回归 **96 → 106 例**。最后修 **TD-26**——新增 `app/core/clock.py` 时间基准唯一入口（`LOCAL_TIMEZONE` + tzdata，日界末端=次日本地零点，DST 日 23/25h），`0004_backfill_completed_at` 回填历史 done 行的 `completed_at` 并补记 `change_log`（device=`migration-0004`，审计表精确回滚），`test_clock.py` 11 例 + `test_migrations.py` 4 例，回归 **106 → 122 例**；生产库经用户确认已升级并对账通过（漂移 0），后端重启实测 TD-28 GET 只读生效。另登记 TD-29（旧计时器本地时间被当 UTC 搬运，修需洗数据、单独授权）。同日经用户确认方案 A 后修完 **TD-29**——`_now_str()`/`stop_timer` 改 UTC，排查新发现两处一并修（`task_repo` 白名单丢计时字段 → 幻影漂移，补白名单 + 桥接 sticky；前端 `prettyTime` 把 UTC 串当本地解析显示慢 8h，`asUtcDate`/`prettyDateTime`）；新增 `0005_timer_utc_cleansing` 防御性清洗（生产库实测 **0 污染行** no-op，旧备份还原场景有防线；0005 与代码同进同退），`test_timer_utc.py` 5 例 + 迁移 4 例，回归 **122 → 131 例**，闸门 7/7 全绿（含前端三项）；生产库备份 + 预览后升级，后端重启实测计时 UTC + 桥接通过。
- **进度（2026-12-04 盘点）**：12-02 修完 TD-25/26/27/28/29（回归 131 例）；12-03 **后端闭环** `eb28747`（`/overview` 九卡 + `/projects` 只读 + 打标校验，`test_overview.py` 28 例 → 159 例）与**前端切读路径** `c69aa6f`（契约层 + `stores/overview` + DashboardView 吃 `/overview` + 冒烟三锚点上生产实例 **59/59**）；D-5/D-6 同日定案（各自换名、谓词不动）；新登 TD-30（部分修）/TD-31；`quality_gate --release` **10/10**。**未 push**。同日 **B1 成果打标闭环落地**：`/outcomes` 真页（读 `/tasks?work_date`、五类 chip 走 `flagOutcome` 整体覆盖）+ 首屏成果卡可点入口 + 新增 `utils/taskMeta.ts` 单一标签源；冒烟补**锚点 4** 与打标写回环（含整体覆盖不 merge 验证），生产实例 **64/64**；vue-tsc/eslint/build/quality_gate 全绿。
- **M1 收尾批次清单（2026-12-04 盘点，防遗漏）**：

  | 批次 | 内容 | 关联 | 状态 |
  | --- | --- | --- | --- |
  | **P0 回归修复（12-05 取证）** | **B5 交付被 `1c0e5de` 用旧副本覆盖**：后端 `tasks.py` 5 路由（timer start/stop + subtasks CRUD）+ `task_service.py` 9 函数缺失；前端 `DashboardView.vue` 回到 `useLogs` 版本（该 composable 已删）→ `pytest 17 failed / 226 passed`、`vue-tsc 3 错`。修复=以 B6 `69dbbec` 为基叠加 M4a 权限层（语义合并，不整文件回滚），独立 commit；取证与步骤见 [B7-STRUCTURE.md §二](B7-STRUCTURE.md) | B5/B6、M1 §八.7 | ✅ **已修复（12-05 `c1ff50e`）**：后端 12 路由 / 23 函数恢复并叠加 M4a 权限层；前端 DashboardView 回 B6 接线（删 `useLogs`，保留视觉轮 sound/alertHistory）；门禁 243 passed + 6 skipped（=249）、vue-tsc/eslint/build 全绿。B7/B8 解除阻断 |
  | B1 成果打标闭环 | `/outcomes` 真页 + `flagOutcome()` 接 UI + 首屏成果卡入口（现 0 调用方，引导文案是断头路） | §四.6、D-3 | ✅ 已落地（12-04） |
  | B2 驾驶舱数字口径收尾（**全栈**，12-04 修订） | **契约扩展（D-7）**：`/overview` 加顶层 `status_counts{today,week}`（五态分布+focus，工作中心 §四.8）；遥测带/SigScope/BLK/周分布环/本周专注切它，周柱图切 `week_rate.trend`；`dateLine` 吃 `ov.snapDate`；`isOverdue()` 第三套尺改名「已过截止」（D-6 边界，谓词不动）；`PetApp` 切 `/overview`；冒烟补锚点 5；feed 列表保留 legacy 至 B3 | D-5/D-6/D-7、TD-28 | ✅ 完成（12-04：后端 34/34、全库 165、冒烟锚点 5a～5d 生产 68/68、前端三件套绿；已拆两 commit ec5c3dd/82cd776，已 push） |
  | B3 今日任务页切 `/tasks`（12-04 修订，D-8 窄切） | LogsView + 首屏 feed **读写同切** `/tasks`（适配层 `taskAdapter`，id 空间不同禁止混写）；编辑/删除/流转/新建走 tasks（base_version+409+幂等）；计时/子任务写入口下线（子任务只读，B5 恢复）；FocusTimer/模板保留 legacy（读写同源）；工作中心 §四.9 | TD-12、D-8 | ✅ 完成（12-04：读写全切 /tasks，计时/子任务下线随 B5；闸门全绿 pytest 165、冒烟 68/68、生产实测 feed 对账+写回环通过；零后端改动；commit c937560，已 push） |
  | B4 项目页只读落地（12-04 修订） | 新建 `ProjectsView` 读 `/projects`（默认 active+recent_first 与首屏卡同口径，锚点 2）；首屏项目卡整格 RouterLink→`/projects`；nav/router 接真页；**零写入口**（写接口移 M2），「打开目录」置灰标 M2（openable 恒 false）；工作中心 §四.10 | §四.4、D-6、TD-27 | ✅ 完成（12-04：ProjectsView 只读真页 + 首屏卡 RouterLink + nav/router 接线，零写入口；闸门全绿 pytest 165、冒烟 68/68、只读探针 17/17 含锚点 2 card=2 page=2；零后端改动；commit d78c567，已 push） |
  | B5 TD-30 收尾 + 计时/子任务切 tasks（12-04 扩范围，D-8/D-9/D-10） | 后端 `/tasks` 补计时 start/stop + 子任务 CRUD（5 新路由）+ `TaskOut` 露 `started_at/ended_at`；sync 扩五新 op（D-9：timer_start/timer_stop/subtask_add/subtask_update/subtask_delete，计时携客户端时间戳）；前端恢复 B3 下线入口、FocusTimer 切 tasks addFocus、log store/useLogs 全删、SettingsView stats 切 /overview；模板物化留桥、CRUD 保留 /templates（D-10，协议化属 M2）；桥共存守卫 TD-32（API_SUBTASK_ORDER_BASE 键空间隔离）；routers/ 目录迁移归 B7；有后端改动需重启再冒烟；工作中心 §四.11 | TD-30、TD-12、TD-32、D-8/D-9/D-10 | ✅ 完成（12-04：后端 5 新路由 + TaskOut 露计时字段 + sync 五新 op + TD-32 守卫，用例 165 → 183；前端入口恢复 + legacy task 写全退役（log store/useLogs 删）；闸门 10/10、重启后生产冒烟 83/83、残留 tasks=0；commit 0c27883，已 push） |
  | B6 离线体验（12-04 扩范围，D-11/D-12） | **TD-13**：全量 task 实体缓存（IndexedDB v3 双键 srv/loc）+ 首次全量基线 + 写失败入队时本地应用（离线新建行立即可见标「待同步」，可继续编辑/删除，ref_uuid 串链）；**TD-14 同批收口**：变更流逐条应用成功才推进游标；**TD-15**：新端点 `GET /sync/conflicts/{id}` + `POST /sync/conflicts/{id}/resolve`（接通幻影 resolve 能力），SyncPanel 字段级 diff 合并（TaskPatch 白键，聚合字段整字段二选一，先 push 后销账）；改正 SyncPanel「数据管理页（M1）」假陈述；有后端改动需重启再冒烟；工作中心 §四.12 | TD-13/TD-14/TD-15、D-11/D-12 | ✅ 完成（12-04：后端 sync 4→6 路由 + `ConflictRepository.get` 单取 + `ResolveRequest` 枚举 + `tests/test_sync_conflicts.py` 9 例，用例 **183 → 192**；前端 idb v3 + entityCache 新建 + offline/task/LogsView/OutcomesView 接乐观缓存（TD-13/TD-14） + SyncPanel 字段级合并 + api/types 契约（TD-15） + 两处假陈述改正；闸门 pytest **192** / ruff B6 相关全绿 / vue-tsc **0 错** / eslint **0 错** / build **21.6s OK**；**重启后端**后生产冒烟 **91/91**（新增 §12 冲突详情+销账回环 8 项），残留 tasks=0 sync_conflicts=0；commit `69dbbec`，已 push）⚠️ **12-05 取证：本批之后的后端交付被 `1c0e5de`（M4a 第 3 步）用旧副本覆盖——`tasks.py` 12→7 路由、`task_service.py` 23→14 函数；`DashboardView` 亦被视觉轮提交覆盖 → 当前基线 pytest 17 failed / 226 passed、vue-tsc 3 错。修复=语义合并（以 `69dbbec` 为基叠加 M4a 权限层），见 [B7-STRUCTURE.md §二](B7-STRUCTURE.md)** |
  | B7 结构收敛 | **已拍板（12-05）：α+β**，P0 修复后开工：[开工方案](B7-STRUCTURE.md)。**α**：后端 `api/v1/*.py` → `api/v1/routers/`（12 文件机械移动，外部 import 面实测 0）+ `modules/` 骨架与约定（不搬存量）+ ADR-018 绞杀者节奏；**β**：+ `modules/work` 与 `shared/sync` 两个样板域（≈25 文件 / ~80 处 import），α、β 分两个 commit；**γ 全量搬迁否决**。OpenAPI→TS 仍移 M2 | TD-06、M0-C、ADR-002 | ✅ **α+β 已落地（2026-12-05）**：α=`api/v1/routers/` 12 文件迁移（`main.py` 零改动）+ 两端 `modules/README.md` + ADR-018；β=`modules/work` + `shared/sync` 样板域（≈20 文件 import 更替，models 零改动）；门禁 249 例 + 三件套 + 冒烟 91/91（α `73a02d0` / β `cf67c5f`，各自独立 commit） |
  | B8 格式与收工 | prettier/ruff 存量**单独**提交；`iterations/M1.md` + REQUIREMENTS 两处回写（§2.2）+ CHANGELOG + tag `v0.7.0` | TD-08、§2.2 | ✅ 完成（12-05：格式化 `d55677a` 单独提交（ruff 95 + prettier 111 文件）+ 版本 bump 0.7.0 八处（补登 `BootSequence.vue`）+ REQUIREMENTS 两处回写（`resources`→`captures`、今日重点补 P1）+ CHANGELOG 转 v0.7.0 + [iterations/M1.md](../iterations/M1.md)；`--release` **10/10** 退出码 0；tag `v0.7.0` 已打（未 push）） |

- **收工文档**：`iterations/M1.md`（含 REQUIREMENTS `resources`→`captures`、今日重点任务补 P1 两处回写）、API 契约变更、验收清单
- **验收**：一天的工作可以完全在工作台内完成与回顾（**含成果打标入口可用**）；首屏数字与明细页一致（三锚点 + 成果锚点）；type-check/lint/build/冒烟全绿。

## 四、M2 · 信息管理 + 本地工作区桥（兑现「不去翻盘」，✅ 2026-12-07 收工）

- **技术任务**：`captures` 灵感池（语音/剪贴板/全局快捷键）、`materials` 资料库（全文抽取/预览/关联）、**Electron IPC 文件桥 + `file_roots` 白名单 + PathGuard**、目录树浏览与「打开目录/定位/Pin/最近」、FTS5 全局搜索（含增量索引）、`notifications` 接提醒中心（修 TD-07）。**自 M1 移入**：`events` 表 + 日程视图、`projects` **写**接口（先扩 sync 协议认 `entity:'project'`）、OpenAPI→TS 生成（取代 M1 手写契约层）、`quote` 卡「可手动换一条」（TD-31，`items[]` 全量或按需取）。
- **开工文档**：✅ [docs/10-ARCHITECTURE/LOCAL-BRIDGE.md](../10-ARCHITECTURE/LOCAL-BRIDGE.md)（2026-12-07 建立：IPC 八通道、PathGuard 八条规则、D-13～D-17，含「特权真源在主进程」的口径裁决）、✅ [docs/30-PRODUCT/信息管理.md](../30-PRODUCT/信息管理.md)（2026-12-07 建立：三表契约 + 首屏三卡接真 + sync 扩展 + FTS5 设计 + D-18～D-22）、✅ [SECURITY.md §五](../10-ARCHITECTURE/SECURITY.md) 已增补并反向链接。
- **批次拆解（2026-12-07 开工定案，A→B→C→D 依赖顺序）**：

  | 批次 | 内容 | 依赖 | 状态 |
  | --- | --- | --- | --- |
  | **M2-A 信息域数据层（后端）** | 0007 迁移五表（`captures`/`materials`/`events`/`file_roots`/`file_nodes`）+ 三域仓储/服务/路由（captures 转任务/转资料、materials 收件箱两态、events 日视图谓词）+ **sync 协议扩四 entity**（capture/material/event/project 各 create/update/delete，`_HANDLERS` 分发）+ `projects` 写接口 + 口径测试（三卡锚点、状态机、软删不进 change_log 的派生数据边界） | — | ✅ 完成（12-07：0007 迁移五表 + FTS5 `search_index`（has_table 守卫，升降链可重复，`test_migrations.py` 补 3 例 0007 专属锚点）；三域 repo/service/router + UoW 接入；`_apply_one` 改 entity→handler 分发（未知实体/op 仍逐条 failed）；overview 三卡翻 `available:true`；新增 `test_info_domain.py`(14) + `test_sync_info.py`(9)，全套 **269 passed / 6 skipped**，`quality_gate --quick` 全绿。坑：Patch schema 未声明 `kind` 会被 pydantic 静默吞掉 → 显式声明交服务层报码；repo `creatable` 白名单漏 `client_uuid` → 离线回映射断开；`info/__init__` re-export 造成 uow↔service 循环导入 → 改为纯 docstring） |
  | **M2-B 信息管理前端** | `/inbox` `/materials` `/schedule` 三真页 + 首屏三卡接真（`inbox`/`schedule`/`capture` 翻 `available:true`）+ 快速收集入口（页面内 `Ctrl+Shift+Space`）+ `entityCache` 扩三类（照 B6 双键）+ 冒烟锚点 6/7 新增 | A | ✅ 完成（12-07：三真页 `InboxView`/`MaterialsView`/`ScheduleView`（nav `ready:true` + router 接真，懒加载分包 7.2/8.4/10.8 kB）+ 首屏三卡接真（inbox 计数+最早待处理、schedule 计数+下一项时刻、capture 快捷键 keycap 格）+ `QuickCapture` 全局组件（挂 `DefaultLayout`，任意页 `Ctrl+Shift+Space`，Enter 入库，链接自动识别，离线入队）+ idb **v4** 新 `info` store（keyPath `key` + `by_id` 索引）+ 新建 `stores/infoCache.ts` 双键缓存（srv/loc、负 id 占位、`migrateKey`、墓碑、captures/materials/events 三查询；`entityCache` 仅按 entity_type 转发变更流，task 职责不混入）+ `offline.ts` 扩三实体（`parseInfoPath`：discard 协议化为 `update{status}`；`file-to-*` **故意不匹配** → 落 legacy 原样重放 D-19）+ 三页行内「待同步」徽章；闸门：后端零改动 pytest **269/6** / vue-tsc **0 错** / eslint 0 错（22 warning 均历史文件）/ build **18.77s OK**；冒烟 **107/107**（§十替换过期占位断言为锚点 6/7 + 增量对账，新增 §11 信息域三实体 13 项，残留 tasks/info/change_log 全 0）。坑：① M2-A 遗留的「三卡 `available:false` 占位」冒烟断言在翻真后**必红**——断言得跟里程碑同步翻面，否则「卡坏了」和「断言过期」搅成同一盏红灯；② 用户真库停 `0005`，冒烟 POST /tasks 直接 500（`users.must_change_password` 缺列）→ 备份 `data/backups/pre-m2b-20261207` 后 `alembic upgrade head`（真库迁移是冒烟前置）；③ 视图顶部残留 `useOfflineStore` 引用触发 TS6133，删 import。未提交） |
  | **M2-C 本地工作区桥** | `desktop/main.cjs` + `preload.cjs` 八通道（`bridge:ping` / `roots:*` / `fs:list/open-path/show-item/scan`）+ PathGuard 单测（`node:test`，穿越/符号链接/UNC 各一条）+ `/files` 页（根登记/懒加载树/扫描进度）+ 项目卡「打开目录」解禁 + Electron 全局快捷键 + `fs.open` 审计上报 + Web 形态置灰验证 | A（file_roots/file_nodes 表） | ✅ 完成（12-07：**后端** `modules/info/file_repo.py`+`file_service.py`+`routers/files.py` 五路由（roots 幂等登记/软删复活、index 批量 upsert+final 全量 diff、audit 独立事务不挂 UoW），权限沿用 `material:*`，`test_files_bridge.py` 7 例；**桌面桥** `desktop/lib/pathguard.cjs`（八规则纯函数）+ `lib/bridge.cjs`（八通道逐条声明 + sender 前缀校验 + userData `file-roots.json` + 逐目录 `setImmediate` 让出的 async 扫描 + 分页缓存），`preload.cjs` 暴露 `window.workai`，`main.cjs` 注册 `CommandOrControl+Shift+Space`（唤起主窗 + `capture:focus`），`node:test` 6/6（穿越/junction/UNC/相对路径/根内放行/ROOT_STALE）；**前端** `types/bridge.d.ts`+`types/files.ts`+`api/files.ts`（全 `__noQueue`）+`useDesktopBridge.ts`（拒绝码文案 + best-effort audit）+ `FilesView.vue`（根列表两段写回滚/懒加载树/扫描分页循环+进度+取消/截断不 diff）+ nav·router 翻真 + `ProjectsView` 打开目录 `available && root_path` 双条件解禁 + `QuickCapture` 桌面端改订阅 `onCaptureHotkey`；闸门 pytest **276/6** 全绿、vue-tsc **0 错**、eslint **0 error**（22 历史 warning）、build **26.99s**；冒烟 **120/120**（新增 §14 文件域 13 项：登记幂等/stale 读时判定/两批+final diff 删除/`..` 422/审计不含绝对路径/删根级联清理，残留 files=0）。坑：① `file_nodes` 是派生数据不继承 Baseline（无版本/软删），删除走物理 purge，禁止混入用户实体的软删路径；② 全量 diff 用 `indexed_at < scan_started_at`，冒烟同毫秒时需 `+1s` 避免假红；③ ruff format 会重排历史段，只修新增段不整文件重排。未提交） |
  | **M2-D 搜索与收尾** | FTS5 `search_index`（服务层钩子 + reindex 兜底）+ `/search` 页 + 命令面板接入 + `notifications` 提醒中心（TD-07：规则 notify 落库 + 前端中心）+ OpenAPI→TS 生成（TD-06）+ TD-31「换一条」+ **TD-30 单一出口收敛**（路由以 `TaskOut` 为唯一出口，字段缺失变成建不起来）+ **TD-32 根治评估**（legacy `/logs` 只读后双写桥退役）+ 收工文档 `iterations/M2.md` + tag `v0.8.0` | A/B/C | ✅ 完成（12-07：**搜索** `services/search_service.py` 三实体钩子（CJK 逐字空格化 + bm25，钩子在服务层写路径上）+ `GET /search` + `POST /search/reindex`（TD-35 兜底），`test_search.py` 6 例；**提醒** `workflow._push_notification` 规则 notify 落 `notifications` + `/notifications` 三路由（list/read/read-all，TD-07），`test_notifications.py` 2 例；**前端** `SearchView`（防抖/类型过滤/分组/离线置灰）+ `CommandPalette` 搜入（≥2 字防抖、键盘导航跨命令与命中）+ `NotificationBell`（顶栏铃铛/单条与全部已读）；**TD-06** `dump_openapi.py`→`gen-api-types.mjs` 零依赖管线（71 路径/121 组件/1077 行，产物入库 diff 即契约史）；**TD-30** serialize 单一出口 `TaskOut.model_validate` + 键集恒等 2 例；**TD-31** 定案 (i) `items[]` 全量下发 + 1 例；**TD-32** 评估结论：暂缓退役（两条活写路径——模板物化与规则五 trigger，退役路径已定，排期 M3）；全套 **287 passed / 6 skipped**，生产冒烟 **134/134**（§15 搜索与提醒中心 14 项），`--release` **10/10**；收工文档 `iterations/M2.md` + tag `v0.8.0`（未 push）。坑：`priority:"P1"` 非法字面量 → 422 索引空（先验入口数据）；workflow 规则响应裸对象 → 冒烟取值兼容两种形态；孤儿 spawn 进程继承 socket 句柄 → 僵尸端口需按端口找孤儿子进程） |

- **收工文档**：`iterations/M2.md`、权限与路径守卫说明、索引范围与清除方式
- **验收**：从「搜某项目某文件」到「打开目录」≤ 2 步；断网仍可搜可录；越界路径 100% 被拒且落审计。（逐条口径见 [信息管理.md §八](../30-PRODUCT/信息管理.md) 与 [LOCAL-BRIDGE.md §十](../10-ARCHITECTURE/LOCAL-BRIDGE.md)）

## 五、M3 · 复盘成长 + 知识库 + 运营度量（✅ 2026-12-08 收工）

- **技术任务**：每日复盘自动生成草稿、周报/月报（改造 `ReportModal`）、知识库（Markdown 编辑 + 版本 + 发布短链 + 匿名只读访问）、`document_stats`（阅览/下载/分享计数）与排名快照、经验素材库 + RAG 接入准备。
- **开工文档**：[知识库与度量.md](../30-PRODUCT/知识库与度量.md)（2026-12-07 已建：七表契约 + 分享短链/计数口径 + 排名算法公示 + D-23～D-27；§七 输出公式已于 12-08 按实现对齐修订）
- **收工文档**：`iterations/M3.md`、**排名算法公示**、运营看板说明
- **验收**：月末能产出真实月报；分享链接可被他人访问并正确计数；排名权重可配置可关闭。
- **进度（2026-12-07 开工）**：契约与现状侦察完成（nav 四占位/`/ai/report` legacy 数据源/search_index 三实体可扩/M-06 skip 待点亮/下一迁移 0008），三项裁决已定并登记 [iterations/M3.md §二](../iterations/M3.md)：① 运营度量在单机形态下做 `document_stats` + 个人自看，多用户看板留 M6；② **reviews + experience 进 sync，documents 在线写**（长文版本离线合并成本高，M4 再评估）；③ 排名**机制先建 + 自看**（`ranking_snapshot` + 权重可配可关 + 算法公示，M4 多用户自动生效）。
- **批次拆解（2026-12-07 开工定案，A→F 依赖顺序）**：

  | 批次 | 内容 | 依赖 | 状态 |
  | --- | --- | --- | --- |
  | **M3-A 复盘与知识域数据层（后端）** | `0008` 一次建齐七表（`reviews`/`documents`/`document_versions`/`document_stats`/`experience`/`ranking_snapshot`/`app_settings`）+ 仓储/服务/路由 + **sync 扩 review/experience 两 entity** + **search 扩 review/document/experience 三实体** + `test_migrations` 0008 锚点 + 域用例 | — | ✅ 完成（308 passed / 5 skipped；M-06 权限用例同步点亮） |
  | **M3-B 每日复盘前端** | `/reviews/daily` 真页（草稿生成四栏 → sync 保存）+ `private` 语义 + **M-06 权限用例点亮** | A | ✅ 完成（日期导航 `?date=` + 草稿生成 + 四栏编辑 + sync 离线入队/连续保存防假冲突 + localStorage 暂存；三件套全绿） |
  | **M3-C 报告改造与 `/reports` 真页** | `ReportModal` 数据源切 `/tasks`+`/overview`；服务端 day/week/month 三档生成（mock/model 双源）；「可编辑/复制/导出 `.md`」 | A/B | ✅ 完成（`/reports/generate` 任务事实+复盘摘录、不落库；`/reports` 真页三档可回放；5 新用例 313 passed；三件套全绿） |
  | **M3-D 知识库 `/kb` 真页** | 分类树 + Markdown 编辑 + 版本历史（回看/回滚）+ 发布开关 + **公开短链 `/pub/{token}`**（匿名可读）+ 计数埋点（IP 日去重）+ 离线置灰明示 | A | ✅ 完成（`/kb/tree` 客户端组装 + `base_version` 409 拉最新 + 回滚落新版本 + `/pub/:token` 匿名页与 .md 下载 + 计数埋点；三件套全绿） |
  | **M3-E 经验素材库 `/experience` 真页** | 五类 + 标签 + FTS 检索 + 从复盘/资料一键转素材（`source_ref` 回链）+ 离线入队 | A/D | ✅ 完成（五类/标签/FTS 检索 + 复盘/资料一键转素材 + 离线入队；三件套全绿；提交 `f11d1ae`） |
  | **M3-F 运营度量与收尾** | `document_stats` 个人计数卡 + `ranking_snapshot` 计算 + 自看评分卡 + 权重配置 + **排名算法公示** + 冒烟 §16/§17 + 收工（v0.9.0） | D/E | ✅ 完成（`metrics_service` + `/ranking` 读即惰性重算 + `/settings/ranking` + `/kb/stats/summary`，`test_metrics` 5 例；前端 `GrowthMetrics` 挂总览 + 设置页权重卡；冒烟 §16/§17 全量 **154/154**；真库升 0008；`--release` 10/10） |

## 六、M4 · AI 助手 v2 + 多用户 RBAC（✅ 2026-12-09 收工，v1.0.0）

- **技术任务**：SSE 流式 + 对话历史持久化、AI 工具调用（建任务/改状态/写复盘草稿/归档资料/查统计，**写操作需确认且全留痕**）、RAG；真实登录（JWT + refresh）、五角色权限点与数据范围、组长看板与动态提示（见 [SECURITY.md §三](../10-ARCHITECTURE/SECURITY.md)）、数据管理页（备份/恢复/导入导出/同步状态/**冲突人工处理**）、设置中心、提醒中心补齐。
- **组长视角时间线（2026-11-30 用户拍板 3-A）**：**整体保持在 M4，不提前到 M0/M1**。M0-C 仅在导航与占位页把「我的档案与偏好 / 同步与设备 / 退出登录」标为 M4，保证用户在界面上看得见方向，不做任何提前实现。
- **M4a 进度（2026-12-03，后端鉴权闭环 + 前端登录对接 + 首位超管引导已交付；后端 HEAD `45881f8`）**：后端拆 4 步推进、闸门 **199 passed / 6 skipped**；前端登录对接为第 5 步、首位超管引导为第 6 步，闸门升至 **210 passed / 6 skipped**（前端 build/lint 全绿）。第 0 步 0006 迁移 + `deps.py` 重写（TD-11 销）+ 配置单源（167 例）；第 1 步登录闭环 `/auth/*`（Argon2id + JWT + refresh 轮换/重放检测，185 例）；第 2 步改密闭环 + `seed_roles_demo.py` + M-01~M-16 骨架（191 例）；第 3 步查询层 DATA_SCOPE（`policies.py` 唯一真源 + 仓储/服务/路由三层 scope + 越权 denied 审计，196 例）；第 4 步管理路由（用户 CRUD/重置/停用/解锁、条件②防提权 `role:assign(all)`、§2.4 接管 `user:adopt_local`，199 例）；第 5 步前端登录对接（`GET /auth/mode` 公开探测 + Bearer 注入 + 401 单飞刷新重放 + 403 改密跳转 + 登录/改密页 + 路由守卫 + 注销接线，201 例）；第 6 步首位超管引导（`GET /setup/status` 公开探测 + `POST /setup/superadmin` 一次性创建/事务内复核/审计 + 前端 `/setup` 强制向导 + 接管复用幂等 `/admin/adopt-local-data`，210 例）；同日空库浏览器验证 **8/8 PASS**（强制跳 `/setup` → 创建超管 → 接管 3 行 toast「已接管 3 条历史数据」→ 进工作台今日完成 3；隔离临时库 + Chrome CDP 实测，8000 生产后端与 5173 dev server 零触碰，环境用后即清）。**M-01~M-16 落地**：13 条真跑（M-01~M-05、M-07~M-09、M-12~M-16；M-13/14/15 真用例在 `test_auth.py` 防双写）；skip 3 条——M-06（依赖 M3 复盘模块，仓库未落地）、M-10（备份/恢复属 M4b 数据管理页）、M-11（`db:reset` 危险区属 M4b）。**§九 验收对表**：① 五角色权限矩阵 ✅（权限用例全绿，越权必被拒 + 审计）；② 恢复演练 ⏳ M-10（M4b）；③ AI 写操作留痕 ⏳ M4b AI v2；④ 退出登录不清本地库 🟡 后端语义已由 M-12 锁定（业务表行数不变、仅 token 撤销），IndexedDB 侧待 L-11 走查。**M4a 未收口项（差距清单）**：首位超管引导已完成空库浏览器走查（8/8，见上）故移出差距项；组管理 / 审计查看路由未建（`group:manage` / `audit:read` 已授权，界面属 M4b 管理面）；L-00~L-12 组长场景走查未执行（M4b Week 3）；`iterations/M4.md`、v1.0.0 发布与 `--release` 闸门留 M4 整体收工。
- **M4b 进度（2026-12-09）**：A AI v2 后端 ✅（`b17f0dd`）、B AI 助手前端 v2 ✅（`dd8821c`）、C 看板与周报批注 ✅（`459c60b`）、D 数据管理页与危险区 ✅（备份 Backup API + sha256 清单 / pending 两段式恢复 + 启动钩子 / 八表导出导入 / 危险区三路由 / 组管理 / 审计查看 / `/system/data` 翻真；**M-10 / M-11 由 skip 转真**；全量闸门 **356 passed / 3 skipped**，ruff + vue-tsc + eslint + build 全绿）、E 个人中心/退出/设置补齐 ✅（0010 `users.ext` + `/me/profile|preferences|usage` + `/settings/ai` 掩码 + `/settings/notify` 与 jobs 同源 + 登录令牌带 preferences 直达默认首屏 + MeView 三卡 + SettingsView 两卡 + `/logout` 确认明示；闸门 **362 passed / 3 skipped**）。**F 走查收尾 ✅（2026-12-09）**：真库迁移 0006→0010（备份 `workai-20261209-224027.db` 三件套 + `--sql` 预览）；冒烟新增 M4b 段、全量 **169/169**；L-00～L-12 **全量 13 条真跑 76/76 PASS**（隔离临时库 + seed 七账号，含 M-15 强制改密、两作业 `--force` 通知差集、周报批注闭环、跨组/降权/危险区越权审计、退出登录行数与游标不变）；文档回写（SECURITY / DOMAIN-MODEL / SYSTEM TD-38～45 / 权限矩阵 §六§七）；`quality_gate.py --release` 通过、版本 bump **v1.0.0**；2026-12-10 M4b-F+/F++ 权限渲染补强后闸门 **363 passed / 3 skipped**。M4 整体收工。
- **开工文档**：docs/30-PRODUCT/权限矩阵.md（含组长场景走查脚本）+ [AI助手与数据管理.md](../30-PRODUCT/AI助手与数据管理.md)（M4b 契约细化，2026-12-09 建立）
- **收工文档**：`iterations/M4.md`、v1.0.0 发布说明
- **验收**：5 个角色各跑一遍权限矩阵（越权必被拒 + 审计）；恢复演练成功一次；AI 写操作 100% 留痕；**退出登录不清本地库与 IndexedDB**（M0 红线第 7 条于 2026-12-01 下移至此，登录上线时锁定为自动化用例）。

## 七、M5 · 线上环境

- **技术任务**：PostgreSQL 切换验证（同一条 Alembic 链）、nginx + HTTPS、生产 CSP 与 CORS 收敛、监控与结构化日志、异地备份（3-2-1）与恢复演练、`change_log` 压缩作业、灰度与回滚方案、24h 常驻内存曲线。
- **开工文档**：✅ [PROD.md](PROD.md)（2026-12-15 建立：目标与范围、开放理由/端口/防火墙放行清单、技术设计要点 §五、批次 M5-A～F、验收十项、风险与待拍板 D1～D5；侦察确认 FTS5 与 `INSERT OR IGNORE` 为 PG 链硬障碍，主库形态推荐 SQLite 为主、PG 仅验证）
- **收工文档**：`iterations/M5.md`、上线检查单 + 回滚预案
- **验收**：线上与本地数据经同步后一致；异地可恢复；NFR 表达标。（逐条口径见 [PROD.md §七](PROD.md)）

## 八、M6 · APP + 桌面精灵 + 内网 VM

- **技术任务**：Capacitor 出 APK（含每日本地通知）、桌面精灵接新模块（快速收集/今日进度/提醒）、内网 VM 一键部署（`compose.vm.yml` + 绑定策略 + 放行清单）、legacy 表退役归档、iOS 证书（视情况）。
- **开工文档**：`docs/20-PLANNING/VM-INTERNAL.md`、`APP.md`
- **收工文档**：`iterations/M6.md`、运维手册
- **验收**：三端 + VM 全过验收清单；48h 内存增长 < 15%；旧表数据可在归档库查到。

## 九、M7 · 打磨

性能（首屏、长列表虚拟滚动）、无障碍、暗亮主题细节走查（含之前反馈的步骤条/按钮亮色适配）、空/错/骨架态、新手引导、错误文案统一、技术债台账刷新、ROADMAP v2。

## 十、风险登记册

| 风险 | 等级 | 缓解 | 状态 |
| --- | --- | --- | --- |
| M0 重构期旧功能回归 | 高 | 旧表只复制不删 + 冒烟含旧接口回归 + M0 冻结新功能 | ✅ 已按此执行（51/51 含旧接口：M0-A 29 项 + M0-C push 12 项 + 双写桥 10 项） |
| 同步协议改错导致丢数据 | 高 | 双写过渡一个迭代 + 迁移前先本地导出备份 + 冲突独立事务留存 | ✅ 前后端均已对齐协议（push 逐条事务 + 4xx 不再丢弃）；50 条实跑通过；**双写桥已于 2026-12-01 提前落地**（`services/log_bridge.py` + `scripts/bridge_logs.py`），M1 只需切读路径 |
| 真实工作库已推到 GitHub | **高** | 移出 Git 跟踪 + 历史清洗（2026-12-12 用户授权：原 1-A「不清历史」升级为执行清洗） | ✅ **已销（2026-12-12）**：`c5f9876` 移出跟踪 → `git filter-repo --invert-paths --path backend/data` 全历史剔除（91 提交重写、`git log --all -- backend/data` 为空、`.gitkeep` 重建入库），镜像备份 `WorkAi-mirror-backup-20261212.git`；远端 master 已强推（`628f86d`），v0.6.0～v0.9.0 四个 tag 已重写；**v1.0.0/v1.0.1 被 immutable release 锁定维持旧指向（删 Release 后同名 tag 不可重用）+ PR#1 ref 无删除接口——残余暴露按内网口径接受（2026-12-13 B1 拍板，TD-09/TD-17）** |
| 本地文件索引拖慢 / 隐私顾虑 | 中 | 默认只索引文件名；范围必须显式授权；一键清除索引 | ✅ 已缓解（M2-C：只索引元数据不读内容（D-16）+ 排除名单/深度 8/上限 5 万 + 删根级联清索引） |
| 排名/阅读量引发内部公平争议 | 中 | 算法公开、权重可配、可关闭；先讲「自我成长」叙事 | ✅ 已缓解（M3-F：算法公示见 [知识库与度量.md §七](../30-PRODUCT/知识库与度量.md)；默认权重 40/30/20/10 可配可关；评分卡为自看叙事） |
| Electron 权限层被误用（打开任意路径） | 中 | PathGuard 单测覆盖穿越用例 + 仅 IPC 白名单 + 审计 | ✅ 已缓解（M2-C：八规则 + `node:test` 6/6（穿越/junction/UNC）+ sender 校验 + `fs.open` 审计；真实对话框登记 D-14） |
| 12 周排期被日常工作打断 | 高 | 每里程碑独立可交付，任一节点可暂停 | 持续 |
| 多用户上线 owner 回填遗漏 | 中 | M0 就把 `owner_id` 打进所有表并默认当前用户 | ✅ 已落地 |
| 公司内网部署后的数据合规 | 中 | 进内网阶段前做一次安全评审（访客数据、密钥、备份去向） | ⏳ M5/M6 |

## 十一、跨里程碑的固定动作（每次收工都做）

1. `docs/iterations/Mx.md`（用 [TEMPLATE.md](../iterations/TEMPLATE.md)）：目标 / 实际交付 / 缺陷与修复 / 验收结果 / 新发现的技术债 / 下一步。
2. 更新 [SYSTEM.md §技术债台账](../10-ARCHITECTURE/SYSTEM.md)：新发现的债**必须显式登记编号**，不允许藏在代码注释里。
3. 更新 `CHANGELOG.md` 并打 tag，然后发布 GitHub Release（自 `v1.0.0` 起每个 tag 一条，v0.x 历史 tag 不补发，正文取 `releases/<tag>.md` 全文，按 [RELEASE.md](../RELEASE.md) 步骤 9 执行并做匿名复核）；版本号同步按 RELEASE.md 步骤 3 的 **8 处手写落点 + 1 处自动派生**（共 9 个载体，真源只有一处：`backend/app/core/config.py`）。
4. 跑 `python backend/scripts/quality_gate.py --release`（M0-B 起的统一闸门 = `--smoke --load --crash --frontend`，依次跑 ruff / pytest / 漂移对账 / 库体检 / 冒烟 / 1000 条重放压测 / 崩溃强杀演练 / 前端三项），退出码 0 才算完。日常提交用 `--quick`，不涉同步时可用默认路径（不含写库的冒烟）。
5. 若改变了需求理解或做了架构取舍 → 同步改 `00-CHARTER/REQUIREMENTS.md` 或新增 ADR（**不改已有 ADR 编号**）。
