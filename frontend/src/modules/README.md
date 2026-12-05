# frontend/src/modules/ · 模块化落位约定（ADR-018）

> B7-α 建立骨架，当前为空；按「绞杀者模式」在 M2 首个新域时启用。
> 背景：[ADR-002](../../../docs/10-ARCHITECTURE/ADR.md)（内部模块化，顶层不动）+ ADR-018（落地节奏修订）。

## 1. 新域落位

```
src/modules/<ctx>/
├── views/        # 该域的页面级组件（router/index.ts 动态导入指向这里）
├── components/   # 该域专属组件
├── stores/       # Pinia store
└── api/          # 该域接口封装（沿用 api/client.ts 的信封与离线拦截）
```

- 跨域复用件落 `src/shared/`：`ui`（通用组件）/ `utils` / `types` / `composables`。
- `@` 别名不变（`vite.config.ts` / `tsconfig.json` 不动）；域间引用统一 `@/modules/<ctx>/…`，禁止相对路径跨域互引。
- 导航/路由仍以 `config/nav.ts` 为单一事实源（ADR-015），新域接入时只改 `nav.ts` + `router` 的 ready 列表。

## 2. 存量怎么办（绞杀者）

- 现有 `views/ components/ stores/ api/ utils/ types/ composables/` 不重排（`@/…` 引用 300+ 处，收益在 M2 才显现）。
- 新域一律直接按 modules 结构落位；老域仅在因功能改动必须触碰时顺带迁入——一次一个域、独立 commit。

## 3. 验证

- 新域合入前后：`vue-tsc --noEmit` / `eslint .` / `vite build` 三件套 0 错。
- 契约不变：`types/api.ts` 信封层与现有 api 模块签名不动。
