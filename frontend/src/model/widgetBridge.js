import { Capacitor, registerPlugin } from '@capacitor/core'
import { watch } from 'vue'

import { authStatus } from './authSession.js'
import { useProgressTracker } from './download.js'
import { usePlayer } from './player.js'
import router from '../router'
import { needsServerConnection } from './serverConnection.js'

const WidgetBridge = registerPlugin('WidgetBridge')
const progressTracker = useProgressTracker()

const ROUTE_NAMES = {
  home: 'Home',
  search: 'Search',
  library: 'List',
  list: 'List',
  download: 'Download',
  downloads: 'Download',
  queue: 'Download',
  monitor: 'Monitor',
  player: 'Player',
  health: 'Health',
  settings: 'Settings',
}

let started = false
let pushTimer = 0

function isNativeWidgetHost() {
  try {
    return (
      Capacitor.isNativePlatform() &&
      Boolean(Capacitor.isPluginAvailable?.('WidgetBridge'))
    )
  } catch {
    return false
  }
}

function queueSummary() {
  const items = Array.isArray(progressTracker.downloadQueue.value)
    ? progressTracker.downloadQueue.value
    : []
  const active = items.filter(
    (item) => item && !item.isDownloaded?.() && !item.isErrored?.()
  )
  const downloading = active.find((item) => item.isDownloading?.())
  let label = ''
  if (downloading) {
    const pct = Math.round(Number(downloading.progress) || 0)
    const title = downloading.song?.name || downloading.song?.title || ''
    label = pct > 0 ? `${pct}% ${title}`.trim() : String(title || 'Downloading')
  }
  return { count: active.length, label }
}

async function pushSnapshot() {
  if (!isNativeWidgetHost()) return
  const player = usePlayer()
  const track = player.currentTrack.value
  const { count, label } = queueSummary()
  const cover =
    track?.cover_url ||
    track?.coverUrl ||
    track?.album_cover ||
    track?.image_url ||
    ''
  try {
    await WidgetBridge.updateSnapshot({
      title: track?.name || track?.title || '',
      artist:
        track?.artist ||
        (Array.isArray(track?.artists) ? track.artists.join(', ') : '') ||
        '',
      playing: Boolean(player.isPlaying.value),
      hasTrack: Boolean(track),
      queueCount: count,
      queueLabel: label,
      serverOk: !needsServerConnection(),
      coverUrl: String(cover || ''),
    })
  } catch {
    // Widget plugin unavailable in web / premature bridge.
  }
}

function schedulePush() {
  if (pushTimer) window.clearTimeout(pushTimer)
  pushTimer = window.setTimeout(() => {
    pushTimer = 0
    void pushSnapshot()
  }, 250)
}

function applyWidgetAction(detail = {}) {
  const action = String(detail.action || '').trim()
  const route = String(detail.route || '').trim().toLowerCase()
  const player = usePlayer()

  if (action === 'toggle') {
    void player.toggle?.()
    return
  }
  if (action === 'next') {
    void player.next?.()
    return
  }
  if (action === 'prev') {
    void player.prev?.()
    return
  }
  if (action === 'open' || route) {
    const name = ROUTE_NAMES[route] || ROUTE_NAMES[action] || null
    if (name) {
      void router.push({ name }).catch(() => {})
    }
  }
}

async function consumeNativePending() {
  if (!isNativeWidgetHost()) return
  try {
    const pending = await WidgetBridge.consumePending()
    if (pending?.action || pending?.route) {
      applyWidgetAction(pending)
      // Clear after handling so MainActivity's mirrored prefs don't replay.
      await WidgetBridge.consumePending()
    }
  } catch {
    // ignore
  }
}

export function startWidgetBridge() {
  if (started || !isNativeWidgetHost()) return
  started = true

  const player = usePlayer()
  watch(
    [
      () => player.currentTrack.value,
      () => player.isPlaying.value,
      progressTracker.downloadQueue,
      progressTracker.activeDownloadCount,
      () => authStatus.value.user,
    ],
    () => schedulePush(),
    { deep: true }
  )

  window.addEventListener('downtify-widget', (event) => {
    applyWidgetAction(event?.detail || {})
    // Consume so a later resume does not repeat the same action.
    void WidgetBridge.consumePending().catch(() => {})
    schedulePush()
  })

  void consumeNativePending()
  schedulePush()
  window.setInterval(() => {
    void pushSnapshot()
    void consumeNativePending()
  }, 15000)
}
