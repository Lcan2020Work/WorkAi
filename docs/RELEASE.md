# 版本与发布流程（RELEASE）

WorkAi 采用 `v0.X.Y` 语义化版本：X 随路线图周迭代（W1→v0.2，W2/增强→v0.3，W3→v0.4，W4→v0.5…），Y 用于周内修补。当前版本 **v1.0.1**（v1.0.0 之后的权限渲染收尾补丁，2026-12-10；首个正式版 v1.0.0 于 2026-12-09 发布），历史条目见 [../CHANGELOG.md](../CHANGELOG.md)，部署方式见 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 迭代流程（每个版本必须走完）

1. **规划**：在 [ROADMAP.md](ROADMAP.md) 勾选本周范围，超出范围的记入「规划中」
2. **实现 + 自测**：`python backend/scripts/quality_gate.py --quick`（ruff + pytest，秒级自查）；全量验证在步骤 5
3. **版本号同步**（**8 处手写落点** + **1 处自动派生**，共 9 个载体；手写部分为 1 个真源 + 7 个手抄，v0.7.0 bump 时逐个核过——v0.6.0 时清单漏了第 8 处，v1.0.1 时补登第 9 处）：

   **唯一真源**：`backend/app/core/config.py` → `app_version`；`main.py` 的 `FastAPI(version=settings.app_version)` 与 `/health`、`/openapi.json` 都是**消费者**，不需要手改。

   | # | 文件 | 字段 | 性质 |
   | --- | --- | --- | --- |
   | 1 | `backend/app/core/config.py` | `app_version` | **真源** |
   | 2 | `frontend/package.json` | `version` | 手抄 |
   | 3 | `desktop/package.json` | `version` | 手抄 |
   | 4 | `docker-compose.yml` | `image: workai-backend:<tag>` | 手抄 |
   | 5 | `docker-compose.yml` | `image: workai-frontend:<tag>` | 手抄 |
   | 6 | `frontend/src/layouts/DefaultLayout.vue` | 侧栏底部版本文案 | 手抄（纯展示） |
   | 7 | `frontend/src/views/SettingsView.vue` | 「关于」卡片文案 | 手抄（纯展示） |
   | 8 | `frontend/src/components/ui/BootSequence.vue` | 启动序列「WORKAI · POST」版本文案 | 手抄（纯展示，v0.7.0 补登） |
   | 9 | `frontend/src/types/generated/openapi.json` | `info.version` | **自动派生**（v1.0.1 补登） |

   > 旧清单曾写「改 `backend/app/main.py` 的 `FastAPI(version=...)`」——那是**错的**：那里已是读 `settings.app_version`，改它只会造成与 config 双源。 另外 `frontend/src/router/index.ts` 里提到 `v0.5.0` 的注释是历史说明（旧路径兼容），**不随版本改**。
   > `frontend/android/app/src/main/assets/public/` 下的打包产物里也带版本号（实测有一份还停在旧值），但那是构建产物，**不手改**，靠步骤 6 的 `npm run build` + `cap:sync` 重新带上去；手动改反而会让产物与源码对不上。
   > 第 9 处**不手改**：`openapi.json` 的 `info.version` 由 `app.openapi()` 从 `settings.app_version` 带入，重跑 `cd backend && python scripts/dump_openapi.py` 即同步，再 `cd frontend && npm run api-types` 重生成 `api-contract.ts`（后者只含路径与组件，不含版本号）。发布前建议顺手重跑一次，让契约快照的版本与步骤 3 对齐——v1.0.0/v1.0.1 期间它一直停在 `0.7.0`，正是本次补登的原因。
   > 4/6/7/8 四处理想上自动派生（前端读 `/health` 的 version），登记在 [10-ARCHITECTURE/SYSTEM.md](10-ARCHITECTURE/SYSTEM.md) 技术债台账。
4. **CHANGELOG**：在 `CHANGELOG.md` 顶部新增条目（交付内容 + 破坏性变更 + 数据迁移说明），并把上一版的「当前」标记下移
5. **全量验证**（M0-B 起收敛为**一条命令**；口径仍是 M0-C 的「本地脚本 + 本清单」，仓库没 `.github/`，无 CI 流水线可依赖）：
   - `python backend/scripts/quality_gate.py --release` —— 等价 `--smoke --load --crash --frontend`，依次跑 ruff、pytest（独立临时库）、双写桥漂移对账、库体检、接口冒烟、**1000 条重放压测（TD-16 / NFR < 15s）**、**崩溃强杀演练（M0 红线 4）**、前端 type-check/lint/build，结尾给 PASS/FAIL 表并以退出码表态（`0` = 可提交/可发布）
   - 日常提交用 `--quick`（ruff + pytest，秒级）；改动涉同步/写路径时用默认全量（不带 `--release`）
   - 脚本刻意**不遇错即停**：闸门要的是一次把红灯看全，而不是只看到第一个
   - `--smoke` **会往真实库** `backend/data/worklog_data.db` 按前缀造数并当场清理，因此不在默认路径里，需显式点上
   - `--load` / `--crash` 都在**临时目录建库**，不碰生产数据；压测数字受磁盘与缓存冷热影响很大（实测冷首轮 ~12s，热态 5.5~7s），卡线不过时先重跑一次再下结论
   - pytest 不依赖 `--smoke`：它在临时库上跑，**不碰生产数据**（conftest 有三道闸拦截）
   - 仅余项靠人眼确认：`/api/v1/health` 与 `/openapi.json` 的版本号与步骤 3 一致
6. **多端同步**：`npm run cap:sync`（Android）；桌面端 `desktop` 生产模式启动冒烟（`WORKAI_SMOKE=1`）；若本机已装 Docker，额外跑 `docker compose up -d --build` 验证镜像可构建可启动
7. **文档收尾**：README 架构 / 目录结构 / 功能段落与代码一致，新能力补到 [DEPLOYMENT.md](DEPLOYMENT.md) 或单独文档
8. **打标**：`git tag v0.X.Y`（提交与推送由维护者执行）

## 回滚约定

- 代码：`git checkout v0.X.Y`（旧 Streamlit 源码已删除，不再支持回退到 v0.1.x 运行态）
- 数据：当前库 `backend/data/worklog_data.db`（容器部署为命名卷 `workai-data`）；v0.1.x 原始备份 `backend/data/worklog_data.db.bak`；schema 增量迁移只加表 / 只加列不删列（v0.5.0 新增 `workflow_rules`、`workflow_events`），旧备份可向前兼容
- 容器：`docker compose down` 后改用上一个 tag 的镜像重新启动，数据卷不受影响
