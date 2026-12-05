# backend/app/modules/ · 模块化落位约定（ADR-018）

> B7-α 建立骨架，当前为空；按「绞杀者模式」在 M2 首个新模块时启用。
> 背景：[ADR-002](../../../docs/10-ARCHITECTURE/ADR.md)（内部模块化，顶层不动）+ ADR-018（落地节奏修订）。

## 1. 新上下文落位

一个业务上下文（context）一个目录，域内自包含：

```
app/modules/<ctx>/
├── __init__.py
├── service.py        # 业务规则（原 app/services/*.py 的角色）
├── <entity>_repo.py  # 数据访问（单文件可用 repository.py，多实体拆多个 *_repo.py）
└── schemas.py        # 该域的请求/响应 Pydantic 模型
```

- 路由文件仍放 `app/api/v1/routers/<ctx>.py`，由 `app/api/v1/router.py` 汇总；路由层只做参数校验、权限（`require`/`scope_owner_ids`）与组装，业务逻辑进模块 service。
- **models 不迁入 modules**：业务表模型留在 `app/db/models/`——`Base.metadata`、Alembic 迁移链、`init_models`、admin 接管都按 metadata 枚举全表，models 是数据层公共资产，迁出会拆散建表/迁移/接管的单一事实源。
- 跨域协作只允许两种方式：① 调用对方 service 的公开函数；② 读对方提供的只读投影（schemas / 查询函数）。**禁止**直查对方表。

## 2. 存量怎么办（绞杀者）

- 存量 `services/`、`repositories/`、`schemas/` 不主动搬迁；某域因功能改动必须触碰、且当次改动 ≥3 文件或 ≥2 层（service + repo/schema）时，顺带整域迁入 `modules/<ctx>/`——一次一个域、独立 commit。
- **样板已落地（B7-β，2026-12-05）**：`modules/work/`（`service.py` + `task_repo.py` + `schemas.py`）与 `shared/sync/`（`service.py` + `changelog_repo.py` + `conflict_repo.py` + `schemas.py`）即参照；存量未完域仍留原平铺目录，按「绞杀者」随功能触碰迁入。
- 迁移时同步：该域所有 `from app.services/repositories/schemas…` import、`scripts/` 引用与测试文件的 import。

## 3. 验证

- 迁移/新增模块后：`pytest` 全绿（当前基线 249 collected）；`git grep "from app.modules"` 核对外部 import 面。
- 契约不变：路由路径、响应包裹（`ApiResponse`）、错误码一律不动（ADR-012）。