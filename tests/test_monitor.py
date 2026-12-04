"""Tests for playlist/artist monitor database helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from downtify import api
from downtify.downloader import Downloader
from downtify.monitor import (
    ARTIST_MONITOR_DOWNLOAD_CAP,
    DEFAULT_MONITOR_INTERVAL_MINUTES,
    PlaylistMonitorDB,
    check_monitored,
)


def test_monitor_db_stores_kind(tmp_path: Path) -> None:
    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    playlist = db.add_playlist(
        'pl123',
        'Test Playlist',
        'https://open.spotify.com/playlist/pl123',
        interval_minutes=30,
        kind='playlist',
    )
    artist = db.add_playlist(
        'ar456',
        'Test Artist',
        'https://open.spotify.com/artist/ar456',
        interval_minutes=60,
        kind='artist',
    )

    assert playlist.kind == 'playlist'
    assert artist.kind == 'artist'

    listed = db.list_playlists()
    assert {item.spotify_id: item.kind for item in listed} == {
        'pl123': 'playlist',
        'ar456': 'artist',
    }

    assert db.get_by_spotify_id('pl123', 'playlist') is not None
    assert db.get_by_spotify_id('pl123', 'artist') is None
    assert db.get_by_spotify_id('ar456', 'artist') is not None


def test_monitor_db_stores_image_url(tmp_path: Path) -> None:
    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    playlist = db.add_playlist(
        'pl999',
        'Cover Test',
        'https://open.spotify.com/playlist/pl999',
        image_url='https://example.test/cover.jpg',
    )

    assert playlist.image_url == 'https://example.test/cover.jpg'
    assert db.list_playlists()[0].to_dict()['image_url'] == (
        'https://example.test/cover.jpg'
    )


@pytest.mark.asyncio
async def test_list_monitor_playlists_does_not_block_on_spotify_images(
    tmp_path: Path,
) -> None:
    old_monitor_db = api.state.monitor_db
    old_cache = dict(api._MONITOR_IMAGE_CACHE)
    try:
        db = PlaylistMonitorDB(tmp_path / 'monitor.db')
        db.add_playlist(
            'pl123',
            'Test Playlist',
            'https://open.spotify.com/playlist/pl123',
            interval_minutes=30,
            kind='playlist',
        )
        api.state.monitor_db = db
        api._MONITOR_IMAGE_CACHE.clear()

        request = MagicMock()
        with (
            patch(
                'downtify.api.spotify.embed_image_url',
                side_effect=AssertionError(
                    'list should not fetch Spotify covers'
                ),
            ),
            patch('downtify.api._monitor_user_id', return_value=0),
            patch('downtify.api._current_user_is_admin', return_value=False),
        ):
            payload = await api.list_monitor_playlists(request)

        assert len(payload) == 1
        assert payload[0]['name'] == 'Test Playlist'
        assert payload[0]['kind'] == 'playlist'
        assert payload[0]['image_url'] == ''
    finally:
        api.state.monitor_db = old_monitor_db
        api._MONITOR_IMAGE_CACHE.clear()
        api._MONITOR_IMAGE_CACHE.update(old_cache)


@pytest.mark.asyncio
async def test_list_monitor_playlists_uses_cached_image_without_spotify_fetch(
    tmp_path: Path,
) -> None:
    old_monitor_db = api.state.monitor_db
    old_cache = dict(api._MONITOR_IMAGE_CACHE)
    try:
        db = PlaylistMonitorDB(tmp_path / 'monitor.db')
        db.add_playlist(
            'ar123',
            'Test Artist',
            'https://open.spotify.com/artist/ar123',
            interval_minutes=30,
            kind='artist',
        )
        api.state.monitor_db = db
        api._MONITOR_IMAGE_CACHE.clear()
        api._MONITOR_IMAGE_CACHE['artist:ar123'] = (
            'https://example.test/artist.jpg'
        )

        request = MagicMock()
        with (
            patch(
                'downtify.api.spotify.embed_image_url',
                side_effect=AssertionError(
                    'list should not fetch Spotify covers'
                ),
            ),
            patch('downtify.api._monitor_user_id', return_value=0),
            patch('downtify.api._current_user_is_admin', return_value=False),
        ):
            payload = await api.list_monitor_playlists(request)

        assert len(payload) == 1
        assert payload[0]['name'] == 'Test Artist'
        assert payload[0]['kind'] == 'artist'
        assert payload[0]['image_url'] == 'https://example.test/artist.jpg'
    finally:
        api.state.monitor_db = old_monitor_db
        api._MONITOR_IMAGE_CACHE.clear()
        api._MONITOR_IMAGE_CACHE.update(old_cache)


def test_default_monitor_interval_is_one_week(tmp_path: Path) -> None:
    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    item = db.add_playlist(
        'ar-default',
        'Default Interval Artist',
        'https://open.spotify.com/artist/ar-default',
        kind='artist',
    )
    assert item.interval_minutes == DEFAULT_MONITOR_INTERVAL_MINUTES
    assert DEFAULT_MONITOR_INTERVAL_MINUTES == 60 * 24 * 7


@pytest.mark.asyncio
async def test_admin_can_list_and_bulk_update_other_users_monitors(
    tmp_path: Path,
) -> None:
    old_monitor_db = api.state.monitor_db
    try:
        db = PlaylistMonitorDB(tmp_path / 'monitor.db')
        mine = db.add_playlist(
            'ar-mine',
            'Mine',
            'https://open.spotify.com/artist/ar-mine',
            kind='artist',
            user_id=1,
        )
        theirs = db.add_playlist(
            'ar-theirs',
            'Theirs',
            'https://open.spotify.com/artist/ar-theirs',
            kind='artist',
            user_id=2,
            interval_minutes=60,
        )
        api.state.monitor_db = db
        request = MagicMock()

        with (
            patch('downtify.api._monitor_user_id', return_value=1),
            patch('downtify.api._current_user_is_admin', return_value=True),
            patch(
                'downtify.api._monitor_owner_lookup',
                return_value={
                    1: {'id': 1, 'username': 'admin', 'display_name': 'Admin'},
                    2: {
                        'id': 2,
                        'username': 'family',
                        'display_name': 'Family',
                    },
                },
            ),
        ):
            listed = await api.list_monitor_playlists(
                request, all_users=True
            )
            assert {item['spotify_id'] for item in listed} == {
                'ar-mine',
                'ar-theirs',
            }
            assert {
                item['spotify_id']: item.get('owner_name') for item in listed
            } == {
                'ar-mine': 'Admin',
                'ar-theirs': 'Family',
            }

            request.json = AsyncMock(
                return_value={
                    'ids': [theirs.id],
                    'enabled': False,
                    'interval_minutes': 10080,
                }
            )
            bulk = await api.bulk_update_monitor_playlists(request)

        assert bulk['updated_count'] == 1
        updated = db.get_playlist(theirs.id)
        assert updated is not None
        assert updated.enabled is False
        assert updated.interval_minutes == 10080
        assert db.get_playlist(mine.id).enabled is True
    finally:
        api.state.monitor_db = old_monitor_db


@pytest.mark.asyncio
async def test_check_monitored_adopts_existing_file_instead_of_redownloading(
    tmp_path: Path,
) -> None:
    """A monitored track already on disk must not be re-downloaded.

    Reproduces the APK bug where adding an already-downloaded artist to the
    monitor caused every track to be re-fetched (and repeatedly fail) on each
    check because the monitor only consulted its own bookkeeping.
    """

    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    artist = db.add_playlist(
        'ar456',
        'Test Artist',
        'https://open.spotify.com/artist/ar456',
        kind='artist',
    )

    downloader = Downloader(tmp_path / 'downloads', audio_format='m4a')
    song = {'song_id': 'trk1', 'name': 'Song', 'artists': ['Test Artist']}

    # Simulate a manual download: the file exists on disk but the monitor has
    # never recorded it.
    expected = downloader.existing_filename_for(song)
    assert expected is None
    basename = downloader._format_basename(song)
    (downloader.download_dir / f'{basename}.m4a').write_bytes(b'audio')

    loop = pytest.importorskip('asyncio').get_running_loop()

    with (
        patch(
            'downtify.monitor._fetch_monitored_tracks',
            new=AsyncMock(return_value=[song]),
        ),
        patch.object(
            downloader,
            'download',
            side_effect=AssertionError('existing track must not re-download'),
        ),
    ):
        downloaded = await check_monitored(
            artist,
            db,
            downloader,
            broadcast=AsyncMock(),
            loop=loop,
        )

    assert downloaded == 0
    known = db.get_track_filenames(artist.id)
    assert known.get('trk1') == f'{basename}.m4a'


@pytest.mark.asyncio
async def test_check_monitored_does_not_repeat_terminal_download_failure(
    tmp_path: Path,
) -> None:
    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    artist = db.add_playlist(
        'ar789',
        'Test Artist',
        'https://open.spotify.com/artist/ar789',
        kind='artist',
    )
    downloader = Downloader(tmp_path / 'downloads', audio_format='m4a')
    song = {'song_id': 'trk-fail', 'name': 'Missing', 'artists': ['Artist']}
    loop = pytest.importorskip('asyncio').get_running_loop()

    with (
        patch(
            'downtify.monitor._fetch_monitored_tracks',
            new=AsyncMock(return_value=[song]),
        ),
        patch('downtify.monitor.spotify.track_from_id', return_value={}),
        patch.object(
            downloader,
            'download',
            side_effect=RuntimeError('both providers failed'),
        ) as download,
    ):
        assert (
            await check_monitored(
                artist, db, downloader, broadcast=AsyncMock(), loop=loop
            )
            == 0
        )
        assert (
            await check_monitored(
                artist, db, downloader, broadcast=AsyncMock(), loop=loop
            )
            == 0
        )

    download.assert_called_once()
    assert db.get_track_filenames(artist.id) == {'trk-fail': None}


@pytest.mark.asyncio
async def test_check_monitored_stops_when_paused_mid_sweep(
    tmp_path: Path,
) -> None:
    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    artist = db.add_playlist(
        'ar-pause',
        'Pause Artist',
        'https://open.spotify.com/artist/ar-pause',
        kind='artist',
    )
    downloader = Downloader(tmp_path / 'downloads', audio_format='m4a')
    songs = [
        {
            'song_id': f'ptrk{i}',
            'name': f'Song {i}',
            'artists': ['Pause Artist'],
            'album_name': 'Album',
        }
        for i in range(5)
    ]
    loop = pytest.importorskip('asyncio').get_running_loop()
    downloaded_ids: list[str] = []

    def fake_download(song, progress_callback=None, subdir=''):
        downloaded_ids.append(song['song_id'])
        if len(downloaded_ids) == 1:
            db.update_playlist(artist.id, enabled=False)
        basename = downloader._format_basename(song)
        rel = f'{basename}.m4a'
        (downloader.download_dir / rel).write_bytes(b'audio')
        return rel

    with (
        patch(
            'downtify.monitor._fetch_monitored_tracks',
            new=AsyncMock(return_value=songs),
        ),
        patch('downtify.monitor.spotify.track_from_id', return_value={}),
        patch.object(downloader, 'download', side_effect=fake_download),
    ):
        count = await check_monitored(
            artist,
            db,
            downloader,
            broadcast=AsyncMock(),
            loop=loop,
        )

    assert count == 1
    assert downloaded_ids == ['ptrk0']
    assert db.get_playlist(artist.id).enabled is False


@pytest.mark.asyncio
async def test_check_monitored_caps_artist_downloads_per_sweep(
    tmp_path: Path,
) -> None:
    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    artist = db.add_playlist(
        'ar-cap',
        'Cap Artist',
        'https://open.spotify.com/artist/ar-cap',
        kind='artist',
    )
    downloader = Downloader(tmp_path / 'downloads', audio_format='m4a')
    songs = [
        {
            'song_id': f'trk{i}',
            'name': f'Song {i}',
            'artists': ['Cap Artist'],
            'album_name': 'Album',
        }
        for i in range(ARTIST_MONITOR_DOWNLOAD_CAP + 15)
    ]
    loop = pytest.importorskip('asyncio').get_running_loop()
    downloaded_ids: list[str] = []

    def fake_download(song, progress_callback=None, subdir=''):
        downloaded_ids.append(song['song_id'])
        basename = downloader._format_basename(song)
        rel = f'{basename}.m4a'
        (downloader.download_dir / rel).write_bytes(b'audio')
        return rel

    with (
        patch(
            'downtify.monitor._fetch_monitored_tracks',
            new=AsyncMock(return_value=songs),
        ),
        patch('downtify.monitor.spotify.track_from_id', return_value={}),
        patch.object(downloader, 'download', side_effect=fake_download),
    ):
        count = await check_monitored(
            artist,
            db,
            downloader,
            broadcast=AsyncMock(),
            loop=loop,
        )

    assert count == ARTIST_MONITOR_DOWNLOAD_CAP
    assert len(downloaded_ids) == ARTIST_MONITOR_DOWNLOAD_CAP
    known = db.get_track_filenames(artist.id)
    assert len(known) == ARTIST_MONITOR_DOWNLOAD_CAP
    assert 'trk0' in known
    assert f'trk{ARTIST_MONITOR_DOWNLOAD_CAP}' not in known


@pytest.mark.asyncio
async def test_check_monitored_playlist_not_capped_like_artists(
    tmp_path: Path,
) -> None:
    db = PlaylistMonitorDB(tmp_path / 'monitor.db')
    playlist = db.add_playlist(
        'pl-cap',
        'Cap Playlist',
        'https://open.spotify.com/playlist/pl-cap',
        kind='playlist',
    )
    downloader = Downloader(tmp_path / 'downloads', audio_format='m4a')
    songs = [
        {
            'song_id': f'ptrk{i}',
            'name': f'PSong {i}',
            'artists': ['Someone'],
            'album_name': 'Album',
            'year': '2020',
        }
        for i in range(ARTIST_MONITOR_DOWNLOAD_CAP + 5)
    ]
    loop = pytest.importorskip('asyncio').get_running_loop()
    downloaded_ids: list[str] = []

    def fake_download(song, progress_callback=None, subdir=''):
        downloaded_ids.append(song['song_id'])
        basename = downloader._format_basename(song)
        rel = f'{subdir}/{basename}.m4a' if subdir else f'{basename}.m4a'
        path = downloader.download_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'audio')
        return rel

    with (
        patch(
            'downtify.monitor._fetch_monitored_tracks',
            new=AsyncMock(return_value=songs),
        ),
        patch('downtify.monitor.spotify.track_from_id', return_value={}),
        patch.object(downloader, 'download', side_effect=fake_download),
    ):
        count = await check_monitored(
            playlist,
            db,
            downloader,
            broadcast=AsyncMock(),
            loop=loop,
        )

    assert count == len(songs)
    assert len(downloaded_ids) == len(songs)
