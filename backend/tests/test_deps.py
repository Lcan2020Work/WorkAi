"""deps 重写回归（M4a 第 0 步）：签名不变、TD-11 去缓存、身份上下文与鉴权开关。

旧实现 `_local_user_id()` 用 `@lru_cache` 缓存 id：换库 / 恢复备份后返回陈旧 id，
且 M4 真实登录后「切换身份读数据」根本不会生效。本文件把三条不变量锁死：
1) 单机模式回落的仍是虚拟用户 local；
2) local 行被删（换库/恢复的等价状态）后必须查库并重建，不再命中进程缓存（TD-11）；
3) acting_as / auth_enabled 的上下文语义（无上下文 = 401）。
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import delete

from app.core import deps
from app.core.config import get_settings
from app.db.engine import session_scope
from app.db.models import User


def _make_user(username: str = "alice", role: str = "member") -> int:
    with session_scope() as session:
        user = User(username=username, display_name=username.title(), role=role)
        session.add(user)
        session.flush()
        return int(user.id)


def test_single_user_mode_returns_virtual_local(db):
    uid = deps.get_current_user_id()
    with session_scope() as session:
        user = session.get(User, uid)
        assert user is not None
        assert user.username == "local"
        assert user.is_virtual is True


def test_local_user_re_resolved_after_row_missing(db):
    """TD-11：id 不允许被进程缓存——local 行消失后必须查库并重建。

    判据是「行被重建」而非「id 变了」：SQLite 无 AUTOINCREMENT 时删空表后
    rowid 从 1 复用，新旧 id 相同是合法结果，不能拿 second != first 当证据。
    旧实现（lru_cache）在这一步只返回缓存的 int、从不重建行——
    session.get(User, second) 为 None，本条必红。
    """
    first = deps.get_current_user_id()
    with session_scope() as session:
        session.execute(delete(User).where(User.id == first))
    second = deps.get_current_user_id()
    with session_scope() as session:
        rebuilt = session.get(User, second)
    assert rebuilt is not None, "旧实现返回缓存 id 而未重建 local 行（TD-11 复活）"
    assert rebuilt.username == "local"


def test_acting_as_switches_and_restores(db):
    local_id = deps.get_current_user_id()
    alice_id = _make_user()
    with session_scope() as session:
        alice = session.get(User, alice_id)
        with deps.acting_as(alice):
            assert deps.get_current_user_id() == alice_id
            assert deps.get_current_user().username == "alice"
    assert deps.get_current_user_id() == local_id, "退出 acting_as 后未回落本机用户"


def test_auth_enabled_without_context_rejects(monkeypatch, db):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    get_settings.cache_clear()
    with pytest.raises(HTTPException) as excinfo:
        deps.get_current_user_id()
    assert excinfo.value.status_code == 401
    with pytest.raises(HTTPException):
        deps.get_current_user()


def test_auth_enabled_with_context_ok(monkeypatch, db):
    alice_id = _make_user()
    monkeypatch.setenv("AUTH_ENABLED", "true")
    get_settings.cache_clear()
    with session_scope() as session:
        alice = session.get(User, alice_id)
        with deps.acting_as(alice):
            assert deps.get_current_user_id() == alice_id
