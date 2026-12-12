"""搜索索引闸门对账（TD-35）：七实体 live 行 vs `search_index` 的 id 级核对。

为什么单独一个脚本：`search_index`（FTS5）是派生数据（D-20），由服务层钩子维护；
直接改库、还原旧备份、或钩子漏调都会留下两类病——「索引缺席」（实体在、搜索丢结果）
与「幽灵行」（实体已删、索引仍命中）。与 bridge_logs.py 同族：可重复执行、
默认只读、退出码直接进 quality_gate。

用法：
    python scripts/check_search_index.py          # 只读对账（闸门默认路径）
    python scripts/check_search_index.py --fix    # 有漂移则全量重建后复查（写库，显式 opt-in）

退出码：0=一致 / 2=有漂移（同 bridge_logs 口径）/ 1=库或表缺失
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402


def _report(report: dict) -> int:
    """打印各域对账结果，返回漂移域数。"""
    drifted = 0
    for entity, r in report.items():
        bad = r["missing"] or r["orphan"] or r["malformed"]
        print(f"  {entity:<11} live={r['expected']:<5} index={r['actual']:<5} {'DRIFT' if bad else 'OK'}")
        if r["missing"]:
            print(f"    索引缺席（搜索丢结果）：{r['missing'][:20]}")
        if r["orphan"]:
            print(f"    幽灵行（实体已删/不存在）：{r['orphan'][:20]}")
        if r["malformed"]:
            print(f"    entity_id 脏行：{r['malformed'][:20]}")
        drifted += 1 if bad else 0
    return drifted


def main() -> int:
    parser = argparse.ArgumentParser(description="search_index 对账（TD-35）")
    parser.add_argument("--fix", action="store_true", help="有漂移则 reindex_all 全量重建（写库）")
    args = parser.parse_args()

    settings = get_settings()
    path = settings.sqlite_abspath
    if not path.exists():
        print(f"数据库不存在：{path}")
        return 1

    import sqlite3

    conn = sqlite3.connect(path)
    try:
        has_index = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_index'"
        ).fetchone()
    finally:
        conn.close()
    if not has_index:
        print("search_index 不存在（迁移未跑？0007_info_domain）")
        return 1

    from app.db.uow import UnitOfWork
    from app.services import search_service

    print(f"库文件：{path}")
    with UnitOfWork() as uow:
        report = search_service.audit(uow)
    drifted = _report(report)
    if not drifted:
        print("结论：一致")
        return 0

    if not args.fix:
        print("结论：有漂移 —— 运行 --fix 或 POST /api/v1/search/reindex 重建")
        return 2

    print("\n--fix：search_index 全量重建（写库）")
    with UnitOfWork() as uow:
        counts = search_service.reindex_all(uow)
    print("重建完成：", counts)
    with UnitOfWork() as uow:
        report = search_service.audit(uow)
    drifted = _report(report)
    if drifted:
        print("结论：重建后仍有漂移（实体表本身有脏数据？）")
        return 2
    print("结论：修复后一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())