---
icon: lucide/layout-dashboard
---

# Android home-screen widget

The Downtify APK includes a home-screen widget that mixes:

- **Now playing** — title, artist, cover, previous / play-pause / next
- **Downloads** — active queue count and current progress label
- **Quick launch** — Search, Library, Queue, Monitor

## Add it

1. Long-press the Android home screen → **Widgets**
2. Find **Downtify**
3. Place the widget (about 4×2 cells; resizable)

Open the app once after installing/updating so the widget can sync status.

## How it works

While the app is running (or recently was), the WebView pushes a snapshot to native SharedPreferences via the `WidgetBridge` plugin. Widget buttons open Downtify with a `downtify://open/…` deep link and queue a play/pause/skip or navigation action for the SPA.

Playback controls require the in-app player; they are not a separate background media service on the phone widget (Android Auto still uses `DowntifyAutoService`).
