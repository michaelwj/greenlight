"""One place that answers "is it working?" for the Settings → System panel."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.core.config import get_settings
from app.core.ytdlp_paths import is_newer
from app.models.entities import SystemSetting, YoutubeRequest, YoutubeStatus
from app.services import ytdlp_update

logger = logging.getLogger(__name__)

STARTED_AT = time.time()
RELEASE_KEY = "update:latest_release"
RELEASE_TTL = timedelta(hours=24)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


async def check_database(session: AsyncSession) -> dict[str, Any]:
    try:
        await session.execute(text("SELECT 1"))
        return {"ok": True}
    except Exception as err:  # noqa: BLE001
        return {"ok": False, "error": str(err)[:200]}


def _check_redis_sync(redis_url: str) -> dict[str, Any]:
    from redis import Redis
    from rq import Queue, Worker
    from rq.registry import FailedJobRegistry, StartedJobRegistry

    conn = Redis.from_url(redis_url, socket_connect_timeout=3)
    try:
        conn.ping()
        queue = Queue("default", connection=conn)
        workers = Worker.all(connection=conn)
        heartbeats = [w.last_heartbeat for w in workers if w.last_heartbeat]
        latest = max(heartbeats) if heartbeats else None
        stale = latest is None or (datetime.now(UTC) - latest.replace(tzinfo=UTC)) > timedelta(minutes=5)
        return {
            "ok": True,
            "queued": queue.count,
            "running": StartedJobRegistry(queue=queue).count,
            "failed_jobs": FailedJobRegistry(queue=queue).count,
            "worker": {
                "ok": bool(workers) and not stale,
                "count": len(workers),
                "last_heartbeat": _iso(latest),
                "states": [w.get_state() for w in workers],
            },
        }
    except Exception as err:  # noqa: BLE001
        return {"ok": False, "error": str(err)[:200], "worker": {"ok": False, "count": 0}}
    finally:
        conn.close()


async def check_redis() -> dict[str, Any]:
    return await asyncio.to_thread(_check_redis_sync, get_settings().redis_url)


async def check_scheduler(session: AsyncSession) -> dict[str, Any]:
    row = await session.get(SystemSetting, "scheduler:last_tick")
    if not row or not row.value:
        return {"ok": False, "last_tick": None, "error": "never ticked"}
    try:
        last = datetime.fromisoformat(row.value)
    except ValueError:
        return {"ok": False, "last_tick": row.value}
    age = datetime.now(UTC) - (last if last.tzinfo else last.replace(tzinfo=UTC))
    return {"ok": age < timedelta(minutes=15), "last_tick": _iso(last)}


async def plex_server_info(url: str, token: str) -> dict[str, Any]:
    base = url.rstrip("/")
    async with httpx.AsyncClient(timeout=6.0, headers={"Accept": "application/json"}) as client:
        response = await client.get(f"{base}/", params={"X-Plex-Token": token})
        if response.status_code == 401:
            raise PermissionError("Plex rejected the token")
        response.raise_for_status()
        container = response.json().get("MediaContainer") or {}
        return {"name": container.get("friendlyName"), "version": container.get("version")}


async def plex_libraries(url: str, token: str) -> list[dict[str, Any]]:
    base = url.rstrip("/")
    async with httpx.AsyncClient(timeout=8.0, headers={"Accept": "application/json"}) as client:
        response = await client.get(f"{base}/library/sections", params={"X-Plex-Token": token})
        if response.status_code == 401:
            raise PermissionError("Plex rejected the token")
        response.raise_for_status()
        directories = (response.json().get("MediaContainer") or {}).get("Directory") or []
    return [
        {
            "key": str(d.get("key")),
            "title": d.get("title"),
            "type": d.get("type"),
            "paths": [loc.get("path") for loc in d.get("Location") or [] if loc.get("path")],
        }
        for d in directories
    ]


async def check_plex() -> dict[str, Any]:
    settings = get_settings()
    configured = bool(settings.plex_url and settings.plex_token and settings.plex_library_section_id)
    if not (settings.plex_url and settings.plex_token):
        return {"configured": False, "ok": None}
    try:
        info = await plex_server_info(settings.plex_url, settings.plex_token)
        libraries = await plex_libraries(settings.plex_url, settings.plex_token)
        library = next((lib for lib in libraries if lib["key"] == str(settings.plex_library_section_id)), None)
        return {
            "configured": configured,
            "ok": True,
            **info,
            "library": library,
            "library_missing": configured and library is None,
        }
    except Exception as err:  # noqa: BLE001
        return {"configured": configured, "ok": False, "error": _friendly_error(err)}


def _friendly_error(err: Exception) -> str:
    if isinstance(err, PermissionError):
        return str(err)
    if isinstance(err, httpx.ConnectError):
        return "Could not connect — is the URL reachable from the Greenlight container?"
    if isinstance(err, httpx.TimeoutException):
        return "Timed out talking to Plex"
    return str(err)[:200]


def check_disk() -> dict[str, Any]:
    settings = get_settings()
    path = Path(settings.plex_media_root)
    try:
        usage = shutil.disk_usage(path if path.exists() else path.parent)
        return {
            "ok": usage.free > 2 * 1024**3,
            "path": str(path),
            "free_gb": round(usage.free / 1024**3, 1),
            "total_gb": round(usage.total / 1024**3, 1),
        }
    except OSError as err:
        return {"ok": False, "path": str(path), "error": str(err)[:200]}


def ai_summary() -> dict[str, Any]:
    settings = get_settings()
    from app.youtube.classifier import AIClassifier

    return {
        "provider": settings.ai_provider,
        "model": settings.ai_model,
        "enabled": AIClassifier().enabled,
    }


async def activity(session: AsyncSession) -> dict[str, Any]:
    week_ago = datetime.now(UTC) - timedelta(days=7)
    counts = dict(
        (
            await session.execute(
                select(YoutubeRequest.status, func.count()).group_by(YoutubeRequest.status)
            )
        ).all()
    )
    failed_7d = await session.scalar(
        select(func.count()).select_from(YoutubeRequest).where(
            YoutubeRequest.status == YoutubeStatus.FAILED.value,
            YoutubeRequest.updated_at >= week_ago,
        )
    )
    last_download = await session.scalar(
        select(func.max(YoutubeRequest.updated_at)).where(
            YoutubeRequest.status == YoutubeStatus.AVAILABLE.value
        )
    )
    last_failed = (
        await session.execute(
            select(YoutubeRequest)
            .where(YoutubeRequest.status == YoutubeStatus.FAILED.value)
            .order_by(YoutubeRequest.updated_at.desc())
            .limit(1)
        )
    ).scalars().first()
    failure = None
    if last_failed:
        errors = [c for c in (last_failed.ai_concerns or []) if str(c).startswith(("download_error", "analysis_error"))]
        failure = {
            "title": last_failed.title or last_failed.youtube_url,
            "at": _iso(last_failed.updated_at),
            "error": (errors[-1].split(":", 1)[1] if errors else last_failed.denial_reason or "")[:300],
        }
    return {
        "pending_review": counts.get(YoutubeStatus.NEEDS_REVIEW.value, 0),
        "downloading": counts.get(YoutubeStatus.DOWNLOADING.value, 0)
        + counts.get(YoutubeStatus.APPROVED.value, 0),
        "available": counts.get(YoutubeStatus.AVAILABLE.value, 0),
        "failed_7d": int(failed_7d or 0),
        "last_download_at": _iso(last_download),
        "last_failure": failure,
    }


async def latest_release(session: AsyncSession, force: bool = False) -> dict[str, Any]:
    """Newest Greenlight release on GitHub, cached a day. Honors UPDATE_CHECK."""
    settings = get_settings()
    cached_row = await session.get(SystemSetting, RELEASE_KEY)
    cached = json.loads(cached_row.value) if cached_row and cached_row.value else None
    if not settings.update_check:
        return {"enabled": False, "running": __version__}
    if cached and not force:
        checked = datetime.fromisoformat(cached["checked_at"])
        if datetime.now(UTC) - checked < RELEASE_TTL:
            return {**cached, "enabled": True, "running": __version__}
    result: dict[str, Any] = {"checked_at": datetime.now(UTC).isoformat()}
    try:
        async with httpx.AsyncClient(timeout=8.0, headers={"Accept": "application/vnd.github+json"}) as client:
            response = await client.get(f"https://api.github.com/repos/{settings.github_repo}/releases/latest")
            if response.status_code == 404:
                result.update({"latest": None, "url": None})
            else:
                response.raise_for_status()
                data = response.json()
                tag = str(data.get("tag_name") or "").lstrip("v")
                result.update({"latest": tag or None, "url": data.get("html_url"), "name": data.get("name")})
    except Exception as err:  # noqa: BLE001
        logger.warning("release check failed: %s", err)
        if cached:
            return {**cached, "enabled": True, "running": __version__}
        result.update({"latest": None, "error": str(err)[:200]})
    result["update_available"] = is_newer(result.get("latest"), __version__)
    if cached_row:
        cached_row.value = json.dumps(result)
    else:
        session.add(SystemSetting(key=RELEASE_KEY, value=json.dumps(result)))
    await session.commit()
    return {**result, "enabled": True, "running": __version__}


async def report(session: AsyncSession) -> dict[str, Any]:
    # Network checks run together; the DB-backed ones take turns, since one
    # AsyncSession must not be used concurrently.
    redis, plex = await asyncio.gather(check_redis(), check_plex())
    database = await check_database(session)
    scheduler = await check_scheduler(session)
    act = await activity(session)
    ytdlp = await ytdlp_update.status(session)
    release = await latest_release(session)
    return {
        "version": __version__,
        "uptime_seconds": int(time.time() - STARTED_AT),
        "checks": {
            "database": database,
            "redis": redis,
            "scheduler": scheduler,
            "plex": plex,
            "disk": check_disk(),
            "ai": ai_summary(),
            "ytdlp": ytdlp,
        },
        "activity": act,
        "release": release,
    }
