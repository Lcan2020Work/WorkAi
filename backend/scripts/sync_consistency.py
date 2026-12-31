"""本地↔线上同步一致性实跑（M5-E / PROD §5.5 / §七验收 2 与 9 的本地可重复口径）。

口径：隔离临时库 + 进程内 ASGI（复用 load_replay.make_client 的生产库拦截闸门），
两设备 header `X-Device-Id: local-A` / `cloud-B` 模拟本机与线上两端，逐段断言：

  1. 增量对账：A push 20 条 create → B 从 0 全量拉 20/20 → B push 20 条 create →
     A 从自己的游标增量拉 20/20（不重不丢，next_cursor 与 server_cursor 对齐）；
  2. 冲突闭环：A 用 base_version=1 更新（version 1→2）→ B 拿旧 base_version=1 更新 →
     逐条 conflict + sync_conflicts 落库；取详情（两端内容）→ 按 §四.12 红线先用
     server_snapshot.version push merged 载荷到 applied → resolve('merged') → open 归零 →
     A 增量拉取看到收敛后的字段；
  3. TD-21 设备登记：同步请求按 X-Device-Id upsert sync_devices（platform 由 UA 推断），
     /sync/state 回本设备 device 字段；不带 header 不写设备表；
  4. change_log 压缩协同：把 ts 回拨 250 天模拟存量 → dry-run 只统计 → 按 180 天窗口压缩
     → min_cursor > 0 且持久化；/sync/state 与 /sync/changes 都带 min_cursor；
     新设备 C 从 cursor=0 全量重拉重建状态，与任务表活跃/删除集合一致
     （每实体最新 op 胜出、delete 墓碑生效）；从 min_cursor 增量拉取不重不丢；
     压缩后新写的游标仍大于历史最大（自增序列未重置）。

退出码：0 全部断言 PASS / 1 有 FAIL / 2 参数或启动错误。
"""

import argparse
import shutil
import sys
import uuid
from datetime import timedelta
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
BACKEND = SCRIPTS.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(SCRIPTS))  # 复用 load_replay 的隔离库模式（同目录 import）

PUSH = "/api/v1/sync/push"
CHANGES = "/api/v1/sync/changes"
STATE = "/api/v1/sync/state"
CONFLICTS = "/api/v1/sync/conflicts"
TASKS = "/api/v1/tasks"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    """记录一条断言（不抛异常：一次跑完把所有红灯看全）。"""
    passed = bool(ok)
    CHECKS.append((name, passed, detail))
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))
    return passed


# ---------------- HTTP / 操作构造 ----------------
def _create_op(title: str) -> dict:
    return {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "create",
        "payload": {"title": title},
    }


def _update_op(task_id: int, base_version: int, payload: dict) -> dict:
    return {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "update",
        "entity_id": task_id,
        "base_version": base_version,
        "payload": payload,
    }


def _delete_op(task_id: int) -> dict:
    return {
        "client_op_id": str(uuid.uuid4()),
        "entity": "task",
        "op": "delete",
        "entity_id": task_id,
    }


def _pushed(client, headers: dict, ops: list[dict]) -> dict:
    resp = client.post(PUSH, json={"ops": ops}, headers=headers)
    if resp.status_code != 200:
        raise SystemExit(f"push 整批不该非 200：{resp.status_code} {resp.text[:200]}")
    return resp.json()["data"]


def _changes(client, since: int, limit: int = 200) -> dict:
    resp = client.get(CHANGES, params={"since": since, "limit": limit})
    if resp.status_code != 200:
        raise SystemExit(f"changes 请求失败：{resp.status_code} {resp.text[:200]}")
    return resp.json()["data"]


def _pull_all(client, since: int = 0) -> tuple[list[dict], int, int]:
    """从 since 起按页拉完，返回 (全部行, 末端游标, min_cursor)。"""
    rows: list[dict] = []
    cursor = since
    last_min = 0
    for _ in range(100):
        data = _changes(client, cursor, 200)
        rows.extend(data["changes"])
        last_min = data["min_cursor"]
        if not data["has_more"]:
            return rows, data["next_cursor"], last_min
        nxt = int(data["next_cursor"])
        if nxt <= cursor:
            raise SystemExit(f"游标未推进（cursor={cursor} next={nxt}），防止死循环中止")
        cursor = nxt
    raise SystemExit("分页超过 100 页仍未收敛，库是不是异常大了？")


def run(client) -> bool:
    """跑完整一致性剧本（全部断言写入 CHECKS）。"""
    from sqlalchemy import func, select, update as sa_update

    from app.db.engine import session_scope
    from app.db.models import AppSetting, ChangeLog, SyncDevice, Task
    from app.db.models.base import now_utc
    from app.shared.sync.compaction import MIN_CURSOR_KEY, compact_change_log, read_min_cursor

    headers_a = {"X-Device-Id": "local-A", "User-Agent": "WorkAiSyncCheck/1.0 Electron/33.0.0"}
    headers_b = {"X-Device-Id": "cloud-B", "User-Agent": "WorkAiSyncCheck/1.0 (Linux; Android 14)"}
    headers_c = {"X-Device-Id": "web-C", "User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}

    # ---------- 1) A 推 20 条 create ----------
    print("\n[1] local-A 推 20 条 create")
    res_a = _pushed(client, headers_a, [_create_op(f"local-A 任务 {i:02d}") for i in range(1, 21)])
    a_ids = [int(r["entity_id"]) for r in res_a["results"]]
    check(
        "1a. A 的 20 条 create 全部 applied",
        res_a["applied"] == 20 and res_a["failures"] == 0 and res_a["conflicts"] == 0,
        f"applied={res_a['applied']} failures={res_a['failures']}",
    )
    device_a_after_push = res_a.get("device") or {}
    check(
        "1b. push 响应带 min_cursor 与 device 字段（M5-E）",
        res_a.get("min_cursor") == 0
        and device_a_after_push.get("device_key") == "local-A"
        and bool(device_a_after_push.get("last_pushed_at")),
        f"min_cursor={res_a.get('min_cursor')} device={device_a_after_push.get('device_key')}",
    )
    cursor_a = int(res_a["server_cursor"])

    # ---------- 2) B 从 0 拉取 A 的变更 ----------
    print("\n[2] cloud-B 从 cursor=0 拉取 A 的变更")
    b_page = _changes(client, 0, 200)
    b_creates = [c for c in b_page["changes"] if c["op"] == "create" and c["entity_type"] == "task"]
    check(
        "2a. B 拉到 20/20 条 create",
        len(b_page["changes"]) == 20 and len(b_creates) == 20 and not b_page["has_more"],
        f"changes={len(b_page['changes'])} creates={len(b_creates)}",
    )
    check(
        "2b. 拉到的 entity_id 集合与 A 建的一致",
        {str(i) for i in a_ids} == {c["entity_id"] for c in b_creates},
    )
    check("2c. 未压缩时 min_cursor == 0", b_page["min_cursor"] == 0, f"min_cursor={b_page['min_cursor']}")

    # ---------- 3) B 推 20 条 create → A 增量拉 ----------
    print("\n[3] cloud-B 推 20 条 create → local-A 增量拉取")
    res_b = _pushed(client, headers_b, [_create_op(f"cloud-B 任务 {i:02d}") for i in range(1, 21)])
    b_ids = [int(r["entity_id"]) for r in res_b["results"]]
    check(
        "3a. B 的 20 条 create 全部 applied",
        res_b["applied"] == 20 and res_b["failures"] == 0,
        f"applied={res_b['applied']} failures={res_b['failures']}",
    )
    a_inc = _changes(client, cursor_a, 200)
    a_inc_ids = {c["entity_id"] for c in a_inc["changes"]}
    check(
        "3b. A 从自身游标增量拉到 B 的 20/20 条 create（不重不丢）",
        len(a_inc["changes"]) == 20
        and all(c["op"] == "create" and c["cursor"] > cursor_a for c in a_inc["changes"])
        and a_inc_ids == {str(i) for i in b_ids}
        and not a_inc["has_more"],
        f"changes={len(a_inc['changes'])}",
    )
    check(
        "3c. A 增量 next_cursor == B push 后的 server_cursor",
        a_inc["next_cursor"] == res_b["server_cursor"],
        f"next={a_inc['next_cursor']} server={res_b['server_cursor']}",
    )

    # ---------- 4) 冲突闭环 ----------
    print("\n[4] 版本冲突闭环（冲突 → 详情 → merged push → resolve → 两端收敛）")
    target = a_ids[0]
    res = _pushed(client, headers_a, [_update_op(target, 1, {"title": "local-A 改过标题"})])
    first = res["results"][0]
    check(
        "4a. A 用 base_version=1 更新成功，version 1→2",
        res["applied"] == 1 and first["status"] == "applied" and first.get("version") == 2,
        f"applied={res['applied']} version={first.get('version')}",
    )
    cursor_a = int(res["server_cursor"])

    res = _pushed(
        client, headers_b, [_update_op(target, 1, {"title": "cloud-B 旧基线改写", "priority": "urgent"})]
    )
    first = res["results"][0]
    check(
        "4b. B 拿旧 base_version=1 更新被判 conflict（整批仍 200）",
        res["conflicts"] == 1
        and res["applied"] == 0
        and res["failures"] == 0
        and first["status"] == "conflict"
        and first.get("server_version") == 2,
        f"conflicts={res['conflicts']} status={first['status']} server_version={first.get('server_version')}",
    )

    summary = client.get(CONFLICTS).json()["data"]
    cid = summary["items"][0]["id"] if summary.get("items") else None
    check(
        "4c. /sync/conflicts 打开 1 条且指向目标任务",
        summary["open"] == 1 and cid is not None and summary["items"][0]["entity_id"] == str(target),
        f"open={summary['open']} conflict_id={cid}",
    )

    detail = client.get(f"{CONFLICTS}/{cid}").json()["data"]
    check(
        "4d. 冲突详情带回两端内容（local_patch / server_snapshot）",
        detail["local_patch"] == {"title": "cloud-B 旧基线改写", "priority": "urgent"}
        and detail["server_snapshot"]["title"] == "local-A 改过标题"
        and detail["server_snapshot"]["version"] == 2,
        f"server_version={detail['server_snapshot']['version']}",
    )

    merged_title = "合并后标题（A 标题 + B 优先级）"
    server_version = int(detail["server_snapshot"]["version"])
    res = _pushed(
        client,
        headers_b,
        [_update_op(target, server_version, {"title": merged_title, "priority": "urgent"})],
    )
    check(
        "4e. 按 §四.12 先用 server_version=2 push merged 到 applied（version→3）",
        res["applied"] == 1
        and res["conflicts"] == 0
        and res["results"][0]["status"] == "applied"
        and res["results"][0].get("version") == 3,
        f"version={res['results'][0].get('version')}",
    )

    resolve = client.post(f"{CONFLICTS}/{cid}/resolve", json={"resolution": "merged"})
    check(
        "4f. resolve('merged') 200 且 open 归零",
        resolve.status_code == 200 and client.get(CONFLICTS).json()["data"]["open"] == 0,
        f"http={resolve.status_code}",
    )

    a_inc2 = _changes(client, cursor_a, 200)
    mine = [c for c in a_inc2["changes"] if c["entity_id"] == str(target) and c["op"] == "update"]
    check(
        "4g. A 增量拉取看到收敛后的字段（标题/优先级/版本）",
        bool(mine)
        and mine[-1]["patch"].get("title") == merged_title
        and mine[-1]["patch"].get("priority") == "urgent"
        and mine[-1].get("version") == 3,
        f"patch={mine[-1]['patch'] if mine else None}",
    )

    # ---------- 5) TD-21 设备登记 ----------
    print("\n[5] TD-21 设备登记（sync_devices upsert + /sync/state device 字段）")
    with session_scope() as session:
        devices = {d.device_key: d for d in session.execute(select(SyncDevice)).scalars().all()}
    dev_a, dev_b = devices.get("local-A"), devices.get("cloud-B")
    check(
        "5a. 同步请求按 X-Device-Id 登记恰好两行（local-A / cloud-B）",
        set(devices) == {"local-A", "cloud-B"},
        f"keys={sorted(devices)}",
    )
    check(
        "5b. platform 由 UA 推断（electron / android）+ name 为 UA 摘要",
        dev_a is not None
        and dev_b is not None
        and dev_a.platform == "electron"
        and dev_b.platform == "android"
        and dev_a.name == headers_a["User-Agent"][:80]
        and dev_b.name == headers_b["User-Agent"][:80],
        f"A={getattr(dev_a, 'platform', None)} B={getattr(dev_b, 'platform', None)}",
    )
    check(
        "5c. last_seen_at / last_pushed_at 已落库且 last_cursor > 0",
        dev_a is not None
        and dev_b is not None
        and dev_a.last_seen_at is not None
        and dev_a.last_pushed_at is not None
        and dev_b.last_pushed_at is not None
        and int(dev_a.last_cursor or 0) > 0,
    )
    state_a = client.get(STATE, headers=headers_a).json()["data"]
    check(
        "5d. /sync/state 回本设备 device，last_cursor 追平 server_cursor",
        (state_a.get("device") or {}).get("device_key") == "local-A"
        and state_a["device"].get("last_cursor") == state_a["server_cursor"],
        f"last_cursor={state_a['device'].get('last_cursor') if state_a.get('device') else None} "
        f"server_cursor={state_a['server_cursor']}",
    )
    state_anon = client.get(STATE).json()["data"]
    with session_scope() as session:
        device_count = int(session.execute(select(func.count()).select_from(SyncDevice)).scalar() or 0)
    check(
        "5e. 不带 X-Device-Id 不回 device、不新增设备行",
        state_anon.get("device") is None and device_count == 2,
        f"device={state_anon.get('device')} rows={device_count}",
    )

    # ---------- 6) change_log 压缩与 min_cursor ----------
    print("\n[6] change_log 压缩协同（min_cursor / 全量重建 / 序列不重置）")
    prep_del = _pushed(client, headers_a, [_delete_op(b_ids[0])])
    prep_upd = _pushed(client, headers_a, [_update_op(b_ids[1], 1, {"status": "doing"})])
    check(
        "6a. 准备：A 删 B 的任务（墓碑）+ 更新另一任务（造同实体多行）",
        prep_del["applied"] == 1
        and prep_upd["applied"] == 1
        and prep_upd["results"][0].get("version") == 2,
        f"delete_applied={prep_del['applied']} update_version={prep_upd['results'][0].get('version')}",
    )

    with session_scope() as session:
        rows_before = session.execute(
            select(ChangeLog.id, ChangeLog.entity_type, ChangeLog.entity_id, ChangeLog.op).order_by(
                ChangeLog.id
            )
        ).all()
    ids_before = {int(r[0]) for r in rows_before}
    historic_max = max(ids_before)
    latest_by_entity: dict[tuple[str, str], int] = {}
    delete_ids: set[int] = set()
    for rid, et, eid, op in rows_before:
        key = (et, eid)
        latest_by_entity[key] = max(latest_by_entity.get(key, 0), int(rid))
        if op == "delete":
            delete_ids.add(int(rid))
    # 全部行都被回拨到窗口外后，应删的 = 非 delete 且非本实体最新
    expected_doomed = {
        int(rid)
        for rid, et, eid, op in rows_before
        if int(rid) != latest_by_entity[(et, eid)] and op != "delete"
    }
    check(
        "6b. 剧本前置：存在可删的旧非最新行与 delete 墓碑",
        len(expected_doomed) >= 2 and len(delete_ids) >= 1,
        f"总行 {len(ids_before)} / 预期删 {len(expected_doomed)} / 墓碑 {len(delete_ids)}",
    )

    old_ts = now_utc() - timedelta(days=250)
    with session_scope() as session:
        session.execute(sa_update(ChangeLog).values(ts=old_ts))

    with session_scope() as session:
        dry = compact_change_log(session, retention_days=180, dry_run=True)
        count_after_dry = int(session.execute(select(func.count()).select_from(ChangeLog)).scalar() or 0)
        min_after_dry = read_min_cursor(session)
    check(
        "6c. dry-run 只统计不删（行数与水位不变，deleted 数吻合预期）",
        dry["dry_run"] is True
        and dry["deleted"] == len(expected_doomed)
        and count_after_dry == len(ids_before)
        and min_after_dry == 0,
        f"dry.deleted={dry['deleted']} rows={count_after_dry} min_cursor={min_after_dry}",
    )

    with session_scope() as session:
        stats = compact_change_log(session, retention_days=180)
    expected_min = max(expected_doomed)
    check(
        "6d. 压缩结果吻合保留规则（删除数/最大被删 id/水位/保留数）",
        stats["deleted"] == len(expected_doomed)
        and stats["max_deleted_id"] == expected_min
        and stats["min_cursor"] == expected_min
        and stats["kept"] == len(ids_before) - len(expected_doomed),
        f"deleted={stats['deleted']} kept={stats['kept']} min_cursor={stats['min_cursor']}",
    )

    with session_scope() as session:
        remaining = session.execute(
            select(ChangeLog.id, ChangeLog.entity_type, ChangeLog.entity_id, ChangeLog.op)
        ).all()
        min_db = read_min_cursor(session)
        app_row = session.get(AppSetting, MIN_CURSOR_KEY)
    remaining_ids = {int(r[0]) for r in remaining}
    check(
        "6e. 压缩后：仅删预期旧行，每实体最新一条与全部 delete 墓碑都还在",
        remaining_ids == ids_before - expected_doomed
        and set(latest_by_entity.values()) <= remaining_ids
        and delete_ids <= remaining_ids,
        f"保留 {len(remaining_ids)} 行",
    )
    check(
        "6f. min_cursor 持久化到 app_settings（API 读到的与库里一致）",
        min_db == stats["min_cursor"]
        and app_row is not None
        and int(app_row.value) == stats["min_cursor"],
        f"db={min_db} setting={getattr(app_row, 'value', None)}",
    )

    state_after = client.get(STATE).json()["data"]
    page_after = _changes(client, 0, 200)
    check(
        "6g. /sync/state 与 /sync/changes 都暴露 min_cursor；全量拉取恰为保留行",
        state_after["min_cursor"] == stats["min_cursor"]
        and page_after["min_cursor"] == stats["min_cursor"]
        and len(page_after["changes"]) == stats["kept"]
        and not page_after["has_more"],
        f"state.min_cursor={state_after['min_cursor']} changes={len(page_after['changes'])}",
    )

    # 新设备 C：cursor=0 全量重拉（对应前端 min_cursor 跳窗后的重基线口径）
    pulled_c, cursor_c, min_c = _pull_all(client, 0)
    pulled_ids = [int(c["cursor"]) for c in pulled_c]
    check(
        "6h. 新设备 C 从 0 分页重拉拿到全部保留行、不重不丢",
        len(pulled_c) == stats["kept"]
        and len(set(pulled_ids)) == len(pulled_ids)
        and set(pulled_ids) == remaining_ids
        and cursor_c == historic_max
        and min_c == stats["min_cursor"],
        f"rows={len(pulled_c)} cursor={cursor_c}",
    )

    recon: dict[str, dict] = {}
    for c in pulled_c:
        st = recon.setdefault(c["entity_id"], {"deleted": False, "last_version": None, "last_cursor": 0})
        st["last_cursor"] = int(c["cursor"])
        st["last_version"] = c.get("version")
        st["deleted"] = c["op"] == "delete"  # 最新 op 胜出：delete 即墓碑生效
    with session_scope() as session:
        task_rows = session.execute(
            select(Task.id, Task.deleted_at, Task.title, Task.priority, Task.version)
        ).all()
    by_id = {str(tid): (del_at, title, priority, version) for tid, del_at, title, priority, version in task_rows}
    db_active = {tid for tid, (del_at, *_rest) in by_id.items() if del_at is None}
    db_deleted = {tid for tid, (del_at, *_rest) in by_id.items() if del_at is not None}
    recon_active = {eid for eid, st in recon.items() if not st["deleted"]}
    recon_deleted = {eid for eid, st in recon.items() if st["deleted"]}
    check(
        "6i. C 全量重建的活跃/删除集合与任务表一致（墓碑生效、无复活）",
        recon_active == db_active
        and recon_deleted == db_deleted
        and len(recon) == len(by_id),
        f"重建 {len(recon)} / 表 {len(by_id)} / 活跃 {len(db_active)} / 删除 {len(db_deleted)}",
    )
    target_state = recon.get(str(target), {})
    check(
        "6j. 压缩前已收敛的目标任务在重拉后仍是 v3 的 merged 结果",
        target_state.get("last_version") == 3
        and target_state.get("deleted") is False
        and by_id[str(target)][1] == merged_title
        and by_id[str(target)][2] == "urgent"
        and int(by_id[str(target)][3]) == 3,
        f"version={target_state.get('last_version')} title={by_id[str(target)][1]}",
    )

    min_cursor = int(stats["min_cursor"])
    inc = _changes(client, min_cursor, 200)
    inc_ids = [int(c["cursor"]) for c in inc["changes"]]
    expected_inc = sorted(rid for rid in remaining_ids if rid > min_cursor)
    check(
        "6k. 从 min_cursor 增量拉取 = 库里 id > min_cursor 的全部行（不重不丢）",
        inc_ids == expected_inc
        and len(set(inc_ids)) == len(inc_ids)
        and inc["next_cursor"] == historic_max
        and inc["min_cursor"] == min_cursor,
        f"返回 {len(inc_ids)} / 期望 {len(expected_inc)}",
    )

    res_c = _pushed(client, headers_c, [_create_op("web-C 压缩后新任务")])
    new_cursor = int(res_c["server_cursor"])
    with session_scope() as session:
        max_now = int(session.execute(select(func.max(ChangeLog.id))).scalar() or 0)
        device_c = session.execute(
            select(SyncDevice).where(SyncDevice.device_key == "web-C")
        ).scalar_one_or_none()
    check(
        "6l. 压缩后新写游标仍大于历史最大（自增序列未重置，游标单调不回退）",
        res_c["applied"] == 1 and new_cursor > historic_max and max_now == new_cursor,
        f"历史最大 {historic_max} → 新游标 {new_cursor}",
    )
    check(
        "6m. 新设备 C 的 push 也完成设备登记（platform 默认 web）",
        device_c is not None
        and (res_c.get("device") or {}).get("device_key") == "web-C"
        and bool((res_c.get("device") or {}).get("last_pushed_at"))
        and device_c.platform == "web",
        f"platform={getattr(device_c, 'platform', None)}",
    )
    inc_new = _changes(client, historic_max, 200)
    check(
        "6n. 压缩后新行可被增量拉到",
        [int(c["cursor"]) for c in inc_new["changes"]] == [new_cursor],
        f"changes={len(inc_new['changes'])}",
    )

    return all(ok for _, ok, _ in CHECKS)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="本地↔线上同步一致性实跑（隔离临时库）")
    parser.add_argument("--db", default=None, help="保留隔离库到指定路径（默认临时目录用完即删）")
    args = parser.parse_args(argv)

    from load_replay import _dispose_engine, make_client

    client, tmp, stack = make_client(Path(args.db) if args.db else None)
    print("口径：隔离临时库（进程内 ASGI；两设备 X-Device-Id: local-A / cloud-B）")
    try:
        run(client)
    finally:
        stack.close()
        _dispose_engine()
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in CHECKS if ok)
    failed = [name for name, ok, _ in CHECKS if not ok]
    print("\n" + "=" * 56)
    print(f"同步一致性实跑：{passed}/{len(CHECKS)} 项通过")
    if failed:
        for name in failed:
            print(f"  FAIL  {name}")
        print("结论：FAIL —— 同步协议/容量路径有回归，不能发布")
        return 1
    print("结论：PASS —— 增量对账 / 冲突闭环 / 设备登记 / change_log 压缩与 min_cursor 协同全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
