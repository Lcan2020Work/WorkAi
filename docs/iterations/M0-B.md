# 迭代纪要 · M0-B 质量与规范（首批：质量体系 + 防丢数据用例）

| 项 | 值 |
| --- | --- |
| 里程碑 / 子项 | M0-B · 质量体系（**两批已交付，迭代已收工；唯余 `ruff format` 并入 M1**） |
| 时间 | 2026-12-01（M0-C 收口之后，按用户拍板 2-B 的顺序；第二批同日收尾，见 §九～§十一） |
| 覆盖需求编号 | 15（工程化思想 / 规范文件）、16（迭代文档即交付物） |
| 相关文档 | [MILESTONES.md §二](../20-PLANNING/MILESTONES.md) · [RELEASE.md 步骤 5](../RELEASE.md) · [SYSTEM.md §七 TD-08/TD-19](../10-ARCHITECTURE/SYSTEM.md) · [DOMAIN-MODEL.md §五](../10-ARCHITECTURE/DOMAIN-MODEL.md) |
| 结论 | 🟢 **已收工**：质量体系从零建起（**61 例** + 本地闸门 9 项），M0-B 四项剩余任务（TD-20 / seed_demo / 1000 条压测 / kill -9）全部交付，版本号已 bump 0.6.0。共修掉 **6 个真缺陷**（D1 协议级 422 死循环、D4 同名项目永久 500、D5 冒烟清理非异常安全、D6 迁移链空库断裂、D7 闸门无诊断输出、D8 只读速查工具误伤时间戳列），并处置了一起**生产库误删事故**（用户数据无损，§十一）。仅剩 `ruff format`（M1 单独提交） |

> 为什么单独成文而不并进 [M0-C.md](M0-C.md)：M0-C 记的是前端地基与 outbox 协议，本轮交付物在后端与工具链。
> 混写会让两份纪要的「验收口径」互相污染——下次复盘时分不清哪条红线是谁验的。

## 一、目标（开工时写，收工时对照）

开工口径先钉死一件事：动手前实测**全仓 0 个测试文件，且 Git 历史从未有过**（`git log --all --diff-filter=A` 可证），
唯一回归网是 `scripts/smoke_api.py`。所以 M0-B 的体量是「从零建质量体系」，不是「补几个用例」。

本轮只做第一批，目标三条：

1. 后端有可重复执行的测试工程，且**跑测试绝不碰 `backend/data/worklog_data.db`**（那是真实工作库）。
2. 把三条「丢了就出事」的行为固化为用例：双写桥幂等、游标不空推进、未接入值不炸整批。
3. 有一条带退出码的本地闸门，能替代「手写四条命令」的发布检查。

## 二、本轮做了什么

| 文件 | 作用 | 为什么这么改 |
| --- | --- | --- |
| `backend/requirements-dev.txt` | pytest / ruff 依赖 | **刻意不进 `requirements.txt`**：`backend/Dockerfile` 只装运行时依赖，测试工具不该进生产镜像 |
| `backend/pytest.ini` | `pythonpath = .`、`testpaths = tests`、`slow` 标记 | `tests/` 无 `__init__.py`，不加 `pythonpath` 则 `import app.xxx` 直接 ModuleNotFoundError；运行位置固定 `backend/`，因为 `Settings` 的 `env_file=".env"` 按 cwd 解析 |
| `backend/ruff.toml` | 只选 `E9`/`F`/`B006` | 仓库从未被 lint 过，一次开全量规则会产几百条改动，把真缺陷埋在噪音里。其余规则 M1 逐条开，**每开一条必须先清存量**，禁止长期挂 `noqa` |
| `backend/tests/conftest.py` | 测试隔离与夹具 | 见下节「隔离怎么做」 |
| `backend/tests/test_log_bridge.py` | 双写桥 **16 例**（含 5 组状态映射参数化） | 双写桥是 M1 切读路径的地基，它悄悄丢数据是本项目最贵的一类故障 |
| `backend/tests/test_sync_push.py` | 同步协议 **12 例** | 对着 DOMAIN-MODEL §五 的 7 条不变式逐条打，不是随手测接口 |
| `backend/scripts/quality_gate.py` | 本地质量闸门 | 见 D2/D3：先写成 `.ps1` 失败，改用 Python |
| `backend/app/schemas/sync.py` | **修一个真缺陷**（见 D1） | `entity`/`op` 从 `Literal` 收为 `str` |
| `.editorconfig` | 钉住 `[*.ps1] charset = utf-8-bom` | 把 D3 的教训变成机器可执行的约束，而不是记忆里的一句话 |

**隔离怎么做**（conftest 的三道闸，这是本轮最需要留档的设计）：

1. **导入即劫持路径**：模块级就把 `DATABASE_PATH` 指到会话临时目录，并 `pop("DATABASE_URL")`——比 fixture 早，防止任何模块在 import 期就读到生产库。
2. **写前断言**：`_assert_not_production_db()` 解析真实路径与 `PRODUCTION_DB` 比对，撞上直接 `RuntimeError` 中断，不给「测过了但污染了生产库」留机会。
3. **每用例重置进程态**：`engine` 单例（且 `dispose()`，否则 Windows 下临时文件删不掉）、`get_settings` 与 `_local_user_id` 两处 `lru_cache`。第三处正是 TD-11 的缓存——测试里若不清，跨用例会拿到陈旧 owner id。

legacy 表不在 SQLAlchemy 模型里，所以建表要显式 `repo.init_db()`；`TestClient` 必须 `with`，否则 lifespan 不跑（`resync_links` 就不会执行）。

## 三、实跑结果 / 验收证据（首批）

> 本节是**首批那一次跑**的快照，数字保留原样；第二批的实测结果看 §九 与 §十。

```
命令                                                     结果
python -m pytest -q                                      ✅ 28 passed / 12.45s
python -m ruff check app scripts tests                   ✅ All checks passed
python scripts/bridge_logs.py                            ✅ 待补桥 0 条，孤儿 0 条
python scripts/check_db.py                               ✅ quick_check = ok（log_entries=3 / tasks=3 / change_log=3）
python backend/scripts/quality_gate.py --frontend        ✅ 7 项全 PASS，exit=0
python backend/scripts/quality_gate.py --quick           ✅ exit=0
```

- **生产库零污染已实测**：跑完 pytest 后 `check_db.py` 的表计数与跑前一致，`push-%` / `桥接-%` 造数前缀计数为 0。
- `scripts/smoke_api.py` **51/51**（M0-C 收口时基线，本轮未改接口行为，仅 D1 放宽了入参）。
- 对照 [MILESTONES.md §二](../20-PLANNING/MILESTONES.md) 的 M0 红线：用例 2（幂等重放）与用例 3（409 留冲突）**首次有了自动化回归**，不再只靠一次性实跑。

## 四、发现并修复的缺陷

| ID | 现象 | 根因 | 修复 | 台账 |
| --- | --- | --- | --- | --- |
| D1 | `POST /sync/push` 传一个未接入的 `entity`（如 `capture`）→ **整批 422** | `schemas/sync.py` 用 `Literal` 收窄入参。协议入口就 422，客户端不敢丢（丢即丢数据）、重发又永远 422 → 死循环，**在入口处重新破坏了不变式 6** | `entity`/`op` 收为 `str`，未接入值由服务端逐条判 `failed`；批量上限（>200）保留 422，因为那是可拆批重试的显式错误 | 已写进 [DOMAIN-MODEL §五 不变式 6](../10-ARCHITECTURE/DOMAIN-MODEL.md) 落地约束 + 用例 `test_unsupported_entity_and_op_fail_instead_of_422` |
| D2 | 闸门跑到「前端 type-check」整个 Python 进程崩，后面结果表一行没打 | Windows 上 `npm` 实为 `npm.CMD`，`subprocess` 不走 shell、不按 PATHEXT 补后缀 → `FileNotFoundError`；而异常直接穿透 | 用 `shutil.which("npm")` 的完整路径调用；`run()` 捕获 `OSError` 记为 `exit=-1` 的 FAIL 行——**闸门不能自己崩**，否则失去「一次把红灯看全」的意义 | 本文档 §六 |
| D3 | `quality_gate.ps1` 第一次跑就解析失败 | PowerShell 5.1 读**无 BOM** 的 `.ps1` 按系统 ANSI（GBK）解码，中文注释变乱码并撞上半角引号打断解析；补了 BOM 后，常见编辑工具重写文件又会把 BOM 吃掉 | 弃用 `.ps1`，用 Python 重写（仓库其余运维脚本本就都是 Python）；并把约束固化进 `.editorconfig` | 见 `.editorconfig` 注释 |

D1 是本轮唯一影响线上数据的缺陷——它由「写用例」这个动作本身逼出来，冒烟 51 项里原本没有覆盖到未接入值的场景。

## 五、做了哪些决策

- **不建 CI，用本地闸门 + 发布检查单**（用户拍板 3-A）：`backend/data/worklog_data.db` 是真实工作库，挂到 CI 既没意义也不安全。因此「CI」= 一条可重复执行、有退出码、写进 [RELEASE.md](../RELEASE.md) 步骤 5 的脚本。
- **`ruff format` 本轮不强制**：实测 `--check` 下 **40/47** 文件需重排。塞进本轮会让功能 diff 不可读，留到 M1 单独一次纯格式化提交（TD-08 已记）。
- **覆盖率暂不强制**：`pytest-cov` 在 dev 依赖里注释掉。先建回归网，M1 再谈阈值——现在定阈值只会诱导写出断言空洞的用例。
- **闸门刻意不「遇错即停」**：与常见脚本相反，这里要的是单次运行看全红灯。

## 六、踩坑与环境注意

写给下一次开工的人（含未来的自己），按「咬人程度」排序：

- **别在 schema 里用 `Literal` 表达「目前只支持这些」**——见 D1。协议入参的宽容度是**特性**不是松弛。
- **Windows 调 npm/yarn 一律 `shutil.which()` 拿全路径**，不要传裸名（D2）。
- **`.ps1` 必须带 UTF-8 BOM**，否则 PowerShell 5.1 按 GBK 解码（D3）。但 BOM 会被编辑工具吃掉，所以新写运维脚本优先 Python。
- **`log_entries.type` 有 CHECK 约束**（只允许 `done/doing/todo/blocked/note`），脏 type 根本写不进库。想验「未映射类型的兜底」，只能在纯函数层测 `desired_fields()`，别去打接口。
- **测试必须重置 3 处进程态**：`db.session._engine` / `_session_factory`、`config.get_settings`、`deps._local_user_id`（后两处 `lru_cache`）。漏任何一处都会出现「单跑过、连跑挂」，或更糟——静默拿到陈旧 owner。
- **engine 不 `dispose()`，Windows 上临时目录删不掉**（文件句柄未释放），排查时会误以为隔离失效。
- 本机环境实测：Python 3.12.10 / pytest 9.2.0 / ruff 0.17.6。`import httpx` 失败（装的是 `httpx2 2.16.2`），但 **`fastapi.testclient.TestClient` 可用**——本轮因此没有 httpx 依赖。

## 七、遗留与下一步

**本迭代内待办**（做完才算 M0-B 收工）——**2026-12-01 第二批已全部清零**，详录 §九：

1. ✅ `scripts/seed_demo.py` —— M1 前端开发要示例数据。
2. ✅ **1000 条重放压测**（TD-16）—— `scripts/load_replay.py`，首轮 5.19s 达标。
3. ✅ **kill -9 强杀演练**（M0 红线 4）—— `scripts/crash_drill.py`。
4. ✅ 版本号 bump 0.6.0（TD-10，7 处落点见 RELEASE 步骤 3）。
5. ✅ TD-20「配置项单源」—— `tests/test_config_parity.py` 23 例。

**交给下一里程碑**：`ruff format` 全量重排（M1 单独提交）；API 层端到端与前端单测（M1）；`--reconcile` 进备份恢复流程（M5，TD-19 剩余半边）。

**需要用户拍板**：① 本轮改动与 M0-C 收口合并为一次提交 —— **已执行**（首批 `41d38b2`，第二批单独一次）；② **M0 红线第 7 条（退出登录不清本地库）已于 2026-12-01 拍板下移为 M4 红线**，M0 收工口径改为「六条全绿」——原口径写「全部通过才算 M0 收工」与自己「M4 登录上线时锁定」的正文直接矛盾，而 M0 根本没有登录这个行为入口。详录 [MILESTONES.md §二](../20-PLANNING/MILESTONES.md)。

## 八、数据与发布动作

- [x] `CHANGELOG.md` 已更新（M0-B 首批 + D1 修复）
- [x] 版本号 bump 0.6.0 —— **已做**（2026-12-01 第二批，7 处落点逐个核过，见 [RELEASE.md](../RELEASE.md) 步骤 3）
- [x] 打 tag —— **已完成（2026-12-02）**：旧后端进程（无 `--reload`，`/health` 仍报 0.5.0）已重启 → 补跑 `quality_gate.py --release` **10/10 全 PASS（exit 0）**，含会写库的冒烟 51/51 → 已打 `v0.6.0`（指向 `c53d176`，未 push）
- [x] 第二批**有迁移**（`0003_project_name_unique`：同名去重 + 部分唯一索引），已先在临时库跑完整链再上生产库；`data/pre-rebuild-20261201/` 留有三件套现场备份
- [x] 技术债台账已刷新：TD-08 ⏳→🟡、TD-19 ⏳→🟡、TD-10/TD-16/TD-20 ✅，新增 TD-22（FK 环）/ TD-23（同名项目 500）/ TD-24（WAL 备份）（[SYSTEM.md §七](../10-ARCHITECTURE/SYSTEM.md)）

## 九、第二批：M0-B 剩余四项（2026-12-01 收口）

| 交付物 | 实测结果 | 为什么这么设计 |
| --- | --- | --- |
| `tests/test_config_parity.py`（TD-20，23 例） | 双向对账全绿 | 做成 pytest 而不是又一个脚本：不需要库、不需要起服务，闸门默认路径就跑到，少一个「没人记得跑」的入口。两个方向都要断言：Settings 有而模板缺 → 配不出真实行为；模板有而 Settings 没有 → `extra="ignore"` **静默吞键**，比缺项更阴 |
| `scripts/seed_demo.py` | 默认**干跑**，`--apply` 才写；`--purge` 走协议留墓碑，`--purge --hard` 才删本体 | 生产库不是可以随手灌水的测试库。示例行带三个标记（`client_uuid="demo:*"` / 标题前缀「【示例】」/ `device_id="demo-seed"`），任选一即可整体筛除；`drift()` 只认 `legacy:%`，所以造完数据闸门仍绿。**刻意不用随机**：随机会让「重跑一次」得到不同数据集，M1 前端走查没法复现 |
| `scripts/load_replay.py`（TD-16） | 首轮 **5.19s**（新建 2.84s、193 ops/s），`applied=1000 / duplicates=0 / conflicts=0 / failures=0`，id 回填 500/500，游标 1060；整批重放 1.44s 全 `duplicate`，游标 1060 → 1060 不推进 | 在临时目录建库，不碰生产数据。超预算判 **WARN 不判红**（同机实测 5.2~22s，差 4 倍纯属磁盘缓存冷热）：受机器快慢影响的指标做硬闸，只会教人忽略闸门 |
| `scripts/crash_drill.py`（M0 红线 4） | 写到 124 条时强杀（`-wal` 残留 4,165,352 B），`quick_check` / `integrity_check` = ok，变更流 127 条无空洞、幽灵 0、版本错位 0，新进程从 0 拉干 127/127 | `Popen.kill()` 在 Windows 就是 `TerminateProcess`（不跑 atexit / finally，等同 SIGKILL）；用 `terminate()` 反而错——那会被 uvicorn 抓成优雅退出。判定分两层：文件层只信 sqlite3，协议层起新进程把流拉干——后者才是「游标不错位」的可执行定义 |
| 版本号 bump **0.6.0**（TD-10） | 7 处落点逐个核过（[RELEASE.md](../RELEASE.md) 步骤 3），`/health` 与 `/openapi.json` 是消费者 | 真源只有 `core/config.py:app_version`；`test_config_parity.py` 的 `NOT_ENV_KNOBS` 特意把 `APP_VERSION` 排除在 `.env` 之外——若允许环境变量覆盖，等于凭空多出一个隐形落点，TD-10 会重演 |
| `tests/test_project_repo.py`（7 例）+ `tests/test_migrations.py`（2 例）+ `0003_project_name_unique` | **61 passed**；摘掉 `limit(1)` 能精确复现生产的 `MultipleResultsFound` | 见 §十 D4/D6 |

闸门结果（`quality_gate.py --load --crash --frontend`，按用户拍板不含会写库的 `--smoke`）：**9 项全 PASS，exit=0**。（口径注：加上 `--smoke` 后 `--release` 一共 **10 项**；2026-12-02 重启后端后已补跑，10/10 全 PASS）

## 十、第二批发现并修复的缺陷

| ID | 现象 | 根因 | 修复 | 台账 |
| --- | --- | --- | --- | --- |
| D4 | 冒烟首步 `POST /tasks → 500`，其后 14 条失败全是 `task_id=None` 的级联假红灯 | `project_repo.get_or_create_by_name` 用 `scalar_one_or_none()` 按名取，而 `projects` 只有 `UNIQUE(code)`；生产库 id=7/8 同名「冒烟项目」相差 42 ms（并发 get-or-create 竞态）。同名一旦产生 → **该项目每次建单永久 500**，不手工改库永远好不了 | 三层：`order_by(id).limit(1)` + savepoint 托竞态；`Project` 补**部分**唯一索引（不能用 `UniqueConstraint`，Project 带软删）；`0003` 先去重再建索引（顺序反了会 IntegrityError） | TD-23 ✅ |
| D5 | 冒烟跑失败后把造的数据**永久留在生产库**（log_entries 25/26、tasks 4/5、一对重名 projects） | 清理写在函数末尾，任何一步抛异常就到不了；而这条脚本写的是用户真实库 | `atexit.register(cleanup)`；cleanup 再加 `RUN_STARTED_AT` 时间下界，只删本次运行产生的变更（实测 94 → 94 行，历史变更零误删） | 本文档 + §十一 |
| D6 | 标着 ✅ 的 M0 红线 5（`downgrade base` → `upgrade head` 可反复）在空库上根本跑不通 | `0002.downgrade` 尾部无条件子查询 `log_entries`，而旧表由 `repository.init_db()` 建、不在模型里 → 干净库 `no such table`。此前只在**带旧表的生产库**手跑，正好遮住这个分支 | `has_table` 护栏 + `tests/test_migrations.py` 把「升→降→升→降」两轮写成自动化断言（含 downgrade base 不留残表） | 红线 5 ✅ |
| D7 | 闸门红灯时日志里只有 `exit=1`，必须手抄命令重跑才能定位（而冒烟重跑一次就写一次库） | `subprocess.run(args, cwd=...)` 直透 stdout，子进程的字**不进管道**，`Tee-Object` / `Out-File` 都接不到 | `capture_output=True`，非 PASS 倒尾部 25 行、PASS 只留末行；子进程强制 `PYTHONIOENCODING=utf-8`，闸门侧 `errors="replace"` | 本文档 §六 |
| D8 | `scripts/sqlq.py` 查任何带时间戳的列都报「仅允许 SELECT / WITH 查询」——这个速查工具等于从来没能用过 | 黑名单用 `word in sql.lower()` 做**子串包含**，于是 `created_at` / `updated_at` / `deleted_at` 分别撞上 `create`/`update`/`delete`；而本仓每表都有这三列 | 改按**词边界**正则匹配（`\b(...)\b`，顺带补 `vacuum`/`reindex`）。真正的防线一直是下面的 `?mode=ro` 只读连接 + 驱动不接受多语句，黑名单只留作第二道闸 | 本文档 |

## 十一、事故实录（2026-12-01：生产库被误删）

**事实**：排错时只想「看一下 downgrade 报什么」，跑了 `python -m alembic downgrade base`，**误以为 shell 会保留上一条命令设的 `DATABASE_PATH`**。PowerShell 环境变量不跨命令保留，于是这条命令作用在 `backend/data/worklog_data.db` 上，`0001_baseline.downgrade()` 的 `drop_all` 删掉全部 14 张模型表。这是**操作者的错**，不是代码的错，纪要如实记在这里。

**为什么用户数据无损**：`log_entries`（含当天真实记录）/ `subtasks` / `templates` / `workflow_rules` / `workflow_events` 这五张旧表**根本不在 `Base.metadata` 里**（模型只有 14 张表），`drop_all` 碰不到它们；丢的 `tasks` / `projects` / `change_log` / `users` 全部是派生副本，可由 `0002_data_bridge` 重建。起作用的是这一点，**不是** `env.py` 的 `include_object`（后者只挡 alembic 自动生成那条路）。

**恢复**（用户拍板「执行重建」）：先按 db + `-wal` + `-shm` 三件套备份到 `data/pre-rebuild-20261201/`，再在**同一条命令里**钉死 `DATABASE_PATH` 跑 `downgrade base → upgrade head`。结果：21 表回来，`log_entries=3`、可见 `tasks=3` + 2 条墓碑、`projects=2`、`change_log=7`、`users=1`，`quick_check` = ok、漂移 0。冒烟垃圾 25/26 走 `repository.delete_log` 删除（**不用裸 SQL**：否则拿不到 `change_log` 墓碑，已同步的端会留幽灵副本）。项目列表里的「冒烟项目」按 `smoke_api.py` 本来的清理口径删掉。

**防线**：

1. `0001_baseline.downgrade()` 默认拒绝执行，必须 `ALLOW_DROP_ALL=1`——不可逆的批量 DROP 不该能被一条「随手查一下」的命令触发。
2. [DEPLOYMENT.md §2](../DEPLOYMENT.md) 新增「备份与库重建」：三件套备份 + 同行钉死库路径 + 先打印 `TARGET` 再动手。
3. 发现自己早些时候做的 `worklog_data.pre0003.bak` 只拷了主文件，**不是有效快照**（WAL 模式下未 checkpoint 的改动全在 `-wal`，实测主文件停在 16:20 而 `-wal` 已 4 MB）。教训登记为 TD-24。**这两个无效 `.bak`（`pre0003` / `preseed`）及其孤儿 `-wal`/`-shm` 已于 2026-12-01 经授权删除**（它们从未入 Git 跟踪，`git ls-files backend/data` 只有 `.gitkeep`）；现留的恢复点是 `data/incident-20261201/` 与 `data/pre-rebuild-20261201/` 两套**三件套**，以及 v0.1 原始备份 `worklog_data.db.bak` 与 `worklog_data.preM0.bak`。

**仍未消除的暴露面**：`users.primary_group_id` ↔ `groups.leader_id` 是 FK 环，`drop_all` 排序不确定（`SAWarning: Can't sort tables for DROP`）。SQLite 不强制 FK，实测不留残表；迁 PG 前必须处理（TD-22）。

**用户动作（已处置 2026-12-02）**：本机后端曾长期跑着本轮改动前的内存副本（PID 17392，启动命令不含 `--reload`，`/health` 回 0.5.0 而代码已是 0.6.0）——**这就是 `--smoke` 必须配「先重启后端」的原因**：不重启等于在测旧代码。2026-12-02 已停旧进程并重启，现进程报 0.6.0，`--release` 打到的确为新代码。
