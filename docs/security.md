# Security model

Greenlight is designed for **LAN-only deployment inside a household**. Read
this before exposing it any further.

## Trust model

- **Parent app**: bearer-token auth. Tokens are 256-bit random values, stored
  only as SHA-256 hashes (keyed with `APP_SECRET_KEY`) and shown exactly once
  when created. Admin parents invite other parents, rotate anyone's token, and
  remove parents from *Settings → Parents*; any parent can rotate their own.
  Rotating signs that account out of every device. The admin CLI is the
  recovery path if all tokens are lost.
- **Kid portal**: household-code auth (`X-Household-Code` header). This is
  deliberately lightweight — it identifies the household, not the kid, and the
  kid picks their own name. The threat model is "kids should not need
  passwords," not "kids are adversaries." A kid could request videos as a
  sibling; screening and parent review still apply either way.
- **Admin actions** (creating parents/kids) require an admin parent token;
  the first admin is created by the setup wizard via the CLI inside the
  container. A household always keeps at least one admin.
- **Kid appeals**: a kid can send a denied video back to the queue once, with
  a note. It never bypasses the parent; it only re-asks. Videos denied by a
  house rule (blocked channel, age-restricted, Shorts) can't be appealed.

## Recommendations

- Keep Greenlight reachable **only on your LAN** (the default compose file
  publishes one port on your host, nothing else). If you want remote parent
  access, prefer a VPN (WireGuard/Tailscale) over port forwarding.
- If you must expose it publicly, put it behind a reverse proxy with TLS
  (Caddy/Traefik/nginx) **and** an additional auth layer (e.g. forward-auth)
  for `/parent/`, and understand that the kid portal's household code is not
  designed to resist internet-scale attacks.
- Postgres and Redis are not published to the host and are reachable only on
  the compose network.
- Secrets live in `backend/.env` and the repo-root `.env` — both are
  gitignored. Never commit them.

## What Greenlight sends off-box

- **YouTube**: metadata/transcript fetches and video downloads (via yt-dlp).
- **Your AI provider** (only if configured): video title, channel,
  description, tags, and transcript text for screening. No kid names.
- **Plex**: library refresh + label calls on your LAN.
- **Web push**: notification payloads go through the browser push services
  (encrypted; standard Web Push).
- **PyPI** (`pypi.org`): a daily request for the newest yt-dlp version, and
  the package download when it updates. Turn off under Settings → Updates
  (`YTDLP_AUTO_UPDATE=false` disables installing; the version check remains
  so the System panel can warn you).
- **GitHub** (`api.github.com`): a daily request for the newest Greenlight
  release, so the System panel can tell you to upgrade. Off with
  `UPDATE_CHECK=false` or Settings → Updates.

Both version checks are plain GETs that carry nothing about your household.
There is no telemetry, no analytics, no account.

## Settings stored in the database

Settings changed in the app are stored in Postgres (`system_settings`),
including the Plex token and AI keys. They are in the backup archive, which
is why `scripts/backup.sh` makes it mode 600. Admin-only API endpoints
return secrets masked.

## Self-update and restarts

A yt-dlp update pip-installs into a shared volume and each service exits
cleanly when it notices a newer version on disk; Docker's `restart:
unless-stopped` brings it back on the new code. Nothing downloads code from
anywhere but PyPI, and the image's own copy is used whenever it is at least
as new as the volume's.
