from __future__ import annotations

from mutagen.id3 import ID3, TALB, TXXX

from downtify.downloader import Downloader
from downtify.library_identity import SPOTIFY_TAG, LibraryIdentityDB


def test_duplicate_detection_finds_exact_output_target(tmp_path):
    downloader = Downloader(tmp_path, output_template='{artists} - {title}')
    song = {'name': 'Good Song', 'artists': ['Good Artist']}
    existing = tmp_path / 'Good Artist - Good Song.mp3'
    existing.write_text('audio', encoding='utf-8')

    assert downloader.duplicate_filename_for(song) == existing.name


def test_duplicate_detection_finds_normalized_audio_file_in_subfolder(tmp_path):
    downloader = Downloader(tmp_path, output_template='{artists} - {title}')
    song = {'name': 'Good Song!', 'artists': ['Good Artist']}
    folder = tmp_path / 'Nested'
    folder.mkdir()
    existing = folder / 'good artist - good song.flac'
    existing.write_text('audio', encoding='utf-8')

    assert downloader.duplicate_filename_for(song) == 'Nested/good artist - good song.flac'


def test_duplicate_detection_ignores_non_audio_files(tmp_path):
    downloader = Downloader(tmp_path, output_template='{artists} - {title}')
    song = {'name': 'Good Song', 'artists': ['Good Artist']}
    (tmp_path / 'Good Artist - Good Song.txt').write_text(
        'not audio',
        encoding='utf-8',
    )

    assert downloader.duplicate_filename_for(song) is None


def test_duplicate_detection_matches_when_only_first_artist_was_saved(tmp_path):
    downloader = Downloader(tmp_path, output_template='{artists} - {title}')
    song = {
        'name': 'Swing',
        'artists': ['Connor Price', 'Nic D', '4Korners'],
    }
    (tmp_path / 'Connor Price - Swing.mp3').write_text('audio', encoding='utf-8')

    assert downloader.duplicate_filename_for(song) == 'Connor Price - Swing.mp3'


def test_duplicate_detection_does_not_skip_different_album_track(tmp_path):
    downloader = Downloader(
        tmp_path,
        output_template='{artists} - {title}',
        duplicate_match_mode='album',
    )
    existing = tmp_path / 'Uriel Vega - Intro.mp3'
    tags = ID3()
    tags.add(TALB(encoding=3, text='Already Owned Album'))
    tags.save(existing)

    song = {
        'name': 'Intro',
        'artists': ['Uriel Vega'],
        'album_name': 'Live in Israel',
    }

    assert downloader.duplicate_filename_for(song) is None


def test_duplicate_detection_recording_mode_skips_across_albums(tmp_path):
    downloader = Downloader(
        tmp_path,
        output_template='{artists} - {title}',
        duplicate_match_mode='recording',
    )
    existing = tmp_path / 'Uriel Vega - Intro.mp3'
    tags = ID3()
    tags.add(TALB(encoding=3, text='Already Owned Album'))
    tags.save(existing)

    song = {
        'name': 'Intro',
        'artists': ['Uriel Vega'],
        'album_name': 'Live in Israel',
    }

    assert downloader.duplicate_filename_for(song) == existing.name


def test_duplicate_detection_reuses_a_prebuilt_stem_index(tmp_path):
    downloader = Downloader(tmp_path, output_template='{artists} - {title}')
    song = {'name': 'Good Song!', 'artists': ['Good Artist']}
    folder = tmp_path / 'Nested'
    folder.mkdir()
    existing = folder / 'good artist - good song.flac'
    existing.write_text('audio', encoding='utf-8')

    index = downloader.build_audio_stem_index()
    assert downloader.duplicate_filename_for(song, stem_index=index) == (
        'Nested/good artist - good song.flac'
    )


def test_duplicate_detection_matches_spotify_id_via_identity_db(tmp_path):
    identity = LibraryIdentityDB(tmp_path / 'identity.db')
    existing = tmp_path / 'renamed-file.mp3'
    existing.write_bytes(b'audio')
    identity.upsert(
        'renamed-file.mp3',
        spotify_id='abc123',
        artist_key='goodartist',
        title_key='goodsong',
        album_key='albumone',
    )
    downloader = Downloader(
        tmp_path,
        output_template='{artists} - {title}',
        identity_db=identity,
    )
    song = {
        'name': 'Totally Different Name',
        'artists': ['Someone Else'],
        'album_name': 'Other Album',
        'source': 'spotify',
        'song_id': 'abc123',
    }

    assert downloader.duplicate_filename_for(song) == 'renamed-file.mp3'


def test_duplicate_detection_matches_meta_keys_in_recording_mode(tmp_path):
    identity = LibraryIdentityDB(tmp_path / 'identity.db')
    existing = tmp_path / 'copy.mp3'
    existing.write_bytes(b'audio')
    identity.upsert(
        'copy.mp3',
        artist_key='goodartist',
        title_key='goodsong',
        album_key='albumone',
    )
    downloader = Downloader(
        tmp_path,
        output_template='{artists} - {title}',
        duplicate_match_mode='recording',
        identity_db=identity,
    )
    song = {
        'name': 'Good Song',
        'artists': ['Good Artist'],
        'album_name': 'Album Two',
    }

    assert downloader.duplicate_filename_for(song) == 'copy.mp3'


def test_in_flight_claim_blocks_second_song(tmp_path):
    from downtify import api

    api.state.active_download_keys.clear()
    song = {
        'name': 'Good Song',
        'artists': ['Good Artist'],
        'album_name': 'Album',
        'source': 'spotify',
        'song_id': 'same-id',
    }
    keys, claimed = api._claim_download_identity(song)
    assert claimed is False
    assert keys
    _, claimed_again = api._claim_download_identity(song)
    assert claimed_again is True
    api._release_download_identity(keys)
    _, claimed_after = api._claim_download_identity(song)
    assert claimed_after is False
    api._release_download_identity(keys)


def test_embed_identity_tags_writes_spotify_id(tmp_path):
    path = tmp_path / 'track.mp3'
    path.write_bytes(b'ID3')
    # Minimal valid-ish mp3 for mutagen: create empty ID3 then retag via helper
    tags = ID3()
    tags.save(path)

    from downtify.downloader import _embed_identity_tags

    _embed_identity_tags(
        path,
        {
            'source': 'spotify',
            'song_id': 'spot123',
            'youtube_id': 'ytABCDEFGHI',
            'musicbrainz_recording_id': 'mb-rec-1',
        },
    )
    loaded = ID3(str(path))
    assert loaded.get(f'TXXX:{SPOTIFY_TAG}').text == ['spot123']
    assert loaded.get('TXXX:DOWNTIFY_YOUTUBE_ID').text == ['ytABCDEFGHI']
    assert loaded.get('TXXX:MusicBrainz Track Id').text == ['mb-rec-1']
