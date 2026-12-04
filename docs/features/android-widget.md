---
icon: lucide/layout-dashboard
---

# Android home-screen widget

The Downtify APK includes a home-screen **media controller** widget:

- **Artwork** — album cover for the track currently playing in Downtify
- **Now playing** — title and artist
- **Controls** — previous / play-pause / next

Tap the widget (outside the controls) to open the in-app player.

## Add it

1. Long-press the Android home screen → **Widgets**
2. Find **Downtify**
3. Place the widget (about 4×2 cells; resizable)

Open the app once and start playback so the widget can sync now-playing state and cover art.

## How it works

While the app is running (or recently was), the WebView pushes now-playing metadata and a cached cover image to native storage via the `WidgetBridge` plugin. Control buttons open Downtify with a `downtify://open/player` deep link and queue a play/pause/skip action for the SPA.

Playback controls require the in-app player; they are not a separate background media service on the phone widget (Android Auto still uses `DowntifyAutoService`).
