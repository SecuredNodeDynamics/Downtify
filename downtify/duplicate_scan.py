"""Find duplicate audio files in the local library."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

from .downloader import (
    DUPLICATE_MATCH_ALBUM,
    DUPLICATE_MATCH_RECORDING,
    _normalize_duplicate_key,
    normalize_duplicate_match_mode,
)
from .library_identity import LibraryIdentityDB
from .library_index import list_library_files_fast

_AUDIO_SUFFIXES = {
    '.mp3',
    '.m4a',
    '.mp4',
    '.aac',
    '.flac',
    '.ogg',
    '.opus',
    '.wav',
}
_FORMAT_SCORE = {
    '.flac': 50,
    '.wav': 40,
    '.m4a': 30,
    '.mp4': 28,
    '.aac': 26,
    '.ogg': 24,
    '.opus': 24,
    '.mp3': 20,
}


def _safe_audio_path(root: Path, relative_file: str) -> Path:
    root = root.resolve()
    target = (root / str(relative_file or '')).resolve()
    if target != root and root not in target.parents:
        raise ValueError('Invalid library path')
    if not target.is_file() or target.suffix.lower() not in _AUDIO_SUFFIXES:
        raise ValueError('Unsupported audio file')
    return target


def _copy_payload(root: Path, item: dict[str, Any]) -> dict[str, Any] | None:
    relative = str(item.get('file') or '').strip()
    if not relative:
        return None
    try:
        path = _safe_audio_path(root, relative)
        size = path.stat().st_size
    except (OSError, ValueError):
        return None
    suffix = path.suffix.lower()
    return {
        'file': relative,
        'title': str(item.get('title') or path.stem),
        'artist': str(item.get('artist') or ''),
        'album': str(item.get('album') or ''),
        'size_bytes': size,
        'format': suffix.lstrip('.'),
        'keep': False,
        'spotify_id': str(item.get('spotify_id') or ''),
        'youtube_id': str(item.get('youtube_id') or ''),
        'mb_recording_id': str(item.get('mb_recording_id') or ''),
    }


def _keep_score(copy: dict[str, Any]) -> tuple[int, int, int]:
    suffix = f".{copy.get('format') or ''}"
    return (
        _FORMAT_SCORE.get(suffix, 0),
        int(copy.get('size_bytes') or 0),
        -len(str(copy.get('file') or '')),
    )


def _identity_lookup(
    identity_db: Optional[LibraryIdentityDB],
) -> dict[str, dict[str, str]]:
    if identity_db is None:
        return {}
    return {
        str(row['path']): row
        for row in identity_db.all_rows()
        if str(row.get('path') or '')
    }


def _group_key_for_copy(
    copy: dict[str, Any],
    *,
    mode: str,
) -> tuple[str, ...] | None:
    spotify_id = str(copy.get('spotify_id') or '').strip()
    youtube_id = str(copy.get('youtube_id') or '').strip()
    mb_id = str(copy.get('mb_recording_id') or '').strip()
    album_key = _normalize_duplicate_key(str(copy.get('album') or ''))

    if mode == DUPLICATE_MATCH_RECORDING:
        if spotify_id:
            return ('spotify', spotify_id)
        if youtube_id:
            return ('youtube', youtube_id)
        if mb_id:
            return ('mb', mb_id)
    else:
        if spotify_id and album_key:
            return ('spotify', spotify_id, album_key)
        if youtube_id and album_key:
            return ('youtube', youtube_id, album_key)
        if mb_id and album_key:
            return ('mb', mb_id, album_key)

    artist = _normalize_duplicate_key(str(copy.get('artist') or ''))
    title = _normalize_duplicate_key(str(copy.get('title') or ''))
    if not artist or not title:
        return None
    if mode == DUPLICATE_MATCH_ALBUM:
        return ('meta', artist, title, album_key)
    return ('meta', artist, title)


def find_duplicate_groups(
    root: Path,
    *,
    match_mode: str = DUPLICATE_MATCH_ALBUM,
    identity_db: Optional[LibraryIdentityDB] = None,
    rebuild_identity: bool = True,
) -> dict[str, Any]:
    base = root.resolve()
    mode = normalize_duplicate_match_mode(match_mode)
    if identity_db is not None and rebuild_identity:
        identity_db.rebuild_from_library(base)

    identity_by_path = _identity_lookup(identity_db)
    items = list_library_files_fast(base)
    grouped: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        relative = str(item.get('file') or '').strip()
        identity = identity_by_path.get(relative) or {}
        enriched = {
            **item,
            'spotify_id': identity.get('spotify_id') or '',
            'youtube_id': identity.get('youtube_id') or '',
            'mb_recording_id': identity.get('mb_recording_id') or '',
        }
        if identity.get('artist_key') and not enriched.get('artist'):
            enriched['artist'] = str(item.get('artist') or '')
        copy = _copy_payload(base, enriched)
        if copy is None:
            continue
        key = _group_key_for_copy(copy, mode=mode)
        if key is None:
            continue
        grouped[key].append(copy)

    groups: list[dict[str, Any]] = []
    extra_files = 0
    for key, copies in grouped.items():
        if len(copies) < 2:
            continue
        keep_index = max(
            range(len(copies)),
            key=lambda index: _keep_score(copies[index]),
        )
        for index, copy in enumerate(copies):
            copy['keep'] = index == keep_index
        extra_files += len(copies) - 1
        keeper = copies[keep_index]
        groups.append(
            {
                'id': f'{keeper["artist"]}::{keeper["title"]}::{key[0]}',
                'artist': keeper['artist'],
                'title': keeper['title'],
                'match_mode': mode,
                'copies': copies,
            }
        )
    groups.sort(
        key=lambda group: (group['artist'].casefold(), group['title'].casefold())
    )
    return {
        'scanned': len(items),
        'groups': groups,
        'duplicate_tracks': extra_files,
        'match_mode': mode,
    }


def _remove_empty_parents(root: Path, start: Path) -> None:
    current = start.parent
    while current != root and root in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def delete_library_files(
    root: Path,
    relative_files: list[str],
    *,
    identity_db: Optional[LibraryIdentityDB] = None,
) -> dict[str, Any]:
    base = root.resolve()
    deleted: list[str] = []
    errors: list[dict[str, str]] = []
    seen: set[str] = set()
    for relative in relative_files:
        name = str(relative or '').strip()
        if not name or name in seen:
            continue
        seen.add(name)
        try:
            target = _safe_audio_path(base, name)
            sidecar = target.with_suffix('.lrc')
            target.unlink()
            if sidecar.is_file():
                sidecar.unlink(missing_ok=True)
            _remove_empty_parents(base, target)
            if identity_db is not None:
                identity_db.delete_path(name)
            deleted.append(name)
        except (OSError, ValueError) as exc:
            errors.append({'file': name, 'detail': str(exc)})
    return {
        'deleted': deleted,
        'failed': errors,
        'deleted_count': len(deleted),
        'failed_count': len(errors),
    }
