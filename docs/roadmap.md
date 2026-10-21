# Roadmap: from household experiment to something other families can run

Greenlight works for one family today. This page tracks what it takes to be
comfortable handing it to another one. Items are roughly ordered by how much
they matter to a new household on day one.

## Done

- One-command setup wizard; migrations run automatically.
- Parent app: filter by kid, status and time-range history filters, undo,
  deny with a reason, inline transcript, live-updating queue with a badge,
  stale-review reminders, offline shell.
- Parents and kids managed from the app (invite with one-time token, rotate,
  remove; add/rename/remove kids). CLI kept only for bootstrap and recovery.
- Kids can send a denied video back once with a note.
- Per-kid rate limiting and daily request caps; per-kid channel subscriptions.
- Tests cover the screening engine, sharing, budgets, filters, appeals,
  parent management, runtime settings, health checks and the scheduler.
- Settings in the app: Plex (with a library picker), AI (with a test
  button), household, screening policy, housekeeping, updates. Values apply
  without a restart; `.env` remains the baseline.
- System panel: database, queue, worker, scheduler, Plex, disk, AI, yt-dlp
  and release status; activity counters and the last download error.
- yt-dlp self-update into a shared volume, daily, with automatic service
  restart; manual button too.
- `scripts/backup.sh` / `scripts/restore.sh`.
- CI (lint, tests, image build) and a tag-driven release workflow that
  publishes multi-arch images to GHCR; `docker compose pull` upgrade path;
  running version and newer-release notice in the app.

## Next: things a second household would hit

- **Setup wizard parity.** `setup.sh` still asks for Plex and AI details; it
  could stop after creating the first parent and point at Settings, which
  now does those steps better.
- **First-run experience in the app.** An empty household should be greeted
  with a short checklist (add a kid → connect Plex → optional AI → install
  on phones) instead of an empty review queue.
- **Postgres major upgrades.** The compose file pins `postgres:16`; moving
  to 17 needs a dump/restore step. Document or script it.
- **Push notification reliability on iOS.** Document the "add to Home Screen
  first" requirement in the app itself when `PushManager` is missing.
- **Smoke test on a clean machine.** Run the quick start on a fresh Ubuntu
  VM and a Raspberry Pi (arm64 image) before each release.

## Later: polish and reach

- Sign-in without pasting a token: a QR code or magic link from an admin's
  phone to the new parent's phone.
- Kid identity beyond "pick your name" for families that want it (per-kid
  PIN; the schema already has `kid_pin_hash`).
- Remote-access guide with Tailscale as a first-class, tested path (done in
  docs; could be scripted in setup).
- Localisation of kid-facing strings.
- Multiple Plex libraries / a Jellyfin backend.
- A `docs/` site with screenshots of every tab and a 5-minute video.

## Explicitly not planned

Device screen-time enforcement, network blocking, multi-household hosting,
and anything that distributes downloaded content beyond the household. See
the README's non-goals.
