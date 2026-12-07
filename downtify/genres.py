"""Spotify-style genre normalization and browse grouping."""

from __future__ import annotations

import re
from typing import Any


class GenreWarmupCancelled(Exception):
    """Raised when a live genre lookup is stopped from the UI."""


GENRE_LOOKUP_MISS = '-'


_BROWSE_GENRES: tuple[str, ...] = (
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
)

_NON_GENRE_EXACT: frozenset[str] = frozenset({
    'academy award winner',
    'american',
    'british',
    'british choir',
    'choir',
    'composer',
    'conductor',
    'female vocalists',
    'film composer',
    'finnish',
    'french',
    'german',
    'guitar player',
    'guitarist',
    'instrumental',
    'male vocalists',
    'musician',
    'orchestra',
    'pianist',
    'producer',
    'seen live',
    'singer',
    'songwriter',
    'soprano',
    'tenor',
    'under 2000 listeners',
    'vocalist',
    'vocalists',
})

_GENRE_SUFFIXES: tuple[str, ...] = (
    'rock',
    'pop',
    'jazz',
    'metal',
    'hop',
    'wave',
    'core',
    'house',
    'step',
    'folk',
    'blues',
    'soul',
    'funk',
    'punk',
    'disco',
    'techno',
    'trance',
    'ambient',
    'classical',
    'country',
    'reggae',
    'latin',
    'gospel',
    'grunge',
    'ska',
)

_BROWSE_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (('hip hop', 'hip-hop', 'rap', 'trap', 'drill', 'grime', 'gangsta'), 'Hip-Hop'),
    (('r&b', 'rnb', 'neo soul', 'contemporary r&b'), 'R&B'),
    (('soul', 'motown'), 'Soul'),
    (('funk', 'boogie'), 'Funk'),
    (
        (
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
        ),
        'Electronic',
    ),
    (('dance', 'disco', 'eurodance'), 'Dance'),
    (
        ('latin', 'reggaeton', 'salsa', 'bachata', 'cumbia', 'merengue', 'latin pop'),
        'Latin',
    ),
    (('jazz', 'bebop', 'swing', 'smooth jazz'), 'Jazz'),
    (
        (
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
        ),
        'Classical',
    ),
    (('country', 'bluegrass', 'americana', 'country rap'), 'Country'),
    (
        ('metal', 'hardcore', 'death metal', 'thrash', 'black metal', 'heavy metal'),
        'Metal',
    ),
    (('punk', 'post-punk', 'emo'), 'Punk'),
    (('indie', 'indie rock', 'indie pop', 'shoegaze'), 'Indie'),
    (('folk', 'acoustic', 'singer-songwriter'), 'Folk'),
    (('reggae', 'dub', 'ska', 'dancehall'), 'Reggae'),
    (('blues', 'delta blues'), 'Blues'),
    (
        ('rock', 'alternative', 'grunge', 'post-rock', 'hard rock', 'classic rock'),
        'Rock',
    ),
    (
        (
            'pop',
            'k-pop',
            'j-pop',
            'synth-pop',
            'synthpop',
            'dance pop',
            'art pop',
        ),
        'Pop',
    ),
    (
        ('soundtrack', 'score', 'film score', 'film', 'game soundtrack', 'ost'),
        'Soundtrack',
    ),
    (('world', 'afrobeat', 'celtic', 'flamenco', 'bossa nova'), 'World'),
    (
        (
            'gospel',
            'christian',
            'worship',
            'ccm',
            'contemporary christian',
            'christian rock',
            'christian pop',
            'praise',
        ),
        'Christian',
    ),
    (('easy listening', 'lounge', 'exotica'), 'Jazz'),
    (('new age',), 'World'),
    (
        (
            'holiday',
            'christmas',
            'xmas',
            'x-mas',
            'noel',
            'weihnachten',
            'christmas music',
        ),
        'Christmas',
    ),
    (
        (
            'russian',
            'russian pop',
            'russian rock',
            'russian rap',
            'russian hip hop',
            'russisch',
        ),
        'Russian',
    ),
    (('children', 'kids', 'nursery'), 'Pop'),
    (('comedy', 'spoken', 'spoken word', 'audiobook'), 'World'),
    (('oldies', 'adult contemporary', 'soft rock'), 'Pop'),
    (('ballad',), 'Pop'),
)

_SLUG_RE = re.compile(r'[^a-z0-9&]+')


def _slug(value: str) -> str:
    text = str(value or '').strip().casefold()
    text = text.replace('&', ' and ')
    text = _SLUG_RE.sub(' ', text)
    return ' '.join(text.split())


def _title_case_genre(value: str) -> str:
    raw = ' '.join(str(value or '').strip().split())
    if not raw:
        return ''
    folded = raw.casefold().replace('-', ' ')
    if folded in {'r&b', 'rnb', 'r and b'}:
        return 'R&B'
    if folded in {'hip hop', 'hiphop'}:
        return 'Hip-Hop'
    if raw.casefold() in {'edm', 'idm'}:
        return raw.upper()
    return raw.title()


def _split_genre_parts(value: str) -> list[str]:
    raw = str(value or '').strip()
    if not raw:
        return []
    for separator in (';', '/', '|'):
        if separator in raw:
            return [part.strip() for part in raw.split(separator) if part.strip()]
    if ',' in raw:
        return [part.strip() for part in raw.split(',') if part.strip()]
    return [raw]


def is_non_genre_tag(value: str) -> bool:
    slug = _slug(value)
    if not slug:
        return True
    if slug in _NON_GENRE_EXACT:
        return True
    if slug in {'american', 'british', 'french', 'finnish', 'german', 'spanish'}:
        return True
    if slug.endswith(' composer'):
        return True
    if slug.endswith(' choir'):
        return True
    return False


def is_recognized_genre(value: str) -> bool:
    slug = _slug(value)
    if not slug or is_non_genre_tag(slug):
        return False
    for keywords, _parent in _BROWSE_RULES:
        for keyword in keywords:
            key = _slug(keyword)
            if key and (slug == key or key in slug):
                return True
    for suffix in _GENRE_SUFFIXES:
        if slug == suffix or slug.endswith(f' {suffix}'):
            return True
    return False


def normalize_genre_label(value: str) -> str:
    parts = _split_genre_parts(value)
    for part in parts:
        if is_recognized_genre(part):
            return _title_case_genre(part)
    for part in parts:
        if not is_non_genre_tag(part):
            return _title_case_genre(part)
    return ''


def canonical_genre(value: str) -> str:
    """Return a cleaned Spotify-style genre label or an empty string."""

    return normalize_genre_label(value)


def browse_genre(value: str) -> str:
    """Map a genre label to a fixed Spotify-style browse category.

    Only returns members of ``_BROWSE_GENRES`` (or empty). Never returns a
    free-form micro-tag — that kept Library genre grids long and messy.
    """

    slug = _slug(value)
    if not slug:
        return ''
    # Exact parent match first (e.g. already-normalized "Rock").
    for parent in _BROWSE_GENRES:
        if slug == _slug(parent):
            return parent
    matches: list[tuple[int, str]] = []
    for keywords, parent in _BROWSE_RULES:
        for keyword in keywords:
            key = _slug(keyword)
            if not key:
                continue
            if slug == key or key in slug or slug in key:
                matches.append((len(key), parent))
    if matches:
        parent = max(matches, key=lambda item: item[0])[1]
        return parent if parent in _BROWSE_GENRES else ''
    # Suffix fallbacks for tags like "progressive rock" / "synthpop" that did
    # not hit a keyword rule but still belong to a fixed parent.
    if slug.endswith(' metal') or slug == 'metal':
        return 'Metal'
    if slug.endswith(' punk') or slug == 'punk':
        return 'Punk'
    if slug.endswith(' jazz') or slug == 'jazz':
        return 'Jazz'
    if slug.endswith(' blues') or slug == 'blues':
        return 'Blues'
    if slug.endswith(' folk') or slug == 'folk':
        return 'Folk'
    if slug.endswith(' country') or slug == 'country':
        return 'Country'
    if slug.endswith(' reggae') or slug == 'reggae':
        return 'Reggae'
    if slug.endswith(' soul') or slug == 'soul':
        return 'Soul'
    if slug.endswith(' funk') or slug == 'funk':
        return 'Funk'
    if (
        slug.endswith(' rock')
        or slug == 'rock'
        or slug.endswith('grunge')
        or slug == 'grunge'
    ):
        return 'Rock'
    if any(
        token in slug
        for token in (
            'hip hop',
            'hiphop',
            'rap',
            'trap',
            'drill',
            'grime',
        )
    ):
        return 'Hip-Hop'
    if (
        slug.endswith(' pop')
        or slug.endswith('-pop')
        or slug == 'pop'
        or slug in {'k pop', 'j pop', 'synthpop'}
    ):
        return 'Pop'
    if any(
        token in slug
        for token in (
            'house',
            'techno',
            'trance',
            'dubstep',
            'ambient',
            'edm',
            'electro',
            'synth',
        )
    ):
        return 'Electronic'
    return ''


def pick_genre_from_tags(tags: Any) -> str:
    """Pick the best genre from a MusicBrainz-style tag list."""

    if not isinstance(tags, list):
        return ''
    ranked = [
        item
        for item in tags
        if isinstance(item, dict) and str(item.get('name') or '').strip()
    ]
    if not ranked:
        return ''
    ranked.sort(key=lambda item: int(item.get('count') or 0), reverse=True)
    for item in ranked:
        genre = canonical_genre(str(item.get('name') or ''))
        if genre:
            return genre
    return ''


def pick_genre_from_tag_names(names: list[str]) -> str:
    """Pick the best genre from plain tag names (e.g. Last.fm)."""

    for name in names:
        genre = canonical_genre(name)
        if genre:
            return genre
    return ''


def browse_genres() -> tuple[str, ...]:
    return _BROWSE_GENRES
