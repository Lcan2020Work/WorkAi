"""TD-20：`.env.example` 与 `Settings` 必须同集合（配置项单源对账）。

为什么做成 pytest 而不是又一个 `scripts/` 脚本：这条检查不需要数据库、不需要起服务，
放测试里天然被 `quality_gate.py` 默认跑到，也少一个「没人记得跑」的入口。

两个方向都要断言，缺一不可：
- Settings 有、模板没有 → 新人照模板配不出真实行为（TD-20 的原始症状）。
- 模板有、Settings 没有 → 填了也不生效。`Settings` 是 `extra="ignore"`，多余键被**静默吞掉**，
  比缺项更阴：用户以为自己在配置，其实在写注释。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import BACKEND_ROOT, Settings

TEMPLATE = BACKEND_ROOT / ".env.example"
# M5-A：生产部署环境模板（仓库根）——键集合必须是 Settings 字段 ∪ compose 专属变量
PROD_TEMPLATE = BACKEND_ROOT.parent / ".env.prod.example"
# 仅被 compose.prod.yml 消费、不传进后端的变量（镜像 tag 与宿主回环端口）
COMPOSE_ONLY_KEYS = {"WORKAI_VERSION", "WORKAI_HOST_PORT"}
# PROD.md §5.1 生产清单的必含项：少一项线上就配不出安全基线
PROD_REQUIRED_KEYS = {
    "AUTH_ENABLED",
    "JWT_SECRET",
    "LOCAL_TIMEZONE",
    "DATABASE_URL",
    "BACKUP_DIR",
    "BACKUP_KEEP_DAILY",
    "CORS_ORIGINS",
    "CORS_ORIGIN_REGEX",
    "TRUSTED_PROXY_IPS",
}

# 刻意不进模板的键，必须在这里写清理由——否则「为什么少了两个」会变成新的口口相传。
# app_name / app_version 不是给用户调的运行开关：版本号由 backend/app/core/config.py 单源
# 管理，按 docs/RELEASE.md 步骤 3 的落点清单同步；若允许 .env 覆盖，等于凭空多出一个
# 隐形落点，让「版本漂移」这类问题重新出现（TD-10 就是这么来的）。
NOT_ENV_KNOBS = {"APP_NAME", "APP_VERSION"}


def _parse_template(path: Path = TEMPLATE) -> dict[str, str]:
    """按 python-dotenv 的口径取键值（模板里值允许用单引号包裹以保住正则/JSON 的反斜杠）。"""
    pairs: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        pairs[key.strip().upper()] = value
    return pairs


def _expected(field) -> tuple[bool, object]:
    """把 Settings 字段的默认值转成「模板里该写成的样子」。返回 (是否可比, 期望值)。

    不可比的情况（无默认值、未知类型）直接跳过，不让对账退化成噪音制造机。
    """
    default = field.default
    if default is None or default is Ellipsis or callable(default):
        return False, None
    if isinstance(default, bool):
        return True, str(default).lower()
    if isinstance(default, (int, float)):
        return True, repr(default)
    if isinstance(default, str):
        return True, default
    if isinstance(default, list):
        return True, json.dumps(default, separators=(",", ":"), ensure_ascii=False)
    return False, None


def test_env_example_exists():
    assert TEMPLATE.is_file(), f"缺配置模板：{TEMPLATE}"


def test_template_covers_all_settings_fields():
    declared = {name.upper() for name in Settings.model_fields}
    listed = set(_parse_template())
    missing = sorted(declared - listed - NOT_ENV_KNOBS)
    assert not missing, (
        f".env.example 缺 {len(missing)} 个设置项，照模板配不出真实行为：{missing}。"
        "新增 Settings 字段必须同批补进模板（TD-20）；确属非用户开关的，写进 NOT_ENV_KNOBS 并说明理由。"
    )


def test_template_has_no_phantom_keys():
    declared = {name.upper() for name in Settings.model_fields}
    extra = sorted(set(_parse_template()) - declared)
    assert not extra, (
        f".env.example 有 {len(extra)} 个 Settings 里不存在的键：{extra}。"
        'Settings 用 extra="ignore"，这些键填了也不会生效，属于幻影配置，必须删除。'
    )


def test_not_env_knobs_stays_honest():
    """豁免名单本身要防漂移：写一个不存在的键进来，就是在给未来的漏配开后门。"""
    declared = {name.upper() for name in Settings.model_fields}
    stale = sorted(NOT_ENV_KNOBS - declared)
    assert not stale, f"NOT_ENV_KNOBS 里的 {stale} 已不是 Settings 字段，应从豁免名单移除"


@pytest.mark.parametrize("key,value", sorted(_parse_template().items()))
def test_template_value_equals_code_default(key, value):
    """模板里的值就该是代码默认值，否则文档与行为从第一次复制 .env 起就不一致。"""
    field = Settings.model_fields.get(key.lower())
    assert field is not None, f"{key} 不在 Settings 里（见幻影键用例）"
    comparable, expected = _expected(field)
    if not comparable:
        pytest.skip(f"{key} 的默认值形态不参与对账")
    if expected == "":  # 空串默认值（密钥类）在模板里留空即可，不参与字符串比对
        assert value == "", f"{key} 代码默认是空串，模板应留空而不是写 {value!r}"
        return
    normalized = (
        value.strip().lower() if isinstance(expected, str) and expected in ("true", "false") else value
    )
    assert normalized == expected, (
        f"{key}：模板写 {value!r}，代码默认 {expected!r}。要么改模板，要么改默认值，别留两套。"
    )


# ---------- M5-A：生产环境模板（.env.prod.example）对账 ----------


def test_prod_template_exists():
    assert PROD_TEMPLATE.is_file(), f"缺生产配置模板：{PROD_TEMPLATE}"


def test_prod_template_keys_are_settings_or_compose_only():
    """生产模板的每个键要么是 Settings 字段（进容器），要么显式登记为 compose 专属。

    写错一个键名（如 JWT_SECRETS）线上不会报错而是静默走默认——公网形态下这类
    幻影配置直接变成安全缺口，所以与 .env.example 同口径双向锁死。
    """
    declared = {name.upper() for name in Settings.model_fields}
    listed = set(_parse_template(PROD_TEMPLATE))
    unknown = sorted(listed - declared - COMPOSE_ONLY_KEYS)
    assert not unknown, f".env.prod.example 有 Settings 与 compose 专属之外的键：{unknown}"
    # compose 专属键若哪天变成 Settings 字段，需重新评估是否应经环境传给容器
    overlap = sorted(COMPOSE_ONLY_KEYS & declared)
    assert not overlap, f"COMPOSE_ONLY_KEYS 里的 {overlap} 已是 Settings 字段，应从未知键豁免中移除"


def test_prod_template_covers_security_baseline():
    """PROD.md §5.1 的生产清单必须显式出现在模板里，且基线取值不得被改松。"""
    values = _parse_template(PROD_TEMPLATE)
    missing = sorted(PROD_REQUIRED_KEYS - set(values))
    assert not missing, f".env.prod.example 缺生产清单必含项：{missing}"
    assert values["AUTH_ENABLED"].lower() == "true", "公网必须开启登录（SECURITY §二）"
    assert values["CORS_ORIGINS"] == "[]", "线上同源部署：跨源白名单置空（M5-A 基线）"
    assert values["CORS_ORIGIN_REGEX"] == "", "线上同源：正则跨源放行必须关闭（M5-B）"
    trusted = values["TRUSTED_PROXY_IPS"]
    assert "172.28.0.0/24" in trusted and "127.0.0.1" in trusted, (
        "M5-B 信任链 = compose 子网（nginx peer）+ 宿主回环跳（Caddy→nginx 追加的 $remote_addr）"
    )
    assert values["JWT_SECRET"] == "", "JWT_SECRET 必须留空待现场生成，不得给默认值"
    assert values["DATABASE_URL"] == "", "D2 拍板：线上主库 SQLite（DATABASE_URL 留空）"
