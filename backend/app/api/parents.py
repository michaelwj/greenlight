"""Parent accounts: who can sign in to the parent app.

Admin parents manage the household from the Settings tab; the CLI remains
for bootstrapping the first account. Tokens are shown exactly once.
"""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_token, require_admin, require_parent_auth
from app.db.session import get_db
from app.models.entities import ParentUser, PushSubscription
from app.schemas.parents import (
    NotificationChoice,
    NotificationUpdate,
    ParentCreate,
    ParentRead,
    ParentWithToken,
)
from app.services.audit import write_audit_log
from app.services.notifications import NOTIFICATION_TYPES

router = APIRouter(prefix="/api", tags=["parents"])


async def _device_counts(db: AsyncSession) -> dict[str, int]:
    result = await db.execute(
        select(PushSubscription.parent_user_id, func.count()).group_by(
            PushSubscription.parent_user_id
        )
    )
    return {parent_id: count for parent_id, count in result.all()}


def _read(parent: ParentUser, me: ParentUser, devices: dict[str, int]) -> ParentRead:
    read = ParentRead.model_validate(parent)
    read.device_count = devices.get(parent.id, 0)
    read.is_me = parent.id == me.id
    return read


@router.get("/me", response_model=ParentRead)
async def whoami(
    me: ParentUser = Depends(require_parent_auth),
    db: AsyncSession = Depends(get_db),
) -> ParentRead:
    return _read(me, me, await _device_counts(db))


def _notification_choices(parent: ParentUser) -> list[NotificationChoice]:
    muted = parent.muted_notifications or []
    return [
        NotificationChoice(key=key, label=label, enabled=key not in muted)
        for key, label in NOTIFICATION_TYPES.items()
    ]


@router.get("/me/notifications", response_model=list[NotificationChoice])
async def my_notifications(
    me: ParentUser = Depends(require_parent_auth),
) -> list[NotificationChoice]:
    return _notification_choices(me)


@router.put("/me/notifications", response_model=list[NotificationChoice])
async def update_my_notifications(
    payload: NotificationUpdate,
    me: ParentUser = Depends(require_parent_auth),
    db: AsyncSession = Depends(get_db),
) -> list[NotificationChoice]:
    """Switch notification types on or off for this parent, on all their devices."""
    unknown = set(payload.enabled) - set(NOTIFICATION_TYPES)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown notification: {sorted(unknown)[0]}")
    muted = set(me.muted_notifications or [])
    for key, enabled in payload.enabled.items():
        muted.discard(key) if enabled else muted.add(key)
    me.muted_notifications = sorted(muted)
    await db.commit()
    return _notification_choices(me)


@router.get("/parents", response_model=list[ParentRead])
async def list_parents(
    me: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[ParentRead]:
    result = await db.execute(select(ParentUser).order_by(ParentUser.created_at))
    devices = await _device_counts(db)
    return [_read(parent, me, devices) for parent in result.scalars().all()]


@router.post("/parents", response_model=ParentWithToken)
async def create_parent(
    payload: ParentCreate,
    me: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ParentWithToken:
    existing = await db.scalar(select(ParentUser).where(ParentUser.email == payload.email))
    if existing:
        raise HTTPException(status_code=409, detail="A parent with that email already exists")

    token = secrets.token_urlsafe(32)
    parent = ParentUser(
        name=payload.name,
        email=payload.email,
        auth_token_hash=hash_token(token),
        is_admin=payload.is_admin,
    )
    db.add(parent)
    await db.flush()
    await write_audit_log(
        db,
        actor_type="parent",
        actor_id=me.id,
        action="parent_created",
        target_type="parent",
        target_id=parent.id,
        metadata_json={"email": parent.email, "is_admin": parent.is_admin},
    )
    await db.commit()
    await db.refresh(parent)
    read = _read(parent, me, {})
    return ParentWithToken(**read.model_dump(), token=token)


@router.post("/parents/{parent_id}/rotate-token", response_model=ParentWithToken)
async def rotate_token(
    parent_id: str,
    me: ParentUser = Depends(require_parent_auth),
    db: AsyncSession = Depends(get_db),
) -> ParentWithToken:
    """Issue a fresh token (signs out every device using the old one).
    Parents may rotate their own; admins may rotate anyone's."""
    if parent_id != me.id and not me.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    parent = await db.get(ParentUser, parent_id)
    if not parent:
        raise HTTPException(status_code=404, detail="Parent not found")

    token = secrets.token_urlsafe(32)
    parent.auth_token_hash = hash_token(token)
    await write_audit_log(
        db,
        actor_type="parent",
        actor_id=me.id,
        action="parent_token_rotated",
        target_type="parent",
        target_id=parent.id,
    )
    await db.commit()
    await db.refresh(parent)
    read = _read(parent, me, await _device_counts(db))
    return ParentWithToken(**read.model_dump(), token=token)


@router.delete("/parents/{parent_id}")
async def delete_parent(
    parent_id: str,
    me: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if parent_id == me.id:
        raise HTTPException(status_code=422, detail="You can't remove yourself")
    parent = await db.get(ParentUser, parent_id)
    if not parent:
        raise HTTPException(status_code=404, detail="Parent not found")
    if parent.is_admin:
        admins = await db.scalar(
            select(func.count()).select_from(ParentUser).where(ParentUser.is_admin.is_(True))
        )
        if (admins or 0) <= 1:
            raise HTTPException(status_code=422, detail="The household needs at least one admin")

    # Push subscriptions cascade in the schema; be explicit for SQLite dev DBs.
    subs = await db.execute(
        select(PushSubscription).where(PushSubscription.parent_user_id == parent_id)
    )
    for sub in subs.scalars().all():
        await db.delete(sub)
    await db.delete(parent)
    await write_audit_log(
        db,
        actor_type="parent",
        actor_id=me.id,
        action="parent_deleted",
        target_type="parent",
        target_id=parent_id,
        metadata_json={"email": parent.email},
    )
    await db.commit()
    return {"deleted": parent_id}
