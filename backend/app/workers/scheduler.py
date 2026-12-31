"""Periodic task loop: subscription polling, retention cleanup, weekly digest.

Run as a dedicated compose service: python -m app.workers.scheduler

Last-run bookkeeping is stored in the system_settings table so restarts don't
re-run everything immediately.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.models.entities import SystemSetting
from app.services.runtime_settings import apply_overrides

logger = logging.getLogger(__name__)

TICK_SECONDS = 300
RETENTION_INTERVAL_HOURS = 1


async def _get_last_run(session: AsyncSession, key: str) -> datetime | None:
    setting = await session.get(SystemSetting, key)
    if not setting or not setting.value:
        return None
    try:
        return datetime.fromisoformat(setting.value)
    except ValueError:
        return None


async def _set_last_run(session: AsyncSession, key: str, moment: datetime) -> None:
    setting = await session.get(SystemSetting, key)
    if setting:
        setting.value = moment.isoformat()
    else:
        session.add(SystemSetting(key=key, value=moment.isoformat()))
    await session.commit()


def interval_due(last_run: datetime | None, hours: int, now: datetime) -> bool:
    if last_run is None:
        return True
    return now - last_run >= timedelta(hours=hours)


def weekly_due(last_run: datetime | None, weekday: int, hour_utc: int, now: datetime) -> bool:
    """Due once per week, on/after the configured weekday+hour."""
    if now.weekday() != weekday or now.hour < hour_utc:
        return False
    return last_run is None or now - last_run >= timedelta(days=6)


async def poll_subscriptions_task(session: AsyncSession) -> None:
    from app.services.subscriptions import SubscriptionService

    ingested = await SubscriptionService(session).poll_all()
    if ingested:
        logger.info("subscription poll ingested %s new videos", ingested)


async def retention_cleanup_task(session: AsyncSession) -> None:
    from app.services.cleanup import RetentionCleanupService

    removed = await RetentionCleanupService(session).run()
    if removed:
        logger.info("retention cleanup purged %s videos", removed)
        # Plex only drops deleted files from the library when it rescans.
        from app.workers.jobs import _refresh_plex_if_configured

        await _refresh_plex_if_configured(get_settings())


async def review_reminder_task(session: AsyncSession, now: datetime, hours: int) -> bool:
    """One push summarising everything that has waited longer than `hours`.
    Returns True when a reminder was sent (so the caller records the time)."""
    from sqlalchemy import func, select

    from app.models.entities import YoutubeRequest, YoutubeStatus
    from app.services.notifications import NotificationService

    cutoff = now - timedelta(hours=hours)
    result = await session.execute(
        select(func.count(), func.min(YoutubeRequest.created_at)).where(
            YoutubeRequest.status == YoutubeStatus.NEEDS_REVIEW.value,
            YoutubeRequest.created_at <= cutoff,
        )
    )
    count, oldest = result.one()
    if not count:
        return False
    if oldest is not None and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    oldest_hours = int((now - oldest).total_seconds() // 3600) if oldest else hours
    await NotificationService(session).send_review_reminder(int(count), max(oldest_hours, hours))
    logger.info("review reminder sent: %s waiting, oldest %sh", count, oldest_hours)
    return True


async def ytdlp_update_task(session: AsyncSession) -> None:
    """Daily: if PyPI has a newer yt-dlp and auto-update is on, install it and
    nudge the worker. This process restarts itself at the next tick."""
    from app.core.ytdlp_paths import is_newer
    from app.services import ytdlp_update

    settings = get_settings()
    latest = await ytdlp_update.latest_version(session, force=True)
    current = ytdlp_update.current_version()
    if settings.ytdlp_auto_update and is_newer(latest, current):
        logger.info("yt-dlp %s available (have %s); updating", latest, current)
        result = await ytdlp_update.run_update(session, latest)
        if result.get("ok"):
            ytdlp_update.request_restarts()


async def weekly_digest_task(session: AsyncSession) -> None:
    from app.services.digest import WeeklyDigestService

    await WeeklyDigestService(session).run()


async def run_tick(now: datetime | None = None) -> None:
    settings = get_settings()
    now = now or datetime.now(UTC)

    async with SessionLocal() as session:
        await apply_overrides(session)
        await _set_last_run(session, "scheduler:last_tick", now)

        if interval_due(
            await _get_last_run(session, "last_subscription_poll"),
            settings.subscription_poll_hours,
            now,
        ):
            await poll_subscriptions_task(session)
            await _set_last_run(session, "last_subscription_poll", now)

        if interval_due(await _get_last_run(session, "last_retention_cleanup"), RETENTION_INTERVAL_HOURS, now):
            await retention_cleanup_task(session)
            await _set_last_run(session, "last_retention_cleanup", now)

        if interval_due(await _get_last_run(session, "last_ytdlp_check"), 24, now):
            await ytdlp_update_task(session)
            await _set_last_run(session, "last_ytdlp_check", now)

        # Greenlight release check is cached a day inside latest_release().
        from app.services.system_health import latest_release

        await latest_release(session)

        reminder_hours = settings.review_reminder_hours
        if reminder_hours > 0 and interval_due(
            await _get_last_run(session, "last_review_reminder"), reminder_hours, now
        ):
            if await review_reminder_task(session, now, reminder_hours):
                await _set_last_run(session, "last_review_reminder", now)

        if weekly_due(
            await _get_last_run(session, "last_weekly_digest"),
            settings.digest_weekday,
            settings.digest_hour_utc,
            now,
        ):
            await weekly_digest_task(session)
            await _set_last_run(session, "last_weekly_digest", now)


async def wait_for_migrations() -> None:
    """Block until the api service has applied migrations (fresh-stack boot race)."""
    from sqlalchemy import text

    while True:
        try:
            async with SessionLocal() as session:
                await session.execute(text("SELECT 1 FROM system_settings LIMIT 1"))
            return
        except Exception:  # noqa: BLE001
            logger.info("waiting for database migrations...")
            await asyncio.sleep(5)


async def main() -> None:
    configure_logging()
    logger.info("scheduler started, tick every %ss", TICK_SECONDS)
    await wait_for_migrations()
    from pathlib import Path

    from app.core.ytdlp_paths import restart_needed

    while True:
        try:
            await run_tick()
        except Exception:  # noqa: BLE001
            logger.exception("scheduler tick failed")
        if restart_needed(Path(get_settings().ytdlp_pkgs_dir)):
            logger.info("newer yt-dlp on disk; restarting scheduler")
            return
        await asyncio.sleep(TICK_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
