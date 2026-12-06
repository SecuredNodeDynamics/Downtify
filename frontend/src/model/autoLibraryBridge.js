import { Capacitor, registerPlugin } from '@capacitor/core'

import { AUTH_CHANGED_EVENT, getStoredAuthToken } from './authSession.js'
import {
  buildApiBaseUrl,
  getStoredServerUrl,
  parseServerUrl,
  SERVER_ROUTE_CHANGED_EVENT,
  usesEmbeddedServer,
} from './serverConnection.js'

const AutoBridge = registerPlugin('AutoBridge')

let started = false
let syncTimer = 0
let syncInterval = 0

function isNativeAutoHost() {
  try {
    // Do not require isPluginAvailable — custom MainActivity plugins can miss
    // that check during early boot and would leave Auto stuck on phone storage.
    return Capacitor.isNativePlatform()
  } catch {
    return false
  }
}

/**
 * Payload Android Auto uses to pick on-device vs Downtify-server library.
 * Must mirror the APK connection mode exactly — never invent device mode when
 * the user is connected to a remote server.
 */
export function autoLibrarySourcePayload() {
  // On-device embedded engine only when the user explicitly chose device mode.
  if (usesEmbeddedServer()) {
    return {
      mode: 'device',
      baseUrl: '',
      authToken: '',
    }
  }

  // Prefer the saved server URL over window.location (Capacitor is localhost).
  const stored = getStoredServerUrl()
  const parsed = stored ? parseServerUrl(stored) : null
  const baseUrl = parsed ? buildApiBaseUrl(parsed) : ''
  return {
    mode: 'server',
    baseUrl,
    authToken: baseUrl ? getStoredAuthToken(baseUrl) || '' : '',
  }
}

async function pushLibrarySource() {
  if (!isNativeAutoHost()) return
  try {
    await AutoBridge.syncLibrarySource(autoLibrarySourcePayload())
  } catch {
    // Plugin unavailable during early boot / web preview — retry via schedule.
  }
}

function scheduleSync() {
  if (!isNativeAutoHost()) return
  if (syncTimer) window.clearTimeout(syncTimer)
  syncTimer = window.setTimeout(() => {
    syncTimer = 0
    void pushLibrarySource()
  }, 150)
}

/**
 * Keep Android Auto pointed at the same library the APK UI is using
 * (on-device download folder vs configured Downtify server).
 */
export function startAutoLibraryBridge() {
  if (!isNativeAutoHost()) return
  if (started) {
    void pushLibrarySource()
    return
  }
  started = true

  // Push immediately so Auto does not keep a stale / unsynced snapshot.
  void pushLibrarySource()
  scheduleSync()
  window.addEventListener(SERVER_ROUTE_CHANGED_EVENT, scheduleSync)
  window.addEventListener(AUTH_CHANGED_EVENT, scheduleSync)
  window.addEventListener('storage', scheduleSync)
  window.addEventListener('downtify:connection-mode-changed', scheduleSync)
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') void pushLibrarySource()
  })
  if (syncInterval) window.clearInterval(syncInterval)
  syncInterval = window.setInterval(() => {
    void pushLibrarySource()
  }, 15000)
}

export function syncAutoLibrarySourceNow() {
  if (!isNativeAutoHost()) return
  void pushLibrarySource()
  scheduleSync()
}
