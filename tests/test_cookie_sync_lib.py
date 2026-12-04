"""Tests for the YouTube cookie sync agent helpers."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from downtify.cookie_sync_lib import (
    CookieSyncError,
    extract_browser_cookies,
    login,
    normalize_base_url,
    sync_once,
    upload_cookies,
)

_YT = (
    '# Netscape HTTP Cookie File\n'
    '.youtube.com\tTRUE\t/\tTRUE\t1800000000\tSID\tyt-session\n'
).encode()


def test_normalize_base_url_strips_slash():
    assert normalize_base_url('https://downtify.example.com/') == (
        'https://downtify.example.com'
    )


def test_normalize_base_url_rejects_junk():
    with pytest.raises(CookieSyncError):
        normalize_base_url('not-a-url')


def test_login_requires_admin_token(monkeypatch):
    def fake_json(method, url, **kwargs):
        assert method == 'POST'
        assert url.endswith('/api/auth/login')
        return {
            'token': 'abc123',
            'user': {'username': 'admin', 'is_admin': True},
        }

    monkeypatch.setattr(
        'downtify.cookie_sync_lib._request_json', fake_json
    )
    assert login('http://127.0.0.1:30321', 'admin', 'secret') == 'abc123'


def test_login_rejects_non_admin(monkeypatch):
    monkeypatch.setattr(
        'downtify.cookie_sync_lib._request_json',
        lambda *a, **k: {
            'token': 'abc',
            'user': {'username': 'kid', 'is_admin': False},
        },
    )
    with pytest.raises(CookieSyncError, match='not an admin'):
        login('http://127.0.0.1:30321', 'kid', 'x')


def test_upload_cookies_filters_and_posts(monkeypatch):
    seen: dict = {}

    def fake_bytes(method, url, **kwargs):
        seen['method'] = method
        seen['url'] = url
        seen['body'] = kwargs['body']
        seen['token'] = kwargs['token']
        return {'configured': True, 'health': {'state': 'valid'}}

    monkeypatch.setattr(
        'downtify.cookie_sync_lib._request_bytes', fake_bytes
    )
    mixed = (
        b'.zappos.com\tTRUE\t/\tFALSE\t1800000000\tfoo\tbar\n' + _YT
    )
    result = upload_cookies('http://127.0.0.1:30321', 'tok', mixed)
    assert result['configured'] is True
    assert seen['token'] == 'tok'
    assert b'youtube.com' in seen['body']
    assert b'zappos.com' not in seen['body']


def test_extract_browser_cookies_wraps_errors(monkeypatch):
    monkeypatch.setattr(
        'downtify.cookie_sync_lib.import_cookies_from_browser',
        lambda browser: (_ for _ in ()).throw(RuntimeError('no profile')),
    )
    with pytest.raises(CookieSyncError, match='no profile'):
        extract_browser_cookies('chrome')


def test_sync_once_wires_steps(monkeypatch):
    monkeypatch.setattr(
        'downtify.cookie_sync_lib.login', lambda *a, **k: 'tok'
    )
    monkeypatch.setattr(
        'downtify.cookie_sync_lib.extract_browser_cookies',
        lambda browser: _YT,
    )
    monkeypatch.setattr(
        'downtify.cookie_sync_lib.upload_cookies',
        lambda *a, **k: {'configured': True, 'health': {'state': 'valid'}},
    )
    out = sync_once(
        base_url='http://127.0.0.1:30321',
        username='admin',
        password='x',
        browser='chrome',
    )
    assert out['health']['state'] == 'valid'
