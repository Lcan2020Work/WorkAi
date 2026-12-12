"""TD-32：`/logs` 写路由退役守卫（D5：只留 GET）。

旧四表（log_entries/subtasks/templates/workflow_rules/workflow_events）不再有
HTTP 写入口——任何绕过 `/tasks` 的旧写路径都必须在路由层被挡住（405/404），
而不是静默写进冻结的 legacy 表。只读 GET 保留给历史数据回看。
"""

LOGS = "/api/v1/logs"


def test_logs_write_routes_are_retired(client):
    # POST /logs：路径还在（GET 挂着），方法已下线 → 405
    assert client.post(LOGS, json={"title": "x"}).status_code == 405
    # 其余旧写路径的路由整条移除 → 404
    assert client.patch(f"{LOGS}/1", json={"type": "done"}).status_code == 404
    assert client.delete(f"{LOGS}/1").status_code == 404
    assert client.post(f"{LOGS}/1/timer/start").status_code == 404
    assert client.post(f"{LOGS}/1/timer/stop").status_code == 404
    assert client.post(f"{LOGS}/1/focus", params={"minutes": 10}).status_code == 404
    assert client.post(f"{LOGS}/1/subtasks", json={"title": "x"}).status_code == 404
    assert client.patch(f"{LOGS}/subtasks/1", json={"done": True}).status_code == 404


def test_logs_read_still_available(client):
    resp = client.get(LOGS, params={"limit": 5})
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


def test_legacy_tables_have_no_http_write_entry(client):
    """反证：旧写路由删干净后，连 422 参数校验都不该出现（路径根本没注册）。"""
    for resp in (
        client.post(LOGS, json={}),
        client.patch(f"{LOGS}/1", json={}),
        client.delete(f"{LOGS}/1"),
    ):
        assert resp.status_code != 422, "旧写路由仍注册了请求模型（422 说明路径还挂在 OpenAPI 上）"