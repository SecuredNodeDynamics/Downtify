import { Capacitor, CapacitorHttp } from '@capacitor/core'

import {
  deletePersistedImage,
  readPersistedImage,
  writePersistedImage,
} from './imageDiskCache.js'
import {
  buildApiBaseUrl,
  getServerConfig,
  isCapacitorNative,
} from './serverConnection.js'
import { authHeaders } from './authSession.js'

const urlCache = new Map()
const sourceCache = new Map()
const preloadPromises = new Map()
const queuedPreloadKeys = new Set()
const batchQueue = []
let batchWorkersRunning = 0

// Cap how many cover/network image fetches hit the backend at once. Library
// grids can otherwise stampede /cover and starve audio on the embedded APK.
const COVER_FETCH_LIMIT = isCapacitorNative() ? 3 : 6
let coverFetchesRunning = 0
const coverFetchWaiters = []

function withCoverFetchSlot(task) {
  return new Promise((resolve, reject) => {
    const run = () => {
      coverFetchesRunning += 1
      Promise.resolve()
        .then(task)
        .then(resolve, reject)
        .finally(() => {
          coverFetchesRunning -= 1
          const next = coverFetchWaiters.shift()
          if (next) next()
        })
    }
    if (coverFetchesRunning < COVER_FETCH_LIMIT) run()
    else coverFetchWaiters.push(run)
  })
}

function base64ToBlob(base64, mimeType) {
  const encoded = String(base64 || '').replace(/^data:[^;,]+;base64,/i, '')
  const binary = atob(encoded)
  const len = binary.length
  const bytes = new Uint8Array(len)
  for (let i = 0; i < len; i += 1) {
    bytes[i] = binary.charCodeAt(i)
  }
  return new Blob([bytes], { type: mimeType || 'image/jpeg' })
}

function isApiImagePath(pathname) {
  const path = String(pathname || '')
  return (
    path === '/api/image-proxy' ||
    path.startsWith('/api/library/') ||
    path.startsWith('/api/metadata/')
  )
}

/**
 * Bare <img> tags cannot attach Authorization Bearer tokens. Capacitor clients
 * authenticate via localStorage tokens (login goes through CapacitorHttp, so
 * Set-Cookie often never lands in the WebView jar). Force those /api/ image
 * URLs through CapacitorHttp/fetch with auth headers instead of a direct src.
 */
export function requiresAuthenticatedImageFetch(url) {
  const value = String(url || '').trim()
  if (!value || value.startsWith('data:') || value.startsWith('blob:')) {
    return false
  }
  try {
    const parsed = new URL(value, 'http://downtify.local')
    return isApiImagePath(parsed.pathname)
  } catch {
    return false
  }
}

export function canLoadImageDirectly(url) {
  const value = String(url || '').trim()
  if (!value || value.startsWith('data:') || value.startsWith('blob:')) {
    return true
  }
  // Always authenticate /api/ artwork fetches. Even on web with cookies, a
  // custom remote server origin won't receive the session cookie on <img>.
  if (requiresAuthenticatedImageFetch(value)) return false
  if (!isCapacitorNative()) return true
  try {
    const target = new URL(value)
    const server = new URL(buildApiBaseUrl(getServerConfig()))
    return target.origin === server.origin
  } catch {
    return false
  }
}

function persistImageInBackground(url) {
  if (!isCapacitorNative()) return
  const run = () => {
    void persistLoadedImage(url)
  }
  if (typeof window !== 'undefined' && 'requestIdleCallback' in window) {
    window.requestIdleCallback(run, { timeout: 5000 })
  } else {
    setTimeout(run, 1000)
  }
}

async function fetchDirectImageBlob(url) {
  return withCoverFetchSlot(async () => {
    try {
      const response = await fetch(url, { credentials: 'omit' })
      if (response.ok) return await response.blob()
    } catch {
      // Fall back to the native HTTP bridge below.
    }
    return fetchImageBlob(url)
  })
}

export async function persistLoadedImage(url) {
  const value = String(url || '').trim()
  if (!value || !canLoadImageDirectly(value)) return ''

  const existing = await readPersistedImage(value)
  if (existing) {
    const blobUrl = URL.createObjectURL(existing)
    rememberResolvedUrl(value, blobUrl)
    return blobUrl
  }

  try {
    const blob = await fetchDirectImageBlob(value)
    await writePersistedImage(value, blob)
    const blobUrl = URL.createObjectURL(blob)
    rememberResolvedUrl(value, blobUrl)
    return blobUrl
  } catch {
    return ''
  }
}

function contentTypeFromHeaders(headers = {}) {
  const raw =
    headers['Content-Type'] ||
    headers['content-type'] ||
    headers['Content-type'] ||
    ''
  return String(raw).split(';')[0].trim() || 'image/jpeg'
}

async function fetchImageBlob(url) {
  const response = await CapacitorHttp.get({
    url,
    responseType: 'blob',
    connectTimeout: 15000,
    readTimeout: 20000,
    headers: authHeaders(),
  })
  if (response.status < 200 || response.status >= 300) {
    throw new Error(`HTTP ${response.status}`)
  }
  const mime = contentTypeFromHeaders(response.headers)
  if (response.data instanceof Blob) return response.data
  if (response.data instanceof ArrayBuffer) {
    return new Blob([response.data], { type: mime })
  }
  return base64ToBlob(response.data, mime)
}

const PROXY_IMAGE_HOST_SUFFIXES = [
  'scdn.co',
  'spotifycdn.com',
  'googleusercontent.com',
  'ggpht.com',
  'ytimg.com',
  'mzstatic.com',
]

export function backendImageProxyUrl(url) {
  try {
    const target = new URL(url)
    const host = target.hostname.toLowerCase()
    const allowed = PROXY_IMAGE_HOST_SUFFIXES.some(
      (suffix) => host === suffix || host.endsWith(`.${suffix}`)
    )
    if (!allowed) return ''
    const base = buildApiBaseUrl(getServerConfig())
    return `${base}/api/image-proxy?${new URLSearchParams({ url })}`
  } catch {
    return ''
  }
}

async function fetchWithBrowser(url) {
  const response = await fetch(url, { credentials: 'omit' })
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`)
  }
  const blob = await response.blob()
  return URL.createObjectURL(blob)
}

export function buildCoverSourceKey(src, fallbacks = []) {
  return [src, ...(fallbacks || [])]
    .map((url) => String(url || '').trim())
    .filter(Boolean)
    .join('\0')
}

export function getCachedCoverDisplay(sourceKey) {
  const key = String(sourceKey || '').trim()
  if (!key) return null
  const cached = sourceCache.get(key) || null
  if (cached?.failed && Date.now() - Number(cached.failedAt || 0) > 30_000) {
    sourceCache.delete(key)
    return null
  }
  return cached
}

export function rememberCoverDisplay(sourceKey, displaySrc, failed = false) {
  const key = String(sourceKey || '').trim()
  if (!key) return
  const entry = {
    displaySrc: String(displaySrc || ''),
    failed: Boolean(failed),
  }
  if (failed) entry.failedAt = Date.now()
  sourceCache.set(key, entry)
}

export function invalidateFailedCoverDisplays() {
  for (const [key, value] of sourceCache.entries()) {
    if (value?.failed) sourceCache.delete(key)
  }
}

function urlMatchesArtistFolder(url, artistName) {
  const value = String(url || '').trim()
  const name = String(artistName || '').trim()
  if (!value || !name) return false
  if (
    !value.includes('artist-images/folder-preview') &&
    !value.includes('/api/library/artist-cover')
  ) {
    return false
  }
  try {
    const parsed = new URL(value, 'http://downtify.local')
    const folder = parsed.searchParams.get('folder') || ''
    return folder === name
  } catch {
    return value.includes(`folder=${encodeURIComponent(name)}`)
  }
}

/** Drop cached artist-folder cover URLs after a manual image repair/replace. */
export async function invalidateArtistCoverCaches(artistName = '') {
  const name = String(artistName || '').trim()
  if (!name) return

  for (const key of [...urlCache.keys()]) {
    if (urlMatchesArtistFolder(key, name)) {
      urlCache.delete(key)
      preloadPromises.delete(key)
      await deletePersistedImage(key)
    }
  }

  for (const [key, value] of sourceCache.entries()) {
    const display = String(value?.displaySrc || '')
    if (
      key.includes(name) ||
      urlMatchesArtistFolder(display, name) ||
      display.includes(name)
    ) {
      sourceCache.delete(key)
    }
  }
}

function onEmbeddedServerReady() {
  invalidateFailedCoverDisplays()
}

if (typeof window !== 'undefined') {
  window.addEventListener(
    'downtify-embedded-server-ready',
    onEmbeddedServerReady
  )
}

function rememberResolvedUrl(url, resolved) {
  const value = String(url || '').trim()
  const display = String(resolved || '').trim()
  if (!value || !display) return
  urlCache.set(value, display)
}

function preloadHttpImage(url) {
  const value = String(url || '').trim()
  if (!value) return Promise.resolve('')
  if (urlCache.has(value)) return Promise.resolve(urlCache.get(value))

  const pending = preloadPromises.get(value)
  if (pending) return pending

  const promise = withCoverFetchSlot(
    () =>
      new Promise((resolve, reject) => {
        const image = new Image()
        image.decoding = 'async'
        image.referrerPolicy = 'no-referrer'
        image.onload = () => {
          rememberResolvedUrl(value, value)
          persistImageInBackground(value)
          resolve(value)
        }
        image.onerror = () =>
          reject(new Error(`Failed to preload image: ${value}`))
        image.src = value
      })
  )
    .catch((error) => {
      preloadPromises.delete(value)
      throw error
    })
    .finally(() => {
      preloadPromises.delete(value)
    })

  preloadPromises.set(value, promise)
  return promise
}

async function fetchAuthenticatedBrowserBlob(url) {
  const response = await fetch(url, {
    credentials: 'include',
    headers: authHeaders(),
  })
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`)
  }
  return response.blob()
}

export async function resolveImageSrc(url) {
  const value = String(url || '').trim()
  if (!value) return ''

  if (value.startsWith('data:') || value.startsWith('blob:')) {
    rememberResolvedUrl(value, value)
    return value
  }

  const cached = urlCache.get(value)
  if (cached) return cached

  if (!isCapacitorNative()) {
    // Serve a previously persisted copy first. The browser/WebView HTTP cache
    // is volatile and frequently evicted between sessions, which made covers
    // blank out and reload slowly after the app was closed and reopened. The
    // IndexedDB-backed disk cache survives restarts, so prefer it and fall back
    // to a normal network load (which repopulates the disk cache) on a miss.
    try {
      const persisted = await readPersistedImage(value)
      if (persisted) {
        const blobUrl = URL.createObjectURL(persisted)
        rememberResolvedUrl(value, blobUrl)
        return blobUrl
      }
    } catch (error) {
      console.warn('Failed to read persisted image:', value, error)
    }

    // /api/ artwork may require Authorization when the page origin differs from
    // the API host. Fetch with headers/cookies and display a blob URL instead of
    // relying on a bare <img>/Image() preload.
    if (requiresAuthenticatedImageFetch(value)) {
      try {
        const blob = await withCoverFetchSlot(() =>
          fetchAuthenticatedBrowserBlob(value)
        )
        void writePersistedImage(value, blob)
        const blobUrl = URL.createObjectURL(blob)
        rememberResolvedUrl(value, blobUrl)
        return blobUrl
      } catch (error) {
        console.warn('Failed to load authenticated image:', value, error)
        return ''
      }
    }

    try {
      await preloadHttpImage(value)
      return urlCache.get(value) || value
    } catch (error) {
      console.warn('Failed to preload image:', value, error)
      return ''
    }
  }

  if (canLoadImageDirectly(value)) {
    try {
      const persisted = await readPersistedImage(value)
      if (persisted) {
        const blobUrl = URL.createObjectURL(persisted)
        rememberResolvedUrl(value, blobUrl)
        return blobUrl
      }
      // Show the direct URL now, but cache the bytes in the background so the
      // next load is an instant blob from disk instead of re-hitting the
      // (slow, on embedded Android) server.
      rememberResolvedUrl(value, value)
      persistImageInBackground(value)
      return value
    } catch (error) {
      console.warn('Failed to load direct image on native:', value, error)
      return value
    }
  }

  try {
    if (Capacitor.isNativePlatform()) {
      const persisted = await readPersistedImage(value)
      if (persisted) {
        const blobUrl = URL.createObjectURL(persisted)
        rememberResolvedUrl(value, blobUrl)
        return blobUrl
      }

      try {
        const blob = await withCoverFetchSlot(() => fetchImageBlob(value))
        void writePersistedImage(value, blob)
        const blobUrl = URL.createObjectURL(blob)
        rememberResolvedUrl(value, blobUrl)
        return blobUrl
      } catch (directError) {
        const proxyUrl = backendImageProxyUrl(value)
        if (!proxyUrl) throw directError
        const blob = await withCoverFetchSlot(() => fetchImageBlob(proxyUrl))
        void writePersistedImage(value, blob)
        const blobUrl = URL.createObjectURL(blob)
        rememberResolvedUrl(value, blobUrl)
        return blobUrl
      }
    }

    const blobUrl = await fetchWithBrowser(value)
    rememberResolvedUrl(value, blobUrl)
    return blobUrl
  } catch (error) {
    console.warn('Failed to load image on native:', value, error)
    // Do not cache a failed direct URL as resolved. A later retry may succeed
    // through native HTTP or the backend proxy after connectivity/server
    // startup recovers.
    return ''
  }
}

export async function resolveNativeImageSrc(url) {
  return resolveImageSrc(url)
}

export async function preloadCoverSources({ src, fallbacks = [] } = {}) {
  const urls = [src, ...(fallbacks || [])]
    .map((url) => String(url || '').trim())
    .filter(Boolean)
  if (!urls.length) return ''

  const sourceKey = buildCoverSourceKey(src, fallbacks)
  const cached = getCachedCoverDisplay(sourceKey)
  if (cached?.displaySrc && !cached.failed) {
    return cached.displaySrc
  }

  for (const url of urls) {
    try {
      const resolved = await resolveImageSrc(url)
      if (resolved) {
        rememberCoverDisplay(sourceKey, resolved, false)
        if (canLoadImageDirectly(url) && !resolved.startsWith('blob:')) {
          void persistLoadedImage(url)
        }
        return resolved
      }
    } catch {
      // Try the next fallback candidate.
    }
  }

  return ''
}

let coverWarmPaused = false

export function setCoverWarmPaused(paused) {
  coverWarmPaused = Boolean(paused)
  if (coverWarmPaused) cancelPendingCoverPreloads()
}

export function isCoverWarmPaused() {
  return coverWarmPaused
}

export function preloadCoverSourcesBatch(
  entries = [],
  { limit = 24, concurrency = 4 } = {}
) {
  if (document.visibilityState === 'hidden' || coverWarmPaused) return

  const queue = (entries || [])
    .map((entry) => ({
      src: entry?.src || '',
      fallbacks: entry?.fallbacks || [],
    }))
    .filter((entry) => entry.src || entry.fallbacks.length)
    .slice(0, Math.max(0, limit))

  for (const entry of queue) {
    const key = buildCoverSourceKey(entry.src, entry.fallbacks)
    const cached = getCachedCoverDisplay(key)
    if (!key || queuedPreloadKeys.has(key) || (cached && !cached.failed))
      continue
    queuedPreloadKeys.add(key)
    batchQueue.push({ ...entry, key })
  }

  const workerLimit = Math.max(
    1,
    Math.min(concurrency, isCapacitorNative() ? 2 : 3)
  )
  while (batchWorkersRunning < workerLimit && batchQueue.length) {
    batchWorkersRunning += 1
    void (async () => {
      while (
        batchQueue.length &&
        document.visibilityState !== 'hidden' &&
        !coverWarmPaused
      ) {
        const entry = batchQueue.shift()
        try {
          await preloadCoverSources(entry)
        } catch {
          // Ignore individual preload failures.
        } finally {
          queuedPreloadKeys.delete(entry.key)
        }
        await new Promise((resolve) => setTimeout(resolve, 16))
      }
      batchWorkersRunning -= 1
      if (
        batchQueue.length &&
        document.visibilityState !== 'hidden' &&
        !coverWarmPaused
      ) {
        preloadCoverSourcesBatch([], { concurrency: workerLimit })
      }
    })()
  }
}

export function cancelPendingCoverPreloads() {
  while (batchQueue.length) {
    const entry = batchQueue.pop()
    if (entry?.key) queuedPreloadKeys.delete(entry.key)
  }
}

export function clearNativeImageCache() {
  cancelPendingCoverPreloads()
  for (const blobUrl of urlCache.values()) {
    if (blobUrl.startsWith('blob:')) {
      URL.revokeObjectURL(blobUrl)
    }
  }
  urlCache.clear()
  sourceCache.clear()
  preloadPromises.clear()
  void import('./imageDiskCache.js').then(({ clearPersistedImageCache }) =>
    clearPersistedImageCache()
  )
}
