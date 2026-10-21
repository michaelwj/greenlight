from unittest.mock import patch

from app.models.entities import ParentUser, PushSubscription
from app.services.notifications import NotificationService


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
