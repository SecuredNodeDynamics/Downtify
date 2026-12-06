import { describe, expect, it } from 'vitest'

import {
  BROWSE_GENRES,
  GENRE_MIN_TRACKS,
  toBrowseGenre,
} from '../model/genreBrowse.js'

describe('genreBrowse', () => {
  it('exposes a short fixed parent list', () => {
    expect(BROWSE_GENRES).toHaveLength(20)
    expect(GENRE_MIN_TRACKS).toBe(20)
  })

  it('maps micro-tags onto fixed parents only', () => {
    expect(toBrowseGenre('Progressive Rock')).toBe('Rock')
    expect(toBrowseGenre('Neo Soul')).toBe('R&B')
    expect(toBrowseGenre('synthpop')).toBe('Pop')
    expect(toBrowseGenre('phonk')).toBe('Hip-Hop')
    expect(toBrowseGenre('hiphop')).toBe('Hip-Hop')
    expect(toBrowseGenre('lo-fi')).toBe('Hip-Hop')
    expect(toBrowseGenre('Totally Fake')).toBe('')
  })

  it('never invents parents outside the fixed list', () => {
    const parents = new Set(BROWSE_GENRES)
    for (const sample of [
      'Progressive Rock',
      'Death Metal',
      'Deep House',
      'Country Rap',
      'Indie Pop',
      '',
    ]) {
      const result = toBrowseGenre(sample)
      expect(result === '' || parents.has(result)).toBe(true)
    }
  })
})
