"""M3-F 运营度量用例：评分卡 / 权重配置 / 个人计数卡。

锁的口径（docs/30-PRODUCT/知识库与度量.md §七 / §3.6 / D-26）：
- 分项归一化分数与公式一致（40/30/20/10，total = Σ分×权重/100）；
- 权重快照落库（weights 留痕），改权重后重算 total 随之变化；
- `ranking.enabled=false` → 接口只回开关，不计算、不落快照；
- 个人计数卡 = 终身 view/download/share 汇总 + Top 内容（按 view 降序）。
"""

from sqlalchemy import func, select

from app.core import clock
from app.db.engine import session_scope
from app.db.models import DocumentStat, RankingSnapshot

RANKING = "/api/v1/ranking"
SETTINGS = "/api/v1/settings/ranking"
KB = "/api/v1/kb"


def ok(resp, codes=(200, 201)):
    assert resp.status_code in codes, f"{resp.status_code}: {resp.text[:300]}"
    return resp.json()["data"]


def err_code(resp) -> str:
    return (resp.json().get("error") or {}).get("code")


def _seed_activity(client) -> dict:
    """造一份可手算的当周活动：1 定稿复盘 + 1 文档 + 1 资料 + 1 素材 + 事件。"""
    today = clock.local_today().isoformat()
    review = ok(
        client.post(
            "/api/v1/reviews",
            json={
                "kind": "daily",
                "period_start": today,
                "period_end": today,
                "sections": {"one_line": "完成"},
            },
        )
    )
    ok(
        client.patch(
            f"/api/v1/reviews/{review['id']}",
            json={"content": "当周成稿", "status": "final"},
        )
    )
    doc = ok(client.post(KB, json={"title": "度量文档", "body": "正文"}))
    ok(client.post("/api/v1/materials", json={"kind": "note", "title": "资料一", "body": "笔记"}))
    ok(client.post("/api/v1/experience", json={"kind": "trick", "title": "技巧一"}))

    # view×1 / download×1 / share×1（直接落事件，公开面去重已由 M3-A 用例锁定）
    with session_scope() as session:
        for kind in ("view", "download", "share"):
            session.add(
                DocumentStat(document_id=doc["id"], owner_id=doc["owner_id"], kind=kind)
            )
    return {"doc": doc, "review": review}


def test_ranking_scores_weights_and_snapshot(client):
    _seed_activity(client)

    data = ok(client.get(RANKING, params={"period": "week"}))
    assert data["enabled"] is True
    assert data["weights"] == {"output": 40, "views": 30, "share": 20, "deposit": 10}
    # output = finals×20 + done×2 + docs×5 = 20 + 0 + 5；views = 5；share = (1+1)×20；deposit = 2×10
    assert data["scores"] == {"output": 25.0, "views": 5.0, "share": 40.0, "deposit": 20.0}
    assert data["total"] == 21.5
    assert data["facts"]["finals"] == 1 and data["facts"]["docs"] == 1

    with session_scope() as session:
        row = session.execute(select(RankingSnapshot)).scalars().one()
        assert row.weights == data["weights"], "快照必须留权重痕迹（D-26）"
        assert row.scores == data["scores"] and row.total == data["total"]


def test_ranking_recompute_idempotent_single_row(client):
    ok(client.get(RANKING, params={"period": "week"}))
    ok(client.get(RANKING, params={"period": "week"}))
    ok(client.post(f"{RANKING}/recompute", params={"period": "week"}))
    with session_scope() as session:
        count = session.execute(select(func.count()).select_from(RankingSnapshot)).scalar()
    assert count == 1, "同周期重算必须幂等 upsert，不叠行"


def test_ranking_weights_update_changes_total(client):
    _seed_activity(client)
    base = ok(client.get(RANKING, params={"period": "week"}))

    patched = ok(
        client.put(SETTINGS, json={"weights": {"output": 100, "views": 0, "share": 0, "deposit": 0}})
    )
    assert patched["weights"]["output"] == 100

    only_output = ok(client.get(RANKING, params={"period": "week"}))
    assert only_output["total"] == base["scores"]["output"], "权重 100/0/0/0 时 total 必须等于 output 分"

    bad_sum = client.put(SETTINGS, json={"weights": {"output": 50, "views": 50, "share": 50, "deposit": 0}})
    assert bad_sum.status_code == 422 and err_code(bad_sum) == "RANKING_WEIGHTS_SUM"


def test_ranking_disabled_returns_flag_without_snapshot(client):
    ok(client.put(SETTINGS, json={"enabled": False}))
    data = ok(client.get(RANKING, params={"period": "week"}))
    assert data["enabled"] is False and data["scores"] == {}
    with session_scope() as session:
        count = session.execute(select(func.count()).select_from(RankingSnapshot)).scalar()
    assert count == 0, "关闭后不得计算/落快照（§七）"

    ok(client.put(SETTINGS, json={"enabled": True}))
    reopened = ok(client.get(RANKING, params={"period": "week"}))
    assert reopened["enabled"] is True


def test_kb_stats_summary_counts_and_top(client):
    first = ok(client.post(KB, json={"title": "第一篇", "body": "a"}))
    second = ok(client.post(KB, json={"title": "第二篇", "body": "b"}))
    owner = first["owner_id"]
    with session_scope() as session:
        for _ in range(3):
            session.add(DocumentStat(document_id=first["id"], owner_id=owner, kind="view"))
        for _ in range(2):
            session.add(DocumentStat(document_id=second["id"], owner_id=owner, kind="view"))
        session.add(DocumentStat(document_id=second["id"], owner_id=owner, kind="download"))

    data = ok(client.get(f"{KB}/stats/summary"))
    assert data["views"] == 5 and data["downloads"] == 1 and data["shares"] == 0
    assert [row["id"] for row in data["top"]] == [first["id"], second["id"]], "Top 必须按 view 降序"
    assert data["top"][1]["downloads"] == 1