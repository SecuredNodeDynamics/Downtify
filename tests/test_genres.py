from downtify.genres import (
    GenreWarmupCancelled,
    browse_genre,
    browse_genres,
    canonical_genre,
    pick_genre_from_tags,
)
from downtify.library_index import (
    _library_genre_fields,
    _raise_if_genre_warmup_cancelled,
    enrich_library_genres,
    rematerialize_browse_genres,
)


def test_canonical_genre_rejects_non_genre_tags():
    assert canonical_genre('Composer') == ''
    assert canonical_genre('Guitar Player') == ''
    assert canonical_genre('French') == ''
    assert canonical_genre('Academy Award Winner') == ''


def test_canonical_genre_accepts_spotify_style_tags():
    assert canonical_genre('indie pop') == 'Indie Pop'
    assert canonical_genre('neo soul') == 'Neo Soul'
    assert canonical_genre('smooth jazz') == 'Smooth Jazz'
    assert canonical_genre('classical crossover') == 'Classical Crossover'
    assert canonical_genre('Progressive rock') == 'Progressive Rock'
    assert canonical_genre('hip hop') == 'Hip-Hop'
    assert canonical_genre('Hip Hop') == 'Hip-Hop'
    assert canonical_genre('Easy Listening') == 'Easy Listening'
    assert browse_genre('Easy Listening') == 'Jazz'


def test_browse_genre_maps_to_spotify_categories():
    assert browse_genre('Indie Pop') == 'Indie'
    assert browse_genre('Neo Soul') == 'R&B'
    assert browse_genre('Smooth Jazz') == 'Jazz'
    assert browse_genre('Country Rap') == 'Country'
    assert browse_genre('Modern Classical') == 'Classical'
    assert browse_genre('Progressive Rock') == 'Rock'
    assert browse_genre('Synth-Pop') == 'Pop'
    assert browse_genre('Christmas') == 'Christmas'
    assert browse_genre('xmas') == 'Christmas'
    assert browse_genre('gospel') == 'Christian'
    assert browse_genre('worship') == 'Christian'
    assert browse_genre('russian pop') == 'Russian'
    assert browse_genre('Russian') == 'Russian'


def test_browse_genre_only_returns_fixed_parents():
    parents = set(browse_genres())
    samples = [
        'Progressive Rock',
        'Indie Pop',
        'Neo Soul',
        'Death Metal',
        'Deep House',
        'Unknown Gibberish Tag',
        '',
    ]
    for sample in samples:
        result = browse_genre(sample)
        assert result == '' or result in parents


def test_library_genre_fields_never_fallback_to_micro_tag():
    fields = _library_genre_fields('Progressive Rock')
    assert fields['genre'] == 'Progressive Rock'
    assert fields['browse_genre'] == 'Rock'

    fields = _library_genre_fields('Totally Fake Genre Name')
    assert fields['genre'] in {'', 'Totally Fake Genre Name'}
    assert fields['browse_genre'] == '' or fields['browse_genre'] in set(
        browse_genres()
    )


def test_rematerialize_unifies_album_browse_parent():
    items = [
        {
            'file': 'Artist/Album/01.flac',
            'artist': 'Artist',
            'genre': 'Progressive Rock',
            'browse_genre': 'Progressive Rock',
        },
        {
            'file': 'Artist/Album/02.flac',
            'artist': 'Artist',
            'genre': 'Hard Rock',
            'browse_genre': 'Rock',
        },
        {
            'file': 'Artist/Album/03.flac',
            'artist': 'Artist',
            'genre': 'Classic Rock',
            'browse_genre': 'Rock',
        },
    ]
    rematerialize_browse_genres(items)
    assert {item['browse_genre'] for item in items} == {'Rock'}
    assert items[0]['genre'] == 'Progressive Rock'


def test_enrich_library_genres_fills_and_buckets():
    items = [
        {
            'file': 'Band/Album/01.flac',
            'artist': 'Band',
            'genre': 'Indie Pop',
        },
        {
            'file': 'Band/Album/02.flac',
            'artist': 'Band',
            'genre': '',
        },
    ]
    enrich_library_genres(items)
    assert items[0]['browse_genre'] == 'Indie'
    assert items[1]['genre'] == 'Indie Pop'
    assert items[1]['browse_genre'] == 'Indie'


def test_pick_genre_from_tags_skips_junk_musicbrainz_tags():
    tags = [
        {'name': 'composer', 'count': 100},
        {'name': 'classical', 'count': 40},
    ]
    assert pick_genre_from_tags(tags) == 'Classical'


def test_pick_genre_from_tags_prefers_higher_ranked_valid_tag():
    tags = [
        {'name': 'british', 'count': 90},
        {'name': 'indie rock', 'count': 20},
    ]
    assert pick_genre_from_tags(tags) == 'Indie Rock'


def test_genre_warmup_cancel_event_stops_lookup() -> None:
    from threading import Event

    idle = Event()
    _raise_if_genre_warmup_cancelled(idle)
    idle.set()
    try:
        _raise_if_genre_warmup_cancelled(idle)
    except GenreWarmupCancelled:
        return
    raise AssertionError('expected GenreWarmupCancelled')
