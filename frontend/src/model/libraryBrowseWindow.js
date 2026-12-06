/** Matches `.library-browse-grid { minmax(9.75rem, 1fr); gap: 0.75rem }`. */
export const LIBRARY_GRID_MIN_TILE_PX = 156
export const LIBRARY_GRID_GAP_PX = 12
export const LIBRARY_GRID_BODY_PX = 92
export const LIBRARY_GRID_MAX_COLUMNS = 4

/**
 * Track row pitch including `space-y-2` (8px). Keep in sync with
 * `.library-track-row` fixed height in Downloads.vue.
 */
export const LIBRARY_TRACK_ROW_PITCH_PX = 76

/**
 * Column count for the library browse grid.
 *
 * Uses the same auto-fill math as
 * `grid-template-columns: repeat(auto-fill, minmax(9.75rem, 1fr))`
 * against the **scroll container width** (not the viewport). Viewport-based
 * breakpoints disagreed with CSS on tablets/desktops and made virtual
 * padding drift so tiles jumped while scrolling.
 */
export function libraryGridColumns(
  containerWidth = 0,
  {
    minTile = LIBRARY_GRID_MIN_TILE_PX,
    gap = LIBRARY_GRID_GAP_PX,
    maxColumns = LIBRARY_GRID_MAX_COLUMNS,
  } = {}
) {
  const width = Math.max(1, Number(containerWidth) || 1)
  const tile = Math.max(1, Number(minTile) || 1)
  const g = Math.max(0, Number(gap) || 0)
  const cols = Math.floor((width + g) / (tile + g))
  return Math.max(1, Math.min(Number(maxColumns) || cols, Math.max(1, cols)))
}

export function libraryGridRowSize({
  containerWidth = 360,
  columns = 2,
  bodyHeight = LIBRARY_GRID_BODY_PX,
  gap = LIBRARY_GRID_GAP_PX,
} = {}) {
  const cols = Math.max(1, Number(columns) || 1)
  const width = Math.max(1, Number(containerWidth) || 1)
  const g = Math.max(0, Number(gap) || 0)
  const tile = (width - g * (cols - 1)) / cols
  return Math.max(
    1,
    Math.round(tile + Math.max(0, Number(bodyHeight) || 0) + g)
  )
}

export function virtualBrowseWindow({
  count,
  columns = 1,
  itemSize = 76,
  scrollTop = 0,
  viewportHeight = 600,
  overscanRows = 3,
} = {}) {
  const total = Math.max(0, Number(count) || 0)
  const cols = Math.max(1, Number(columns) || 1)
  const size = Math.max(1, Number(itemSize) || 1)
  const rows = Math.ceil(total / cols) || 0
  const startRow = Math.max(
    0,
    Math.floor((scrollTop || 0) / size) - overscanRows
  )
  const visibleRows = Math.ceil((viewportHeight || 0) / size) + overscanRows * 2
  const endRow = Math.min(rows, startRow + Math.max(visibleRows, 1))
  return {
    start: Math.min(total, startRow * cols),
    end: Math.min(total, endRow * cols),
    padTop: startRow * size,
    padBottom: Math.max(0, (rows - endRow) * size),
  }
}
