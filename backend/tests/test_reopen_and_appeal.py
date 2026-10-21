"""Undo (reopen) for parents and one-shot appeals for kids."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.api.youtube_requests import appeal_youtube_request, reopen_youtube_request
from app.models.entities import Child, ParentUser, YoutubeRequest, YoutubeStatus
from app.schemas.youtube_requests import YoutubeAppeal
from app.workers.scheduler import review_reminder_task


async def _kid_and_request(session, status: str, **extra) -> tuple[Child, YoutubeRequest]:
    kid = Child(display_name="Alice")
    session.add(kid)
    await session.commit()
    request = YoutubeRequest(
        requested_by_child_id=kid.id,
        youtube_url="https://youtube.com/watch?v=abc",
        video_id="abc",
        title="Some video",
        status=status,
        **extra,
    )
    session.add(request)
    await session.commit()
    await session.refresh(request)
    return kid, request


async def test_reopen_puts_approved_back_in_queue(db_session) -> None:
    parent = ParentUser(name="P", email="p@example.com")
    _, request = await _kid_and_request(
        db_session,
        YoutubeStatus.APPROVED.value,
        parent_decision="approved",
        decision_source="parent",
        decided_at=datetime.now(UTC),
        allowance_bucket="entertainment",
        minutes_charged=12,
    )
    reopened = await reopen_youtube_request(request.id, parent=parent, db=db_session)
    assert reopened.status == YoutubeStatus.NEEDS_REVIEW.value
    assert reopened.minutes_charged == 0
    assert reopened.parent_decision is None
    assert reopened.review_reasons == ["Put back in the queue by a parent"]
    assert reopened.requested_by_name == "Alice"


async def test_reopen_refuses_downloading(db_session) -> None:
    parent = ParentUser(name="P", email="p@example.com")
    _, request = await _kid_and_request(db_session, YoutubeStatus.DOWNLOADING.value)
    with pytest.raises(HTTPException) as excinfo:
        await reopen_youtube_request(request.id, parent=parent, db=db_session)
    assert excinfo.value.status_code == 422


async def test_appeal_once_with_note(db_session) -> None:
    kid, request = await _kid_and_request(
        db_session,
        YoutubeStatus.REJECTED.value,
        denial_reason="Too long for tonight",
        parent_decision="rejected",
        hard_rule_results={"decision": "approved", "passed": True},
    )
    with patch("app.services.notifications.webpush"):
        result = await appeal_youtube_request(
            request.id, YoutubeAppeal(child_id=kid.id, note="  it's for my science project  "),
            _=None, __=None, db=db_session,
        )
    assert result.status == YoutubeStatus.NEEDS_REVIEW.value
    assert result.kid_note == "it's for my science project"
    assert result.appeal_count == 1
    assert result.denial_reason is None
    assert any("Too long for tonight" in r for r in result.review_reasons)

    # Second appeal is refused even after another denial.
    request.status = YoutubeStatus.REJECTED.value
    await db_session.commit()
    with pytest.raises(HTTPException) as excinfo:
        await appeal_youtube_request(
            request.id, YoutubeAppeal(child_id=kid.id), _=None, __=None, db=db_session
        )
    assert "already asked" in excinfo.value.detail


async def test_appeal_blocked_for_hard_rules_and_wrong_kid(db_session) -> None:
    kid, request = await _kid_and_request(
        db_session,
        YoutubeStatus.REJECTED.value,
        hard_rule_results={"decision": "blocked", "reasons": ["shorts_not_allowed"]},
    )
    with pytest.raises(HTTPException) as excinfo:
        await appeal_youtube_request(
            request.id, YoutubeAppeal(child_id=kid.id), _=None, __=None, db=db_session
        )
    assert "house rule" in excinfo.value.detail

    with pytest.raises(HTTPException) as excinfo:
        await appeal_youtube_request(
            request.id, YoutubeAppeal(child_id="someone-else"), _=None, __=None, db=db_session
        )
    assert excinfo.value.status_code == 404


async def test_review_reminder_only_for_stale_items(db_session) -> None:
    kid = Child(display_name="Alice")
    db_session.add(kid)
    await db_session.commit()
    now = datetime.now(UTC)
    fresh = YoutubeRequest(
        requested_by_child_id=kid.id, youtube_url="u1", status="needs_review",
        created_at=now - timedelta(minutes=30),
    )
    stale = YoutubeRequest(
        requested_by_child_id=kid.id, youtube_url="u2", status="needs_review",
        created_at=now - timedelta(hours=5),
    )
    done = YoutubeRequest(
        requested_by_child_id=kid.id, youtube_url="u3", status="approved",
        created_at=now - timedelta(hours=9),
    )
    db_session.add_all([fresh, stale, done])
    await db_session.commit()

    with patch("app.services.notifications.NotificationService.send_review_reminder") as sent:
        assert await review_reminder_task(db_session, now, hours=3) is True
        sent.assert_called_once()
        count, oldest_hours = sent.call_args.args
        assert count == 1
        assert oldest_hours == 5

    with patch("app.services.notifications.NotificationService.send_review_reminder") as sent:
        assert await review_reminder_task(db_session, now, hours=8) is False
        sent.assert_not_called()
