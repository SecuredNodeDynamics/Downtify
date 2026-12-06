import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@capacitor/core', () => ({
  Capacitor: {
    isNativePlatform: vi.fn(() => true),
    isPluginAvailable: vi.fn(() => false),
  },
  registerPlugin: vi.fn(() => ({
    syncLibrarySource: vi.fn(async (payload) => payload),
  })),
}))

vi.mock('../model/authSession.js', () => ({
  AUTH_CHANGED_EVENT: 'downtify:auth-changed',
  getStoredAuthToken: vi.fn(() => 'token-1'),
}))

vi.mock('../model/serverConnection.js', () => ({
  SERVER_ROUTE_CHANGED_EVENT: 'downtify:server-route-changed',
  buildApiBaseUrl: vi.fn((cfg) => `http://${cfg.BACKEND}:8000`),
  getStoredServerUrl: vi.fn(() => 'http://10.0.0.5:8000'),
  parseServerUrl: vi.fn((url) => ({
    PROTOCOL: 'http:',
    BACKEND: '10.0.0.5',
    PORT: '8000',
    BASEURL: '',
  })),
  usesEmbeddedServer: vi.fn(() => false),
}))

describe('autoLibrarySourcePayload', () => {
  beforeEach(() => {
    vi.resetModules()
  })

  it('reports server mode with saved URL when not on-device', async () => {
    const { autoLibrarySourcePayload } = await import(
      '../model/autoLibraryBridge.js'
    )
    expect(autoLibrarySourcePayload()).toEqual({
      mode: 'server',
      baseUrl: 'http://10.0.0.5:8000',
      authToken: 'token-1',
    })
  })

  it('reports device mode when embedded on-device engine is active', async () => {
    const server = await import('../model/serverConnection.js')
    server.usesEmbeddedServer.mockReturnValue(true)
    const { autoLibrarySourcePayload } = await import(
      '../model/autoLibraryBridge.js'
    )
    expect(autoLibrarySourcePayload()).toEqual({
      mode: 'device',
      baseUrl: '',
      authToken: '',
    })
  })
})
