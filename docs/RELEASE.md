# 版本与发布流程（RELEASE）

WorkAi 采用 `v0.X.Y` 语义化版本：X 随路线图周迭代（W1→v0.2，W2/增强→v0.3，W3→v0.4…），Y 用于周内修补。当前版本 **v0.4.0**，历史条目见 [../CHANGELOG.md](../CHANGELOG.md)。

## 迭代流程（每个版本必须走完）

1. **规划**：在 [ROADMAP.md](ROADMAP.md) 勾选本周范围，超出范围的记入「规划中」
2. **实现 + 自测**：后端接口冒烟（curl / PowerShell 脚本）+ 前端功能走查
3. **版本号同步**（五处必须一致）：
   | 文件 | 字段 |
   | --- | --- |
   | `frontend/package.json` | `version` |
   | `desktop/package.json` | `version` |
   | `backend/app/main.py` | `FastAPI(version=...)` |
   | `frontend/src/views/SettingsView.vue` | 「关于」卡片文案 |
   | `frontend/src/layouts/DefaultLayout.vue` | 侧栏底部版本文案 |
4. **CHANGELOG**：在 `CHANGELOG.md` 顶部新增条目（交付内容 + 破坏性变更 + 数据迁移说明）
5. **全量验证**：`npm run type-check` / `npm run lint` / `npm run build` 全绿；后端 `/api/v1/health` 版本号正确
6. **多端同步**：`npm run cap:sync`（Android）；桌面端 `desktop` 生产模式启动冒烟（`WORKAI_SMOKE=1`）
7. **文档收尾**：README 架构 / 目录结构 / 功能段落与代码一致
8. **打标**：`git tag v0.X.Y`（提交与推送由维护者执行）

## 回滚约定

- 代码：`git checkout v0.X.Y`（旧 Streamlit 源码已删除，不再支持回退到 v0.1.x 运行态）
- 数据：当前库 `backend/data/worklog_data.db`；v0.1.x 原始备份 `backend/data/worklog_data.db.bak`；schema 增量迁移只加列不删列，旧备份可向前兼容
