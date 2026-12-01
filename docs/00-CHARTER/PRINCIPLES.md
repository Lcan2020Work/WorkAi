# 长期原则与安全红线（Charter · Principles）

> 来自需求 13 / 14，属于**任何时候都不因进度压力而让步**的部分。
> 每条都写清「原则 → 具体做法 → 违背后的表现」，便于代码评审时直接对照。

## 一、数据不丢（最高优先级）

| 原则 | 具体做法 | 违背后的表现 |
| --- | --- | --- |
| 任何写入都有变更流 | 业务写与 `change_log` 同一事务（`UnitOfWork` 保证） | 其它设备/端增量拉取漏数据 |
| 客户端重试必须幂等 | `Idempotency-Key`（= `client_op_id`）唯一约束，命中即返回已有结果 | 断网重连后重复记录成堆 |
| 离线创建要能映射 | 前端本地 id → `client_uuid`，服务端 upsert 后回写映射 | 同步后 id 变化导致引用失效 |
| 冲突永不静默丢弃 | 乐观锁 `base_version` 不符 → 409 **且**独立事务落 `sync_conflicts` | 用户改的东西凭空消失 |
| 删除是软删 | `deleted_at` + 墓碑变更（只带摘要，不带正文） | 误删无法恢复、正文扩散 |
| 备份可验证 | 3-2-1：每日快照 + 异地/云端 + `sha256` 校验 + **季度恢复演练** | 「有备份」但恢复即坏档 |

> 迁移期额外约束：旧表（`log_entries` / `subtasks` / `templates` / `workflow_rules` / `workflow_events`）
> **只复制不删除**，任何迁移都必须可 `downgrade`；Alembic `env.py` 用 `include_object` 拦住对这些表的 DROP。

## 二、安全红线（未到公司/内网阶段也要成立）

1. **网络姿态**：默认只绑定 `127.0.0.1`；不监听 `0.0.0.0`，不做端口扫描、不做并发探测、不爆破任何认证接口。
   需要对外时在文档中显式记录开放理由与端口。
2. **不碰公司资产边界**：Local Bridge 只允许访问用户显式登记的根目录白名单，路径穿越（`..`、符号链接、UNC 路径）一律拒绝并记审计。
3. **凭据**：密钥只从 `.env` / 环境变量读取，**绝不写入代码、迁移脚本、日志、Git**；`.env` 不入库。
4. **最小暴露**：错误响应不泄漏堆栈、SQL、绝对路径；审计与日志不记录工作正文与完整本地路径。
5. **权限后置但不缺位**：M4 之前是单用户本地形态（当前**无鉴权开关**，`core/deps.get_current_user_id()` 恒返回虚拟用户 `local`；M4 引入 `AUTH_ENABLED` + JWT，函数签名不变），但 `owner_id` / 角色 / 审计字段从第一张表就存在，避免后补造成数据无法归属。
6. **依赖安全**：新增依赖需说明用途与维护活跃度；不引入遥测/埋点/自动更新拉取。

## 三、资源与稳定性（长时间本地开发不泄漏）

- **连接**：单 `Engine` + 连接池复用，禁止每次请求新建 sqlite3 连接；请求结束必须 `close()`（`session_scope` / UoW 的 `finally`）。
- **事件与定时器**：`addEventListener` / `setInterval` / SSE / APScheduler job 必须有对称的注销路径；组件卸载即清理（Vue `onUnmounted`）。
- **无界增长**：内存缓存必须有上限与淘汰（LRU/TTL）；`change_log` 定期压缩（保留墓碑 + 最新一条全量快照）；离线队列有条数与字节上限。
- **句柄**：文件遍历/索引使用流式处理，读完即关；Electron 侧 `fs` 操作不持有长生命周期 watcher。
- **验证方式**：M5 起在 `docs/iterations/` 记录一次 24h 常驻内存曲线（句柄数 + RSS），作为回归基线。

## 四、工程化约定

1. 分层方向单向：`api → services → repositories → models`，路由不写 SQL，仓储不写业务规则。
2. 一个用例 = 一个事务；跨用例通过领域事件而非直接互相调用。
3. 新接口一律走统一包裹（`ApiResponse[T]`）+ 游标分页 + 结构化错误码（`{DOMAIN}_{REASON}`）。
4. 迁移只做前向可回滚的小步；每步配 `check_db.py` 级别的验证。
5. 文档先于代码半步：新板块先补功能矩阵与 ADR。

## 五、已知需要长期盯住的点

| 项 | 风险 | 处置 |
| --- | --- | --- |
| `backend/data/*.db` 被 Git 跟踪并推到 GitHub | 真实工作记录外泄 | 待用户授权后 `.gitignore` + `git rm --cached`，并提供历史清除方案 |
| Python 3.14 无 greenlet/SQLAlchemy 轮子 | 装不上或运行崩 | 运行时钉死 **3.12**，requirements 注释说明 |
| 中文 Windows + Alembic 读 ini 用 locale(GBK) | `UnicodeDecodeError` | `alembic.ini` 保持纯 ASCII |
| 公司代理未放行 localhost | 本机回环测试被劫持 | 测试脚本显式空 `ProxyHandler` / `-NoProxy` |
| SQLite 单写者 | 并发写 busy | WAL + `busy_timeout` + 短事务；写冲突重试 |
