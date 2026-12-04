---
icon: lucide/cookie
---

# YouTube Cookies

Downtify pulls its audio from YouTube. Most of the time that works anonymously — but not always:

- **Explicit / age-restricted tracks.** YouTube only serves these to a signed-in adult account. Without cookies the download fails.
- **Bot challenges.** On datacenter IPs (VPS, some VPNs) YouTube periodically answers with "Sign in to confirm you're not a bot" instead of audio.

A logged-in YouTube session (as a `cookies.txt`) fixes both. **Family profiles never configure this** — only an admin does, ideally once.

## Automatic sync for Docker (recommended)

Google blocks signing in to YouTube from inside the container. The set-and-forget approach used by other downloaders is:

1. Keep Chrome (or Firefox) signed into YouTube on a **normal home PC**
2. Run Downtify’s cookie sync agent on that PC on a schedule
3. The agent pushes a fresh session to your Downtify server; server keep-alive maintains it between syncs

```bash
# On the PC that has Chrome + a YouTube login (not inside Docker):
export DOWNTIFY_URL=https://your-downtify-host
export DOWNTIFY_ADMIN_USER=admin
export DOWNTIFY_ADMIN_PASSWORD='your-admin-password'

# One-off test:
python scripts/cookie_sync.py --browser chrome --once

# Or leave it looping (Ctrl+C to stop):
python scripts/cookie_sync.py --browser chrome --interval-minutes 60
```

Requires: Python 3, `yt-dlp` (same as Downtify), and network access to your Downtify URL. The script logs in as admin, reads YouTube/Google cookies from the browser, and `POST`s them to `/api/cookies`.

### Schedule it

**Linux / macOS (cron — every hour):**

```cron
0 * * * * cd /path/to/Downtify && DOWNTIFY_URL=https://your-host DOWNTIFY_ADMIN_USER=admin DOWNTIFY_ADMIN_PASSWORD='…' /usr/bin/python3 scripts/cookie_sync.py --browser chrome --once >>/tmp/downtify-cookie-sync.log 2>&1
```

**Windows (Task Scheduler):**

1. Create a basic task → trigger **Hourly**
2. Action → Start a program → `python`
3. Arguments: `C:\path\to\Downtify\scripts\cookie_sync.py --browser chrome --once`
4. Set the three `DOWNTIFY_*` environment variables on the task, or wrap the call in a `.cmd` that `set`s them

Use a **dedicated Google account** for Downtify when you can. Prefer a browser profile that is signed into YouTube but not hammering youtube.com tabs all day (session rotation in an open tab can race the copy on the server). Hourly sync from a lightly used profile is usually enough; the server also refreshes the jar on its own.

!!! info "Why there is no Sign in with Google button"
    Google blocks scripted and headless logins, and YouTube no longer accepts OAuth for third-party clients like yt-dlp. Syncing a real browser session, then keeping it alive, is the part that can be automated.

## Import from browser (desktop / same machine)

When Downtify runs on the **same computer** as Chrome, Firefox, Edge, Brave, or Opera, open **Settings → YouTube connection** and click **Import from …**.

## Manual upload (fallback)

1. Private/incognito window → sign in at youtube.com → export **youtube.com** cookies (Netscape) → close that window
2. Settings → **Replace** / **Upload file**

Uploads are filtered to YouTube/Google domains automatically (full-browser exports are trimmed).

## Environment variable

[`DOWNTIFY_COOKIES_FILE`](../getting-started/environment-variables.md) still works and takes precedence. Mount it **writable** so sync, Replace, and keep-alive can update it.

## Keeping them working

- Every download merges rotated cookies back into the stored jar
- Keep-alive runs every 15 minutes by default (`DOWNTIFY_COOKIES_REFRESH_MINUTES`)
- Settings shows *Signed in* / *Signed out* / *No account* / *Check failed*

If status stays *Signed out* after sync, the browser profile is not actually signed into YouTube (or Google ended the session). Sign in again on that PC and re-run `--once`.

!!! tip "Bot checks"
    "Sign in to confirm you're not a bot" is often IP-related. Switching VPN exit or using a residential IP helps more than new cookies alone.

!!! warning "Treat cookies like a password"
    The jar contains live session tokens. Downtify never exposes cookie contents through the API — only status metadata.
