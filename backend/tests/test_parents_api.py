"""Parent account management from the app (Settings tab)."""

import pytest
from fastapi import HTTPException

from app.api.parents import create_parent, delete_parent, list_parents, rotate_token, whoami
from app.core.auth import hash_token
from app.models.entities import ParentUser, PushSubscription
from app.schemas.parents import ParentCreate


async def _admin(session) -> ParentUser:
    admin = ParentUser(name="Admin", email="admin@example.com", is_admin=True, auth_token_hash="x")
    session.add(admin)
    await session.commit()
    await session.refresh(admin)
    return admin


async def test_create_parent_returns_token_once_and_hashes_it(db_session) -> None:
    admin = await _admin(db_session)
    created = await create_parent(
        ParentCreate(name="Other", email="other@example.com"), me=admin, db=db_session
    )
    assert created.token and len(created.token) > 30
    assert created.is_admin is False

    stored = await db_session.get(ParentUser, created.id)
    assert stored.auth_token_hash == hash_token(created.token)

    listed = await list_parents(me=admin, db=db_session)
    assert {p.email for p in listed} == {"admin@example.com", "other@example.com"}
    assert next(p for p in listed if p.is_me).email == "admin@example.com"
    # The listing never carries a token.
    assert not any(hasattr(p, "token") for p in listed)


async def test_duplicate_email_rejected(db_session) -> None:
    admin = await _admin(db_session)
    with pytest.raises(HTTPException) as excinfo:
        await create_parent(ParentCreate(name="Dup", email="admin@example.com"), me=admin, db=db_session)
    assert excinfo.value.status_code == 409


async def test_rotate_token_self_and_admin_only_for_others(db_session) -> None:
    admin = await _admin(db_session)
    other = ParentUser(name="Other", email="o@example.com", is_admin=False, auth_token_hash="old")
    db_session.add(other)
    await db_session.commit()

    rotated = await rotate_token(other.id, me=other, db=db_session)
    assert other.auth_token_hash == hash_token(rotated.token) != "old"

    with pytest.raises(HTTPException) as excinfo:
        await rotate_token(admin.id, me=other, db=db_session)
    assert excinfo.value.status_code == 403

    by_admin = await rotate_token(other.id, me=admin, db=db_session)
    assert by_admin.token != rotated.token


async def test_delete_guards_self_and_last_admin(db_session) -> None:
    admin = await _admin(db_session)
    with pytest.raises(HTTPException) as excinfo:
        await delete_parent(admin.id, me=admin, db=db_session)
    assert "yourself" in excinfo.value.detail

    second_admin = ParentUser(name="A2", email="a2@example.com", is_admin=True, auth_token_hash="y")
    db_session.add(second_admin)
    await db_session.commit()
    db_session.add(
        PushSubscription(parent_user_id=second_admin.id, endpoint="https://p/1", keys_json={})
    )
    await db_session.commit()

    # Two admins: removing one is fine, and takes its push devices with it.
    me = await whoami(me=admin, db=db_session)
    assert me.device_count == 0
    await delete_parent(second_admin.id, me=admin, db=db_session)
    assert await db_session.get(ParentUser, second_admin.id) is None
    assert await db_session.get(PushSubscription, "https://p/1") is None


async def test_kids_keep_their_order_when_one_is_saved(db_session) -> None:
    from datetime import UTC, datetime, timedelta

    from app.api.children import list_children, set_retention
    from app.models.entities import Child
    from app.schemas.children import RetentionUpdate

    start = datetime(2026, 1, 1, tzinfo=UTC)
    kids = [Child(display_name=n, created_at=start - timedelta(days=i)) for i, n in enumerate("cba")]
    db_session.add_all(kids)
    await db_session.commit()

    saved = await set_retention(
        kids[2].id, RetentionUpdate(video_retention_days=7), _=None, db=db_session
    )
    assert saved.video_retention_days == 7
    assert [kid.display_name for kid in await list_children(db=db_session)] == ["a", "b", "c"]
