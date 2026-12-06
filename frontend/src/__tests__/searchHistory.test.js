import { beforeEach, describe, expect, it, vi } from 'vitest'

const storage = new Map()

vi.stubGlobal('localStorage', {
  getItem: (key) => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, value),
  removeItem: (key) => storage.delete(key),
  clear: () => storage.clear(),
})

import {
  clearRecentSearches,
  getRecentSearches,
  inferSearchType,
  rememberSearch,
  removeRecentSearch,
} from '../model/searchHistory.js'

describe('searchHistory', () => {
  beforeEach(() => {
    storage.clear()
  })

  it('infers Spotify URL types', () => {
    expect(
      inferSearchType('https://open.spotify.com/artist/abc123')
    ).toBe('artist')
    expect(inferSearchType('https://open.spotify.com/album/abc123')).toBe(
      'album'
    )
    expect(inferSearchType('https://open.spotify.com/track/abc123')).toBe(
      'track'
    )
    expect(
      inferSearchType('https://open.spotify.com/playlist/abc123')
    ).toBe('playlist')
    expect(inferSearchType('Billie Eilish')).toBe('query')
  })

  it('remembers searches newest-first and dedupes case-insensitively', () => {
    rememberSearch('alpha')
    rememberSearch('beta')
    rememberSearch('ALPHA')

    const recent = getRecentSearches()
    expect(recent.map((item) => item.query)).toEqual(['ALPHA', 'beta'])
    expect(recent[0].type).toBe('query')
  })

  it('caps history at four entries', () => {
    rememberSearch('one')
    rememberSearch('two')
    rememberSearch('three')
    rememberSearch('four')
    rememberSearch('five')

    expect(getRecentSearches().map((item) => item.query)).toEqual([
      'five',
      'four',
      'three',
      'two',
    ])
  })

  it('removes and clears recent searches', () => {
    rememberSearch('keep')
    rememberSearch('drop')
    removeRecentSearch('drop')
    expect(getRecentSearches().map((item) => item.query)).toEqual(['keep'])

    clearRecentSearches()
    expect(getRecentSearches()).toEqual([])
  })

  it('stores inferred type for Spotify links', () => {
    rememberSearch('https://open.spotify.com/album/xyz')
    expect(getRecentSearches()[0]).toMatchObject({
      query: 'https://open.spotify.com/album/xyz',
      type: 'album',
    })
  })

  it('ignores blank queries', () => {
    expect(rememberSearch('   ')).toEqual([])
    expect(getRecentSearches()).toEqual([])
  })
})
