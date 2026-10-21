# Changelog

All notable changes to Greenlight. Versions follow semver; the in-app update
check compares against the latest GitHub release.

## 1.1.0 — 2026-10-21

Parent app
- Filter the review queue and history by kid; history gains status and
  time-range filters.
- Approve, deny and maintenance actions update cards in place (no more jump
  to the top); undo for approve/deny.
- Deny with a reason the kid sees; inline transcript; stale-review reminders;
  pending-count badge; live refresh; offline shell.
- Manage parents (invite with a one-time token, rotate, remove) and kids
  (add, rename, remove) from Settings and the Kids tab.
- Settings: change household, Plex, AI, screening and housekeeping settings
  from the app without a restart; Plex library picker and AI "test" button;
  System panel with health checks, activity, yt-dlp and release status.

Kid portal
- A denied video (not a house-rule block) can be sent back once with a note.

Backend
- yt-dlp self-update into a shared volume with automatic service restart.
- Per-kid rate limiting; per-kid channel subscriptions; version in `/health`.
- Backup/restore scripts; CI and GHCR release workflows.

## 1.0.0 — 2026-08

Initial release.
