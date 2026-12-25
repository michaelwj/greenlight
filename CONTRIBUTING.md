# Contributing to Greenlight

Thanks for helping make YouTube livable for families!

## Development setup

```bash
cd backend
python -m venv .venv && .venv/bin/pip install -e ".[dev]"    # Python 3.12+
.venv/bin/python -m pytest tests -q                          # run tests
.venv/bin/ruff check .                                       # lint
```

Tests run against in-memory SQLite, so no Docker is needed for them. To click
around the parent app without the full stack, point `DATABASE_URL` at a
SQLite file (`sqlite+aiosqlite:///./dev.db`), create the schema with
`alembic upgrade head`, and run `uvicorn app.main:app --reload` — only the
download queue (Redis) will be unavailable.

Or run the whole stack with live-reload:

```bash
docker compose -f docker-compose.dev.yml up --build
```

The dev compose uses `backend/.env.example` directly and mounts the source, so
edits to `backend/app`, `kid-web`, and `parent-web` apply immediately (API
reloads automatically).

## Guidelines

- **Tests**: `pytest` must pass; add coverage for behavior you add or change.
  Screening/pipeline changes especially — that's the safety-critical core.
- **Style**: `ruff` (config in `pyproject.toml`). Frontends are dependency-free
  vanilla JS/CSS by design — please don't introduce build steps or frameworks.
- **Migrations**: schema changes need an Alembic revision in
  `backend/alembic/versions/` (they run automatically on container start).
- **Settings**: a new knob goes in `app/core/config.py` *and*, if a parent
  should be able to change it from the app, in `SPECS` in
  `app/services/runtime_settings.py`. Read it via `get_settings()` at call
  time, not at import time, so app-made changes apply.
- **Releases**: bump `__version__` in `backend/app/__init__.py`, add a
  CHANGELOG entry, then `git tag vX.Y.Z && git push --tags`. The tag alone starts
  nothing: run `gh workflow run release.yml --ref vX.Y.Z` to build and
  publish the image and the GitHub release.
- **Scope**: Greenlight is a YouTube screening pipeline for a single
  household. Device management, network blocking, and multi-tenant features
  are out of scope.
- **Kid-facing text**: friendly, blame-free, and explains what to do next.
  Parent-facing decisions must always show their reasons.

## Where to help

[docs/roadmap.md](docs/roadmap.md) lists what's next, roughly in order of
how much it matters to a household setting Greenlight up for the first time.

## Reporting issues

Include `docker compose logs api worker` output around the problem and your
(secrets-redacted) config where relevant. For suspected screening mistakes,
include the video URL and the "why review?" reasons shown in the parent app.
