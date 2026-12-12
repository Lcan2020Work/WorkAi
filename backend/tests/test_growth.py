"""M3-A 生长域用例：复盘 / 知识库 / 经验素材 / 公开分享 / sync / 搜索。

锁的口径（docs/30-PRODUCT/知识库与度量.md）：
- private 复盘正文仅作者可读（M-06）：列表置空 + 单条 403 denied 审计；
- 月报惰性预生成（D-23）：唯一索引幂等，不依赖定时器；
- 每保存落一版 + 回滚 = 旧内容写回再落一版（§3.2）；
- 分享短链（§六）：publish → 匿名读 → view 同日去重 / download 每次计；
- kind 创建后不可改；status 单向 draft → final（D-27）；
- reviews / experience 进 sync（§八），documents 不进（D-24）；
- FTS5 覆盖 review / document / experience（§九）。
"""

import uuid
from datetime import date

from sqlalchemy import func, select

from app.db.engine import session_scope
from app.db.models import ChangeLog, DocumentStat, Review, User

REVIEWS = "/api/v1/reviews"
KB = "/api/v1/kb"
EXP = "/api/v1/experience"
PUB = "/api/v1/pub"
SEARCH = "/api/v1/search"
PUSH = "/api/v1/sync/push"


def ok(resp, codes=(200, 201)):
    assert resp.status_code in codes, f"{resp.status_code}: {resp.text[:300]}"
    return resp.json()["data"]


def err_code(resp) -> str:
    return (resp.json().get("error") or {}).get("code")


def review_payload(**over):
    payload = {
        "kind": "daily",
        "period_start": "2026-12-01",
        "period_end": "2026-12-01",
        "sections": {"one_line": "今天做完了"},
    }
    payload.update(over)
    return payload


# ── reviews（复盘）──────────────────────────────────────────────────────
def test_review_create_get_patch_flow(client):
    created = ok(client.post(REVIEWS, json=review_payload()))
    assert created["status"] == "draft" and created["source"] == "manual"
    rid = created["id"]

    got = ok(client.get(f"{REVIEWS}/{rid}"))
    assert got["sections"]["one_line"] == "今天做完了" and got["body_visible"] is True

    patched = ok(client.patch(f"{REVIEWS}/{rid}", json={"sections": {"improve": "更聚焦"}}))
    assert patched["version"] == created["version"] + 1
    assert patched["sections"] == {"improve": "更聚焦"}


def test_review_status_one_way_and_kind_immutable(client):
    rid = ok(client.post(REVIEWS, json=review_payload()))["id"]

    no_content = client.patch(f"{REVIEWS}/{rid}", json={"status": "final"})
    assert no_content.status_code == 422
    assert err_code(no_content) == "REVIEW_CONTENT_REQUIRED"

    final = ok(client.patch(f"{REVIEWS}/{rid}", json={"content": "成稿正文", "status": "final"}))
    assert final["status"] == "final"

    back = client.patch(f"{REVIEWS}/{rid}", json={"status": "draft"})
    assert back.status_code == 409, "D-27：定稿后不允许回退草稿"
    assert err_code(back) == "REVIEW_STATUS_REGRESSION"

    kind = client.patch(f"{REVIEWS}/{rid}", json={"kind": "weekly"})
    assert kind.status_code == 422 and err_code(kind) == "REVIEW_KIND_IMMUTABLE"


def test_review_period_validation(client):
    bad = client.post(
        REVIEWS, json={"kind": "daily", "period_start": "2026-12-05", "period_end": "2026-12-01"}
    )
    assert bad.status_code == 422 and err_code(bad) == "REVIEW_PERIOD_INVALID"

    unknown_key = client.post(REVIEWS, json=review_payload(sections={"nope": "x"}))
    assert unknown_key.status_code == 422 and err_code(unknown_key) == "REVIEW_SECTIONS_INVALID"


def test_review_generate_is_idempotent(client):
    first = ok(client.post(f"{REVIEWS}/generate", json={"kind": "daily", "period_start": "2026-12-02"}))
    again = ok(client.post(f"{REVIEWS}/generate", json={"kind": "daily", "period_start": "2026-12-02"}))
    assert first["id"] == again["id"], "同周期重复生成必须回原稿（幂等）"
    assert first["source"] == "manual"


def test_monthly_list_lazily_generates_draft(client):
    first = client.get(REVIEWS, params={"kind": "monthly"}).json()["data"]
    assert len(first) == 1
    assert first[0]["kind"] == "monthly"
    assert first[0]["source"] == "auto" and first[0]["status"] == "draft"

    second = client.get(REVIEWS, params={"kind": "monthly"}).json()["data"]
    assert len(second) == 1, "月报惰性预生成不幂等：每读一次多一篇"


def test_private_review_redacted_in_list_and_denied_on_detail(client):
    with session_scope() as session:
        other = User(username="reviewer-x", display_name="X", role="member")
        session.add(other)
        session.flush()
        row = Review(
            owner_id=other.id,
            kind="daily",
            period_start=date(2026, 11, 30),
            period_end=date(2026, 11, 30),
            sections={"one_line": "秘密"},
            content="秘密正文",
            visibility="private",
            status="draft",
            source="manual",
        )
        session.add(row)
        session.flush()
        rid = int(row.id)

    items = client.get(REVIEWS, params={"kind": "daily"}).json()["data"]
    mine = next(i for i in items if i["id"] == rid)
    assert mine["body_visible"] is False
    assert mine["sections"] is None and mine["content"] is None, "列表泄露了他人 private 正文"

    denied = client.get(f"{REVIEWS}/{rid}")
    assert denied.status_code == 403
    assert err_code(denied) == "ACL_DENIED"


def test_review_create_idempotent_by_idempotency_key(client):
    key = str(uuid.uuid4())
    payload = review_payload(
        kind="weekly", period_start="2026-12-01", period_end="2026-12-07", client_uuid=str(uuid.uuid4())
    )
    first = ok(client.post(REVIEWS, json=payload, headers={"Idempotency-Key": key}))
    again = ok(client.post(REVIEWS, json=payload, headers={"Idempotency-Key": key}))
    assert first["id"] == again["id"]


# ── documents（知识库）──────────────────────────────────────────────────
def test_document_versions_and_rollback(client):
    doc = ok(client.post(KB, json={"title": "部署手册", "body": "v1 内容"}))
    did = doc["id"]

    versions = client.get(f"{KB}/{did}/versions").json()["data"]
    assert [v["version_no"] for v in versions] == [1], "首版必须落 v1"

    ok(client.patch(f"{KB}/{did}", json={"body": "v2 内容"}))
    versions = client.get(f"{KB}/{did}/versions").json()["data"]
    assert len(versions) == 2, "每次保存必须落一版"

    rolled = ok(client.post(f"{KB}/{did}/rollback", json={"version_no": 1}))
    assert rolled["body"] == "v1 内容"
    versions = client.get(f"{KB}/{did}/versions").json()["data"]
    assert len(versions) == 3, "回滚 = 旧内容写回再落一版（历史不可变）"


def test_document_stale_base_version_conflict(client):
    doc = ok(client.post(KB, json={"title": "文档冲突"}))
    ok(client.patch(f"{KB}/{doc['id']}", json={"body": "先改一版"}))

    stale = client.patch(f"{KB}/{doc['id']}", json={"body": "旧端改写", "base_version": 1})
    assert stale.status_code == 409
    assert err_code(stale) == "DOCUMENT_VERSION_CONFLICT"


def test_document_publish_public_read_dedup_and_download(client):
    doc = ok(client.post(KB, json={"title": "公开文档", "body": "公开正文"}))
    did = doc["id"]
    pub = ok(client.post(f"{KB}/{did}/publish"))
    token = pub["share_token"]
    assert pub["status"] == "published" and token

    body = client.get(f"{PUB}/{token}").json()
    assert body["title"] == "公开文档" and body["body"] == "公开正文"
    assert body["author"] == "local"

    # 同 IP + 同文档 + 同日 → view 只计一次
    assert client.get(f"{PUB}/{token}").status_code == 200
    with session_scope() as session:
        views = session.execute(
            select(func.count()).select_from(DocumentStat).where(DocumentStat.kind == "view")
        ).scalar()
    assert views == 1, "view 未按「IP+文档+日」去重"

    dl = client.get(f"{PUB}/{token}/download")
    assert dl.status_code == 200
    assert "attachment" in dl.headers.get("content-disposition", "")
    with session_scope() as session:
        downloads = session.execute(
            select(func.count()).select_from(DocumentStat).where(DocumentStat.kind == "download")
        ).scalar()
    assert downloads == 1

    ok(client.post(f"{KB}/{did}/unpublish"))
    assert client.get(f"{PUB}/{token}").status_code == 404, "撤销后短链必须立即失效"


def test_public_unknown_token_404(client):
    resp = client.get(f"{PUB}/nope-not-a-token")
    assert resp.status_code == 404
    assert err_code(resp) == "DOCUMENT_SHARE_NOT_FOUND"


def test_document_tree_and_parent_cycle_guard(client):
    root = ok(client.post(KB, json={"title": "根分类"}))
    child = ok(client.post(KB, json={"title": "子文档", "parent_id": root["id"]}))

    tree = client.get(f"{KB}/tree").json()["data"]
    assert {n["id"] for n in tree} >= {root["id"], child["id"]}

    cycle = client.patch(f"{KB}/{root['id']}", json={"parent_id": child["id"]})
    assert cycle.status_code == 422 and err_code(cycle) == "DOCUMENT_PARENT_CYCLE"

    self_cycle = client.patch(f"{KB}/{root['id']}", json={"parent_id": root["id"]})
    assert self_cycle.status_code == 422 and err_code(self_cycle) == "DOCUMENT_PARENT_CYCLE"


def test_document_patch_cannot_flip_status(client):
    """PATCH 白名单不含 status/share_token：发布/撤销只走领域端点（防半状态）。"""
    doc = ok(client.post(KB, json={"title": "草稿文档"}))
    resp = client.patch(f"{KB}/{doc['id']}", json={"status": "published"})
    assert resp.status_code == 200  # pydantic 忽略未声明字段，等价空 patch
    assert client.get(f"{KB}/{doc['id']}").json()["data"]["status"] == "draft"


# ── experience（经验素材）──────────────────────────────────────────────
def test_experience_crud_and_guards(client):
    created = ok(
        client.post(
            EXP, json={"kind": "pitfall", "title": "踩坑记录", "body": "别这么干", "tags": "a,b"}
        )
    )
    assert created["status"] == "active"

    listed = client.get(EXP, params={"q": "踩坑"}).json()["data"]
    assert [i["id"] for i in listed] == [created["id"]]

    arch = ok(client.patch(f"{EXP}/{created['id']}", json={"status": "archived"}))
    assert arch["status"] == "archived"

    kind = client.patch(f"{EXP}/{created['id']}", json={"kind": "trick"})
    assert kind.status_code == 422 and err_code(kind) == "EXPERIENCE_KIND_IMMUTABLE"

    empty = client.post(EXP, json={"kind": "trick", "title": "  "})
    assert empty.status_code == 422 and err_code(empty) == "EXPERIENCE_TITLE_REQUIRED"

    assert client.get(f"{EXP}/{created['id']}").status_code == 200


# ── sync / search（§八 / §九）──────────────────────────────────────────
def test_sync_push_review_and_experience_with_replay(client):
    ops = [
        {
            "client_op_id": str(uuid.uuid4()),
            "entity": "review",
            "op": "create",
            "payload": {"kind": "daily", "period_start": "2026-12-03", "period_end": "2026-12-03"},
        },
        {
            "client_op_id": str(uuid.uuid4()),
            "entity": "experience",
            "op": "create",
            "payload": {"kind": "trick", "title": "同步素材"},
        },
    ]
    first = client.post(PUSH, json={"ops": ops, "device_id": "pytest"}).json()["data"]
    assert (first["applied"], first["failures"]) == (2, 0)

    replay = client.post(PUSH, json={"ops": ops, "device_id": "pytest"}).json()["data"]
    assert (replay["applied"], replay["duplicates"]) == (0, 2)

    with session_scope() as session:
        entities = {r[0] for r in session.execute(select(ChangeLog.entity_type).distinct()).fetchall()}
    assert {"review", "experience"} <= entities, "review/experience 未进变更流"


def test_documents_not_synced(client):
    """D-24：documents 在线写，不进 sync——push 必须显式失败而不是假装收下。"""
    op = {
        "client_op_id": str(uuid.uuid4()),
        "entity": "document",
        "op": "create",
        "payload": {"title": "x"},
    }
    result = client.post(PUSH, json={"ops": [op], "device_id": "pytest"}).json()["data"]
    assert result["failures"] == 1
    assert result["results"][0]["error"]["code"] == "SYNC_ENTITY_UNSUPPORTED"


def test_search_indexes_three_growth_entities(client):
    ok(client.post(KB, json={"title": "检索靶标文档", "body": "量子咖啡"}))
    ok(client.post(EXP, json={"kind": "case", "title": "检索靶标素材", "body": "量子咖啡"}))
    ok(client.post(REVIEWS, json=review_payload(content="量子咖啡复盘")))

    groups = client.get(SEARCH, params={"q": "量子咖啡"}).json()["data"]["groups"]
    assert groups["document"]["total"] >= 1
    assert groups["experience"]["total"] >= 1
    assert groups["review"]["total"] >= 1


# ── TD-36：文档 / 经验的标签并轨 ────────────────────────────────────────
def test_document_and_experience_tags_roundtrip(client):
    doc = ok(client.post(KB, json={"title": "标签文档", "tags": [" 甲 ", "乙", "甲"]}))
    assert doc["tags"] == ["甲", "乙"], "文档标签未清洗（trim/去重保序）"

    replaced = ok(client.patch(f"{KB}/{doc['id']}", json={"tags": "丙, 丁"}))
    assert replaced["tags"] == ["丙", "丁"], "legacy 逗号串 patch 未拆解"

    kept = ok(client.patch(f"{KB}/{doc['id']}", json={"body": "只改正文"}))
    assert kept["tags"] == ["丙", "丁"], "缺省 tags 被误清空"

    cleared = ok(client.patch(f"{KB}/{doc['id']}", json={"tags": []}))
    assert cleared["tags"] == []

    exp = ok(client.post(EXP, json={"kind": "trick", "title": "标签经验", "tags": ["x", "x", "y"]}))
    assert exp["tags"] == ["x", "y"]
    listed = client.get(EXP, params={"q": "x"}).json()["data"]
    assert [i["id"] for i in listed] == [exp["id"]], "经验列表关键字没命中标签（EXISTS 口径）"