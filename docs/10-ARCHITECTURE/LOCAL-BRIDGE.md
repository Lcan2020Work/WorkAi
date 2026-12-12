# 本地工作区桥（Architecture · Local Bridge）

> **对应需求 2（核心：工作计划 + 集中电脑操作，减少翻盘/开项目目录）与需求 14（安全红线）**｜M2 开工文档（排期见 [MILESTONES.md §四](../20-PLANNING/MILESTONES.md)）。
> **状态（2026-12-13）：M2-C 已交付 + TD-33 增量扫描销账**——九通道（TD-33 新增 `fs:scan-commit`）+ PathGuard（`node:test` 6/6）+ 扫描单测 6/6 + `/files` 页 + 项目卡「打开目录」解禁 + 桌面全局快捷键 + `fs.open` 审计；验收口径见 §十。
> 上游：安全设计 [SECURITY.md §五](SECURITY.md)、表结构 [DOMAIN-MODEL.md](DOMAIN-MODEL.md)、产品范围 [FEATURE-MATRIX.md §三](../20-PLANNING/FEATURE-MATRIX.md)。
> 本文回答一件事：**「打开项目目录」这个动作从按钮到操作系统究竟走了哪条链路、谁有权、越界时会发生什么**。
> 口径与代码冲突时以代码为准，并当场修订本文（`docs/README.md §三` 的规则）。

## 一、为什么需要桥（问题可复现）

需求 2 的原文是「减少翻盘与反复打开项目目录」。这意味着系统必须能**直接打开/定位到项目所在目录**，而不是告诉用户「去资源管理器里自己找」。

但前端跑在浏览器沙箱里，`window.open('file:///...')` 会静默失败或触发下载，无法启动资源管理器。三条路径只有一条成立：

| 方案 | 可行性 | 裁决 |
| --- | --- | --- |
| 浏览器直接访问 `file://` | ❌ 现代浏览器禁止页面导航到 file 协议 | 否决 |
| 后端（本地 Python 进程）直接 `os.startfile` | ⚠️ 技术上可行，但把「特权」给了 Web 可调的 HTTP 接口，且 M5 线上化后后端在服务器上，将失去意义；违反 SECURITY §五「特权唯一入口」 | 否决 |
| **Electron 主进程经 IPC 桥执行** | ✅ 特权收敛在桌面壳，Web/APP 形态明确降级 | **采用（D-13）** |

## 二、三种运行形态与能力矩阵（D-17）

| 能力 | Electron 桌面（`npm start`） | Web 浏览器（dev / Docker） | APP（Capacitor） |
| --- | --- | --- | --- |
| 登记目录白名单 | ✅ 系统对话框 | ❌ 只读展示已登记列表 | ❌ 只读展示 |
| 打开目录 / 定位文件 | ✅ | ❌ 按钮置灰「桌面端可用」 | ❌ |
| 目录树浏览 | ✅ | ❌ | ❌ |
| 文件名索引扫描 | ✅ | ❌ | ❌ |
| 全局搜索（命中 file_nodes） | ✅ | ✅（读索引，不碰 FS） | ✅ |
| 待处理资料 / 日程 / 灵感池 | ✅ | ✅ | ✅ |

**降级不是缺陷，是形态差异**：Web 形态下所有文件按钮**必须置灰并标注「桌面端可用」**，禁止渲染成可点击但点了没反应（与工作中心 §2.1「`available:false` 不得渲染 0」同一原则：不伪装）。

## 三、信任链（从按钮到资源管理器，四道闸）

```
用户点击「打开目录」
  │
  ├─① 渲染进程  window.workai.fs.openPath(path)     ← 只传路径字符串，不传命令
  │
  ├─② 主进程 sender 校验       event.senderFrame.url ∈ {dev URL, 生产自托管 origin}
  │
  ├─③ PathGuard 校验           realpath 后必须仍在主进程白名单副本内（§六）
  │
  └─④ shell.openPath(path)     Electron 官方 API，无 shell 拼接、无命令执行
```

**白名单真源在主进程，不在后端**（D-13/D-14）：

- 登记根目录**只能**经主进程的 `dialog.showOpenDialog({ properties: ['openDirectory'] })`——路径由操作系统对话框产生，渲染进程**永远不能**直接提交任意路径字符串作为根（否则 XSS 即可提权到任意盘符）。
- 主进程持久化副本：`app.getPath('userData')/file-roots.json`（`[{id, label, path, realpath, added_at}]`）。
- 后端 `file_roots` 表是**跨端可见的副本**（Web 形态展示、将来多端同步、资料引用），不是执行层真源；两处冲突时以主进程副本执行为准，并提示重新登记（D-15）。
- 登记/移除是**事务性**操作：主进程写副本成功 → 调后端 `POST /files/roots` 成功，才算完成；后端失败则主进程回滚刚写入的副本并报错。低频操作要求后端在线，换取两处永不分叉。

## 四、`file_roots` 表契约（0007 迁移）

```python
class FileRoot(Base, Baseline):          # owner 拥有、可同步（将来）
    __tablename__ = "file_roots"
    id            # int PK
    label: str            # 用户起的名字（默认取目录 basename）
    path: str(500)        # 登记时的绝对路径（字符串引用，不复制内容）
    realpath: str(500)    # 登记时解析后的真实路径（PathGuard 比对基准）
    status: str(16)       # active / stale（根被删除/改名后，前端提示重新登记）
    last_scan_at: datetime | None
    # 唯一：(owner_id, path)，软删走 Baseline
```

- **不存任何文件内容**（SECURITY §五「数据最小化」）；`file_nodes` 只存元数据（§七）。
- `status` 由后端在读取时校验目录是否仍存在（os.path.isdir），stale 时不下发到可用列表。

## 五、IPC 通道表（preload 白名单）

`contextIsolation: true` 保持现状；preload 新增 `window.workai`（与既有 `window.petBridge` 并存，互不影响）。

| channel | 语义 | 入参 | 返回 | 校验 |
| --- | --- | --- | --- | --- |
| `bridge:ping` | 探针 | — | `{ok:true, version, platform}` | sender |
| `roots:list` | 列主进程白名单副本 | — | `{roots:[{id,label,path,realpath,stale}]}` | sender |
| `roots:add` | 弹系统对话框登记根 | — | `{ok:true, root, existing}` \| `{ok:true, canceled:true}` | 仅对话框结果 |
| `roots:remove` | 从副本移除 | `{id}` | `{ok:true}` | sender + 存在性 |
| `fs:list` | 列目录（懒加载） | `{path, limit?}` | `{entries:[{name,path,isDir,size,mtime}], truncated}` | PathGuard |
| `fs:open-path` | 打开目录/文件 | `{path}` | `{ok:true}` \| `{ok:false, code}` | PathGuard |
| `fs:show-item` | 在资源管理器中定位 | `{path}` | `{ok:true}` \| `{ok:false, code}` | PathGuard |
| `fs:scan` | 分页扫描文件名索引（全量/增量） | `{rootId, cursor?, limit?}` | `{mode, entries, removed, nextCursor, total, truncated}` | 根存在性 + 深度/总量上限 |
| `fs:scan-commit` | 全部页提交成功后落盘增量缓存（TD-33） | `{rootId}` | `{ok:true}` \| `{ok:false, code}` | 根存在性 + 扫描会话存在性 |

**sender 校验**：`event.senderFrame.url` 必须以 `http://localhost:5173`（dev）、`http://127.0.0.1:<自托管端口>`（生产）或 `file://` 开头——即只有我们自己的页面能调桥。`petBridge` 的现有通道不动。

**通道名单固定**：不接受「通道名 + 参数」的泛化转发（`ipcMain.handle(channel)` 逐条声明），杜绝把 `ipcRenderer.invoke` 变成任意通道代理。

## 六、PathGuard 规则清单（每条都要有单测）

| # | 规则 | 拒绝码 |
| --- | --- | --- |
| 1 | 入参必须是**绝对路径**（`path.isAbsolute`），空串/NUL 直接拒 | `PATH_INVALID` |
| 2 | 拒绝 UNC（`\\server\share`）、设备路径（`\\.\`、`\\?\`）、非盘符协议 | `PATH_DEVICE` |
| 3 | `fs.realpath()` 解析符号链接/联接点后比对（不再解析前比对） | `PATH_NOT_FOUND`（目标不存在） |
| 4 | 命中判定：对每个根求 `path.relative(rootReal, targetReal)`，结果非空、不以 `..` 开头、非绝对路径 → 命中 | — |
| 5 | Windows 大小写不敏感：比对前双方 `toLowerCase()` | — |
| 6 | 未命中任何 active 根 | `PATH_NOT_ALLOWED` |
| 7 | 根指向的目录已被删除/改名（realpath 失败） | `ROOT_STALE`（提示重新登记，不下发） |
| 8 | 扫描：默认排除目录（`.git` `node_modules` `__pycache__` `.venv` `dist` `build` `.next` `.cache`）、深度上限 8、单次上限 50000 条 | 截断 `truncated:true`，不报错 |

- **穿越与符号链接是两个测试用例**：`..\..\Windows` 属规则 4，`root\link-to-outside\secret.txt` 属规则 3——用真实临时目录 + `mklink /J`（或 `fs.symlink`）构造，断言两者都被拒。
- 单测用 Node 内置 `node:test`（零新增依赖），跑法 `npm test --prefix desktop`。
- **PathGuard 是执行层防线**；审计是记录层，二者不可互相替代。

## 七、目录树浏览与文件名索引

### 7.1 浏览（`fs:list`）

单层懒加载，返回元数据；前端 `/files` 页展开节点时再调。**不做**前端递归全量拉取。

### 7.2 索引（`fs:scan` → `POST /files/index`）

- 扫描在主进程（有 FS 权限），分页返回；渲染进程循环拉取并批量提交后端，**进度可见、可取消**。
- **增量（TD-33 已销 2026-12-13）**：首轮全量走查并收集缓存（目录 mtimeMs + 子目录名 + 文件条目，只存相对路径），落 `userData/scan-cache/<rootId>.json`（version + realpath 双层校验，不符/损坏自动回退全量）。此后每轮走**目录 mtime 游标**：仍下钻**所有**子目录（每目录 stat 一次比 mtime——根目录剪枝会漏后代变更，不可取），mtime 未变的目录直接复用缓存文件条目（不 readdir、不逐文件 stat）；mtime 变了才重扫该目录，与缓存对比产出 `entries`（新增/元数据变化）与 `removed`（消失的文件 + 整棵被删子树的目录行/文件行），二者同窗口分页（nextCursor 按 max 计）。>5 万条截断时 `truncated:true` → `removed` 清空且不推进缓存。
- **防缓存前移**：缓存只在**全部页 POST 成功后**由前端调 `fs:scan-commit` 落盘——截断/取消/提交失败都不推进，最坏多扫一轮、不漏行；`roots:remove` 同步清缓存文件。
- **已知取舍**：纯内容修改不 bump 所在目录 mtime → 该文件 `size/mtime` 列滞后到目录下次条目变化（两列当前无消费方：全局搜索只用 name，界面展示走 `fs:list` 实时读盘；未来「最近打开/占用统计」需配 watcher 或按需全量）。
- 后端落 `file_nodes` 表（0007 迁移）：

```python
class FileNode(Base):                    # 非用户编辑实体，不走 Baseline 版本
    __tablename__ = "file_nodes"
    id            # int PK
    owner_id      # int，指数
    root_id       # FK file_roots.id，CASCADE
    rel_path: str(1000)   # 相对根的路径（不存绝对路径）
    name: str(255)        # 文件名（搜索主键）
    is_dir: bool
    size: int | None
    mtime: datetime | None
    indexed_at    # 本次扫描时间
    # 唯一：(root_id, rel_path)；索引：(owner_id, name)
```

- 落库是**增量覆盖**：`FileIndexSubmit.mode` 缺省 `full`（M2 全量语义：final=True 时删除该根下本轮未出现的行）；`incremental` 的 final **跳过全量 diff**，只应用显式 `removed` 删除（先删后 upsert，仍 touch_scan + reindex）。
- **只索引文件名与元数据，不读内容**（SECURITY §五；内容索引是显式开关，P2）。

## 八、审计（`fs.open` 全量留痕）

- 主进程对每次 `fs:open-path` / `fs:show-item` / `fs:list` / `fs:scan` / `roots:remove` 返回 `{result: 'ok'|'denied', code?}`；渲染进程逐次上报（目录树展开、扫描、打开、移除都计）。
- 渲染进程把结果上报 `POST /api/v1/files/audit`（`__noQueue`，best-effort）→ 后端写 `audit_logs(action="fs.open", result, detail)`。
- `detail` 只记 `{op, root_label, rel_path}`——**不记完整绝对路径、不记文件内容**（SECURITY §五）。
- 审计写失败**不阻塞**操作（与 `audit.py` best-effort 语义一致）；防线是 PathGuard，审计用于事后追责与异常发现。

## 九、前端接入契约

```ts
// src/composables/useDesktopBridge.ts（新）
const bridge = window.workai            // undefined = Web/APP 形态
available = !!bridge?.fs
addRoot() / openPath(path) / showItem(path) / listDir(path) / scan(rootId) / audit(...)
```

- 所有调用统一 try/catch → `BridgeError { code }`，页面按 §六 拒绝码给可行动文案（如 `PATH_NOT_ALLOWED` → 「该路径不在已授权目录内，请先在文件管理中登记」）。
- `/projects` 卡片的「打开目录」按钮：`available && project.root_path` 双条件才可点；否则置灰并标原因（M2 起）。

## 十、验收口径（M2-C 收工前逐条跑）

1. 登记根目录后，`fs:list` 能展开 3 层目录；`fs:open-path` 打开资源管理器成功（实跑截图）。
2. `..\` 穿越与符号链接逃逸**各一条自动化用例**被拒（`PATH_NOT_ALLOWED`）；UNC 路径被拒（`PATH_DEVICE`）。
3. 未登记盘符的任意路径被拒且后端 `audit_logs` 出现 `fs.open/denied` 记录。
4. Web 形态（5173 dev）下所有文件按钮置灰标「桌面端可用」，点击无静默失败。
5. 扫描一个真实项目目录（≥500 文件）→ `file_nodes` 行数与磁盘一致（排除名单内目录），全局搜索能命中文件名。
6. 移除根后，相关 `file_nodes` 级联清理；根被改名后列表显示 stale 并可重新登记。

## 十一、口径决策（D-13～D-17）

| # | 决策 | 理由 |
| --- | --- | --- |
| D-13 | FS 特权只给 Electron 主进程，后端只存白名单副本与索引，**不直接扫盘** | SECURITY §五「特权唯一入口」；M5 后端上云后语义不变 |
| D-14 | 根目录登记只经系统对话框，渲染进程不能提交任意路径 | XSS 面收敛：桥不提供「设置任意根」的能力 |
| D-15 | 主进程副本 vs `file_roots` 表冲突时以副本执行为准，表用于跨端展示 | 执行层不信任可被 HTTP 篡改的数据 |
| D-16 | `file_nodes` 只存元数据、不读内容；扫描默认排除构建目录 | 隐私红线 + 防止把 node_modules 刷进库 |
| D-17 | Web/APP 形态文件功能置灰标注「桌面端可用」，不伪装可用 | 与工作中心「available:false 不渲染 0」同一原则 |

## 十二、本轮明确不做（防范围膨胀）

- 内容级全文索引（PDF/DOCX 正文抽取属资料库 `materials`，P1；文件内容索引 P2 显式开关）。
- `projects.open_command` 自定义命令执行（SECURITY §五：默认禁用，启用需固定参数白名单，留待有真实需求再开）。
- 文件监视（chokidar/watch）自动增量索引——TD-33 已把手动扫描降到增量（目录 mtime 游标，见 §七 7.2），watch 实时触发仍留 P1。
- 多根同时扫描、跨盘挂载点特殊处理。

## 十三、技术债登记

| # | 事项 | 处置 |
| --- | --- | --- |
| TD-33（已销 2026-12-13） | 增量扫描用 mtime 游标替代全量 diff（大目录 10k+ 文件的重复扫描成本） | **已落地（P1）**：目录 mtime 游标剪枝 + `fs:scan-commit` 提交确认 + 后端 `mode/removed` 增量契约，详见 §七 7.2；实测 10k 文件/1040 目录热态 **556ms → 38ms（14.6x）**；监视（watch）仍留 P1 |
| TD-34（新登） | 多设备 `file_roots` 冲突（两台机器同一路径含义不同） | 随 M4b 多用户/多设备同步设计裁决；M2 单机形态不阻塞 |