from __future__ import annotations

import asyncio
from pathlib import Path

from downtify import api
from downtify.duplicate_scan import delete_library_files, find_duplicate_groups
from downtify.library_identity import LibraryIdentityDB


def test_find_duplicate_groups_keeps_larger_copy(tmp_path: Path) -> None:
    first = tmp_path / 'Connor Price' / 'Hits'
    second = tmp_path / 'Connor Price' / 'Swing'
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    (first / 'Swing.mp3').write_bytes(b'1234')
    (second / 'Swing.flac').write_bytes(b'1234567890')

    # Same artist+title across album folders — recording mode groups them.
    result = find_duplicate_groups(tmp_path, match_mode='recording')

    assert result['scanned'] == 2
    assert result['duplicate_tracks'] == 1
    assert len(result['groups']) == 1
    assert result['match_mode'] == 'recording'
    copies = result['groups'][0]['copies']
    keepers = [item for item in copies if item['keep']]
    extras = [item for item in copies if not item['keep']]
    assert len(keepers) == 1
    assert keepers[0]['format'] == 'flac'
    assert extras[0]['format'] == 'mp3'


def test_find_duplicate_groups_album_mode_keeps_different_albums(
    tmp_path: Path,
) -> None:
    first = tmp_path / 'Artist' / 'Album One'
    second = tmp_path / 'Artist' / 'Album Two'
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    (first / 'Song.mp3').write_bytes(b'1234')
    (second / 'Song.mp3').write_bytes(b'123456')

    identity = LibraryIdentityDB(tmp_path / 'identity.db')
    identity.upsert(
        'Artist/Album One/Song.mp3',
        artist_key='artist',
        title_key='song',
        album_key='albumone',
    )
    identity.upsert(
        'Artist/Album Two/Song.mp3',
        artist_key='artist',
        title_key='song',
        album_key='albumtwo',
    )

    result = find_duplicate_groups(
        tmp_path,
        match_mode='album',
        identity_db=identity,
        rebuild_identity=False,
    )
    assert result['duplicate_tracks'] == 0
    assert result['groups'] == []


def test_find_duplicate_groups_recording_mode_groups_across_albums(
    tmp_path: Path,
) -> None:
    first = tmp_path / 'Artist' / 'Album One'
    second = tmp_path / 'Artist' / 'Album Two'
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    (first / 'Song.mp3').write_bytes(b'1234')
    (second / 'Song.flac').write_bytes(b'1234567890')

    identity = LibraryIdentityDB(tmp_path / 'identity.db')
    identity.upsert(
        'Artist/Album One/Song.mp3',
        artist_key='artist',
        title_key='song',
        album_key='albumone',
    )
    identity.upsert(
        'Artist/Album Two/Song.flac',
        artist_key='artist',
        title_key='song',
        album_key='albumtwo',
    )

    result = find_duplicate_groups(
        tmp_path,
        match_mode='recording',
        identity_db=identity,
        rebuild_identity=False,
    )
    assert result['duplicate_tracks'] == 1
    assert len(result['groups']) == 1
    keepers = [item for item in result['groups'][0]['copies'] if item['keep']]
    assert keepers[0]['format'] == 'flac'


def test_find_duplicate_groups_reports_provisional_progress(
    tmp_path: Path,
) -> None:
    first = tmp_path / 'Artist' / 'Album One'
    second = tmp_path / 'Artist' / 'Album Two'
    third = tmp_path / 'Other' / 'Album'
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    third.mkdir(parents=True)
    (first / 'Song.mp3').write_bytes(b'1234')
    (second / 'Song.flac').write_bytes(b'1234567890')
    (third / 'Unique.mp3').write_bytes(b'zzzz')

    snapshots: list[dict] = []

    result = find_duplicate_groups(
        tmp_path,
        match_mode='recording',
        on_progress=snapshots.append,
        progress_interval_s=0.0,
    )

    assert snapshots
    assert snapshots[0]['phase'] == 'indexing'
    assert snapshots[0]['status'] == 'scanning'
    provisional = [
        snap
        for snap in snapshots
        if snap['status'] == 'scanning' and snap['groups']
    ]
    assert provisional, 'expected live groups before completion'
    assert any(
        snap['status'] == 'scanning' and snap['phase'] == 'scanning'
        for snap in snapshots
    )
    assert result['status'] == 'done'
    assert result['phase'] == 'done'
    assert len(result['groups']) == 1
    assert snapshots[-1]['status'] == 'done'


def test_duplicate_scan_api_streams_progress(tmp_path: Path, monkeypatch) -> None:
    old_scan = dict(api.state.duplicate_scan)
    old_task = api.state.duplicate_scan_task
    old_downloader = api.state.downloader
    old_default = api.state.default_download_dir
    api.state.downloader = type(
        'FakeDownloader', (), {'download_dir': tmp_path}
    )()
    api.state.default_download_dir = tmp_path
    api.state.duplicate_scan_task = None

    def fake_find(
        root,
        *,
        match_mode='album',
        identity_db=None,
        rebuild_identity=False,
        on_progress=None,
        progress_interval_s=0.25,
    ):
        assert root == tmp_path
        if on_progress:
            on_progress(
                {
                    'status': 'scanning',
                    'phase': 'scanning',
                    'scanned': 1,
                    'total': 2,
                    'groups': [
                        {
                            'id': 'a::t::meta',
                            'artist': 'A',
                            'title': 'T',
                            'match_mode': match_mode,
                            'copies': [
                                {'file': 'a.mp3', 'keep': True},
                                {'file': 'b.mp3', 'keep': False},
                            ],
                        }
                    ],
                    'duplicate_tracks': 1,
                    'match_mode': match_mode,
                    'error': '',
                }
            )
        return {
            'status': 'done',
            'phase': 'done',
            'scanned': 2,
            'total': 2,
            'groups': [
                {
                    'id': 'a::t::meta',
                    'artist': 'A',
                    'title': 'T',
                    'match_mode': match_mode,
                    'copies': [
                        {'file': 'a.mp3', 'keep': True},
                        {'file': 'b.mp3', 'keep': False},
                    ],
                }
            ],
            'duplicate_tracks': 1,
            'match_mode': match_mode,
            'error': '',
        }

    monkeypatch.setattr(api, 'find_duplicate_groups', fake_find)

    async def _run():
        status = await api.start_duplicate_scan()
        assert status['status'] == 'scanning'
        task = api.state.duplicate_scan_task
        assert task is not None
        await task
        done = api.duplicate_scan_status()
        assert done['status'] == 'done'
        assert done['scanned'] == 2
        assert len(done['groups']) == 1

    try:
        asyncio.run(_run())
    finally:
        api.state.duplicate_scan = old_scan
        api.state.duplicate_scan_task = old_task
        api.state.downloader = old_downloader
        api.state.default_download_dir = old_default


def test_delete_library_files_removes_audio_and_lyrics(tmp_path: Path) -> None:
    song = tmp_path / 'Artist - Song.mp3'
    lyrics = tmp_path / 'Artist - Song.lrc'
    song.write_bytes(b'audio')
    lyrics.write_text('[00:00.00]hello', encoding='utf-8')
    nested = tmp_path / 'Artist' / 'Album'
    nested.mkdir(parents=True)
    other = nested / 'keep.mp3'
    other.write_bytes(b'keep')
    identity = LibraryIdentityDB(tmp_path / 'identity.db')
    identity.upsert('Artist - Song.mp3', artist_key='artist', title_key='song')

    result = delete_library_files(
        tmp_path,
        ['Artist - Song.mp3', '../escape.mp3'],
        identity_db=identity,
    )

    assert result['deleted'] == ['Artist - Song.mp3']
    assert result['failed_count'] == 1
    assert not song.exists()
    assert not lyrics.exists()
    assert other.exists()
    assert identity.find_by_meta('artist', 'song') is None
