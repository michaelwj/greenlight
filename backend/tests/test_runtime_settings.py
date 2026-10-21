"""App-managed settings layered over .env, and the yt-dlp version logic."""

from pathlib import Path

import pytest

from app.core import ytdlp_paths
from app.core.config import get_settings
from app.services import runtime_settings as rs


async def test_override_applies_and_reverts(db_session, monkeypatch) -> None:
    settings = get_settings()
    baseline = rs.env_baseline().daily_request_limit

    rows = await rs.describe(db_session)
    row = next(r for r in rows if r["key"] == "daily_request_limit")
    assert row["source"] == "env"
    assert row["value"] == baseline

    await rs.set_overrides(db_session, {"daily_request_limit": "7", "auto_approve_entertainment": "on"})
    assert settings.daily_request_limit == 7
    assert settings.auto_approve_entertainment is True

    rows = await rs.describe(db_session)
    row = next(r for r in rows if r["key"] == "daily_request_limit")
    assert row["source"] == "app" and row["value"] == 7 and row["env_value"] == baseline

    await rs.clear_override(db_session, "daily_request_limit")
    assert settings.daily_request_limit == baseline
    await rs.clear_override(db_session, "auto_approve_entertainment")


async def test_validation_is_all_or_nothing(db_session) -> None:
    settings = get_settings()
    before = settings.review_reminder_hours
    with pytest.raises(ValueError, match="confidence threshold"):
        await rs.set_overrides(
            db_session, {"review_reminder_hours": 5, "ai_confidence_threshold": "2"}
        )
    assert settings.review_reminder_hours == before
    assert not await rs.load_overrides(db_session)

    with pytest.raises(ValueError, match="Unknown setting"):
        await rs.set_overrides(db_session, {"database_url": "sqlite://"})
    with pytest.raises(ValueError, match="one of"):
        await rs.set_overrides(db_session, {"ai_provider": "gemini"})


async def test_secrets_are_masked_and_mask_is_ignored_on_save(db_session) -> None:
    settings = get_settings()
    await rs.set_overrides(db_session, {"plex_token": "s3cret"})
    rows = await rs.describe(db_session)
    row = next(r for r in rows if r["key"] == "plex_token")
    assert row["value"] == rs.MASK and row["is_set"] is True
    assert "s3cret" not in str(rows)

    # The UI echoes the mask back for untouched secrets: must not overwrite.
    await rs.set_overrides(db_session, {"plex_token": rs.MASK, "plex_url": "http://plex:32400"})
    assert settings.plex_token == "s3cret"
    assert settings.plex_url == "http://plex:32400"
    await rs.clear_override(db_session, "plex_token")
    await rs.clear_override(db_session, "plex_url")


def test_ytdlp_version_compare() -> None:
    assert ytdlp_paths.is_newer("2026.09.01", "2026.08.19")
    assert ytdlp_paths.is_newer("2026.08.19.232942", "2026.08.19")
    assert not ytdlp_paths.is_newer("2026.08.19", "2026.08.19")
    assert not ytdlp_paths.is_newer(None, "2026.08.19")
    assert ytdlp_paths.version_key("1.1.0") < ytdlp_paths.version_key("1.2.0")


def test_reconcile_drops_volume_copy_that_is_not_newer(tmp_path, monkeypatch) -> None:
    pkg = tmp_path / "yt_dlp"
    pkg.mkdir()
    (pkg / "version.py").write_text("__version__ = '2026.01.01'\n")
    (tmp_path / "yt_dlp-2026.1.1.dist-info").mkdir()

    monkeypatch.setattr(ytdlp_paths, "image_version", lambda: "2026.05.05")
    assert ytdlp_paths.reconcile(tmp_path) == "2026.05.05"
    assert not pkg.exists()
    assert not (tmp_path / "yt_dlp-2026.1.1.dist-info").exists()

    # A genuinely newer copy on the volume is kept.
    pkg.mkdir()
    (pkg / "version.py").write_text("__version__ = '2026.12.12'\n")
    assert ytdlp_paths.reconcile(tmp_path) == "2026.12.12"
    assert pkg.exists()


def test_restart_needed_only_when_volume_is_newer(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ytdlp_paths, "loaded_version", lambda: "2026.08.19")
    assert not ytdlp_paths.restart_needed(Path(tmp_path))  # nothing on the volume
    pkg = tmp_path / "yt_dlp"
    pkg.mkdir()
    (pkg / "version.py").write_text("__version__ = '2026.08.19'\n")
    assert not ytdlp_paths.restart_needed(tmp_path)
    (pkg / "version.py").write_text("__version__ = '2026.10.01'\n")
    assert ytdlp_paths.restart_needed(tmp_path)
