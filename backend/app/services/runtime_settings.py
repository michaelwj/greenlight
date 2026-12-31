"""Settings a parent can change from the app without touching `.env`.

`.env` (via `Settings`) stays the baseline. Overrides live in the
`system_settings` table under `setting:<name>` and are applied *onto the
cached Settings object*, so every service that already does
`get_settings().foo` picks them up with no further plumbing.

Processes refresh at natural boundaries: the API before each request (with a
short TTL), the download worker at the start of each job, the scheduler at
the start of each tick.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models.entities import SystemSetting

PREFIX = "setting:"
REFRESH_TTL_SECONDS = 20
MASK = "••••••••"


@dataclass(frozen=True, slots=True)
class SettingSpec:
    key: str
    group: str
    label: str
    help: str = ""
    type: str = "str"  # str | text | int | float | bool | choice
    secret: bool = False
    choices: tuple[str, ...] = ()
    min: float | None = None
    max: float | None = None
    restart_hint: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


SPECS: tuple[SettingSpec, ...] = (
    # ---- household ----
    SettingSpec("household_code", "household", "Household code",
                "Kids type this once in the kid portal.", "str"),
    SettingSpec("household_timezone", "household", "Timezone",
                "Defines 'today' for daily request limits.", "str"),
    SettingSpec("daily_request_limit", "household", "Requests per kid per day",
                "0 disables. Each kid can override this in the Kids tab.", "int", min=0, max=500),
    SettingSpec("default_entertainment_weekly_minutes", "household", "Default fun minutes per week",
                "Used for kids without their own budget.", "int", min=0, max=10080),
    # ---- plex ----
    SettingSpec("plex_url", "plex", "Plex server URL", "e.g. http://192.168.1.20:32400", "str"),
    SettingSpec("plex_token", "plex", "Plex token", "", "str", secret=True),
    SettingSpec("plex_library_section_id", "plex", "Library section", "", "str"),
    SettingSpec("plex_label", "plex", "Fallback label",
                "Applied when the requesting kid can't be found.", "str"),
    # ---- ai ----
    SettingSpec("ai_provider", "ai", "Provider",
                "'api' is any OpenAI-compatible endpoint; 'command' pipes the prompt to a shell command.",
                "choice", choices=("api", "anthropic", "command")),
    SettingSpec("ai_model", "ai", "Model", "", "str"),
    SettingSpec("ai_base_url", "ai", "Base URL (OpenAI-compatible only)", "", "str"),
    SettingSpec("openai_api_key", "ai", "OpenAI-compatible API key", "", "str", secret=True),
    SettingSpec("anthropic_api_key", "ai", "Anthropic API key", "", "str", secret=True),
    SettingSpec("ai_command", "ai", "Shell command (command provider)", "", "str"),
    SettingSpec("ai_confidence_threshold", "ai", "Auto-approve confidence threshold",
                "Below this nothing auto-approves.", "float", min=0, max=1),
    # ---- screening ----
    SettingSpec("sensitive_topics", "screening", "Topics that always need a parent",
                "Plain language, comma-separated. The screener reads this verbatim. "
                "Doesn't apply to trusted channels.", "text"),
    SettingSpec("trusted_channel_blocks", "screening", "What still blocks a trusted channel",
                "Videos from trusted channels are approved unless the screener finds this in them.",
                "text"),
    SettingSpec("auto_approve_entertainment", "screening", "Auto-approve clean entertainment",
                "Off: entertainment always needs a parent unless the channel is trusted.", "bool"),
    SettingSpec("require_transcript_for_auto_approve", "screening", "Require a transcript to auto-approve",
                "", "bool"),
    SettingSpec("youtube_max_duration_seconds", "screening", "Max video length (seconds)",
                "Longer videos always need a parent.", "int", min=60, max=86400),
    SettingSpec("short_video_review_minutes", "screening", "Short-video depth check (minutes)",
                "Videos shorter than this never auto-approve. 0 disables.", "int", min=0, max=120),
    # ---- housekeeping ----
    SettingSpec("video_retention_days", "housekeeping", "Purge all videos after (days)",
                "Deletes every download from Plex this long after it arrives, learning videos "
                "included. History stays. 0 turns this off.", "int", min=0, max=3650),
    SettingSpec("entertainment_retention_days", "housekeeping", "Keep fun videos for (days)",
                "Only matters if shorter than the purge above, or if that is off. 0 turns this off.",
                "int", min=0, max=3650),
    SettingSpec("review_reminder_hours", "housekeeping", "Remind me after (hours)",
                "One push when videos have waited this long. 0 disables.", "int", min=0, max=168),
    SettingSpec("subscription_poll_hours", "housekeeping", "Check subscriptions every (hours)",
                "", "int", min=1, max=168),
    SettingSpec("subscription_max_new_per_poll", "housekeeping", "Max new uploads per check",
                "", "int", min=1, max=20),
    SettingSpec("sponsorblock_enabled", "housekeeping", "Strip sponsor segments (SponsorBlock)",
                "", "bool"),
    # ---- updates ----
    SettingSpec("ytdlp_auto_update", "updates", "Keep yt-dlp up to date automatically",
                "Checks daily; services restart briefly after an update.", "bool"),
    SettingSpec("update_check", "updates", "Check GitHub for new Greenlight releases",
                "One request a day to api.github.com. Nothing is sent about you.", "bool"),
)

SPEC_BY_KEY = {spec.key: spec for spec in SPECS}

_last_refresh = 0.0


def coerce(spec: SettingSpec, value: Any) -> Any:
    """Turn user input into the typed value a Settings field expects."""
    if spec.type == "bool":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off", ""}:
            return False
        raise ValueError(f"{spec.label}: expected on/off")
    if spec.type == "int":
        try:
            number = int(str(value).strip())
        except ValueError:
            raise ValueError(f"{spec.label}: expected a whole number") from None
        _check_range(spec, number)
        return number
    if spec.type == "float":
        try:
            number = float(str(value).strip())
        except ValueError:
            raise ValueError(f"{spec.label}: expected a number") from None
        _check_range(spec, number)
        return number
    if spec.type == "choice":
        text = str(value).strip()
        if text not in spec.choices:
            raise ValueError(f"{spec.label}: must be one of {', '.join(spec.choices)}")
        return text
    return str(value).strip()


def _check_range(spec: SettingSpec, number: float) -> None:
    if spec.min is not None and number < spec.min:
        raise ValueError(f"{spec.label}: must be at least {spec.min:g}")
    if spec.max is not None and number > spec.max:
        raise ValueError(f"{spec.label}: must be at most {spec.max:g}")


def env_baseline() -> Settings:
    """A fresh read of `.env` / environment, untouched by overrides."""
    return Settings()


async def load_overrides(session: AsyncSession) -> dict[str, Any]:
    result = await session.execute(
        select(SystemSetting).where(SystemSetting.key.like(f"{PREFIX}%"))
    )
    overrides: dict[str, Any] = {}
    for row in result.scalars().all():
        key = row.key[len(PREFIX):]
        spec = SPEC_BY_KEY.get(key)
        if not spec or row.value is None:
            continue
        try:
            overrides[key] = coerce(spec, json.loads(row.value))
        except (ValueError, json.JSONDecodeError):
            continue
    return overrides


async def apply_overrides(session: AsyncSession, settings: Settings | None = None) -> dict[str, Any]:
    """Reset to the env baseline, then layer DB overrides on top."""
    global _last_refresh
    settings = settings or get_settings()
    baseline = env_baseline()
    overrides = await load_overrides(session)
    for spec in SPECS:
        value = overrides.get(spec.key, getattr(baseline, spec.key))
        if getattr(settings, spec.key, None) != value:
            setattr(settings, spec.key, value)
    _last_refresh = time.monotonic()
    return overrides


async def refresh_if_stale(session: AsyncSession) -> None:
    if time.monotonic() - _last_refresh < REFRESH_TTL_SECONDS:
        return
    try:
        await apply_overrides(session)
    except Exception:  # noqa: BLE001 — a missing table on first boot must not break requests
        pass


async def set_overrides(session: AsyncSession, values: dict[str, Any]) -> None:
    """Validate everything first so a bad field leaves nothing half-saved."""
    coerced: dict[str, Any] = {}
    for key, raw in values.items():
        spec = SPEC_BY_KEY.get(key)
        if not spec:
            raise ValueError(f"Unknown setting: {key}")
        if spec.secret and raw == MASK:
            continue  # the UI echoes the mask back when the secret is untouched
        coerced[key] = coerce(spec, raw)

    for key, value in coerced.items():
        row = await session.get(SystemSetting, f"{PREFIX}{key}")
        if row:
            row.value = json.dumps(value)
        else:
            session.add(SystemSetting(key=f"{PREFIX}{key}", value=json.dumps(value)))
    await session.commit()
    await apply_overrides(session)


async def clear_override(session: AsyncSession, key: str) -> None:
    if key not in SPEC_BY_KEY:
        raise ValueError(f"Unknown setting: {key}")
    row = await session.get(SystemSetting, f"{PREFIX}{key}")
    if row:
        await session.delete(row)
        await session.commit()
    await apply_overrides(session)


def _display(spec: SettingSpec, value: Any) -> Any:
    if spec.secret:
        return MASK if value else ""
    return value


async def describe(session: AsyncSession) -> list[dict[str, Any]]:
    """Everything the Settings UI needs: current value, where it came from,
    and what it would revert to."""
    overrides = await apply_overrides(session)
    baseline = env_baseline()
    settings = get_settings()
    rows = []
    for spec in SPECS:
        current = getattr(settings, spec.key)
        rows.append(
            {
                "key": spec.key,
                "group": spec.group,
                "label": spec.label,
                "help": spec.help,
                "type": spec.type,
                "secret": spec.secret,
                "choices": list(spec.choices),
                "min": spec.min,
                "max": spec.max,
                "value": _display(spec, current),
                "is_set": bool(current) if spec.secret else None,
                "source": "app" if spec.key in overrides else "env",
                "env_value": _display(spec, getattr(baseline, spec.key)),
            }
        )
    return rows
