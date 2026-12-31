# Changelog

All notable changes to Greenlight. Versions follow semver; the in-app update
check compares against the latest GitHub release.

## Unreleased

- Purge every video from Plex a set number of days after download
  (`VIDEO_RETENTION_DAYS`, or Settings → Housekeeping). Off (0) by default. It
  applies to videos you already have, learning videos included. Purged videos
  stay in the parent history as "no longer on plex" and can be re-downloaded.
- Kids tab: set the household purge, or a different one for each kid.
- Trusted channels are now approved unless the AI finds objectionable content
  (`TRUSTED_CHANNEL_BLOCKS`, editable in Settings). Length, Shorts, sensitive
  topics and the fun-minute budget no longer stop them, and they no longer use
  fun minutes.
- The review queue shows the newest requests first, and holds your place when new
  ones arrive while you are scrolled down.
- Each parent can switch off individual notification types in Settings.
- Fixed: a brand-new install failed on its first database migration
  (`column "kid_note" already exists`).
- Fixed: phones could keep running an old copy of the parent app or kid portal
  for days after an upgrade; browsers now check for a new version on every load.
- Fixed: retention marked videos as removed without deleting their files,
  because the scheduler had no access to the media folder. **Update your
  `docker-compose.yml`**: the scheduler now mounts `MEDIA_ROOT`. Files left
  behind earlier are deleted once they are past the retention window.
- Fixed: retention no longer deletes a file another kid's request still uses,
  and it now deletes subtitle files too.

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
