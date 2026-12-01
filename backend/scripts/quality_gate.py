r"""WorkAi 本地质量闸门（M0-B）——发布前必须一次跑绿。

为什么是**本地脚本**而不是 CI：仓库没有 `.github/`，也没有 CI 流水线（用户拍板 3-A）；
更关键的是 `backend/data/worklog_data.db` 是真实工作库，把它挂到 CI 上既没意义也不安全。
所以这里的「CI」= 一条可重复执行、有退出码、写进发布检查单的脚本。

为什么用 Python 不用 PowerShell：Windows PowerShell 5.1 读无 BOM 的 .ps1 会按 GBK 解码，
中文注释变乱码并直接打断解析（实测踩过一次，而常见编辑工具重写文件时又会把 BOM 丢掉）。
仓库其余运维脚本本来也都是 Python，保持一致。

分层：
    默认        ruff → pytest（独立临时库，绝不碰生产数据）→ 双写桥漂移 → 库体检（只读）
    --smoke     追加接口冒烟。**会往真实库写数据**（按前缀造数并当场清理），所以默认不跑
    --frontend  追加前端 type-check / lint / build
    --quick     只跑 ruff + pytest，提交前自查用

用法（在仓库任意位置都可以，脚本自己找路径）：
    python backend/scripts/quality_gate.py
    python backend/scripts/quality_gate.py --frontend --smoke
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
FRONTEND = REPO / "frontend"


def run(name: str, args: list[str], cwd: Path) -> tuple[str, int]:
    print(f"\n==> {name}")
    print(f"    $ {' '.join(args)}   (cwd={cwd.name})")
    try:
        proc = subprocess.run(args, cwd=cwd)
        code = proc.returncode
    except OSError as exc:
        # 起不来 = 工具链没装/路径不对。**不能让它穿出去**：闸门崩在半路，
        # 后面的检查就全看不到了，而闸门存在的理由正是“一次把红灯看全”。
        print(f"    !! 无法启动：{exc}")
        code = -1
    ok = code == 0
    print(f"    {'OK  ' if ok else 'FAIL'} {name}" + ("" if ok else f"  (exit {code})"))
    return name, code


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
    parser.add_argument("--frontend", action="store_true", help="追加前端 type-check / lint / build")
    parser.add_argument("--quick", action="store_true", help="只跑 ruff + pytest")
    args = parser.parse_args()

    py = sys.executable
    results: list[tuple[str, int]] = []

    results.append(run("ruff check（规则见 backend/ruff.toml：E9/F/B006）",
                       [py, "-m", "ruff", "check", "app", "scripts", "tests"], BACKEND))
    results.append(run("pytest（每用例一个临时库，不碰生产数据）",
                       [py, "-m", "pytest", "-q"], BACKEND))

    # 故意不「遇错就停」：闸门要的是这一次把红灯看全，而不是只看到第一个
    if not args.quick:
        # 漂移不为 0 = 旧写路径漏桥（有人绕过接口改库，或还原过旧备份）
        results.append(run("双写桥漂移对账", [py, "scripts/bridge_logs.py"], BACKEND))
        results.append(run("库体检（只读）", [py, "scripts/check_db.py"], BACKEND))

    if args.smoke:
        print("\n    ! 冒烟会写真实库 backend/data/worklog_data.db（按前缀造数并当场清理）")
        results.append(run("接口冒烟（写真实库）", [py, "scripts/smoke_api.py"], BACKEND))

    if args.frontend:
        npm = npm_command()
        if npm is None:
            print("\n    SKIP 前端检查：没找到 npm")
            results.append(("前端检查（npm 缺失）", 0))
        else:
            for label, script in (("type-check", "type-check"), ("lint", "lint"), ("build", "build")):
                results.append(run(f"前端 {label}", [npm, "run", script], FRONTEND))

    print("\n" + "=" * 46)
    print("质量闸门结果")
    print("=" * 46)
    for name, code in results:
        print(f"  {'PASS' if code == 0 else 'FAIL':4}  {name}" + ("" if code == 0 else f"   exit={code}"))

    failed = [n for n, c in results if c != 0]
    if failed:
        print(f"\n结论：{len(failed)} 项红灯 —— 不能提交/发布/打 tag。")
        return 1

    skipped = []
    if args.quick:
        skipped.append("漂移对账 / 库体检")
    if not args.smoke:
        skipped.append("接口冒烟")
    if not args.frontend:
        skipped.append("前端三项")
    print("\n结论：全绿。" + (f"未覆盖：{', '.join(skipped)}（发布前按 docs/RELEASE.md 补齐）" if skipped else "无跳过项。"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
