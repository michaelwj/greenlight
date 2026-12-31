from datetime import UTC, datetime, timedelta

import pytest

from app.api.youtube_requests import list_youtube_request_history
from app.core.config import get_settings
from app.models.entities import Child, YoutubeAsset, YoutubeRequest
from app.services.cleanup import RetentionCleanupService
from app.workers.scheduler import interval_due, retention_cleanup_task, weekly_due

NOW = datetime.now(UTC)


@pytest.fixture
def windows(monkeypatch):
    def _set(everything: int, entertainment: int) -> None:
        settings = get_settings()
        monkeypatch.setattr(settings, "video_retention_days", everything)
        monkeypatch.setattr(settings, "entertainment_retention_days", entertainment)

    return _set


async def _video(session, path, *, days_old, bucket="educational", status="available", asset_age=None):
    """A request whose video sits at `path`, decided `days_old` days ago."""
    child = Child(display_name="Kid")
    session.add(child)
    await session.commit()
    path.write_bytes(b"video")
    moment = NOW - timedelta(days=days_old)
    request = YoutubeRequest(
        requested_by_child_id=child.id,
        youtube_url=f"https://youtube.com/watch?v={path.stem}",
        video_id=path.stem[:50],
        title=path.stem,
        status=status,
        allowance_bucket=bucket,
        created_at=moment,
        decided_at=moment,
        local_file_path=str(path),
        plex_library_path=str(path),
        minutes_charged=7,
    )
    session.add(request)
    await session.commit()
    session.add(
        YoutubeAsset(
            youtube_request_id=request.id,
            asset_type="video",
            file_path=str(path),
            created_at=NOW - timedelta(days=days_old if asset_age is None else asset_age),
        )
    )
    await session.commit()
    return request


async def test_entertainment_window_leaves_educational_alone(db_session, tmp_path, windows) -> None:
    windows(0, 30)
    old = await _video(db_session, tmp_path / "old.mp4", days_old=60, bucket="entertainment")
    fresh = await _video(db_session, tmp_path / "fresh.mp4", days_old=2, bucket="entertainment")
    edu = await _video(db_session, tmp_path / "edu.mp4", days_old=200)

    assert await RetentionCleanupService(db_session).run() == 1

    assert (old.status, fresh.status, edu.status) == ("expired", "available", "available")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["edu.mp4", "fresh.mp4"]


async def test_video_window_purges_every_category(db_session, tmp_path, windows) -> None:
    windows(3, 30)
    edu = await _video(db_session, tmp_path / "edu.mp4", days_old=4)
    fun = await _video(db_session, tmp_path / "fun.mp4", days_old=4, bucket="entertainment")
    fresh = await _video(db_session, tmp_path / "fresh.mp4", days_old=2)

    assert await RetentionCleanupService(db_session).run() == 2

    assert (edu.status, fun.status, fresh.status) == ("expired", "expired", "available")
    assert [p.name for p in tmp_path.iterdir()] == ["fresh.mp4"]
    # The row keeps its history (and budget charge) but no longer points at a file.
    assert edu.title == "edu" and edu.minutes_charged == 7
    assert edu.local_file_path is None and edu.plex_library_path is None
    assert await RetentionCleanupService(db_session).run() == 0


async def test_shorter_entertainment_window_wins(db_session, tmp_path, windows) -> None:
    windows(10, 3)
    fun = await _video(db_session, tmp_path / "fun.mp4", days_old=5, bucket="entertainment")
    edu = await _video(db_session, tmp_path / "edu.mp4", days_old=5)
    assert await RetentionCleanupService(db_session).run() == 1
    assert (fun.status, edu.status) == ("expired", "available")


async def test_purge_deletes_sidecars_but_not_lookalikes(db_session, tmp_path, windows) -> None:
    windows(3, 0)
    await _video(db_session, tmp_path / "Mr.mp4", days_old=4)
    sidecars = ["Mr.metadata.json", "Mr.transcript.txt", "Mr.en.vtt", "Mr.en-orig.vtt", "Mr.live_chat.json"]
    sidecars.append("Mr.webp")
    others = ["Mr._Bean.mp4", "Mr._Bean.en.vtt", "Mr.Bean.mp4", "Mr_2.metadata.json"]
    for name in sidecars + others:
        (tmp_path / name).write_text("x")

    assert await RetentionCleanupService(db_session).run() == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(others)


async def test_shared_file_survives_until_last_request_expires(db_session, tmp_path, windows) -> None:
    windows(3, 0)
    path = tmp_path / "shared.mp4"
    first = await _video(db_session, path, days_old=4)
    second = await _video(db_session, path, days_old=1)

    assert await RetentionCleanupService(db_session).run() == 1
    assert (first.status, second.status) == ("expired", "available")
    assert path.exists()

    windows(1, 0)
    assert await RetentionCleanupService(db_session).run() == 1
    assert second.status == "expired"
    assert not path.exists()


@pytest.mark.parametrize(
    ("household", "own", "bucket", "status"),
    [
        (3, None, "educational", "expired"),
        (3, 10, "educational", "available"),
        (3, 0, "entertainment", "available"),  # 0 also overrides the entertainment window
        (0, 2, "educational", "expired"),
    ],
)
async def test_a_kids_own_window_replaces_the_household_one(
    db_session, tmp_path, windows, household, own, bucket, status
) -> None:
    windows(household, 4)
    request = await _video(db_session, tmp_path / "v.mp4", days_old=5, bucket=bucket)
    child = await db_session.get(Child, request.requested_by_child_id)
    child.video_retention_days = own
    await db_session.commit()
    await RetentionCleanupService(db_session).run()
    assert request.status == status


async def test_redownload_restarts_the_clock(db_session, tmp_path, windows) -> None:
    windows(3, 0)
    request = await _video(db_session, tmp_path / "again.mp4", days_old=40, asset_age=1)
    assert await RetentionCleanupService(db_session).run() == 0
    assert request.status == "available"


@pytest.mark.parametrize("status", ["removed", "rejected", "failed"])
async def test_leftover_files_are_purged_without_changing_status(
    db_session, tmp_path, windows, status
) -> None:
    windows(3, 0)
    path = tmp_path / "leftover.mp4"
    request = await _video(db_session, path, days_old=10, status=status)
    assert await RetentionCleanupService(db_session).run() == 1
    assert not path.exists()
    assert request.status == status and request.local_file_path is None


async def test_unmounted_media_folder_changes_nothing(db_session, tmp_path, windows) -> None:
    windows(3, 0)
    request = await _video(db_session, tmp_path / "v.mp4", days_old=10)
    request.local_file_path = "/not/mounted/here/v.mp4"
    await db_session.commit()
    assert await RetentionCleanupService(db_session).run() == 0
    assert request.status == "available"


async def test_undeletable_file_stays_available(db_session, tmp_path, windows, monkeypatch) -> None:
    windows(3, 0)
    request = await _video(db_session, tmp_path / "v.mp4", days_old=10)

    def refuse(self, missing_ok=False):
        raise PermissionError("read-only")

    monkeypatch.setattr(type(tmp_path), "unlink", refuse)
    assert await RetentionCleanupService(db_session).run() == 0
    assert request.status == "available"


async def test_cleanup_disabled_with_zero_windows(db_session, tmp_path, windows) -> None:
    windows(0, 0)
    await _video(db_session, tmp_path / "v.mp4", days_old=900, bucket="entertainment")
    assert await RetentionCleanupService(db_session).run() == 0


async def test_expired_videos_stay_in_parent_history(db_session, tmp_path) -> None:
    await _video(db_session, tmp_path / "gone.mp4", days_old=5, status="expired")
    await _video(db_session, tmp_path / "removed.mp4", days_old=5, status="removed")

    async def titles(status):
        items = await list_youtube_request_history(
            limit=100, days=30, child_id=None, status=status, _=None, db=db_session
        )
        return [item.title for item in items]

    assert await titles(None) == ["gone"]
    assert await titles("expired") == ["gone"]


async def test_expired_video_can_be_redownloaded(db_session, tmp_path, monkeypatch) -> None:
    from app.api import youtube_requests

    queued = []
    monkeypatch.setattr(
        youtube_requests, "enqueue_download", lambda request_id, **kw: queued.append((request_id, kw))
    )
    request = await _video(db_session, tmp_path / "gone.mp4", days_old=5, status="expired")
    result = await youtube_requests.retry_youtube_download(request.id, _=None, db=db_session)
    assert result.status == "approved"
    assert queued == [(request.id, {"force": True})]


@pytest.mark.parametrize("purged", [0, 2])
async def test_plex_rescans_only_after_a_purge(monkeypatch, purged) -> None:
    from app.workers import jobs

    refreshes = []

    async def run(self):
        return purged

    async def refresh(settings):
        refreshes.append(settings)

    monkeypatch.setattr(RetentionCleanupService, "run", run)
    monkeypatch.setattr(jobs, "_refresh_plex_if_configured", refresh)
    await retention_cleanup_task(None)
    assert len(refreshes) == (1 if purged else 0)


def test_interval_due() -> None:
    now = datetime(2026, 7, 13, 12, 0, tzinfo=UTC)
    assert interval_due(None, 6, now) is True
    assert interval_due(now - timedelta(hours=7), 6, now) is True
    assert interval_due(now - timedelta(hours=5), 6, now) is False


def test_weekly_due() -> None:
    sunday_evening = datetime(2026, 7, 12, 19, 0, tzinfo=UTC)  # Sunday, weekday=6
    monday = datetime(2026, 7, 13, 19, 0, tzinfo=UTC)

    assert weekly_due(None, 6, 18, sunday_evening) is True
    assert weekly_due(sunday_evening - timedelta(days=7), 6, 18, sunday_evening) is True
    assert weekly_due(sunday_evening - timedelta(hours=1), 6, 18, sunday_evening) is False
    assert weekly_due(None, 6, 18, monday) is False
    assert weekly_due(None, 6, 20, sunday_evening) is False
