import { Capacitor, registerPlugin } from '@capacitor/core'
import { watch } from 'vue'

import { authHeaders } from './authSession.js'
import { usePlayer } from './player.js'
import router from '../router'

const WidgetBridge = registerPlugin('WidgetBridge')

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
let lastCoverKey = ''
let lastCoverBase64 = ''
let coverFetchSeq = 0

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

function trackTitle(track) {
  return String(track?.name || track?.title || '').trim()
}

function trackArtist(track) {
  if (!track) return ''
  if (track.artist) return String(track.artist).trim()
  if (Array.isArray(track.artists)) {
    return track.artists
      .map((item) => String(item || '').trim())
      .filter(Boolean)
      .join(', ')
  }
  return ''
}

function trackCoverUrl(track) {
  const cover = String(
    track?.cover ||
      track?.cover_url ||
      track?.coverUrl ||
      track?.album_cover ||
      track?.image_url ||
      ''
  ).trim()
  if (!cover || cover.startsWith('blob:')) return ''
  return cover
}

function blobToDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(reader.error || new Error('read failed'))
    reader.readAsDataURL(blob)
  })
}

async function resizeCoverDataUrl(dataUrl, size = 256) {
  if (typeof document === 'undefined') return dataUrl
  try {
    const img = new Image()
    img.decoding = 'async'
    const loaded = new Promise((resolve, reject) => {
      img.onload = () => resolve()
      img.onerror = () => reject(new Error('image load failed'))
    })
    img.src = dataUrl
    await loaded
    const canvas = document.createElement('canvas')
    canvas.width = size
    canvas.height = size
    const ctx = canvas.getContext('2d')
    if (!ctx) return dataUrl
    const scale = Math.max(size / img.width, size / img.height)
    const w = img.width * scale
    const h = img.height * scale
    ctx.drawImage(img, (size - w) / 2, (size - h) / 2, w, h)
    return canvas.toDataURL('image/jpeg', 0.85)
  } catch {
    return dataUrl
  }
}

async function resolveCoverBase64(coverUrl) {
  if (!coverUrl) {
    lastCoverKey = ''
    lastCoverBase64 = ''
    return ''
  }
  if (coverUrl === lastCoverKey && lastCoverBase64) {
    return lastCoverBase64
  }

  const seq = ++coverFetchSeq
  try {
    const res = await fetch(coverUrl, {
      headers: { ...authHeaders() },
      credentials: 'include',
    })
    if (!res.ok) return ''
    const blob = await res.blob()
    if (seq !== coverFetchSeq) return lastCoverBase64
    const dataUrl = await blobToDataUrl(blob)
    const resized = await resizeCoverDataUrl(dataUrl)
    if (seq !== coverFetchSeq) return lastCoverBase64
    lastCoverKey = coverUrl
    lastCoverBase64 = resized
    return resized
  } catch {
    return ''
  }
}

async function pushSnapshot() {
  if (!isNativeWidgetHost()) return
  const player = usePlayer()
  const track = player.currentTrack.value
  const coverUrl = trackCoverUrl(track)
  const coverBase64 = track ? await resolveCoverBase64(coverUrl) : ''
  try {
    await WidgetBridge.updateSnapshot({
      title: trackTitle(track),
      artist: trackArtist(track),
      playing: Boolean(player.isPlaying.value),
      hasTrack: Boolean(track),
      coverUrl,
      coverBase64,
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
    [() => player.currentTrack.value, () => player.isPlaying.value],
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
