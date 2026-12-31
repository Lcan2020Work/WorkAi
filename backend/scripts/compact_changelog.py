"""change_log 压缩作业（M5-E / PROD §5.5 / ADR-004 代价）。

用法：
    python scripts/compact_changelog.py              # 按 CHANGELOG_RETENTION_DAYS（默认 180 天）压缩
    python scripts/compact_changelog.py --dry-run    # 只统计不删除（先看会删多少）
    python scripts/compact_changelog.py --days 90
    python scripts/compact_changelog.py --db data/xxx.db   # 指定库（默认读 Settings）

宿主 cron（每日 03:30，走容器内脚本——镜像已 COPY scripts，见 backend/Dockerfile）：
    30 3 * * * cd /opt/workai && docker compose -f compose.prod.yml exec -T backend python scripts/compact_changelog.py >> /var/log/workai-compact.log 2>&1

保留规则（见 app/shared/sync/compaction.py）：窗口内全部行 + 每实体最新一条 + 全部 delete 墓碑；
删除不重置自增序列；被删最大游标写入 app_settings['sync.min_cursor']，客户端据此判定跳窗。
退出码：0 成功 / 1 数据库错误 / 2 参数非法。
"""

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="change_log 压缩：窗口内 + 每实体最新 + delete 墓碑")
    parser.add_argument(
        "--days", type=int, default=None, help="保留窗口天数（默认 Settings.changelog_retention_days）"
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计不删除")
    parser.add_argument("--db", default=None, help="覆盖 DATABASE_PATH（相对 backend/ 解析）")
    args = parser.parse_args(argv)

    if args.db:
        # 必须在导入 app.db.* 之前落位：engine 模块级读 Settings
        os.environ["DATABASE_PATH"] = args.db
        os.environ.pop("DATABASE_URL", None)

    from app.core.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    days = settings.changelog_retention_days if args.days is None else args.days
    if days <= 0:
        print("FAIL: --days/CHANGELOG_RETENTION_DAYS 必须 > 0", file=sys.stderr)
        return 2

    from app.db.engine import session_scope
    from app.shared.sync.compaction import compact_change_log

    try:
        with session_scope() as session:
            stats = compact_change_log(session, retention_days=days, dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001 —— CLI 出口把异常翻成退出码，不吐半屏栈
        print(f"FAIL: 压缩失败：{exc}", file=sys.stderr)
        return 1
    print(json.dumps({"db": str(settings.sqlite_abspath), **stats}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
