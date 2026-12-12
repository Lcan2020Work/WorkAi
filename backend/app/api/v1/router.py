"""/api/v1 路由汇总。"""

from fastapi import APIRouter, Depends

from app.api.v1.routers import (
    admin,
    admin_data,
    ai,
    assistant,
    auth,
    captures,
    events,
    experience,
    files,
    insights,
    knowledge,
    logs,
    materials,
    me,
    notifications,
    overview,
    projects,
    public,
    ranking,
    recurrences,
    reports,
    reviews,
    search,
    settings,
    setup,
    stats,
    sync,
    tasks,
    templates,
    workflow,
)
from app.core.deps import authenticate

api_router = APIRouter()

# 登录三件套自带开关守卫（AUTH_ENABLED=false 时 403），不参与业务鉴权组：
# 登录前无凭据；refresh/logout 凭 refresh token 自证身份。
api_router.include_router(auth.router)
# 首位超管引导（§2.4）：首次启用登录时库中还没有可登录账号，同样不能挂 Bearer。
api_router.include_router(setup.router)
# 公开分享面（M3-A）：短链即凭据（token_urlsafe(16) 不可枚举），匿名可读，同样不挂 Bearer。
api_router.include_router(public.router)

# 业务路由统一挂请求级鉴权（M4a）：auth_enabled=false 时零行为变化；
# true 时必须带 Bearer JWT——authenticate 写 ContextVar，15 处
# Depends(get_current_user_id) 零改动读取（ADR-007）。
protected = APIRouter(dependencies=[Depends(authenticate)])
protected.include_router(logs.router)  # TD-32 退役后只读：写路由已下线，任务实体走 /tasks
protected.include_router(tasks.router)  # 任务实体唯一读写入口（含规则引擎 / 计时 / 子任务）
protected.include_router(projects.router)  # M2-A 起可写（写接口见 projects.py 末尾）
protected.include_router(captures.router)  # M2-A 信息域：灵感/收件箱
protected.include_router(materials.router)  # M2-A 信息域：资料库
protected.include_router(events.router)  # M2-A 信息域：日程
protected.include_router(recurrences.router)  # TD-37 重复日程：系列 CRUD（物化展开）
protected.include_router(files.router)  # M2-C 文件桥后端副本（登记同步/索引/审计）
protected.include_router(search.router)  # M2-D 全局搜索（FTS5 检索 + reindex）
protected.include_router(notifications.router)  # M2-D 提醒中心（TD-07）
protected.include_router(reviews.router)  # M3-A 复盘（含月报惰性预生成 D-23）
protected.include_router(reports.router)  # M3-C 报告生成（任务事实+复盘摘录，不落库）
protected.include_router(ranking.router)  # M3-F 评分卡（惰性重算 + 可配可关）
protected.include_router(settings.router)  # M3-F 单机设置（排名权重/开关，settings:*）
protected.include_router(knowledge.router)  # M3-A 知识库（版本/发布/分享）
protected.include_router(experience.router)  # M3-A 经验素材
protected.include_router(overview.router)  # M1 首屏唯一数据源
protected.include_router(insights.router)  # M4b-C 组长/BOSS 看板（scope 复用）
protected.include_router(stats.router)
protected.include_router(ai.router)
protected.include_router(assistant.router)  # M4b-A AI v2：SSE 对话 / 会话 / 工具两段式
protected.include_router(templates.router)
protected.include_router(workflow.router)
protected.include_router(sync.router)
protected.include_router(me.router)  # M4b-E 个人中心：档案 / 偏好 / 用量（登录即可）
protected.include_router(admin.router)  # M4a 第 4 步：用户管理 / 角色分配 / local 接管
protected.include_router(admin_data.router)  # M4b-D：备份恢复 / 导出导入 / 危险区 / 组管理 / 审计
api_router.include_router(protected)
