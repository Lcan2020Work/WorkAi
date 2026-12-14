# WorkAi 文档体系

> **这里是项目的方向基线。** 需求、架构、决策、里程碑全部落盘在仓库里，不依赖任何对话记忆。
> 每次开工前先读「30 秒找回方向」，收工前按「什么时候改哪份文档」更新。

## 一、30 秒找回方向

1. **要做什么** → [00-CHARTER/REQUIREMENTS.md](00-CHARTER/REQUIREMENTS.md)：17 条需求原文 + 追溯矩阵（含每条的落点、里程碑、状态）
2. **不能让步什么** → [00-CHARTER/PRINCIPLES.md](00-CHARTER/PRINCIPLES.md)：数据不丢、安全红线、资源不泄漏、工程化约定
3. **怎么做、为什么这么做** → [10-ARCHITECTURE/ADR.md](10-ARCHITECTURE/ADR.md)（决策）+ [SYSTEM.md](10-ARCHITECTURE/SYSTEM.md)（架构与技术债台账）
4. **数据长什么样** → [10-ARCHITECTURE/DOMAIN-MODEL.md](10-ARCHITECTURE/DOMAIN-MODEL.md)
5. **谁能看什么** → [10-ARCHITECTURE/SECURITY.md](10-ARCHITECTURE/SECURITY.md)
6. **现在走到哪、下一步** → [20-PLANNING/MILESTONES.md](20-PLANNING/MILESTONES.md) + 纪要 [iterations/M0.md](iterations/M0.md)（M0-A 后端）/ [iterations/M0-C.md](iterations/M0-C.md)（M0-C 前端与 outbox）/ [iterations/M0-B.md](iterations/M0-B.md)（M0-B 质量体系，**已收工**）；**M1 已收工（2026-12-05，v0.7.0：工作中心闭环 + 总览 v2，B1～B8 全部落地，纪要 [iterations/M1.md](iterations/M1.md)），下一个开工单元 M2（信息管理 + Local Bridge，**2026-12-07 已开工**：开工文档 [10-ARCHITECTURE/LOCAL-BRIDGE.md](10-ARCHITECTURE/LOCAL-BRIDGE.md) + [30-PRODUCT/信息管理.md](30-PRODUCT/信息管理.md)，批次 M2-A～M2-D 见 [MILESTONES §四](20-PLANNING/MILESTONES.md)）** → [30-PRODUCT/工作中心.md](30-PRODUCT/工作中心.md)（总览 v2 卡片数据契约）。M0 已于 2026-12-02 重启后端补跑 `--release` **10/10 全绿**；tag `v0.6.0` 指向 M0 收工点 `ceec159`（2026-12-05 B8 复核发现仓库无任何 tag，当日补打；未 push）
7. **功能有没有漏** → [20-PLANNING/FEATURE-MATRIX.md](20-PLANNING/FEATURE-MATRIX.md)

> **2026-12-05 状态**：M1 **已收工（v0.7.0，tag 已打未 push）**——P0 回归修复（`c1ff50e`）→ B7 结构收敛 α+β（`73a02d0`/`cf67c5f`：`api/v1/routers/` 迁移 + `modules/work`、`shared/sync` 样板域 + ADR-018）→ B8 收工（格式化 `d55677a` 单独提交 + 版本 bump 0.7.0 + REQUIREMENTS 两处回写 + `iterations/M1.md`），`quality_gate --release` **10/10 退出码 0**；详见 [MILESTONES.md §三](20-PLANNING/MILESTONES.md)、[B7-STRUCTURE.md](20-PLANNING/B7-STRUCTURE.md) 与 [iterations/M1.md](iterations/M1.md)。
>
> **2026-12-07 状态**：M2 **已开工**——开工文档两件已建：`LOCAL-BRIDGE.md`（IPC 八通道 + PathGuard 八条规则 + D-13～D-17）与 `信息管理.md`（captures/materials/events 三表契约 + 首屏三卡接真 + sync 扩三 entity + FTS5 设计 + D-18～D-22）；SECURITY §五 与 FEATURE-MATRIX 已回写；新登记 TD-33～TD-37。开工前基线重跑：**pytest 243 passed + 6 skipped = 249**（本机环境补装 `pyjwt`/`argon2-cffi` 后才可收集——M4a 依赖曾缺失）。
>
> **2026-12-15 状态**：M0–M4 全部收工（v1.0.1），迁移测试加固评审链已闭环（HEAD `ab7e9d4`）；**M5 开工文档已建**：[20-PLANNING/PROD.md](20-PLANNING/PROD.md)（目标/范围/开放理由与防火墙清单/批次 M5-A～F/验收十项/待拍板 D1～D5）。当前测试基线 **409 passed / 3 skipped**。D1（云主机与域名）与 D2（线上主库形态）需在 M5-A/M5-C 开工前拍板。

产品一句话：**把「工作计划 + 项目管控 + 资料收集 + 复盘成长」集中到一个人可长期使用的 AI 工作台**，减少翻盘与反复打开项目目录（需求 2 是灵魂，M2 兑现）。

## 二、目录结构

```
docs/
├── README.md                  ← 本索引（新增文档必须在这里登记）
├── 00-CHARTER/                ← 契约层：几乎不改，改要写明「谁/何时/为什么」
│   ├── REQUIREMENTS.md          17 条需求追溯矩阵（Single Source of Truth）
│   └── PRINCIPLES.md            长期原则与安全红线
├── 10-ARCHITECTURE/           ← 架构层：每次技术决策都要留痕
│   ├── SYSTEM.md                选型、分层、上下文、目录、NFR、技术债台账
│   ├── ADR.md                   架构决策记录（编号只增不改）
│   ├── DOMAIN-MODEL.md          数据字典、同步协议不变式、旧数据映射
│   ├── LOCAL-BRIDGE.md          M2 开工文档：Electron 文件桥、PathGuard、file_roots/file_nodes、fs.open 审计（D-13～D-17）
│   └── SECURITY.md              角色×数据范围×权限点、本地文件桥、网络姿态
├── 20-PLANNING/               ← 计划层
│   ├── MILESTONES.md            M0–M7 排期、验收口径、风险登记册
│   ├── PROD.md                  M5 开工文档：线上部署/反代与安全/3-2-1 备份/PG 验证/灰度回滚（2026-12-15 建立）
│   ├── B7-STRUCTURE.md          B7 结构收敛取证与开工方案（2026-12-05，P0 已修复；α+β 已落地；B8 已收工）
│   └── FEATURE-MATRIX.md        六大板块 × P0/P1/P2 完备性矩阵
├── 30-PRODUCT/                ← 板块级 PRD（M1 起按需创建，一个板块一份）
│   ├── 工作中心.md              M1 开工文档：总览 v2 的 9 张 P0 卡片数据契约与验收口径
│   ├── 信息管理.md              M2 开工文档：captures/materials/events 契约、首屏三卡接真、FTS5、D-18～D-22
│   ├── 知识库与度量.md          M3 开工文档：0008 七表契约、复盘/报告/知识库/素材链路、评分卡权重公示（需求 6/10）
│   ├── AI助手与数据管理.md      M4 开工文档：AI v2 工具调用/RAG、备份与两段式恢复、危险区契约（2026-12-09 建立）
│   └── 权限矩阵.md              M4 开工文档：五角色权限点×数据范围、验收矩阵、组长走查脚本、M4a 第 0 步技术债方案
├── iterations/                ← 迭代纪要（需求 16）
│   ├── TEMPLATE.md              模板
│   ├── M0.md                    M0-A 后端地基实录
│   ├── M0-C.md                  M0-C 前端地基 + outbox 协议对齐实录
│   ├── M0-B.md                  M0-B 质量体系实录（两批已收工，含§十一 生产库误删事故）
│   ├── M1.md                    M1 收工纪要（v0.7.0：总览 v2 九卡 + B1～B8，2026-12-05）
│   ├── M2.md                    M2 收工纪要（v0.8.0：信息管理 + Local Bridge，2026-12-07）
│   ├── M3.md                    M3 收工纪要（v0.9.0：复盘成长 + 知识库 + 运营度量，2026-12-08）
│   └── M4.md                    M4 收工纪要（v1.0.0：AI v2 + RBAC + 管理面，2026-12-09）
├── releases/                  ← Release 正文归档（与 GitHub Release 页面逐字一致；tag 不回填）
│   ├── v1.0.0.md                v1.0.0 归档正文（tag `ca7cc60`；含 0009 笔误与版本载体勘误注记）
│   └── v1.0.1.md                v1.0.1 正文（tag `17f94e2`；含打标后 5 个勘误提交说明）
├── DESIGN_SYSTEM.md           设计系统 v1（M7 升级 v2）
├── DEPLOYMENT.md              部署（本地 / Docker）
├── RELEASE.md                 发布检查单与版本号落点（8 处手写 + 1 处自动派生，真源只有一处）
└── ROADMAP.md                 v0.5.0 的历史四周计划（保留作沿革，新排期看 MILESTONES.md）
```

## 三、什么时候改哪份文档（需求 16 的机制部分）

| 时机 | 动作 |
| --- | --- |
| 需求理解发生变化 | 改 `00-CHARTER/REQUIREMENTS.md`，在迭代纪要里说明改动原因 |
| 做技术选型或推翻旧选型 | **新增** ADR（不复用旧编号），并更新 `SYSTEM.md` 对应章节 |
| 加表 / 改字段 / 改同步协议 | 先改 `DOMAIN-MODEL.md`（与代码同一次提交），再写迁移 |
| 加角色 / 改权限边界 | 改 `SECURITY.md`，并把越权用例加进冒烟或单测 |
| 里程碑开工 | 建 `30-PRODUCT/<板块>.md`（要解决的问题、卡片数据契约、验收） |
| 里程碑收工 | 建 `iterations/Mx.md`（用模板），刷新技术债台账，更新 `CHANGELOG.md` + tag + 发布 GitHub Release（按 `RELEASE.md` 步骤 9） |
| 发现新缺陷 / 债 | **必须登记编号**（`TD-xx`）进 `SYSTEM.md §七`，不允许只写在代码注释里 |
| 发布 | 走 `RELEASE.md` 检查单（版本号落点清单见步骤 3，真源只有 `backend/app/core/config.py`） |
| 发 Release / 补勘误注记 | 操作与发布后复核按 `RELEASE.md` 步骤 9（一次 `POST` 建成已发布 + 匿名复核）；GitHub Release 正文与 `releases/vX.Y.Z.md` 保持逐字一致；已发布 tag 不回填，勘误写进正文注记 |

规则：

- **文档先于代码半步**：新板块先有矩阵与 ADR，再动手（`PRINCIPLES.md §四`）。
- 文档与代码不一致时，**以代码为准并立即修订文档**——过期文档比没有文档更危险。
- 每份文档开头写「对应需求第几点」，保证可追溯。

## 四、代码侧的验证入口（文档说「已实现」时，看这些）

| 断言 | 命令 |
| --- | --- |
| **一次跑完全部验证**（M0-B） | `python backend/scripts/quality_gate.py --release`（= `--smoke --load --crash --frontend`，**10 项**（前端三项各算一行）：ruff / pytest / 搜索索引对账 / 库体检 / 冒烟 / 1000 条重放压测 / 崩溃强杀演练 / 前端三项；退出码 `0` = 可发布。日常提交用 `--quick`） |
| 后端单测（临时库，不碰生产数据） | `cd backend; python -m pytest -q`（**385 例 = 382 passed + 3 skipped**，2026-12-13 实测；构成见 [SYSTEM.md §七 TD-08](10-ARCHITECTURE/SYSTEM.md)） |
| 只读接口不写库（TD-28） | `cd backend; python -m pytest tests/test_template_runner.py -q`（断言 `GET /stats/today` 连打三次，`log_entries`/`tasks`/`change_log` 行数与游标全不变；模板物化改由启动钩子 + 跨日兜底 + `POST /templates/run` 触发） |
| 迁移可回滚可重跑 | `cd backend; python -m pytest tests/test_migrations.py -q`（临时库自动跑整条链，**首选**）；手跑生产库见 `DEPLOYMENT.md` 的重建流程，`downgrade base` 需 `ALLOW_DROP_ALL=1` |
| 库健康 | `python scripts/check_db.py`（journal_mode / quick_check / 行数） |
| 搜索索引有没有漏数据 | `python scripts/check_search_index.py`（退出码 2 = 有漂移；`--fix` 走 reindex 全量收敛；已入闸门默认路径，TD-35） |
| 接口行为与文档一致 | 起服务后 `python scripts/smoke_api.py`（**会写真实库**并自清理；含批量 push、旧 `/logs` 写路由退役守卫与旧接口回归，断言数以实跑汇总为准） |
| 离线不丢数据（需求 13） | 浏览器实跑：拦 `/api/*` 写 50 条 → reload 仍存 → 恢复后自动补传 → 服务端 `tasks=50 / duplicates=[]`（步骤见 [iterations/M0-C.md §三](iterations/M0-C.md)） |
| 表结构速查 | `python scripts/ddl_dump.py`、`python scripts/sqlq.py "SELECT ..."`（只读连接） |
