"""双写桥运维脚本：旧 `log_entries` ↔ 新 `tasks` + `change_log` 的对账与修补。

用法：
    python scripts/bridge_logs.py                # 看漂移（不改数据）
    python scripts/bridge_logs.py --one 12       # 只桥接指定 log_id
    python scripts/bridge_logs.py --all          # 补结构性漂移（不设启动上限）
    python scripts/bridge_logs.py --reconcile    # 内容级全量比对（绕过接口改过库之后用）

为什么单独一个脚本：运行期挂钩只覆盖「通过接口发生的写」。直接改库、还原旧备份、
或桥接自身异常留下的缺口，需要一条可重复执行、幂等的对账入口。
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.services import log_bridge  # noqa: E402


def _counts() -> tuple[int, int, int]:
    import sqlite3

    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        logs = conn.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0]
        tasks = conn.execute("SELECT COUNT(*) FROM tasks WHERE deleted_at IS NULL").fetchone()[0]
        bridged = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE client_uuid LIKE 'legacy:%'"
        ).fetchone()[0]
        return logs, tasks, bridged
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="旧记录 → tasks/change_log 双写桥对账")
    parser.add_argument("--one", type=int, help="只桥接指定 log_entries.id")
    parser.add_argument("--all", action="store_true", help="补全结构性漂移（不限条数）")
    parser.add_argument("--reconcile", action="store_true", help="内容级全量比对（慢）")
    args = parser.parse_args()

    logs, tasks, bridged = _counts()
    print(f"当前：log_entries={logs}  tasks(可见)={tasks}  已桥接(legacy:*)={bridged}")

    if args.one is not None:
        outcome = log_bridge.sync_log(args.one)
        print(f"log #{args.one} → {outcome}")
        return 0

    gaps = log_bridge.drift()
    print(f"漂移：待补桥 {len(gaps['missing'])} 条，孤儿 {len(gaps['orphan'])} 条"
          f"（另有 {len(gaps['tombstoned'])} 条已是墓碑，不算漂移）")
    if gaps["missing"]:
        print("  missing =", gaps["missing"][:20], "..." if len(gaps["missing"]) > 20 else "")
    if gaps["orphan"]:
        print("  orphan  =", gaps["orphan"][:20], "..." if len(gaps["orphan"]) > 20 else "")
    if gaps["tombstoned"]:
        print("  墓碑      =", gaps["tombstoned"][:20], "..." if len(gaps["tombstoned"]) > 20 else "")

    if not (args.all or args.reconcile):
        return 0 if not gaps["missing"] and not gaps["orphan"] else 2

    if args.reconcile:
        print("全量比对 →", log_bridge.reconcile())
    print("补齐结构 →", log_bridge.resync_links(limit=None))
    logs, tasks, bridged = _counts()
    print(f"完成：log_entries={logs}  tasks(可见)={tasks}  已桥接(legacy:*)={bridged}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
