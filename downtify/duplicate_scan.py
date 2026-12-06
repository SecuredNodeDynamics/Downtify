"""Find duplicate audio files in the local library."""

from __future__ import annotations

import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Optional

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

ProgressCallback = Callable[[dict[str, Any]], None]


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
    suffix = f'.{copy.get("format") or ""}'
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
    album_key = (
        _normalize_duplicate_key(str(copy.get('album') or ''))
        or str(copy.get('album_key') or '').strip()
    )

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

    artist = str(
        copy.get('artist_key') or ''
    ).strip() or _normalize_duplicate_key(str(copy.get('artist') or ''))
    title = str(
        copy.get('title_key') or ''
    ).strip() or _normalize_duplicate_key(str(copy.get('title') or ''))
    if not artist or not title:
        return None
    if mode == DUPLICATE_MATCH_ALBUM:
        return ('meta', artist, title, album_key)
    return ('meta', artist, title)


def _build_group(
    key: tuple[str, ...],
    copies: list[dict[str, Any]],
    *,
    mode: str,
) -> dict[str, Any]:
    # Fresh keep flags for this snapshot so progressive UI stays accurate.
    ranked = list(copies)
    keep_index = max(
        range(len(ranked)), key=lambda index: _keep_score(ranked[index])
    )
    snapshot_copies: list[dict[str, Any]] = []
    for index, copy in enumerate(ranked):
        snapshot_copies.append({**copy, 'keep': index == keep_index})
    keeper = snapshot_copies[keep_index]
    return {
        'id': f'{keeper["artist"]}::{keeper["title"]}::{key[0]}',
        'artist': keeper['artist'],
        'title': keeper['title'],
        'match_mode': mode,
        'copies': snapshot_copies,
    }


def _groups_from_buckets(
    grouped: dict[tuple[str, ...], list[dict[str, Any]]],
    *,
    mode: str,
    sort: bool,
) -> tuple[list[dict[str, Any]], int]:
    groups: list[dict[str, Any]] = []
    extra_files = 0
    for key, copies in grouped.items():
        if len(copies) < 2:
            continue
        group = _build_group(key, copies, mode=mode)
        groups.append(group)
        extra_files += len(group['copies']) - 1
    if sort:
        groups.sort(
            key=lambda group: (
                group['artist'].casefold(),
                group['title'].casefold(),
            )
        )
    return groups, extra_files


def find_duplicate_groups(
    root: Path,
    *,
    match_mode: str = DUPLICATE_MATCH_ALBUM,
    identity_db: Optional[LibraryIdentityDB] = None,
    rebuild_identity: bool = False,
    on_progress: Optional[ProgressCallback] = None,
    progress_interval_s: float = 0.25,
) -> dict[str, Any]:
    """Find duplicate audio files under ``root``.

    Identity rebuild is off by default: a full mutagen walk freezes large /
    NFS libraries. Downtify already upserts identities on download, and path
    metadata from :func:`list_library_files_fast` is enough for meta matching.
    """

    base = root.resolve()
    mode = normalize_duplicate_match_mode(match_mode)
    last_publish = 0.0
    published_group_count = 0

    def publish(
        *,
        phase: str,
        status: str,
        scanned: int,
        total: int,
        groups: list[dict[str, Any]],
        duplicate_tracks: int,
        force: bool = False,
    ) -> None:
        nonlocal last_publish, published_group_count
        if on_progress is None:
            return
        now = time.monotonic()
        group_grew = len(groups) > published_group_count
        if (
            not force
            and not group_grew
            and (now - last_publish) < progress_interval_s
        ):
            return
        last_publish = now
        published_group_count = len(groups)
        on_progress({
            'status': status,
            'phase': phase,
            'scanned': scanned,
            'total': total,
            'groups': groups,
            'duplicate_tracks': duplicate_tracks,
            'match_mode': mode,
            'error': '',
        })

    publish(
        phase='indexing',
        status='scanning',
        scanned=0,
        total=0,
        groups=[],
        duplicate_tracks=0,
        force=True,
    )

    if identity_db is not None and rebuild_identity:

        def _on_rebuild(count: int) -> None:
            publish(
                phase='indexing',
                status='scanning',
                scanned=count,
                total=0,
                groups=[],
                duplicate_tracks=0,
            )

        identity_db.rebuild_from_library(base, on_progress=_on_rebuild)

    identity_by_path = _identity_lookup(identity_db)
    items = list_library_files_fast(base)
    total = len(items)
    publish(
        phase='scanning',
        status='scanning',
        scanned=0,
        total=total,
        groups=[],
        duplicate_tracks=0,
        force=True,
    )

    grouped: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    live_groups: list[dict[str, Any]] = []
    live_extra = 0
    for index, item in enumerate(items, start=1):
        relative = str(item.get('file') or '').strip()
        identity = identity_by_path.get(relative) or {}
        enriched = {
            **item,
            'spotify_id': identity.get('spotify_id') or '',
            'youtube_id': identity.get('youtube_id') or '',
            'mb_recording_id': identity.get('mb_recording_id') or '',
        }
        copy = _copy_payload(base, enriched)
        groups_changed = False
        if copy is not None:
            if identity.get('artist_key'):
                copy['artist_key'] = identity['artist_key']
            if identity.get('title_key'):
                copy['title_key'] = identity['title_key']
            if identity.get('album_key'):
                copy['album_key'] = identity['album_key']
            key = _group_key_for_copy(copy, mode=mode)
            if key is not None:
                bucket = grouped[key]
                bucket.append(copy)
                if len(bucket) >= 2:
                    live_groups, live_extra = _groups_from_buckets(
                        grouped, mode=mode, sort=False
                    )
                    groups_changed = True
        publish(
            phase='scanning',
            status='scanning',
            scanned=index,
            total=total,
            groups=live_groups,
            duplicate_tracks=live_extra,
            force=groups_changed,
        )

    groups, extra_files = _groups_from_buckets(grouped, mode=mode, sort=True)
    result = {
        'status': 'done',
        'phase': 'done',
        'scanned': total,
        'total': total,
        'groups': groups,
        'duplicate_tracks': extra_files,
        'match_mode': mode,
        'error': '',
    }
    publish(
        phase='done',
        status='done',
        scanned=total,
        total=total,
        groups=groups,
        duplicate_tracks=extra_files,
        force=True,
    )
    return result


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
