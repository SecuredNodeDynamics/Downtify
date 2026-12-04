"""Tests for interactive YouTube sign-in helpers."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from downtify.youtube_signin import (
    YouTubeSignInError,
    _firefox_auth_present,
    display_available,
    signin_status,
)


def test_signin_status_shape():
    status = signin_status()
    assert 'available' in status
    assert 'display' in status
    assert status['display'] == display_available()


def test_firefox_auth_present_detects_login_info(tmp_path: Path):
    profile = tmp_path / 'profile'
    profile.mkdir()
    db = profile / 'cookies.sqlite'
    conn = sqlite3.connect(str(db))
    conn.execute(
        'CREATE TABLE moz_cookies ('
        'name TEXT, host TEXT, value TEXT, path TEXT, '
        'expiry INTEGER, isSecure INTEGER)'
    )
    conn.execute(
        'INSERT INTO moz_cookies VALUES (?,?,?,?,?,?)',
        ('LOGIN_INFO', '.youtube.com', 'session', '/', 1800000000, 1),
    )
    conn.execute(
        'INSERT INTO moz_cookies VALUES (?,?,?,?,?,?)',
        ('SAPISID', '.youtube.com', 'sap', '/', 1800000000, 1),
    )
    conn.commit()
    conn.close()
    assert _firefox_auth_present(profile) is True


def test_firefox_auth_present_false_without_login(tmp_path: Path):
    profile = tmp_path / 'profile'
    profile.mkdir()
    db = profile / 'cookies.sqlite'
    conn = sqlite3.connect(str(db))
    conn.execute(
        'CREATE TABLE moz_cookies ('
        'name TEXT, host TEXT, value TEXT, path TEXT, '
        'expiry INTEGER, isSecure INTEGER)'
    )
    conn.execute(
        'INSERT INTO moz_cookies VALUES (?,?,?,?,?,?)',
        ('PREF', '.youtube.com', 'hl=en', '/', 1800000000, 0),
    )
    conn.commit()
    conn.close()
    assert _firefox_auth_present(profile) is False


def test_interactive_signin_requires_display(monkeypatch):
    from downtify import youtube_signin as mod

    monkeypatch.setattr(mod, 'display_available', lambda: False)
    with pytest.raises(YouTubeSignInError, match='display'):
        mod.interactive_youtube_signin(timeout_seconds=1)
