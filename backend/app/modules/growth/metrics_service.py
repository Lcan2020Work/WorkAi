"""运营度量服务（M3-F，知识库与度量 §三.3 / §3.5 / §3.6 / §七）。

口径（与 §七 公示一致，逐项可复算）：

- `output`  = min(100, finals×20 + done×2 + docs×5)
              finals = 本周期定稿复盘；done = 本周期完成任务数（M3 无独立 outcomes 表，
              「完成成果」以任务完成事实计）；docs = 本周期新建知识库文档
- `views`   = min(100, view×5)              document_stats 的 view（同 IP 同日去重后）
- `share`   = min(100, (share+download)×20)
- `deposit` = min(100, (materials + experience 新增)×10)
- `total`   = Σ(分项分 × 权重 / 100)，快照存 weights 留痕（D-26）

两个刻意的设计：
1. **快照是派生数据**：ranking_snapshot 不进 change_log / sync，可随时重算（TD-40）；
2. **GET 即惰性重算**：读本周期就刷新本周期快照（幂等 upsert）；历史周期不自动
   刷新，只有 `POST /ranking/recompute` 显式兜底。
"""

from datetime import date
from typing import Any, Optional

from app.core import clock
from app.core.errors import ValidationError
from app.db.models.setting import get_setting, put_setting
from app.db.uow import UnitOfWork

RANKING_ENABLED_KEY = "ranking.enabled"
RANKING_WEIGHTS_KEY = "ranking.weights"

DEFAULT_WEIGHTS = {"output": 40, "views": 30, "share": 20, "deposit": 10}
WEIGHT_KEYS = tuple(DEFAULT_WEIGHTS)

# 对外档位 → 复盘周期档位（rank 侧 week/month，period_of 只认 weekly/monthly）
PERIOD_KIND = {"week": "weekly", "month": "monthly"}


def normalize_weights(raw: Any) -> dict:
    """把任意存量值收敛成合法权重：未知键丢弃、缺省回默认、截断 0-100 整数。"""
    if not isinstance(raw, dict):
        return dict(DEFAULT_WEIGHTS)
    out = {}
    for key in WEIGHT_KEYS:
        value = raw.get(key, DEFAULT_WEIGHTS[key])
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = DEFAULT_WEIGHTS[key]
        out[key] = max(0, min(100, number))
    return out


def get_settings() -> dict:
    """读排名配置（缺省 enabled=true、权重 40/30/20/10，§3.6）。"""
    enabled = get_setting(RANKING_ENABLED_KEY, True)
    weights = normalize_weights(get_setting(RANKING_WEIGHTS_KEY, DEFAULT_WEIGHTS))
    return {"enabled": bool(enabled), "weights": weights, "defaults": dict(DEFAULT_WEIGHTS)}


def update_settings(
    weights: Optional[dict] = None, enabled: Optional[bool] = None
) -> dict:
    """写排名配置（需 `settings:*`）：权重必须四项齐全且合计 100。"""
    if weights is not None:
        normalized = normalize_weights(weights)
        if set(weights.keys()) - set(WEIGHT_KEYS):
            raise ValidationError(
                "权重键只能是 output/views/share/deposit", code="RANKING_WEIGHTS_INVALID"
            )
        if sum(normalized.values()) != 100:
            raise ValidationError(
                "四项权重合计必须为 100", code="RANKING_WEIGHTS_SUM"
            )
        put_setting(RANKING_WEIGHTS_KEY, normalized)
    if enabled is not None:
        put_setting(RANKING_ENABLED_KEY, bool(enabled))
    return get_settings()


# ── 评分计算 ──────────────────────────────────────────────────────────
def _compute_scores(
    uow: UnitOfWork, owner_id: Optional[int], start: date, end: date
) -> tuple:
    """按 §七 口径算四项 0-100 归一化分 + 原始事实（facts 供评分卡展开说明）。"""
    range_start, _ = clock.day_bounds_utc(start)
    _, range_end = clock.day_bounds_utc(end)
    scope = [owner_id] if owner_id is not None else None

    finals = uow.reviews.count_final_between(owner_id, start, end)
    done, _ = uow.tasks.done_between(owner_id, range_start, range_end, limit=1)
    docs = uow.documents.count_created_between(scope, range_start, range_end)
    stats = uow.documents.kind_counts_between(scope, range_start, range_end)
    materials = uow.materials.count_between(scope, range_start, range_end)
    experiences = uow.experience.count_between(scope, range_start, range_end)

    views = int(stats.get("view", 0))
    shares = int(stats.get("share", 0))
    downloads = int(stats.get("download", 0))
    deposit = materials + experiences

    scores = {
        "output": float(min(100, finals * 20 + done * 2 + docs * 5)),
        "views": float(min(100, views * 5)),
        "share": float(min(100, (shares + downloads) * 20)),
        "deposit": float(min(100, deposit * 10)),
    }
    facts = {
        "finals": finals,
        "done": int(done or 0),
        "docs": docs,
        "views": views,
        "downloads": downloads,
        "shares": shares,
        "materials": materials,
        "experiences": experiences,
    }
    return scores, facts


def get_ranking(
    uow: UnitOfWork, owner_id: Optional[int], period: str, *, anchor: Optional[date] = None
) -> dict:
    """惰性重算当周期并 upsert 快照；`enabled=false` 时不做计算（§七）。"""
    if period not in PERIOD_KIND:
        raise ValidationError(f"非法排名档位：{period}", code="RANKING_PERIOD_INVALID")
    settings = get_settings()
    if not settings["enabled"]:
        return {
            "enabled": False,
            "period": period,
            "scores": {},
            "weights": settings["weights"],
            "total": 0.0,
            "facts": {},
            "computed_at": None,
        }

    # 局部导入：service 与本服务同域，顶层导入无环风险但保持域内依赖轻量
    from app.modules.growth.service import period_of

    start, end = period_of(PERIOD_KIND[period], anchor or clock.local_today())
    scores, facts = _compute_scores(uow, owner_id, start, end)
    weights = settings["weights"]
    total = round(sum(scores[key] * weights[key] / 100.0 for key in WEIGHT_KEYS), 1)
    row = uow.ranking.upsert(owner_id, period, start, end, scores, weights, total)
    return {
        "enabled": True,
        "period": period,
        "period_start": start,
        "period_end": end,
        "scores": scores,
        "weights": weights,
        "total": total,
        "facts": facts,
        "computed_at": row.computed_at,
    }


def content_stats(uow: UnitOfWork, owner_id: Optional[int]) -> dict:
    """个人计数卡（终身口径）：我的阅览 / 下载 / 分享 + Top 内容。"""
    totals = uow.documents.counts_by_kind([owner_id] if owner_id is not None else None)
    top = uow.documents.top_documents([owner_id] if owner_id is not None else None, limit=5)
    return {
        "views": int(totals.get("view", 0)),
        "downloads": int(totals.get("download", 0)),
        "shares": int(totals.get("share", 0)),
        "top": top,
    }