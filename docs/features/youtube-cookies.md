---
icon: lucide/cookie
---

# YouTube Cookies

Downtify pulls its audio from YouTube. Most of the time that works anonymously — but not always:

- **Explicit / age-restricted tracks.** YouTube only serves these to a signed-in adult account. Without cookies the download fails.
- **Bot challenges.** On datacenter IPs (VPS, some VPNs) YouTube periodically answers with "Sign in to confirm you're not a bot" instead of audio.

A logged-in YouTube session (as a `cookies.txt`) fixes both. **Family profiles never configure this** — only an admin does, ideally once.

## Sign in with YouTube (recommended)

Google blocks OAuth and embedded “Sign in with Google” buttons for download clients. Downtify does **not** fake that. Instead it opens a **real browser window** (Firefox preferred, or Chromium) on an isolated temporary profile:

1. You sign in on youtube.com in that window
2. Downtify reads the session cookies from that profile
3. The window closes; server keep-alive keeps the jar fresh

### Desktop / same machine with a display

**Settings → YouTube connection → Sign in with YouTube.** A browser window opens on this computer.

### Docker / headless host

The container has no display. On a home PC with Firefox:

```bash
cd /path/to/Downtify
export DOWNTIFY_URL=https://your-downtify-host
export DOWNTIFY_ADMIN_USER=admin
export DOWNTIFY_ADMIN_PASSWORD='your-admin-password'
uv run python scripts/youtube_signin.py
```

On Ubuntu, Firefox is often a **Snap**. Snap Firefox cannot open a separate Downtify login window (“already running / Profile Missing”). In that case the helper opens youtube.com in your **normal** Firefox and reads that profile after you sign in. Installing Chromium (or a non-Snap Firefox) restores the isolated login window.

That opens YouTube locally, then uploads the session to your server. After status shows **Signed in**, you normally do not need to run it again — keep-alive maintains the jar. Re-run only if status returns to Signed out.

Use a **dedicated Google account** for Downtify when you can.

!!! info "Why there is no Google OAuth button"
    YouTube disabled OAuth for yt-dlp-style clients, and a normal web popup cannot read youtube.com cookies for a Docker origin. A real browser window owned by the sign-in helper is the path that still works.

## Optional: scheduled sync from an existing profile

If a PC stays signed into YouTube in Firefox, [`scripts/cookie_sync.py`](../../scripts/cookie_sync.py) can push that profile on a cron/Task Scheduler interval. Prefer **Sign in with YouTube** for the first connection; use sync only if you want periodic re-import from a living browser profile.

## Import from browser (desktop / same machine)

When Downtify runs on the **same computer** as Firefox, Chrome, Edge, Brave, or Opera, Settings can also **Import from …** that browser’s normal profile.

## Manual upload (fallback)

1. Private/incognito window → sign in at youtube.com → export **youtube.com** cookies (Netscape) → close that window
2. Settings → **Replace** / **Upload file**

Uploads are filtered to YouTube/Google domains automatically.

## Environment variable

[`DOWNTIFY_COOKIES_FILE`](../getting-started/environment-variables.md) still works and takes precedence. Mount it **writable** so sign-in, Replace, and keep-alive can update it.

## Keeping them working

- Every download merges rotated cookies back into the stored jar
- Keep-alive runs every 15 minutes by default (`DOWNTIFY_COOKIES_REFRESH_MINUTES`)
- Settings shows *Signed in* / *Signed out* / *No account* / *Check failed*

!!! tip "Bot checks"
    A bot challenge on a datacenter IP often clears after a valid signed-in jar is in place. If downloads still fail, re-run Sign in / `youtube_signin.py` once.
