"""每日作业手动兜底（AI助手与数据管理 §5.3；L-03 / L-04 走查用）。

与 keeper（template_runner 扩展，M4b-C）共用 `app.services.jobs.run`，不允许两套实现。

用法：
    python scripts/run_job.py --name overdue_alerts
    python scripts/run_job.py --name review_reminder --date 2026-12-09 --force
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import jobs  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="手动执行每日作业（幂等，与 keeper 同源）")
    parser.add_argument("--name", required=True, choices=jobs.JOB_NAMES)
    parser.add_argument("--date", help="目标本地日 YYYY-MM-DD（默认今日）")
    parser.add_argument("--force", action="store_true", help="忽略幂等标记重跑")
    args = parser.parse_args()

    try:
        day = date.fromisoformat(args.date) if args.date else None
    except ValueError:
        parser.error(f"非法日期：{args.date}（须为 YYYY-MM-DD）")

    result = jobs.run(args.name, day, force=args.force)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())