r"""崩溃强杀演练（M0 红线 4）：写到一半 kill -9，验证库不坏、游标不错位。

为什么值得单独立一个脚本：WAL + 「每操作独立事务」这套设计，平时跑绿只说明
**顺利路径**没问题；它真正的卖点是异常路径——进程被硬杀、机器断电、容器被删。
这类场景下最可怕的不是丢那一条未提交的写（那本来就该丢），而是：
  - 库文件损坏（打不开 / quick_check 报错）；
  - 业务行落了一半，但变更流里没有它 → 客户端游标已经越过，**永远同步不到**；
  - 反过来：变更流有记录，业务行却不存在 → 客户端按流回放时凭空造出幽灵任务。
这三条在顺利路径的用例里一个都测不到，所以只能靠真杀进程。

杀法：`Popen.kill()` 在 Windows 上就是 `TerminateProcess`——不跑 atexit、不跑
finally、不给 SQLite 任何 checkpoint 的机会，语义等同 POSIX 的 SIGKILL。
用 `proc.terminate()` 反而不对：POSIX 下它是 SIGTERM，会被 uvicorn 抓住做优雅退出，
那就不是在测崩溃了。

判定分两层：
  1. 文件层（只信 sqlite3）：quick_check / integrity_check / journal_mode；
  2. 协议层（起一个新 app 实例把变更流拉干）：拉到的条数 == COUNT(*)，
     且末游标 == MAX(id)——这才是「客户端不会错位」的可执行定义。

用法：
    python scripts/crash_drill.py                  # 默认写到 ~120 条时杀
    python scripts/crash_drill.py --rows 400 --keep
"""

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PRODUCTION_DB = (BACKEND / "data" / "worklog_data.db").resolve()


def count_changes(db: Path) -> int:
    """从**外部**看子进程写到哪了。表还没建起来时返回 -1，让调用方继续等。"""
    if not db.exists():
        return -1
    try:
        conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)
    except sqlite3.Error:
        return -1
    try:
        return int(conn.execute("SELECT COUNT(*) FROM change_log").fetchone()[0])
    except sqlite3.Error:
        return -1
    finally:
        conn.close()


def spawn_writer(db: Path, ops: int) -> subprocess.Popen:
    """让子进程持续往指定库写（复用压测脚本，避免这里再造一套造数逻辑）。"""
    env = dict(os.environ, DATABASE_PATH=str(db))
    env.pop("DATABASE_URL", None)
    return subprocess.Popen(
        [
            sys.executable,
            str(BACKEND / "scripts" / "load_replay.py"),
            "--ops",
            str(ops),
            "--batch",
            "20",
            "--db",
            str(db),
        ],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def kill_and_wait(proc: subprocess.Popen) -> tuple[int, float]:
    start = time.perf_counter()
    proc.kill()  # TerminateProcess / SIGKILL：没有清理机会，正是我们要的崩溃
    try:
        code = proc.wait(timeout=15)
    except subprocess.TimeoutExpired:  # noqa: F841
        proc.terminate()
        code = proc.wait(timeout=15)
    return code, time.perf_counter() - start


def file_layer(db: Path) -> tuple[bool, dict]:
    conn = sqlite3.connect(db)
    try:
        quick = conn.execute("PRAGMA quick_check").fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        rows = conn.execute("SELECT COUNT(*), MIN(id), MAX(id) FROM change_log").fetchone()
        total, min_id, max_id = int(rows[0]), int(rows[1] or 0), int(rows[2] or 0)
        tasks = int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
        # 变更流里指向不存在任务的条目（客户端回放会凭空造幽灵）
        orphans = int(
            conn.execute(
                "SELECT COUNT(*) FROM change_log cl WHERE cl.entity_type = 'task' "
                "AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.id = CAST(cl.entity_id AS INTEGER))"
            ).fetchone()[0]
        )
        # 业务行版本与流里最后一条对不上 = 落了一半（最危险的那类）
        drift = int(
            conn.execute(
                "SELECT COUNT(*) FROM tasks t JOIN ("
                "  SELECT CAST(entity_id AS INTEGER) AS tid, MAX(version_after) AS v"
                "  FROM change_log WHERE entity_type = 'task' AND version_after IS NOT NULL"
                "  GROUP BY tid) c ON c.tid = t.id WHERE t.version <> c.v"
            ).fetchone()[0]
        )
    finally:
        conn.close()

    facts = {
        "quick_check": quick,
        "integrity_check": integrity,
        "journal_mode": journal,
        "changes": total,
        "min_id": min_id,
        "max_id": max_id,
        "holes": max_id - total - (min_id - 1),
        "tasks": tasks,
        "orphans": orphans,
        "version_drift": drift,
    }
    ok = quick == "ok" and integrity == "ok" and min_id == 1 and orphans == 0 and drift == 0 and total > 0
    return ok, facts


def protocol_layer(db: Path, db_total: int, db_max: int) -> tuple[bool, dict]:
    """换一个新进程（干净 engine）把变更流从 0 拉干，看客户端会不会被落下东西。

    这是「游标不错位」的可执行定义：不是数据库自己声称没洞，而是
    一个从零开始的客户端能拿到**每一条**已提交变更，并且落在末端游标上。
    """
    os.environ["DATABASE_PATH"] = str(db)
    os.environ.pop("DATABASE_URL", None)
    sys.path.insert(0, str(BACKEND))

    import logging

    from fastapi.testclient import TestClient

    from app.db import engine as engine_mod
    from app.main import app

    logging.getLogger("httpx2").setLevel(logging.WARNING)

    delivered = 0
    cursor = 0
    pages = 0
    hang = False
    with ExitStack() as stack:
        client = stack.enter_context(TestClient(app))
        while True:
            data = client.get("/api/v1/sync/changes", params={"since": cursor, "limit": 500}).json()["data"]
            delivered += len(data["changes"])
            pages += 1
            cursor = int(data["next_cursor"])
            if not data["has_more"]:
                break
            if pages > 200:  # 兜住游标不推进导致的死循环，别让人盯着卡死的终端
                hang = True
                break

    # 本进程刚刚为了拉流建了 engine，不 dispose 会握着那个库文件句柄，目录就删不干
    if engine_mod._engine is not None:
        engine_mod._engine.dispose()
        engine_mod._engine = None
        engine_mod._session_factory = None

    facts = {
        "delivered": delivered,
        "cursor": cursor,
        "pages": pages,
        "db_total": db_total,
        "db_max": db_max,
        "hang": hang,
    }
    return (not hang) and delivered == db_total and cursor == db_max, facts


def main() -> int:
    ap = argparse.ArgumentParser(description="崩溃强杀演练（M0 红线 4）")
    ap.add_argument("--rows", type=int, default=120, help="写到大约多少条时下手（默认 120）")
    ap.add_argument("--ops", type=int, default=20000, help="子进程总量，要远大于 --rows")
    ap.add_argument("--wait", type=float, default=90.0, help="等它写到 --rows 的上限秒数")
    ap.add_argument("--keep", action="store_true", help="保留崩溃现场目录，事后可手动验尸")
    args = ap.parse_args()

    if args.rows >= args.ops:
        print("--rows 要小于 --ops，否则可能自然跑完而不是被杀")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="workai-crash-"))
    db = tmp / "crash.db"
    print(f"现场：{db}")

    proc = spawn_writer(db, args.ops)
    deadline = time.perf_counter() + args.wait
    seen = -1
    while time.perf_counter() < deadline:
        if proc.poll() is not None:
            print(f"子进程自己退了（exit={proc.returncode}），没杀成，演练无效")
            shutil.rmtree(tmp, ignore_errors=True)
            return 1
        seen = count_changes(db)
        if seen >= args.rows:
            break
        time.sleep(0.05)
    else:
        print(f"等了 {args.wait}s 只写到 {seen} 条，环境太慢，加大 --wait 再试")
        proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)
        return 1

    code, kill_cost = kill_and_wait(proc)
    wal = db.with_suffix(db.suffix + "-wal")
    wal_size = wal.stat().st_size if wal.exists() else 0
    print(
        f"写入 {seen} 条后强杀：pid={proc.pid} exit={code} 收尾 {kill_cost * 1000:.0f}ms"
        f"；-wal 残留 {wal_size:,}B（非 0 说明真有未 checkpoint 的数据在门外）"
    )

    file_ok, facts = file_layer(db)
    print("\n文件层：")
    for key in ("quick_check", "integrity_check", "journal_mode"):
        print(f"  {key:16}= {facts[key]}")
    print(
        f"  {'change_log':16}= {facts['changes']} 条，游标 {facts['min_id']}..{facts['max_id']}"
        f"，空洞 {facts['holes']} 个"
    )
    print(f"  {'tasks':16}= {facts['tasks']}")
    print(f"  {'幽灵变更':14}= {facts['orphans']}")
    print(f"  {'版本错位':14}= {facts['version_drift']}")
    if facts["holes"]:
        print(
            "  说明：空洞来自被杀掉的未完成事务，SQLite 已回滚掉它；pull 语义是 id > since，"
            "客户端不会因此漏掉任何**已提交**的变更。"
        )

    proto_ok, proto = protocol_layer(db, facts["changes"], facts["max_id"])
    print("\n协议层（新进程从 0 拉干变更流）：")
    print(
        f"  拉到 {proto['delivered']} 条 / 库里 {proto['db_total']} 条，"
        f"{proto['pages']} 页，末游标 {proto['cursor']} vs MAX(id) {proto['db_max']}"
    )
    if proto["hang"]:
        print("  拉流过程中游标不推进，已强制跳出——这本身就是红灯。")

    if args.keep:
        print(f"\n现场已保留：{db}")
    else:
        shutil.rmtree(tmp, ignore_errors=True)

    if not file_ok or not proto_ok:
        print(f"\n结论：不通过（文件层 {'OK' if file_ok else 'BAD'} / 协议层 {'OK' if proto_ok else 'BAD'}）")
        print("提示：不通过时加 --keep 保留现场再验尸。")
        return 1
    print("\n结论：达标（M0 红线 4 可销）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
