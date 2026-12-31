# 权限、安全与隐私（Architecture · Security）

> 对应需求 9（五类账户与组长视角）与需求 14（安全红线）。
> 原则版本见 [PRINCIPLES.md §二](../00-CHARTER/PRINCIPLES.md)；本文是**可实现的权限模型与安全设计**。
> 现状（M4 已交付，2026-12-09）：双形态已落地——`AUTH_ENABLED=false` 维持单机 local 虚拟用户（`is_virtual=True` / `role=super_admin`）；`true` 时 JWT + refresh 轮换 + 五角色权限点全量生效（0006 三列 + 0010 `users.ext`）。表结构与判定逻辑自第一天按本文设计（ADR-007），`get_current_user_id()` 签名未变（请求级 ContextVar 承载身份，ADR-007 兑现）。

## 一、三层模型：平台角色 × 数据范围 × 权限点

```
permission = "<domain>:<action>"      例：task:read / kb:publish / backup:restore / member:read
data_scope ∈ { self, group, all }     决定同一条查询能看到谁的 owner_id 集合
```

- 权限点决定「能不能做这个动作」；
- 数据范围决定「能看到谁的数据」；
- 两者**正交**，不允许用角色名在业务代码里做 `if role == "leader"` 分支（必须走 `depends("task:read")` + `scope_filter()`）。

## 二、五类账户矩阵（需求 9）

| 角色 | 数据范围 | 代表权限点 | 明确不能做 |
| --- | --- | --- | --- |
| `member` 普通用户 | self | `task:*` `material:*` `capture:*` `kb:write` `review:write` `report:submit` `outcome:read` `ai:use` | 看他人数据、改组织、改系统配置 |
| `leader` 组长 | group | member 的全部 + `member:read(group)` `task:read(group)` `task:assign(group)` `report:review(group)` `kb:read(group)` `insight:view(group)` `notify:send(group)` | 跨组访问、删库、角色分配、AI 全局配置 |
| `boss` BOSS | all（只读为主） | `*:read(all)` `ranking:view` `ops:dashboard` `report:read(all)` `kb:read(published)` `insight:view(all)` | 编辑他人任务、任何系统写操作、**任何 private 复盘正文**（隐私优先，读事实用 `review:read(fact)`） |
| `admin` | all（管理面） | `user:manage` `group:manage` `role:assign` `backup:*` `settings:*` `audit:read` `rule:manage` | 物理删库、超管专属（密钥轮换 / 注册开关 / VM 编排）、**给他人授予 admin/super_admin**（条件②：仅 super_admin 持 `role:assign(all)`） |
| `super_admin` | all + 危险 | 以上全部 + `db:reset` `secret:rotate` `registration:toggle` `vm:provision` | 无，但危险操作需**二次确认 + 强制审计 + （M5 起）双人复核** |

落地位置（M4 实际，2026-12-09 回写）：`app/core/security.py`（密码 Argon2id / JWT 原语）+ `app/core/policies.py`（`ROLE_PERMISSIONS` 权限点唯一真源、`require` / `require_any`、`scope_owner_ids(user) -> list[int] | None`（None = all）、`deny` 统一拒绝审计）+ `app/core/deps.py`（`authenticate` 请求级鉴权：每请求查库核对 `is_active` 与 `ver`）+ `app/services/audit.py`（独立短事务审计）。§二原设计位置 `app/modules/identity/*` 未采用——仓库无该包，以代码为准（差异见 [权限矩阵 §七](../30-PRODUCT/权限矩阵.md) #1）。

## 三、组长视角具体功能化（需求 9 后半句）

> **排期口径（2026-11-30 用户拍板 3-A）**：下表六项**整体保持在 M4（其中组内贡献榜归 M6），不提前实现**。
> **交付现状（M4b，2026-12-09）**：M4 范围四项已交付——今日完成概览（`GET /insights/members/today`）、09:30 逾期提醒（overdue_alerts）、18:30 复盘提醒（review_reminder）、周报审阅与批注；负载不均衡提示留 P1、贡献榜留 M6。

「管理组内成员每日任务完成情况、工作记录分析、动态提示建议」不是模糊描述，落成六项：

| 功能 | 触发/频率 | 呈现与依赖 | 里程碑 |
| --- | --- | --- | --- |
| 组内今日完成概览 | 实时（`GET /insights/members/today`） | 成员卡片：完成率、逾期数、专注时长、最后活动时间；数据来自 `tasks` + `time_entries` 聚合 | M4 ✅ |
| 逾期/无进展预警 | 每日 09:30 定时作业（overdue_alerts，keeper 与 `run_job.py` 同源） | 写 `notifications`（不弹窗骚扰），如「你有 3 项逾期任务」+ 组长摘要「组内逾期提醒：n 人」 | M4 ✅ |
| 负载不均衡提示 | 每周 | 任务分布对比 + AI 建议「可把 X 转给 Y」；只建议不自动改归属 | M4/M5 |
| 未写复盘/日报提醒 | 每日 18:30（review_reminder 作业**直发站内信**，无独立「一键提醒」按钮） | 组内名单汇总给组长 + 本人提醒；成稿判定 = daily 复盘 `status∈final/submitted/reviewed` | M4 ✅ |
| 组员周报审阅与批注 | 提交时 | 批注流（reviews 状态机 submitted→reviewed + `report_comments`）；「标记亮点一键入经验库」留后续 | M4 ✅（批注流） |
| 组内贡献榜 | 每周 | 完成量 / 沉淀量 / 资料共享量三维，权重可配可关闭 | M6 |

**隐私边界（重要，且写进验收）**：组长看到的是组员的**工作事实**（任务状态、时长、是否逾期、已提交的周报），**看不到**标记为 `private` 的复盘正文与个人笔记（`visibility` 字段）。这既符合「记录分析」而非「监控窥私」的定位，也降低公司内部合规风险。实现口径（M4b）：列表对非作者 private 置空正文（`body_visible=false`），单条详情 403 + `audit_logs(action='review:read(body)', result='denied')`；M-06 用例 + L-07 真跑双保险。

## 四、退出登录语义（需求 13 的直接约束）

`/logout` **只清会话凭据（token / cookie / 内存态）**，绝不清：
- SQLite 本地库
- IndexedDB（outbox、游标、缓存）
- 已下载的资料正文

理由：断网/误退出后用户数据必须仍在，重新登录即继续同步。旧实现里「退出即 reset 本地状态」的路径必须禁止复活，并在 M4 用自动化用例锁定（退出前后行数与游标不变）。
可选动作：退出前「先同步并备份」，失败**不阻塞退出**（只提示）。

**现状（M4b-E/F，2026-12-09 已交付）**：`/logout` 已翻真——前端 `DefaultLayout.handleLogout` 先弹 [config/nav.ts](../../frontend/src/config/nav.ts) 的 `LOGOUT_HINT` 确认，调 `auth.logout()` 撤销 refresh token 后 `clearSession()` **只删** `localStorage['workai:auth:session']`，代码级不触碰 IndexedDB / SQLite（`api/authSession.ts` 红线注释），随后回登录页并 toast「本地数据完整保留」；后端 `POST /auth/logout` 只撤销当前 refresh token（幂等），不删任何业务数据。锁定证据：M-12 自动化用例（业务表行数不变 + 仅 token 撤销）+ L-11 真跑（退出→重登，6 张业务表行数与 `/sync/state` 游标不变，旧 refresh 再用 401）。

## 五、本地工作区桥的安全设计（需求 2 + 需求 14 的交叉点）

> **M2 详细设计（2026-12-07）**：[LOCAL-BRIDGE.md](LOCAL-BRIDGE.md)——IPC 通道表、PathGuard 逐条规则（含单测口径）、白名单事务性登记、扫描排除名单、审计字段。它与本节冲突时以 LOCAL-BRIDGE 为准并回写本节。

| 控制 | 做法 |
| --- | --- |
| 特权唯一入口 | 只有 Electron 主进程能碰文件系统；Web/APP 通过 IPC 桥调 `openPath` / `showItemInFolder`（D-13：后端只存白名单副本与索引，不直接扫盘） |
| 白名单 | 根目录必须由用户显式登记（`file_roots`），未登记路径一律拒绝。**登记只能经系统目录对话框**，渲染进程不能提交任意路径字符串作为根（D-14）；执行层以主进程持久副本为真源，表用于跨端展示（D-15） |
| 路径守卫 `PathGuard` | 拒绝 `..` 穿越、符号链接逃逸（`realpath` 后必须仍在白名单内）、UNC 路径（`\\server\share`）、设备路径（`\\.\`）、非盘符协议 |
| 数据最小化 | 库里只存**路径引用**（`projects.root_path`、`file_refs`），不复制文件内容 |
| 索引范围 | 默认只索引文件名；内容索引是显式开关，可一键清除 |
| 审计 | 每次打开/定位动作写 `audit_logs(action="fs.open", result=ok/denied)`，**不记正文与完整路径**（记 hash 或相对片段） |
| 命令执行 | `projects.open_command` 默认禁用；启用需用户确认且走固定参数白名单，禁止 shell 拼接 |

## 六、网络与服务暴露

1. 默认只监听 `127.0.0.1`（`docker-compose` 端口映射同样先绑回环）。
2. 需要对外（M5 线上 / M6 内网 VM）时，在 `docs/20-PLANNING/MILESTONES.md` 对应章节显式记录**开放理由、端口、防火墙放行清单**。
3. 不做端口扫描、不做并发探测、不爆破任何认证接口（包括自己的）；登录失败只做延迟 + 计数锁定。
4. CORS 白名单显式配置，M5 前收紧到同源（技术债 D16）。**M5-B 已收紧（2026-12-31）**：线上 `CORS_ORIGINS=[]` + `CORS_ORIGIN_REGEX=`（空串归一为 None = 关闭正则放行，`app/main.py install_cors`），跨源请求无 `Access-Control-Allow-Origin`、预检 400；跨源仅 M6 内网 VM 再显式开。
5. 不引入任何遥测/埋点/自动更新拉取；前端「勉励的话语」等文案一律本地语录库，**不外网拉取**。
6. **生产反代形态（M5-B，2026-12-31）**：公网只开 22（管理 IP 白名单）/80/443；宿主 Caddy 自动 ACME TLS + HTTP 301 + HSTS `max-age=15552000`（`deploy/caddy/Caddyfile`）；frontend 容器仅绑回环 `127.0.0.1:8080`、backend 不发布宿主端口（`compose.prod.yml`）；nginx 下发 CSP 基线 + `X-Content-Type-Options`/`Referrer-Policy`/`Permissions-Policy`（`frontend/nginx-security-headers.conf`，每个带 `add_header` 的 location 显式 include），SPA 无内联脚本（主题预置外置 `public/theme-init.js`，`script-src 'self'`）；登录/引导路径反代 `limit_req` 10r/s burst 20（429）与后端失败计数锁定双层防护；API 反代关缓冲（TD-42）并透传 XFF，后端 uvicorn 按 `TRUSTED_PROXY_IPS`（compose 子网 + 宿主回环跳）信任链解析真实客户端 IP（TD-39）。
7. **日志暴露面（M5-E，2026-12-31）**：请求 ID 是外部输入，必须过白名单 `^[A-Za-z0-9._:-]{1,64}$`（nginx `map` 与后端 `sanitize_request_id` 同一正则，换行/空格/引号一律拒绝并回退服务端生成）防日志注入伪造行；日志只落 stdout（nginx JSON `workai_json` + 后端 `workai.access`/`workai.http`），由 compose `json-file` driver 轮转（`max-size=10m / max-file=5`）防磁盘被撑满；反代访问日志用 `$uri` 不带 query string，后端访问日志记 `path` 不记查询串与正文/凭据；uvicorn 自带 access log 已关（`serve.py`），不产生第二份不受控日志。

## 七、凭据与密钥

- 只从 `backend/.env` / 环境变量读取（`app/core/config.py` 是唯一入口）。
- **绝不**写入代码、迁移脚本、日志、Git；`.env` 必须在 `.gitignore` 内。
- 响应与日志脱敏：错误不带堆栈/SQL/绝对路径；`AI provider key` 只写后端，前端只读掩码。
- 访问日志最小字段集（M5-E）：后端 `workai.access` 只记 `method/path/status/duration_ms/request_id`（`scope["path"]`，不含 query string）；nginx `workai_json` 固定字段 `ts/method/uri/status/bytes/duration_s/upstream_time_s/request_id/remote_addr`（`$uri` 不含查询串）；业务日志经 LogRecordFactory 自动带 `[request_id]`，不打印请求体与凭据。
- 密码：`users.password_hash` 用强哈希（Argon2id 优先，退而 bcrypt），M4 落地；禁止可逆加密与明文日志。

## 八、当前已知风险与处置

| 风险 | 严重度 | 状态 |
| --- | --- | --- |
| `backend/data/worklog_data.db`（真实工作记录）被 Git 跟踪并已推到 GitHub | **高** | 🟡 **用户拍板 1-A（2026-11-30）已执行**：`.gitignore` 取消注释 + `git rm --cached` 移出跟踪（提交待确认）。**残留风险：历史提交与 GitHub 远端仍含真实库**；`filter-repo` + 强推属破坏操作，**仍需单独授权** |
| `backend/.env` 是否入库 | 已核查 | ✅ **未入库**：根 `.gitignore` 有 `.env`（对子目录同样生效），仓库内只有 `backend/.env.example` |
| `backend/data/*.db*` 的忽略规则被注释 | 高 | ✅ **已处理**（1-A）：根 `.gitignore` 取消注释并保留 `backend/data/.gitkeep` 占位 |
| 无认证即全量读写（本地形态） | 中 | ✅ **M4 已处置**：`AUTH_ENABLED=true` 时 JWT + 五角色权限点全量生效（越权 403 + denied 审计）；单机形态仍靠只绑回环降低暴露面 |
| 冲突/审计记录含业务正文 | 中 | `sync_conflicts.server_snapshot` 保留正文（用户自有数据，需要可还原），`audit_logs.detail` 强制脱敏 |
| 备份文件与主库同盘 | 中 | ✅ **本地已落地（M4b-D）**：独立备份目录 + SQLite Backup API + `sha256` 清单 + 保留 14 份；异地/云副本（3-2-1）M5 |
| 公网反代暴露面（TLS/CSP/跨源/爆破/代理头伪造） | 中 | 🟡 **M5-B 配置与用例已交付（2026-12-31）**：Caddy TLS+HSTS+301（`deploy/caddy/Caddyfile`）、nginx CSP/安全头、CORS 同源、auth 限速、`TRUSTED_PROXY_IPS` 信任链（`test_prod_hardening.py` + 构建产物本地 CSP console 实测零违规）；TLS 实机签发与 nginx 断线重连随 D1 主机部署复核 |
| 日志注入 / 日志撑满磁盘 | 中 | 🟡 **M5-E 已交付（2026-12-31）**：`X-Request-Id` 两侧同源白名单正则（非法回退生成，拒绝换行/空格/引号注入）；访问日志只落 stdout，compose backend/frontend `json-file` 轮转 `max-size 10m × max-file 5`；uvicorn 自带 access log 关闭；`test_observability.py` 10 例（含注入头替换）+ `test_prod_hardening.py` 配置守卫 |

## 九、评审卡点（代码审查时逐条问）

1. 这条查询有没有按 `owner_id` / 数据范围过滤？
2. 这个动作有没有对应权限点，越权是否落 `audit_logs`？
3. 日志/响应/审计里有没有正文、完整路径、密钥？（另：外部输入 header 进日志前是否过白名单——M5-E `X-Request-Id`）
4. 新增依赖是否说明用途、维护活跃度、有无外连行为？
5. 涉及文件系统的代码，是否只在 Electron 特权层且过了 `PathGuard`？
