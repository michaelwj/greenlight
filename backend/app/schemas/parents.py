from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ParentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    is_admin: bool = False


class ParentRead(BaseModel):
    id: str
    name: str
    email: str
    is_admin: bool
    created_at: datetime
    device_count: int = 0
    is_me: bool = False

    model_config = ConfigDict(from_attributes=True)


class ParentWithToken(ParentRead):
    """Returned exactly once, when a parent is created or their token rotated."""

    token: str


class NotificationChoice(BaseModel):
    key: str
    label: str
    enabled: bool


class NotificationUpdate(BaseModel):
    enabled: dict[str, bool]  # notification key -> on/off; omitted keys keep their value
