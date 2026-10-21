"""Greenlight backend."""

import os as _os
from pathlib import Path as _Path

__version__ = "1.1.0"


def _prefer_updated_ytdlp() -> None:
    """Runs on first import, before anything imports yt_dlp: make sure a
    self-updated copy on the shared volume is only used when it is newer
    than the one in the image."""
    pkgs = _Path(_os.environ.get("YTDLP_PKGS_DIR", "/opt/greenlight/pkgs"))
    if not pkgs.is_dir():
        return
    try:
        from app.core.ytdlp_paths import reconcile

        reconcile(pkgs)
    except Exception:  # noqa: BLE001 — never block startup over housekeeping
        pass


_prefer_updated_ytdlp()
