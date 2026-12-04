---
icon: lucide/settings
---

# Environment Variables

All environment variables are optional. Downtify works out of the box without any of them.

## Core

| Variable | Default | Description |
|----------|---------|-------------|
| `DOWNTIFY_PORT` | `8000` | Port the server listens on inside the container. Change the left side of the port mapping to expose a different host port. |
| `DOWNLOAD_DIR` | `/downloads` | Directory where audio files are saved. Override if you mount your library at a custom path. |
| `DOWNTIFY_MEDIA_SAVE_LOCATION` | _(unset)_ | Optional host/external media path shown on the Health page. In the included Compose file, setting this also changes the host folder mounted to `/downloads`, e.g. `/mnt/media/Music`. |
| `HOST` | `0.0.0.0` | Bind address for the web server. |

## Anti-bot / YouTube

YouTube periodically challenges automated downloaders. These variables give you escape hatches when the defaults stop working.

| Variable | Default | Description |
|----------|---------|-------------|
| `DOWNTIFY_FORCE_IPV4` | _(unset)_ | Set to `1` to force yt-dlp to use IPv4 only. Useful when your host has a broken or rate-limited IPv6 address. |
| `DOWNTIFY_YT_PLAYER_CLIENTS` | `default` | Comma-separated list of yt-dlp player clients to try, in order. The default (`default`) follows yt-dlp's maintained client set so YouTube workarounds arrive with yt-dlp upgrades. Override only when debugging a specific client. |
| `DOWNTIFY_YT_JS_RUNTIMES` | `node` (auto) | Comma-separated JS runtimes for yt-dlp challenge solving (`node`, `deno`, …). Auto-detects `node`/`deno` on `PATH` when unset. |
| `DOWNTIFY_YT_REMOTE_COMPONENTS` | `ejs:github` | Comma-separated yt-dlp remote components. Default downloads the EJS challenge solver from GitHub so YouTube signature/n-challenge solving works. Set to `0` to disable. |
| `DOWNTIFY_LIBRARY_TAG_SAMPLES` | _(unset)_ | Set to `1` to sample one audio file per album for genre / featured-artist tags during library browse builds. Leave unset on large NFS libraries — path + genre caches are used instead. |
| `DOWNTIFY_YT_PO_TOKEN` | _(unset)_ | Comma-separated Proof-of-Origin tokens for yt-dlp, each in the form `<client>.<context>+<token>` (e.g. `mweb.gvs+ABC123`). Required only if YouTube starts demanding PO Tokens for the clients you're using. |
| `DOWNTIFY_COOKIES_FILE` | _(unset)_ | Path to a Netscape-format `cookies.txt` inside the container. Lets yt-dlp authenticate as a real browser session. **Takes precedence over the Settings upload** and locks the UI. Prefer uploading via **Settings → YouTube cookies** when you don't need a bind mount. Mount writable (no `:ro`) so keep-alive can save rotated cookies. |
| `DOWNTIFY_COOKIES_FROM_BROWSER` | _(unset)_ | Browser name to extract cookies from (e.g. `chrome`, `firefox`). Requires the browser's cookie store to be accessible inside the container. |
| `DOWNTIFY_COOKIES_REFRESH_MINUTES` | `15` | How often the keep-alive rotates and re-checks YouTube cookies. Set to `0` to disable. Clamped to 5–1440 when enabled. |

## Example: Docker Compose with anti-bot settings

```yaml
services:
  downtify:
    image: ghcr.io/securednodedynamics/downtify:latest
    ports:
      - '8000:8000'
    volumes:
      - ./downloads:/downloads
      - ./data:/data
    environment:
      - DOWNTIFY_FORCE_IPV4=1
      # Put cookies at ./data/youtube-cookies.txt on the host (must be writable;
      # yt-dlp refreshes the file). Prefer a throwaway Google account.
      - DOWNTIFY_COOKIES_FILE=/data/youtube-cookies.txt
    restart: unless-stopped
```

## Getting a cookies.txt

See [YouTube Cookies](../features/youtube-cookies.md) for the full keep-alive workflow. Short version: prefer a **throwaway Google account**, export from a **private/incognito** window, then either upload in **Settings → YouTube cookies** or mount via `DOWNTIFY_COOKIES_FILE` (writable).

Recommended export (keeps the session from rotating away):

1. Open a private/incognito window and sign in to YouTube
2. In the **same tab**, open `https://www.youtube.com/robots.txt`
3. Export `youtube.com` cookies with [Get cookies.txt LOCALLY](https://chrome.google.com/webstore/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc) (Chrome) or [cookies.txt](https://addons.mozilla.org/en-US/firefox/addon/cookies-txt/) (Firefox)
4. Close the private window (do not reopen that session)
5. Upload the file in Settings, or copy it to the host and mount as shown above

Alternatively, on a desktop where Firefox is already signed in:

```bash
yt-dlp --cookies-from-browser firefox --cookies cookies.txt --skip-download "https://www.youtube.com/watch?v=jNQXAC9IVRw"
```

!!! warning
    Keep your `cookies.txt` private — it contains session tokens that grant access to your Google account. Downtify's keep-alive refreshes rotated cookies automatically; re-export only when Settings shows *Signed out*.
