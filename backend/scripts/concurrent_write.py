"""50 并发写压测（M5-E / PROD §5.5 / NFR「50 并写无 SQLITE_BUSY」）。

口径：
  - 默认隔离临时库（复用 load_replay.make_client 同一道生产库拦截闸门），进程内 ASGI；
  - `--live http://...` 打真在跑的服务（**会写它的库**，只在你确认之后用；单机形态无需鉴权，
    开了 AUTH_ENABLED 的服务需自备反向代理/令牌，不在本脚本职责内）；
  - 每轮起 workers 个并发线程各自 `POST /api/v1/tasks`，等本轮全部落定再开下一轮——
    这就是「50 并发写 × N 轮」的形状：同时争 SQLite 单写者 + WAL 排队（busy_timeout=5000ms）；
  - 断言：无一条 `SQLITE_BUSY` / `database is locked`，也无其它失败；记录 P50/P95 耗时。

退出码：0 通过 / 1 有 BUSY 或失败 / 2 参数非法。
"""

import argparse
import json
import shutil
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

SCRIPTS = Path(__file__).resolve().parent
BACKEND = SCRIPTS.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(SCRIPTS))  # 复用 load_replay 的隔离库模式（同目录 import）

PostFn = Callable[[str], tuple[int, str]]


def classify(status: int, body: str, exc: Optional[BaseException]) -> str:
    """把一次写请求归类为 ok / busy / other（busy 是 NFR 卡口的唯一主角）。"""
    blob = f"{exc}" if exc is not None else body
    lowered = blob.lower()
    if "database is locked" in lowered or "sqlite_busy" in lowered:
        return "busy"
    if exc is not None:
        return "other"
    if 200 <= status < 300:
        return "ok"
    return "other"


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def _fire(post: PostFn, worker: int, round_idx: int) -> tuple[str, float]:
    title = f"并发压测 w{worker:02d}-r{round_idx}"
    started = time.perf_counter()
    status, body, exc = 0, "", None
    try:
        status, body = post(title)
    except Exception as err:  # noqa: BLE001 —— 单请求异常归入统计，不打崩整轮
        exc = err
    return classify(status, body, exc), (time.perf_counter() - started) * 1000.0


def _client_post(client) -> PostFn:
    def post(title: str) -> tuple[int, str]:
        resp = client.post("/api/v1/tasks", json={"title": title})
        return resp.status_code, resp.text

    return post


def _live_post(api_base: str) -> PostFn:
    # 与 DEPLOYMENT §3 约定一致：本机测试脚本显式禁用系统代理，避免回环请求被公司代理劫走
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(title: str) -> tuple[int, str]:
        req = urllib.request.Request(
            f"{api_base}/tasks",
            data=json.dumps({"title": title}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(req, timeout=60) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", "replace")

    return post


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="50 并发写 × N 轮：断言无 SQLITE_BUSY")
    parser.add_argument("--workers", type=int, default=50, help="并发写线程数（默认 50，NFR 口径）")
    parser.add_argument("--rounds", type=int, default=5, help="轮数（默认 5 → 250 次写）")
    parser.add_argument("--live", default=None, help="打真实服务（会写它的库），不填则用隔离临时库")
    args = parser.parse_args(argv)
    if args.workers < 1 or args.rounds < 1:
        print("FAIL: --workers/--rounds 必须 >= 1", file=sys.stderr)
        return 2

    stack = tmp = None
    cleanup_engine = None
    if args.live:
        post = _live_post(args.live.rstrip("/") + "/api/v1")
        mode = f"live HTTP → {args.live}（**写的是该服务的库**）"
    else:
        from load_replay import _dispose_engine, make_client

        client, tmp, stack = make_client()
        cleanup_engine = _dispose_engine
        post = _client_post(client)
        mode = "隔离临时库（进程内 ASGI，50 线程共享同一引擎与连接池）"

    total = args.workers * args.rounds
    print(f"口径：{mode}")
    print(f"负载：{args.workers} 并发 × {args.rounds} 轮 = {total} 次 POST /api/v1/tasks\n")

    outcomes: list[tuple[str, float]] = []
    started = time.perf_counter()
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for round_idx in range(1, args.rounds + 1):
                futures = [pool.submit(_fire, post, worker, round_idx) for worker in range(args.workers)]
                outcomes.extend(future.result() for future in futures)
    finally:
        if stack is not None:
            stack.close()
        if cleanup_engine is not None:
            cleanup_engine()
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)

    elapsed = time.perf_counter() - started
    counts = Counter(kind for kind, _ in outcomes)
    latencies = [ms for _, ms in outcomes]
    summary = {
        "mode": "live" if args.live else "isolated",
        "workers": args.workers,
        "rounds": args.rounds,
        "total": total,
        "ok": counts.get("ok", 0),
        "busy": counts.get("busy", 0),
        "other": counts.get("other", 0),
        "elapsed_s": round(elapsed, 3),
        "p50_ms": round(_percentile(latencies, 0.50), 1),
        "p95_ms": round(_percentile(latencies, 0.95), 1),
        "max_ms": round(max(latencies) if latencies else 0.0, 1),
    }
    print(json.dumps(summary, ensure_ascii=False))
    ok = summary["ok"] == total and summary["busy"] == 0 and summary["other"] == 0
    print(
        f"结论：{'PASS' if ok else 'FAIL'} —— "
        f"ok {summary['ok']}/{total}，SQLITE_BUSY {summary['busy']}，其它失败 {summary['other']}；"
        f"P95 {summary['p95_ms']}ms"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
