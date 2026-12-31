from unittest.mock import patch

import pytest

from app.models.entities import ParentUser, PushSubscription
from app.services.notifications import NOTIFICATION_TYPES, NotificationService


async def _make_subscription(db_session) -> PushSubscription:
    parent = ParentUser(name="Mom", email="mom@example.com")
    db_session.add(parent)
    await db_session.commit()

    subscription = PushSubscription(
        parent_user_id=parent.id,
        endpoint="https://push.example.test/sub/1",
        keys_json={"p256dh": "key", "auth": "auth"},
    )
    db_session.add(subscription)
    await db_session.commit()
    return subscription


async def test_broadcast_skips_without_vapid_key(db_session, monkeypatch) -> None:
    await _make_subscription(db_session)
    service = NotificationService(db_session)
    monkeypatch.setattr(service.settings, "vapid_private_key", "")

    with patch("app.services.notifications.webpush") as mock_push:
        await service.send_decision_notification("req-1", "approved")

    mock_push.assert_not_called()


async def test_broadcast_sends_to_each_subscription(db_session, monkeypatch) -> None:
    await _make_subscription(db_session)
    service = NotificationService(db_session)
    monkeypatch.setattr(service.settings, "vapid_private_key", "fake-key")
    monkeypatch.setattr(service.settings, "vapid_subject", "mailto:test@example.com")

    with patch("app.services.notifications.webpush") as mock_push:
        await service.send_decision_notification("req-1", "approved")

    assert mock_push.call_count == 1
    kwargs = mock_push.call_args.kwargs
    assert kwargs["subscription_info"]["endpoint"] == "https://push.example.test/sub/1"
    assert kwargs["vapid_private_key"] == "fake-key"


async def test_decision_notification_names_the_video_and_kid(db_session, monkeypatch) -> None:
    import json

    from app.models.entities import Child, YoutubeRequest

    await _make_subscription(db_session)
    kid = Child(display_name="Alice")
    db_session.add(kid)
    await db_session.commit()
    request = YoutubeRequest(
        requested_by_child_id=kid.id,
        youtube_url="https://youtube.com/watch?v=abc",
        title="Fractions lesson",
        status="approved",
    )
    db_session.add(request)
    await db_session.commit()

    service = NotificationService(db_session)
    monkeypatch.setattr(service.settings, "vapid_private_key", "fake-key")

    with patch("app.services.notifications.webpush") as mock_push:
        await service.send_decision_notification(request.id, "approved")

    payload = json.loads(mock_push.call_args.kwargs["data"])
    assert payload["title"] == "Video approved for Alice"
    assert payload["body"] == "Fractions lesson"
    assert request.id not in payload["body"]


async def test_parent_can_mute_notification_types(db_session, monkeypatch) -> None:
    from fastapi import HTTPException

    from app.api.parents import my_notifications, update_my_notifications
    from app.schemas.parents import NotificationUpdate

    subscription = await _make_subscription(db_session)
    parent = await db_session.get(ParentUser, subscription.parent_user_id)
    other = ParentUser(name="Dad", email="dad@example.com")
    db_session.add(other)
    await db_session.commit()
    db_session.add(
        PushSubscription(parent_user_id=other.id, endpoint="https://push.example.test/dad", keys_json={})
    )
    await db_session.commit()

    assert all(choice.enabled for choice in await my_notifications(me=parent))
    update = NotificationUpdate(enabled={"decision": False, "download_available": False})
    choices = await update_my_notifications(update, me=parent, db=db_session)
    assert {c.key for c in choices if not c.enabled} == {"decision", "download_available"}

    service = NotificationService(db_session)
    monkeypatch.setattr(service.settings, "vapid_private_key", "fake-key")
    with patch("app.services.notifications.webpush") as push:
        await service.send_decision_notification("req-1", "approved")
        assert [c.kwargs["subscription_info"]["endpoint"] for c in push.call_args_list] == [
            "https://push.example.test/dad"
        ]
        push.reset_mock()
        await service.send_review_reminder(2, 5)
        assert push.call_count == 2

    await update_my_notifications(NotificationUpdate(enabled={"decision": True}), me=parent, db=db_session)
    assert parent.muted_notifications == ["download_available"]
    with pytest.raises(HTTPException):
        await update_my_notifications(NotificationUpdate(enabled={"nope": False}), me=parent, db=db_session)


async def test_every_notification_type_can_be_muted(db_session, monkeypatch) -> None:
    """A new send_* method must be listed in NOTIFICATION_TYPES to be switchable."""
    import inspect
    import re

    sent = set(re.findall(r'"type": "(\w+)"', inspect.getsource(NotificationService)))
    assert sent == set(NOTIFICATION_TYPES)
