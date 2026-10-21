"""Keep yt-dlp current: check PyPI, pip-install into the shared volume, and
nudge each process to restart so the new code is actually loaded."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.ytdlp_paths import is_newer, loaded_version, pkgs_version, restart_needed
from app.models.entities import SystemSetting

logger = logging.getLogger(__name__)

LATEST_KEY = "ytdlp:latest"
LAST_UPDATE_KEY = "ytdlp:last_update"
LATEST_TTL = timedelta(hours=6)
PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"


async def _get_json(session: AsyncSession, key: str) -> dict[str, Any] | None:
    row = await session.get(SystemSetting, key)
    if not row or not row.value:
        return None
    try:
        return json.loads(row.value)
    except json.JSONDecodeError:
        return None


async def _set_json(session: AsyncSession, key: str, value: dict[str, Any]) -> None:
    row = await session.get(SystemSetting, key)
    if row:
        row.value = json.dumps(value)
    else:
        session.add(SystemSetting(key=key, value=json.dumps(value)))
    await session.commit()


async def latest_version(session: AsyncSession, force: bool = False) -> str | None:
    """Newest yt-dlp on PyPI, cached for a few hours."""
    cached = await _get_json(session, LATEST_KEY)
    if cached and not force:
        checked = datetime.fromisoformat(cached["checked_at"])
        if datetime.now(UTC) - checked < LATEST_TTL:
            return cached.get("version")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(PYPI_URL)
            response.raise_for_status()
            version = response.json()["info"]["version"]
    except Exception as err:  # noqa: BLE001
        logger.warning("yt-dlp version check failed: %s", err)
        return cached.get("version") if cached else None
    await _set_json(session, LATEST_KEY, {"version": version, "checked_at": datetime.now(UTC).isoformat()})
    return version


def current_version() -> str | None:
    settings = get_settings()
    return pkgs_version(Path(settings.ytdlp_pkgs_dir)) or loaded_version()


async def status(session: AsyncSession) -> dict[str, Any]:
    settings = get_settings()
    latest = await latest_version(session)
    current = current_version()
    return {
        "loaded": loaded_version(),
        "current": current,
        "latest": latest,
        "update_available": is_newer(latest, current),
        "restart_pending": restart_needed(Path(settings.ytdlp_pkgs_dir)),
        "auto_update": settings.ytdlp_auto_update,
        "pkgs_dir": settings.ytdlp_pkgs_dir,
        "writable": _writable(Path(settings.ytdlp_pkgs_dir)),
        "last_update": await _get_json(session, LAST_UPDATE_KEY),
    }


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok")
        probe.unlink()
        return True
    except OSError:
        return False


def _pip_install(pkgs_dir: Path, version: str | None) -> tuple[bool, str]:
    import subprocess

    spec = f"yt-dlp=={version}" if version else "yt-dlp"
    command = [
        sys.executable, "-m", "pip", "install", "--upgrade", "--no-deps",
        "--disable-pip-version-check", "--target", str(pkgs_dir), spec,
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return False, "pip timed out after 300s"
    output = (completed.stdout + "\n" + completed.stderr).strip()
    return completed.returncode == 0, output[-2000:]


async def run_update(session: AsyncSession, version: str | None = None) -> dict[str, Any]:
    """pip-install yt-dlp into the shared volume and record the outcome.

    The new code is picked up when each process restarts (see
    `request_restarts`); nothing here restarts anything by itself.
    """
    settings = get_settings()
    pkgs_dir = Path(settings.ytdlp_pkgs_dir)
    target = version or await latest_version(session, force=True)
    if not _writable(pkgs_dir):
        result = {"ok": False, "error": f"{pkgs_dir} is not writable", "at": datetime.now(UTC).isoformat()}
        await _set_json(session, LAST_UPDATE_KEY, result)
        return result

    ok, output = await asyncio.to_thread(_pip_install, pkgs_dir, target)
    installed = pkgs_version(pkgs_dir)
    result = {
        "ok": ok and bool(installed),
        "version": installed,
        "requested": target,
        "at": datetime.now(UTC).isoformat(),
        "output_tail": output[-600:],
    }
    if not result["ok"]:
        result["error"] = output[-600:] or "pip reported no output"
    await _set_json(session, LAST_UPDATE_KEY, result)
    logger.info("yt-dlp update %s: %s", "succeeded" if result["ok"] else "failed", installed or output[-200:])
    return result


def request_restarts() -> None:
    """Ask the download worker to restart once it is idle. The API and the
    scheduler notice the newer version on disk themselves."""
    try:
        from app.workers.queue import get_default_queue

        get_default_queue().enqueue("app.workers.jobs.restart_worker_if_stale", job_timeout=60)
    except Exception as err:  # noqa: BLE001
        logger.warning("could not enqueue worker restart: %s", err)
