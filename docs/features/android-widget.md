---
icon: lucide/layout-dashboard
---

# Android home-screen widget

The Downtify APK includes a Spotify-style **now-playing** home-screen widget:

- **Artwork** — rounded album cover for the current track, with a card background tinted from the cover colors
- **Metadata** — title and artist
- **Controls** — previous / play-pause / next

There is no recommendation strip and no Search/Library shortcuts — the widget is a media controller only.

## Behavior

- Transport controls prefer the live in-app player (or Capgo media session) so they **do not bring Downtify to the foreground** while the app process is already running.
- Tap the artwork or empty card area to open the in-app player.
- If nothing is loaded yet, a control tap cold-starts Downtify so playback can begin.

## Add it

1. Long-press the Android home screen → **Widgets**
2. Find **Downtify**
3. Place the widget (about 4×2 cells; resizable)

Open the app once and start playback so the widget can sync now-playing state and cover art.

## How it works

While the app is running (or recently was), the WebView pushes now-playing metadata and a cached cover image to native storage via the `WidgetBridge` plugin. The native widget renders rounded artwork, extracts a muted palette color for the card, and routes control taps to the SPA (or Capgo `MediaSession`) without forcing the UI forward.

Playback still depends on the in-app player; this is not a separate phone media service (Android Auto continues to use `DowntifyAutoService`).
