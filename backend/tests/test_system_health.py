"""Health report pieces that don't need live services."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.models.entities import Child, SystemSetting, YoutubeRequest
from app.services import system_health, ytdlp_update


@pytest.fixture
def plex_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("X-Plex-Token") != "good":
            return httpx.Response(401)
        if request.url.path == "/":
            return httpx.Response(200, json={"MediaContainer": {"friendlyName": "Den", "version": "1.41"}})
        if request.url.path == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": [
                {"key": "3", "title": "Greenlight", "type": "movie", "Location": [{"path": "/media/greenlight"}]},
                {"key": "1", "title": "Movies", "type": "movie", "Location": []},
            ]}})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


async def test_plex_libraries_and_auth_error(monkeypatch, plex_transport) -> None:
    real_client = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = plex_transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(system_health.httpx, "AsyncClient", patched)

    info = await system_health.plex_server_info("http://plex:32400/", "good")
    assert info == {"name": "Den", "version": "1.41"}
    libs = await system_health.plex_libraries("http://plex:32400", "good")
    assert [lib["key"] for lib in libs] == ["3", "1"]
    assert libs[0]["paths"] == ["/media/greenlight"]

    with pytest.raises(PermissionError):
        await system_health.plex_libraries("http://plex:32400", "bad")
    assert "token" in system_health._friendly_error(PermissionError("Plex rejected the token"))


async def test_scheduler_check_uses_last_tick(db_session) -> None:
    assert (await system_health.check_scheduler(db_session))["ok"] is False
    db_session.add(SystemSetting(key="scheduler:last_tick", value=datetime.now(UTC).isoformat()))
    await db_session.commit()
    assert (await system_health.check_scheduler(db_session))["ok"] is True
    row = await db_session.get(SystemSetting, "scheduler:last_tick")
    row.value = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    await db_session.commit()
    assert (await system_health.check_scheduler(db_session))["ok"] is False


async def test_activity_summarises_requests(db_session) -> None:
    kid = Child(display_name="Alice")
    db_session.add(kid)
    await db_session.commit()
    db_session.add_all([
        YoutubeRequest(requested_by_child_id=kid.id, youtube_url="a", status="needs_review"),
        YoutubeRequest(requested_by_child_id=kid.id, youtube_url="b", status="available", title="Done"),
        YoutubeRequest(requested_by_child_id=kid.id, youtube_url="c", status="failed", title="Broken",
                       ai_concerns=["download_error:HTTP Error 403: Forbidden"]),
    ])
    await db_session.commit()
    act = await system_health.activity(db_session)
    assert act["pending_review"] == 1
    assert act["available"] == 1
    assert act["failed_7d"] == 1
    assert act["last_failure"]["title"] == "Broken"
    assert act["last_failure"]["error"] == "HTTP Error 403: Forbidden"
    assert act["last_download_at"]


async def test_release_check_respects_opt_out_and_cache(db_session, monkeypatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "update_check", False)
    result = await system_health.latest_release(db_session)
    assert result == {"enabled": False, "running": system_health.__version__}

    monkeypatch.setattr(get_settings(), "update_check", True)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"tag_name": "v9.0.0", "html_url": "https://x/r", "name": "Nine"})

    real_client = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(system_health.httpx, "AsyncClient", patched)
    first = await system_health.latest_release(db_session)
    assert first["latest"] == "9.0.0" and first["update_available"] is True
    second = await system_health.latest_release(db_session)
    assert second["latest"] == "9.0.0"
    assert len(calls) == 1  # cached


async def test_ytdlp_latest_is_cached(db_session, monkeypatch) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json={"info": {"version": "2099.01.01"}})

    real_client = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(ytdlp_update.httpx, "AsyncClient", patched)
    assert await ytdlp_update.latest_version(db_session) == "2099.01.01"
    assert await ytdlp_update.latest_version(db_session) == "2099.01.01"
    assert len(calls) == 1
    status = await ytdlp_update.status(db_session)
    assert status["update_available"] is True
