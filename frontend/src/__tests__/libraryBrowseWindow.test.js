import { describe, expect, it } from 'vitest'

import {
  libraryGridColumns,
  libraryGridRowSize,
  virtualBrowseWindow,
} from '../model/libraryBrowseWindow.js'

describe('libraryBrowseWindow', () => {
  it('matches CSS auto-fill column counts for container widths', () => {
    expect(libraryGridColumns(351)).toBe(2)
    expect(libraryGridColumns(520)).toBe(3)
    expect(libraryGridColumns(700)).toBe(4)
    expect(libraryGridColumns(900)).toBe(4)
  })

  it('estimates grid row height from tile width plus body and gap', () => {
    expect(
      libraryGridRowSize({
        containerWidth: 351,
        columns: 2,
        bodyHeight: 72,
        gap: 12,
      })
    ).toBe(254)
  })

  it('windows a long track list around the viewport', () => {
    const window = virtualBrowseWindow({
      count: 400,
      columns: 1,
      itemSize: 80,
      scrollTop: 1600,
      viewportHeight: 640,
      overscanRows: 2,
    })
    expect(window.start).toBe(18)
    expect(window.end).toBe(30)
    expect(window.padTop).toBe(1440)
    expect(window.padBottom).toBeGreaterThan(0)
  })

  it('keeps padTop aligned to itemSize so scrolling does not drift', () => {
    const itemSize = libraryGridRowSize({
      containerWidth: 700,
      columns: libraryGridColumns(700),
    })
    const first = virtualBrowseWindow({
      count: 80,
      columns: 4,
      itemSize,
      scrollTop: itemSize * 5,
      viewportHeight: itemSize * 3,
      overscanRows: 1,
    })
    const second = virtualBrowseWindow({
      count: 80,
      columns: 4,
      itemSize,
      scrollTop: itemSize * 5 + 1,
      viewportHeight: itemSize * 3,
      overscanRows: 1,
    })
    expect(first.padTop % itemSize).toBe(0)
    expect(second.start).toBe(first.start)
  })
})
