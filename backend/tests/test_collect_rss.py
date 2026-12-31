"""M5-E 内存采集脚本（scripts/collect_rss.py）单测：解析 / P95 最近秩 / 24h 窗口判定 / CLI 退出码。"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import collect_rss  # noqa: E402

NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)


# ---------------- 解析与统计 ----------------


def test_parse_mem_mb_units():
    assert collect_rss.parse_mem_mb("123.4MiB / 1.9GiB") == 123.4
    assert collect_rss.parse_mem_mb("512KiB / 1GiB") == 0.5
    assert collect_rss.parse_mem_mb("1.5GiB / 2GiB") == 1536.0
    assert collect_rss.parse_mem_mb("256MB / 2048MB") == 256.0
    with pytest.raises(ValueError):
        collect_rss.parse_mem_mb("garbage")
    with pytest.raises(ValueError):
        collect_rss.parse_mem_mb("123XB / 1GiB")


def test_p95_nearest_rank():
    assert collect_rss.p95([42.0]) == 42.0
    assert collect_rss.p95(list(range(1, 21))) == 19  # ceil(0.95*20)=19 → 第 19 小
    assert collect_rss.p95(list(range(1, 101))) == 95
    with pytest.raises(ValueError):
        collect_rss.p95([])


# ---------------- CSV 追加与 24h 窗口判定 ----------------


def test_append_sample_and_report_window(tmp_path):
    csv_path = tmp_path / "rss" / "samples.csv"
    collect_rss.append_sample(csv_path, "workai-backend", 100.0, 2048.0, ts=NOW - timedelta(hours=25))
    collect_rss.append_sample(csv_path, "workai-backend", 150.0, 2048.0, ts=NOW - timedelta(hours=2))
    collect_rss.append_sample(csv_path, "workai-backend", 200.0, 2048.0, ts=NOW - timedelta(hours=1))
    collect_rss.append_sample(csv_path, "other-container", 999.0, 2048.0, ts=NOW)  # 别的容器不参与

    lines = csv_path.read_text(encoding="utf-8").strip().splitlines()
    assert lines[0] == "ts,container,rss_mb,limit_mb", "首次写入必须带表头"
    assert len(lines) == 5, "表头只能写一次"

    result = collect_rss.report(csv_path, container="workai-backend", hours=24, budget_mb=220, now=NOW)
    assert result["samples"] == 2, "25h 前的样本必须被窗口过滤"
    assert result["max_mb"] == 200.0
    assert result["p95_mb"] == 200.0
    assert result["passed"] is True

    tight = collect_rss.report(csv_path, container="workai-backend", hours=24, budget_mb=180, now=NOW)
    assert tight["passed"] is False


def test_report_without_samples_fails(tmp_path):
    missing = collect_rss.report(tmp_path / "none.csv", now=NOW)
    assert missing["samples"] == 0 and missing["p95_mb"] is None
    assert missing["passed"] is False, "无样本 = 不通过（采集 cron 挂了必须暴露）"

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("ts,container,rss_mb,limit_mb\n", encoding="utf-8")
    assert collect_rss.report(empty_csv, now=NOW)["passed"] is False


# ---------------- CLI 退出码：0 达标 / 1 超标或无样本 / 2 参数或采集失败 ----------------


def test_cli_report_exit_codes(tmp_path, capsys):
    csv_path = tmp_path / "samples.csv"
    for hours_ago, rss in ((3, 120.0), (2, 130.0), (1, 140.0)):
        collect_rss.append_sample(
            csv_path,
            "workai-backend",
            rss,
            2048.0,
            ts=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
        )

    assert collect_rss.main(["--report", "--csv", str(csv_path), "--hours", "24", "--budget-mb", "220"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True and payload["samples"] == 3

    assert collect_rss.main(["--report", "--csv", str(csv_path), "--hours", "24", "--budget-mb", "100"]) == 1
    capsys.readouterr()

    assert collect_rss.main(["--report", "--csv", str(csv_path), "--hours", "0"]) == 2
    capsys.readouterr()


def test_cli_collect_failure_returns_2(tmp_path, capsys):
    code = collect_rss.main(["--csv", str(tmp_path / "x.csv"), "--docker", "workai-no-such-docker-binary"])
    assert code == 2
    assert "FAIL" in capsys.readouterr().err


def test_cli_collect_appends_sample(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(collect_rss, "sample", lambda container, docker="docker": (180.5, 2048.0))
    csv_path = tmp_path / "samples.csv"
    assert collect_rss.main(["--csv", str(csv_path), "--container", "workai-backend"]) == 0
    row = json.loads(capsys.readouterr().out)
    assert row["container"] == "workai-backend"
    assert row["rss_mb"] == "180.50"
    assert row["limit_mb"] == "2048.00"
    assert csv_path.is_file()
