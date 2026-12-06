"""SQLite identity index for stable library duplicate matching."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Optional

from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

_AUDIO_EXTENSIONS = {'mp3', 'm4a', 'mp4', 'aac', 'flac', 'ogg', 'opus', 'wav'}
_YT_ID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')


def _normalize_duplicate_key(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', text.lower())


SPOTIFY_TAG = 'DOWNTIFY_SPOTIFY_ID'
YOUTUBE_TAG = 'DOWNTIFY_YOUTUBE_ID'
MB_RECORDING_TAG = 'musicbrainz_trackid'
MB_RECORDING_ID3 = 'MusicBrainz Track Id'


def song_identity_ids(song: dict[str, Any]) -> tuple[str, str, str]:
    """Return ``(spotify_id, youtube_id, mb_recording_id)`` for a song dict."""

    source = str(song.get('source') or '').strip().lower()
    song_id = str(song.get('song_id') or '').strip()
    youtube_id = str(song.get('youtube_id') or '').strip()
    if not youtube_id and source == 'youtube' and _YT_ID_RE.fullmatch(song_id):
        youtube_id = song_id
    spotify_id = str(song.get('spotify_id') or '').strip()
    if not spotify_id and source == 'spotify' and song_id:
        spotify_id = song_id
    mb_id = str(song.get('musicbrainz_recording_id') or '').strip()
    return spotify_id, youtube_id, mb_id


def song_meta_keys(song: dict[str, Any]) -> tuple[str, str, str]:
    artists = song.get('artists') or []
    if isinstance(artists, list):
        artist = ', '.join(str(a).strip() for a in artists if str(a).strip())
    else:
        artist = str(song.get('artist') or '').strip()
    if not artist:
        artist = str(song.get('artist') or '').strip()
    title = str(song.get('name') or song.get('title') or '').strip()
    album = str(song.get('album_name') or song.get('album') or '').strip()
    return (
        _normalize_duplicate_key(artist),
        _normalize_duplicate_key(title),
        _normalize_duplicate_key(album),
    )


def _coerce_tag_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='ignore').strip()
    text_attr = getattr(value, 'text', None)
    if isinstance(text_attr, list) and text_attr:
        return _coerce_tag_text(text_attr[0])
    if isinstance(value, list) and value:
        return _coerce_tag_text(value[0])
    return str(value or '').strip()


def _first_tag_value(tags: Any, keys: list[str]) -> str:
    if not tags:
        return ''
    for key in keys:
        try:
            value = tags.get(key)
        except Exception:
            value = None
        text = _coerce_tag_text(value)
        if text:
            return text
    return ''


def read_file_identity(path: Path) -> dict[str, str]:
    """Read identity + meta keys from an audio file's tags."""

    result = {
        'spotify_id': '',
        'youtube_id': '',
        'mb_recording_id': '',
        'artist_key': '',
        'title_key': '',
        'album_key': '',
    }
    try:
        suffix = path.suffix.lower()
        if suffix == '.mp3':
            tags = ID3(str(path))
            result['spotify_id'] = _first_tag_value(
                tags, [f'TXXX:{SPOTIFY_TAG}']
            )
            result['youtube_id'] = _first_tag_value(
                tags, [f'TXXX:{YOUTUBE_TAG}']
            )
            result['mb_recording_id'] = _first_tag_value(
                tags, [f'TXXX:{MB_RECORDING_ID3}', f'TXXX:{MB_RECORDING_TAG}']
            )
            artist = _first_tag_value(tags, ['TPE1'])
            title = _first_tag_value(tags, ['TIT2'])
            album = _first_tag_value(tags, ['TALB'])
        elif suffix in {'.m4a', '.mp4', '.aac'}:
            tags = MP4(str(path)).tags or {}
            result['spotify_id'] = _first_tag_value(
                tags, [f'----:com.apple.iTunes:{SPOTIFY_TAG}']
            )
            result['youtube_id'] = _first_tag_value(
                tags, [f'----:com.apple.iTunes:{YOUTUBE_TAG}']
            )
            result['mb_recording_id'] = _first_tag_value(
                tags,
                [
                    f'----:com.apple.iTunes:{MB_RECORDING_TAG}',
                    f'----:com.apple.iTunes:{MB_RECORDING_ID3}',
                ],
            )
            artist = _first_tag_value(tags, ['\xa9ART'])
            title = _first_tag_value(tags, ['\xa9nam'])
            album = _first_tag_value(tags, ['\xa9alb'])
        elif suffix == '.flac':
            tags = FLAC(str(path))
            result['spotify_id'] = _first_tag_value(
                tags, [SPOTIFY_TAG.lower()]
            )
            result['youtube_id'] = _first_tag_value(
                tags, [YOUTUBE_TAG.lower()]
            )
            result['mb_recording_id'] = _first_tag_value(
                tags, [MB_RECORDING_TAG, MB_RECORDING_ID3.lower()]
            )
            artist = _first_tag_value(tags, ['artist'])
            title = _first_tag_value(tags, ['title'])
            album = _first_tag_value(tags, ['album'])
        elif suffix == '.ogg':
            tags = OggVorbis(str(path))
            result['spotify_id'] = _first_tag_value(
                tags, [SPOTIFY_TAG.lower()]
            )
            result['youtube_id'] = _first_tag_value(
                tags, [YOUTUBE_TAG.lower()]
            )
            result['mb_recording_id'] = _first_tag_value(
                tags, [MB_RECORDING_TAG, MB_RECORDING_ID3.lower()]
            )
            artist = _first_tag_value(tags, ['artist'])
            title = _first_tag_value(tags, ['title'])
            album = _first_tag_value(tags, ['album'])
        elif suffix == '.opus':
            tags = OggOpus(str(path))
            result['spotify_id'] = _first_tag_value(
                tags, [SPOTIFY_TAG.lower()]
            )
            result['youtube_id'] = _first_tag_value(
                tags, [YOUTUBE_TAG.lower()]
            )
            result['mb_recording_id'] = _first_tag_value(
                tags, [MB_RECORDING_TAG, MB_RECORDING_ID3.lower()]
            )
            artist = _first_tag_value(tags, ['artist'])
            title = _first_tag_value(tags, ['title'])
            album = _first_tag_value(tags, ['album'])
        else:
            return result
        result['artist_key'] = _normalize_duplicate_key(artist)
        result['title_key'] = _normalize_duplicate_key(title)
        result['album_key'] = _normalize_duplicate_key(album)
    except Exception:
        return result
    return result


class LibraryIdentityDB:
    """Path-keyed identity index used for skip + duplicate cleanup."""

    def __init__(self, db_path: Path) -> None:
        self._path = str(db_path)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS library_identity (
                    path TEXT PRIMARY KEY,
                    spotify_id TEXT,
                    youtube_id TEXT,
                    mb_recording_id TEXT,
                    artist_key TEXT,
                    title_key TEXT,
                    album_key TEXT
                )
                """
            )
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_identity_spotify '
                'ON library_identity(spotify_id)'
            )
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_identity_youtube '
                'ON library_identity(youtube_id)'
            )
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_identity_mb '
                'ON library_identity(mb_recording_id)'
            )
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_identity_meta '
                'ON library_identity(artist_key, title_key, album_key)'
            )

    def upsert(
        self,
        relative_path: str,
        *,
        spotify_id: str = '',
        youtube_id: str = '',
        mb_recording_id: str = '',
        artist_key: str = '',
        title_key: str = '',
        album_key: str = '',
    ) -> None:
        path = str(relative_path or '').replace('\\', '/').strip()
        if not path:
            return
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO library_identity
                    (path, spotify_id, youtube_id, mb_recording_id,
                     artist_key, title_key, album_key)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    spotify_id=excluded.spotify_id,
                    youtube_id=excluded.youtube_id,
                    mb_recording_id=excluded.mb_recording_id,
                    artist_key=excluded.artist_key,
                    title_key=excluded.title_key,
                    album_key=excluded.album_key
                """,
                (
                    path,
                    spotify_id or '',
                    youtube_id or '',
                    mb_recording_id or '',
                    artist_key or '',
                    title_key or '',
                    album_key or '',
                ),
            )

    def upsert_from_song(
        self, relative_path: str, song: dict[str, Any]
    ) -> None:
        spotify_id, youtube_id, mb_id = song_identity_ids(song)
        artist_key, title_key, album_key = song_meta_keys(song)
        self.upsert(
            relative_path,
            spotify_id=spotify_id,
            youtube_id=youtube_id,
            mb_recording_id=mb_id,
            artist_key=artist_key,
            title_key=title_key,
            album_key=album_key,
        )

    def delete_path(self, relative_path: str) -> None:
        path = str(relative_path or '').replace('\\', '/').strip()
        if not path:
            return
        with self._connect() as conn:
            conn.execute(
                'DELETE FROM library_identity WHERE path = ?', (path,)
            )

    def find_by_ids(
        self,
        *,
        spotify_id: str = '',
        youtube_id: str = '',
        mb_recording_id: str = '',
    ) -> Optional[str]:
        clauses: list[str] = []
        values: list[str] = []
        if spotify_id:
            clauses.append("(spotify_id != '' AND spotify_id = ?)")
            values.append(spotify_id)
        if youtube_id:
            clauses.append("(youtube_id != '' AND youtube_id = ?)")
            values.append(youtube_id)
        if mb_recording_id:
            clauses.append("(mb_recording_id != '' AND mb_recording_id = ?)")
            values.append(mb_recording_id)
        if not clauses:
            return None
        sql = (
            'SELECT path FROM library_identity WHERE '
            + ' OR '.join(clauses)
            + ' LIMIT 1'
        )
        with self._connect() as conn:
            row = conn.execute(sql, values).fetchone()
        return str(row['path']) if row else None

    def find_by_meta(
        self,
        artist_key: str,
        title_key: str,
        album_key: str = '',
        *,
        require_album: bool = False,
    ) -> Optional[str]:
        if not artist_key or not title_key:
            return None
        with self._connect() as conn:
            if require_album:
                if not album_key:
                    return None
                row = conn.execute(
                    """
                    SELECT path FROM library_identity
                    WHERE artist_key = ? AND title_key = ? AND album_key = ?
                    LIMIT 1
                    """,
                    (artist_key, title_key, album_key),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT path FROM library_identity
                    WHERE artist_key = ? AND title_key = ?
                    LIMIT 1
                    """,
                    (artist_key, title_key),
                ).fetchone()
        return str(row['path']) if row else None

    def all_rows(self) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT path, spotify_id, youtube_id, mb_recording_id,
                       artist_key, title_key, album_key
                FROM library_identity
                """
            ).fetchall()
        return [
            {
                'path': str(row['path'] or ''),
                'spotify_id': str(row['spotify_id'] or ''),
                'youtube_id': str(row['youtube_id'] or ''),
                'mb_recording_id': str(row['mb_recording_id'] or ''),
                'artist_key': str(row['artist_key'] or ''),
                'title_key': str(row['title_key'] or ''),
                'album_key': str(row['album_key'] or ''),
            }
            for row in rows
        ]

    def clear(self) -> None:
        with self._connect() as conn:
            conn.execute('DELETE FROM library_identity')

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                'SELECT COUNT(*) AS n FROM library_identity'
            ).fetchone()
        return int(row['n'] if row else 0)

    def rebuild_from_library(
        self,
        root: Path,
        *,
        on_progress: Optional[Callable[[int], None]] = None,
        progress_every: int = 25,
    ) -> int:
        """One-pass tag walk; replaces the identity table contents.

        Prefer skipping this on large libraries — mutagen over NFS is extremely
        slow. Callers should pass ``on_progress`` when they do run a rebuild.
        """

        root = root.resolve()
        entries: list[tuple[str, dict[str, str]]] = []
        scanned = 0
        for candidate in root.rglob('*'):
            if not candidate.is_file():
                continue
            if candidate.suffix.lower().lstrip('.') not in _AUDIO_EXTENSIONS:
                continue
            try:
                relative = candidate.relative_to(root).as_posix()
            except ValueError:
                continue
            identity = read_file_identity(candidate)
            if not identity['artist_key'] or not identity['title_key']:
                # Fall back to filename stem pieces when tags are empty.
                stem = candidate.stem
                if ' - ' in stem:
                    left, right = stem.split(' - ', 1)
                    if not identity['artist_key']:
                        identity['artist_key'] = _normalize_duplicate_key(left)
                    if not identity['title_key']:
                        identity['title_key'] = _normalize_duplicate_key(right)
            entries.append((relative, identity))
            scanned += 1
            if on_progress is not None and (
                scanned == 1 or scanned % max(1, progress_every) == 0
            ):
                on_progress(scanned)

        with self._connect() as conn:
            conn.execute('DELETE FROM library_identity')
            conn.executemany(
                """
                INSERT INTO library_identity
                    (path, spotify_id, youtube_id, mb_recording_id,
                     artist_key, title_key, album_key)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        path,
                        item['spotify_id'],
                        item['youtube_id'],
                        item['mb_recording_id'],
                        item['artist_key'],
                        item['title_key'],
                        item['album_key'],
                    )
                    for path, item in entries
                ],
            )
        if on_progress is not None:
            on_progress(len(entries))
        return len(entries)
