"""M5-E 写串行化回归：get_uow 在事件循环侧串行化写请求（50 并发写无 SQLITE_BUSY 的单测版）。

背景（PROD §5.5 / deps.get_uow docstring）：
  连接级阻塞锁会让等待者占满 anyio 线程池令牌，持锁者连响应校验都拿不到令牌，
  commit 永不执行 → 互锁；正确形态是等待挂在事件循环的 asyncio.Lock 上（不占令牌）。
三条不变量：
1) 并发 POST /tasks 全部成功、无 database is locked；
2) 写请求抛业务异常（404）/被关闭（GeneratorExit）后闸门必须释放；
3) 读请求（GET）不拿写闸门，读写不互相排队。
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core import deps
from app.db.engine import session_scope
from app.db.models import Task


def _req(method: str):
    """get_uow 只读 request.method，用最小替身即可驱动（避免构造整个 Starlette Request）。"""
    return SimpleNamespace(method=method)


# ---------------- 并发 HTTP 写（回归原 50 并发压测的失败形态）----------------


def test_concurrent_writes_all_succeed_without_sqlite_busy(client):
    def post(i: int):
        return client.post("/api/v1/tasks", json={"title": f"并发回归-{i}"})

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(post, range(16)))

    bad = [(r.status_code, r.text[:120]) for r in responses if r.status_code != 201]
    assert not bad, f"并发写出现失败（SQLITE_BUSY 等）：{bad[:3]}"
    with session_scope() as s:
        count = s.execute(
            select(func.count()).select_from(Task).where(Task.title.like("并发回归-%"))
        ).scalar()
    assert count == 16, "并发写有请求被丢弃（响应成功但未落库）"


def test_write_gate_released_after_endpoint_error(client):
    """404 在 endpoint 内抛 AppError → rollback → 闸门必须释放，后续写不能卡死。"""
    missing = client.patch("/api/v1/tasks/999999", json={"title": "不存在"})
    assert missing.status_code == 404
    ok = client.post("/api/v1/tasks", json={"title": "闸门已释放"})
    assert ok.status_code == 201


# ---------------- 闸门语义（事件循环原语直接驱动）----------------


def test_get_uow_write_gate_serializes_and_releases_on_commit(db):
    async def scenario():
        gate = deps._get_write_gate()
        assert not gate.locked()

        first = deps.get_uow(_req("POST"))
        await first.__anext__()  # 进入：持闸门并交出 uow
        assert gate.locked()

        second = deps.get_uow(_req("POST"))
        waiter = asyncio.create_task(second.__anext__())
        await asyncio.sleep(0.02)
        assert not waiter.done(), "第二个写请求必须排在闸门外"

        with pytest.raises(StopAsyncIteration):
            await first.__anext__()  # 正常退出 → commit → 释放闸门
        assert not gate.locked()

        uow2 = await asyncio.wait_for(waiter, timeout=1.0)
        assert uow2 is not None
        assert gate.locked(), "第二个写请求拿到闸门后必须继续持有到收尾"
        with pytest.raises(StopAsyncIteration):
            await second.__anext__()
        assert not gate.locked()

    asyncio.run(scenario())


def test_get_uow_releases_gate_on_exception_and_close(db):
    async def scenario():
        gate = deps._get_write_gate()

        failed = deps.get_uow(_req("PATCH"))
        await failed.__anext__()
        assert gate.locked()
        with pytest.raises(RuntimeError):
            await failed.athrow(RuntimeError("业务异常"))
        assert not gate.locked(), "异常回滚后没有释放写闸门 → 后续写永久卡死"

        closed = deps.get_uow(_req("DELETE"))
        await closed.__anext__()
        assert gate.locked()
        await closed.aclose()  # 等价于请求被取消/生成器被关闭（GeneratorExit）
        assert not gate.locked(), "GeneratorExit 也要回滚并释放闸门"

    asyncio.run(scenario())


def test_get_uow_read_request_does_not_take_write_gate(db):
    async def scenario():
        gate = deps._get_write_gate()
        reader = deps.get_uow(_req("GET"))
        await reader.__anext__()
        assert not gate.locked(), "GET 不应拿写闸门（WAL 下读必须并发）"
        await reader.aclose()
        assert not gate.locked()

    asyncio.run(scenario())
