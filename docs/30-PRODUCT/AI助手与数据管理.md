# AI 助手与数据管理（Product · AI Assistant & Data Management）

> **对应需求 7、9**｜M4b（管理面与 AI v2）的契约细化文档。M4 的正式开工文档是 [权限矩阵.md](./权限矩阵.md)（五角色 / 权限点总表 / M 系列用例 / L 走查脚本），本文不重复角色口径，只回答 M4b 的六件事：**AI v2 怎么落、看板与批注怎么聚合、备份恢复怎么安全、危险区边界在哪、个人中心与退出怎么收口、0009 迁移建什么**。
> 上游：[MILESTONES §六](../20-PLANNING/MILESTONES.md) / [SECURITY §二～§四](../10-ARCHITECTURE/SECURITY.md) / [FEATURE-MATRIX §五](../20-PLANNING/FEATURE-MATRIX.md) / [知识库与度量.md](./知识库与度量.md)（documents / experience 表契约）/ [iterations/M4.md](../iterations/M4.md)（M4b 开工裁决）
> 口径与代码冲突时以代码为准，并当场修订本文（`docs/README.md` 的规则）。

## 一、M4b 要解决的问题（每条均可复现）

| # | 问题 | 证据 |
| --- | --- | --- |
| 1 | **AI 吃的是 legacy 数据源**：`/ai/chat` 用 `repo.get_recent_logs(50)`、`/ai/briefing` 用 `get_open_logs()`、`/ai/report` 用 `repo.list_logs`，与 M1 起的 `/tasks` + `/overview` 口径分叉 | [ai.py L22-50](../../backend/app/api/v1/routers/ai.py)；M3 只改造了报告生成路径（`/reports/generate`） |
| 2 | **无对话持久化**：每次提问都是单轮无状态，上下文只靠实时拼 50 条日志 | [schemas/chat.py](../../backend/app/schemas/chat.py) 仅 `query → reply` |
| 3 | **非流式**：`/ai/chat` 整段返回，长回答前端只能转圈等 | 同上 |
| 4 | **无工具调用、无 RAG**：`ai_service.py` 只有 mock/model 双源的文本函数，模型不能读库也不能提议动作 | [ai_service.py](../../backend/app/services/ai_service.py) 全文 |
| 5 | **看板与周报批注无载体**：report 生成物不落库（回放式）；`reviews` 状态只有 `draft|final`，没有「提交给组长」的语义与批注表；09:30 / 18:30 预警无调度机制 | [reviews.py](../../backend/app/api/v1/routers/reviews.py)、[review.py L32](../../backend/app/db/models/review.py) |
| 6 | **数据管理缺位**：`/system/data` 仍是 M4 占位页；备份只能手工拷文件（TD-24，WAL 三件套坑）；危险区三操作无路由（M-11 skip） | [nav.ts L196-207](../../frontend/src/config/nav.ts)；SYSTEM.md 台账 TD-24 |
| 7 | **个人中心 / 退出 / 设置未收口**：`/me`、`/logout` 占位；设置中心缺 AI provider 掩码与提醒时段；M-12 只锁了后端语义，IndexedDB 侧待 L-11 | [nav.ts L216-257](../../frontend/src/config/nav.ts)；权限矩阵 §九 |

## 二、范围裁决（P0 最小可用，P1/P2 明确后置）

| 域 | P0（M4b 必交） | P1（视余量） | 不做（登记去向） |
| --- | --- | --- | --- |
| AI v2 | SSE 流式（mock 源可跑）+ 对话历史持久化 + 五工具两段式确认 + FTS5 RAG + 引用展示 | 多模型切换与用量提示（FEATURE-MATRIX P2） | 向量 RAG / embedding 外网依赖（M5/M6） |
| 看板 / 批注 | 组内今日概览（完成率/逾期/专注/最后活动）+ 周报提交 + 批注流 + 09:30/18:30 作业 | 负载不均衡提示 | 组内贡献榜（M6）、团队月报合并（P2） |
| 数据管理 | 备份 + 快照列表 + 恢复 pending + JSON 导出导入 + 存储占用 + 危险区三操作 + 组管理 + 审计查看 | CSV 导出（一期只导出不导入） | 选择性迁移 / 跨设备对照（P2） |
| 个人中心 | `/me` 翻真（档案 / 偏好 / 成就与用量）+ `/logout` 翻真 + 设置补齐（provider 掩码、提醒时段） | 密文存储开关（M5） | 插件与 Webhook（P2） |

## 三、表契约（0009 迁移一次建齐）

> 迁移链现状 head = `0008_growth_domain`，M4b 下一个号 **0009**。三张新表 + `reviews` 扩两列；`downgrade` 对称（删表 + `batch_alter_table` 删列），`test_migrations.py` 补 0009 专属锚点。

### 3.1 `conversations`（对话，继承 Baseline）

```text
conversations
  id              INTEGER PK
  owner_id        FK users.id SET NULL, index          -- Baseline
  title           VARCHAR(200) NOT NULL DEFAULT '新对话' -- 首条用户消息截断 30 字自动命名，可改
  last_message_at DATETIME NULL, index                  -- 列表排序键（updated_at 会被改名等操作扰动）
  deleted_at / version / ext / created_at / updated_at  -- Baseline 口径
```

- 会话删除 = **软删**；软删会话的消息保留（随会话查询不可见，物理清理属保留策略，见 §十三）。

### 3.2 `assistant_messages`（消息 + 工具调用状态，仅 TimestampMixin）

```text
assistant_messages
  id              INTEGER PK
  conversation_id FK conversations.id CASCADE, index
  owner_id        FK users.id SET NULL, index           -- 冗余：scope 校验免 join
  role            VARCHAR(16) NOT NULL                  -- user / assistant
  content         TEXT NOT NULL DEFAULT ''              -- 流式增量在 done 时聚合落库，不逐 token 写
  source          VARCHAR(10) NULL                      -- assistant 行：model / mock
  usage           JSON NULL                             -- assistant 行：{prompt_tokens, completion_tokens}（有则存）
  refs            JSON NULL                             -- RAG 引用 [{type, id, title, score}]（§4.4）
  tool_call_id    VARCHAR(36) NULL, index UNIQUE        -- 工具调用 uuid4（confirm/reject 的定位键）
  tool_name       VARCHAR(40) NULL                      -- 五工具名（§4.3）
  tool_args       JSON NULL                             -- 提议参数（前端确认卡渲染的**唯一来源**）
  tool_status     VARCHAR(16) NULL                      -- NULL 无工具 / proposed / executed / rejected / expired
  tool_result     JSON NULL                             -- 执行结果或拒绝原因（脱敏）
  created_at / updated_at                               -- 不进 Baseline：无软删/版本语义
```

- `role='assistant'` 且 `tool_status='proposed'` 即为「等待确认」的工具提议；`confirm` 用 `UPDATE ... WHERE tool_call_id=? AND tool_status='proposed'` 做 CAS，重复确认返回既有结果（幂等）。
- 一期**一条助手回复最多提议一个工具**（多工具提议留 P1，前端确认卡一次只处理一个）。

### 3.3 `report_comments`（周报批注，继承 Baseline）

```text
report_comments
  id         INTEGER PK
  review_id  FK reviews.id CASCADE, index
  owner_id   FK users.id SET NULL, index     -- Baseline：批注作者
  body       TEXT NOT NULL                   -- 纯文本（Markdown 不渲染，防注入）
  deleted_at / version / ext / created_at / updated_at
```

- 一期**线性批注流**（按 id 升序），不做楼中楼 / @提醒。

### 3.4 `reviews` 扩两列（状态机见 §5.2）

```text
ALTER TABLE reviews ADD COLUMN submitted_at DATETIME NULL;
-- status 枚举扩为 draft | final | submitted | reviewed —— 走**应用层校验**，不建 DB CHECK
-- （SQLite 改 CHECK 需整表重建，收益不抵成本；口径以服务层常量 REVIEW_STATUSES 为准）
```

### 3.5 数据纪律

1. **三张新表不进 sync、不写 change_log**（D-28）：对话/批注是纯在线数据，离线价值低、合并成本高；与 `documents` 的差异是连变更流留痕也不做（无同步消费方，防闲聊把 `change_log` 撑爆）。
2. `report_comments` 随 `reviews` 生灭（CASCADE）；批注**不**改动 `reviews.version`，避免批注与正文版本互相干扰。
3. 0009 只加表加列，不动既有列类型；真库升级照 M3 口径：备份 → `--sql` 预览 → `upgrade head`。

## 四、AI v2 契约

### 4.1 端点总表（全部挂 `ai:use` 起手，工具执行再叠加业务权限点）

| 方法 / 路径 | 用途 | 批次 |
| --- | --- | --- |
| `POST /assistant/chat/stream` | SSE 流式对话（新会话可省略 `conversation_id`） | A |
| `GET /assistant/conversations` | 会话列表（游标分页，按 `last_message_at` 倒序） | A |
| `POST /assistant/conversations` | 新建会话（可空标题） | A |
| `GET /assistant/conversations/{id}` | 会话详情 + 消息分页（`cursor` 向旧翻） | A |
| `PATCH /assistant/conversations/{id}` | 改名 | A |
| `DELETE /assistant/conversations/{id}` | 软删会话 | A |
| `POST /assistant/tool-calls/{tool_call_id}/confirm` | 确认并执行工具（幂等） | A |
| `POST /assistant/tool-calls/{tool_call_id}/reject` | 拒绝工具（记审计） | A |
| `POST /ai/chat`（存量） | **保留兼容一个版本**：内部切新装配，非流式整段返回 | A |
| `GET /ai/briefing` `POST /ai/suggest` `POST /ai/report`（存量） | 数据源切新口径（`/tasks` + `/overview`），响应结构不变 | A |

- 所有会话级操作都做 `owner_id == 当前用户` 校验（工具与 RAG 同纪律：**一期只操作本人数据**，D-30）；越权直访 403 + denied 审计（复用 `deny()`）。
- `/ai/*` 存量路由的数据源切换在 A 批完成；legacy `/logs` 读方清零后再评估 TD-32（§十三）。

### 4.2 SSE 事件协议（D-29）

- 请求：`POST /assistant/chat/stream`，body `{conversation_id?: int, query: string(1-4000), use_rag?: bool=true}`；响应 `text/event-stream`。
- **EventSource 只支持 GET 不能带 body**，故前端用 `fetch` + `ReadableStream` 解析（不发 EventSource）。
- 事件序列（`data` 均为单行 JSON）：

```text
meta      {conversation_id, message_id, source: "model"|"mock"}   -- 首帧，新会话在此拿到 id
delta     {text}                                                   -- 增量文本，可多次
tool_call {tool_call_id, name, args}                               -- 完整参数（前端不自行拼接）
done      {message_id, conversation_id, usage?}                    -- 终帧，聚合文本已落库
error     {code, message}                                          -- 流内业务错误（如模型超时降级失败）
```

- 心跳：每 15s 发 `: ping` 注释行（防代理/keepalive 掐断；M5 nginx 需 `proxy_buffering off`，登记）。
- 断流：客户端 `AbortController` 中断；服务端停止生成并把**已产出的部分文本**落库（`done` 不补发）。前端重连一次后降级为整段回复；**不做服务端事件重放**（一期）。
- mock 源同样分块流式（打字机，20-40ms/块），保证无 key 环境冒烟可跑。

### 4.3 工具调用两段式（D-30）

```text
LLM 提议 → 入库 proposed ──前端确认卡（args 回显）──┬─ confirm → 执行 → executed（返 result）
                                                   ├─ reject  → rejected
                                                   └─ 24h 未处理 → expired（惰性判定，不跑定时器）
```

| 工具 | 作用 | 参数（schema 校验） | 业务权限点 | 执行入口（既有 service） |
| --- | --- | --- | --- | --- |
| `create_task` | 建任务 | `title`（必填）、`work_date?`、`priority?`、`project?`、`due_date?` | `task:write` | `task_service.create`（走同一校验与桥接） |
| `update_task_status` | 改任务状态 | `task_id`（必填）、`status` ∈ done/doing/todo/blocked | `task:write` | `task_service` 状态流转 |
| `write_review_draft` | 写复盘草稿 | `date?`（默认今日）、`sections?`（四栏白名单键） | `review:write` | `growth.service`（按 `owner+kind+period_start` 幂等） |
| `archive_material` | 归档资料 | `material_id`（必填） | `material:*` | `info.service` 状态流转 |
| `query_stats` | 查统计 | `period` ∈ today/week | `task:read`（只读） | `overview` / `metrics_service` 聚合 |

- **安全边界**：一期工具只操作**本人**数据（AI 不做组长批量指派）；执行前服务层二次校验 schema + 权限 + 业务规则，失败落 `tool_result={denied_reason}` 且 `audit(result='denied')`。
- **审计**：propose / confirm / reject / execute 每次一行 `audit_logs(action='ai.tool.<name>')`，`target_type='tool_call'`、`target_id=tool_call_id`，detail 记阶段与参数摘要（脱敏，不含消息正文）。「AI 写操作 100% 留痕」的验收断言即查这组 action。
- **幂等**：confirm 的 CAS 只允许 `proposed → executed` 一次；网络重试拿到既有 `tool_result` 原样返回。
- **频控（TD-43 已销，2026-12-13）**：滚动窗口，账本 = `assistant_messages`（不新建限流表）——propose 每**会话**上限（默认 20 次/60min，超额降级普通对话并在正文提示，审计 `ai.tool.rate_limited` denied，target=conversation）；confirm 每**用户**执行上限（默认 10 次/60min，超额 429 `TOOL_RATE_LIMITED`，工具保持 proposed 可稍后重试，审计 `ai.tool.<name>` denied）。幂等重放 / expired / rejected 不占执行额度；三键配置 `AI_TOOL_PROPOSE_LIMIT` / `AI_TOOL_EXECUTE_LIMIT` / `AI_TOOL_RATE_WINDOW_MIN`（limit≤0 或窗口≤0 关闭对应频控）；并发口径：计数与 CAS 同事务、SQLite 写串行，极端并发最多多执行 1 次。

### 4.4 RAG（D-31，一期只用 FTS5）

- 检索源：`search_index` 中 **`document`（本人全部 + 他人已发布）** 与 **`experience`（本人）**；bm25 排序取 **top-8**。
- 拼装：命中片段截断后注入 system 上下文（总量 ≤ 2000 字），`refs` 随 `done` 帧回传（`{type, id, title, score}`），前端渲染引用角标与「查看原文」链接。
- **不引向量库 / embedding**（本地优先、零外网），向量 RAG 排 M5/M6；检索为空时照常回答并明示「未命中知识库」。
- 隐私边界：他人 `private` 文档与未发布文档**永不进检索**；`published` 文档本身匿名可读（M3-D 短链口径），进检索不扩大可见面。

### 4.5 双源与降级

- model / mock 双源保留：无 key、调用失败、超时（>60s）→ 降级 mock 并在 `meta.source`/`done` 明示；流内不可切换（已开始输出不重来）。
- 离线语义：对话与批注是**在线写**（同 documents 纪律）——离线时输入框置灰并明示「需要联网」，不静默入队。

## 五、组长 / BOSS 看板与周报批注

### 5.1 看板聚合 `GET /insights/members/today`（D：不另立聚合 SQL）

| 项 | 口径 |
| --- | --- |
| 权限 | `insight:view(group)`（leader）→ 组范围；`insight:view(all)`（boss/admin/super_admin）→ 全员；member 403 + denied |
| 范围 | `scope_owner_ids(user)` 直接复用（权限矩阵 §2.2 唯一实现），不写第二条过滤逻辑 |
| 字段 | 每成员一行：`user_id / username / display_name / role / done_today`（复用 `/overview` 的 `done_between` 谓词：`COALESCE(completed_at, updated_at)` 落在今日 UTC 半开区间）/ `open_overdue`（复用 `open_until` 欠账口径：未完结且 `work_date < 今日`，不以 `due_date` 判）/ `focus_min_today`（复用 `focus_on`：当日 `SUM(tasks.spent_min)`，不聚合 `time_entries`）/ `last_activity_at`（本人在 `tasks` 表的 `MAX(updated_at)`）/ `review_submitted_today`（今日 `daily` 复盘 `status ∈ final/submitted/reviewed`，定稿即算已写） |
| 空态 | 无组可依时返回空列表 + `meta.note='no_group'`（不 500，不退化成全员） |

- 前端 `/insights` 新页（nav 增设 `roles` 字段按权限点过滤可见性）：leader 见组内卡片列表，boss/admin 见全员；数字点进去落到成员任务列表（`task:read(group)` 拦截）。

### 5.2 周报提交与批注（D-33）

```text
draft → final → submit(submitted) → 首条批注自动 reviewed
                  ↑ 仅 kind ∈ weekly/monthly；submit 前须 final；提交强制 visibility='team'
撤回：一期不支持「撤回为 draft」；撤稿 = 软删复盘（批注随之不可见，CASCADE 不物理删）
```

| 路由 | 权限 | 说明 |
| --- | --- | --- |
| `POST /reviews/{id}/submit` | 作者 `review:write` | 校验 kind / status=final / visibility；写 `submitted_at`；通知组长（`notifications`） |
| `GET /reviews/{id}/comments` | 作者本人 + `report:review(group)`(组内) + `report:read(all)` | 正文可见前提：`visibility='team'`（M-06 private 规则不破） |
| `POST /reviews/{id}/comments` | `report:review(group)` 且目标作者在 scope | 落批注 + 通知作者；首条批注把状态置 `reviewed` |
| `PATCH /reviews/{id}/status` | `report:review(group)` | 仅允许 `submitted → reviewed`（幂等） |

- sync 交互：`reviews` 已进 sync（D-24）；状态机字段走同一服务层，sync patch 不允许改 `submitted_at`（白名单排除）。

### 5.3 每日作业（D-34：keeper 扩展，不引 APScheduler）

- 机制：扩展 [template_runner.py](../../backend/app/services/template_runner.py) 的 keeper 协程为**每日定点作业**（本地日界，`clock.py` 换算）；启动钩子补跑当日漏跑；`app_settings['job_done:<name>:<YYYY-MM-DD>']` 幂等标记（同日同名只发一次）。
- 作业：`overdue_alerts`（09:30：成员有逾期任务 → 通知本人 + 组长摘要）、`review_reminder`（18:30：今日未写复盘名单 → 通知本人 + 组长汇总）。
- 手动兜底：新增 `backend/scripts/run_job.py --name overdue_alerts|review_reminder [--date]`，与 keeper 共用同一服务函数（L-03 / L-04 走查用）。
- 一键提醒（L-04）：`POST /notifications/send`（`notify:send(group)`，body `{user_id, message}`，scope 校验）——只发站内信，不弹窗、不外发。
- 阈值（2026-12-09 拍板，实施时与 `/overview` 谓词对齐）：逾期 = 未完结且 `work_date < 今日`（欠账口径，同 `open_until`）；「无进展」= 连续 **2 个工作日**无任务更新（按 `last_activity_at` 判，可调）；「今日未写复盘」= 无 `daily` 复盘或 `status ∈ draft`。

## 六、数据管理与危险区

### 6.1 备份（TD-24 销账）

- `POST /admin/backup`（`backup:*`）：**SQLite Backup API**（非拷文件）→ `data/backups/workai-<YYYYMMDD-HHMMSS>.db`，同时写 `.sha256.json` 清单（`sha256 / size / app_version / alembic_head / created_at`）；审计 `backup.create`。
- 保留策略：最近 **14** 份，超限自动清理最旧（审计 `backup.prune`，detail 记被删文件名）。阈值常量落配置，不写死。
- `GET /admin/backups`：快照列表（名称 / 大小 / 时间 / 版本锚点），按时间倒序。

### 6.2 恢复（D-32：pending 两段式，不做在线热替换）

1. `POST /admin/backups/{name}/restore`：文件名白名单正则 → 校验 sha256 → 副本 `quick_check` → `alembic_head` 不高于当前代码 head；全部通过后写 `data/worklog_data.db.restore-pending` + 同名 `.meta.json`，响应 `{pending:true, restart_required:true}`，审计 `backup.restore`。
2. 重启后启动钩子应用：先把当前库自动备份为 `pre-restore-<ts>.db` → 停 WAL 连接 → 三件套替换（db / -wal / -shm 全清）→ 删除 pending → 审计 `backup.restore.applied`（detail 记源备份名与行数摘要）。
3. 应用失败自动回退 `pre-restore-<ts>.db` 并记 `result='error'` 审计；pending 文件保留供人工排查（错误信息写 `.meta.json`）。
4. 恢复演练（M-10）断言：备份 → restore pending → 重启模拟 → 行数一致 + 两条审计齐备。

### 6.3 导出 / 导入（一期：JSON 双向，CSV 只出）

- `POST /admin/export`：body `{format:'json'|'csv', tables?: [...]}`；JSON 为流式下载 `{schema_version, app_version, exported_at, tables:{...}}`（白名单实体：tasks / projects / captures / materials / events / reviews / documents / experience）；CSV 一次导一表（`?table=tasks`），**不支持导入**。
- `POST /admin/import`：仅接受本系统导出的 JSON；校验 `schema_version` → 单事务按 id merge（已存在 id 默认跳过并在报告里列出，`overwrite=true` 才覆盖）→ owner 不存在时归导入者 → 审计 `data.import`（detail 记各表 applied/skipped）。
- 导入**不触发** change_log 之外的副作用：search 索引走服务层钩子重建（`POST /search/reindex` 兜底）。

### 6.4 存储占用 `GET /admin/storage`

- 库大小（`page_count * page_size`）、各表行数 Top-N、备份目录总大小与份数；只读，不扫描文件系统（`file_nodes` 行数直接 COUNT）。

### 6.5 危险区（M-11 由 skip 转真，仅 super_admin）

| 路由 | 语义 | 二次确认 | 审计 |
| --- | --- | --- | --- |
| `POST /admin/db/reset` | 清空业务表；**保留** `users / refresh_tokens / audit_logs / app_settings`；前置「当日备份成功」硬检查 | body `confirm` 必须精确等于本人 `username` | `db.reset`，detail 记各表删除行数摘要 |
| `POST /admin/secret/rotate` | 生成新 JWT secret 写 `app_settings['auth.jwt_secret']`（encode/decode 单一入口 `get_jwt_secret()` 优先读它），并撤销全部 refresh token | 同上 | `secret.rotate` |
| `POST /admin/registration/toggle` | 写 `app_settings['auth.registration_enabled']`（默认 false） | 同上 | `registration.toggle` |

- admin 调用以上任一 → 403 + denied（M-11 双向断言）；`db:reset` 的「业务表」清单在服务层常量维护，迁移新增表必须同步登记（防漏清）。
- 已知边界：`db:reset` 不清桌面桥 `userData/file-roots.json` 副本（执行层真源在主进程，D-15）——重启后桥会显示 stale 根，登记为已知边界（§十三）。

### 6.6 组管理 / 审计查看（M4b-D 管理面）

- 组管理（`group:manage`）：`GET /admin/groups`、`POST /admin/groups`、`PATCH /admin/groups/{id}`、`PUT /admin/groups/{id}/members`（建组顺序按权限矩阵 §8.2 无环约定：先 `leader_id=NULL` 建组 → 再互绑）。
- 审计查看（`audit:read`）：`GET /admin/audit`（过滤 `action / actor / result / from / to`，游标分页，`detail` 已脱敏原样返回）。

## 七、个人中心 / 退出 / 设置补齐

| 项 | 契约 | 负责人批次 |
| --- | --- | --- |
| 档案 | `GET /me/profile`（username 不可改；display_name / email / phone / job_title / avatar / role / primary_group 可读）、`PATCH /me/profile`（仅自助字段白名单） | E |
| 偏好 | 写 `users.ext` JSON（默认首屏 / 卡片排序 / 提醒时间；不与全局 `app_settings` 混用，防单机 KV 语义在被多人共享时失控） | E |
| 成就与用量 | 复用 `/ranking`（评分卡）+ `/kb/stats/summary`（计数卡）+ 本人行数切片；不新造聚合 | E |
| 退出 | `POST /auth/logout`（撤当前 refresh）+ 前端清 token 与路由守卫；**IndexedDB / SQLite 零清理**（M-12 后端已锁，L-11 前端侧真跑） | E |
| AI provider | `GET /settings/ai` → `{configured, base_url, model, key_masked}`（真值来自 `.env`，**网页不写 key**，D-18 精神）；无 PATCH 路由 | E |
| 提醒时段 | `GET/PUT /settings/notify`（`overdue_at` 默认 "09:30"、`review_reminder_at` 默认 "18:30"；`settings:*`，写审计） | E |
| 主题等纯前端偏好 | localStorage，不落后端 | E |

## 八、权限与审计映射（验收对照用）

| 端点组 | 权限点 | 审计 action（成功 / 拒绝） |
| --- | --- | --- |
| `/assistant/*`、`/ai/*` | `ai:use`；工具执行叠加业务点（§4.3 表） | `ai.tool.<name>`（ok/denied，含阶段）、`ai.tool.rate_limited`（denied，TD-43 频控） |
| `/insights/members/today` | `insight:view(group)` 或 `insight:view(all)` | 拒绝走 `deny()` → denied |
| `/reviews/{id}/submit|comments|status` | `report:submit` / `report:review(group)` / `report:read(all)` | `report.submit`、`report.comment`、`report.review` |
| `/admin/backup*`、`/admin/export|import|storage` | `backup:*` | `backup.create`、`backup.prune`、`backup.restore`、`backup.restore.applied`、`data.import` |
| `/admin/db/reset`、`/admin/secret/rotate`、`/admin/registration/toggle` | `db:reset` / `secret:rotate` / `registration:toggle`（仅 super_admin） | 同名 action（ok/denied） |
| `/admin/groups*`、`/admin/audit` | `group:manage` / `audit:read` | 拒绝走 `deny()` |
| `/me/*`、`/settings/ai|notify` | 登录即可（`/settings/*` 需 `settings:*`） | `profile.update`、`settings.notify` |

## 九、页面接入与导航翻真

| 页面 | 变化 | 冒烟锚点 |
| --- | --- | --- |
| `/assistant` | 流式渲染（fetch ReadableStream）+ 会话侧栏 + 工具确认卡（参数回显/确认/拒绝）+ RAG 引用角标 + 离线置灰 | §18：mock 流式 done、propose→confirm 执行 + `audit_logs` 断言、reject 留痕、RAG refs 结构 |
| `/insights`（新页） | 组长/BOSS 看板（nav 增设 `roles` 字段按权限过滤，member 不可见） | §19：组范围过滤、跨组不出现、`review_submitted_today` 与提交事实一致 |
| `/reports` | 增加「提交给组长」与批注区（submitted/reviewed 徽章） | §19：提交→批注→状态 reviewed 回环 |
| `/system/data` | 翻真：备份/快照/恢复（pending 提示重启）、导出导入、存储占用、危险区（super_admin tab）、组管理、审计查看 | §20：备份→restore pending、危险区 400/200 双向、`db:reset` 保留表行数不变、导入 merge 报告 |
| `/me`、`/logout` | 翻真（nav `ready:true`）；退出保留本地数据有明示 | §20：logout 前后 IndexedDB/行数对比 |
| `/settings` | 增加 AI provider 掩码卡 + 提醒时段 | §20：掩码不回显真 key、时段保存回读一致 |

## 十、验收口径（与 MILESTONES 四条对齐）

```
命令                                             预期
quality_gate.py --release                        ✅ 10/10 退出码 0（M4 收工）
pytest（全量）                                   ✅ M4b 域新增 ≥40 例；M-10 / M-11 由 skip 转真
smoke_api.py（生产实例）                          ✅ 新增 §18～§20（AI SSE mock / 工具两段式 + 审计 / 看板 scope / 备份 pending / 危险区 / 导入导出）
run_job.py --name overdue_alerts|review_reminder ✅ 幂等标记生效，重跑不重复发
L-00～L-12（权限矩阵 §六）                        ✅ 真实 HTTP + 浏览器，记录回写 iterations/M4.md
vue-tsc --noEmit / eslint / vite build           ✅ 全绿
```

- ① 五角色权限矩阵全绿 = M4a 13 条 + M4b 点亮 M-10 / M-11 + L 走查；② 恢复演练一次 = §6.2；③ AI 写操作 100% 留痕 = §4.3 审计断言；④ 退出登录不清本地库 = M-12 + L-11。

## 十一、口径决策（D-28～D-34）

| # | 决策 | 理由 |
| --- | --- | --- |
| D-28 | 对话 / 消息 / 批注**不进 sync、不写 change_log** | 在线数据，离线合并成本 > 收益；无同步消费方，防 `change_log` 被闲聊撑爆（与 documents 的差异在此明示） |
| D-29 | SSE 用 `POST` + `fetch` ReadableStream（非 EventSource）；事件 `meta/delta/tool_call/done/error` + 15s 心跳；断线重连一次后降级整段，不做服务端重放 | EventSource 不支持 body；一期复杂度与收益权衡 |
| D-30 | 工具调用两段式 + 一期只操作**本人**数据 + confirm CAS 幂等 + 每次审计 | 「写操作需确认且全留痕」的落地形态；scope 收窄防 AI 越权批量操作 |
| D-31 | RAG 一期只用 FTS5（documents 本人+已发布、experience 本人，top-8，引用回传） | 零外网/本地优先底线；向量库排 M5/M6 |
| D-32 | 备份 = Backup API + sha256 清单；恢复 = pending 文件 + 重启应用；保留 14 份 | WAL 三件套坑（TD-24）+ 在线热替换风险不可控 |
| D-33 | 周报提交复用 `reviews`（扩状态机）+ `report_comments`；submit 强制 `final` + `visibility='team'`；批注线性 | report 生成物不落库，复用已有周期真源；private 边界不破 |
| D-34 | 每日作业用 keeper 扩展 + `app_settings` 幂等标记 + `run_job.py` 手动兜底 | 不引 APScheduler（零新依赖）；与 M1 TD-28 的 keeper 先例一致 |

## 十二、本轮明确不做（防范围膨胀）

- 向量 RAG / embedding / 外网检索；多模型切换与用量计费。
- 对话保留策略与自动清理（仅手动删会话）；工具调用限流已于 TD-43（2026-12-13）落地。
- 楼中楼批注、@提醒、批注消息推送。
- 看板贡献榜（M6）、负载不均衡提示（P1 视余量）、团队月报合并（P2）。
- SSE 服务端事件重放；恢复的在线热切换；CSV 导入。
- 网页写 AI provider key（只读掩码）；TD-36 标签双轨治理（顺延 M5）。

## 十三、技术债登记

**M4b 处置（与 [iterations/M4.md §七](../iterations/M4.md) 一致）**：

| TD | 处置 |
| --- | --- |
| TD-24 备份只能手工复制 | **M4b-D 销账**（§6.1/§6.2） |
| TD-21 `sync_devices` 无写入方 | 维持（M5 设备清单） |
| TD-32 legacy `/logs` 退役 | AI 读方清零后评估，视余量入 D 或 F 前小批，不阻塞 v1.0.0 |
| TD-34 | 维持（M5 设备清单） |
| TD-36 标签双轨 | **已销（2026-12-13）**：material/document/experience 并轨关联表（迁移 0013），见 SYSTEM.md TD-36 |
| TD-38/39/40 | 维持（TD-39 与 M5 nginx 一起处理） |

**预计新登（编号在 SYSTEM.md 依次分配，实施时显式登记）**：

1. 对话消息无保留策略（一期仅手动删会话，膨胀靠分页兜底）。
2. SSE 反代缓冲：M5 nginx 必须 `proxy_buffering off`（否则流式退化为整段）。
3. 工具调用无频控（防刷/防误触发；P1 加限流）——**TD-43 已销（2026-12-13）**：每会话 propose / 每用户 confirm 滚动窗口，见 §4.3 频控条。
4. `secret:rotate` 的 override 存 `app_settings`，随库备份即含密钥（内网可接受；M5 密文存储评估）。
5. `db:reset` 不清桌面桥 `file-roots.json` 副本（重启后根显示 stale）。——**TD-45 已销（2026-12-13）**：reset 成功后桌面端逐根移除（含扫描缓存）+ FilesView「副本缺失」badge。

**台账补录提醒**：SYSTEM.md 技术债表当前止于 TD-37，M3 登记的 TD-38～TD-40（见 [知识库与度量.md §十四](./知识库与度量.md)）尚未回录——M4b-F 收尾时一并补登，再分配新编号。

## 十四、变更记录

| 日期 | 变更 | 依据 |
| --- | --- | --- |
| 2026-12-09 | 建立本文（M4b 开工）：0009 三表 + reviews 扩两列（`submitted_at` 物理、`status` 应用层）的契约 + SSE/工具调用/RAG + 看板批注与作业 + 备份恢复 pending + 危险区 + 个人中心 + D-28～D-34 | MILESTONES §六、权限矩阵、FEATURE-MATRIX §五、iterations/M4.md |
| 2026-12-09 | §5.1/§5.3 口径与代码对齐：逾期按 `work_date < 今日`（`open_until` 欠账口径）、专注按 `spent_min`（`focus_on`）、任务完成按 `COALESCE(completed_at, updated_at)`（`done_between`）——不另立聚合 SQL | M4.md「复用 /overview 同谓词」红线 |
| 2026-12-09 | **M4b-D 交付**：§六 全部落地（Backup API + sha256 清单 / pending 两段式恢复 + 启动钩子 / 八表导出导入 / storage / 危险区三路由 / 组管理 / 审计查看）+ `/system/data` 翻真（nav `ready:true` + `roles:['admin','super_admin']`，管理写动作前端 `__noQueue`）；实现细化：备份文件名 `workai-<ts>[-seq].db`（同秒追号）、恢复版本校验「前导数字不高于代码 head、缺 alembic_version 放行」、导入白名单八表且 owner 缺失归导入者、`db:reset` 逆拓扑序删表 + 清 search_index；M-10/M-11 由 skip 转真（全量356 passed / 3 skipped） | MILESTONES §六、§六 契约 |
| 2026-12-09 | **M4b-E 交付**：§七 全部落地——0010 `users.ext`（JSON，幂等迁移）+ `/me/profile`（白名单 extra=forbid，审计 `profile.update`）/`/me/preferences`（三键 users.ext，登录令牌带 preferences 直达默认首屏，白名单不含 /insights）/`/me/usage`（8 表本人行数切片）+ `/settings/ai`（`settings:read`，掩码只露尾 4 位）+ `/settings/notify`（GET `settings:read` / PUT `settings:*`，审计 `settings.notify`）；`jobs.run_due` 改读 `app_settings['notify.schedule']`（notify_schedule 单一真源，删 JOB_SCHEDULE 常量副本）；前端 MeView 三卡 + SettingsView 两卡 + `/me` 翻真 + `/logout` 翻真（action 派发 + LOGOUT_HINT 确认明示）；实现细化：`user_prefs.normalize` 收敛三键、偏好 PUT 合并保留 ext 其他键、`notify_schedule.normalize` 非法回落默认、`/settings/notify` 非法时刻 422（clock.HHMM_PATTERN 共用）；闸门 362 passed / 3 skipped + ruff + vue-tsc + eslint + build 全绿 | MILESTONES §六、§七 契约、§18～§20 |
| 2026-12-13 | TD-43 落地回写：§4.3 增频控口径（每会话 propose / 每用户 confirm 滚动窗口、429 `TOOL_RATE_LIMITED`、`ai.tool.rate_limited` 审计、三键配置≤0 可关）；§八 审计映射补 rate_limited；§十二/§十三 登记项销账 | `backend/app/modules/assistant/service.py`、`backend/app/core/config.py`、`backend/tests/test_assistant_rate_limit.py` |
| 2026-12-13 | TD-45 落地回写：`db:reset` 成功后桌面端逐根 `roots:remove` 清 `file-roots.json`（扫描缓存随根删除；Web/APP no-op）+ `/files` 对「副本缺失」根加中性 badge；§十二/§十三 登记项销账 | `frontend/src/views/DataManageView.vue`、`frontend/src/views/FilesView.vue`、`desktop/lib/bridge.cjs` |