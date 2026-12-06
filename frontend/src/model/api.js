// small file used as placeholder/settings for API calls via axios to server-side
import axios from 'axios' // used to connect to server backend in ./server folder
import {
  buildApiBaseUrl,
  buildWsUrl,
  getCurrentPageServerUrl,
  getServerConfig,
  isCapacitorNative,
  needsServerConnection,
  usesCustomServerUrl,
} from './serverConnection.js'
import { failOverToPublicServerRoute } from './serverRouteAuto.js'
import { libraryCoverFolders } from './library.js'
import {
  hydrateLibraryFromPersistence,
  notifyLibraryChanged,
  persistLibraryCache,
  refreshLibraryInBackground as refreshLibrarySession,
  resetLibraryPrefetch,
  startLibraryPrefetch,
} from './librarySession.js'
import {
  invalidateArtistCoverCaches,
  isCoverWarmPaused,
  preloadCoverSourcesBatch,
} from './imageLoader.js'
import {
  getBundledAppVersion,
  getInstalledClientVersionSync,
  resolveNativeInstalledVersion,
  sanitizeStoredVersions,
  writeCachedServerVersion,
} from './appVersion.js'

import { v4 as uuidv4 } from 'uuid'
import {
  applyAuthStatus,
  authHeaders,
  authStatus,
  clearAuthToken,
  getStoredAuthToken,
  markAuthUnauthorized,
  shouldMarkAuthUnauthorized,
  ready as authReady,
  storeAuthToken,
} from './authSession.js'
import {
  loadProfileBundle,
  notifyProfileSynced,
  storeProfileBundle,
} from './profileSync.js'
import {
  capacitorAxiosAdapter,
  shouldUseNativeHttpAdapter,
} from './nativeHttp.js'

const API = axios.create({ timeout: 20000 })

API.interceptors.request.use((config) => {
  config.baseURL = buildApiBaseUrl(getServerConfig())
  const headers = authHeaders()
  if (headers.Authorization) {
    config.headers = config.headers || {}
    config.headers.Authorization = headers.Authorization
  }
  if (shouldUseNativeHttpAdapter(config)) {
    config.adapter = capacitorAxiosAdapter
  }
  return config
})

API.interceptors.response.use(
  (response) => response,
  (error) => {
    const config = error?.config
    const status = error?.response?.status
    if (shouldMarkAuthUnauthorized(status, config)) {
      markAuthUnauthorized()
    }
    const canRetryCurrentPage =
      config &&
      !config.__downtifyRetriedCurrentPage &&
      !error?.response &&
      !isCapacitorNative() &&
      usesCustomServerUrl()
    const currentPageUrl = canRetryCurrentPage ? getCurrentPageServerUrl() : ''
    if (currentPageUrl) {
      config.__downtifyRetriedCurrentPage = true
      config.baseURL = currentPageUrl
      return API.request(config)
    }
    const canFailOver =
      config &&
      !config.__downtifyRouteFailOver &&
      !error?.response &&
      isCapacitorNative()
    if (canFailOver && failOverToPublicServerRoute()) {
      config.__downtifyRouteFailOver = true
      config.baseURL = buildApiBaseUrl(getServerConfig())
      reconnectBackend()
      return API.request(config)
    }
    return Promise.reject(error)
  }
)

const sessionID = uuidv4()

const SEMVER = /^\d+\.\d+\.\d+$/

let wsConnection = null
let wsMessageHandler = null
let wsErrorHandler = null

function isValidVersion(value) {
  return typeof value === 'string' && SEMVER.test(value.trim())
}

function isJsonObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function sanitizeStoredVersion() {
  sanitizeStoredVersions()
}

function isBrowserOnApiRoute() {
  if (typeof window === 'undefined') return false
  return /^\/api(?:\/|$)/.test(window.location?.pathname || '')
}

function reloadAppShell() {
  if (typeof window === 'undefined') return
  if (isBrowserOnApiRoute()) {
    window.location.replace('/')
    return
  }
  window.location.reload()
}

function attachWebSocketHandlers(socket) {
  socket.onopen = (event) => {
    console.log('websocket connection opened', event)
    // If library_files_ready fired while we were disconnected, reconcile now.
    void getLibraryFilesStatus()
      .then((res) => {
        const count = Number(res?.data?.count) || 0
        if (count > 0) notifyLibraryChanged()
      })
      .catch(() => {})
  }
  socket.onmessage = (event) => {
    try {
      wsMessageHandler?.(event)
    } catch (error) {
      console.warn('WebSocket message handler failed:', error)
    }
  }
  socket.onerror = (event) => {
    wsErrorHandler?.(event)
  }
}

function ensureWebSocket() {
  if (needsServerConnection()) {
    if (wsConnection) {
      wsConnection.close()
      wsConnection = null
    }
    return null
  }

  const url = buildWsUrl(getServerConfig(), sessionID, getStoredAuthToken())
  if (wsConnection && wsConnection.url === url) {
    return wsConnection
  }

  if (wsConnection) {
    wsConnection.close()
  }

  try {
    wsConnection = new WebSocket(url)
    attachWebSocketHandlers(wsConnection)
  } catch (error) {
    console.warn('Could not open websocket:', error)
    wsConnection = null
  }
  return wsConnection
}

function getVersion({ prefetch = false } = {}) {
  if (needsServerConnection()) return Promise.resolve('')

  if (!versionRequest) {
    versionRequest = API.get('/api/version')
      .then((res) => {
        const version = String(res.data ?? '').trim()
        if (!isValidVersion(version)) {
          console.warn(
            'Ignoring invalid /api/version response (is the backend running?)'
          )
          return ''
        }
        if (isCapacitorNative()) {
          writeCachedServerVersion(version)
          return version
        }
        writeCachedServerVersion(version)
        const prevItem = localStorage.getItem('version')
        console.log('Backend version: ', version)
        localStorage.setItem('version', version)
        if (isValidVersion(prevItem) && prevItem !== version) {
          reloadAppShell()
        } else if (isBrowserOnApiRoute()) {
          reloadAppShell()
        }
        return version
      })
      .catch((error) => {
        console.error(error)
        console.log('Error getting version; keeping last known version')
        return ''
      })
      .finally(() => {
        versionRequest = null
      })
  }

  return versionRequest.then((version) => {
    if (prefetch) prefetchLibrary()
    return version
  })
}

sanitizeStoredVersion()
let backendSessionStarted = false
let versionRequest = null

function search(query) {
  return API.get('/api/songs/search', { params: { query } })
}

function getArtist(params = {}) {
  return API.get('/api/artist', {
    params: {
      browse_id: params.browseId || params.browse_id || '',
      q: params.q || params.name || '',
    },
    timeout: 45000,
  })
}

function open(songURL) {
  return API.get('/api/song/url', { params: { url: songURL } })
}

function openYoutubeAlbum(browseId) {
  return API.get('/api/album/youtube', {
    params: { browse_id: browseId },
    timeout: 45000,
  })
}

function download(songURL) {
  const url = typeof songURL === 'string' ? songURL : songURL.url
  const hints = typeof songURL === 'string' ? undefined : songURL
  return API.post('/api/download/url', hints, {
    params: { url, client_id: sessionID },
    timeout: 0,
  })
}

function downloadBatch(payload) {
  return API.post('/api/download/batch', payload)
}

function preview(songURL) {
  const url = typeof songURL === 'string' ? songURL : songURL.url
  return API.get('/api/preview', { params: { url } })
}

function audioPreview(song) {
  return API.post('/api/preview/audio', song)
}

function check_for_update(refresh = false) {
  return API.get('/api/check_update', { params: { refresh } })
}

function updateApp() {
  return API.post('/api/update')
}

function getAppVersion() {
  return API.get('/api/version')
}

function getHealth() {
  return API.get('/api/health')
}

function getSummary() {
  return API.get('/api/summary')
}

function startDuplicateScan() {
  return API.post('/api/metadata/duplicates/scan', {})
}

function getDuplicateScanStatus() {
  return API.get('/api/metadata/duplicates/status')
}

function scanLibraryDuplicatesSync() {
  // Compatibility path for older servers without /scan + /status.
  return API.get('/api/metadata/duplicates', { timeout: 120000 })
}

function deleteLibraryDuplicates(files) {
  return API.post('/api/metadata/duplicates/delete', { files })
}

function startMetadataScan(limit = 100, reset = false, scanAll = false) {
  return API.post('/api/metadata/scan', { limit, reset, all: scanAll })
}

function getMetadataScanStatus() {
  return API.get('/api/metadata/scan/status')
}

function applyMetadata(file, candidate = null) {
  return API.post('/api/metadata/apply', {
    file,
    candidate: candidate && typeof candidate === 'object' ? candidate : null,
  })
}

function scanArtistImages(limit = 50, scanAll = false, reset = false) {
  return API.post('/api/metadata/artist-images/scan', {
    limit,
    all: scanAll,
    reset,
  })
}

function getArtistImageScanStatus() {
  return API.get('/api/metadata/artist-images/status')
}

function scanAlbumImages(limit = 50, scanAll = false, reset = false) {
  return API.post('/api/metadata/album-images/scan', {
    limit,
    all: scanAll,
    reset,
  })
}

function getAlbumImageScanStatus() {
  return API.get('/api/metadata/album-images/status')
}

function getAlbumImageOptions(file, options = {}) {
  const params = { file }
  if (options.album) params.album = options.album
  if (options.artist) params.artist = options.artist
  return API.get('/api/metadata/album-images/options', {
    params,
    timeout: 120000,
  })
}

function applyAlbumImage(file, candidate = null, files = []) {
  return API.post('/api/metadata/album-images/apply', {
    file,
    files: Array.isArray(files) ? files : [],
    candidate: candidate && typeof candidate === 'object' ? candidate : null,
  })
}

function scanArtistTags(limit = 100, scanAll = false, reset = false) {
  return API.post('/api/metadata/artist-tags/scan', {
    limit,
    all: scanAll,
    reset,
  })
}

function getArtistTagScanStatus() {
  return API.get('/api/metadata/artist-tags/status')
}

function applyArtistTags(file, artists = []) {
  return API.post('/api/metadata/artist-tags/apply', {
    file,
    artists: Array.isArray(artists) ? artists : [],
  })
}

function getArtistImageOptions(item) {
  return API.get('/api/metadata/artist-images/options', {
    params: {
      artist: item.artist || item.name,
      file: item.file || '',
      folder: item.folder || '',
      jellyfin_artist_id: item.jellyfin_artist_id || '',
    },
    timeout: 120000,
  })
}

function applyArtistImage(item, selection = {}) {
  return API.post(
    '/api/metadata/artist-images/apply',
    {
      file: item.file,
      artist: item.artist || item.name,
      artist_id: item.artist_id,
      folder: item.folder,
      jellyfin_artist_id:
        selection.jellyfin_artist_id || item.jellyfin_artist_id || '',
      image_url: selection.image_url || '',
      selected_option_id: selection.id || '',
    },
    { timeout: 120000 }
  )
}

function getRepairLog(limit = 25) {
  return API.get('/api/metadata/repair-log', { params: { limit } })
}

function encodePath(fileName) {
  // Encode each path segment individually so '/' separators survive —
  // playlist downloads land under '<playlist>/<song>.mp3' and we need
  // the URL to hit '/downloads/<playlist>/<song>.mp3' literally.
  return String(fileName || '')
    .split('/')
    .map(encodeURIComponent)
    .join('/')
}

function downloadFileURL(fileName) {
  const path = `/downloads/${encodePath(fileName)}`
  if (isCapacitorNative() || usesCustomServerUrl()) {
    return `${buildApiBaseUrl(getServerConfig())}${path}`
  }
  return path
}

// Grids and lists only ever show covers at small sizes, so request downscaled
// thumbnails by default. This dramatically cuts transfer + decode time on the
// embedded Android (loopback) backend where full-resolution embedded artwork
// (often 1000x1000+) made the library feel slow. The full-screen player asks
// for a larger size, and metadata editing uses the original (size 0).
const DEFAULT_COVER_SIZE = 320
let coverCacheVersion = 0

function withCoverSize(params, size) {
  const value = Number(size)
  if (Number.isFinite(value) && value > 0) {
    params.size = String(Math.round(value))
  }
  if (coverCacheVersion > 0) {
    params.v = String(coverCacheVersion)
  }
  return params
}

function coverFileURL(fileName, size = DEFAULT_COVER_SIZE) {
  const file = String(fileName || '').trim()
  if (!file) return ''
  return apiAssetUrl(
    `/cover?${new URLSearchParams(withCoverSize({ file }, size))}`
  )
}

function coverFolderURL(folderPath, size = DEFAULT_COVER_SIZE) {
  const folder = String(folderPath || '').trim()
  if (!folder) return ''
  return apiAssetUrl(
    `/api/library/artist-cover?${new URLSearchParams(
      withCoverSize({ folder }, size)
    )}`
  )
}

function coverUrlsForLibraryFile(fileName, size = DEFAULT_COVER_SIZE) {
  const urls = [coverFileURL(fileName, size)]
  for (const folder of libraryCoverFolders(fileName)) {
    urls.push(coverFolderURL(folder, size))
  }
  return [...new Set(urls.filter(Boolean))]
}

function coverUrlsForGenreFile(fileName, size = DEFAULT_COVER_SIZE) {
  const urls = []
  for (const folder of libraryCoverFolders(fileName)) {
    urls.push(coverFolderURL(folder, size))
  }
  urls.push(coverFileURL(fileName, size))
  return [...new Set(urls.filter(Boolean))]
}

function coverFallbackUrls(fileName, size = DEFAULT_COVER_SIZE) {
  return coverUrlsForLibraryFile(fileName, size).slice(1)
}

const EMPTY_COVER_SOURCES = Object.freeze({
  src: '',
  fallbacks: Object.freeze([]),
})

const coverSourcesCache = new Map()

function coverSourcesForFile(fileName, size = DEFAULT_COVER_SIZE) {
  const file = String(fileName || '').trim()
  if (!file) return EMPTY_COVER_SOURCES

  const cacheKey = `${size}\0${file}`
  const cached = coverSourcesCache.get(cacheKey)
  if (cached) return cached

  const urls = coverUrlsForLibraryFile(file, size)
  const entry = Object.freeze({
    src: urls[0] || '',
    fallbacks: Object.freeze(urls.slice(1)),
  })
  coverSourcesCache.set(cacheKey, entry)
  return entry
}

function coverSourcesForGenreFile(fileName, size = DEFAULT_COVER_SIZE) {
  const file = String(fileName || '').trim()
  if (!file) return EMPTY_COVER_SOURCES

  const cacheKey = `genre:${size}\0${file}`
  const cached = coverSourcesCache.get(cacheKey)
  if (cached) return cached

  const urls = coverUrlsForGenreFile(file, size)
  const entry = Object.freeze({
    src: urls[0] || '',
    fallbacks: Object.freeze(urls.slice(1)),
  })
  coverSourcesCache.set(cacheKey, entry)
  return entry
}

function coverSourcesForAlbumFile(fileName, size = DEFAULT_COVER_SIZE) {
  const file = String(fileName || '').trim()
  if (!file) return EMPTY_COVER_SOURCES

  const cacheKey = `album:${size}\0${file}`
  const cached = coverSourcesCache.get(cacheKey)
  if (cached) return cached

  const urls = coverUrlsForGenreFile(file, size)
  const entry = Object.freeze({
    src: urls[0] || '',
    fallbacks: Object.freeze(urls.slice(1)),
  })
  coverSourcesCache.set(cacheKey, entry)
  return entry
}

function coverSourcesForArtist(
  artistName,
  previewFiles = [],
  size = DEFAULT_COVER_SIZE
) {
  const name = String(artistName || '').trim()
  const files = (previewFiles || [])
    .map((file) => String(file || '').trim())
    .filter(Boolean)
  const cacheKey = `artist:${size}\0${name}\0${files.join('\0')}`
  const cached = coverSourcesCache.get(cacheKey)
  if (cached) return cached

  const urls = []
  // Prefer a real artist photo (saved as {Artist}/{Artist}.jpg by the
  // downloader / metadata repair) so the artist tile shows a headshot rather
  // than one of the artist's album covers. Falls back to embedded album art
  // when no artist photo exists yet.
  if (name) urls.push(coverFolderURL(name, size))
  for (const file of files) {
    urls.push(...coverUrlsForLibraryFile(file, size))
  }
  const deduped = [...new Set(urls.filter(Boolean))]
  const entry = Object.freeze({
    src: deduped[0] || '',
    fallbacks: Object.freeze(deduped.slice(1)),
  })
  coverSourcesCache.set(cacheKey, entry)
  return entry
}

const NOW_PLAYING_COVER_SIZE_WEB = 640

function mergeCoverSources(primary, secondary) {
  const urls = [
    primary?.src,
    ...(primary?.fallbacks || []),
    secondary?.src,
    ...(secondary?.fallbacks || []),
  ]
    .map((url) => String(url || '').trim())
    .filter(Boolean)
  const deduped = [...new Set(urls)]
  return {
    src: deduped[0] || '',
    fallbacks: Object.freeze(deduped.slice(1)),
  }
}

/**
 * Cover URLs for the full-screen now-playing artwork. On native embedded builds
 * stick to the same 320px thumbnail size used by library grids so the hero art
 * reuses warmed cache entries and avoids unreliable 640px /cover responses.
 */
function coverSourcesForNowPlaying(fileName, { artistName = '' } = {}) {
  const file = String(fileName || '').trim()
  if (!file) return EMPTY_COVER_SOURCES

  const size = isCapacitorNative()
    ? DEFAULT_COVER_SIZE
    : NOW_PLAYING_COVER_SIZE_WEB
  const trackSources = coverSourcesForFile(file, size)
  const artist = String(artistName || '').trim()
  if (!artist) return trackSources

  const artistSources = coverSourcesForArtist(artist, [file], size)
  return Object.freeze(mergeCoverSources(trackSources, artistSources))
}

function clearCoverSourcesCache() {
  coverCacheVersion += 1
  coverSourcesCache.clear()
}

async function invalidateArtistCoverArt(artistName = '') {
  const name = String(artistName || '').trim()
  if (!name) return
  clearCoverSourcesCache()
  await invalidateArtistCoverCaches(name)
  notifyLibraryChanged()
}

function warmLibraryCovers(items = []) {
  const native = isCapacitorNative()
  const entries = []
  const seenArtists = new Set()
  const artistLimit = native ? 20 : 24
  const fileSlice = native ? 12 : 24
  const batchLimit = native ? 28 : 40
  const concurrency = native ? 2 : 4

  for (const item of items) {
    const artist = String(item?.artist || '').trim()
    const file = String(item?.file || '').trim()
    if (!artist || !file || seenArtists.has(artist)) continue
    seenArtists.add(artist)
    entries.push(coverSourcesForArtist(artist, [file]))
    if (seenArtists.size >= artistLimit) break
  }

  for (const item of items.slice(0, fileSlice)) {
    const file = String(item?.file || '').trim()
    if (file) entries.push(coverSourcesForFile(file))
  }

  preloadCoverSourcesBatch(entries, { limit: batchLimit, concurrency })
}

const CDN_IMAGE_HOST_SUFFIXES = [
  'scdn.co',
  'spotifycdn.com',
  'googleusercontent.com',
  'ggpht.com',
  'ytimg.com',
  'mzstatic.com',
]

function isCdnImageUrl(url) {
  try {
    const host = new URL(url).hostname.toLowerCase()
    return CDN_IMAGE_HOST_SUFFIXES.some(
      (suffix) => host === suffix || host.endsWith(`.${suffix}`)
    )
  } catch {
    return false
  }
}

function shouldProxyRemoteImage(url) {
  // Native clients fetch remote artwork through Capacitor's native HTTP bridge
  // (see imageLoader.resolveImageSrc), which reaches CDNs directly at the OS
  // layer. Routing those through the on-device embedded server's
  // /api/image-proxy made search/artist art depend on the embedded Python
  // process doing its own outbound fetches, which is unreliable on Android even
  // when the rest of the app has network. Only the web build proxies CDN images.
  if (isCapacitorNative()) return false
  return isCdnImageUrl(url)
}

// Search results upgrade every YouTube Music / Google thumbnail to 600x600 so
// the full-resolution image is available for album-art embedding on download.
// Rendering those full-size images in tiny list tiles is wasteful — and on the
// embedded Android APK each one is pulled through the Capacitor HTTP bridge as
// base64, so a page of 600x600 covers loads slowly. These CDNs accept a size
// suffix, so request a small thumbnail sized for the tile instead. The original
// (full-res) cover_url is untouched and still used for the actual download.
const GOOGLE_THUMB_HOST_SUFFIXES = ['googleusercontent.com', 'ggpht.com']

function cdnThumbnailUrl(url, size) {
  const value = String(url || '').trim()
  const px = Math.round(Number(size) || 0)
  if (!value || px <= 0) return value
  let host = ''
  try {
    host = new URL(value).hostname.toLowerCase()
  } catch {
    return value
  }
  const isGoogleThumb = GOOGLE_THUMB_HOST_SUFFIXES.some(
    (suffix) => host === suffix || host.endsWith(`.${suffix}`)
  )
  if (!isGoogleThumb) return value
  // Replace an existing "=w600-h600-..." sizing suffix, or append one.
  if (/=w\d+-h\d+/i.test(value)) {
    return value.replace(/=w\d+-h\d+[^/]*$/i, `=w${px}-h${px}-l90-rj`)
  }
  return `${value}=w${px}-h${px}-l90-rj`
}

// Display size for remote search-result thumbnails. Tiles render ~56-64px; 256
// keeps them crisp on high-DPI screens while staying far smaller than 600x600.
const SEARCH_THUMBNAIL_SIZE = 256

function searchCoverUrl(url, size = SEARCH_THUMBNAIL_SIZE) {
  return mediaUrl(cdnThumbnailUrl(url, size))
}

function remoteCoverSources(url, size = SEARCH_THUMBNAIL_SIZE) {
  const remote = cdnThumbnailUrl(url, size)
  if (!remote) return EMPTY_COVER_SOURCES
  if (!/^https?:\/\//i.test(remote)) {
    return Object.freeze({
      src: apiAssetUrl(remote),
      fallbacks: Object.freeze([]),
    })
  }

  const base = buildApiBaseUrl(getServerConfig())
  const proxied = `${base}/api/image-proxy?${new URLSearchParams({
    url: remote,
  })}`
  // Native clients (embedded APK and server-connected) fetch CDN artwork through
  // Capacitor's HTTP bridge. Prefer the direct URL so covers do not depend on the
  // backend's outbound /api/image-proxy fetch, which is unreliable on Android.
  // Web still prefers the proxy for hotlink/CORS-safe <img> loads.
  const urls = isCapacitorNative() ? [remote, proxied] : [proxied, remote]
  return Object.freeze({
    src: urls[0],
    fallbacks: Object.freeze([...new Set(urls.slice(1))]),
  })
}

function mediaUrl(src) {
  const value = String(src || '').trim()
  if (!value) return ''
  let resolved = value
  if (/^https?:\/\//i.test(value)) {
    resolved = value
  } else if (value.startsWith('//')) {
    resolved = `${getServerConfig().PROTOCOL}${value}`
  } else {
    return apiAssetUrl(value)
  }
  if (shouldProxyRemoteImage(resolved)) {
    const base = buildApiBaseUrl(getServerConfig())
    return `${base}/api/image-proxy?${new URLSearchParams({ url: resolved })}`
  }
  return resolved
}

function apiAssetUrl(path) {
  const value = String(path || '').trim()
  if (!value) return ''
  if (/^https?:\/\//i.test(value)) return value
  if (isCapacitorNative() || usesCustomServerUrl()) {
    return `${buildApiBaseUrl(getServerConfig())}${
      value.startsWith('/') ? value : `/${value}`
    }`
  }
  return value.startsWith('/') ? value : `/${value}`
}

function listDownloads() {
  return API.get('/list')
}

function getLibraryFiles({ refresh = false } = {}) {
  return API.get('/api/library/files', {
    timeout: 60000,
    // The unique query value bypasses WebView/proxy GET caches without adding
    // a non-simple request header (which would trigger a CORS preflight for
    // connected-server clients).
    params: refresh ? { refresh: true, _: Date.now() } : {},
  })
}

function getLibraryFilesStatus() {
  return API.get('/api/library/files/status', { timeout: 10000 })
}

async function waitForLibraryFiles({ timeoutMs = 90000 } = {}) {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    try {
      const status = await getLibraryFilesStatus()
      const building = Boolean(status?.data?.building || status?.data?.dirty)
      const count = Number(status?.data?.count) || 0
      if (count > 0) {
        const res = await getLibraryFiles()
        const items = Array.isArray(res.data) ? res.data : []
        if (items.length) return items
      }
      if (!building && count === 0) return []
    } catch {
      // Keep waiting through brief network errors while the cache builds.
    }
    await new Promise((resolve) => setTimeout(resolve, 1500))
  }
  return []
}

function getLibraryStats() {
  return API.get('/api/library/stats')
}

function getSimilarArtists(artist, limit = 8) {
  return API.get('/api/library/similar-artists', {
    params: { artist, limit },
    timeout: 15000,
  })
}

const LRC_TIMESTAMP_RE = /\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]/g

function parseLrcText(text) {
  const lines = []
  for (const rawLine of String(text || '').split(/\r?\n/)) {
    const matches = [...rawLine.matchAll(LRC_TIMESTAMP_RE)]
    if (!matches.length) continue
    const lyric = rawLine.replace(LRC_TIMESTAMP_RE, '').trim()
    if (!lyric) continue
    for (const match of matches) {
      const minutes = Number.parseInt(match[1] || '0', 10)
      const seconds = Number.parseInt(match[2] || '0', 10)
      const fraction = match[3] ? Number.parseFloat(`0.${match[3]}`) : 0
      lines.push({
        time: Math.round((minutes * 60 + seconds + fraction) * 1000) / 1000,
        text: lyric,
      })
    }
  }
  lines.sort((a, b) => a.time - b.time)
  return lines
}

async function getLibraryLyricsSidecar(file) {
  const lrcFile = String(file || '').replace(/\.[^/.]+$/, '.lrc')
  if (!lrcFile || lrcFile === file) {
    return {
      data: { available: false, synced: false, lines: [], plain: '' },
    }
  }
  const res = await axios.get(
    apiAssetUrl(`/downloads/${encodePath(lrcFile)}`),
    {
      responseType: 'text',
      timeout: 10000,
    }
  )
  const text = String(res.data || '')
  const lines = parseLrcText(text)
  return {
    data: {
      available: Boolean(lines.length || text.trim()),
      synced: Boolean(lines.length),
      lines,
      plain: lines.length ? '' : text.trim(),
    },
  }
}

function getLibraryLyrics(file) {
  return API.get('/api/library/lyrics', {
    params: { file },
    timeout: 10000,
    headers: { Accept: 'application/json' },
  })
    .then((res) => {
      if (typeof res.data === 'string') {
        return getLibraryLyricsSidecar(file)
      }
      return res
    })
    .catch(() => {
      return getLibraryLyricsSidecar(file)
    })
}

function checkLibraryOwned(items) {
  return API.post('/api/library/owned', { items }, { timeout: 15000 })
}

function fetchAlbumTrackCounts(browseIds) {
  return API.post('/api/songs/album-track-counts', { browse_ids: browseIds })
}

function getLibraryGenresStatus() {
  return API.get('/api/library/genres/status')
}

function startLibraryGenreRefresh() {
  return API.post('/api/library/genres/refresh', null, { timeout: 15000 })
}

function cancelLibraryGenreRefresh() {
  return API.post('/api/library/genres/cancel', null, { timeout: 15000 })
}

function deleteDownload(file) {
  return API.delete('/delete', { params: { file } })
}

function writePlaylistM3u(payload) {
  return API.post('/api/playlist/m3u', payload)
}

function getQueue() {
  return API.get('/api/queue')
}

function removeQueueItem(songId) {
  return API.delete('/api/queue/item', { params: { song_id: songId } })
}

function clearQueue() {
  return API.delete('/api/queue')
}

function getHistory(limit = 500, reconcile = true) {
  return API.get('/api/history', {
    params: { limit, reconcile },
    timeout: 30000,
  })
}

function reconcileHistory(interruptMinutes = 15) {
  return API.post(
    '/api/history/reconcile',
    {},
    {
      params: { interrupt_minutes: interruptMinutes },
      timeout: 20000,
    }
  )
}

function retryHistoryItem(historyId) {
  return API.post(`/api/history/${historyId}/retry`)
}

function deleteHistoryItem(historyId) {
  return API.post(`/api/history/${historyId}/delete`).catch((error) => {
    if (![404, 405].includes(error?.response?.status)) throw error
    return API.delete(`/api/history/${historyId}`)
  })
}

function clearHistory() {
  return API.delete('/api/history')
}

function getCapabilities() {
  return API.get('/api/capabilities')
}

function getCookiesStatus() {
  return API.get('/api/cookies')
}

// The cookies.txt is sent as the raw request body rather than multipart
// so we don't need FormData handling on either side.
function uploadCookies(file) {
  return API.post('/api/cookies', file, {
    headers: { 'Content-Type': 'text/plain' },
    transformRequest: [(data) => data],
  })
}

function deleteCookies() {
  return API.delete('/api/cookies')
}

function checkCookies() {
  return API.post('/api/cookies/check')
}

function importCookiesFromBrowser(browser) {
  return API.post('/api/cookies/import-browser', { browser })
}

function youtubeSignIn() {
  // Interactive browser window can sit open for several minutes.
  return API.post('/api/cookies/youtube-signin', null, { timeout: 660000 })
}

function getSettings() {
  return API.get('/api/settings', { params: { client_id: sessionID } })
}
function setSettings(settings) {
  return API.post('/api/settings/update', settings, {
    params: { client_id: sessionID },
  })
}

function getJellyfinLibraries(jellyfinUrl, jellyfinApiKey) {
  return API.get('/api/jellyfin/libraries', {
    params: { jellyfin_url: jellyfinUrl, jellyfin_api_key: jellyfinApiKey },
  })
}

function getJellyfinDebug(jellyfinUrl, jellyfinApiKey) {
  return API.get('/api/jellyfin/debug', {
    params: { jellyfin_url: jellyfinUrl, jellyfin_api_key: jellyfinApiKey },
  })
}

function reconcileJellyfinArtists() {
  return API.get('/api/jellyfin/artists/reconcile')
}

function refreshJellyfinLibrary() {
  return API.post('/api/jellyfin/refresh')
}

function ws_onmessage(fn) {
  wsMessageHandler = fn
  ensureWebSocket()
  return fn
}
function ws_onerror(fn) {
  wsErrorHandler = fn
  ensureWebSocket()
  return fn
}

function libraryServerKey() {
  return buildApiBaseUrl(getServerConfig())
}

async function fetchLibraryItemsFromApi({ refresh = false } = {}) {
  const res = await getLibraryFiles({ refresh })
  const items = Array.isArray(res.data) ? res.data : []
  if (items.length || refresh) return items
  // Cold start: the API returns [] while the NFS walk runs off-thread.
  return waitForLibraryFiles()
}

function prefetchLibrary() {
  const promise = startLibraryPrefetch(
    fetchLibraryItemsFromApi,
    libraryServerKey()
  )
  promise?.then((items) => {
    if (items?.length) scheduleCoverWarm(items)
    return items
  })
  return promise
}

function persistAuthResponse(data) {
  if (data?.token) storeAuthToken(data.token)
  applyAuthStatus(data)
  return data
}

async function fetchAuthStatus() {
  const res = await API.get('/api/auth/status')
  persistAuthResponse(res.data)
  authReady.value = true
  return res.data
}

async function fetchAuthProfile() {
  const res = await API.get('/api/auth/profile')
  if (res.data) storeProfileBundle(res.data)
  return res.data
}

async function snapshotProfile() {
  if (!authStatus.value.authenticated) return null
  try {
    return await fetchAuthProfile()
  } catch {
    return null
  }
}

async function syncProfileWithBackend() {
  if (!authStatus.value.authenticated || !authStatus.value.user) return null
  const user = authStatus.value.user
  const cached = loadProfileBundle(user)
  try {
    const res = await API.post('/api/auth/profile/sync', {
      profile_key: cached?.profile_key || user.profile_key || '',
      username: user.username,
      monitors: cached?.monitors || [],
      groups: cached?.groups || [],
    })
    if (res.data?.user) {
      applyAuthStatus({
        ...authStatus.value,
        user: res.data.user,
        authenticated: true,
      })
    }
    if (res.data?.profile) storeProfileBundle(res.data.profile)
    notifyProfileSynced(res.data)
    return res.data
  } catch {
    try {
      const profile = await fetchAuthProfile()
      notifyProfileSynced({ profile })
      return { profile }
    } catch {
      return null
    }
  }
}

async function setupAccount(payload) {
  const res = await API.post('/api/auth/setup', payload)
  persistAuthResponse(res.data)
  authReady.value = true
  backendSessionStarted = false
  await startBackendSession()
  return res.data
}

async function loginAccount(payload) {
  const res = await API.post('/api/auth/login', payload)
  persistAuthResponse(res.data)
  authReady.value = true
  backendSessionStarted = false
  await startBackendSession()
  return res.data
}

async function logoutAccount() {
  try {
    await API.post('/api/auth/logout')
  } catch {
    // still clear the local session
  }
  clearAuthToken()
  applyAuthStatus({
    auth_required: true,
    setup_required: false,
    authenticated: false,
    user: null,
    profiles: authStatus.value.profiles,
  })
  if (wsConnection) {
    wsConnection.close()
    wsConnection = null
  }
}

async function updateAccount(payload) {
  const res = await API.post('/api/auth/me', payload)
  if (res.data?.user) {
    applyAuthStatus({
      ...authStatus.value,
      user: res.data.user,
      authenticated: true,
    })
  }
  return res.data
}

async function createAccount(payload) {
  const res = await API.post('/api/auth/users', payload)
  if (Array.isArray(res.data?.profiles)) {
    applyAuthStatus({
      ...authStatus.value,
      profiles: res.data.profiles,
    })
  }
  return res.data
}

async function updateFamilyAccount(userId, payload) {
  const res = await API.post(`/api/auth/users/${userId}`, payload)
  if (Array.isArray(res.data?.profiles)) {
    applyAuthStatus({
      ...authStatus.value,
      profiles: res.data.profiles,
    })
  }
  return res.data
}

async function deleteAccount(userId) {
  const res = await API.delete(`/api/auth/users/${userId}`)
  if (Array.isArray(res.data?.profiles)) {
    applyAuthStatus({
      ...authStatus.value,
      profiles: res.data.profiles,
    })
  }
  return res.data
}

async function startBackendSession() {
  if (needsServerConnection() || backendSessionStarted) return ''
  backendSessionStarted = true
  if (isCapacitorNative()) {
    void resolveNativeInstalledVersion()
  }
  try {
    await fetchAuthStatus()
  } catch {
    authReady.value = true
  }
  const blocked =
    authStatus.value.setup_required ||
    (authStatus.value.auth_required && !authStatus.value.authenticated)
  if (blocked) return ''
  hydrateLibraryFromPersistence(libraryServerKey())
  await syncProfileWithBackend()
  void import('./settings.js').then((mod) => mod.loadSettings())
  const versionPromise = getVersion({ prefetch: false })
  void prefetchLibrary()
  const version = await versionPromise
  ensureWebSocket()
  return version
}

function scheduleCoverWarm(items) {
  if (isCoverWarmPaused()) return
  const run = () => {
    if (isCoverWarmPaused()) return
    warmLibraryCovers(items)
  }
  if (isCapacitorNative()) {
    if (typeof window !== 'undefined' && 'requestIdleCallback' in window) {
      window.requestIdleCallback(run, { timeout: 8000 })
      return
    }
    window.setTimeout(run, 1500)
    return
  }
  run()
}

function refreshLibraryInBackground(force = false, options = {}) {
  const refresh = Boolean(options.refresh)
  return refreshLibrarySession(() => fetchLibraryItemsFromApi({ refresh }), {
    serverKey: libraryServerKey(),
    force,
    refresh,
  }).then((items) => {
    if (items?.length && options.warmCovers !== false) {
      scheduleCoverWarm(items)
    }
    return items
  })
}

function reconnectBackend() {
  resetLibraryPrefetch()
  backendSessionStarted = false
  void startBackendSession()
  ensureWebSocket()
}

export function isHealthPayload(data) {
  return (
    isJsonObject(data) &&
    typeof data.status === 'string' &&
    isJsonObject(data.tools) &&
    isJsonObject(data.queue) &&
    isJsonObject(data.history)
  )
}

export default {
  search,
  getArtist,
  open,
  openYoutubeAlbum,
  download,
  downloadBatch,
  preview,
  audioPreview,
  downloadFileURL,
  coverFileURL,
  coverFolderURL,
  coverUrlsForLibraryFile,
  coverUrlsForGenreFile,
  coverFallbackUrls,
  coverSourcesForFile,
  coverSourcesForAlbumFile,
  coverSourcesForGenreFile,
  coverSourcesForArtist,
  coverSourcesForNowPlaying,
  clearCoverSourcesCache,
  invalidateArtistCoverArt,
  warmLibraryCovers,
  startBackendSession,
  refreshLibraryInBackground,
  libraryServerKey,
  apiAssetUrl,
  mediaUrl,
  searchCoverUrl,
  remoteCoverSources,
  listDownloads,
  getLibraryFiles,
  getLibraryFilesStatus,
  waitForLibraryFiles,
  getLibraryStats,
  getSimilarArtists,
  getLibraryLyrics,
  checkLibraryOwned,
  fetchAlbumTrackCounts,
  getLibraryGenresStatus,
  startLibraryGenreRefresh,
  cancelLibraryGenreRefresh,
  deleteDownload,
  writePlaylistM3u,
  getQueue,
  removeQueueItem,
  clearQueue,
  getHistory,
  reconcileHistory,
  retryHistoryItem,
  deleteHistoryItem,
  clearHistory,
  getCapabilities,
  getCookiesStatus,
  uploadCookies,
  deleteCookies,
  checkCookies,
  importCookiesFromBrowser,
  youtubeSignIn,
  getSettings,
  setSettings,
  getJellyfinLibraries,
  getJellyfinDebug,
  reconcileJellyfinArtists,
  refreshJellyfinLibrary,
  check_for_update,
  updateApp,
  getAppVersion,
  getHealth,
  getSummary,
  startDuplicateScan,
  getDuplicateScanStatus,
  scanLibraryDuplicatesSync,
  deleteLibraryDuplicates,
  startMetadataScan,
  getMetadataScanStatus,
  applyMetadata,
  scanArtistImages,
  getArtistImageScanStatus,
  scanAlbumImages,
  getAlbumImageScanStatus,
  getAlbumImageOptions,
  applyAlbumImage,
  scanArtistTags,
  getArtistTagScanStatus,
  applyArtistTags,
  getArtistImageOptions,
  applyArtistImage,
  getRepairLog,
  ws_onmessage,
  ws_onerror,
  getVersion,
  reconnectBackend,
  fetchAuthStatus,
  snapshotProfile,
  syncProfileWithBackend,
  setupAccount,
  loginAccount,
  logoutAccount,
  updateAccount,
  createAccount,
  updateFamilyAccount,
  deleteAccount,
  isHealthPayload,
}
