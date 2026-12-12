"""信息域三表 REST 契约（M2-A，信息管理.md §三）。

锁的是「表建好了、接口接上了」之外最容易回归的语义：
  - capture 状态单向流转（D-18）：`pending → filed | discarded`，回退 409；
  - capture 转任务/转资料是同事务两条变更流，且不可重复转出（CAPTURE_ALREADY_FILED）；
  - material.kind 创建后不可改（D-22），link/file 各自必填项缺一即 400；
  - event 时间窗：`date` 是本地日历日，跨天事件在相邻两天都出现（§三.3）。
"""

import uuid
from datetime import date

CAPTURES = "/api/v1/captures"
MATERIALS = "/api/v1/materials"
EVENTS = "/api/v1/events"
TASKS = "/api/v1/tasks"

# 本地日 2026-12-03（UTC+8）→ UTC 半开区间 [2026-12-02T16:00, 2026-12-03T16:00)
DAY = date(2026, 12, 3)


def _err(resp):
    return resp.json()["error"]["code"]


def create_capture(client, **body):
    resp = client.post(CAPTURES, json={"content": "灵感正文", **body})
    assert resp.status_code == 201, resp.text[:300]
    return resp.json()["data"]


# ── captures ────────────────────────────────────────────────────────────
def test_capture_create_defaults_and_requires_content(client):
    """默认 kind=text / status=pending；空内容回带码 400（不是无码 422）。"""
    data = create_capture(client, content="  第一行灵感\n第二行")
    assert (data["kind"], data["status"]) == ("text", "pending")

    blank = client.post(CAPTURES, json={"content": "   "})
    assert blank.status_code == 422, blank.text[:300]
    assert _err(blank) == "CAPTURE_CONTENT_REQUIRED"


def test_capture_update_and_kind_immutable(client):
    data = create_capture(client)
    cid = data["id"]

    resp = client.patch(f"{CAPTURES}/{cid}", json={"content": "改过的内容"})
    assert resp.status_code == 200, resp.text[:300]
    assert resp.json()["data"]["content"] == "改过的内容"

    # kind 不在 patchable 白名单：显式报错好过静默忽略
    bad = client.patch(f"{CAPTURES}/{cid}", json={"kind": "link"})
    assert bad.status_code == 422, bad.text[:300]
    assert _err(bad) == "CAPTURE_KIND_IMMUTABLE"


def test_capture_status_is_one_way(client):
    """D-18：pending → discarded 后不可再回 filed；回退必须 409 而不是静默成功。"""
    data = create_capture(client)
    cid = data["id"]

    resp = client.post(f"{CAPTURES}/{cid}/discard")
    assert resp.status_code == 200, resp.text[:300]
    assert resp.json()["data"]["status"] == "discarded"

    again = client.patch(f"{CAPTURES}/{cid}", json={"status": "filed"})
    assert again.status_code == 409, again.text[:300]
    assert _err(again) == "CAPTURE_ALREADY_FILED"


def test_file_capture_to_task_creates_task_and_marks_filed(client):
    """转任务：task 落库（标题取内容首行）、capture 同事务置 filed 并带回 ref。"""
    data = create_capture(client, content="买牛奶\n顺便买鸡蛋")
    cid = data["id"]

    resp = client.post(f"{CAPTURES}/{cid}/file-to-task", json={})
    assert resp.status_code == 200, resp.text[:300]
    payload = resp.json()["data"]
    task, capture = payload["task"], payload["capture"]
    assert task["title"] == "买牛奶", "标题缺省应取 content 首行"
    assert capture["status"] == "filed"
    assert capture["filed_as"] == "task"
    assert capture["filed_ref"] == str(task["id"]), "filed_ref 用服务端 task id（离线置灰，id 恒可用）"

    assert client.get(f"{TASKS}/{task['id']}").status_code == 200

    # 重复转出必须 409，而不是再建一个任务
    dup = client.post(f"{CAPTURES}/{cid}/file-to-task", json={})
    assert dup.status_code == 409, dup.text[:300]
    assert _err(dup) == "CAPTURE_ALREADY_FILED"


def test_file_capture_to_material_creates_note(client):
    data = create_capture(client, content="参考资料正文")
    cid = data["id"]

    resp = client.post(f"{CAPTURES}/{cid}/file-to-material", json={"title": "资料标题"})
    assert resp.status_code == 200, resp.text[:300]
    payload = resp.json()["data"]
    material, capture = payload["material"], payload["capture"]
    assert material["kind"] == "note"
    assert material["title"] == "资料标题"
    assert material["body"] == "参考资料正文"
    assert capture["filed_as"] == "material"
    assert capture["filed_ref"] == str(material["id"])


def test_capture_list_filters_pending(client):
    create_capture(client, content="待办的")
    other = create_capture(client, content="丢弃的")
    client.post(f"{CAPTURES}/{other['id']}/discard")

    listing = client.get(CAPTURES, params={"status": "pending"}).json()
    assert listing["meta"]["total"] == 1
    assert listing["data"][0]["content"] == "待办的"


# ── materials ───────────────────────────────────────────────────────────
def test_material_kind_immutable_and_required_fields(client):
    """D-22：换类型 = 新建 + 归档旧行；link/file 的必填项缺一即 400。"""
    link = client.post(MATERIALS, json={"kind": "link", "title": "缺链接"})
    assert link.status_code == 422
    assert _err(link) == "MATERIAL_URL_REQUIRED"

    file_row = client.post(MATERIALS, json={"kind": "file", "title": "缺文件引用"})
    assert file_row.status_code == 422
    assert _err(file_row) == "MATERIAL_FILE_REF_REQUIRED"

    ok = client.post(
        MATERIALS, json={"kind": "link", "title": "文档", "url": "https://example.com/doc"}
    )
    assert ok.status_code == 201, ok.text[:300]
    mid = ok.json()["data"]["id"]

    bad = client.patch(f"{MATERIALS}/{mid}", json={"kind": "note"})
    assert bad.status_code == 422, bad.text[:300]
    assert _err(bad) == "MATERIAL_KIND_IMMUTABLE"


def test_material_crud_and_status_flow(client):
    created = client.post(MATERIALS, json={"kind": "note", "title": "笔记", "body": "内容"})
    assert created.status_code == 201
    mid = created.json()["data"]["id"]
    assert created.json()["data"]["status"] == "inbox"

    active = client.patch(f"{MATERIALS}/{mid}", json={"status": "active"})
    assert active.status_code == 200
    assert active.json()["data"]["status"] == "active"

    listing = client.get(MATERIALS, params={"status": "active"}).json()
    assert listing["meta"]["total"] == 1

    assert client.delete(f"{MATERIALS}/{mid}").status_code == 200
    assert client.get(f"{MATERIALS}/{mid}").status_code == 404


# ── events ──────────────────────────────────────────────────────────────
def test_event_validation(client):
    missing = client.post(EVENTS, json={"title": "没时间"})
    assert missing.status_code == 422
    assert _err(missing) == "EVENT_START_REQUIRED"

    bad_range = client.post(
        EVENTS,
        json={
            "title": "时光倒流",
            "start_at": "2026-12-03T10:00:00",
            "end_at": "2026-12-03T09:00:00",
        },
    )
    assert bad_range.status_code == 422
    assert _err(bad_range) == "EVENT_TIME_RANGE_INVALID"


def test_event_cross_day_appears_in_both_days(client):
    """§三.3：`date` 是本地日历日；跨天事件在相邻两天都出现（半开区间）。"""
    created = client.post(
        EVENTS,
        json={
            "title": "跨天事件",
            # UTC naive：12-02T14:00Z = 本地 12-02 22:00；12-03T02:00Z = 本地 12-03 10:00
            "start_at": "2026-12-02T14:00:00",
            "end_at": "2026-12-03T02:00:00",
        },
    )
    assert created.status_code == 201, created.text[:300]
    eid = created.json()["data"]["id"]

    day2 = client.get(EVENTS, params={"date": "2026-12-02"}).json()
    day3 = client.get(EVENTS, params={"date": "2026-12-03"}).json()
    assert [e["id"] for e in day2["data"]] == [eid]
    assert [e["id"] for e in day3["data"]] == [eid]

    # 12-01 / 12-04 都不该出现（半开区间两端不留缝也不重叠）
    assert client.get(EVENTS, params={"date": "2026-12-01"}).json()["data"] == []
    assert client.get(EVENTS, params={"date": "2026-12-04"}).json()["data"] == []


def test_event_crud_roundtrip(client):
    created = client.post(
        EVENTS, json={"title": "站会", "start_at": "2026-12-03T01:00:00"}
    )
    assert created.status_code == 201
    ev = created.json()["data"]
    assert ev["start_at"].startswith("2026-12-03T01:00:00")

    patched = client.patch(f"{EVENTS}/{ev['id']}", json={"status": "done"})
    assert patched.status_code == 200
    assert patched.json()["data"]["status"] == "done"

    assert client.delete(f"{EVENTS}/{ev['id']}").status_code == 200
    assert client.get(f"{EVENTS}/{ev['id']}").status_code == 404


# ── 权限与幂等基础 ───────────────────────────────────────────────────────
def test_capture_scoped_read_missing_is_404(client):
    assert client.get(f"{CAPTURES}/999999").status_code == 404
    assert client.get(f"{MATERIALS}/999999").status_code == 404
    assert client.get(f"{EVENTS}/999999").status_code == 404


def test_capture_create_with_client_uuid_keeps_local_ref(client):
    """client_uuid 是离线回映射键：同 Idempotency-Key + client_uuid 重发不建第二行。"""
    local_ref = str(uuid.uuid4())
    body = {"content": "带本地引用的灵感", "client_uuid": local_ref}
    first = client.post(CAPTURES, json=body, headers={"Idempotency-Key": "rest-capture-idem-1"})
    assert first.status_code == 201, first.text[:300]

    again = client.post(CAPTURES, json=body, headers={"Idempotency-Key": "rest-capture-idem-1"})
    assert again.status_code == 201, again.text[:300]
    assert again.json()["data"]["id"] == first.json()["data"]["id"], (
        "幂等命中应回原实体 id，客户端才能回填"
    )
    listing = client.get(CAPTURES, params={"q": "带本地引用的灵感"}).json()
    assert listing["meta"]["total"] == 1, "同 client_uuid 的重复提交建出了两行"


def test_event_datetime_aware_is_normalized_to_utc(client):
    """aware 串按 ADR-011 归一成 naive UTC 存储（+08:00 的 10:00 = UTC 02:00）。"""
    resp = client.post(
        EVENTS,
        json={"title": "时区归一", "start_at": "2026-12-03T10:00:00+08:00"},
    )
    assert resp.status_code == 201, resp.text[:300]
    assert resp.json()["data"]["start_at"].startswith("2026-12-03T02:00:00")


# ── TD-36：资料标签并轨（关联表 + List[str]）───────────────────────────
def test_material_tags_roundtrip_cleanup_and_legacy_string(client):
    """tags 走关联表：trim/去空/去重保序/截断 40；legacy 逗号串兼容；[]=清空、缺省=不动。"""
    created = client.post(
        MATERIALS,
        json={
            "kind": "note",
            "title": "带标签资料",
            "tags": ["  alpha ", "beta", "alpha", "", "z" * 50],
        },
    )
    assert created.status_code == 201, created.text[:300]
    data = created.json()["data"]
    assert data["tags"] == ["alpha", "beta", "z" * 40], "清洗口径（trim/去重/截断 40）未生效"
    mid = data["id"]

    # PATCH 缺省字段 = 不动（与任务域同口径）
    kept = client.patch(f"{MATERIALS}/{mid}", json={"title": "只改标题"})
    assert kept.status_code == 200
    assert kept.json()["data"]["tags"] == ["alpha", "beta", "z" * 40]

    # 关键字命中标签：list_page 的 tags 条件走关联表 EXISTS，不是列 LIKE
    hit = client.get(MATERIALS, params={"keyword": "alpha"}).json()
    assert [m["id"] for m in hit["data"]] == [mid]

    # legacy 逗号串入参（老表单 / 升级前入队的离线 op）不 422
    legacy = client.post(MATERIALS, json={"kind": "note", "title": "老格式", "tags": " x , y "})
    assert legacy.status_code == 201, legacy.text[:300]
    assert legacy.json()["data"]["tags"] == ["x", "y"]

    # [] = 清空；上限 12
    cleared = client.patch(f"{MATERIALS}/{mid}", json={"tags": []})
    assert cleared.json()["data"]["tags"] == []
    capped = client.patch(f"{MATERIALS}/{mid}", json={"tags": [f"t{i}" for i in range(15)]})
    assert capped.json()["data"]["tags"] == [f"t{i}" for i in range(12)]