"""新接口冒烟 + 旧接口回归（M0 地基验收）。

用法：python scripts/smoke_api.py [--base http://127.0.0.1:8000] [--keep]

覆盖：统一包裹 / 游标分页 / 幂等重放 / 乐观锁 409 与冲突留存 / patch 显式 null /
软删与恢复 / focus 工时 / change_log 增量流 / 批量 push 逐条事务与幂等 /
计时与子任务切 /tasks（B5，含 sync 五新 op）/ 首屏锚点 1~7（M2-B：信息域三卡接真）/
信息域三实体 captures/materials/events 与跨表动作（D-19）/ 文件域根副本与索引 diff（M2-C）/
复盘与报告 / 知识库分享短链与计数 / 评分卡（M3-B~F）/ 旧 /logs 未受影响。
默认测完清理冒烟数据（含 change_log，避免把测试垃圾同步到其它设备）；
清理挂在 atexit 上，中途报错也不会把垃圾留在真实库里。
"""

import argparse
import atexit
import json
import shutil
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402

# 公司代理未放行 localhost：显式空 ProxyHandler 强制走本机回环
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RESULTS: list[tuple[str, bool, str]] = []
# 时间下界：与 change_log.ts / sync_conflicts.created_at 同基准（UTC naive，见 ADR-011）。
# 库里那些值是 `now_utc()` 写的带微秒字符串，这里只到秒；字典序比较仍然成立——
# "2026-12-01 08:20:20.737709" >= "2026-12-01 08:20:20" 为真，早一秒的为假。
RUN_STARTED_AT = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
# 文件域冒烟建的临时目录（atexit cleanup 里一并删除，避免在系统 temp 留垃圾）
SMOKE_DIRS: list[str] = []
# M3 域冒烟建的实体 id（cleanup 按此精确删，不靠标题 LIKE 兜底）
SMOKE_REVIEW_IDS: list[int] = []
SMOKE_DOC_IDS: list[int] = []
# M4b 冒烟建的会话 id 与备份名（cleanup 精确删）：对话消息与备份文件不靠模式兜底
SMOKE_CONVERSATION_IDS: list[int] = []
SMOKE_BACKUP_NAMES: list[str] = []


def call(method: str, url: str, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with _OPENER.open(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:200]}


def check(label: str, passed: bool, info: str = "") -> None:
    RESULTS.append((label, passed, info))
    print(f"  {'PASS' if passed else 'FAIL'}  {label}" + (f"  [{info}]" if info else ""))


def call_raw(method: str, url: str):
    """非 JSON 响应用（公开下载返回 text/markdown，json.loads 会炸）。"""
    req = urllib.request.Request(url, method=method)
    try:
        with _OPENER.open(req, timeout=15) as resp:
            return resp.status, resp.read()[:200]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()[:200]


def post_sse(url: str, body: dict):
    """POST 一条 SSE 流并收齐事件帧（event, data）：响应不是 JSON，call() 用不了。"""
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
    req.add_header("Content-Type", "application/json")
    events: list[tuple[str, dict]] = []
    with _OPENER.open(req, timeout=30) as resp:
        ctype = resp.headers.get("Content-Type", "")
        kind, payload = "", ""
        for raw in resp:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("event: "):
                kind = line[len("event: "):]
            elif line.startswith("data: ") and kind:
                payload = line[len("data: "):]
            elif not line and kind:
                try:
                    events.append((kind, json.loads(payload or "{}")))
                except json.JSONDecodeError:
                    events.append((kind, {}))
                kind, payload = "", ""
    return ctype, events


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--keep", action="store_true", help="保留冒烟数据")
    args = ap.parse_args()
    api = f"{args.base}/api/v1"
    dev = {"X-Device-Id": "smoke-device"}

    if not args.keep:
        # 用 atexit 而不是“在函数末尾调一次”：这条脚本**写的是用户真实库**，
        # 任何一步抛异常或提前 return 都会把造的数据永久留在库里。
        # 实测踩过：两次失败运行没跑到尾部清理，留下 log_entries 25/26、
        # tasks 5~8 与一对重名 projects，直接把生产库弄脏到后续全部 500。
        # 只有 `os._exit` / 强杀能跳过 atexit，普通的 SystemExit 与未捕获异常都会执行。
        atexit.register(cleanup)

    print(f"\n== 1. 健康检查 ({args.base}) ==")
    st, body = call("GET", f"{api}/health")
    check("GET /api/v1/health", st == 200 and body.get("status") == "ok", f"{st} {body}")
    st, body = call("GET", f"{api}/health/ready")
    ready = ((body.get("database") or {}).get("ok")) is True
    check("GET /api/v1/health/ready 探活真实 SQL", st == 200 and ready, f"{st} {body}")

    print("\n== 2. 创建 + 幂等 ==")
    op_key = str(uuid.uuid4())
    client_uuid = str(uuid.uuid4())
    title = f"冒烟任务 {uuid.uuid4().hex[:6]}"
    payload = {
        "title": title,
        "detail": "M0 地基冒烟",
        "priority": "important",
        "project": "冒烟项目",
        "tags": ["smoke", "m0"],
        "is_key": True,
        "plan_min": 45,
        "client_uuid": client_uuid,
    }
    st, first = call("POST", f"{api}/tasks", payload, {**dev, "Idempotency-Key": op_key})
    task_id = (first.get("data") or {}).get("id")
    check("POST /tasks 201 + 包裹结构", st == 201 and bool(task_id), f"{st} id={task_id}")
    if not task_id:
        # 第 3~9 节全要拿这个 id 去调；id=None 只能让 `/tasks/None` 连报 422，
        # 把一次创建失败放大成十几条假红灯（实测踩过，排查时根本看不出哪个是真因）。
        # 所以这里直接倒出原始响应体并跳出——首要需求是“看到那一条的错”。
        print(f"\n!! 创建就失败了，原始响应：{json.dumps(first, ensure_ascii=False)[:600]}")
        print("   后续用例全部依赖 task_id，先修这一条再重跑。")
        return 1
    check("响应含 data/meta 且 version=1", "data" in first and (first["data"] or {}).get("version") == 1)
    check("项目名自动落 projects", (first.get("data") or {}).get("project") == "冒烟项目")
    check("标签关联生效", sorted((first.get("data") or {}).get("tags") or []) == ["m0", "smoke"])

    st, replay = call("POST", f"{api}/tasks", payload, {**dev, "Idempotency-Key": op_key})
    same = (replay.get("data") or {}).get("id") == task_id
    check("同 Idempotency-Key 重放不二次创建", same, f"{st} id={(replay.get('data') or {}).get('id')}")

    print("\n== 3. 列表 / 游标分页 ==")
    st, listing = call("GET", f"{api}/tasks?size=1")
    meta = listing.get("meta") or {}
    rows1 = listing.get("data") or []
    check(
        "GET /tasks 分页元信息",
        st == 200 and len(rows1) == 1 and meta.get("next_cursor"),
        f"{st} total={meta.get('total')}",
    )
    if meta.get("next_cursor"):
        st, page2 = call("GET", f"{api}/tasks?size=1&cursor={meta['next_cursor']}")
        ids = {i["id"] for i in rows1} | {i["id"] for i in (page2.get("data") or [])}
        check("游标翻页不重复", st == 200 and len(ids) == 2, f"{st}")
    st, filtered = call("GET", f"{api}/tasks?only_key=true&status=todo")
    check(
        "only_key + status 过滤", st == 200 and any(i["id"] == task_id for i in (filtered.get("data") or []))
    )

    print("\n== 4. PATCH：乐观锁 + 显式 null ==")
    st, upd = call("PATCH", f"{api}/tasks/{task_id}", {"due_date": "2026-12-31", "status": "doing"}, dev)
    upd_data = upd.get("data") or {}
    check("PATCH 正常更新 version→2", st == 200 and upd_data.get("version") == 2, f"{st}")
    check(
        "状态流转到 doing 且完成时间未误填",
        upd_data.get("status") == "doing" and not upd_data.get("completed_at"),
    )

    st, conflict = call("PATCH", f"{api}/tasks/{task_id}", {"base_version": 1, "priority": "low"}, dev)
    check("base_version 过期 → 409", st == 409, f"{st}")
    check(
        "409 带结构化 error.code",
        (conflict.get("error") or {}).get("code") == "TASK_VERSION_CONFLICT",
        json.dumps(conflict.get("error") or {}, ensure_ascii=False)[:120],
    )
    check("409 同时给旧客户端 detail", bool(conflict.get("detail")))

    st, cleared = call("PATCH", f"{api}/tasks/{task_id}", {"due_date": None}, dev)
    check(
        "PATCH 显式 null 清空 due_date",
        st == 200 and (cleared.get("data") or {}).get("due_date") is None,
        f"{st}",
    )
    check("非法枚举被拦", call("PATCH", f"{api}/tasks/{task_id}", {"status": "nope"}, dev)[0] == 422)

    print("\n== 5. 专注工时 ==")
    st, focused = call("POST", f"{api}/tasks/{task_id}/focus?minutes=25&kind=focus", {}, dev)
    spent = (focused.get("data") or {}).get("spent_min")
    check("POST /focus 累计 spent_min", st == 200 and spent == 25, f"{st} spent={spent}")

    print("\n== 6. 软删 / 恢复 ==")
    st, _ = call("DELETE", f"{api}/tasks/{task_id}", None, dev)
    check("DELETE 软删", st == 200, f"{st}")
    check("软删后详情 404", call("GET", f"{api}/tasks/{task_id}")[0] == 404)
    check(
        "软删后默认列表不含",
        all(i["id"] != task_id for i in (call("GET", f"{api}/tasks")[1].get("data") or [])),
    )
    st, restored = call("POST", f"{api}/tasks/{task_id}/restore", None, dev)
    check("POST /restore 复活", st == 200 and (restored.get("data") or {}).get("status") == "doing", f"{st}")

    print("\n== 7. 同步变更流 ==")
    st, changes = call("GET", f"{api}/sync/changes?since=0")
    data = changes.get("data") or {}
    items = data.get("changes") or []
    next_cursor = data.get("next_cursor")
    check(
        "GET /sync/changes 有游标",
        st == 200 and next_cursor is not None and len(items) > 0,
        f"{st} n={len(items)} cursor={next_cursor}",
    )
    ops = {c["op"] for c in items}
    check("变更流覆盖 create/update", {"create", "update"} <= ops, str(sorted(ops)))
    st, inc = call("GET", f"{api}/sync/changes?since={next_cursor}")
    check("游标之后无增量", st == 200 and len((inc.get("data") or {}).get("changes", [])) == 0)
    st, conf = call("GET", f"{api}/sync/conflicts")
    conflicts = conf.get("data") or {}
    check(
        "409 冲突已持久化（回滚不丢）",
        st == 200 and conflicts.get("open", 0) >= 1,
        json.dumps(conflicts, ensure_ascii=False)[:160],
    )

    print("\n== 8. 批量 push（离线补传语义） ==")
    push_uuid = str(uuid.uuid4())
    op_create_good = str(uuid.uuid4())
    op_create_bad = str(uuid.uuid4())
    op_update = str(uuid.uuid4())
    op_focus = str(uuid.uuid4())
    batch = {
        "device_id": "smoke-device",
        "ops": [
            # 1) 离线新建：服务端应回发真实 id
            {
                "client_op_id": op_create_good,
                "entity": "task",
                "op": "create",
                "ref_uuid": push_uuid,
                "client_uuid": push_uuid,
                "payload": {"title": "冒烟任务 push-1", "priority": "normal"},
            },
            # 2) 坏数据：缺标题，只该弄脏这一条，不能连累整批
            {
                "client_op_id": op_create_bad,
                "entity": "task",
                "op": "create",
                "payload": {"detail": "故意缺标题"},
            },
            # 3) 陈旧版本：该记冲突，不该丢
            {
                "client_op_id": op_update,
                "entity": "task",
                "op": "update",
                "entity_id": task_id,
                "base_version": 1,
                "payload": {"priority": "low"},
            },
            # 4) 离线专注工时：同样走批量通道
            {
                "client_op_id": op_focus,
                "entity": "task",
                "op": "focus",
                "entity_id": task_id,
                "minutes": 15,
                "kind": "focus",
            },
        ],
    }
    st, pushed = call("POST", f"{api}/sync/push", batch, dev)
    pdata = pushed.get("data") or {}
    pres = pdata.get("results") or []
    check("POST /sync/push 整批 200（不整体 4xx）", st == 200, f"{st}")
    check("push 逐条返回结果", len(pres) == 4 and all("status" in r for r in pres), f"n={len(pres)}")
    ok_create = pres[0] if pres else {}
    check(
        "正常条 applied + 回发 entity_id/version",
        ok_create.get("status") == "applied"
        and bool(ok_create.get("entity_id"))
        and ok_create.get("version") == 1,
        json.dumps(ok_create, ensure_ascii=False)[:120],
    )
    pushed_id = ok_create.get("entity_id")
    check(
        "坏条 failed 但不回滚好条",
        (pres[1] if len(pres) > 1 else {}).get("status") == "failed"
        and (call("GET", f"{api}/tasks/{pushed_id}")[1].get("data") or {}).get("title") == "冒烟任务 push-1",
        json.dumps((pres[1] if len(pres) > 1 else {}).get("error") or {}, ensure_ascii=False)[:120],
    )
    check(
        "陈旧版本条记为 conflict（不是 failed）",
        (pres[2] if len(pres) > 2 else {}).get("status") == "conflict",
        json.dumps((pres[2] if len(pres) > 2 else {}).get("error") or {}, ensure_ascii=False)[:120],
    )
    check(
        "离线 focus 走 push 累计工时",
        (pres[3] if len(pres) > 3 else {}).get("status") == "applied"
        and (call("GET", f"{api}/tasks/{task_id}")[1].get("data") or {}).get("spent_min") == 40,
        f"spent={(call('GET', f'{api}/tasks/{task_id}')[1].get('data') or {}).get('spent_min')}",
    )
    check(
        "push 计数分桶正确",
        pdata.get("applied") == 2 and pdata.get("failures") == 1 and pdata.get("conflicts") == 1,
        json.dumps({k: pdata.get(k) for k in ("applied", "duplicates", "conflicts", "failures")}),
    )

    st, replayed = call("POST", f"{api}/sync/push", batch, dev)
    rdata = replayed.get("data") or {}
    # 重发时：create/focus 已落库→duplicate；坏条仍未生效→再 failed；陈旧条仍冲突→再 conflict（幂等不丢数据）
    check(
        "整批重发不重复生效（幂等）",
        st == 200 and (rdata.get("applied") or 0) == 0 and (rdata.get("duplicates") or 0) == 2,
        json.dumps({k: rdata.get(k) for k in ("applied", "duplicates", "conflicts", "failures")}),
    )
    st, after = call("GET", f"{api}/tasks?q={urllib.parse.quote('冒烟任务 push-1')}")
    dup_rows = [i for i in (after.get("data") or []) if i["title"] == "冒烟任务 push-1"]
    check("重发未产生第二条同名任务", len(dup_rows) == 1, f"n={len(dup_rows)}")

    st, delres = call(
        "POST",
        f"{api}/sync/push",
        {
            "ops": [
                {"client_op_id": str(uuid.uuid4()), "entity": "task", "op": "delete", "entity_id": pushed_id}
            ]
        },
        dev,
    )
    d0 = ((delres.get("data") or {}).get("results") or [{}])[0]
    check(
        "push 删除走软删（墓碑进变更流）",
        st == 200 and d0.get("status") == "applied",
        json.dumps(d0, ensure_ascii=False)[:120],
    )
    st, stt = call("GET", f"{api}/sync/state")
    sdata = stt.get("data") or {}
    check(
        "GET /sync/state 有游标与服务端时间",
        st == 200 and sdata.get("server_cursor", 0) > 0 and bool(sdata.get("server_time")),
        json.dumps(sdata, ensure_ascii=False)[:140],
    )
    check(
        "push 冲突计入 open_conflicts",
        sdata.get("open_conflicts", 0) >= 2,
        f"open={sdata.get('open_conflicts')}",
    )

    print("\n== 9. 双写桥（旧 /logs 写入必须进变更流） ==")
    bridge_title = f"冒烟桥接-{uuid.uuid4().hex[:6]}"
    st, before = call("GET", f"{api}/sync/state")
    cursor_before = (before.get("data") or {}).get("server_cursor") or 0
    st, log_row = call(
        "POST",
        f"{api}/logs",
        {
            "title": bridge_title,
            "type": "doing",
            "detail": "双写桥冒烟",
            "project": "冒烟项目",
            "priority": "important",
            "tags": ["smoke", "bridge"],
        },
        dev,
    )
    bridge_log_id = log_row.get("id") if isinstance(log_row, dict) else None
    check("POST /logs 建旧记录", st == 201 and bool(bridge_log_id), f"{st} id={bridge_log_id}")

    def bridge_rows():
        conn = sqlite3.connect(get_settings().sqlite_abspath)
        try:
            task = conn.execute(
                "SELECT id, status, spent_min, version, deleted_at FROM tasks WHERE client_uuid = ?",
                (f"legacy:{bridge_log_id}",),
            ).fetchone()
            subs = (
                conn.execute(
                    "SELECT title, done FROM task_subtasks WHERE task_id = ? ORDER BY sort_order",
                    (task[0],),
                ).fetchall()
                if task
                else []
            )
            ops = (
                conn.execute(
                    "SELECT op, patch FROM change_log WHERE entity_type = 'task' AND entity_id = ? ORDER BY id",
                    (str(task[0]),),
                ).fetchall()
                if task
                else []
            )
            return task, subs, ops
        finally:
            conn.close()

    task, _, ops = bridge_rows()
    check(
        "旧建单已桥接成 task（client_uuid=legacy:<log_id>）",
        task is not None and task[1] == "doing" and task[3] == 1,
        str(task),
    )
    bridge_task_id = task[0] if task else None
    check(
        "桥接写入进了变更流（对端能增量拉到）",
        any(o[0] == "create" for o in ops),
        f"ops={[o[0] for o in ops]}",
    )
    st, changes = call("GET", f"{api}/sync/changes?since={cursor_before}&limit=500")
    streamed = {
        c["op"]
        for c in ((changes.get("data") or {}).get("changes") or [])
        if c["entity_id"] == str(bridge_task_id)
    }
    check("GET /sync/changes 能看到这条旧写入", "create" in streamed, str(sorted(streamed)))

    call("PATCH", f"{api}/logs/{bridge_log_id}", {"type": "done"}, dev)
    task, _, _ = bridge_rows()
    check(
        "旧接口改状态 → task 跟随且 version 递增",
        task is not None and task[1] == "done" and task[3] >= 2,
        str(task),
    )

    call("POST", f"{api}/logs/{bridge_log_id}/focus", {"minutes": 20}, dev)
    task, _, _ = bridge_rows()
    check(
        "旧接口专注 20 分钟 → spent_min 同步",
        task is not None and task[2] == 20,
        f"spent={task[2] if task else None}",
    )

    st, sub = call("POST", f"{api}/logs/{bridge_log_id}/subtasks", {"title": "桥接子项"}, dev)
    sub_id = sub.get("id") if isinstance(sub, dict) else None
    call("PATCH", f"{api}/logs/subtasks/{sub_id}", {"done": True}, dev)
    _, subs, ops = bridge_rows()
    check("旧子任务桥接为 task_subtasks 且勾选态同步", len(subs) == 1 and subs[0][1] == 1, str(subs))
    check("子任务变更单独进变更流", any("subtasks" in (o[1] or "") for o in ops), f"n_ops={len(ops)}")

    version_before = bridge_rows()[0][3]
    call("PATCH", f"{api}/logs/{bridge_log_id}", {"type": "done"}, dev)
    check(
        "无变化的旧写入不重复涨版本（桥接幂等）",
        bridge_rows()[0][3] == version_before,
        f"{version_before} -> {bridge_rows()[0][3]}",
    )

    st, _ = call("DELETE", f"{api}/logs/{bridge_log_id}", None, dev)
    task, _, ops = bridge_rows()
    check(
        "旧记录删除 → task 软删 + 墓碑变更（不硬删）",
        st == 204 and task is not None and task[4] is not None and any(o[0] == "delete" for o in ops),
        f"{st} ops={[o[0] for o in ops]}",
    )

    print("\n== 10. 首屏一致性（/overview vs 明细接口，§八.2 锚点对账） ==")
    # 为什么把锚点放进冒烟而不只留在 `test_overview.py`：单测跑的是临时库里的派生数据，
    # 这里跑的是**用户真库里此刻的数据**，且打的是**正在服务的那个进程**（不是 TestClient）。
    # 两边都漏，就只有“卡片与明细页各算一套”这一类 bug 能活到线上（TD-25 同族）。
    st, ov = call("GET", f"{api}/overview")
    ov_data = ov.get("data") or {}
    cards = ov_data.get("cards") or {}
    meta = ov_data.get("meta") or {}
    today, week_start = meta.get("date"), meta.get("week_start")
    check("GET /overview 200 + 九卡齐全", st == 200 and len(cards) == 9, f"{st} n={len(cards)}")
    check("meta 带服务端日历日与周起点", bool(today) and bool(week_start), f"{today} / {week_start}")

    def q(path: str, **params):
        return call("GET", f"{api}{path}?{urllib.parse.urlencode(params)}")

    def card(name: str) -> dict:
        """取卡内层 data（先判信封 `available`，再取数）。写错这一行的现象很坑：
        信封本身有 `available` 所以前半个断言能过，但 `count` 恒为 None，
        三锚点全红却看不出是脚本报错还是数据不对。故降级不抛异常（中断整个冒烟），
        而是先把卡原文贴出来再让它红——报错信息得能分清「卡坏了」和「两边不一致」。"""
        env = cards.get(name) or {}
        if env.get("available") is not True:
            print(f"  !! {name} 卡不可用：{json.dumps(env, ensure_ascii=False)[:200]}")
        return env.get("data") or {}

    todo = card("todo_open")
    st, todo_page = q("/tasks", open="true", work_date_to=today, size=200)
    page_total = (todo_page.get("meta") or {}).get("total")
    check(
        "锚点 1 今日待办：卡片角标 == 明细页「共 N 条」",
        todo.get("count") == page_total,
        f"card={todo.get('count')} page={page_total}",
    )

    proj = card("projects")
    st, proj_page = q("/projects", status="active")
    proj_rows = len(proj_page.get("data") or [])
    check(
        "锚点 2 进行中项目：卡片 == /projects 条数 == meta.total",
        proj.get("count") == proj_rows == (proj_page.get("meta") or {}).get("total"),
        f"card={proj.get('count')} rows={proj_rows}",
    )

    week = card("week_rate")
    wbase = {
        "work_date_from": week_start,
        "work_date_to": today,
        "exclude_status": "note,archived",
        "size": 1,
    }
    _, w_all = q("/tasks", **wbase)
    _, w_done = q("/tasks", **{**wbase, "status": "done"})
    check(
        "锚点 3 本周完成率：done/total == 明细页同参数 count",
        week.get("done") == (w_done.get("meta") or {}).get("total")
        and week.get("total") == (w_all.get("meta") or {}).get("total"),
        f"card={week.get('done')}/{week.get('total')} rate={week.get('rate')}",
    )

    # 锚点 4 + 打标写回环（M1 B1）：flagOutcome 整体覆盖 → 变更流 → 成果卡 counts。
    # 临时行标题用「冒烟任务 outcome-…」，落在 cleanup 的 `LIKE '冒烟任务 %'` 里，
    # 连同 change_log 一起被时间下界清理，不会把测试垃圾同步到其它设备。
    out_card = card("outcomes")
    oc_uuid = str(uuid.uuid4())
    st, oc = call(
        "POST",
        f"{api}/tasks",
        {
            "title": f"冒烟任务 outcome-{uuid.uuid4().hex[:6]}",
            "work_date": today,
            "status": "todo",
            "client_uuid": oc_uuid,
        },
        {**dev, "Idempotency-Key": str(uuid.uuid4())},
    )
    oc_id = (oc.get("data") or {}).get("id")
    oc_ver = (oc.get("data") or {}).get("version")
    check("B1 造一条当日任务供打标", st == 201 and bool(oc_id), f"{st} id={oc_id}")
    if oc_id:
        st, fl = call(
            "PATCH", f"{api}/tasks/{oc_id}", {"outcome_flags": {"report": True}, "base_version": oc_ver}, dev
        )
        check(
            "flagOutcome 写回 outcome_flags.report=true",
            st == 200 and ((fl.get("data") or {}).get("outcome_flags") or {}).get("report") is True,
            f"{st}",
        )
        st, ov2 = call("GET", f"{api}/overview")
        c2 = ((ov2.get("data") or {}).get("cards") or {}).get("outcomes") or {}
        d2 = c2.get("data") or {}
        counts2 = d2.get("counts") or {}
        check(
            "打标后成果卡 report +1 且 flagged=true",
            counts2.get("report") == (out_card.get("counts") or {}).get("report", 0) + 1
            and d2.get("flagged") is True,
            f"report={counts2.get('report')}",
        )
        # 整体覆盖语义：再传 {customer:true} 应清掉 report（后端不 merge，api/tasks.ts 顶注）
        st, fl2 = call(
            "PATCH",
            f"{api}/tasks/{oc_id}",
            {"outcome_flags": {"customer": True}, "base_version": (fl.get("data") or {}).get("version")},
            dev,
        )
        f2 = (fl2.get("data") or {}).get("outcome_flags") or {}
        check(
            "outcome_flags 整体覆盖（不 merge）",
            st == 200 and f2.get("customer") is True and not f2.get("report"),
            f"{st} {f2}",
        )
        # 清标 + 软删，回到锚点 4 的干净基线
        call(
            "PATCH",
            f"{api}/tasks/{oc_id}",
            {"outcome_flags": {}, "base_version": (fl2.get("data") or {}).get("version")},
            dev,
        )
        call("DELETE", f"{api}/tasks/{oc_id}", None, dev)

    st, oc_page = q("/tasks", work_date=today, size=200)
    oc_rows = oc_page.get("data") or []
    oc_total = (oc_page.get("meta") or {}).get("total")
    kinds = ("report", "material", "content", "customer", "experience")
    list_counts = {k: sum(1 for r in oc_rows if (r.get("outcome_flags") or {}).get(k)) for k in kinds}
    card_counts = out_card.get("counts") or {}
    # 截断守卫：明细页只拉前 200 条，total 更大时带标记行数可能漏计 → 会误报不一致
    check(
        "锚点 4 成果卡：counts == 明细带标记行数（防截断）",
        oc_total == len(oc_rows) and all(card_counts.get(k, 0) == list_counts[k] for k in kinds),
        f"card={card_counts} list={list_counts} total={oc_total}",
    )

    # 锚点 5（M1 B2，D-7）：顶层 status_counts 与明细页对账。字段与 cards 平级
    # （不是第十卡，九卡断言不动）；by_status 恒五键（排 archived），
    # focus_min 无状态过滤（与 focus_on 同谓词）。week 桶含 note，与 week_rate
    # 分母（排 note/archived）用途不同，禁止互相对账——这里只对 today 桶。
    sc_env = ov_data.get("status_counts") or {}
    if sc_env.get("available") is not True:
        print(f"  !! status_counts 不可用：{json.dumps(sc_env, ensure_ascii=False)[:200]}")
    sc_today = (sc_env.get("data") or {}).get("today") or {}
    sc_by = sc_today.get("by_status") or {}
    check(
        "锚点 5a status_counts 顶层在场且五键齐全（不在 cards 里）",
        sc_env.get("available") is True
        and set(sc_by) == {"todo", "doing", "blocked", "done", "note"}
        and "status_counts" not in cards,
        f"keys={sorted(sc_by)}",
    )
    sc_ok, sc_info = True, []
    for s in ("todo", "doing", "blocked", "done", "note"):
        _, s_page = q("/tasks", status=s, work_date=today, size=1)
        n = (s_page.get("meta") or {}).get("total")
        sc_ok = sc_ok and sc_by.get(s) == n
        sc_info.append(f"{s}:{sc_by.get(s)}/{n}")
    check("锚点 5b today.by_status == /tasks?status&work_date 计数（五态）", sc_ok, " ".join(sc_info))
    _, t_page = q("/tasks", work_date=today, exclude_status="archived", size=1)
    t_total = (t_page.get("meta") or {}).get("total")
    check(
        "锚点 5c today.total == 当日排 archived 明细 total == 五键和",
        sc_today.get("total") == t_total == sum(sc_by.values()),
        f"sc={sc_today.get('total')} page={t_total}",
    )
    dt_focus = card("done_today").get("focus_min")
    check(
        "锚点 5d today.focus_min == done_today.focus_min（同谓词）",
        sc_today.get("focus_min") == dt_focus,
        f"sc={sc_today.get('focus_min')} done_today={dt_focus}",
    )

    # ── M2 锚点 6/7（M2-B）：信息域三卡已接真，先验形状再验数值 ──
    # 旧断言曾是「available:false 占位」——那是 M1 的事实；M2-A 起三卡回真实数据，
    # 留着它只会把「卡坏了」和「断言过期」搅成同一盏红灯。
    for name in ("inbox", "schedule", "capture"):
        c = cards.get(name) or {}
        check(
            f"M2 卡 {name} 接真：available:true 且带 data",
            c.get("available") is True and isinstance(c.get("data"), dict),
            f"keys={list(c.keys())}",
        )
    inbox_now = card("inbox")
    _, pend_page = q("/captures", status="pending", size=1)
    pending_before = (pend_page.get("meta") or {}).get("total")
    check(
        "锚点 6 收件箱卡 count == /captures?status=pending meta.total",
        inbox_now.get("count") == pending_before,
        f"card={inbox_now.get('count')} page={pending_before}",
    )
    if inbox_now.get("items"):
        top_row = inbox_now["items"][0]
        page_rows = pend_page.get("data") or []
        check(
            "锚点 6b 卡内首项 == 列表首条（同 id DESC 排序）",
            bool(page_rows) and page_rows[0].get("id") == top_row.get("id"),
            f"card={top_row.get('id')} list={page_rows[0].get('id') if page_rows else None}",
        )
    sched_now = card("schedule")
    _, ev_page = q("/events", date=today, limit=1)
    schedule_before = (ev_page.get("meta") or {}).get("total")
    check(
        "锚点 7 日程卡 count == /events?date=today meta.total",
        sched_now.get("count") == schedule_before,
        f"card={sched_now.get('count')} page={schedule_before}",
    )
    cap_entry = card("capture")
    check(
        "capture 卡入口元信息：hotkey 非空 + desktop_only 是布尔",
        bool(cap_entry.get("hotkey")) and isinstance(cap_entry.get("desktop_only"), bool),
        json.dumps(cap_entry, ensure_ascii=False)[:120],
    )

    print("\n== 11. 信息域三实体（M2：captures / materials / events + 跨表动作 D-19） ==")
    # 与单测分工同上：打运行中的服务进程 + 用户真库。临时行统一「冒烟」前缀：
    # capture 看 content、material/event 看 title，均由 cleanup() 连带 change_log
    # 按时间下界清掉；file-to-task 生成的任务标题也带「冒烟任务」，落在既有清理规则里。
    def info_post(path: str, body: dict):
        return call("POST", f"{api}{path}", body, {**dev, "Idempotency-Key": str(uuid.uuid4())})

    st, ca = info_post("/captures", {"content": f"冒烟灵感-a-{uuid.uuid4().hex[:6]}"})
    cap_a = (ca.get("data") or {}).get("id")
    check(
        "POST /captures 201 status=pending（D-18 起点）",
        st == 201 and (ca.get("data") or {}).get("status") == "pending",
        f"{st} id={cap_a}",
    )
    st, cdisc = call("POST", f"{api}/captures/{cap_a}/discard", {}, dev)
    check(
        "discard = 单表 update → status=discarded（M2-B 离线协议化即此形状）",
        st == 200 and (cdisc.get("data") or {}).get("status") == "discarded",
        f"{st}",
    )
    st, cdisc2 = call("POST", f"{api}/captures/{cap_a}/discard", {}, dev)
    check(
        "同态重复 discard 幂等（200 且仍 discarded，不 409）",
        st == 200 and (cdisc2.get("data") or {}).get("status") == "discarded",
        f"{st}",
    )

    st, cb = info_post("/captures", {"content": f"冒烟灵感-b-{uuid.uuid4().hex[:6]}"})
    cap_b = (cb.get("data") or {}).get("id")
    st, ft = call(
        "POST",
        f"{api}/captures/{cap_b}/file-to-task",
        {"title": f"冒烟任务 capfile-{uuid.uuid4().hex[:6]}"},
        dev,
    )
    fd = ft.get("data") or {}
    check(
        "file-to-task 返回 {capture: filed/task, task}（跨表同事务）",
        st == 200
        and (fd.get("capture") or {}).get("status") == "filed"
        and (fd.get("capture") or {}).get("filed_as") == "task"
        and bool((fd.get("task") or {}).get("id")),
        f"{st}",
    )
    st, again = call("POST", f"{api}/captures/{cap_b}/file-to-material", {}, dev)
    check(
        "已 filed 再转 → 409 CAPTURE_ALREADY_FILED（单向，D-18）",
        st == 409 and (again.get("error") or {}).get("code") == "CAPTURE_ALREADY_FILED",
        f"{st}",
    )

    st, cc = info_post("/captures", {"content": f"冒烟灵感-c-{uuid.uuid4().hex[:6]}", "kind": "text"})
    cap_c = (cc.get("data") or {}).get("id")
    check("POST /captures 再落一条 pending（供增量对账）", st == 201 and bool(cap_c), f"{st} id={cap_c}")

    st, ma = info_post("/materials", {"kind": "note", "title": f"冒烟资料-{uuid.uuid4().hex[:6]}"})
    mat_id = (ma.get("data") or {}).get("id")
    check(
        "POST /materials 201 kind=note status=inbox",
        st == 201
        and (ma.get("data") or {}).get("kind") == "note"
        and (ma.get("data") or {}).get("status") == "inbox",
        f"{st} id={mat_id}",
    )
    st, imm = call("PATCH", f"{api}/materials/{mat_id}", {"kind": "link"}, dev)
    check(
        "PATCH kind → 422 MATERIAL_KIND_IMMUTABLE（D-22）",
        st == 422 and (imm.get("error") or {}).get("code") == "MATERIAL_KIND_IMMUTABLE",
        f"{st}",
    )
    st, mt = call("PATCH", f"{api}/materials/{mat_id}", {"status": "active"}, dev)
    check("PATCH status=active 生效", st == 200 and (mt.get("data") or {}).get("status") == "active", f"{st}")

    ev_title = f"冒烟日程-{uuid.uuid4().hex[:6]}"
    st, ev = info_post(
        "/events",
        {"title": ev_title, "start_at": f"{today}T10:00:00", "end_at": f"{today}T11:00:00"},
    )
    ev_id = (ev.get("data") or {}).get("id")
    check("POST /events 201", st == 201 and bool(ev_id), f"{st} id={ev_id}")
    st, evp = q("/events", date=today)
    ev_rows = evp.get("data") or []
    check(
        "GET /events?date=today 含新事件（本地日 → UTC 半开区间）",
        st == 200 and any(r.get("id") == ev_id for r in ev_rows),
        f"{st} n={len(ev_rows)}",
    )

    # 增量对账（M2 锚点 6/7 的动态面）：造完数据后卡片与小节 10 的基线差必须恰好成立。
    # 静态 0==0 没有信息量，相对 +1 才能同时证伪「卡与小节各算一套」。
    st, ov3 = call("GET", f"{api}/overview")
    c3 = (ov3.get("data") or {}).get("cards") or {}
    inbox3 = (c3.get("inbox") or {}).get("data") or {}
    _, pend3 = q("/captures", status="pending", size=1)
    pending_after = (pend3.get("meta") or {}).get("total")
    check(
        "锚点 6c 增量：inbox.count == pending total，且较基线 +1（cap_c 留 pending）",
        inbox3.get("count") == pending_after and pending_after == (pending_before or 0) + 1,
        f"before={pending_before} after={pending_after} card={inbox3.get('count')}",
    )
    sched3 = (c3.get("schedule") or {}).get("data") or {}
    _, ev3 = q("/events", date=today, limit=1)
    schedule_after = (ev3.get("meta") or {}).get("total")
    check(
        "锚点 7b 增量：schedule.count == 今日 events total，且较基线 +1",
        sched3.get("count") == schedule_after and schedule_after == (schedule_before or 0) + 1,
        f"before={schedule_before} after={schedule_after} card={sched3.get('count')}",
    )

    print("\n== 12. 计时/子任务切 /tasks（B5，§四.11 / D-9 / TD-30 / TD-32） ==")
    # 与单测的分工：这里打的是运行中的服务进程 + 用户真库（B1/B2 同款理由）。
    # 临时行标题落在 cleanup 的 LIKE '冒烟任务 %' 里；TimeEntry/子任务随 task id 清。
    t0, t10 = "2026-12-04T10:00:00", "2026-12-04T10:10:00"
    st, tm = call(
        "POST",
        f"{api}/tasks",
        {"title": f"冒烟任务 timer-{uuid.uuid4().hex[:6]}"},
        {**dev, "Idempotency-Key": str(uuid.uuid4())},
    )
    tm_id = (tm.get("data") or {}).get("id")
    tm_ver = (tm.get("data") or {}).get("version")
    check("B5 造一条任务供计时/子任务", st == 201 and bool(tm_id), f"{st} id={tm_id}")
    if tm_id:
        st, started = call("POST", f"{api}/tasks/{tm_id}/timer/start", {"at": t0}, dev)
        sd = started.get("data") or {}
        check(
            "timer/start 露 started_at（TD-30 收口）",
            st == 200
            and sd.get("started_at") == t0
            and sd.get("ended_at") is None
            and sd.get("version") == tm_ver + 1,
            f"{st}",
        )
        st, again = call("POST", f"{api}/tasks/{tm_id}/timer/start", {"at": t10}, dev)
        ad = again.get("data") or {}
        check(
            "计时中再 start 是幂等 no-op（不重置起始不涨版本）",
            st == 200 and ad.get("started_at") == t0 and ad.get("version") == sd.get("version"),
            f"{st}",
        )
        st, stopped = call("POST", f"{api}/tasks/{tm_id}/timer/stop", {"at": t10}, dev)
        pd = stopped.get("data") or {}
        check(
            "timer/stop 时长 max(1,round) 且 started_at 保留（TD-29 同式）",
            st == 200
            and pd.get("spent_min") == 10
            and pd.get("ended_at") == t10
            and pd.get("started_at") == t0,
            f"{st} spent={pd.get('spent_min')}",
        )
        st, not_running = call("POST", f"{api}/tasks/{tm_id}/timer/stop", {}, dev)
        check(
            "未在计时 stop → 422 TASK_TIMER_NOT_RUNNING",
            st == 422 and (not_running.get("error") or {}).get("code") == "TASK_TIMER_NOT_RUNNING",
            f"{st}",
        )
        st, got = call("GET", f"{api}/tasks/{tm_id}")
        gd = got.get("data") or {}
        check(
            "GET 也露计时字段（response_model 不再静默过滤）",
            st == 200 and gd.get("started_at") == t0 and gd.get("ended_at") == t10,
            f"{st}",
        )

        st, added = call("POST", f"{api}/tasks/{tm_id}/subtasks", {"title": "冒烟子任务"}, dev)
        subs = (added.get("data") or {}).get("subtasks") or []
        sid = subs[0]["id"] if subs else None
        check(
            "subtasks 新建 201 + sort_order 进隔离键空间（TD-32）",
            st == 201 and sid is not None and subs[0]["sort_order"] >= 1_000_000_000,
            f"{st}",
        )
        st, empty = call("POST", f"{api}/tasks/{tm_id}/subtasks", {"title": "   "}, dev)
        check(
            "空标题 → 422 SUBTASK_TITLE_REQUIRED",
            st == 422 and (empty.get("error") or {}).get("code") == "SUBTASK_TITLE_REQUIRED",
            f"{st}",
        )
        if sid:
            st, toggled = call("PATCH", f"{api}/tasks/{tm_id}/subtasks/{sid}", {"done": True}, dev)
            tsub = ((toggled.get("data") or {}).get("subtasks") or [{}])[0]
            check("子任务勾完成", st == 200 and tsub.get("done") is True, f"{st}")
            st, removed = call("DELETE", f"{api}/tasks/{tm_id}/subtasks/{sid}", None, dev)
            check("子任务硬删", st == 200 and (removed.get("data") or {}).get("subtasks") == [], f"{st}")
        call("DELETE", f"{api}/tasks/{tm_id}", None, dev)

    # sync 五新 op（D-9）：离线入队形状整批补传 + 重放 duplicate
    st, tm2 = call(
        "POST",
        f"{api}/tasks",
        {"title": f"冒烟任务 push5-{uuid.uuid4().hex[:6]}"},
        {**dev, "Idempotency-Key": str(uuid.uuid4())},
    )
    tm2_id = (tm2.get("data") or {}).get("id")
    check("B5 造一条任务供五新 op push", st == 201 and bool(tm2_id), f"{st} id={tm2_id}")
    if tm2_id:
        ops5 = [
            {
                "client_op_id": str(uuid.uuid4()),
                "entity": "task",
                "op": "timer_start",
                "entity_id": tm2_id,
                "payload": {"at": t0},
            },
            {
                "client_op_id": str(uuid.uuid4()),
                "entity": "task",
                "op": "timer_stop",
                "entity_id": tm2_id,
                "payload": {"at": t10},
            },
            {
                "client_op_id": str(uuid.uuid4()),
                "entity": "task",
                "op": "subtask_add",
                "entity_id": tm2_id,
                "payload": {"title": "冒烟子任务 push"},
            },
        ]
        st, pushed5 = call("POST", f"{api}/sync/push", {"device_id": "smoke-device", "ops": ops5}, dev)
        p5 = pushed5.get("data") or {}
        r5 = p5.get("results") or []
        sid5 = (r5[2].get("details") or {}).get("subtask_id") if len(r5) == 3 else None
        check(
            "push 三新 op applied + subtask_add 回带 subtask_id",
            st == 200 and p5.get("applied") == 3 and bool(sid5),
            f"{st} applied={p5.get('applied')}",
        )
        if sid5:
            follow = [
                {
                    "client_op_id": str(uuid.uuid4()),
                    "entity": "task",
                    "op": "subtask_update",
                    "entity_id": tm2_id,
                    "payload": {"subtask_id": sid5, "done": True},
                },
                {
                    "client_op_id": str(uuid.uuid4()),
                    "entity": "task",
                    "op": "subtask_delete",
                    "entity_id": tm2_id,
                    "payload": {"subtask_id": sid5},
                },
            ]
            st, pushed_f = call("POST", f"{api}/sync/push", {"device_id": "smoke-device", "ops": follow}, dev)
            check(
                "subtask_update/delete 走 payload.subtask_id",
                st == 200 and (pushed_f.get("data") or {}).get("applied") == 2,
                f"{st}",
            )
        st, replay5 = call("POST", f"{api}/sync/push", {"device_id": "smoke-device", "ops": ops5}, dev)
        rp = replay5.get("data") or {}
        check(
            "新 op 重放 duplicate（幂等）",
            st == 200 and rp.get("applied") == 0 and rp.get("duplicates") == 3,
            f"{st}",
        )
        st, got2 = call("GET", f"{api}/tasks/{tm2_id}")
        g2 = got2.get("data") or {}
        check(
            "push 后 GET 回环：spent=10 / 计时字段 / 子任务已删",
            st == 200
            and g2.get("spent_min") == 10
            and g2.get("started_at") == t0
            and g2.get("ended_at") == t10
            and g2.get("subtasks") == [],
            f"{st}",
        )
        call("DELETE", f"{api}/tasks/{tm2_id}", None, dev)

    print("\n== 13. 冲突详情 + 销账环（B6 / TD-15）==")
    st, conf_b6 = call("GET", f"{api}/sync/conflicts")
    open_items_b6 = (conf_b6.get("data") or {}).get("items") or []
    # 选本次运行创建的冲突（§4/§8 的 op_update 或 §4 的 PATCH 409）
    pick = next((c for c in open_items_b6 if c.get("client_op_id") == op_update), None) or (
        open_items_b6[0] if open_items_b6 else None
    )
    check("B6 冲突已落库到 open 列表", pick is not None, f"open={len(open_items_b6)}")
    if pick:
        cid = pick["id"]
        st, detail_resp = call("GET", f"{api}/sync/conflicts/{cid}")
        d = detail_resp.get("data") or {}
        check("GET /sync/conflicts/{id} 200", st == 200, f"{st}")
        check(
            "local_patch 有内容（客户端推的字段）",
            isinstance(d.get("local_patch"), dict) and len(d["local_patch"]) > 0,
            f"fields={list((d.get('local_patch') or {}).keys())[:5]}",
        )
        check(
            "server_snapshot 含 title 字段（服务端当时全量）",
            isinstance(d.get("server_snapshot"), dict) and "title" in d.get("server_snapshot", {}),
            f"{st}",
        )
        # client_op_id 对账：列表和详情应该一致
        check(
            "ConflictDetail.client_op_id 和列表匹配",
            d.get("client_op_id") == pick.get("client_op_id"),
            f"d={d.get('client_op_id')} list={pick.get('client_op_id')}",
        )
        st, resolve_resp = call(
            "POST", f"{api}/sync/conflicts/{cid}/resolve", {"resolution": "discarded"}, dev
        )
        rd = resolve_resp.get("data") or {}
        check(
            "POST /sync/conflicts/{id}/resolve 销账 200",
            st == 200 and rd.get("resolution") == "discarded",
            f"{st}",
        )
        st, after_conf = call("GET", f"{api}/sync/conflicts")
        after_ids = [c["id"] for c in ((after_conf.get("data") or {}).get("items") or [])]
        check("resolve 后 open 列表不再含该条", st == 200 and cid not in after_ids, f"ids={after_ids}")
    check(
        "GET /sync/conflicts/{不存在 id} 404 SYNC_CONFLICT_NOT_FOUND",
        call("GET", f"{api}/sync/conflicts/9999999")[0] == 404,
    )

    print("\n== 14. 文件域（M2-C：根副本 / 索引 diff / 审计） ==")
    # 索引提交要求根目录真实存在（os.path.isdir）；用系统 temp 建真实目录，
    # cleanup 里 rmtree（SMOKE_DIRS）。
    smoke_root_dir = tempfile.mkdtemp(prefix="workai-smoke-files-")
    SMOKE_DIRS.append(smoke_root_dir)
    root_label = "冒烟目录 " + Path(smoke_root_dir).name
    st, root_body = call("POST", f"{api}/files/roots", {"path": smoke_root_dir, "label": root_label}, dev)
    root_data = root_body.get("data") or {}
    file_root_id = root_data.get("id")
    check(
        "POST /files/roots 201 + 副本结构（stale=false）",
        st == 201 and bool(file_root_id) and root_data.get("stale") is False,
        f"{st} id={file_root_id}",
    )
    st, again = call("POST", f"{api}/files/roots", {"path": smoke_root_dir, "label": root_label}, dev)
    check(
        "重复登记幂等（同路径返回同 id）",
        st == 201 and (again.get("data") or {}).get("id") == file_root_id,
        f"{st}",
    )
    st, roots_page = call("GET", f"{api}/files/roots")
    hit = next((r for r in (roots_page.get("data") or []) if r.get("id") == file_root_id), None)
    check(
        "GET /files/roots 含该根且 node_count=0",
        st == 200 and hit is not None and hit.get("node_count") == 0,
        f"{st}",
    )

    # 一轮扫描 = 一个 scan_started_at 下多个批；final 批做全量 diff（indexed_at < 本轮开始）
    scan_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    entries_a = [
        {"rel_path": "a.txt", "name": "a.txt", "is_dir": False, "size": 12, "mtime": scan_ts},
        {"rel_path": "sub", "name": "sub", "is_dir": True},
    ]
    st, idx1 = call(
        "POST",
        f"{api}/files/index",
        {"root_id": file_root_id, "scan_started_at": scan_ts, "final": False, "entries": entries_a},
        dev,
    )
    d1 = idx1.get("data") or {}
    check(
        "index 首批 upsert=2 / total=2 / final=false",
        st == 200 and d1.get("upserted") == 2 and d1.get("total") == 2 and d1.get("final") is False,
        f"{st} {d1}",
    )
    entries_b = entries_a + [
        {"rel_path": "sub/b.txt", "name": "b.txt", "is_dir": False, "size": 3, "mtime": scan_ts}
    ]
    st, idx2 = call(
        "POST",
        f"{api}/files/index",
        {"root_id": file_root_id, "scan_started_at": scan_ts, "final": True, "entries": entries_b},
        dev,
    )
    d2 = idx2.get("data") or {}
    check(
        "final 批增量覆盖：deleted=0 / total=3",
        st == 200 and d2.get("deleted") == 0 and d2.get("total") == 3 and d2.get("final") is True,
        f"{st} {d2}",
    )
    # 新一轮扫描开始时刻必须严格大于上轮 indexed_at；+1s 消除同毫秒竞态
    scan_ts2 = (datetime.now(timezone.utc) + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    st, idx3 = call(
        "POST",
        f"{api}/files/index",
        {
            "root_id": file_root_id,
            "scan_started_at": scan_ts2,
            "final": True,
            "entries": entries_a[:1],
        },
        dev,
    )
    d3 = idx3.get("data") or {}
    check(
        "final 全量 diff：本轮未出现行被删（deleted=2 / total=1）",
        st == 200 and d3.get("deleted") == 2 and d3.get("total") == 1,
        f"{st} {d3}",
    )
    st, bad_entry = call(
        "POST",
        f"{api}/files/index",
        {
            "root_id": file_root_id,
            "final": False,
            "entries": [{"rel_path": "../escape.txt", "name": "escape.txt"}],
        },
        dev,
    )
    check(
        "rel_path 含 .. → 422 FILE_INDEX_ENTRY_INVALID",
        st == 422 and (bad_entry.get("error") or {}).get("code") == "FILE_INDEX_ENTRY_INVALID",
        f"{st}",
    )

    st, _ = call(
        "POST",
        f"{api}/files/audit",
        {"op": "open-path", "result": "ok", "root_label": root_label, "rel_path": "a.txt"},
        dev,
    )
    check("POST /files/audit 200（best-effort 上报）", st == 200, f"{st}")
    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        row = conn.execute(
            "SELECT detail FROM audit_logs WHERE action = 'fs.open' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    detail = (row[0] if row else "") or ""
    check(
        "审计落库 fs.open 且 detail 不含绝对路径（§八）",
        "a.txt" in detail and smoke_root_dir not in detail,
        detail[:120],
    )

    st, _ = call("DELETE", f"{api}/files/roots/{file_root_id}", None, dev)
    check("DELETE /files/roots 200", st == 200, f"{st}")
    st, roots_page2 = call("GET", f"{api}/files/roots")
    check(
        "删除后列表不含该根",
        all(r.get("id") != file_root_id for r in (roots_page2.get("data") or [])),
        f"{st}",
    )
    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        left_nodes = conn.execute(
            "SELECT COUNT(*) FROM file_nodes WHERE root_id = ?", (file_root_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    check("删根级联物理清理索引（file_nodes=0）", left_nodes == 0, f"left={left_nodes}")

    # 读时 stale：目录被删后副本列表即时反映（不改库存档）
    stale_dir = tempfile.mkdtemp(prefix="workai-smoke-stale-")
    SMOKE_DIRS.append(stale_dir)
    st, stale_body = call("POST", f"{api}/files/roots", {"path": stale_dir, "label": "冒烟失效根"}, dev)
    stale_root_id = (stale_body.get("data") or {}).get("id")
    shutil.rmtree(stale_dir, ignore_errors=True)
    st, roots_page3 = call("GET", f"{api}/files/roots")
    srow = next((r for r in (roots_page3.get("data") or []) if r.get("id") == stale_root_id), None)
    check(
        "目录被删后副本读时标记 stale",
        st == 200 and srow is not None and srow.get("stale") is True,
        f"{st}",
    )
    call("DELETE", f"{api}/files/roots/{stale_root_id}", None, dev)

    print("\n== 15. 全局搜索与提醒中心（M2-D）==")
    st, sr = call("POST", f"{api}/tasks", {"title": "冒烟任务 检索锚点", "priority": "important"}, dev)
    smoke_search_id = (sr.get("data") or {}).get("id")
    check("搜索靶子任务创建 201", st == 201 and bool(smoke_search_id), f"{st}")

    st, res = call("GET", f"{api}/search?q={urllib.parse.quote('检索')}")
    groups = (res.get("data") or {}).get("groups") or {}
    check(
        "GET /search 命中任务组（钩子在建单时就已写索引）",
        st == 200 and int((groups.get("task") or {}).get("total") or 0) >= 1,
        f"{st} task={(groups.get('task') or {}).get('total')}",
    )

    st, res_sub = call("GET", f"{api}/search?q={urllib.parse.quote('锚点')}")
    sub_groups = (res_sub.get("data") or {}).get("groups") or {}
    check(
        "CJK 子词命中（搜「锚点」命中「检索锚点」）",
        st == 200 and int((sub_groups.get("task") or {}).get("total") or 0) >= 1,
        f"{st}",
    )

    st, res_types = call("GET", f"{api}/search?q={urllib.parse.quote('锚点')}&types=capture")
    type_groups = (res_types.get("data") or {}).get("groups") or {}
    check(
        "types=capture 只回 capture 组",
        st == 200 and set(type_groups) == {"capture"},
        f"{st} groups={sorted(type_groups)}",
    )

    st, _ = call("GET", f"{api}/search?q=A%2AB")
    check("FTS5 语法字符按字面量（A*B 不 500）", st == 200, f"{st}")

    st, _ = call("GET", f"{api}/search?q=%20%20")
    check("空白 q → 422 SEARCH_QUERY_REQUIRED", st == 422, f"{st}")

    st, ri = call("POST", f"{api}/search/reindex")
    counts = (ri.get("data") or {}).get("counts") or {}
    check(
        "POST /search/reindex 全量重建并回计数",
        st == 200 and isinstance(counts, dict) and int(counts.get("task") or 0) >= 1,
        f"{st} {counts}",
    )

    # 提醒中心（TD-07）：规则 notify → /logs 创建触发 → 落库 + 已读流转
    st, rule = call(
        "POST",
        f"{api}/workflow/rules",
        {
            "name": "冒烟通知规则",
            "trigger": "log_created",
            "conditions": {},
            "actions": [{"kind": "notify", "value": "冒烟提醒锚点"}],
        },
        dev,
    )
    rule_id = (rule.get("data") or rule or {}).get("id")
    check("创建 notify 规则 201", st == 201 and bool(rule_id), f"{st} rule={str(rule)[:80]}")

    st, _ = call("POST", f"{api}/logs", {"title": "冒烟桥接-通知靶子"}, dev)
    check("POST /logs 触发 log_created 规则", st in (200, 201), f"{st}")

    st, nl = call("GET", f"{api}/notifications?limit=10")
    n_items = (nl.get("data") or {}).get("items") or []
    n_hit = next((n for n in n_items if n.get("source_id") == str(rule_id)), None)
    check(
        "notify 落库且可读（TD-07 不再空转）",
        st == 200 and n_hit is not None and "冒烟提醒锚点" in (n_hit.get("title") or ""),
        f"{st} items={len(n_items)}",
    )
    if n_hit is not None:
        st, marked = call("POST", f"{api}/notifications/{n_hit['id']}/read")
        check("单条已读落 read_at", st == 200 and (marked.get("data") or {}).get("read_at"), f"{st}")
    st, _ = call("POST", f"{api}/notifications/read-all")
    check("全部已读 200", st == 200, f"{st}")
    st, unread_after = call("GET", f"{api}/notifications?unread_only=true")
    check(
        "unread_only 清零（items 为空）",
        st == 200
        and int((unread_after.get("data") or {}).get("unread") or 0) == 0
        and not ((unread_after.get("data") or {}).get("items") or []),
        f"{st}",
    )
    st, _ = call("POST", f"{api}/notifications/999999/read")
    check("未知提醒 → 404 NOTIFICATION_NOT_FOUND", st == 404, f"{st}")
    call("DELETE", f"{api}/workflow/rules/{rule_id}", None, dev)

    print("\n== 16. 复盘与报告（M3-B/C） ==")
    from app.core.clock import local_today

    today = local_today().isoformat()
    st, rv_list = call("GET", f"{api}/reviews?kind=daily&date_from={today}&date_to={today}")
    rows = rv_list.get("data") or []
    check("GET /reviews 列表可读", st == 200, f"{st} n={len(rows)}")
    existing = next((r for r in rows if r.get("period_start") == today), None)
    if existing is None:
        # 今日无稿才写入：用户真写过时绝不 PATCH 真实稿（禁止碰用户数据）
        st, rv = call(
            "POST",
            f"{api}/reviews",
            {
                "kind": "daily",
                "period_start": today,
                "period_end": today,
                "sections": {"one_line": "冒烟复盘"},
            },
            dev,
        )
        review_id = (rv.get("data") or {}).get("id")
        check("POST /reviews 建当日草稿 201", st == 201 and bool(review_id), f"{st}")
        if review_id:
            SMOKE_REVIEW_IDS.append(review_id)
            st, fin = call(
                "PATCH",
                f"{api}/reviews/{review_id}",
                {"content": "冒烟复盘成稿", "status": "final"},
                dev,
            )
            fin_data = fin.get("data") or {}
            check(
                "PATCH 定稿 final + version→2",
                st == 200 and fin_data.get("status") == "final" and fin_data.get("version") == 2,
                f"{st}",
            )
            st, _ = call("PATCH", f"{api}/reviews/{review_id}", {"base_version": 1, "content": "x"}, dev)
            check("复盘 base_version 过期 → 409", st == 409, f"{st}")
    else:
        check("今日已有真实复盘，跳过写入（只读取证）", True, f"id={existing.get('id')}")

    st, rep = call("POST", f"{api}/reports/generate", {"kind": "day"})
    rep_data = rep.get("data") or {}
    check(
        "POST /reports/generate 日档出 Markdown",
        st == 200 and bool(rep_data.get("markdown")) and rep_data.get("source") in ("mock", "model"),
        f"{st} source={rep_data.get('source')}",
    )
    check("报告周期与今日对齐", rep_data.get("period_start") == today, str(rep_data.get("period_start")))
    if existing is None and review_id:
        check("当日有 final 复盘 → has_review=true", rep_data.get("has_review") is True)

    print("\n== 17. 知识库分享短链与计数（M3-D/F） ==")
    st, doc = call("POST", f"{api}/kb", {"title": "冒烟文档 分享锚点", "body": "# 冒烟\n正文", "tags": "冒烟,smoke"})
    doc_id = (doc.get("data") or {}).get("id")
    check("POST /kb 建文档 201", st == 201 and bool(doc_id), f"{st} id={doc_id}")
    if doc_id:
        SMOKE_DOC_IDS.append(doc_id)
        st, upd = call("PATCH", f"{api}/kb/{doc_id}", {"title": "冒烟文档 分享锚点 v2", "base_version": 1})
        check("PATCH 保存 version→2", st == 200 and (upd.get("data") or {}).get("version") == 2, f"{st}")
        st, _ = call("PATCH", f"{api}/kb/{doc_id}", {"body": "x", "base_version": 1})
        check("文档 base_version 过期 → 409", st == 409, f"{st}")
        st, vers = call("GET", f"{api}/kb/{doc_id}/versions")
        check("版本历史含 2 版", st == 200 and len(vers.get("data") or []) >= 2, f"{st}")
        st, rb = call("POST", f"{api}/kb/{doc_id}/rollback", {"version_no": 1})
        check("回滚 v1 落第三版", st == 200 and (rb.get("data") or {}).get("version") == 3, f"{st}")
        st, pub = call("POST", f"{api}/kb/{doc_id}/publish")
        token = (pub.get("data") or {}).get("share_token")
        check("发布得 share_token", st == 200 and bool(token), f"{st}")
        if token:
            st, anon = call("GET", f"{api}/pub/{token}")
            check(
                "匿名可读 /pub/{token}",
                st == 200 and (anon.get("title") or "").startswith("冒烟文档"),
                f"{st}",
            )
            call("GET", f"{api}/pub/{token}")  # 同 IP 同日再读一次：view 必须被去重
            st, dl = call_raw("GET", f"{api}/pub/{token}/download")
            check("匿名下载 .md 200", st == 200 and b"#" in dl, f"{st}")
            st, summ = call("GET", f"{api}/kb/stats/summary")
            top = (summ.get("data") or {}).get("top") or []
            mine = next((t for t in top if t.get("id") == doc_id), None)
            check(
                "计数卡：view 去重=1 / download=1",
                st == 200 and mine is not None and mine.get("views") == 1 and mine.get("downloads") == 1,
                f"{st} {mine}",
            )
            st, _ = call("POST", f"{api}/kb/{doc_id}/unpublish")
            check("撤销发布 200", st == 200, f"{st}")
            check("撤销后匿名 404", call("GET", f"{api}/pub/{token}")[0] == 404)

    st, rk = call("GET", f"{api}/ranking?period=week")
    rk_data = rk.get("data") or {}
    check(
        "GET /ranking 返回四项分 + 权重",
        st == 200
        and set((rk_data.get("scores") or {}).keys()) == {"output", "views", "share", "deposit"}
        and (rk_data.get("weights") or {}).get("output") is not None,
        f"{st} enabled={rk_data.get('enabled')}",
    )
    st, _ = call("POST", f"{api}/ranking/recompute?period=week")
    check("POST /ranking/recompute 兜底重算 200", st == 200, f"{st}")

    print("\n== 18. M4b：AI 流式 / 工具两段式 / 备份恢复 / 危险区 / 看板 ==")
    # 18.1 SSE 普通对话（mock 源：无 OPENAI_API_KEY 时按打字机分块）
    ctype, events = post_sse(
        f"{api}/assistant/chat/stream", {"query": "给我讲讲今天适合做什么", "use_rag": False}
    )
    kinds = [k for k, _ in events]
    meta_ev = next((d for k, d in events if k == "meta"), {})
    if meta_ev.get("conversation_id"):
        SMOKE_CONVERSATION_IDS.append(meta_ev["conversation_id"])
    check(
        "POST /assistant/chat/stream 返回 SSE（meta → delta* → done）",
        ctype.startswith("text/event-stream") and kinds[:1] == ["meta"] and "done" in kinds,
        f"ctype={ctype.split(';')[0]} kinds={kinds[:2]}..{kinds[-1:]}",
    )
    check("流式 delta 分块且 source=mock", "delta" in kinds and meta_ev.get("source") == "mock")
    check("done 带 message_id", any(k == "done" and d.get("message_id") for k, d in events))

    # 18.2 工具两段式（query_stats 只读，不写业务数据；写操作留痕口径同样断言）
    _, ev2 = post_sse(f"{api}/assistant/chat/stream", {"query": "今天统计情况怎么样"})
    tool_ev = next((d for k, d in ev2 if k == "tool_call"), None) or {}
    conv2 = next((d.get("conversation_id") for k, d in ev2 if k == "meta"), None)
    if conv2:
        SMOKE_CONVERSATION_IDS.append(conv2)
    tcid = tool_ev.get("tool_call_id")
    check(
        "工具提议 tool_call（query_stats/today）",
        tool_ev.get("name") == "query_stats" and (tool_ev.get("args") or {}).get("period") == "today",
        f"name={tool_ev.get('name')}",
    )
    if tcid:
        st, confirmed = call("POST", f"{api}/assistant/tool-calls/{tcid}/confirm", {})
        out = confirmed.get("data") or {}
        check(
            "confirm 执行并返回统计结果",
            st == 200
            and out.get("tool_status") == "executed"
            and isinstance((out.get("result") or {}).get("done"), int),
            f"{st} {str(out.get('result'))[:80]}",
        )
        st, again = call("POST", f"{api}/assistant/tool-calls/{tcid}/confirm", {})
        check(
            "confirm 幂等（重复确认不二次执行）",
            st == 200 and (again.get("data") or {}).get("tool_status") == "executed",
            f"{st}",
        )
        conn = sqlite3.connect(get_settings().sqlite_abspath)
        try:
            audit_rows = conn.execute(
                "SELECT detail FROM audit_logs WHERE action = 'ai.tool.query_stats' AND target_id = ?",
                (tcid,),
            ).fetchall()
        finally:
            conn.close()
        details = " ".join(r[0] or "" for r in audit_rows)
        check(
            "工具调用留痕（proposed + confirmed 双审计）",
            len(audit_rows) >= 2 and "proposed" in details and "confirmed" in details,
            f"rows={len(audit_rows)}",
        )

    # 18.3 备份 → 恢复 pending（两段式；冒烟不重启，pending 当场丢弃）
    st, made = call("POST", f"{api}/admin/backups", {})
    bname = (made.get("data") or {}).get("name")
    bsha = (made.get("data") or {}).get("sha256") or ""
    if bname:
        SMOKE_BACKUP_NAMES.append(bname)
    check(
        "POST /admin/backups 快照 + sha256 清单",
        st == 201 and bool(bname) and len(bsha) == 64,
        f"{st} {bname}",
    )
    st, listed = call("GET", f"{api}/admin/backups")
    ldata = listed.get("data") or {}
    check(
        "GET /admin/backups 列表含新快照且无 pending",
        st == 200
        and any(i.get("name") == bname for i in (ldata.get("items") or []))
        and not ldata.get("pending"),
        f"{st}",
    )
    st, restored = call("POST", f"{api}/admin/backups/{bname}/restore", {})
    rdata = restored.get("data") or {}
    check(
        "restore 两段式：写 pending + 提示重启",
        st == 200 and rdata.get("pending") is True and rdata.get("restart_required") is True,
        f"{st}",
    )
    st, listed2 = call("GET", f"{api}/admin/backups")
    pending = (listed2.get("data") or {}).get("pending") or {}
    check("列表反映 pending 状态", st == 200 and pending.get("name") == bname, f"{pending.get('name')}")
    db_file = get_settings().sqlite_abspath
    for suffix in (".restore-pending", ".restore-pending.meta.json"):
        Path(str(db_file) + suffix).unlink(missing_ok=True)
    st, listed3 = call("GET", f"{api}/admin/backups")
    check("pending 清理后回空", st == 200 and not (listed3.get("data") or {}).get("pending"))

    # 18.4 危险区二次确认（只测否定路径：正向 db:reset 是红线，真库永不在冒烟里执行）
    st, _ = call("POST", f"{api}/admin/db/reset", {"confirm": ""})
    check("db:reset 空 confirm → 400", st == 400, f"{st}")
    st, _ = call("POST", f"{api}/admin/db/reset", {"confirm": "wrong-user"})
    check("db:reset 错误 confirm → 400", st == 400, f"{st}")

    # 18.5 组长/BOSS 看板（auth off 下 local=super_admin，scope=all）
    st, board = call("GET", f"{api}/insights/members/today")
    members = board.get("data") or []
    ok_fields = isinstance(members, list) and all(
        {"user_id", "username", "done_today", "open_overdue"} <= set(m) for m in members
    )
    check(
        "GET /insights/members/today 范围与字段",
        st == 200 and ok_fields,
        f"{st} members={len(members)}",
    )

    print("\n== 19. 旧接口回归 ==")
    st, legacy = call("GET", f"{api}/logs?limit=5")
    legacy_ok = st == 200 and (isinstance(legacy, list) or "data" in legacy or "items" in legacy)
    check("GET /logs 仍可用（旧表未受影响）", legacy_ok, f"{st} {str(legacy)[:80]}")
    check("GET /stats/today 仍可用", call("GET", f"{api}/stats/today")[0] == 200)
    check("OpenAPI 可生成", call("GET", f"{args.base}/openapi.json")[0] == 200)

    if not args.keep:
        print("\n== 20. 清理冒烟数据 ==")
        cleanup()
        # 已经清过了，摘掉 atexit 钩子，避免退出时再扫一遍（幂等但多一次写库）
        atexit.unregister(cleanup)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{'=' * 52}\n共 {len(RESULTS)} 项，通过 {len(RESULTS) - len(failed)}，失败 {len(failed)}")
    for label, _, info in failed:
        print(f"  FAILED: {label} {info}")
    return 1 if failed else 0


def cleanup() -> None:
    """硬删冒烟数据，change_log 同步清掉——否则测试垃圾会被当成真变更同步到其它设备。

    但删除范围**必须带本次运行的时间下界**：`entity_id` 只是个数字串，冒烟新建的
    task id 完全可能和历史里已硬删过的实体撞号（id 被重用）。按裸 entity_id 删
    会连带抹掉别人的变更史——实测踩过：`seed_demo --purge --hard` 之后跑冒烟，
    change_log 被多删出 10 个 id 空洞。冒烟只能删自己刚造成的那几行。
    """
    conn = sqlite3.connect(get_settings().sqlite_abspath)
    try:
        ids = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM tasks WHERE title LIKE '冒烟任务 %' OR title LIKE '冒烟桥接-%'"
            )
        ]
        ph = ",".join("?" * len(ids)) if ids else "NULL"
        for (tid,) in conn.execute(f"SELECT id FROM tasks WHERE id IN ({ph})", ids):
            s = str(tid)
            conn.execute(
                "DELETE FROM change_log WHERE entity_type = 'task' AND entity_id = ? AND ts >= ?",
                (s, RUN_STARTED_AT),
            )
            # entity_type 必须带上：entity_id 只是数字串，不区分会误删同 id 的其它实体冲突记录
            conn.execute(
                "DELETE FROM sync_conflicts WHERE entity_type = 'task' AND entity_id = ? AND created_at >= ?",
                (s, RUN_STARTED_AT),
            )
        time_ids = [
            str(r[0]) for r in conn.execute(f"SELECT id FROM time_entries WHERE task_id IN ({ph})", ids)
        ]
        tph = ",".join("?" * len(time_ids)) if time_ids else "NULL"
        conn.execute(
            f"DELETE FROM change_log WHERE entity_type = 'time_entry' AND entity_id IN ({tph}) AND ts >= ?",
            [*time_ids, RUN_STARTED_AT],
        )
        conn.execute(f"DELETE FROM task_tags WHERE task_id IN ({ph})", ids)
        conn.execute(f"DELETE FROM task_subtasks WHERE task_id IN ({ph})", ids)
        conn.execute(f"DELETE FROM time_entries WHERE task_id IN ({ph})", ids)
        conn.execute(f"DELETE FROM tasks WHERE id IN ({ph})", ids)
        conn.execute("DELETE FROM projects WHERE name = '冒烟项目'")
        conn.execute("DELETE FROM tags WHERE name IN ('smoke', 'm0', 'bridge')")
        # 信息域三实体（M2 冒烟）：行标题/内容统一「冒烟」前缀。change_log 同样按
        # 时间下界清——entity_id 只是数字串，id 被重用时会误删别人的变更史。
        for etype, table, col in (
            ("capture", "captures", "content"),
            ("material", "materials", "title"),
            ("event", "events", "title"),
        ):
            eids = [str(r[0]) for r in conn.execute(f"SELECT id FROM {table} WHERE {col} LIKE '冒烟%'")]
            if not eids:
                continue
            eph = ",".join("?" * len(eids))
            conn.execute(
                f"DELETE FROM change_log WHERE entity_type = ? AND entity_id IN ({eph}) AND ts >= ?",
                [etype, *eids, RUN_STARTED_AT],
            )
            conn.execute(f"DELETE FROM {table} WHERE id IN ({eph})", eids)
        # 旧表侧也得清：留着桥接会把它再搬回 tasks，等于给真库留测试垃圾
        log_ids = [r[0] for r in conn.execute("SELECT id FROM log_entries WHERE title LIKE '冒烟桥接-%'")]
        if log_ids:
            lph = ",".join("?" * len(log_ids))
            conn.execute(f"DELETE FROM subtasks WHERE log_id IN ({lph})", log_ids)
            conn.execute(f"DELETE FROM log_entries WHERE id IN ({lph})", log_ids)
        # 文件域（M2-C）：根副本 + 派生索引 + fs.open 审计。file_nodes 先删（外键指向根）。
        file_root_ids = [r[0] for r in conn.execute("SELECT id FROM file_roots WHERE label LIKE '冒烟%'")]
        if file_root_ids:
            fph = ",".join("?" * len(file_root_ids))
            conn.execute(f"DELETE FROM file_nodes WHERE root_id IN ({fph})", file_root_ids)
            conn.execute(f"DELETE FROM file_roots WHERE id IN ({fph})", file_root_ids)
        # 审计只清本次冒烟写的 fs.open（detail 带「冒烟」根名），不碰真实操作记录
        conn.execute(
            "DELETE FROM audit_logs WHERE action = 'fs.open' AND created_at >= ? AND detail LIKE '%冒烟%'",
            (RUN_STARTED_AT,),
        )
        # M2-D：提醒中心（规则 + 落库提醒）与 FTS 索引（标题已逐字分调，用「冒 烟」匹配）
        conn.execute("DELETE FROM notifications WHERE title LIKE '冒烟%' OR body LIKE '%冒烟%'")
        conn.execute("DELETE FROM workflow_rules WHERE name LIKE '冒烟%'")
        conn.execute("DELETE FROM search_index WHERE title LIKE '%冒 烟%'")
        # M3 域（M3-F 冒烟）：复盘 / 文档 / 版本 / 计数 / FTS。documents 不进 sync（无 change_log），
        # review 进 sync（按 entity + 时间下界清）；ranking_snapshot 是派生数据，读即重算不动它。
        for rid in SMOKE_REVIEW_IDS:
            conn.execute(
                "DELETE FROM change_log WHERE entity_type = 'review' AND entity_id = ? AND ts >= ?",
                (str(rid), RUN_STARTED_AT),
            )
            conn.execute(
                "DELETE FROM search_index WHERE entity = 'review' AND entity_id = ?", (str(rid),)
            )
            conn.execute("DELETE FROM reviews WHERE id = ?", (rid,))
        for did in SMOKE_DOC_IDS:
            conn.execute(
                "DELETE FROM search_index WHERE entity = 'document' AND entity_id = ?", (str(did),)
            )
            conn.execute("DELETE FROM document_stats WHERE document_id = ?", (did,))
            conn.execute("DELETE FROM document_versions WHERE document_id = ?", (did,))
            conn.execute("DELETE FROM documents WHERE id = ?", (did,))
        # M4b（F 收尾冒烟）：AI 会话/消息 + 工具与备份审计 + 快照文件 + pending 兜底。
        # 对话消息不靠标题 LIKE：按本次记录的 conversation_id 精确删（会话软删后消息仍占表）。
        for cid in SMOKE_CONVERSATION_IDS:
            conn.execute("DELETE FROM assistant_messages WHERE conversation_id = ?", (cid,))
            conn.execute("DELETE FROM conversations WHERE id = ?", (cid,))
        conn.execute(
            "DELETE FROM audit_logs WHERE action LIKE 'ai.tool.%' AND created_at >= ?",
            (RUN_STARTED_AT,),
        )
        conn.execute(
            "DELETE FROM audit_logs WHERE action IN ('backup.create', 'backup.restore') AND created_at >= ?",
            (RUN_STARTED_AT,),
        )
        # pending 兜底：任何残留都必须在退出前清掉，否则下次启动会真的应用恢复
        db_file = get_settings().sqlite_abspath
        for suffix in (".restore-pending", ".restore-pending.meta.json"):
            Path(str(db_file) + suffix).unlink(missing_ok=True)
        backup_dir = get_settings().backup_abspath
        for bname in SMOKE_BACKUP_NAMES:
            (backup_dir / bname).unlink(missing_ok=True)
            (backup_dir / (bname + ".sha256.json")).unlink(missing_ok=True)
        conn.commit()
        left = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE title LIKE '冒烟任务 %' OR title LIKE '冒烟桥接-%'"
        ).fetchone()[0]
        info_left = sum(
            conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} LIKE '冒烟%'").fetchone()[0]
            for _, table, col in (("c", "captures", "content"), ("m", "materials", "title"), ("e", "events", "title"))
        )
        logs_left = conn.execute(
            "SELECT COUNT(*) FROM change_log WHERE patch LIKE '%冒烟任务%' OR patch LIKE '%冒烟桥接%'"
        ).fetchone()[0]
        legacy_left = conn.execute(
            "SELECT COUNT(*) FROM log_entries WHERE title LIKE '冒烟桥接-%'"
        ).fetchone()[0]
        files_left = conn.execute("SELECT COUNT(*) FROM file_roots WHERE label LIKE '冒烟%'").fetchone()[0]
        m3_left = conn.execute(
            "SELECT COUNT(*) FROM reviews WHERE sections LIKE '%冒烟复盘%'"
        ).fetchone()[0] + conn.execute("SELECT COUNT(*) FROM documents WHERE title LIKE '冒烟文档%'").fetchone()[0]
        chat_left = sum(
            conn.execute("SELECT COUNT(*) FROM conversations WHERE id = ?", (cid,)).fetchone()[0]
            for cid in SMOKE_CONVERSATION_IDS
        )
        audit_left = conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action LIKE 'ai.tool.%' AND created_at >= ?",
            (RUN_STARTED_AT,),
        ).fetchone()[0]
        pending_left = Path(str(db_file) + ".restore-pending").is_file()
        print(
            f"  已清理（冒烟 tasks {len(ids)} / 旧记录 {len(log_ids)}），"
            f"残留 tasks={left} info={info_left} files={files_left} m3={m3_left} "
            f"chat={chat_left} audit={audit_left} pending={pending_left} "
            f"change_log={logs_left} log_entries={legacy_left}"
        )
    finally:
        conn.close()
        for smoke_dir in SMOKE_DIRS:
            shutil.rmtree(smoke_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
