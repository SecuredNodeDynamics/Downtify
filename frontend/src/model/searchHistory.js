const STORAGE_KEY = 'downtify-recent-searches'
const MAX_RECENT = 4

const VALID_TYPES = new Set([
  'artist',
  'album',
  'track',
  'playlist',
  'query',
])

function normalizeQuery(query) {
  return String(query || '').trim()
}

export function inferSearchType(query) {
  const value = normalizeQuery(query)
  if (!value) return 'query'
  try {
    const url = new URL(value)
    const host = url.hostname.toLowerCase()
    const isSpotify =
      host === 'open.spotify.com' || host.endsWith('.spotify.com')
    if (!isSpotify) return 'query'
    const parts = url.pathname.split('/').filter(Boolean)
    const kind = String(parts[0] || '').toLowerCase()
    if (kind === 'artist') return 'artist'
    if (kind === 'album') return 'album'
    if (kind === 'track') return 'track'
    if (kind === 'playlist') return 'playlist'
    if (kind === 'show') return 'playlist'
  } catch {
    // Free-text queries are not URLs.
  }
  return 'query'
}

function sanitizeEntry(raw) {
  const query = normalizeQuery(raw?.query ?? raw?.label ?? raw)
  if (!query) return null
  const type = VALID_TYPES.has(raw?.type) ? raw.type : inferSearchType(query)
  const label = normalizeQuery(raw?.label) || query
  const at = Number(raw?.at)
  return {
    query,
    type,
    label,
    at: Number.isFinite(at) && at > 0 ? at : Date.now(),
  }
}

function readStorage() {
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .map((entry) => sanitizeEntry(entry))
      .filter(Boolean)
      .slice(0, MAX_RECENT)
  } catch {
    return []
  }
}

function writeStorage(entries) {
  try {
    globalThis.localStorage?.setItem(
      STORAGE_KEY,
      JSON.stringify(entries.slice(0, MAX_RECENT))
    )
  } catch {
    // Ignore storage write failures in restricted environments.
  }
}

export function getRecentSearches() {
  return readStorage()
}

export function rememberSearch(query) {
  const normalized = normalizeQuery(query)
  if (!normalized) return getRecentSearches()

  const entry = {
    query: normalized,
    type: inferSearchType(normalized),
    label: normalized,
    at: Date.now(),
  }
  const key = normalized.toLowerCase()
  const next = [
    entry,
    ...readStorage().filter((item) => item.query.toLowerCase() !== key),
  ].slice(0, MAX_RECENT)
  writeStorage(next)
  return next
}

export function removeRecentSearch(query) {
  const key = normalizeQuery(query).toLowerCase()
  if (!key) return getRecentSearches()
  const next = readStorage().filter(
    (item) => item.query.toLowerCase() !== key
  )
  writeStorage(next)
  return next
}

export function clearRecentSearches() {
  writeStorage([])
  return []
}
