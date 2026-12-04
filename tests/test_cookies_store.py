"""Tests for managed cookies.txt storage and /api/cookies endpoints."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from downtify import api
from downtify.cookies import (
    ENV_VAR,
    MAX_COOKIES_BYTES,
    CookiesStore,
    InvalidCookiesFile,
    cookie_domain_allowed,
    filter_netscape_cookies,
    validate_cookies,
)
from downtify.downloader import Downloader

_COOKIE_LINE = (
    '.youtube.com\tTRUE\t/\tTRUE\t1800000000\tSID\tsome-session-value'
)
VALID_COOKIES = (
    '# Netscape HTTP Cookie File\n' + _COOKIE_LINE + '\n'
).encode()


def _store(tmp_path) -> CookiesStore:
    return CookiesStore(tmp_path / 'cookies.txt')


# ── validate_cookies ─────────────────────────────────────────────────────────


def test_validate_accepts_netscape_file():
    assert validate_cookies(VALID_COOKIES) == []


def test_validate_accepts_httponly_prefixed_lines():
    content = f'# Netscape HTTP Cookie File\n#HttpOnly_{_COOKIE_LINE}\n'
    assert validate_cookies(content.encode()) == []


def test_validate_rejects_empty_file():
    with pytest.raises(InvalidCookiesFile):
        validate_cookies(b'   \n')


def test_validate_rejects_non_netscape_text():
    with pytest.raises(InvalidCookiesFile):
        validate_cookies(b'SID=abc; HSID=def\n')


def test_validate_rejects_binary_content():
    with pytest.raises(InvalidCookiesFile):
        validate_cookies(b'\x00\x01\x02\xff')


def test_validate_rejects_oversized_file():
    with pytest.raises(InvalidCookiesFile):
        validate_cookies(b'#\n' * MAX_COOKIES_BYTES)


def test_validate_rejects_when_no_youtube_cookies():
    content = (
        '.example.com\tTRUE\t/\tTRUE\t1800000000\tSID\tvalue\n'
    ).encode()
    with pytest.raises(InvalidCookiesFile, match='youtube.com'):
        validate_cookies(content)


def test_cookie_domain_allowed_for_youtube_google():
    assert cookie_domain_allowed('.youtube.com')
    assert cookie_domain_allowed('www.youtube.com')
    assert cookie_domain_allowed('.google.com')
    assert cookie_domain_allowed('accounts.google.com')
    assert cookie_domain_allowed('.youtu.be')
    assert not cookie_domain_allowed('.zappos.com')
    assert not cookie_domain_allowed('evil-youtube.com')


def test_filter_netscape_cookies_keeps_only_useful_domains():
    content = (
        '# Netscape HTTP Cookie File\n'
        '.zappos.com\tTRUE\t/\tFALSE\t1800000000\tfoo\tbar\n'
        '.youtube.com\tTRUE\t/\tTRUE\t1800000000\tSID\tyt-session\n'
        '#HttpOnly_.google.com\tTRUE\t/\tTRUE\t1800000000\tSAPISID\tg-session\n'
        '.dribbble.com\tTRUE\t/\tFALSE\t1800000000\tx\t1\n'
    ).encode()
    filtered = filter_netscape_cookies(content)
    text = filtered.decode('utf-8')
    assert 'youtube.com' in text
    assert 'google.com' in text
    assert 'zappos.com' not in text
    assert 'dribbble.com' not in text
    assert 'yt-session' in text
    assert '#HttpOnly_.google.com' in text


def test_filter_netscape_cookies_rejects_unrelated_only():
    content = (
        '.zappos.com\tTRUE\t/\tFALSE\t1800000000\tfoo\tbar\n'
    ).encode()
    with pytest.raises(InvalidCookiesFile):
        filter_netscape_cookies(content)


def test_save_filters_full_browser_export(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    store = _store(tmp_path)
    content = (
        '# Netscape HTTP Cookie File\n'
        '.zappos.com\tTRUE\t/\tFALSE\t1800000000\tfoo\tbar\n'
        + _COOKIE_LINE
        + '\n'
    ).encode()
    store.save(content)
    saved = store.path.read_text(encoding='utf-8')
    assert 'youtube.com' in saved
    assert 'zappos.com' not in saved


# ── CookiesStore ─────────────────────────────────────────────────────────────


def test_status_reports_nothing_configured(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    status = _store(tmp_path).status()
    assert status['configured'] is False
    assert status['source'] is None
    assert status['locked'] is False


def test_save_then_status_reports_upload(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    store = _store(tmp_path)
    assert store.save(VALID_COOKIES) == []
    filtered = filter_netscape_cookies(VALID_COOKIES)

    status = store.status()
    assert status['configured'] is True
    assert status['source'] == 'upload'
    assert status['locked'] is False
    assert status['size'] == len(filtered)
    assert store.path.read_bytes() == filtered


def test_save_replaces_previous_file(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    store = _store(tmp_path)
    store.save(VALID_COOKIES)
    replacement = VALID_COOKIES.replace(b'some-session-value', b'newer-value')
    store.save(replacement)
    assert store.path.read_bytes() == filter_netscape_cookies(replacement)


def test_invalid_upload_leaves_previous_file_intact(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    store = _store(tmp_path)
    store.save(VALID_COOKIES)
    with pytest.raises(InvalidCookiesFile):
        store.save(b'not a cookie jar')
    assert store.path.read_bytes() == filter_netscape_cookies(VALID_COOKIES)


def test_delete_removes_file(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    store = _store(tmp_path)
    store.save(VALID_COOKIES)
    assert store.delete() is True
    assert store.path.exists() is False
    assert store.delete() is False


def test_env_var_wins_over_uploaded_file(tmp_path, monkeypatch):
    env_file = tmp_path / 'mounted.txt'
    env_file.write_bytes(VALID_COOKIES)
    monkeypatch.setenv(ENV_VAR, str(env_file))
    store = _store(tmp_path)
    store.save(VALID_COOKIES)

    status = store.status()
    assert status['locked'] is True
    assert status['source'] == 'env'
    assert status['path'] == str(env_file)
    assert store.active_path() == env_file


def test_env_var_pointing_at_missing_file_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_VAR, str(tmp_path / 'nope.txt'))
    status = _store(tmp_path).status()
    assert status['locked'] is True
    assert status['configured'] is False


# ── Downloader wiring ────────────────────────────────────────────────────────


def test_downloader_uses_uploaded_cookies_file(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    store = _store(tmp_path)
    store.save(VALID_COOKIES)
    d = Downloader(tmp_path / 'downloads', cookies_store=store)
    assert d._resolve_cookies_file() == str(store.path)


def test_downloader_prefers_env_var(tmp_path, monkeypatch):
    env_file = tmp_path / 'mounted.txt'
    env_file.write_bytes(VALID_COOKIES)
    monkeypatch.setenv(ENV_VAR, str(env_file))
    store = _store(tmp_path)
    store.save(VALID_COOKIES)
    d = Downloader(tmp_path / 'downloads', cookies_store=store)
    assert d._resolve_cookies_file() == str(env_file)


def test_downloader_without_store_falls_back_to_env(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_VAR, '/mounted/cookies.txt')
    d = Downloader(tmp_path / 'downloads')
    assert d._resolve_cookies_file() == '/mounted/cookies.txt'


def test_downloader_reports_no_cookies_when_none_configured(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(ENV_VAR, raising=False)
    d = Downloader(tmp_path / 'downloads', cookies_store=_store(tmp_path))
    assert not d._resolve_cookies_file()


# ── /api/cookies endpoints ───────────────────────────────────────────────────


class _FakeRequest:
    def __init__(self, body: bytes = b'') -> None:
        self._body = body
        self.headers = {}
        self.cookies = {}

    async def body(self) -> bytes:
        return self._body

    async def json(self):
        import json

        if not self._body:
            return {}
        return json.loads(self._body.decode('utf-8'))


def test_endpoint_upload_and_delete_round_trip(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    store = _store(tmp_path)
    monkeypatch.setattr(api.state, 'cookies_store', store)
    monkeypatch.setattr(
        api, '_require_admin', lambda _request: {'is_admin': True}
    )

    uploaded = asyncio.run(
        api.upload_cookies_endpoint(_FakeRequest(VALID_COOKIES))
    )
    assert uploaded['configured'] is True
    assert uploaded['warnings'] == []

    assert api.get_cookies_endpoint(_FakeRequest())['source'] == 'upload'

    deleted = asyncio.run(api.delete_cookies_endpoint(_FakeRequest()))
    assert deleted['deleted'] is True
    assert deleted['configured'] is False


def test_endpoint_rejects_invalid_upload(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.setattr(api.state, 'cookies_store', _store(tmp_path))
    monkeypatch.setattr(
        api, '_require_admin', lambda _request: {'is_admin': True}
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api.upload_cookies_endpoint(_FakeRequest(b'nope')))
    assert exc.value.status_code == 400


def test_endpoint_upload_blocked_when_env_path_not_writable(
    tmp_path, monkeypatch
):
    env_file = tmp_path / 'mounted.txt'
    env_file.write_bytes(VALID_COOKIES)
    env_file.chmod(0o444)
    monkeypatch.setenv(ENV_VAR, str(env_file))
    store = _store(tmp_path)
    monkeypatch.setattr(api.state, 'cookies_store', store)
    monkeypatch.setattr(
        api, '_require_admin', lambda _request: {'is_admin': True}
    )
    monkeypatch.setattr(store, 'is_replaceable', lambda: False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api.upload_cookies_endpoint(_FakeRequest(VALID_COOKIES)))
    assert exc.value.status_code == 409


def test_endpoint_upload_replaces_writable_env_path(tmp_path, monkeypatch):
    env_file = tmp_path / 'mounted.txt'
    env_file.write_bytes(VALID_COOKIES)
    monkeypatch.setenv(ENV_VAR, str(env_file))
    monkeypatch.setattr(api.state, 'cookies_store', _store(tmp_path))
    monkeypatch.setattr(
        api, '_require_admin', lambda _request: {'is_admin': True}
    )
    replacement = VALID_COOKIES.replace(b'some-session-value', b'env-newer')
    uploaded = asyncio.run(
        api.upload_cookies_endpoint(_FakeRequest(replacement))
    )
    assert uploaded['locked'] is True
    assert uploaded['replaceable'] is True
    assert uploaded['configured'] is True
    assert env_file.read_bytes() == filter_netscape_cookies(replacement)


def test_endpoint_import_browser_saves_jar(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.setattr(api.state, 'cookies_store', _store(tmp_path))
    monkeypatch.setattr(
        api, '_require_admin', lambda _request: {'is_admin': True}
    )
    monkeypatch.setattr(
        api,
        'import_cookies_from_browser',
        lambda browser: VALID_COOKIES,
    )
    store = api.state.cookies_store
    result = asyncio.run(
        api.import_cookies_browser_endpoint(
            _FakeRequest(b'{"browser":"chrome"}')
        )
    )
    assert result['configured'] is True
    assert result['source'] == 'upload'
    assert store is not None
    assert store.path.read_bytes() == filter_netscape_cookies(VALID_COOKIES)


def test_endpoint_delete_blocked_while_env_var_set(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_VAR, str(tmp_path / 'mounted.txt'))
    monkeypatch.setattr(api.state, 'cookies_store', _store(tmp_path))
    monkeypatch.setattr(
        api, '_require_admin', lambda _request: {'is_admin': True}
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api.delete_cookies_endpoint(_FakeRequest()))
    assert exc.value.status_code == 409


def test_status_reports_replaceable_and_browser_import(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.setattr(
        'downtify.cookies.detect_importable_browsers',
        lambda: ['chrome'],
    )
    status = _store(tmp_path).status()
    assert status['replaceable'] is True
    assert status['browser_import']['available'] is True
    assert status['browser_import']['browsers'] == ['chrome']


def test_endpoint_rejects_upload_without_youtube_domains(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.setattr(api.state, 'cookies_store', _store(tmp_path))
    monkeypatch.setattr(
        api, '_require_admin', lambda _request: {'is_admin': True}
    )
    content = (
        '.example.com\tTRUE\t/\tTRUE\t1800000000\tSID\tvalue\n'
    ).encode()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api.upload_cookies_endpoint(_FakeRequest(content)))
    assert exc.value.status_code == 400
    assert 'youtube.com' in str(exc.value.detail)
