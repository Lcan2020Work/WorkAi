"""提醒中心（M2-D，TD-07/TD-32）：规则引擎 notify 落库 + 已读流转。

TD-07 修的是「notify 动作空转」：命中规则后 notifications 表必须有行，
提醒中心才能读得到；TD-32 把触发源从 legacy `/logs` 换到 `/tasks`。
"""

TASKS = "/api/v1/tasks"
RULES = "/api/v1/workflow/rules"
NOTIFIES = "/api/v1/notifications"


def _make_notify_rule(client, value="提醒锚点"):
    resp = client.post(
        RULES,
        json={
            "name": "冒烟提醒规则",
            "trigger": "task_created",
            "conditions": {},
            "actions": [{"kind": "notify", "value": value}],
        },
    )
    assert resp.status_code == 201, resp.text[:300]
    return resp.json()["id"]


def test_notify_action_writes_notification_and_read_flow(client):
    rule_id = _make_notify_rule(client)
    created = client.post(TASKS, json={"title": "触发提醒的任务"})
    assert created.status_code == 201, created.text[:300]

    listing = client.get(NOTIFIES, params={"limit": 5})
    assert listing.status_code == 200, listing.text[:300]
    data = listing.json()["data"]
    assert data["unread"] >= 1
    hit = next(item for item in data["items"] if item["source_id"] == str(rule_id))
    assert hit["source_type"] == "workflow"
    assert "提醒锚点" in hit["title"]
    assert "触发提醒的任务" in hit["body"]

    # 单条已读：unread 递减、read_at 落时间
    marked = client.post(f"{NOTIFIES}/{hit['id']}/read")
    assert marked.status_code == 200, marked.text[:300]
    assert marked.json()["data"]["read_at"]

    # 全部已读：未读数清零
    all_read = client.post(f"{NOTIFIES}/read-all")
    assert all_read.status_code == 200
    after = client.get(NOTIFIES, params={"unread_only": True}).json()["data"]
    assert after["unread"] == 0
    assert after["items"] == []

    # 未知 id → 404 NOTIFICATION_NOT_FOUND
    missing = client.post(f"{NOTIFIES}/999999/read")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOTIFICATION_NOT_FOUND"


def test_notify_without_value_uses_task_title(client):
    _make_notify_rule(client, value="")
    client.post(TASKS, json={"title": "无值提醒任务"})

    data = client.get(NOTIFIES, params={"limit": 10}).json()["data"]
    assert any("无值提醒任务" in item["title"] for item in data["items"])