# WorkAi 设计系统 v1

设计原则：立体科技感、空间疏朗、视觉层次分明；暗色为主视觉（白字高对比），亮色模式单独校准按钮 / 徽章 / 分段控件配色。

## 1. 色板（styles/tokens.css）

| Token | 暗色 | 亮色 | 用途 |
| --- | --- | --- | --- |
| --primary | #22d3ee | #0891b2 | 主色（电光青） |
| --primary-strong | #6366f1 | #4f46e5 | 渐变中段（靛） |
| --accent | #a78bfa | #7c3aed | 渐变尾段（紫） |
| --success / --warning / --danger | #34d399 / #fbbf24 / #fb7185 | #059669 / #d97706 / #e11d48 | 语义色 |
| --bg-base / --bg-elev | #05070f / #0b1020 | #eef2f9 / #f8fafc | 背景 |
| --text-primary | #ffffff | #0f172a | 正文 |

品牌渐变 `--grad-brand`：135deg 青 → 靛 → 紫，用于按钮、标题流光、导航激活条、AI 头像球。

状态五态语义：done=emerald / doing=cyan / todo=amber / blocked=rose / note=slate（`utils/logMeta.ts`）。

## 2. 玻璃拟态三级（styles/glass.css）

| 层级 | 用途 | blur / saturate | 背景 |
| --- | --- | --- | --- |
| glass-1 | 侧边栏 / 过滤条等衬板 | 12px / 160% | --glass-bg-1 |
| glass-2 | 内容卡片 | 20px / 170% | --glass-bg-2 + 顶部内高光 |
| glass-3 | 弹窗 / Toast 浮层 | 32px / 180% | --glass-bg-3 |

统一 1px 渐变描边（mask-composite 实现，不占布局）；`.glass-hover` 悬停抬升 4px + 霓虹外环。

## 3. 圆角 / 间距 / 版式

- 圆角：12 / 16 / 20 / 24 四级（--radius-sm…xl）
- 间距：8pt 体系（Tailwind 间距刻度）；卡片内边距 p-5 / p-6
- 内容最大宽 1440px；侧边栏 248px；窄屏（<900px）侧边栏转顶部横条
- 数字统一 `font-variant-numeric: tabular-nums`

## 4. 动效清单（styles/effects.css）

| 动效 | 参数 | 用途 |
| --- | --- | --- |
| aurora-drift-1/2/3 | 22s / 26s / 30s alternate | 背景三光斑漂移 |
| gradient-flow | 6s linear infinite | 标题渐变流光 |
| rise-in + stagger | 0.55s，逐项延迟 70ms（--i） | 卡片入场 |
| orb-breathe | 3.2s | Logo / AI 头像霓虹呼吸 |
| shimmer 扫光 | hover 0.5s | 主按钮 |
| cursor-blink | 1s steps(2) | AI 打字光标 |
| skeleton-sweep | 1.4s | 骨架屏 |

克制原则：单屏同时运动的元素 ≤ 4；prefers-reduced-motion 场景后续版本统一降级。

## 5. 组件视觉规范

- StatCard：数字 30px tabular-nums + 40px 微光图标底（grad-brand-soft）
- StatusBadge / log-orb：五态 tone 类（tone-emerald…tone-slate），color-mix 生成底与描边
- GlowButton：primary（渐变 + 扫光）/ ghost（field 底 + 内描边）/ danger；小尺寸 .btn-sm
- LogCard：hover 显隐操作按钮；done 标题删除线降权
- ChatBubble：assistant 带 glow-orb "AI" 头像；mock 回复附"本地规则分析"来源标注
- 主题切换：`html[data-theme]` + localStorage `workai-theme`；index.html 内联脚本防首屏闪烁

## 6. 文件地图

`frontend/src/styles/`：tokens.css（变量）→ glass.css（玻璃）→ effects.css（动效）→ index.css（基础 / 布局 / 组件类，Tailwind 入口）。
新增视觉能力优先扩展 tokens 变量，禁止在组件内硬编码色值。
