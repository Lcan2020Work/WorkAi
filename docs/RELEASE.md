# 版本与发布流程（RELEASE）

WorkAi 采用 `v0.X.Y` 语义化版本：X 随路线图周迭代（W1→v0.2，W2/增强→v0.3，W3→v0.4，W4→v0.5…），Y 用于周内修补。当前版本 **v0.5.0**，历史条目见 [../CHANGELOG.md](../CHANGELOG.md)，部署方式见 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 迭代流程（每个版本必须走完）

1. **规划**：在 [ROADMAP.md](ROADMAP.md) 勾选本周范围，超出范围的记入「规划中」
2. **实现 + 自测**：后端接口冒烟（curl / PowerShell 脚本）+ 前端功能走查
3. **版本号同步**（下列位置必须一致）：
   | 文件 | 字段 |
   | --- | --- |
   | `frontend/package.json` | `version` |
   | `desktop/package.json` | `version` |
   | `backend/app/main.py` | `FastAPI(version=...)` |
   | `frontend/src/views/SettingsView.vue` | 「关于」卡片文案 |
   | `frontend/src/layouts/DefaultLayout.vue` | 侧栏底部版本文案 |
   | `docker-compose.yml` | `image:` 标签（backend / frontend，v0.5.0 起） |
4. **CHANGELOG**：在 `CHANGELOG.md` 顶部新增条目（交付内容 + 破坏性变更 + 数据迁移说明），并把上一版的「当前」标记下移
5. **全量验证**：`npm run type-check` / `npm run lint` / `npm run build` 全绿；后端 `/api/v1/health` 与 `/openapi.json` 版本号正确
6. **多端同步**：`npm run cap:sync`（Android）；桌面端 `desktop` 生产模式启动冒烟（`WORKAI_SMOKE=1`）；若本机已装 Docker，额外跑 `docker compose up -d --build` 验证镜像可构建可启动
7. **文档收尾**：README 架构 / 目录结构 / 功能段落与代码一致，新能力补到 [DEPLOYMENT.md](DEPLOYMENT.md) 或单独文档
8. **打标**：`git tag v0.X.Y`（提交与推送由维护者执行）

## 回滚约定

- 代码：`git checkout v0.X.Y`（旧 Streamlit 源码已删除，不再支持回退到 v0.1.x 运行态）
- 数据：当前库 `backend/data/worklog_data.db`（容器部署为命名卷 `workai-data`）；v0.1.x 原始备份 `backend/data/worklog_data.db.bak`；schema 增量迁移只加表 / 只加列不删列（v0.5.0 新增 `workflow_rules`、`workflow_events`），旧备份可向前兼容
- 容器：`docker compose down` 后改用上一个 tag 的镜像重新启动，数据卷不受影响
