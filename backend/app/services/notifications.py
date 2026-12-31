from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from pywebpush import WebPushException, webpush
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.entities import Child, ParentUser, PushSubscription, YoutubeRequest

logger = logging.getLogger(__name__)

# What a parent can switch off, as shown in the app. Keys are the `type` in the
# push payload.
NOTIFICATION_TYPES: dict[str, str] = {
    "youtube_request": "A video is waiting for my review",
    "appeal": "A kid asks for another look at a denied video",
    "review_reminder": "Reminder that videos are still waiting",
    "decision": "A video was approved or denied by a parent",
    "download_available": "A video finished downloading",
    "weekly_digest": "Weekly digest",
}


class NotificationService:
    """Web Push (VAPID) notifications to parent PWA subscriptions."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.settings = get_settings()

    async def send_youtube_request_notification(self, request: Any) -> None:
        title = "Video needs review"
        body = request.title or request.youtube_url
        await self._broadcast(title, body, {"type": "youtube_request", "request_id": request.id})

    async def send_decision_notification(self, request_id: str, decision: str) -> None:
        # Name the video (and who asked) rather than the opaque row id.
        request = await self.session.get(YoutubeRequest, request_id)
        video = (request.title or request.youtube_url) if request else request_id
        who = ""
        if request:
            child = await self.session.get(Child, request.requested_by_child_id)
            who = f" for {child.display_name}" if child else ""
        title = f"Video {decision}{who}"
        await self._broadcast(
            title, video, {"type": "decision", "request_id": request_id, "decision": decision}
        )

    async def send_appeal_notification(self, request: Any, child_name: str | None) -> None:
        who = child_name or "A kid"
        title = f"{who} asked for another look"
        body = request.title or request.youtube_url
        if request.kid_note:
            body = f"{body} — “{request.kid_note}”"
        await self._broadcast(title, body, {"type": "appeal", "request_id": request.id})

    async def send_review_reminder(self, count: int, oldest_hours: int) -> None:
        noun = "video" if count == 1 else "videos"
        title = f"{count} {noun} still waiting for review"
        body = f"The oldest has been waiting about {oldest_hours} h."
        await self._broadcast(title, body, {"type": "review_reminder"})

    async def send_download_available_notification(self, request: Any) -> None:
        title = "New video on Plex"
        body = request.title or "Approved video is ready"
        await self._broadcast(title, body, {"type": "download_available", "request_id": request.id})

    async def send_digest_notification(self, subject: str, body: str) -> None:
        await self._broadcast(subject, body, {"type": "weekly_digest"})

    async def _broadcast(self, title: str, body: str, data: dict[str, Any]) -> None:
        if not self.settings.vapid_private_key:
            return

        result = await self.session.execute(
            select(PushSubscription, ParentUser.muted_notifications).join(
                ParentUser, ParentUser.id == PushSubscription.parent_user_id
            )
        )
        subscriptions = [
            subscription for subscription, muted in result.all() if data["type"] not in (muted or [])
        ]
        if not subscriptions:
            return

        payload = json.dumps({"title": title, "body": body, "data": data})
        stale: list[PushSubscription] = []
        for subscription in subscriptions:
            try:
                await asyncio.to_thread(
                    self._send_one,
                    {"endpoint": subscription.endpoint, "keys": subscription.keys_json},
                    payload,
                )
            except WebPushException as err:
                status_code = err.response.status_code if err.response is not None else None
                if status_code in (404, 410):
                    stale.append(subscription)
                else:
                    logger.warning("Web push delivery failed: %s", err)
            except Exception as err:  # noqa: BLE001
                logger.warning("Web push delivery error: %s", err)

        for subscription in stale:
            await self.session.delete(subscription)
        if stale:
            await self.session.commit()

    def _send_one(self, subscription_info: dict[str, Any], payload: str) -> None:
        webpush(
            subscription_info=subscription_info,
            data=payload,
            vapid_private_key=self.settings.vapid_private_key,
            vapid_claims={"sub": self.settings.vapid_subject},
        )
