from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, StrictBool, model_validator

from app.schemas.user import UserCreate, UserResponse


class AdminUserCreate(UserCreate):
    role: Literal["user", "admin"] = "admin"

    @model_validator(mode="after")
    def validate_password_bytes(self):
        if len(self.password.encode("utf-8")) > 72:
            raise ValueError("Пароль должен занимать не более 72 байт UTF-8")
        return self


class AdminUserUpdate(BaseModel):
    role: Optional[Literal["user", "admin"]] = None
    is_active: Optional[bool] = None
    is_verified: Optional[bool] = None

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Укажите непустое изменение")
        return self

    class Config:
        extra = "forbid"


class UserPage(BaseModel):
    items: list[UserResponse]
    total: int
    page: int
    page_size: int


class AdminSyncScheduleUpdate(BaseModel):
    enabled: StrictBool

    class Config:
        extra = "forbid"


class AuditResponse(BaseModel):
    id: int
    actor_id: int
    actor_username: str
    target_user_id: Optional[int]
    action: str
    changes: dict
    created_at: datetime

    class Config:
        from_attributes = True


class AuditPage(BaseModel):
    items: list[AuditResponse]
    total: int
    page: int
    page_size: int
