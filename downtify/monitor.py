"""Periodic playlist monitoring and automatic downloading."""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from concurrent.futures import Executor
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from loguru import logger

from . import m3u, spotify
from .downloader import Downloader
from .history import DownloadHistoryDB
from .library_index import notify_library_changed

MONITOR_LOOP_INTERVAL = 60  # seconds between loop sweeps
# Default check cadence for newly watched playlists/artists (1 week).
DEFAULT_MONITOR_INTERVAL_MINUTES = 60 * 24 * 7
# Soft limit so a single artist sweep cannot enqueue a multi-thousand backlog.
ARTIST_MONITOR_DOWNLOAD_CAP = 30


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_due(last_checked: Optional[str], interval_minutes: int) -> bool:
    if last_checked is None:
        return True
    try:
        last = datetime.fromisoformat(last_checked)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= last + timedelta(
            minutes=interval_minutes
        )
    except ValueError:
        return True


@dataclass
class MonitoredPlaylist:
    id: int
    spotify_id: str
    name: str
    url: str
    kind: str
    interval_minutes: int
    enabled: bool
    last_checked: Optional[str]
    last_track_count: int
    created_at: str
    image_url: str = ''
    user_id: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PlaylistMonitorDB:
    def __init__(self, db_path: Path) -> None:
        self._path = str(db_path)
        self._lock = asyncio.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, check_same_thread=False)
        conn.execute('PRAGMA foreign_keys = ON')
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS monitored_playlists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    spotify_id TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    interval_minutes INTEGER NOT NULL DEFAULT 10080,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_checked TEXT,
                    last_track_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS downloaded_tracks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    playlist_id INTEGER NOT NULL,
                    track_spotify_id TEXT NOT NULL,
                    downloaded_at TEXT NOT NULL,
                    FOREIGN KEY (playlist_id) REFERENCES monitored_playlists(id)
                        ON DELETE CASCADE,
                    UNIQUE(playlist_id, track_spotify_id)
                );
            """)
            # Migration: add filename column if it doesn't exist yet
            try:
                conn.execute(
                    'ALTER TABLE downloaded_tracks ADD COLUMN filename TEXT'
                )
            except Exception:
                pass
            try:
                conn.execute(
                    "ALTER TABLE monitored_playlists ADD COLUMN kind TEXT NOT NULL DEFAULT 'playlist'"
                )
            except Exception:
                pass
            try:
                conn.execute(
                    "ALTER TABLE monitored_playlists ADD COLUMN image_url TEXT NOT NULL DEFAULT ''"
                )
            except Exception:
                pass
            self._migrate_user_id(conn)

    @staticmethod
    def _migrate_user_id(conn: sqlite3.Connection) -> None:
        columns = {
            row[1]
            for row in conn.execute('PRAGMA table_info(monitored_playlists)')
        }
        schema_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='monitored_playlists'"
        ).fetchone()
        schema_sql = str(schema_row[0] or '') if schema_row else ''
        unique_on_spotify_only = (
            'spotify_id TEXT NOT NULL UNIQUE' in schema_sql
            or 'spotify_id TEXT UNIQUE' in schema_sql
        )
        if 'user_id' in columns and not unique_on_spotify_only:
            conn.execute(
                'CREATE UNIQUE INDEX IF NOT EXISTS '
                'idx_monitor_user_kind_spotify '
                'ON monitored_playlists(user_id, kind, spotify_id)'
            )
            return

        conn.execute('PRAGMA foreign_keys = OFF')
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS monitored_playlists_v2 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL DEFAULT 0,
                spotify_id TEXT NOT NULL,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'playlist',
                interval_minutes INTEGER NOT NULL DEFAULT 10080,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_checked TEXT,
                last_track_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                image_url TEXT NOT NULL DEFAULT '',
                UNIQUE(user_id, kind, spotify_id)
            );
            """
        )
        select_user = 'user_id' if 'user_id' in columns else '0'
        select_kind = 'kind' if 'kind' in columns else "'playlist'"
        select_image = 'image_url' if 'image_url' in columns else "''"
        conn.execute(
            f"""INSERT INTO monitored_playlists_v2
                (id, user_id, spotify_id, name, url, kind, interval_minutes,
                 enabled, last_checked, last_track_count, created_at, image_url)
                SELECT id, {select_user}, spotify_id, name, url, {select_kind},
                       interval_minutes, enabled, last_checked,
                       last_track_count, created_at, {select_image}
                FROM monitored_playlists"""
        )
        conn.execute('DROP TABLE monitored_playlists')
        conn.execute(
            'ALTER TABLE monitored_playlists_v2 RENAME TO monitored_playlists'
        )
        conn.execute('PRAGMA foreign_keys = ON')

    def add_playlist(
        self,
        spotify_id: str,
        name: str,
        url: str,
        interval_minutes: int = DEFAULT_MONITOR_INTERVAL_MINUTES,
        kind: str = 'playlist',
        image_url: str = '',
        user_id: int = 0,
    ) -> MonitoredPlaylist:
        with self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO monitored_playlists
                   (user_id, spotify_id, name, url, kind, interval_minutes,
                    enabled, created_at, image_url)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (
                    int(user_id or 0),
                    spotify_id,
                    name,
                    url,
                    kind,
                    interval_minutes,
                    _now_iso(),
                    image_url or '',
                ),
            )
            row = conn.execute(
                'SELECT * FROM monitored_playlists WHERE id = ?',
                (cur.lastrowid,),
            ).fetchone()
            return _row_to_playlist(row)

    def list_playlists(
        self, user_id: Optional[int] = None
    ) -> list[MonitoredPlaylist]:
        with self._connect() as conn:
            if user_id is None:
                rows = conn.execute(
                    'SELECT * FROM monitored_playlists ORDER BY created_at DESC'
                ).fetchall()
            else:
                rows = conn.execute(
                    'SELECT * FROM monitored_playlists WHERE user_id = ? '
                    'ORDER BY created_at DESC',
                    (int(user_id),),
                ).fetchall()
            return [_row_to_playlist(r) for r in rows]

    def get_playlist(self, playlist_id: int) -> Optional[MonitoredPlaylist]:
        with self._connect() as conn:
            row = conn.execute(
                'SELECT * FROM monitored_playlists WHERE id = ?',
                (playlist_id,),
            ).fetchone()
            return _row_to_playlist(row) if row else None

    def get_by_spotify_id(
        self,
        spotify_id: str,
        kind: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Optional[MonitoredPlaylist]:
        with self._connect() as conn:
            clauses = ['spotify_id = ?']
            values: list[Any] = [spotify_id]
            if kind is not None:
                clauses.append('kind = ?')
                values.append(kind)
            if user_id is not None:
                clauses.append('user_id = ?')
                values.append(int(user_id))
            row = conn.execute(
                'SELECT * FROM monitored_playlists WHERE '
                + ' AND '.join(clauses),
                values,
            ).fetchone()
            return _row_to_playlist(row) if row else None

    def assign_unowned(self, user_id: int) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                'UPDATE monitored_playlists SET user_id = ? WHERE user_id = 0',
                (int(user_id),),
            )
            return cur.rowcount

    def upsert_synced_item(
        self,
        user_id: int,
        *,
        spotify_id: str,
        name: str,
        url: str,
        kind: str = 'playlist',
        interval_minutes: int = DEFAULT_MONITOR_INTERVAL_MINUTES,
        enabled: bool = True,
        image_url: str = '',
    ) -> tuple[str, MonitoredPlaylist]:
        existing = self.get_by_spotify_id(spotify_id, kind, int(user_id))
        if existing is None:
            added = self.add_playlist(
                spotify_id,
                name,
                url,
                interval_minutes=interval_minutes,
                kind=kind,
                image_url=image_url,
                user_id=int(user_id),
            )
            if not enabled:
                updated = self.update_playlist(added.id, enabled=False)
                return 'created', updated or added
            return 'created', added
        # Profile sync is for restoring missing monitors onto a device/account.
        # Never clobber interval/enabled that the user set in the Monitor UI —
        # otherwise a stale localStorage bundle reverts periods after reboot.
        kwargs: dict[str, Any] = {}
        if name and name != existing.name:
            kwargs['name'] = name
        if image_url and image_url != existing.image_url:
            kwargs['image_url'] = image_url
        if not kwargs:
            return 'unchanged', existing
        updated = self.update_playlist(existing.id, **kwargs)
        return 'updated', updated or existing

    def delete_playlists_for_user(self, user_id: int) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                'DELETE FROM monitored_playlists WHERE user_id = ?',
                (int(user_id),),
            )
            return cur.rowcount

    def delete_playlist(self, playlist_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                'DELETE FROM monitored_playlists WHERE id = ?',
                (playlist_id,),
            )
            return cur.rowcount > 0

    def update_playlist(
        self, playlist_id: int, **kwargs: Any
    ) -> Optional[MonitoredPlaylist]:
        allowed = {
            'interval_minutes',
            'enabled',
            'last_checked',
            'last_track_count',
            'name',
            'image_url',
        }
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return self.get_playlist(playlist_id)
        set_clause = ', '.join(f'{k} = ?' for k in updates)
        values = list(updates.values()) + [playlist_id]
        with self._connect() as conn:
            conn.execute(
                f'UPDATE monitored_playlists SET {set_clause} WHERE id = ?',
                values,
            )
            row = conn.execute(
                'SELECT * FROM monitored_playlists WHERE id = ?',
                (playlist_id,),
            ).fetchone()
            return _row_to_playlist(row) if row else None

    def get_track_filenames(
        self, playlist_id: int
    ) -> dict[str, Optional[str]]:
        """Return ``{track_spotify_id: filename}`` for all known tracks."""
        with self._connect() as conn:
            rows = conn.execute(
                'SELECT track_spotify_id, filename FROM downloaded_tracks WHERE playlist_id = ?',
                (playlist_id,),
            ).fetchall()
            return {r['track_spotify_id']: r['filename'] for r in rows}

    def mark_track_downloaded(
        self,
        playlist_id: int,
        track_spotify_id: str,
        filename: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO downloaded_tracks
                   (playlist_id, track_spotify_id, downloaded_at, filename)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(playlist_id, track_spotify_id) DO UPDATE SET
                   downloaded_at=excluded.downloaded_at,
                   filename=excluded.filename""",
                (playlist_id, track_spotify_id, _now_iso(), filename),
            )


def _row_to_playlist(row: sqlite3.Row) -> MonitoredPlaylist:
    keys = row.keys()
    kind = row['kind'] if 'kind' in keys else 'playlist'
    return MonitoredPlaylist(
        id=row['id'],
        spotify_id=row['spotify_id'],
        name=row['name'],
        url=row['url'],
        kind=kind,
        interval_minutes=row['interval_minutes'],
        enabled=bool(row['enabled']),
        last_checked=row['last_checked'],
        last_track_count=row['last_track_count'],
        created_at=row['created_at'],
        image_url=str(row['image_url'] or '') if 'image_url' in keys else '',
        user_id=int(row['user_id']) if 'user_id' in keys else 0,
    )


async def _fetch_monitored_tracks(
    item: MonitoredPlaylist,
) -> list[dict[str, Any]]:
    if item.kind == 'artist':
        return await asyncio.to_thread(
            spotify.artist_tracks_from_id, item.spotify_id
        )
    return await asyncio.to_thread(
        spotify.playlist_tracks_from_id, item.spotify_id
    )


async def _monitor_item_still_enabled(
    db: PlaylistMonitorDB, item_id: int
) -> bool:
    """True when the row still exists and monitoring is enabled."""

    current = await asyncio.to_thread(db.get_playlist, item_id)
    return current is not None and bool(current.enabled)


async def check_monitored(
    item: MonitoredPlaylist,
    db: PlaylistMonitorDB,
    downloader: Downloader,
    broadcast: Callable[[dict[str, Any]], Any],
    loop: asyncio.AbstractEventLoop,
    settings: Optional[dict[str, Any]] = None,
    history_db: Optional[DownloadHistoryDB] = None,
    history_changed: Optional[Callable[[Optional[int]], Any]] = None,
    download_executor: Optional[Executor] = None,
    download_semaphore: Optional[asyncio.Semaphore] = None,
) -> int:
    """Fetch a monitored playlist or artist, download new tracks."""

    label = 'artist' if item.kind == 'artist' else 'playlist'
    if not await _monitor_item_still_enabled(db, item.id):
        logger.info(
            'Skipping monitored {} "{}" — paused or removed',
            label,
            item.name,
        )
        return 0

    logger.info(
        'Checking monitored {} "{}" ({})',
        label,
        item.name,
        item.spotify_id,
    )

    try:
        tracks = await _fetch_monitored_tracks(item)
    except Exception:
        logger.exception('Failed to fetch {} {}', label, item.spotify_id)
        await asyncio.to_thread(
            db.update_playlist, item.id, last_checked=_now_iso()
        )
        return 0

    # Long Spotify fetches can outlive a Pause click — stop before enqueueing.
    if not await _monitor_item_still_enabled(db, item.id):
        logger.info(
            'Aborting monitored {} "{}" after fetch — paused during check',
            label,
            item.name,
        )
        return 0

    known_tracks = await asyncio.to_thread(db.get_track_filenames, item.id)

    pl_subdir = m3u.sanitize_playlist_name(item.name)
    stem_index = await asyncio.to_thread(downloader.build_audio_stem_index)

    new_tracks = []
    for t in tracks:
        if not t.get('song_id'):
            continue
        tid = t['song_id']
        if tid in known_tracks:
            stored = known_tracks[tid]
            if stored is None:
                # Recorded as downloaded but without a filename; leave as-is.
                continue
            if (downloader.download_dir / stored).exists():
                continue
            # Recorded file is gone — fall through to the on-disk recheck
            # below before deciding to re-download.

        # The track is either unknown to the monitor or its recorded file is
        # missing. Before (re)downloading, check whether a matching file is
        # already anywhere in the library — e.g. it was downloaded manually
        # before monitoring began (possibly into a different folder), or the
        # monitor's bookkeeping was reset. Adopting the existing file stops the
        # monitor from re-downloading (and repeatedly failing) the same tracks
        # on every check.
        # Duplicate detection needs album_name. Playlist rows often omit it;
        # artist discography rows already have it from the album fetch.
        if not t.get('album_name') or (
            item.kind == 'playlist' and not t.get('year')
        ):
            try:
                full = await asyncio.to_thread(spotify.track_from_id, tid)
                for key in (
                    'cover_url',
                    'year',
                    'release_date',
                    'album_name',
                    'artists',
                ):
                    value = full.get(key)
                    if value:
                        t[key] = value
            except Exception:
                logger.opt(exception=True).warning(
                    'Per-track Spotify fetch failed for {}; '
                    'falling back to {} data',
                    tid,
                    label,
                )

        existing = await asyncio.to_thread(
            lambda track=t: downloader.duplicate_filename_for(
                track, subdir=pl_subdir, stem_index=stem_index
            )
        )
        if existing:
            try:
                await asyncio.to_thread(
                    db.mark_track_downloaded, item.id, tid, existing
                )
            except sqlite3.IntegrityError:
                logger.warning(
                    'Monitor item {} removed during check; stopping',
                    item.id,
                )
                return 0
            continue

        new_tracks.append(t)

    if new_tracks and item.kind == 'artist':
        deferred = len(new_tracks) - ARTIST_MONITOR_DOWNLOAD_CAP
        if deferred > 0:
            logger.info(
                'Artist monitor "{}" has {} new track(s); '
                'downloading {} this sweep ({} deferred)',
                item.name,
                len(new_tracks),
                ARTIST_MONITOR_DOWNLOAD_CAP,
                deferred,
            )
            new_tracks = new_tracks[:ARTIST_MONITOR_DOWNLOAD_CAP]

    if new_tracks:
        logger.info(
            'Found {} track(s) to download in {} "{}"',
            len(new_tracks),
            label,
            item.name,
        )

    downloaded = 0
    for song in new_tracks:
        # Pause must stop a sweep that already started (large artist backfills
        # can run for hours). Re-read enabled before each download.
        if not await _monitor_item_still_enabled(db, item.id):
            logger.info(
                'Stopping monitored {} "{}" after {} download(s) — paused',
                label,
                item.name,
                downloaded,
            )
            return downloaded

        track_id = song['song_id']
        pl_name = item.name

        def _make_cb(s: dict, name: str) -> Callable[[float, str], None]:
            def _cb(pct: float, message: str) -> None:
                asyncio.run_coroutine_threadsafe(
                    broadcast({
                        'song': s,
                        'progress': pct,
                        'message': message,
                        'playlist_name': name,
                    }),
                    loop,
                )

            return _cb

        try:
            history_id: Optional[int] = None
            if history_db is not None:
                history_id = await asyncio.to_thread(
                    history_db.create, song, 'downloading'
                )
                if history_changed is not None:
                    await history_changed(history_id)
            # Share the API download pool + semaphore so monitor yt-dlp work
            # cannot starve Health/covers/playback on the default executor.
            sem = download_semaphore
            async with sem if sem is not None else contextlib.nullcontext():
                filename = await loop.run_in_executor(
                    download_executor,
                    lambda s=song: downloader.download(
                        s, _make_cb(s, pl_name), subdir=pl_subdir
                    ),
                )
            try:
                await asyncio.to_thread(
                    db.mark_track_downloaded, item.id, track_id, filename
                )
            except sqlite3.IntegrityError:
                logger.warning(
                    'Monitor item {} removed during check; stopping',
                    item.id,
                )
                return downloaded
            if history_id is not None and history_db is not None:
                await asyncio.to_thread(
                    history_db.mark_done, history_id, filename
                )
            downloaded += 1
            done_payload: dict[str, Any] = {
                'song': song,
                'progress': 100,
                'message': 'Done',
                'status': 'done',
                'filename': filename,
            }
            if history_id is not None and history_db is not None:
                item_row = await asyncio.to_thread(history_db.get, history_id)
                if item_row is not None:
                    done_payload['history_item'] = item_row
            await broadcast(done_payload)
            if history_changed is not None:
                await history_changed(history_id)
        except Exception as exc:
            if history_id is not None and history_db is not None:
                await asyncio.to_thread(
                    history_db.mark_error, history_id, str(exc)
                )
                if history_changed is not None:
                    await history_changed(history_id)
            try:
                # Both YouTube Music and plain YouTube have been exhausted by
                # Downloader.download. Record a terminal attempt so scheduled
                # monitor sweeps do not create the same failure indefinitely.
                # A user-triggered history retry still remains available.
                await asyncio.to_thread(
                    db.mark_track_downloaded, item.id, track_id, None
                )
            except sqlite3.IntegrityError:
                logger.warning(
                    'Monitor item {} removed while recording failure',
                    item.id,
                )
            logger.exception('Failed to auto-download track {}', track_id)

    await asyncio.to_thread(
        db.update_playlist,
        item.id,
        last_checked=_now_iso(),
        last_track_count=len(tracks),
    )

    if downloaded > 0:
        notify_library_changed()

    if downloaded > 0 and (
        settings is None or settings.get('generate_m3u', True)
    ):
        await asyncio.to_thread(_regenerate_m3u, item, tracks, downloader)
    return downloaded


async def check_playlist(
    playlist: MonitoredPlaylist,
    db: PlaylistMonitorDB,
    downloader: Downloader,
    broadcast: Callable[[dict[str, Any]], Any],
    loop: asyncio.AbstractEventLoop,
    settings: Optional[dict[str, Any]] = None,
    history_db: Optional[DownloadHistoryDB] = None,
    history_changed: Optional[Callable[[Optional[int]], Any]] = None,
    download_executor: Optional[Executor] = None,
    download_semaphore: Optional[asyncio.Semaphore] = None,
) -> int:
    """Backward-compatible alias for monitored item checks."""
    return await check_monitored(
        playlist,
        db,
        downloader,
        broadcast,
        loop,
        settings,
        history_db=history_db,
        history_changed=history_changed,
        download_executor=download_executor,
        download_semaphore=download_semaphore,
    )


def _regenerate_m3u(
    playlist: MonitoredPlaylist,
    tracks: list[dict[str, Any]],
    downloader: Downloader,
) -> None:
    """Rewrite the playlist's M3U from on-disk state after a sweep.

    Walks the full ordered track list (not just the freshly downloaded
    ones), resolves each to an existing file via the downloader, and
    hands the entries to :func:`m3u.write_m3u`. Tracks without a
    matching file on disk are dropped.
    """

    pl_subdir = m3u.sanitize_playlist_name(playlist.name)
    entries: list[dict[str, Any]] = []
    for song in tracks:
        filename = downloader.existing_filename_for(song, subdir=pl_subdir)
        if not filename:
            continue
        entries.append({
            'filename': filename,
            'title': song.get('name', ''),
            'artist': ', '.join(song.get('artists') or []),
            'duration': song.get('duration', 0),
        })
    if not entries:
        logger.warning(
            'M3U skip for monitored playlist "{}": no tracks on disk',
            playlist.name,
        )
        return
    m3u.write_m3u(
        downloader.download_dir,
        playlist.name,
        entries,
        playlist_subdir=pl_subdir,
    )


async def monitor_loop(
    db: PlaylistMonitorDB,
    get_downloader: Callable[[], Optional[Downloader]],
    broadcast: Callable[[dict[str, Any]], Any],
    loop: asyncio.AbstractEventLoop,
    settings: Optional[dict[str, Any]] = None,
    get_history_db: Optional[Callable[[], Optional[DownloadHistoryDB]]] = None,
    history_changed: Optional[Callable[[Optional[int]], Any]] = None,
    get_download_executor: Optional[Callable[[], Optional[Executor]]] = None,
    get_download_semaphore: Optional[
        Callable[[], Optional[asyncio.Semaphore]]
    ] = None,
) -> None:
    """Background task: sweep all enabled items that are due for checking."""
    while True:
        try:
            playlists = await asyncio.to_thread(db.list_playlists)
            for pl in playlists:
                if not pl.enabled:
                    continue
                if not _is_due(pl.last_checked, pl.interval_minutes):
                    continue
                downloader = get_downloader()
                if downloader is None:
                    continue
                try:
                    history_db = (
                        get_history_db()
                        if get_history_db is not None
                        else None
                    )
                    download_executor = (
                        get_download_executor()
                        if get_download_executor is not None
                        else None
                    )
                    download_semaphore = (
                        get_download_semaphore()
                        if get_download_semaphore is not None
                        else None
                    )
                    count = await check_monitored(
                        pl,
                        db,
                        downloader,
                        broadcast,
                        loop,
                        settings,
                        history_db=history_db,
                        history_changed=history_changed,
                        download_executor=download_executor,
                        download_semaphore=download_semaphore,
                    )
                    if count > 0:
                        logger.info(
                            'Auto-downloaded {} new track(s) from "{}"',
                            count,
                            pl.name,
                        )
                except Exception:
                    logger.exception(
                        'Error while checking monitored item "{}"', pl.name
                    )
        except Exception:
            logger.exception('Unexpected error in monitor loop')
        await asyncio.sleep(MONITOR_LOOP_INTERVAL)
