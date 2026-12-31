"""重放压测（M0-B / TD-16）：验证 NFR「断网 1000 条写操作重放 < 15s」。

用法：
    python scripts/load_replay.py                     # 默认 1000 条，隔离临时库，进程内 ASGI
    python scripts/load_replay.py --ops 5000 --budget 60
    python scripts/load_replay.py --live http://127.0.0.1:8000   # 打真在跑的服务

**默认绝不碰生产库**：压测会在库里留下上千行数据，写到 `backend/data/worklog_data.db`
上既清不干净也会污染同步游标。所以默认路径是「临时目录建库 → 压完即弃」，
跟 `tests/conftest.py` 同一个思路（环境变量必须在 import app 之前设好）。

`--live` 是另一条路：它打真实 HTTP，**会写那个服务连的库**，只在你确认之后再用。
两种口径的差别要如实说明——进程内 ASGI 省掉了网络往返与 uvicorn 的编解码，
所以它测的是**服务端处理成本**；要测端到端体验得用 `--live`。报告里会标出口径。

寻址口径（实测纠正，别照字面理解 `ref_uuid`）：`ref_uuid` 只是**客户端侧**的关联句柄。
服务端 `shared/sync/service._require_target` 只认 `entity_id`，`_locate` 里那条
`client_uuid / ref_uuid` 解析路径**仅用于幂等命中时回认实体**，不参与 apply 分支。
所以真实客户端（`stores/offline.ts::settle`）的做法是：先从 create 的返回里拿到
`entity_id` 回填给依赖操作，再发下一批。本脚本照这个口径**分两阶段**发；
把 create 和它的后续修改塞进同一批是错的——那 50% 的操作会拿到
`SYNC_OP_TARGET_MISSING`，量到的只是失败分支的耗时，NFR 就成了假绿。
"""

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PRODUCTION_DB = (BACKEND / "data" / "worklog_data.db").resolve()
BATCH_CAP = 200  # shared/sync/schemas.py 里 ops 的硬上限（客户端按它拆批，属协议契约）
CREATE_RATIO = 0.5
KINDS = ("update", "focus", "delete")


def build_plan(count: int) -> tuple[list[dict], list[dict]]:
    """按比例造一批「客户端早就排队等着发」的操作。

    返回 (新建批, 依赖批)。依赖批用 `_ref` 记下它指向哪个离线新建的实体，
    真正的 `entity_id` 要等第一阶段服务端回填——这正是真实离线队列的形状。
    """
    n_create = max(1, round(count * CREATE_RATIO))
    creates: list[dict] = []
    refs: list[str] = []
    for i in range(n_create):
        ref = str(uuid.uuid4())
        refs.append(ref)
        creates.append(
            {
                "client_op_id": str(uuid.uuid4()),
                "entity": "task",
                "op": "create",
                "ref_uuid": ref,
                "client_uuid": ref,
                "payload": {"title": f"压测任务 {i}", "priority": "normal", "project": "压测项目"},
            }
        )

    rest = count - len(creates)
    dependents: list[dict] = []
    targets = list(refs)
    for i in range(rest):
        if not targets:
            break
        ref = targets[i % len(targets)]
        kind = KINDS[i % len(KINDS)]
        if kind == "delete":
            # 删掉就从候选池摘走：后续再往已软删实体上打会算 failed，
            # 那是语义正确但会稀释计时，压测里不想要这种噪声。
            targets.remove(ref)
        op = {"client_op_id": str(uuid.uuid4()), "entity": "task", "op": kind, "entity_id": None, "_ref": ref}
        if kind == "update":
            # 与 offline.ts::toPushOp 一致：只有 create/update 带 payload，focus/delete 带 null
            op["payload"] = {"status": "doing", "detail": f"压测第 {i} 次修改"}
        elif kind == "focus":
            op["payload"] = None
            op["minutes"] = 5
            op["kind"] = "focus"
        else:
            op["payload"] = None
        dependents.append(op)
    return creates, dependents


def chunks(items: list[dict], size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def wire(op: dict) -> dict:
    """去掉内部句柄，得到线上形态。"""
    return {k: v for k, v in op.items() if k != "_ref"}


def make_client(db_path: Path | None = None):
    """临时库 + TestClient（含 lifespan，建表与启动自愈都会跑）。

    `db_path` 是给 `crash_drill.py` 留的口子：它要把子进程写到**一个父进程知道的库**，
    强杀后才能去验那份文件。默认不传 = 自己建临时目录，用完即删。
    """
    if db_path is not None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp, target = None, db_path
    else:
        tmp = Path(tempfile.mkdtemp(prefix="workai-load-"))
        target = tmp / "load.db"
    os.environ["DATABASE_PATH"] = str(target)
    os.environ.pop("DATABASE_URL", None)
    sys.path.insert(0, str(BACKEND))

    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import app

    path = Path(get_settings().sqlite_abspath)
    if path.resolve() == PRODUCTION_DB:  # 与 conftest 同一道闸：宁可拒启动也不写真库
        raise SystemExit(f"拦截：压测不允许连生产库 {path}")
    print(f"隔离库：{path}")
    # 上千次调用会把 HTTP 日志刷满屏，盖过压测自己的读数；M5-E 起访问日志（workai.access）
    # 与慢请求告警（workai.http）也一并静音——压测本身要读的是下面自己的统计行
    for name in ("httpx", "httpx2", "httpcore", "workai.access", "workai.http"):
        logging.getLogger(name).setLevel(logging.WARNING)

    # 必须进上下文管理器：lifespan 里挂着 init_db / init_models / 模板物化，
    # 直接 TestClient(app) 不跑 lifespan，建表都不会发生（tests/conftest.py 同一条）。
    stack = ExitStack()
    client = stack.enter_context(TestClient(app))
    return client, tmp, stack


def _dispose_engine() -> None:
    """不 dispose，Windows 上临时库文件句柄不释放，目录就删不干。净是坑。"""
    from app.db import engine as engine_mod

    if engine_mod._engine is not None:
        engine_mod._engine.dispose()
        engine_mod._engine = None
        engine_mod._session_factory = None


def main() -> int:
    ap = argparse.ArgumentParser(description="同步重放压测")
    ap.add_argument("--ops", type=int, default=1000, help="重放多少条写操作（默认 1000）")
    ap.add_argument("--batch", type=int, default=BATCH_CAP, help=f"每批条数（服务端上限 {BATCH_CAP}）")
    ap.add_argument(
        "--budget", type=float, default=15.0, help="NFR 预算秒数（超了给退出码 3，配 --strict 才判 1）"
    )
    ap.add_argument("--live", help="打真实服务（会写它的库），不填则用隔离临时库")
    ap.add_argument("--db", help="指定隔离库路径（给崩溃演练留的口子），仍拒绝生产库")
    ap.add_argument(
        "--strict",
        action="store_true",
        help="把超预算也判为失败（退出码 1）。默认超预算只给退出码 3，让人定夺",
    )
    ap.add_argument(
        "--warmup",
        type=int,
        default=60,
        help="先跑这么多条但不进判定，只为把页缓存与连接池先跑热；0 = 关（复现冷启动）",
    )
    args = ap.parse_args()

    if args.batch < 1 or args.batch > BATCH_CAP:
        print(f"--batch 需在 1~{BATCH_CAP} 之间（超过就是撞 shared/sync/schemas.py 的硬校验）")
        return 2

    creates, dependents = build_plan(args.ops)
    dev = {"X-Device-Id": "load-device"}
    stack = None

    if args.live:
        import urllib.error
        import urllib.request

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        api = f"{args.live.rstrip('/')}/api/v1"
        mode = f"live HTTP → {api}（**写的是该服务的库**）"

        def call(req, timeout):
            """把 socket 层的报错翻成人能决策的一句话。

            裸 traceback 在这里最没用：它出现时压测一条都还没发出去，
            人要的是「服务没起 / 端口错了 / 代理劫了」这三选一，不是一屏栈。
            """
            try:
                with opener.open(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                raise SystemExit(
                    f"live 调用被拒 {req.full_url} → HTTP {exc.code}：{exc.read().decode()[:200]}"
                )
            except OSError as exc:
                raise SystemExit(
                    f"live 连不上 {req.full_url}：{exc}\n"
                    f"确认服务在跑且端口对（`--live` 走真实 HTTP，进程内那条路不需要它）"
                )

        def push(batch):
            req = urllib.request.Request(
                f"{api}/sync/push",
                data=json.dumps({"device_id": "load-device", "ops": batch}).encode(),
                method="POST",
                headers={**dev, "Content-Type": "application/json"},
            )
            return call(req, 60)["data"]

        def state():
            req = urllib.request.Request(f"{api}/sync/state", headers=dev)
            return call(req, 30)["data"]
    else:
        client, tmp, stack = make_client(Path(args.db) if args.db else None)
        mode = "隔离临时库（进程内 ASGI，测服务端处理成本）"

        def push(batch):
            return client.post(
                "/api/v1/sync/push", json={"device_id": "load-device", "ops": batch}, headers=dev
            ).json()["data"]

        def state():
            return client.get("/api/v1/sync/state", headers=dev).json()["data"]

    mix = {}
    for o in dependents:
        mix[o["op"]] = mix.get(o["op"], 0) + 1
    total = len(creates) + len(dependents)
    print(f"口径：{mode}")
    if args.live:
        # 开工前先摸一次：游标不是 0 说明这个库上已有数据。不影响判定
        # （分桶本来就按每批响应增量累计，游标只校“至少推进了 applied 那么多”），
        # 但让人知道重放会落在一份已有历史上，别误以为是干净环境。
        base_cursor = int(state()["server_cursor"])
        if base_cursor:
            print(f"提醒：目标服务已有游标 {base_cursor}（库里不是空的）。")
    print(
        f"负载：{total} 条（create {len(creates)} / "
        f"{' / '.join(f'{k} {v}' for k, v in sorted(mix.items()))}），每批 {args.batch} 条\n"
    )

    def send(items_create, items_dep):
        """按真实客户端的两阶段口径发一轮，返回 (耗时, 分桶, ref→id)。

        拆成函数而不是内联循环，是为了能让它**不带计量**地先跑一轮预热：
        同一台机器上实测过 5.6s / 11.9s / 22.0s 三个数，差异全在页缓存与
        首次建库上，不是服务端处理成本。拿冷启动的数字去卡 NFR 只会得到
        偶发红灯，而偶发红灯的闸门等于没有闸门。
        """
        buckets = {"applied": 0, "duplicates": 0, "conflicts": 0, "failures": 0}
        ref2id: dict[str, int] = {}

        def add(data):
            for key in buckets:
                buckets[key] += int(data.get(key) or 0)

        started = time.perf_counter()
        for batch in chunks(items_create, args.batch):
            data = push([wire(o) for o in batch])
            add(data)
            for r in data["results"]:
                if r["op"] == "create" and r.get("entity_id") and r.get("ref_uuid"):
                    ref2id[r["ref_uuid"]] = r["entity_id"]
        create_elapsed = time.perf_counter() - started

        for o in items_dep:
            if o["_ref"] in ref2id:
                o["entity_id"] = ref2id[o["_ref"]]
        for batch in chunks(items_dep, args.batch):
            add(push([wire(o) for o in batch]))
        return time.perf_counter() - started, buckets, ref2id, create_elapsed

    if args.warmup > 0:
        w_elapsed, _, _, _ = send(*build_plan(args.warmup))
        print(f"预热：{args.warmup} 条 / {w_elapsed:.2f}s（不进判定，只为先把缓存与连接池跑热）\n")

    elapsed, bucket_totals, ref2id, create_elapsed = send(creates, dependents)

    cursor_after = int(state()["server_cursor"])
    missing = [o for o in dependents if o["_ref"] not in ref2id]
    if missing:
        print(f"异常：{len(missing)} 条依赖操作没拿到服务端 id，第一阶段就有问题")
    rate = total / elapsed if elapsed else float("inf")
    print(f"首轮重放：{elapsed:.2f}s（其中新建阶段 {create_elapsed:.2f}s）  {rate:,.0f} ops/s")
    print(f"分桶：{bucket_totals}")
    print(f"id 回填：{len(ref2id)}/{len(creates)} 个新建实体")
    print(f"服务端游标：{cursor_after}")

    # NFR 的「1000 条」必须真被服务端**应用**过；一半失败也照样「快」，那种数字没意义
    slow = elapsed >= args.budget
    sound = (
        bucket_totals["applied"] > 0
        and bucket_totals["failures"] == 0
        and bucket_totals["conflicts"] == 0
        and cursor_after >= bucket_totals["applied"]
        and not missing
    )

    # ── 第二轮整批重放：幂等必须生效，且**不允许再推进游标** ──
    replay_start = time.perf_counter()
    replay = {"applied": 0, "duplicates": 0, "conflicts": 0, "failures": 0}
    for batch in chunks(creates + dependents, args.batch):
        data = push([wire(o) for o in batch])
        for key in replay:
            replay[key] += int(data.get(key) or 0)
    replay_elapsed = time.perf_counter() - replay_start
    cursor_replayed = int(state()["server_cursor"])
    print(f"整批重放：{replay_elapsed:.2f}s  分桶 {replay}  游标 {cursor_after} → {cursor_replayed}")

    idempotent = replay["applied"] == 0 and replay["duplicates"] == total and cursor_replayed == cursor_after
    print(
        f"\n判定：耗时 {elapsed:.2f}s / 预算 {args.budget}s → "
        f"{'超预算' if slow else '达标'}"
        f"；数据正确性 → {'通过' if sound else '不通过'}"
        f"；重放幂等且游标不推进 → {'通过' if idempotent else '不通过'}"
    )

    if stack is not None:
        stack.close()
        _dispose_engine()
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            # --db 指的那份不归本脚本清理（有人在看它的结果）
            print(f"保留库：{os.environ['DATABASE_PATH']}")

    if not sound or not idempotent:
        print("结论：不通过——这是正确性问题，与机器快慢无关")
        return 1
    if slow:
        print(f"结论：正确性达标，但 NFR 耗时超预算（{elapsed:.1f}s ≥ {args.budget}s），不判红。")
        print("      为什么不拿耗时当硬闸：同一份代码实测静置机器 5.5~7s、")
        print("      有背景负载时 12~22s——差四倍，拿它做硬闸只会得到偶发红灯。")
        print("      发布前请在空闲机器上带 --strict 复核一次并把数字记进 iterations/M0-B.md。")
        return 1 if args.strict else 3
    print("结论：达标（TD-16 可销）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
