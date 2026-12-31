"""24h 内存（RSS）曲线采集与 NFR 判定（M5-E / PROD §5.5 / SYSTEM §六 NFR）。

两条子命令（同一脚本，cron 与人工审计共用）：

1) 采集一次（默认）——宿主 cron 每 5 分钟跑一次，追加一行 CSV：
       */5 * * * * /usr/bin/python3 /opt/workai/backend/scripts/collect_rss.py --csv /var/lib/workai/rss.csv
   采样口径：`docker stats --no-stream --format '{{.MemUsage}}' <container>`
   （输出形如 `123.4MiB / 1.9GiB`，取斜杠前的当前用量）。

2) 判定（--report）——近 N 小时（默认 24h）样本 P95 与预算（默认 220MB，NFR）比较：
       python scripts/collect_rss.py --report --csv /var/lib/workai/rss.csv --hours 24 --budget-mb 220

为什么 --no-stream 一次即退：常驻轮询进程挂了没人知道；cron 每次起停，失败直接体现在
退出码与日志里，CSV 本身是一行一样本的可读事实（时间戳 UTC ISO + 两位小数 MB）。
退出码：采集 0 / 采集失败 2；report 达标 0 / 无样本或超标 1。
"""

import argparse
import csv
import json
import math
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

CSV_FIELDS = ("ts", "container", "rss_mb", "limit_mb")

# docker stats 的单位（十进制/二进制都见过，统一按 MiB 口径折算成 MB）
_UNIT_MB = {
    "b": 1.0 / (1024 * 1024),
    "kb": 1.0 / 1024,
    "kib": 1.0 / 1024,
    "mb": 1.0,
    "mib": 1.0,
    "gb": 1024.0,
    "gib": 1024.0,
    "tb": 1024.0 * 1024,
    "tib": 1024.0 * 1024,
}
_MEM_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]+)$")


def parse_mem_mb(text: str) -> float:
    """解析 docker stats 的 MemUsage 片段（如 `123.4MiB / 1.9GiB`）为当前用量 MB。"""
    head = (text or "").split("/", 1)[0].strip()
    match = _MEM_RE.match(head)
    if not match:
        raise ValueError(f"无法解析内存用量：{text!r}")
    unit = match.group(2).lower()
    if unit not in _UNIT_MB:
        raise ValueError(f"未知内存单位：{text!r}")
    return round(float(match.group(1)) * _UNIT_MB[unit], 3)


def p95(values: list[float]) -> float:
    """最近秩法 P95（不插值）：样本少时也稳定，与「95% 的采样点不超过该值」口径一致。"""
    if not values:
        raise ValueError("P95 需要至少 1 个样本")
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return ordered[rank - 1]


def append_sample(
    csv_path: Path,
    container: str,
    rss_mb: float,
    limit_mb: float,
    ts: Optional[datetime] = None,
) -> dict:
    """追加一行样本（文件/表头不存在时自动创建）。"""
    stamp = ts or datetime.now(timezone.utc)
    row = {
        "ts": stamp.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "container": container,
        "rss_mb": f"{rss_mb:.2f}",
        "limit_mb": f"{limit_mb:.2f}",
    }
    path = Path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        if fresh:
            writer.writeheader()
        writer.writerow(row)
    return row


def _read_recent(csv_path: Path, container: str, hours: int, now: Optional[datetime]) -> list[float]:
    path = Path(csv_path)
    if not path.is_file():
        return []
    now_ts = now or datetime.now(timezone.utc)
    if now_ts.tzinfo is None:
        now_ts = now_ts.replace(tzinfo=timezone.utc)
    cutoff = now_ts - timedelta(hours=hours)
    values: list[float] = []
    with open(path, newline="", encoding="utf-8") as fh:
        for rec in csv.DictReader(fh):
            if (rec.get("container") or "").strip() != container:
                continue
            try:
                ts = datetime.fromisoformat(str(rec["ts"]))
                rss = float(rec["rss_mb"])
            except (KeyError, TypeError, ValueError):
                continue  # 坏行跳过：手改坏的 CSV 不该让判定崩掉
            if ts.tzinfo is None:  # 手写样本可能没时区：按 UTC 口径
                ts = ts.replace(tzinfo=timezone.utc)
            if ts >= cutoff:
                values.append(rss)
    return values


def report(
    csv_path: Path,
    *,
    container: str = "workai-backend",
    hours: int = 24,
    budget_mb: float = 220.0,
    now: Optional[datetime] = None,
) -> dict:
    """近 N 小时样本的 P95/max 与预算比较（无样本 = 不通过）。"""
    values = _read_recent(Path(csv_path), container, hours, now)
    if not values:
        return {
            "container": container,
            "hours": hours,
            "samples": 0,
            "p95_mb": None,
            "max_mb": None,
            "budget_mb": budget_mb,
            "passed": False,
            "detail": "窗口内无样本（采集 cron 没跑？csv 路径对？）",
        }
    p95_mb = p95(values)
    return {
        "container": container,
        "hours": hours,
        "samples": len(values),
        "p95_mb": round(p95_mb, 2),
        "max_mb": round(max(values), 2),
        "budget_mb": budget_mb,
        "passed": p95_mb < budget_mb,
        "detail": f"P95 {p95_mb:.2f}MB {'<' if p95_mb < budget_mb else '>='} 预算 {budget_mb:.0f}MB",
    }


def sample(container: str, docker: str = "docker") -> tuple[float, float]:
    """调 docker stats 采一次当前用量与上限（MB）。"""
    out = subprocess.check_output(
        [docker, "stats", "--no-stream", "--format", "{{.MemUsage}}", container],
        text=True,
        timeout=30,
    ).strip()
    rss_mb = parse_mem_mb(out)
    limit_mb = 0.0
    if "/" in out:
        limit_mb = parse_mem_mb(out.split("/", 1)[1])
    return rss_mb, limit_mb


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="docker RSS 采样（cron）与 24h P95 判定")
    parser.add_argument("--csv", default="rss.csv", help="样本 CSV 路径")
    parser.add_argument("--container", default="workai-backend", help="docker 容器名")
    parser.add_argument("--docker", default="docker", help="docker 可执行文件路径")
    parser.add_argument("--report", action="store_true", help="判定模式：读 CSV 算 P95 对比预算")
    parser.add_argument("--hours", type=int, default=24, help="report 窗口小时数（默认 24）")
    parser.add_argument("--budget-mb", type=float, default=220.0, help="NFR 内存预算 MB（默认 220）")
    args = parser.parse_args(argv)

    if args.report:
        if args.hours <= 0 or args.budget_mb <= 0:
            print("FAIL: --hours/--budget-mb 必须 > 0", file=sys.stderr)
            return 2
        result = report(
            Path(args.csv),
            container=args.container,
            hours=args.hours,
            budget_mb=args.budget_mb,
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["passed"] else 1

    try:
        rss_mb, limit_mb = sample(args.container, args.docker)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"FAIL: 采样失败：{exc}", file=sys.stderr)
        return 2
    row = append_sample(Path(args.csv), args.container, rss_mb, limit_mb)
    print(json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
