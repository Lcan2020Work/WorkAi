# 迭代纪要 · M0-B 质量与规范（首批：质量体系 + 防丢数据用例）

| 项 | 值 |
| --- | --- |
| 里程碑 / 子项 | M0-B · 质量体系（**首批已交付，迭代未收工**） |
| 时间 | 2026-12-01 起（M0-C 收口之后，按用户拍板 2-B 的顺序） |
| 覆盖需求编号 | 15（工程化思想 / 规范文件）、16（迭代文档即交付物） |
| 相关文档 | [MILESTONES.md §二](../20-PLANNING/MILESTONES.md) · [RELEASE.md 步骤 5](../RELEASE.md) · [SYSTEM.md §七 TD-08/TD-19](../10-ARCHITECTURE/SYSTEM.md) · [DOMAIN-MODEL.md §五](../10-ARCHITECTURE/DOMAIN-MODEL.md) |
| 结论 | 🟡 **部分达成**：质量体系从零建起（28 例 + 本地闸门）并修掉 1 个协议级真缺陷；bump 0.6.0 / seed_demo / 1000 条压测 / kill -9 演练**未做** |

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

## 三、实跑结果 / 验收证据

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

**本迭代内待办**（做完才算 M0-B 收工）：

1. `scripts/seed_demo.py` —— M1 前端开发要示例数据。
2. **1000 条重放压测**（TD-16，NFR「< 15s」至今未实测，只跑到 50 条）。
3. **kill -9 强杀演练**（M0 红线 4：重启后 `quick_check` = ok 且游标不错位）。
4. 版本号 bump 0.6.0（TD-10，7 处落点见 RELEASE 步骤 3）。
5. TD-20「`.env.example` 与 `config.py` 脱节」——最省的解法就是加一条 pytest 用例：从 `Settings` 反推键集合，缺项即失败。建议下一个动作先做它（成本远低于它带来的收益）。

**交给下一里程碑**：`ruff format` 全量重排（M1 单独提交）；API 层端到端与前端单测（M1）；`--reconcile` 进备份恢复流程（M5，TD-19 剩余半边）。

**需要用户拍板**：本轮改动是否与 M0-C 收口合并成一次提交（当前按「M0-B 做完一并提」执行）。

## 八、数据与发布动作

- [x] `CHANGELOG.md` 已更新（M0-B 首批 + D1 修复）
- [ ] 版本号 bump 0.6.0 —— **未做**，留到 M0 收尾统一执行（7 处落点见 [RELEASE.md](../RELEASE.md)）
- [ ] 打 tag —— 随 M0 收尾
- [x] 本轮**无迁移、无库结构变更**，不需要额外备份；且已实测 pytest 不写生产库
- [x] 技术债台账已刷新：TD-08 ⏳→🟡、TD-19 ⏳→🟡（[SYSTEM.md §七](../10-ARCHITECTURE/SYSTEM.md)）
