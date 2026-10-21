"""Settings, health and setup helpers for the parent app's Settings tab."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_admin, require_parent_auth
from app.core.config import get_settings
from app.db.session import get_db
from app.models.entities import ParentUser
from app.services import runtime_settings, system_health, ytdlp_update
from app.services.audit import write_audit_log

router = APIRouter(prefix="/api", tags=["system"])


class SettingsUpdate(BaseModel):
    values: dict[str, Any]


class AITestPayload(BaseModel):
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    command: str | None = None


# ---------- runtime settings ----------


@router.get("/settings")
async def get_runtime_settings(
    _: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await runtime_settings.describe(db)


@router.put("/settings")
async def put_runtime_settings(
    payload: SettingsUpdate,
    parent: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    try:
        await runtime_settings.set_overrides(db, payload.values)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from None
    await write_audit_log(
        db,
        actor_type="parent",
        actor_id=parent.id,
        action="settings_changed",
        target_type="settings",
        metadata_json={"keys": sorted(payload.values)},
    )
    await db.commit()
    return await runtime_settings.describe(db)


@router.delete("/settings/{key}")
async def reset_runtime_setting(
    key: str,
    _: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    try:
        await runtime_settings.clear_override(db, key)
    except ValueError as err:
        raise HTTPException(status_code=404, detail=str(err)) from None
    return await runtime_settings.describe(db)


# ---------- plex setup ----------


@router.get("/plex/libraries")
async def list_plex_libraries(
    url: str | None = Query(default=None),
    token: str | None = Query(default=None),
    _: ParentUser = Depends(require_admin),
) -> dict[str, Any]:
    """Libraries on a Plex server, for the picker. Pass url/token to test
    values before saving them; otherwise the saved ones are used."""
    settings = get_settings()
    url = (url or settings.plex_url or "").strip()
    token = settings.plex_token if (not token or token == runtime_settings.MASK) else token.strip()
    if not url or not token:
        raise HTTPException(status_code=422, detail="Plex URL and token are required")
    try:
        info = await system_health.plex_server_info(url, token)
        libraries = await system_health.plex_libraries(url, token)
    except Exception as err:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=system_health._friendly_error(err)) from None
    return {**info, "libraries": libraries, "media_root": settings.plex_media_root}


# ---------- ai setup ----------

_SAMPLE_METADATA = {
    "title": "Fractions explained with pizza — 5th grade math",
    "channel": "Mr. Hale Teaches",
    "description": "We cut up pizzas to understand numerators and denominators.",
    "duration": 540,
    "categories": ["Education"],
    "tags": ["math", "fractions", "elementary"],
}
_SAMPLE_TRANSCRIPT = (
    "Today we're going to learn about fractions. Imagine a pizza cut into eight equal "
    "slices. If you eat three slices, you've eaten three eighths of the pizza..."
)


@router.post("/ai/test")
async def test_ai_provider(
    payload: AITestPayload,
    _: ParentUser = Depends(require_admin),
) -> dict[str, Any]:
    """Screen a tiny canned sample with the given (or saved) provider settings
    and report what came back. Nothing is stored."""
    from app.youtube.classifier import AIClassifier

    settings = get_settings()
    provider = payload.provider or settings.ai_provider
    updates: dict[str, Any] = {"ai_provider": provider}
    if payload.model:
        updates["ai_model"] = payload.model
    if payload.base_url:
        updates["ai_base_url"] = payload.base_url
    if payload.command:
        updates["ai_command"] = payload.command
    key = payload.api_key if payload.api_key and payload.api_key != runtime_settings.MASK else None
    if key:
        updates["anthropic_api_key" if provider == "anthropic" else "openai_api_key"] = key

    classifier = AIClassifier()
    classifier.settings = settings.model_copy(update=updates)
    if not classifier.enabled:
        return {"ok": False, "error": "No API key (or command) configured for this provider."}

    started = time.monotonic()
    try:
        if provider == "command":
            result = await classifier._classify_with_command(_SAMPLE_METADATA, _SAMPLE_TRANSCRIPT)
        elif provider == "anthropic":
            result = await asyncio.wait_for(
                classifier._classify_with_anthropic(_SAMPLE_METADATA, _SAMPLE_TRANSCRIPT), 60
            )
        else:
            result = await asyncio.wait_for(
                classifier._classify_with_ai(_SAMPLE_METADATA, _SAMPLE_TRANSCRIPT), 60
            )
    except Exception as err:  # noqa: BLE001
        return {"ok": False, "error": f"{type(err).__name__}: {str(err)[:300]}"}
    return {
        "ok": True,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "model": classifier.settings.ai_model,
        "category": result["category"],
        "safety_status": result["safety_status"],
        "confidence": result["confidence"],
        "summary": result["summary"],
    }


# ---------- health & updates ----------


@router.get("/system/health")
async def system_health_report(
    _: ParentUser = Depends(require_parent_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await system_health.report(db)


@router.post("/system/ytdlp/update")
async def update_ytdlp(
    _: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    result = await ytdlp_update.run_update(db)
    if result.get("ok"):
        ytdlp_update.request_restarts()
    return result


@router.post("/system/check-updates")
async def check_updates_now(
    _: ParentUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    release = await system_health.latest_release(db, force=True)
    await ytdlp_update.latest_version(db, force=True)
    return {"release": release, "ytdlp": await ytdlp_update.status(db)}
