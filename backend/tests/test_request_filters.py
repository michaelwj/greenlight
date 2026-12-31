"""Parent review/history endpoints: per-kid and per-status filtering."""

import pytest
from fastapi import HTTPException

from app.api.youtube_requests import (
    list_pending_youtube_requests,
    list_youtube_request_history,
)
from app.models.entities import Child, YoutubeRequest, YoutubeStatus


async def _seed(session) -> tuple[Child, Child]:
    alice = Child(display_name="Alice")
    bob = Child(display_name="Bob")
    session.add_all([alice, bob])
    await session.commit()
    await session.refresh(alice)
    await session.refresh(bob)

    def req(child: Child, status: str, title: str) -> YoutubeRequest:
        return YoutubeRequest(
            requested_by_child_id=child.id,
            youtube_url=f"https://youtube.com/watch?v={title}",
            video_id=title,
            title=title,
            status=status,
        )

    session.add_all(
        [
            req(alice, YoutubeStatus.NEEDS_REVIEW.value, "a-review-1"),
            req(alice, YoutubeStatus.NEEDS_REVIEW.value, "a-review-2"),
            req(bob, YoutubeStatus.NEEDS_REVIEW.value, "b-review-1"),
            req(alice, YoutubeStatus.AVAILABLE.value, "a-avail"),
            req(bob, YoutubeStatus.REJECTED.value, "b-denied"),
            req(bob, YoutubeStatus.DOWNLOADING.value, "b-dl"),
            req(alice, YoutubeStatus.REMOVED.value, "a-removed"),
        ]
    )
    await session.commit()
    return alice, bob


async def test_pending_filters_by_child(db_session) -> None:
    alice, bob = await _seed(db_session)

    everyone = await list_pending_youtube_requests(child_id=None, _=None, db=db_session)
    assert {item.title for item in everyone} == {"a-review-1", "a-review-2", "b-review-1"}
    assert all(item.requested_by_name for item in everyone)

    only_bob = await list_pending_youtube_requests(child_id=bob.id, _=None, db=db_session)
    assert [item.title for item in only_bob] == ["b-review-1"]
    assert only_bob[0].requested_by_name == "Bob"


async def test_history_filters_by_child_and_status(db_session) -> None:
    alice, bob = await _seed(db_session)

    async def history(**kwargs):
        params = {"limit": 100, "days": 7, "child_id": None, "status": None}
        params.update(kwargs)
        return await list_youtube_request_history(_=None, db=db_session, **params)

    everything = await history()
    titles = {item.title for item in everything}
    assert "a-removed" not in titles  # removed rows never show in the parent view
    assert len(everything) == 6

    alice_only = await history(child_id=alice.id)
    assert {item.requested_by_child_id for item in alice_only} == {alice.id}
    assert len(alice_only) == 3

    denied = await history(status="rejected")
    assert [item.title for item in denied] == ["b-denied"]

    # "active" is the pseudo-status for approved/downloading/available.
    active = await history(status="active")
    assert {item.title for item in active} == {"a-avail", "b-dl"}

    bob_active = await history(child_id=bob.id, status="active")
    assert [item.title for item in bob_active] == ["b-dl"]


async def test_kid_rate_limit_keys_on_child_header() -> None:
    from types import SimpleNamespace

    from app.core import rate_limit

    rate_limit._BUCKET.clear()

    def req(child_id: str | None):
        headers = {"x-child-id": child_id} if child_id else {}
        return SimpleNamespace(
            headers=headers, url=SimpleNamespace(path="/api/youtube-requests"),
            client=SimpleNamespace(host="10.0.0.5"),
        )

    for _ in range(rate_limit.MAX_REQUESTS):
        await rate_limit.enforce_kid_rate_limit(req("alice"))
    with pytest.raises(HTTPException):
        await rate_limit.enforce_kid_rate_limit(req("alice"))
    # A sibling on the same IP is not locked out by Alice's burst.
    await rate_limit.enforce_kid_rate_limit(req("bob"))
    await rate_limit.enforce_kid_rate_limit(req(None))
    rate_limit._BUCKET.clear()


async def test_pending_lists_newest_first(db_session) -> None:
    from datetime import UTC, datetime, timedelta

    kid = Child(display_name="Kid")
    db_session.add(kid)
    await db_session.commit()
    now = datetime.now(UTC)
    for title, hours in [("middle", 5), ("newest", 1), ("oldest", 48)]:
        db_session.add(
            YoutubeRequest(
                requested_by_child_id=kid.id,
                youtube_url=f"https://youtube.com/watch?v={title}",
                title=title,
                status=YoutubeStatus.NEEDS_REVIEW.value,
                created_at=now - timedelta(hours=hours),
            )
        )
    await db_session.commit()
    pending = await list_pending_youtube_requests(child_id=None, _=None, db=db_session)
    assert [item.title for item in pending] == ["newest", "middle", "oldest"]
