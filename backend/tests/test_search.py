"""全局搜索（M2-D）：FTS5 写入钩子 + /search 检索 + reindex 兜底。

锁定最容易回归的三件事：
  - CJK 子词命中：unicode61 不切汉字，靠写入侧逐字空格化 + 查询侧短语匹配；
  - 钩子与实体生命周期同步：改标题旧词失效、删除后不留幽灵结果；
  - reindex 兜底：绕过服务层的写入（legacy 双写桥）能被全量重建收敛。
"""

TASKS = "/api/v1/tasks"
CAPTURES = "/api/v1/captures"
MATERIALS = "/api/v1/materials"
SEARCH = "/api/v1/search"


def _search(client, q, types=None):
    params = {"q": q}
    if types:
        params["types"] = types
    resp = client.get(SEARCH, params=params)
    assert resp.status_code == 200, resp.text[:300]
    return resp.json()["data"]


def _total(client, q, entity, types=None):
    return _search(client, q, types)["groups"][entity]["total"]


def test_search_requires_query(client):
    """空白 / 全符号 → 422 SEARCH_QUERY_REQUIRED（不静默回全量）。"""
    resp = client.get(SEARCH, params={"q": "   "})
    assert resp.status_code == 422, resp.text[:300]
    assert resp.json()["error"]["code"] == "SEARCH_QUERY_REQUIRED"


def test_create_hooks_index_and_cjk_substring_matches(client):
    client.post(TASKS, json={"title": "完成检索锚点任务", "priority": "important"})
    client.post(CAPTURES, json={"content": "检索锚点灵感正文"})
    client.post(MATERIALS, json={"kind": "note", "title": "检索锚点资料"})

    data = _search(client, "检索")
    assert data["groups"]["task"]["total"] >= 1
    assert data["groups"]["capture"]["total"] >= 1
    assert data["groups"]["material"]["total"] >= 1
    titles = [item["title"] for item in data["groups"]["task"]["items"]]
    assert any("检索锚点任务" in title for title in titles)

    # CJK 子词（连续字串内部命中）：「锚点」不是「检索锚点」的独立词
    assert _total(client, "锚点", "task") >= 1


def test_types_filter_returns_only_wanted_groups(client):
    client.post(TASKS, json={"title": "过滤锚点任务", "priority": "important"})
    data = _search(client, "锚点", types="capture")
    assert set(data["groups"]) == {"capture"}


def test_special_characters_are_literal_not_syntax(client):
    """FTS5 语法字符按字面量处理：`*` / 引号 / OR 不得让接口 500。"""
    client.post(TASKS, json={"title": "A*B 引号\"锚点\"", "priority": "important"})
    for q in ("A*B", '引号"锚点', "OR", "A AND B"):
        resp = client.get(SEARCH, params={"q": q})
        assert resp.status_code == 200, f"q={q!r} → {resp.text[:300]}"


def test_update_and_delete_hooks_keep_index_in_sync(client):
    created = client.post(TASKS, json={"title": "旧词甲", "priority": "important"}).json()["data"]
    task_id = created["id"]
    assert _total(client, "旧词甲", "task") == 1

    client.patch(f"{TASKS}/{task_id}", json={"title": "新词乙"})
    assert _total(client, "旧词甲", "task") == 0
    assert _total(client, "新词乙", "task") == 1

    client.delete(f"{TASKS}/{task_id}")
    assert _total(client, "新词乙", "task") == 0


def test_reindex_repairs_writes_that_bypass_service_layer(client):
    """模拟 legacy 双写桥：直接写库 → 索引缺席 → reindex 后可用；重复调用幂等。"""
    from app.db.engine import new_session
    from app.db.models import Task

    session = new_session()
    try:
        session.add(Task(title="桥接漂移丙", status="todo", priority="important"))
        session.commit()
    finally:
        session.close()

    assert _total(client, "桥接漂移丙", "task") == 0

    first = client.post(f"{SEARCH}/reindex")
    assert first.status_code == 200, first.text[:300]
    counts = first.json()["data"]["counts"]
    assert counts["task"] >= 1

    assert _total(client, "桥接漂移丙", "task") == 1

    # 幂等：重建两次结果一致（先清空后重灌，不重复累计）
    second = client.post(f"{SEARCH}/reindex")
    assert second.status_code == 200
    assert second.json()["data"]["counts"] == counts
    assert _total(client, "桥接漂移丙", "task") == 1


def test_tags_are_indexed_for_material_and_experience(client):
    """TD-36：tags 并入 FTS 正文（与 body 同口径），只有标签也能被全局搜索命中。"""
    mid = client.post(
        MATERIALS, json={"kind": "note", "title": "无正文资料", "tags": ["稀有词甲"]}
    ).json()["data"]["id"]
    exp = client.post(
        "/api/v1/experience",
        json={"kind": "trick", "title": "无正文经验", "tags": ["稀有词乙"]},
    ).json()["data"]["id"]

    data = _search(client, "稀有词甲", types="material")
    assert [i["id"] for i in data["groups"]["material"]["items"]] == [mid]

    data = _search(client, "稀有词乙", types="experience")
    assert [i["id"] for i in data["groups"]["experience"]["items"]] == [exp]