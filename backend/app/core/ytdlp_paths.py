"""yt-dlp lives in two places: the image's site-packages and, after a
self-update, a shared volume on PYTHONPATH that shadows it. This module has
the pure path/version logic for that and imports nothing from the app so it
can run before anything else does.
"""

from __future__ import annotations

import logging
import re
import shutil
import sysconfig
from pathlib import Path

logger = logging.getLogger(__name__)

_VERSION_RE = re.compile(r"__version__\s*=\s*['\"]([^'\"]+)['\"]")


def parse_version_file(path: Path) -> str | None:
    try:
        match = _VERSION_RE.search(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    return match.group(1) if match else None


def version_key(version: str) -> tuple[int, ...]:
    """yt-dlp versions look like 2026.08.19 or 2026.08.19.232942."""
    parts = []
    for piece in version.split("."):
        digits = re.sub(r"\D", "", piece)
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def is_newer(candidate: str | None, than: str | None) -> bool:
    if not candidate or not than:
        return False
    return version_key(candidate) > version_key(than)


def pkgs_version(pkgs_dir: Path) -> str | None:
    return parse_version_file(pkgs_dir / "yt_dlp" / "version.py")


def image_version() -> str | None:
    purelib = Path(sysconfig.get_paths()["purelib"])
    return parse_version_file(purelib / "yt_dlp" / "version.py")


def loaded_version() -> str | None:
    try:
        from yt_dlp.version import __version__
    except Exception:  # noqa: BLE001
        return None
    return __version__


def reconcile(pkgs_dir: Path) -> str | None:
    """Drop a self-updated copy that is no older than what the image ships.

    After an image upgrade the volume could otherwise pin an *older* yt-dlp
    forever. Returns the version that will be used by this process.
    """
    on_volume = pkgs_version(pkgs_dir)
    bundled = image_version()
    if on_volume and bundled and not is_newer(on_volume, bundled):
        for entry in pkgs_dir.glob("yt_dlp*"):
            shutil.rmtree(entry, ignore_errors=True) if entry.is_dir() else entry.unlink(missing_ok=True)
        logger.info("removed yt-dlp %s from %s: image ships %s", on_volume, pkgs_dir, bundled)
        return bundled
    return on_volume or bundled


def restart_needed(pkgs_dir: Path) -> bool:
    """True when a newer yt-dlp sits on the volume than this process loaded."""
    return is_newer(pkgs_version(pkgs_dir), loaded_version())
