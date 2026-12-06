"""Build a lightweight browse index for downloaded library files."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable

from .genres import (
    GENRE_LOOKUP_MISS,
    GenreWarmupCancelled,
    browse_genre,
    canonical_genre,
)
from .metadata_repair import (
    AUDIO_EXTENSIONS,
    _genre_from_path,
    _song_from_file,
    safe_library_path,
)
from .musicbrainz import (
    enrich_song_metadata,
    lookup_artist_genre,
    remember_artist_genre,
    warm_artist_genre_cache,
)

# Keep the listing in sync with the "is it already downloaded?" check
# (downloader._AUDIO_EXTENSIONS) and metadata repair so a file can never count
# as "owned" in search yet be invisible in the library. On the embedded Android
# backend a track can land as an ``.mp4``/``.wav`` container, so those must be
# listable too.
_LIST_EXTENSIONS = AUDIO_EXTENSIONS | {'.wav'}
_ALBUM_GENRE_CACHE_LOADED = False
_ALBUM_GENRE_CACHE: dict[str, str] = {}
_FAST_ENTRY_CACHE: dict[tuple[str, str, int, int], dict[str, Any]] = {}


def _data_dir() -> Path:
    import os

    return Path(
        os.getenv('DOWNTIFY_DATA_DIR', os.getenv('DATABASE_DIR', '/data'))
    )


def _album_genre_cache_path() -> Path:
    return _data_dir() / 'album_genre_cache.json'


def _load_album_genre_cache() -> None:
    global _ALBUM_GENRE_CACHE_LOADED
    if _ALBUM_GENRE_CACHE_LOADED:
        return
    path = _album_genre_cache_path()
    if path.exists():
        try:
            import json

            payload = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(payload, dict):
                for key, value in payload.items():
                    if not isinstance(key, str):
                        continue
                    raw = str(value or '')
                    if raw == GENRE_LOOKUP_MISS:
                        _ALBUM_GENRE_CACHE[key] = GENRE_LOOKUP_MISS
                        continue
                    genre = canonical_genre(raw)
                    if genre:
                        _ALBUM_GENRE_CACHE[key] = genre
        except Exception:
            pass
    _ALBUM_GENRE_CACHE_LOADED = True


def _save_album_genre_cache() -> None:
    import json

    path = _album_genre_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(_ALBUM_GENRE_CACHE, indent=2, sort_keys=True),
            encoding='utf-8',
        )
    except Exception:
        pass


def _remember_album_genre(album_key: str, genre: str) -> None:
    key = str(album_key or '').strip()
    if not key:
        return
    label = canonical_genre(genre)
    _load_album_genre_cache()
    _ALBUM_GENRE_CACHE[key] = label or GENRE_LOOKUP_MISS
    _save_album_genre_cache()


def _album_lookup_cached(album_key: str) -> bool:
    key = str(album_key or '').strip()
    if not key:
        return False
    _load_album_genre_cache()
    return key in _ALBUM_GENRE_CACHE


def _album_genre_from_cache(album_key: str) -> str:
    key = str(album_key or '').strip()
    if not key:
        return ''
    _load_album_genre_cache()
    raw = _ALBUM_GENRE_CACHE.get(key, '')
    if raw == GENRE_LOOKUP_MISS:
        return ''
    return canonical_genre(raw)


def _path_parts(file: str) -> list[str]:
    return [
        part.strip() for part in str(file or '').split('/') if part.strip()
    ]


def _unique_artist_names(*values: Any) -> list[str]:
    artists: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, list):
            items = value
        else:
            items = re.split(r'[,/&]+', str(value))
        for item in items:
            name = str(item or '').strip()
            if not name:
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            artists.append(name)
    return artists


def _artists_for_entry(
    file: str,
    song: dict[str, Any],
    primary: str,
) -> list[str]:
    parts = _path_parts(file)
    folder_artist = parts[0] if len(parts) > 1 else ''
    artists = _unique_artist_names(
        song.get('artists'),
        primary,
        folder_artist,
    )
    if artists:
        return artists
    if primary:
        return [primary]
    return []


def _artist_name(file: str, song: dict[str, Any]) -> str:
    parts = _path_parts(file)
    if len(parts) > 1:
        return parts[0]
    artists = song.get('artists') or []
    if artists:
        return str(artists[0]).strip()
    stem = Path(file).stem
    if ' - ' in stem:
        return stem.split(' - ', 1)[0].strip()
    return ''


def _album_name(file: str, song: dict[str, Any]) -> str:
    parts = _path_parts(file)
    if len(parts) > 2:
        return parts[1]
    return str(song.get('album_name') or '').strip()


def _song_from_file_safe(path: Path) -> dict[str, Any]:
    try:
        return _song_from_file(path)
    except Exception:
        stem = path.stem
        if re.match(r'^\d+\s*-\s*', stem):
            title = re.sub(r'^\d+\s*-\s*', '', stem).strip() or stem
            return {
                'name': title,
                'artists': [],
                'album_name': '',
                'genre': '',
            }
        if ' - ' in stem:
            artist, title = stem.split(' - ', 1)
            return {
                'name': title.strip(),
                'artists': [artist.strip()],
                'album_name': '',
                'genre': '',
            }
        return {'name': stem, 'artists': [], 'album_name': '', 'genre': ''}


def _album_folder_key(file: str) -> str:
    parts = _path_parts(file)
    if len(parts) > 2:
        return f'{parts[0]}\0{parts[1]}'
    return ''


def _library_genre_fields(genre: str) -> dict[str, str]:
    canonical = canonical_genre(genre)
    browse = browse_genre(canonical) if canonical else ''
    return {
        'genre': canonical,
        # Never fall back to the detailed canonical tag for browse — that
        # spilled micro-genres into the Library genre grid.
        'browse_genre': browse,
    }


def rematerialize_browse_genres(
    items: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Recompute browse parents for every tagged track and unify album buckets.

    Keeps detailed ``genre`` labels for subgenre chips, but forces ``browse_genre``
    into the fixed Spotify-style parent list so Library stays scrollable.
    """

    if not items:
        return items

    for item in items:
        genre = canonical_genre(item.get('genre') or '')
        if genre:
            item.update(_library_genre_fields(genre))
        else:
            item['genre'] = ''
            item['browse_genre'] = ''

    album_votes: dict[str, dict[str, int]] = {}
    for item in items:
        album_key = _album_folder_key(str(item.get('file') or ''))
        browse = str(item.get('browse_genre') or '').strip()
        if not album_key or not browse:
            continue
        votes = album_votes.setdefault(album_key, {})
        votes[browse] = votes.get(browse, 0) + 1

    album_browse: dict[str, str] = {}
    for album_key, votes in album_votes.items():
        album_browse[album_key] = max(
            votes.items(), key=lambda pair: (pair[1], pair[0])
        )[0]

    artist_votes: dict[str, dict[str, int]] = {}
    for item in items:
        artist = str(item.get('artist') or '').strip()
        browse = str(item.get('browse_genre') or '').strip()
        if not artist or artist == 'Unknown Artist' or not browse:
            continue
        votes = artist_votes.setdefault(artist, {})
        votes[browse] = votes.get(browse, 0) + 1

    artist_browse: dict[str, str] = {}
    for artist, votes in artist_votes.items():
        artist_browse[artist] = max(
            votes.items(), key=lambda pair: (pair[1], pair[0])
        )[0]

    for item in items:
        album_key = _album_folder_key(str(item.get('file') or ''))
        artist = str(item.get('artist') or '').strip()
        preferred = album_browse.get(album_key) or artist_browse.get(artist) or ''
        if preferred:
            item['browse_genre'] = preferred
        elif not canonical_genre(item.get('genre') or ''):
            item['browse_genre'] = ''

    return items


def enrich_library_genres(items: list[dict[str, str]]) -> list[dict[str, str]]:
    """Fill missing genres from album/artist peers and the on-disk artist cache."""

    if not items:
        return items

    by_artist: dict[str, str] = {}
    by_album: dict[str, str] = {}

    for item in items:
        genre = canonical_genre(item.get('genre') or '')
        if genre:
            fields = _library_genre_fields(genre)
            item.update(fields)
            artist = str(item.get('artist') or '').strip()
            if artist and artist not in by_artist:
                by_artist[artist] = genre
            album_key = _album_folder_key(str(item.get('file') or ''))
            if album_key and album_key not in by_album:
                by_album[album_key] = genre

    for item in items:
        if canonical_genre(item.get('genre') or ''):
            continue
        file = str(item.get('file') or '')
        artist = str(item.get('artist') or '').strip()
        genre = canonical_genre(
            by_album.get(_album_folder_key(file))
            or by_artist.get(artist)
            or _album_genre_from_cache(_album_folder_key(file))
            or lookup_artist_genre(artist, fetch=False)
        )
        if genre:
            item.update(_library_genre_fields(genre))

    return rematerialize_browse_genres(items)


def _genre_for_entry(
    path: Path,
    song: dict[str, Any],
    artist: str,
    artist_genres: dict[str, str],
    *,
    fetch_missing_genres: bool,
) -> str:
    genre = canonical_genre(
        str(song.get('genre') or '').strip() or _genre_from_path(path)
    )
    if genre or not artist or artist == 'Unknown Artist':
        return genre

    if artist in artist_genres:
        return artist_genres[artist]

    genre = canonical_genre(
        lookup_artist_genre(artist, fetch=fetch_missing_genres)
    )
    artist_genres[artist] = genre
    return genre


def read_library_entry(
    root: Path,
    relative: str,
    artist_genres: dict[str, str],
    *,
    fetch_missing_genres: bool,
) -> dict[str, str]:
    path = safe_library_path(root, relative)
    song = _song_from_file_safe(path)
    artist = _artist_name(relative, song) or 'Unknown Artist'
    album = _album_name(relative, song)
    if not album:
        album = _album_name_from_tags(path)
    genre = _genre_for_entry(
        path,
        song,
        artist,
        artist_genres,
        fetch_missing_genres=fetch_missing_genres,
    )
    title = str(song.get('name') or path.stem).strip() or path.stem
    artists = _artists_for_entry(relative, song, artist)
    return {
        'file': relative,
        'title': title,
        'artist': artist,
        'artists': artists,
        'album': album,
        **_library_genre_fields(genre),
    }


def _album_name_from_tags(path: Path) -> str:
    try:
        from mutagen.id3 import ID3

        tags = ID3(str(path))
        frame = tags.get('TALB')
        if frame is None:
            return ''
        text = getattr(frame, 'text', None)
        if text:
            return str(text[0]).strip()
        return str(frame).strip()
    except Exception:
        return ''


def _artists_from_path_tags(path: Path) -> list[str]:
    try:
        artists = _song_from_file(path).get('artists') or []
        if artists:
            return _unique_artist_names(artists)
    except Exception:
        pass
    try:
        from mutagen.id3 import ID3

        tags = ID3(str(path))
        frame = tags.get('TPE1')
        if frame is None:
            return []
        text = getattr(frame, 'text', None)
        value = ', '.join(str(item) for item in text) if text else str(frame)
        return _unique_artist_names(value)
    except Exception:
        return []


def _title_from_stem(stem: str) -> str:
    text = str(stem or '').strip()
    if not text:
        return ''
    # Common download names: "01 - Title" / "Artist - Title"
    stripped = re.sub(r'^\d+\s*-\s*', '', text).strip()
    if stripped:
        text = stripped
    if ' - ' in text:
        text = text.split(' - ', 1)[-1].strip() or text
    return text


def read_library_entry_fast(
    root: Path,
    relative: str,
) -> dict[str, str]:
    """Build a browse entry without per-file tag I/O when the tree is organized.

    Artist/Album/track layouts are derived from the path only. Shallow layouts
    (Artist/track or a flat file) still read tags because album/title often
    live only in the file. Album-level tag sampling for genres and featured
    artists happens once per folder in :func:`list_library_files_fast`.
    """

    path = safe_library_path(root, relative)
    parts = _path_parts(relative)
    stem = path.stem

    # Artist / Album / track.ext — never touch the file on the hot path.
    # A full mutagen pass over a large NFS library freezes the UI for minutes.
    if len(parts) > 2:
        artist = parts[0] or 'Unknown Artist'
        album = parts[1]
        title = _title_from_stem(stem) or stem
        return {
            'file': relative,
            'title': title,
            'artist': artist,
            'artists': [artist] if artist else [],
            'album': album,
            'genre': '',
            'browse_genre': '',
        }

    song = _song_from_file_safe(path)
    artist = _artist_name(relative, song) or 'Unknown Artist'
    album = _album_name(relative, song)
    if not album:
        album = _album_name_from_tags(path)
    tagged_title = str(song.get('name') or '').strip()
    title = tagged_title or _title_from_stem(stem) or stem
    genre = canonical_genre(
        str(song.get('genre') or '').strip() or _genre_from_path(path)
    )
    genre_fields = (
        _library_genre_fields(genre)
        if genre
        else {
            'genre': '',
            'browse_genre': '',
        }
    )
    artists = _artists_for_entry(relative, song, artist)
    return {
        'file': relative,
        'title': title or stem,
        'artist': artist,
        'artists': artists,
        'album': album,
        **genre_fields,
    }


def _read_album_tag_sample(path: Path) -> dict[str, Any]:
    """Read only the fields we need for one album sample file."""

    artists: list[str] = []
    genre = ''
    album = ''
    try:
        from mutagen.id3 import ID3

        tags = ID3(str(path))
        frame = tags.get('TPE1')
        if frame is not None:
            text = getattr(frame, 'text', None)
            value = (
                ', '.join(str(item) for item in text) if text else str(frame)
            )
            artists = _unique_artist_names(value)
        frame = tags.get('TCON')
        if frame is not None:
            text = getattr(frame, 'text', None)
            genre = str(text[0] if text else frame).strip()
        frame = tags.get('TALB')
        if frame is not None:
            text = getattr(frame, 'text', None)
            album = str(text[0] if text else frame).strip()
        return {
            'artists': artists,
            'genre': canonical_genre(genre),
            'album': album,
        }
    except Exception:
        pass
    try:
        song = _song_from_file_safe(path)
        return {
            'artists': _unique_artist_names(song.get('artists')),
            'genre': canonical_genre(str(song.get('genre') or '')),
            'album': str(song.get('album_name') or '').strip(),
        }
    except Exception:
        return {'artists': [], 'genre': '', 'album': ''}


def _enrich_album_samples(
    root: Path,
    items: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Fill genre / featured artists with at most one tag read per album.

    Albums already present in the genre cache skip file I/O entirely so a
    warm household library on NFS stays responsive.
    """

    if not items:
        return items

    samples: dict[str, dict[str, Any]] = {}
    learned_genres = 0
    for item in items:
        relative = str(item.get('file') or '')
        album_key = _album_folder_key(relative)
        if not album_key or album_key in samples:
            continue
        try:
            path = safe_library_path(root, relative)
        except ValueError:
            samples[album_key] = {
                'artists': [],
                'genre': _album_genre_from_cache(album_key),
                'album': '',
            }
            continue
        sample = _read_album_tag_sample(path)
        if not sample.get('genre'):
            sample['genre'] = _album_genre_from_cache(album_key)
        samples[album_key] = sample
        if sample.get('genre'):
            key = str(album_key or '').strip()
            if key:
                _load_album_genre_cache()
                if _ALBUM_GENRE_CACHE.get(key) != str(sample['genre']):
                    _ALBUM_GENRE_CACHE[key] = str(sample['genre'])
                    learned_genres += 1

    if learned_genres:
        _save_album_genre_cache()

    for item in items:
        album_key = _album_folder_key(str(item.get('file') or ''))
        if not album_key:
            continue
        sample = samples.get(album_key) or {}
        if not canonical_genre(item.get('genre') or '') and sample.get('genre'):
            item.update(_library_genre_fields(str(sample['genre'])))
        sample_artists = list(sample.get('artists') or [])
        if len(sample_artists) > 1:
            primary = str(item.get('artist') or '').strip()
            item['artists'] = _unique_artist_names(sample_artists, primary)

    return items


def list_library_files_fast(root: Path) -> list[dict[str, str]]:
    base = root.resolve()
    if not base.exists():
        return []

    items: list[dict[str, str]] = []
    next_cache: dict[tuple[str, str, int, int], dict[str, Any]] = {}
    root_key = str(base)
    for path in _iter_audio_files(base):
        relative = path.relative_to(base).as_posix()
        try:
            stat = path.stat()
        except OSError:
            continue
        cache_key = (
            root_key,
            relative,
            int(stat.st_mtime_ns),
            int(stat.st_size),
        )
        entry = _FAST_ENTRY_CACHE.get(cache_key)
        if entry is None:
            try:
                entry = read_library_entry_fast(base, relative)
            except ValueError:
                continue
        next_cache[cache_key] = entry
        item = dict(entry)
        # Health / library size use this; the stat above already paid for it.
        item['size_bytes'] = int(stat.st_size)
        items.append(item)
    _FAST_ENTRY_CACHE.clear()
    _FAST_ENTRY_CACHE.update(next_cache)
    # Optional album tag sampling (one file per album) for genre / featured
    # artists. Disabled by default — a large NFS library cannot afford even
    # O(albums) mutagen reads on the browse path. Enable with
    # DOWNTIFY_LIBRARY_TAG_SAMPLES=1 when you want richer first-pass metadata.
    if os.getenv('DOWNTIFY_LIBRARY_TAG_SAMPLES', '').strip().lower() in {
        '1',
        'true',
        'yes',
    }:
        items = _enrich_album_samples(base, items)
    return enrich_library_genres(items)


def _iter_audio_files(base: Path):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for name in sorted(filenames):
            suffix = Path(name).suffix.lower()
            if suffix not in _LIST_EXTENSIONS:
                continue
            yield Path(dirpath) / name


def list_library_files(
    root: Path,
    *,
    fetch_missing_genres: bool = True,
) -> list[dict[str, str]]:
    base = root.resolve()
    if not base.exists():
        return []

    artist_genres: dict[str, str] = {}
    items: list[dict[str, str]] = []
    for path in _iter_audio_files(base):
        relative = path.relative_to(base).as_posix()
        try:
            items.append(
                read_library_entry(
                    base,
                    relative,
                    artist_genres,
                    fetch_missing_genres=fetch_missing_genres,
                )
            )
        except ValueError:
            continue
    return enrich_library_genres(items)


def _album_samples_without_genre(
    items: list[dict[str, str]],
) -> list[tuple[str, str]]:
    seen: set[str] = set()
    samples: list[tuple[str, str]] = []
    for item in items:
        if canonical_genre(item.get('genre') or ''):
            continue
        album_key = _album_folder_key(str(item.get('file') or ''))
        if not album_key or album_key in seen:
            continue
        if _album_lookup_cached(album_key):
            continue
        seen.add(album_key)
        samples.append((album_key, str(item.get('file') or '')))
    return samples


def _raise_if_genre_warmup_cancelled(cancel_event: Any) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise GenreWarmupCancelled()


def _remember_genre_for_path(path: Path, genre: str) -> None:
    label = canonical_genre(genre)
    if not label:
        return
    parent = path.parent
    grand = parent.parent
    if grand == parent or not parent.name or not grand.name:
        return
    _remember_album_genre(f'{grand.name}\0{parent.name}', label)


def apply_genre_tag(path: Path, genre: str) -> bool:
    """Write *genre* onto *path* when the file does not already have one."""

    from mutagen import File as MutagenFile
    from mutagen.id3 import ID3, TCON, ID3NoHeaderError

    label = canonical_genre(genre)
    if not label:
        return False
    wrote = False
    try:
        audio = MutagenFile(str(path), easy=True)
        if audio is not None:
            if getattr(audio, 'tags', None) is None:
                audio.add_tags()
            raw = audio.tags.get('genre') if audio.tags is not None else None
            existing = ''
            if isinstance(raw, list) and raw:
                existing = str(raw[0] or '')
            elif raw:
                existing = str(raw)
            if canonical_genre(existing):
                return False
            audio['genre'] = label
            audio.save()
            wrote = True
    except Exception:
        pass
    if not wrote:
        try:
            try:
                tags = ID3(str(path))
            except ID3NoHeaderError:
                tags = ID3()
            frame = tags.get('TCON')
            existing = ''
            if frame is not None:
                text = getattr(frame, 'text', None)
                existing = str(text[0] if text else frame)
            if canonical_genre(existing):
                return False
            tags.add(TCON(encoding=3, text=label))
            tags.save(path)
            wrote = True
        except Exception:
            return False
    if wrote:
        _remember_genre_for_path(path, label)
    return wrote


def _write_filled_genres(
    root: Path,
    items: list[dict[str, str]],
    missing_files: set[str],
) -> None:
    for item in items:
        relative = str(item.get('file') or '')
        if relative not in missing_files:
            continue
        genre = canonical_genre(item.get('genre') or '')
        if not genre:
            continue
        try:
            path = safe_library_path(root, relative)
        except ValueError:
            continue
        if apply_genre_tag(path, genre):
            missing_files.discard(relative)


def warm_library_genres(
    root: Path,
    *,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: Any = None,
) -> dict[str, int]:
    """Populate genre cache and album tags via MusicBrainz in the background."""

    _raise_if_genre_warmup_cancelled(cancel_event)
    if progress_cb is not None:
        progress_cb({'phase': 'library', 'current': 0, 'total': 0})
    items = list_library_files_fast(root)
    missing_files = {
        str(item.get('file') or '')
        for item in items
        if str(item.get('file') or '')
        and not canonical_genre(item.get('genre') or '')
    }
    missing_artists = sorted({
        item['artist']
        for item in items
        if item['artist']
        and item['artist'] != 'Unknown Artist'
        and not canonical_genre(item.get('genre') or '')
    })
    artists_warmed = 0
    if missing_artists:
        artists_warmed = warm_artist_genre_cache(
            missing_artists,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        ) or 0

    _raise_if_genre_warmup_cancelled(cancel_event)
    items = enrich_library_genres(items)
    _write_filled_genres(root, items, missing_files)
    album_samples = _album_samples_without_genre(items)
    albums_warmed = 0
    for index, (_album_key, relative) in enumerate(album_samples, start=1):
        _raise_if_genre_warmup_cancelled(cancel_event)
        try:
            path = safe_library_path(root, relative)
            song = _song_from_file_safe(path)
            enriched = enrich_song_metadata(song)
            genre = canonical_genre(str(enriched.get('genre') or ''))
            _remember_album_genre(_album_key, genre)
            if genre:
                albums_warmed += 1
                remember_artist_genre(_artist_name(relative, enriched), genre)
                for item in items:
                    if _album_folder_key(str(item.get('file') or '')) != (
                        _album_key
                    ):
                        continue
                    if canonical_genre(item.get('genre') or ''):
                        continue
                    item.update(_library_genre_fields(genre))
                _write_filled_genres(root, items, missing_files)
        except GenreWarmupCancelled:
            raise
        except Exception:
            continue
        if progress_cb is not None:
            progress_cb({
                'phase': 'albums',
                'current': index,
                'total': len(album_samples),
                'albums_warmed': albums_warmed,
            })

    _raise_if_genre_warmup_cancelled(cancel_event)
    final_items = enrich_library_genres(items)
    # Always rematerialize browse parents for the whole library so Update Genres
    # cleans up older micro-genre browse labels, not only missing tags.
    final_items = rematerialize_browse_genres(final_items)
    _write_filled_genres(root, final_items, missing_files)
    tagged = sum(
        1 for item in final_items if canonical_genre(item.get('genre') or '')
    )
    return {
        'artists_warmed': artists_warmed,
        'albums_warmed': albums_warmed,
        'tagged_tracks': tagged,
        'total_tracks': len(final_items),
    }


def schedule_artist_genre_warmup(root: Path) -> None:
    """Warm the artist genre cache for artists missing file tags."""

    warm_library_genres(root)


def media_item_key(item: dict[str, Any]) -> str:
    for field in ('song_id', 'browse_id', 'url'):
        value = str(item.get(field) or '').strip()
        if value:
            return value
    return ''


def _artist_keys(item: dict[str, Any]) -> set[str]:
    from .downloader import _normalize_duplicate_key

    keys: set[str] = set()
    for artist in item.get('artists') or []:
        key = _normalize_duplicate_key(str(artist or ''))
        if key:
            keys.add(key)
    combined = str(item.get('artist') or '').strip()
    if combined:
        for part in re.split(r'[,/&]+', combined):
            key = _normalize_duplicate_key(part)
            if key:
                keys.add(key)
    return keys


def _artist_keys_match(left: set[str], right: str) -> bool:
    from .downloader import _normalize_duplicate_key

    if not left:
        return True
    item_key = _normalize_duplicate_key(right)
    if not item_key:
        return False
    if item_key in left:
        return True
    return any(
        ak in item_key or item_key in ak for ak in left if ak and item_key
    )


def _library_item_artist_names(item: dict[str, Any]) -> list[str]:
    names = _unique_artist_names(item.get('artists'), item.get('artist'))
    primary = str(item.get('artist') or '').strip()
    if names:
        return names
    return [primary] if primary else []


def track_in_library_from_metadata(
    song: dict[str, Any],
    items: list[dict[str, str]],
) -> bool:
    from .downloader import _normalize_duplicate_key

    title_key = _normalize_duplicate_key(str(song.get('name') or ''))
    if not title_key:
        return False
    artist_keys = _artist_keys(song)
    for item in items:
        item_title = _normalize_duplicate_key(str(item.get('title') or ''))
        if item_title != title_key:
            continue
        for lib_artist in _library_item_artist_names(item):
            if _artist_keys_match(artist_keys, lib_artist):
                return True
    return False


def album_in_library(
    album: dict[str, Any],
    items: list[dict[str, str]],
) -> bool:
    from .downloader import _normalize_duplicate_key

    album_name = str(
        album.get('name') or album.get('album_name') or ''
    ).strip()
    if not album_name:
        return False

    album_key = _normalize_duplicate_key(album_name)
    if not album_key:
        return False

    expected_tracks = _expected_album_track_count(album)
    matched = 0
    artist_keys = _artist_keys(album)
    for item in items:
        if _normalize_duplicate_key(str(item.get('album') or '')) != album_key:
            continue
        for lib_artist in _library_item_artist_names(item):
            if _artist_keys_match(artist_keys, lib_artist):
                matched += 1
                break
    if expected_tracks > 0:
        return matched >= expected_tracks
    return False


def _expected_album_track_count(album: dict[str, Any]) -> int:
    for field in (
        'track_count',
        'album_track_total',
        'tracks_count',
        'total_tracks',
    ):
        try:
            count = int(album.get(field) or 0)
        except (TypeError, ValueError):
            count = 0
        if count > 0:
            return count
    tracks = album.get('tracks')
    return len(tracks) if isinstance(tracks, list) else 0


def media_in_library(
    item: dict[str, Any],
    *,
    downloader: Any,
    library_items: list[dict[str, str]],
    stem_index: Any = None,
) -> bool:
    media_type = str(item.get('media_type') or 'track').strip().lower()
    if media_type == 'album':
        return album_in_library(item, library_items)
    if track_in_library_from_metadata(item, library_items):
        return True
    if downloader is not None and downloader.duplicate_filename_for(
        item, stem_index=stem_index
    ):
        return True
    return False


_library_changed_callbacks: list[Callable[[], None]] = []


def register_library_changed_callback(callback: Callable[[], None]) -> None:
    _library_changed_callbacks.append(callback)


def clear_fast_library_entry_cache() -> None:
    _FAST_ENTRY_CACHE.clear()


def notify_library_changed() -> None:
    clear_fast_library_entry_cache()
    for callback in list(_library_changed_callbacks):
        try:
            callback()
        except Exception:
            pass
