/**
 * Fixed Spotify-style browse parents for Library / Metadata genre grids.
 * Keep this list short — micro-tags belong in ``genre`` / subgenre chips only.
 */
export const BROWSE_GENRES = Object.freeze([
  'Pop',
  'Rock',
  'Hip-Hop',
  'R&B',
  'Electronic',
  'Dance',
  'Latin',
  'Jazz',
  'Classical',
  'Country',
  'Metal',
  'Indie',
  'Folk',
  'Reggae',
  'Blues',
  'Soul',
  'Funk',
  'Punk',
  'Soundtrack',
  'World',
  'Christmas',
  'Christian',
  'Russian',
])

const BROWSE_GENRE_SET = new Set(BROWSE_GENRES)

/** Minimum tracks before a browse parent appears as its own Library tile. */
export const GENRE_MIN_TRACKS = 20

/** Label used when a parent has too few tracks to stand alone. */
export const OTHER_GENRE_NAME = 'Other'

const BROWSE_RULES = Object.freeze([
  [['hip hop', 'hip-hop', 'hiphop', 'rap', 'trap', 'drill', 'grime', 'gangsta'], 'Hip-Hop'],
  [['r&b', 'rnb', 'neo soul', 'contemporary r&b'], 'R&B'],
  [['soul', 'motown'], 'Soul'],
  [['funk', 'boogie'], 'Funk'],
  [
    [
      'electronic',
      'edm',
      'house',
      'techno',
      'trance',
      'dubstep',
      'ambient',
      'synth',
      'electro',
      'downtempo',
      'idm',
    ],
    'Electronic',
  ],
  [['dance', 'disco', 'eurodance'], 'Dance'],
  [['latin', 'reggaeton', 'salsa', 'bachata', 'cumbia', 'merengue', 'latin pop'], 'Latin'],
  [['jazz', 'bebop', 'swing', 'smooth jazz'], 'Jazz'],
  [
    [
      'classical',
      'orchestral',
      'symphony',
      'baroque',
      'opera',
      'chamber',
      'romantic',
      'modern classical',
      'classical crossover',
      'cinematic classical',
    ],
    'Classical',
  ],
  [['country', 'bluegrass', 'americana', 'country rap'], 'Country'],
  [['metal', 'hardcore', 'death metal', 'thrash', 'black metal', 'heavy metal'], 'Metal'],
  [['punk', 'post-punk', 'emo'], 'Punk'],
  [['indie', 'indie rock', 'indie pop', 'shoegaze'], 'Indie'],
  [['folk', 'acoustic', 'singer-songwriter'], 'Folk'],
  [['reggae', 'dub', 'ska', 'dancehall'], 'Reggae'],
  [['blues', 'delta blues'], 'Blues'],
  [['rock', 'alternative', 'grunge', 'post-rock', 'hard rock', 'classic rock', 'progressive rock'], 'Rock'],
  [
    ['pop', 'k-pop', 'j-pop', 'synth-pop', 'synthpop', 'dance pop', 'art pop'],
    'Pop',
  ],
  [['soundtrack', 'score', 'film score', 'film', 'game soundtrack', 'ost'], 'Soundtrack'],
  [['world', 'afrobeat', 'celtic', 'flamenco', 'bossa nova'], 'World'],
  [
    [
      'gospel',
      'christian',
      'worship',
      'ccm',
      'contemporary christian',
      'christian rock',
      'christian pop',
      'praise',
    ],
    'Christian',
  ],
  [['easy listening', 'lounge', 'exotica'], 'Jazz'],
  [['new age'], 'World'],
  [
    [
      'holiday',
      'christmas',
      'xmas',
      'x-mas',
      'noel',
      'weihnachten',
      'christmas music',
    ],
    'Christmas',
  ],
  [
    [
      'russian',
      'russian pop',
      'russian rock',
      'russian rap',
      'russian hip hop',
      'russisch',
    ],
    'Russian',
  ],
  [['children', 'kids', 'nursery'], 'Pop'],
  [['comedy', 'spoken', 'spoken word', 'audiobook'], 'World'],
  [['oldies', 'adult contemporary', 'soft rock'], 'Pop'],
  [['ballad'], 'Pop'],
  [['phonk', 'lo-fi', 'lofi', 'chillhop'], 'Hip-Hop'],
])

function slugGenre(value) {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/&/g, ' and ')
    .replace(/[^a-z0-9]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

/**
 * Map any raw/canonical genre label onto a fixed browse parent, or ''.
 */
export function toBrowseGenre(value) {
  const raw = String(value || '').trim()
  if (!raw) return ''
  const slug = slugGenre(raw)
  if (!slug) return ''

  for (const parent of BROWSE_GENRES) {
    if (slug === slugGenre(parent)) return parent
  }

  const matches = []
  for (const [keywords, parent] of BROWSE_RULES) {
    for (const keyword of keywords) {
      const key = slugGenre(keyword)
      if (!key) continue
      if (slug === key || slug.includes(key) || key.includes(slug)) {
        matches.push([key.length, parent])
      }
    }
  }
  if (matches.length) {
    matches.sort((a, b) => b[0] - a[0])
    const parent = matches[0][1]
    return BROWSE_GENRE_SET.has(parent) ? parent : ''
  }

  if (slug.endsWith(' metal') || slug === 'metal') return 'Metal'
  if (slug.endsWith(' punk') || slug === 'punk') return 'Punk'
  if (slug.endsWith(' jazz') || slug === 'jazz') return 'Jazz'
  if (slug.endsWith(' blues') || slug === 'blues') return 'Blues'
  if (slug.endsWith(' folk') || slug === 'folk') return 'Folk'
  if (slug.endsWith(' country') || slug === 'country') return 'Country'
  if (slug.endsWith(' reggae') || slug === 'reggae') return 'Reggae'
  if (slug.endsWith(' soul') || slug === 'soul') return 'Soul'
  if (slug.endsWith(' funk') || slug === 'funk') return 'Funk'
  if (
    slug.endsWith(' rock') ||
    slug === 'rock' ||
    slug.endsWith('grunge') ||
    slug === 'grunge'
  ) {
    return 'Rock'
  }
  if (
    slug.includes('hip hop') ||
    slug.includes('hiphop') ||
    /\brap\b/.test(slug) ||
    slug.includes('trap') ||
    slug.includes('drill') ||
    slug.includes('grime') ||
    slug.includes('phonk')
  ) {
    return 'Hip-Hop'
  }
  if (
    slug.endsWith(' pop') ||
    slug.endsWith('-pop') ||
    slug === 'pop' ||
    slug === 'k pop' ||
    slug === 'j pop' ||
    slug === 'synthpop'
  ) {
    return 'Pop'
  }
  if (
    ['house', 'techno', 'trance', 'dubstep', 'ambient', 'edm', 'electro', 'synth'].some(
      (token) => slug.includes(token)
    )
  ) {
    return 'Electronic'
  }
  return ''
}

export function isBrowseGenre(name) {
  return BROWSE_GENRE_SET.has(String(name || '').trim())
}
