"""AI 助手域（M4b-A，ADR-018）：对话 CRUD + SSE 流式 + 工具两段式 + RAG。

路由在 `app/api/v1/routers/assistant.py`；数据访问在 `repo.py`（注册进 UnitOfWork）；
工具执行入口在 `tools.py`（复用 work / growth / info 服务）；检索在 `rag.py`。
"""