import asyncio
import logging
import os
import signal
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.ytdlp_paths import restart_needed
from app.db.session import SessionLocal
from app.services.runtime_settings import apply_overrides

configure_logging()
settings = get_settings()

@asynccontextmanager
async def lifespan(_: FastAPI):
    # Apply app-managed settings before the first request, then keep an eye
    # out for a self-updated yt-dlp: when a newer one lands on the shared
    # volume, exit cleanly so the container restarts on the new code.
    try:
        async with SessionLocal() as session:
            await apply_overrides(session)
    except Exception:  # noqa: BLE001 — migrations may still be running
        pass
    watcher = asyncio.create_task(_watch_for_ytdlp_restart())
    yield
    watcher.cancel()


app = FastAPI(title=settings.app_name, version=__version__, lifespan=lifespan)
app.include_router(api_router)


async def _watch_for_ytdlp_restart() -> None:
    while True:
        await asyncio.sleep(60)
        try:
            if restart_needed(Path(get_settings().ytdlp_pkgs_dir)):
                logging.getLogger(__name__).info("newer yt-dlp on disk; restarting api")
                os.kill(os.getpid(), signal.SIGTERM)
                return
        except Exception:  # noqa: BLE001
            pass


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/kid/")


class RevalidatedStaticFiles(StaticFiles):
    """Make browsers check for a newer file on every load (a cheap 304 when
    nothing changed). Without this they guess a lifetime from the file's age
    and can keep running an old app for days after an upgrade."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _mount_static(route: str, directory: str, name: str) -> None:
    path = Path(directory)
    if path.is_dir():
        app.mount(route, RevalidatedStaticFiles(directory=str(path), html=True), name=name)


_mount_static("/kid", settings.kid_web_dir, "kid-web")
_mount_static("/parent", settings.parent_web_dir, "parent-web")
