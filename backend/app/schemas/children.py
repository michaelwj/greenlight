from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChildCreate(BaseModel):
    display_name: str
    kid_pin_hash: str | None = None


class ChildUpdate(BaseModel):
    display_name: str | None = None
    kid_pin_hash: str | None = None
    is_active: bool | None = None


class RequestLimitUpdate(BaseModel):
    daily_request_limit: int | None = None  # None -> use the global default


class RetentionUpdate(BaseModel):
    # None -> use the household default; 0 -> never purge.
    video_retention_days: int | None = Field(default=None, ge=0, le=3650)


class ChildRead(BaseModel):
    id: str
    display_name: str
    kid_pin_hash: str | None
    is_active: bool
    daily_request_limit: int | None = None
    video_retention_days: int | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
