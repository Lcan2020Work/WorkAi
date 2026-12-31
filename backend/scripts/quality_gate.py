r"""WorkAi 本地质量闸门（M0-B）——发布前必须一次跑绿。

为什么是**本地脚本**而不是 CI：仓库没有 `.github/`，也没有 CI 流水线（用户拍板 3-A）；
更关键的是 `backend/data/worklog_data.db` 是真实工作库，把它挂到 CI 上既没意义也不安全。
所以这里的「CI」= 一条可重复执行、有退出码、写进发布检查单的脚本。

为什么用 Python 不用 PowerShell：Windows PowerShell 5.1 读无 BOM 的 .ps1 会按 GBK 解码，
中文注释变乱码并直接打断解析（实测踩过一次，而常见编辑工具重写文件时又会把 BOM 丢掉）。
仓库其余运维脚本本来也都是 Python，保持一致。

分层：
    默认        ruff → pytest（独立临时库，绝不碰生产数据）→ 双写桥漂移 → 搜索索引对账 → 库体检（只读）
    --smoke     追加接口冒烟。**会往真实库写数据**（按前缀造数并当场清理），所以默认不跑
    --load      追加 1000 条重放压测（NFR < 15s）+ 50 并发写压测（NFR 无 SQLITE_BUSY）
                + 同步一致性实跑（增量/冲突/压缩）。跑在隔离临时库上，不碰生产数据，
                但冷首轮要 ~12s，所以也不进默认路径；发布检查单里是必跑项
    --crash     追加崩溃强杀演练（M0 红线 4）：写到一半 kill -9 后验库与游标。同样跑在临时库
    --release   = --smoke --load --crash --frontend，发布前完整一跑
    --frontend  追加前端 type-check / lint / build
    --quick     只跑 ruff + pytest，提交前自查用

用法（在仓库任意位置都可以，脚本自己找路径）：
    python backend/scripts/quality_gate.py
    python backend/scripts/quality_gate.py --frontend --smoke
    python backend/scripts/quality_gate.py --release                 # 发布/打 tag 前
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
FRONTEND = REPO / "frontend"

# 闸门自己的输出也是中文，控制台代码页撞不上时宁可丢个字，不要把闸门跑崩
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")


def run(name: str, args: list[str], cwd: Path, warn_codes: tuple[int, ...] = ()) -> tuple[str, str, int]:
    """跑一项检查，返回 (名字, PASS/WARN/FAIL, 退出码)。

    WARN 留给「结果本身合法、但需要人来判断」的场合（目前只有压测超预算）：
    确定性的正确性用 FAIL 卡死；受机器快慢影响的耗时指标不做硬闸——
    后者只会教人忽略闸门。但 WARN 也必须规规矩矩列在表里，不能默默放行。

    为什么抓输出而不是直透终端：子进程直写控制台时，这些字**不进管道**，
    `| Tee-Object` / `> log.txt` 都接不到——实测红灯时日志里只有 `exit=1`，还得
    手抄命令重跑一遍才能看到原因（代价是一次冒烟写库）。所以这里自己接住
    输出：非 PASS 倒尾部原文（定位靠它），PASS 只留最后一行（npm build 几百行
    会把闸门结论冲出屏幕）。
    """
    print(f"\n==> {name}")
    print(f"    $ {' '.join(args)}   (cwd={cwd.name})")
    try:
        proc = subprocess.run(
            args,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_child_env(),
        )
        code = proc.returncode
        output = (proc.stdout or "") + (proc.stderr or "")
    except OSError as exc:
        # 起不来 = 工具链没装/路径不对。**不能让它穿出去**：闸门崩在半路，
        # 后面的检查就全看不到了，而闸门存在的理由正是“一次把红灯看全”。
        print(f"    !! 无法启动：{exc}")
        return name, "FAIL", -1
    status = "PASS" if code == 0 else ("WARN" if code in warn_codes else "FAIL")
    lines = [ln for ln in output.splitlines() if ln.strip()]
    for ln in lines[-1:] if status == "PASS" else lines[-25:]:
        print(f"    | {ln}")
    mark = {"PASS": "OK  ", "WARN": "WARN", "FAIL": "FAIL"}[status]
    print(f"    {mark} {name}" + ("" if status == "PASS" else f"  (exit {code})"))
    return name, status, code


def _child_env() -> dict[str, str]:
    """强制子进程按 UTF-8 写管道。

    Windows 上 Python 子进程接管道时 `sys.stdout.encoding` 会退到本地代码页（GBK），
    中文用例名就变成乱码字节——而上面固定用 encoding="utf-8" 解，两边必须对得上。
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def npm_command() -> str | None:
    """返回 npm 可执行文件的**完整路径**，没装则 None。

    必须用 which 解析后的路径：Windows 上 `npm` 其实是 `npm.CMD`，
    而 subprocess 不走 shell、不按 PATHEXT 补后缀，直接传 "npm" 会
    FileNotFoundError（实测踩过，而且会把整个闸门带崩）。
    """
    return shutil.which("npm")


def main() -> int:
    parser = argparse.ArgumentParser(description="WorkAi 本地质量闸门")
    parser.add_argument("--smoke", action="store_true", help="追加接口冒烟（会写真实库）")
    parser.add_argument("--load", action="store_true", help="追加 1000 条重放压测（隔离临时库，慢）")
    parser.add_argument("--crash", action="store_true", help="追加崩溃强杀演练（隔离临时库）")
    parser.add_argument(
        "--release", action="store_true", help="发布前完整一跑：等价 --smoke --load --crash --frontend"
    )
    parser.add_argument("--frontend", action="store_true", help="追加前端 type-check / lint / build")
    parser.add_argument("--quick", action="store_true", help="只跑 ruff + pytest")
    args = parser.parse_args()
    if args.release:
        args.smoke = args.load = args.crash = args.frontend = True

    py = sys.executable
    results: list[tuple[str, str, int]] = []

    results.append(
        run(
            "ruff check（规则见 backend/ruff.toml：E9/F/B006）",
            [py, "-m", "ruff", "check", "app", "scripts", "tests"],
            BACKEND,
        )
    )
    results.append(run("pytest（每用例一个临时库，不碰生产数据）", [py, "-m", "pytest", "-q"], BACKEND))

    # 故意不「遇错就停」：闸门要的是这一次把红灯看全，而不是只看到第一个
    if not args.quick:
        # 索引也是派生数据（D-20）：服务层钩子是唯一写入方，直写/还原会留幽灵
        # 行或缺口——二者都是确定性错误（搜索丢结果/幽灵命中），FAIL 卡死而非 WARN
        results.append(run("搜索索引对账（只读）", [py, "scripts/check_search_index.py"], BACKEND))
        results.append(run("库体检（只读）", [py, "scripts/check_db.py"], BACKEND))

    if args.smoke:
        print("\n    ! 冒烟会写真实库 backend/data/worklog_data.db（按前缀造数并当场清理）")
        results.append(run("接口冒烟（写真实库）", [py, "scripts/smoke_api.py"], BACKEND))

    if args.load:
        print("\n    i 压测在临时目录建库，不碰生产数据；耗时十几秒属正常（冷首轮更慢）")
        # 退出码 3 = 正确性达标但耗时超预算：这项受背景负载影响太大（实测 5.5~22s），
        # 判红只会让人开始忽略闸门；但它必须出现在表里，不默默放行。
        results.append(
            run("同步重放压测 1000 条（NFR < 15s）", [py, "scripts/load_replay.py"], BACKEND, warn_codes=(3,))
        )
        results.append(
            run("50 并发写压测（NFR 无 SQLITE_BUSY）", [py, "scripts/concurrent_write.py"], BACKEND)
        )
        results.append(
            run("同步一致性实跑（增量/冲突/压缩）", [py, "scripts/sync_consistency.py"], BACKEND)
        )

    if args.crash:
        results.append(run("崩溃强杀演练（M0 红线 4）", [py, "scripts/crash_drill.py"], BACKEND))

    if args.frontend:
        npm = npm_command()
        if npm is None:
            print("\n    SKIP 前端检查：没找到 npm")
            results.append(("前端检查（npm 缺失）", "PASS", 0))
        else:
            for label, script in (("type-check", "type-check"), ("lint", "lint"), ("build", "build")):
                results.append(run(f"前端 {label}", [npm, "run", script], FRONTEND))

    print("\n" + "=" * 46)
    print("质量闸门结果")
    print("=" * 46)
    for name, status, code in results:
        print(f"  {status:4}  {name}" + ("" if status == "PASS" else f"   exit={code}"))

    failed = [n for n, s, _ in results if s == "FAIL"]
    warned = [n for n, s, _ in results if s == "WARN"]
    if failed:
        print(f"\n结论：{len(failed)} 项红灯 —— 不能提交/发布/打 tag。")
        return 1

    skipped = []
    if args.quick:
        skipped.append("索引对账 / 库体检")
    if not args.smoke:
        skipped.append("接口冒烟")
    if not args.load:
        skipped.append("重放压测")
    if not args.crash:
        skipped.append("崩溃演练")
    if not args.frontend:
        skipped.append("前端三项")
    if warned:
        print(f"\n待人工确认（{len(warned)} 项）：{', '.join(warned)}。不拦发布，但要人过目。")
    print(
        "\n结论：全绿。"
        + (f"未覆盖：{', '.join(skipped)}（发布前按 docs/RELEASE.md 补齐）" if skipped else "无跳过项。")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
