---
icon: lucide/cookie
---

# YouTube Cookies

Downtify pulls its audio from YouTube. Most of the time that works anonymously — but not always:

- **Explicit / age-restricted tracks.** YouTube only serves these to a signed-in adult account. Without cookies the download fails.
- **Bot challenges.** On datacenter IPs (VPS, some VPNs) YouTube periodically answers with "Sign in to confirm you're not a bot" instead of audio.

Supplying a logged-in YouTube session (as a `cookies.txt`) fixes both.

## Easiest path: import from your browser (desktop)

When Downtify runs on the **same computer** as Chrome, Firefox, Edge, Brave, or Opera (desktop / non-Docker hosts), open **Settings → YouTube cookies** and click **Import from …** for a detected browser.

1. Sign in to [youtube.com](https://www.youtube.com) in that browser
2. Click the import button in Downtify
3. Wait for the status to show **Signed in**

This reads the browser's cookie store through yt-dlp and saves a Netscape jar Downtify can keep alive. It is usually unavailable inside Docker unless you mount a browser profile into the container.

## Upload a cookies.txt

Works everywhere, including Docker:

1. Install a cookie-export extension: [Get cookies.txt LOCALLY](https://chrome.google.com/webstore/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc) (Chrome/Edge) or [cookies.txt](https://addons.mozilla.org/en-US/firefox/addon/cookies-txt/) (Firefox)
2. Sign in to YouTube in a **private/incognito** window, open `youtube.com`, export the cookies (Netscape format), then **close that window**
3. In Downtify, open **Settings → YouTube cookies → Upload file**

The file is validated on upload. If it contains no `youtube.com` or `google.com` cookies you get a warning (usually exported from the wrong tab).

!!! tip "Platform-agnostic route"
    Uploading through the web UI needs no bind mounts, no file paths and no shell — which is what makes it work on Docker Desktop for Windows, where mounting a `cookies.txt` into the container is notoriously awkward.

## Where it's stored

Uploaded cookies are written to `cookies.txt` inside Downtify's data directory (`/data` by default) — the same volume that holds `settings.json` and the Playlist Monitor database. They **survive container updates** as long as `/data` stays a named volume or bind mount.

## Using an environment variable

[`DOWNTIFY_COOKIES_FILE`](../getting-started/environment-variables.md) still works and **takes precedence**:

```yaml
services:
  downtify:
    volumes:
      - ./cookies.txt:/cookies.txt
    environment:
      - DOWNTIFY_COOKIES_FILE=/cookies.txt
```

Mount it **writable** (no `:ro`) so keep-alive and Settings → Replace can update it. When the path is writable, the UI can replace a signed-out jar without unsetting the env var. Delete stays blocked while the env var is set (the deployment owns the mount).

`DOWNTIFY_COOKIES_FROM_BROWSER` still tells yt-dlp to read a browser profile on every download; prefer Settings → Import, which copies the jar into managed storage once.

## Keeping them working

Google's session cookies rotate every few minutes. Downtify keeps the stored file signed in by itself:

- **Every download merges new values** back into the stored jar.
- **A keep-alive runs on a timer** (default 15 minutes, `DOWNTIFY_COOKIES_REFRESH_MINUTES`, `0` turns it off).
- **Settings** shows *Signed in*, *Signed out*, *No account*, or *Check failed*, plus *Check now*.

When the screen says **Signed out**, import from the browser again or upload a fresh export. Google can also end the session after a password change, "sign out of all devices", or a security review.

!!! info "Why there is no Sign in with Google button"
    Downtify can't sign in to Google for you. Google blocks scripted and headless browser logins, asks for 2-step verification and device prompts, and YouTube no longer accepts OAuth from third-party clients like yt-dlp. Importing or uploading a session, then keeping it alive, is the part that can be automated.

!!! tip "Bot checks without an account"
    "Sign in to confirm you're not a bot" comes from the IP address, not from missing cookies. If it keeps showing up on a VPN, switching the VPN server or exit country often helps more than new cookies. Prefer a throwaway Google account for Downtify.

!!! warning "Treat the file like a password"
    A `cookies.txt` contains live session tokens for your Google account. Downtify stores it with owner-only permissions where the filesystem supports it, and never exposes its contents through the API.
