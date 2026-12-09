"""个人中心路由（M4b-E，AI助手与数据管理 §七）。

`/me/*` 登录即可（无权限点）：档案 / 偏好 / 用量只读本人，
单机模式（auth_enabled=false）由 get_current_user 回落 local 虚拟用户。
"""

from fastapi import APIRouter, Depends

from app.core.deps import get_current_user
from app.db.models import User
from app.schemas.me import (
    PreferencesIn,
    PreferencesItem,
    ProfileItem,
    ProfilePatch,
    UsageItem,
)
from app.services import me_service

router = APIRouter(prefix="/me", tags=["me"])


@router.get("/profile", response_model=ProfileItem)
def get_profile(user: User = Depends(get_current_user)):
    return {"data": me_service.get_profile(int(user.id)), "meta": None}


@router.patch("/profile", response_model=ProfileItem)
def patch_profile(payload: ProfilePatch, user: User = Depends(get_current_user)):
    patch = payload.model_dump(exclude_unset=True)
    return {"data": me_service.update_profile(int(user.id), patch, user), "meta": None}


@router.get("/preferences", response_model=PreferencesItem)
def get_preferences(user: User = Depends(get_current_user)):
    return {"data": me_service.get_preferences(int(user.id)), "meta": None}


@router.put("/preferences", response_model=PreferencesItem)
def put_preferences(payload: PreferencesIn, user: User = Depends(get_current_user)):
    data = me_service.put_preferences(int(user.id), payload.model_dump(), user)
    return {"data": data, "meta": None}


@router.get("/usage", response_model=UsageItem)
def get_usage(user: User = Depends(get_current_user)):
    return {"data": me_service.usage_counts(int(user.id)), "meta": None}