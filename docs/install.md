# Installing Greenlight

Greenlight runs as a small Docker Compose stack (API + worker + scheduler +
PostgreSQL + Redis) on any always-on box on your LAN: a NAS, a mini PC, the
machine already running Plex — anything with Docker.

## 1. Prerequisites

- **Docker Engine with Compose v2** — `docker compose version` should work.
  Install: <https://docs.docker.com/engine/install/>
- **A Plex server** (optional but the whole point) — anywhere on your network.
- ~2 GB of disk for the stack, plus space for downloaded videos.

## 2. Run the wizard

```bash
git clone https://github.com/michaelwj/greenlight.git
cd greenlight
./setup.sh
```

The wizard walks through everything below and starts the stack. If you prefer
manual setup: copy `backend/.env.example` to `backend/.env`, create a repo-root
`.env` with `POSTGRES_PASSWORD=<random>` (and optionally `API_PORT`,
`MEDIA_ROOT`), then `docker compose up -d --build`.

**Save the parent bearer token the wizard prints** — it is your login for the
parent app. Everything after that happens in the app: *Settings → Parents*
invites another parent (you get a one-time token to send them) or issues
yourself a new token, and *Kids* adds, renames or removes kids. The CLI
remains as a fallback if you lose every token:
`docker compose exec api python scripts/admin_cli.py rotate-parent-token <email>`

## 3. Plex setup

Greenlight downloads videos into a folder (`MEDIA_ROOT`, default `./media`)
and tells Plex to rescan after each download.

1. **Create a Plex library** (type: *Other Videos* works well) pointing at the
   same folder Greenlight downloads into. If Plex runs in Docker too, mount
   the folder into the Plex container and add that path to the library.
2. **Find your Plex token**: open any item in the Plex web app → ⋮ → *Get
   Info* → *View XML* — the `X-Plex-Token=` value is at the end of the URL.
   ([Plex's official guide](https://support.plex.tv/articles/204059436))
3. In the parent app, open **Settings → Plex**, enter the server URL (e.g.
   `http://192.168.1.20:32400`) and the token, tap **Load libraries**, pick
   the library you just created, and **Save**. Changes apply immediately;
   the **System** panel at the top of Settings shows whether Plex is
   reachable and which library is selected.

You can still set `PLEX_URL`, `PLEX_TOKEN` and `PLEX_LIBRARY_SECTION_ID` in
`backend/.env` instead; values saved in the app win over the file.

Every downloaded video gets a **Plex label with the requesting kid's name**
(e.g. `alice`). Use labels to build per-kid collections, or restrict a managed
Plex account to only its own label (account → *Restrictions* → *Allowed
labels*) so each kid sees only their own approved videos.

## 4. AI screening

Without an AI key Greenlight is still fully functional — every request waits
for a parent decision. With one, the screener reads the transcript + metadata
and auto-approves clean educational content.

The quickest path is **Settings → AI screening** in the parent app: choose a
provider, paste the key, tap **Test these settings** (it screens a canned
sample video and shows the verdict), then **Save**. The same settings can
live in `backend/.env`:

| Setting | OpenAI | Anthropic | Local/other |
|---|---|---|---|
| `AI_PROVIDER` | `api` | `anthropic` | `api` (OpenAI-compatible) or `command` |
| Key | `OPENAI_API_KEY` | `ANTHROPIC_API_KEY` | per your endpoint |
| `AI_MODEL` | `gpt-4.1-mini` | `claude-haiku-4-5` | your model name |
| `AI_BASE_URL` | (default) | — | e.g. `http://ollama:11434/v1` |

Policy knobs, all editable under **Settings → Screening policy** (or in
`backend/.env.example`):

- `SENSITIVE_TOPICS` — plain-language topics that **never** auto-approve,
  except from trusted channels. Edit it to match your family's rules; the AI
  reads your list verbatim.
- `TRUSTED_CHANNEL_BLOCKS` — the only content that stops a video from a trusted
  channel, such as sexually explicit material. Everything else from a trusted
  channel is approved whatever its length or category, Shorts included, and
  uses no fun minutes. Age-restricted videos stay blocked.
- `AI_CONFIDENCE_THRESHOLD`, `AUTO_APPROVE_ENTERTAINMENT`,
  `YOUTUBE_MAX_DURATION_SECONDS`, `SHORT_VIDEO_REVIEW_MINUTES`,
  `DAILY_REQUEST_LIMIT`, `DEFAULT_ENTERTAINMENT_WEEKLY_MINUTES`.
- `VIDEO_RETENTION_DAYS` — purge every video from Plex this many days after
  download, learning videos included (default 0, never). Parents keep the history
  and can re-download. `ENTERTAINMENT_RETENTION_DAYS` (default 30) does the
  same for entertainment only; the shorter window applies.
  The Kids tab sets the household number and an optional one per kid, which
  replaces both (0 keeps that kid's videos).
- `REVIEW_REMINDER_HOURS` — one push when videos have been waiting for review
  this long (default 3; 0 disables).

## 5. Phones and tablets

- **Parent app** (`/parent/`): it's an installable PWA. On iPhone: open in
  Safari → Share → *Add to Home Screen*. Then enable push notifications in
  the app's Settings tab to get review requests as they happen, and switch off
  the kinds you don't want.
- **Kid portal** (`/kid/`): add to home screen the same way. Kids pick their
  name, enter the household code once, and paste YouTube links (tap **Share →
  Copy link** on the video).

## 6. Using it away from home (optional)

Greenlight is LAN-only by design, so the parent app stops working the moment
your phone leaves the house. The simplest safe fix is a mesh VPN rather than
opening a port:

1. Install [Tailscale](https://tailscale.com/download) on the Greenlight
   server and on each parent's phone (free for personal use).
2. On the server, give the API a proper HTTPS name on your tailnet:
   `sudo tailscale serve --bg 8080` (use your `API_PORT`). Tailscale issues
   the certificate; the app is then at `https://<server>.<tailnet>.ts.net/parent/`.
3. Open that URL on the phone, add it to the Home Screen again, and re-enable
   push notifications (push subscriptions are per-origin).

Kids' devices do not need Tailscale: the kid portal keeps working on the home
network as before, and approved videos reach them through Plex's own remote
access. See [docs/security.md](security.md) before considering anything more
exposed than this.

## 7. Day-2 operations

**Is it working?** Settings → System shows database, queue, worker,
scheduler, Plex, disk, AI and yt-dlp status, recent activity, and the last
download error. Start there.

**Upgrading.** Two paths; use one consistently:

```bash
# Prebuilt image from GitHub Container Registry (recommended)
docker compose pull && docker compose up -d
# ...or build from source after a git pull
docker compose up -d --build
```

Pin a version with `GREENLIGHT_TAG=v1.1.0` in the repo-root `.env`. The
System panel says when a newer release exists (one request a day to GitHub;
turn it off under Settings → Updates).

**yt-dlp.** YouTube changes break yt-dlp regularly. Greenlight checks PyPI
daily and, by default, installs the newer version into a shared volume and
restarts its services briefly (a few seconds). You can trigger it from the
System panel or turn auto-update off under Settings → Updates.

**Backups.**

```bash
./scripts/backup.sh                 # database + both .env files -> backups/*.tar.gz
./scripts/restore.sh backups/greenlight-20261021-1830.tar.gz   # onto a fresh clone
```

The media folder is not in the backup: it's large and every video can be
re-downloaded from the history ("Re-download" in the parent app). Copy it
separately if you want to keep the files.

**Other commands.**

```bash
docker compose logs -f api worker      # watch activity
docker compose exec api python scripts/admin_cli.py --help   # recovery tools
```

Config changes: most settings are in the parent app (Settings) and apply
immediately. Anything else: edit `backend/.env`, then `docker compose up -d`.

## Troubleshooting

- **Kid submits a link and it fails with "That doesn't look like a YouTube
  link"** — they pasted search-result text. Use Share → Copy link.
- **Downloads fail with 403/429** — YouTube rate limiting; Greenlight retries
  automatically with delays. Persistent failures on one video usually mean
  it's region/age-restricted.
- **"Video unavailable / restricted" during screening** — your network may
  force YouTube Restricted Mode (router "safe search" features). Exempt the
  Greenlight server's IP from that enforcement.
- **Videos won't play on some devices** — shouldn't happen (downloads prefer
  h264+AAC), but check `docker compose logs worker` for format fallbacks.
- **Forgot the parent token** — rotate it (see §2).
