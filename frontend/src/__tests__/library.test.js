import { describe, expect, it } from 'vitest'
import {
  albumFromPath,
  artistFromPath,
  groupAlbums,
  groupArtists,
  groupGenres,
  libraryGenreName,
  libraryItemsEqual,
  libraryCoverFolders,
  matchesLibraryAlbumEntry,
  matchesLibraryArtistName,
  matchesLibraryField,
  matchesLibraryFilter,
  matchesLibraryGenreName,
  matchesLibraryTrackItem,
  normalizeLibraryItem,
} from '../model/library.js'
import {
  filterOnlineResultsForLibraryView,
  onlineArtistsLabel,
} from '../model/libraryOnlineSearch.js'
import { genreCoverIcon, genreCoverStyle } from '../model/genreArt.js'

describe('library path helpers', () => {
  it('derives artist and album from nested paths', () => {
    const file = 'Aaron Copland/Hollywood/01 - Fanfare.mp3'
    expect(artistFromPath(file)).toBe('Aaron Copland')
    expect(albumFromPath(file)).toBe('Hollywood')
  })

  it('groups albums from path-only library items', () => {
    const items = [
      { file: 'Aaron Copland/Hollywood/01 - Fanfare.mp3', title: 'Fanfare' },
      { file: 'Aaron Copland/Hollywood/02 - Rodeo.mp3', title: 'Rodeo' },
    ]

    const albums = groupAlbums(items)
    expect(albums).toHaveLength(1)
    expect(albums[0].name).toBe('Hollywood')
    expect(albums[0].artist).toBe('Aaron Copland')
    expect(albums[0].files).toHaveLength(2)
  })

  it('virtually groups collaborations under each credited artist', () => {
    const items = [
      {
        file: 'Connor Price/Swing/01.flac',
        artist: 'Connor Price',
        artists: ['Connor Price', 'Nic D', '4Korners'],
        album: 'Swing',
        title: 'Swing',
      },
    ]

    const artists = groupArtists(items)
    expect(artists.map((artist) => artist.name).sort()).toEqual([
      '4Korners',
      'Connor Price',
      'Nic D',
    ])

    const albums = groupAlbums(items)
    expect(albums).toHaveLength(3)
    expect(albums.find((album) => album.artist === 'Nic D')?.files).toEqual([
      'Connor Price/Swing/01.flac',
    ])
    expect(matchesLibraryTrackItem(items[0], 'Nic D')).toBe(true)
    expect(
      matchesLibraryAlbumEntry(
        {
          name: 'Swing',
          artist: 'Nic D',
          artists: ['Connor Price', 'Nic D', '4Korners'],
        },
        '4Korners'
      )
    ).toBe(true)
  })

  it('never creates a combined card for collaborating artists', () => {
    const items = [
      {
        file: 'Ariana Grande/Sweetener/01 - Side To Side.mp3',
        artist: 'Ariana Grande',
        artists: ['Ariana Grande'],
        album: 'Sweetener',
        title: 'Side To Side',
      },
      {
        file: 'Ariana Grande, Nicki Minaj/Collab/01 - Bang Bang.mp3',
        artist: 'Ariana Grande, Nicki Minaj',
        artists: ['Ariana Grande', 'Nicki Minaj'],
        album: 'Collab',
        title: 'Bang Bang',
      },
    ]

    const artists = groupArtists(items)
    expect(artists.map((artist) => artist.name).sort()).toEqual([
      'Ariana Grande',
      'Nicki Minaj',
    ])

    const ariana = artists.find((artist) => artist.name === 'Ariana Grande')
    expect(ariana.files).toHaveLength(2)
    expect(ariana.albumCount).toBe(2)

    const nicki = artists.find((artist) => artist.name === 'Nicki Minaj')
    expect(nicki.files).toEqual([
      'Ariana Grande, Nicki Minaj/Collab/01 - Bang Bang.mp3',
    ])
  })

  it('splits a combined artist string when no per-artist list is present', () => {
    const items = [
      {
        file: 'Various/Bang Bang.mp3',
        artist: 'Ariana Grande, Nicki Minaj',
        album: 'Singles',
        title: 'Bang Bang',
      },
    ]

    const artists = groupArtists(items)
    expect(artists.map((artist) => artist.name).sort()).toEqual([
      'Ariana Grande',
      'Nicki Minaj',
    ])
  })

  it('keeps multi-entry artist lists with separators intact', () => {
    // A name that legitimately contains a comma is preserved when it arrives as
    // its own element in a multi-entry list (the correct way to tag it).
    const items = [
      {
        file: 'Tyler, The Creator/Call Me If You Get Lost/01 - Wusyaname.mp3',
        artist: 'Tyler, The Creator, YoungBoy Never Broke Again',
        artists: ['Tyler, The Creator', 'YoungBoy Never Broke Again'],
        album: 'Call Me If You Get Lost',
        title: 'Wusyaname',
      },
    ]

    const artists = groupArtists(items)
    expect(artists.map((artist) => artist.name).sort()).toEqual([
      'Tyler, The Creator',
      'YoungBoy Never Broke Again',
    ])
  })

  it('splits a single combined artist list entry into separate cards', () => {
    // Some sources hand back a collaboration as one combined string even inside
    // the artists list; it must still become one card per performer.
    const items = [
      {
        file: 'Ariana Grande, Nicki Minaj/Collab/01 - Bang Bang.m4a',
        artist: 'Ariana Grande, Nicki Minaj',
        artists: ['Ariana Grande, Nicki Minaj'],
        album: 'Collab',
        title: 'Bang Bang',
      },
    ]

    const artists = groupArtists(items)
    expect(artists.map((artist) => artist.name).sort()).toEqual([
      'Ariana Grande',
      'Nicki Minaj',
    ])
  })

  it('merges artist names that only differ by casing or spacing', () => {
    const items = [
      {
        file: 'taylor swift/Reputation/01.flac',
        artist: 'taylor swift',
        album: 'Reputation',
        title: 'Track',
      },
      {
        file: 'Taylor Swift/1989/01.flac',
        artist: 'Taylor Swift',
        album: '1989',
        title: 'Welcome',
      },
      {
        file: 'Taylor  Swift/Folklore/01.flac',
        artist: 'Taylor  Swift',
        album: 'Folklore',
        title: 'Cardigan',
      },
    ]

    const artists = groupArtists(items)
    expect(artists).toHaveLength(1)
    expect(artists[0].name).toBe('Taylor Swift')
    expect(artists[0].files).toHaveLength(3)
    expect(artists[0].albumCount).toBe(3)
  })

  it('merges artist names with missing accents and small spelling drift', () => {
    const items = [
      {
        file: 'Andr Haze/Album A/01.flac',
        artist: 'Andr Haze',
        album: 'Album A',
        title: 'One',
      },
      {
        file: 'André Hazes/Album B/01.flac',
        artist: 'André Hazes',
        album: 'Album B',
        title: 'Two',
      },
    ]

    const artists = groupArtists(items)
    expect(artists).toHaveLength(1)
    expect(artists[0].name).toBe('André Hazes')
    expect(artists[0].files).toHaveLength(2)
  })

  const looseGenreOpts = { minTracks: 1, minAlbums: 0 }

  it('normalizes sparse items and buckets unknown genres', () => {
    const item = normalizeLibraryItem({
      file: 'Artist/Album/track.flac',
      title: '',
      artist: '',
      album: '',
      genre: '',
    })

    expect(item.artist).toBe('Artist')
    expect(item.album).toBe('Album')

    const genres = groupGenres([item], 'Unknown genre', looseGenreOpts)
    expect(genres).toHaveLength(1)
    expect(genres[0].name).toBe('Unknown genre')
    expect(
      groupGenres([item], 'Unknown genre', {
        ...looseGenreOpts,
        includeUnknown: false,
      })
    ).toEqual([])
  })

  it('merges hip hop genre spelling variants into one bucket', () => {
    const items = [
      {
        file: 'Artist A/Album/01.flac',
        genre: 'Hip Hop',
        browse_genre: 'Hip-Hop',
      },
      {
        file: 'Artist B/Album/01.flac',
        genre: 'Hip-Hop',
        browse_genre: 'Hip-Hop',
      },
    ]

    const genres = groupGenres(items, 'Unknown', looseGenreOpts)
    expect(genres).toHaveLength(1)
    expect(genres[0].name).toBe('Hip-Hop')
    expect(genres[0].files).toHaveLength(2)
  })

  it('merges genre casing variants into one display bucket', () => {
    const items = [
      {
        file: 'Artist A/Album/01.flac',
        genre: 'Progressive Rock',
        browse_genre: 'Rock',
      },
      {
        file: 'Artist B/Album/01.flac',
        genre: 'Progressive rock',
        browse_genre: 'Rock',
      },
    ]

    const genres = groupGenres(items, 'Unknown', looseGenreOpts)
    expect(genres).toHaveLength(1)
    expect(genres[0].name).toBe('Rock')
    expect(genres[0].files).toHaveLength(2)
    expect(genres[0].subgenres).toEqual(['Progressive Rock'])
  })

  it('groups specific genres like Swing under their browse parents', () => {
    const items = [
      {
        file: 'Swing Sisters/Swing/01.flac',
        genre: 'Swing',
        browse_genre: 'Jazz',
      },
      {
        file: 'Swing Sisters/Swing/02.flac',
        genre: 'Swing',
        browse_genre: 'Jazz',
      },
    ]

    const genres = groupGenres(items, 'Unknown', looseGenreOpts)
    expect(genres).toHaveLength(1)
    expect(genres[0].name).toBe('Jazz')
    expect(genres[0].subgenres).toEqual(['Swing'])
    expect(libraryGenreName(items[0])).toBe('Jazz')
  })

  it('uses broad browse genres for cleaner library genre buckets', () => {
    const items = [
      {
        file: 'Artist A/Album/01.flac',
        genre: 'Neo Soul',
        browse_genre: 'R&B',
      },
      {
        file: 'Artist B/Album/01.flac',
        genre: 'Contemporary R&B',
        browse_genre: 'R&B',
      },
      {
        file: 'Artist C/Album/01.flac',
        genre: 'Country Rap',
        browse_genre: 'Country',
      },
    ]

    const genres = groupGenres(items, 'Unknown', looseGenreOpts)
    expect(genres.map((genre) => genre.name)).toEqual(['Country', 'R&B'])
    expect(genres.find((genre) => genre.name === 'R&B').subgenres).toEqual([
      'Contemporary R&B',
      'Neo Soul',
    ])
  })

  it('groups genre cover files from distinct albums', () => {
    const items = [
      { file: 'Artist/Album A/01.flac', browse_genre: 'Pop' },
      { file: 'Artist/Album A/02.flac', browse_genre: 'Pop' },
      { file: 'Artist/Album B/01.flac', browse_genre: 'Pop' },
      { file: 'Other/Album C/01.flac', browse_genre: 'Pop' },
    ]

    const genres = groupGenres(items, 'Unknown', looseGenreOpts)
    expect(genres).toHaveLength(1)
    expect(genres[0].coverFiles).toEqual([
      'Artist/Album A/01.flac',
      'Artist/Album B/01.flac',
      'Other/Album C/01.flac',
    ])
  })

  it('hides sparse genres when folding is disabled', () => {
    const sparse = [
      { file: 'A/One/01.flac', browse_genre: 'Blues' },
      { file: 'A/One/02.flac', browse_genre: 'Blues' },
    ]
    expect(
      groupGenres(sparse, 'Unknown', {
        minTracks: 5,
        minAlbums: 2,
        foldSparseIntoOther: false,
      })
    ).toEqual([])
  })

  it('folds sparse parents into Other and keeps large parents', () => {
    const rich = [
      { file: 'A/Album1/01.flac', browse_genre: 'Jazz', genre: 'Swing' },
      { file: 'A/Album1/02.flac', browse_genre: 'Jazz', genre: 'Swing' },
      { file: 'A/Album1/03.flac', browse_genre: 'Jazz', genre: 'Swing' },
      { file: 'B/Album2/01.flac', browse_genre: 'Jazz', genre: 'Bebop' },
      { file: 'B/Album2/02.flac', browse_genre: 'Jazz', genre: 'Bebop' },
      { file: 'C/Only/01.flac', browse_genre: 'Folk', genre: 'Folk' },
    ]
    const genres = groupGenres(rich, 'Unknown', {
      minTracks: 5,
      minAlbums: 0,
      foldSparseIntoOther: true,
    })
    expect(genres.map((genre) => genre.name)).toEqual(['Jazz', 'Other'])
    expect(genres[0].files).toHaveLength(5)
    expect(genres[1].files).toHaveLength(1)
    expect(genres[1].subgenres).toContain('Folk')
  })

  it('maps raw micro-tags onto fixed browse parents before grouping', () => {
    const items = Array.from({ length: 20 }, (_, index) => ({
      file: `Artist/Album/${index}.flac`,
      genre: 'Progressive Rock',
    }))
    const genres = groupGenres(items, 'Unknown', {
      minTracks: 20,
      minAlbums: 0,
    })
    expect(genres).toHaveLength(1)
    expect(genres[0].name).toBe('Rock')
    expect(genres[0].files).toHaveLength(20)
  })

  it('provides genre art fallbacks for browse categories', () => {
    expect(genreCoverStyle('Jazz').background).toContain('gradient')
    expect(genreCoverIcon('Jazz')).toBeTruthy()
    expect(genreCoverIcon('Unknown Genre')).toBeTruthy()
  })

  it('lists album and artist folders for cover fallbacks', () => {
    expect(libraryCoverFolders('Aaron Copland/Hollywood/track.mp3')).toEqual([
      'Aaron Copland/Hollywood',
      'Aaron Copland',
    ])
    expect(libraryCoverFolders('Aaron Copland/track.mp3')).toEqual([
      'Aaron Copland',
    ])
  })

  it('matches library search only on primary artist, album, and track fields', () => {
    const kennyTrack = normalizeLibraryItem({
      file: 'Michael Bolton/The Essential Kenny G/01 - Song.mp3',
      title: 'Song',
      artist: 'Michael Bolton',
      album: 'The Essential Kenny G',
      genre: 'Kenny G',
    })
    const kennyArtist = normalizeLibraryItem({
      file: 'Kenny G/Breathless/01 - Track.mp3',
      title: 'Track',
      artist: 'Kenny G',
      album: 'Breathless',
    })

    expect(matchesLibraryArtistName('Kenny G', 'Kenny G')).toBe(true)
    expect(matchesLibraryArtistName('Michael Bolton', 'Kenny G')).toBe(false)
    expect(matchesLibraryArtistName('Matué', 'Kenny G')).toBe(false)

    expect(
      matchesLibraryAlbumEntry(
        { name: 'The Essential Kenny G', artist: 'Michael Bolton' },
        'Kenny G'
      )
    ).toBe(true)
    expect(
      matchesLibraryAlbumEntry(
        { name: 'Breathless', artist: 'Kenny G' },
        'Kenny G'
      )
    ).toBe(true)
    expect(
      matchesLibraryAlbumEntry(
        { name: 'Random', artist: 'Rip Kane' },
        'Kenny G'
      )
    ).toBe(false)

    expect(matchesLibraryTrackItem(kennyArtist, 'Kenny G')).toBe(true)
    expect(matchesLibraryTrackItem(kennyTrack, 'Kenny G')).toBe(true)
    expect(matchesLibraryFilter(
        normalizeLibraryItem({
          file: 'Rip Kane/Album/track.mp3',
          title: 'Unrelated',
          artist: 'Rip Kane',
          album: 'Album',
          genre: 'Kenny G',
        }),
        'Kenny G'
      )
    ).toBe(false)
  })

  it('keeps artist library search on that artist', () => {
    expect(matchesLibraryArtistName('Audrey Stclair', 'Audrey')).toBe(true)
    expect(matchesLibraryArtistName('Howard Shore', 'Audrey')).toBe(false)
    expect(
      matchesLibraryAlbumEntry(
        { name: 'The Hobbit', artist: 'Howard Shore' },
        'Audrey'
      )
    ).toBe(false)
    expect(
      matchesLibraryAlbumEntry(
        { name: 'Live Acoustic Nights', artist: 'Audrey Stclair' },
        'Audrey'
      )
    ).toBe(true)
    expect(
      matchesLibraryTrackItem(
        {
          title: 'The Clouds Burst',
          artist: 'Howard Shore',
          album: 'The Hobbit',
        },
        'Audrey'
      )
    ).toBe(false)
  })

  it('filters online download offers by library tab', () => {
    const items = [
      {
        media_type: 'album',
        name: 'Breathless',
        artists: ['Kenny G'],
        browse_id: 'album:1',
      },
      {
        media_type: 'track',
        name: 'Song',
        artists: ['Michael Bolton'],
        album_name: 'The Essential Kenny G',
        song_id: 'track:1',
      },
      {
        media_type: 'track',
        name: 'Honey',
        artists: ['Kenny G'],
        album_name: 'Breathless',
        song_id: 'track:2',
      },
    ]

    const artistMatches = filterOnlineResultsForLibraryView(
      items,
      'artists',
      'Kenny G'
    )
    expect(artistMatches.map((item) => onlineArtistsLabel(item))).toEqual([
      'Kenny G',
      'Kenny G',
    ])

    expect(
      filterOnlineResultsForLibraryView(items, 'albums', 'Kenny G')
    ).toHaveLength(1)
    expect(
      filterOnlineResultsForLibraryView(items, 'tracks', 'Kenny G')
    ).toHaveLength(2)
  })

  it('detects unchanged library items including artists metadata', () => {
    const items = [
      {
        file: 'Artist/Album/track.mp3',
        title: 'Track',
        artist: 'Artist',
        artists: ['Artist', 'Guest'],
        album: 'Album',
        genre: 'Pop',
        browse_genre: 'Pop',
      },
    ]
    const normalized = [
      {
        file: 'Artist/Album/track.mp3',
        title: 'Track',
        artist: 'Artist',
        artists: ['Artist', 'Guest'],
        album: 'Album',
        genre: 'Pop',
        browse_genre: 'Pop',
      },
    ]
    expect(libraryItemsEqual(items, normalized)).toBe(true)
    expect(
      libraryItemsEqual(items, [
        { ...normalized[0], artists: ['Artist', 'Other'] },
      ])
    ).toBe(false)
  })
})
