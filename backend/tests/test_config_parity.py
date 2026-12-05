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

import pytest

from app.core.config import BACKEND_ROOT, Settings

TEMPLATE = BACKEND_ROOT / ".env.example"

# 刻意不进模板的键，必须在这里写清理由——否则「为什么少了两个」会变成新的口口相传。
# app_name / app_version 不是给用户调的运行开关：版本号由 backend/app/core/config.py 单源
# 管理，按 docs/RELEASE.md 步骤 3 的落点清单同步；若允许 .env 覆盖，等于凭空多出一个
# 隐形落点，让「版本漂移」这类问题重新出现（TD-10 就是这么来的）。
NOT_ENV_KNOBS = {"APP_NAME", "APP_VERSION"}


def _parse_template() -> dict[str, str]:
    """按 python-dotenv 的口径取键值（模板里值允许用单引号包裹以保住正则/JSON 的反斜杠）。"""
    pairs: dict[str, str] = {}
    for raw_line in TEMPLATE.read_text(encoding="utf-8").splitlines():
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
