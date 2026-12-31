from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.entities import Child, YoutubeAsset, YoutubeRequest, YoutubeStatus

logger = logging.getLogger(__name__)

# What a download leaves next to "<stem>.mp4": our own metadata/transcript
# files, plus yt-dlp subtitles ("<stem>.en.vtt", "<stem>.live_chat.json") and stray thumbnails.
_SIDECAR_SUFFIX = re.compile(
    r"\.(metadata\.json|transcript\.txt|live_chat\.json|([A-Za-z0-9-]+\.)?(vtt|srt)|jpe?g|png|webp)"
)

# Another request in one of these states still needs the file on disk.
_FILE_IN_USE = (
    YoutubeStatus.AVAILABLE.value,
    YoutubeStatus.APPROVED.value,
    YoutubeStatus.DOWNLOADING.value,
)

_MAY_HAVE_LEFTOVERS = (
    YoutubeStatus.REMOVED.value,
    YoutubeStatus.REJECTED.value,
    YoutubeStatus.FAILED.value,
)


def _aware(moment: datetime | None) -> datetime | None:
    return moment.replace(tzinfo=UTC) if moment and moment.tzinfo is None else moment


class RetentionCleanupService:
    """Delete downloads past their retention window; the request rows stay.

    `video_retention_days` applies to every video, and
    `entertainment_retention_days` to entertainment only; whichever is shorter
    wins and 0 turns a window off. A kid's own `video_retention_days` replaces
    both for that kid's requests (0 keeps them). Purged requests become "expired", so parents
    keep the history and can re-download.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.settings = get_settings()

    def _window_days(self, request: YoutubeRequest, per_kid: dict[str, int]) -> int | None:
        own = per_kid.get(request.requested_by_child_id)
        if own is not None:
            return own or None
        windows = [self.settings.video_retention_days]
        if request.allowance_bucket == "entertainment":
            windows.append(self.settings.entertainment_retention_days)
        return min((days for days in windows if days > 0), default=None)

    async def run(self) -> int:
        """Purge everything past its window; returns how many requests."""
        per_kid = await self._kid_windows()
        windows = [
            days
            for days in (
                *per_kid.values(),
                self.settings.video_retention_days,
                self.settings.entertainment_retention_days,
            )
            if days > 0
        ]
        if not windows:
            return 0

        now = datetime.now(UTC)
        result = await self.session.execute(
            select(YoutubeRequest)
            .where(
                # A request can't be downloaded before it was created, so this
                # is a safe pre-filter for the exact check below.
                YoutubeRequest.created_at < now - timedelta(days=min(windows)),
                or_(
                    YoutubeRequest.status == YoutubeStatus.AVAILABLE.value,
                    # These can still have an earlier file sitting in Plex.
                    and_(
                        YoutubeRequest.status.in_(_MAY_HAVE_LEFTOVERS),
                        YoutubeRequest.local_file_path.is_not(None),
                    ),
                ),
            )
            .order_by(YoutubeRequest.created_at)
        )
        candidates = result.scalars().all()
        downloaded_at = await self._download_times()

        purged = 0
        unreachable = 0
        for request in candidates:
            days = self._window_days(request, per_kid)
            if days is None:
                continue
            # The clock restarts when a parent re-downloads a video.
            moments = [_aware(request.decided_at), downloaded_at.get(request.id)]
            since = max((m for m in moments if m), default=_aware(request.created_at))
            if since >= now - timedelta(days=days):
                continue

            path = Path(request.local_file_path) if request.local_file_path else None
            if path and not path.parent.is_dir():
                # Media folder not mounted here: claiming the file is gone
                # would strand it in Plex forever.
                unreachable += 1
                continue
            if path and not await self._shared(request) and not self._delete_files(path):
                continue

            await self._forget_files(request)
            if request.status == YoutubeStatus.AVAILABLE.value:
                request.status = YoutubeStatus.EXPIRED.value
            # One commit per video, so an interruption can't leave deleted
            # files still listed as available.
            await self.session.commit()
            purged += 1
            logger.info("retention cleanup purged %s (%s)", request.title, request.id)

        if unreachable:
            logger.warning(
                "retention cleanup skipped %s videos: their media folder is not visible here",
                unreachable,
            )
        return purged

    async def _kid_windows(self) -> dict[str, int]:
        result = await self.session.execute(
            select(Child.id, Child.video_retention_days).where(
                Child.video_retention_days.is_not(None)
            )
        )
        return {child_id: days for child_id, days in result.all()}

    async def _download_times(self) -> dict[str, datetime]:
        result = await self.session.execute(
            select(YoutubeAsset.youtube_request_id, func.max(YoutubeAsset.created_at))
            .where(YoutubeAsset.asset_type == "video")
            .group_by(YoutubeAsset.youtube_request_id)
        )
        return {request_id: _aware(moment) for request_id, moment in result.all()}

    async def _shared(self, request: YoutubeRequest) -> bool:
        """True while another request (usually a sibling's) needs this file."""
        result = await self.session.execute(
            select(YoutubeRequest.id)
            .where(
                YoutubeRequest.id != request.id,
                YoutubeRequest.local_file_path == request.local_file_path,
                YoutubeRequest.status.in_(_FILE_IN_USE),
            )
            .limit(1)
        )
        return result.scalars().first() is not None

    def _delete_files(self, video: Path) -> bool:
        """Delete the video and its sidecars. False if the video is still there."""
        try:
            video.unlink(missing_ok=True)
        except OSError as err:
            logger.warning("could not delete %s: %s", video, err)
            return False

        for path in video.parent.iterdir():
            if path.name.startswith(video.stem) and _SIDECAR_SUFFIX.fullmatch(
                path.name[len(video.stem) :]
            ):
                try:
                    path.unlink(missing_ok=True)
                except OSError as err:
                    logger.warning("could not delete %s: %s", path, err)
        return True

    async def _forget_files(self, request: YoutubeRequest) -> None:
        result = await self.session.execute(
            select(YoutubeAsset).where(YoutubeAsset.youtube_request_id == request.id)
        )
        for asset in result.scalars().all():
            await self.session.delete(asset)
        request.local_file_path = None
        request.plex_library_path = None
        request.plex_item_id = None
