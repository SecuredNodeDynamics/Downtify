"""Interactive YouTube sign-in via a real browser window.

Google blocks OAuth and embedded WebViews for yt-dlp-style clients. The
only honest “popup sign-in” is a normal Firefox/Chromium window on an
isolated temporary profile: the user signs in on youtube.com, we read
that profile’s cookies, then close the window and store the jar.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from loguru import logger
from yt_dlp.cookies import YoutubeDLCookieJar, extract_cookies_from_browser

from .cookies import InvalidCookiesFile, filter_netscape_cookies

_SIGNIN_LOCK = threading.Lock()

_FIREFOX_BINARIES = (
    'firefox',
    'firefox-esr',
    'firefox-bin',
    'org.mozilla.firefox',  # flatpak alias via PATH wrappers sometimes
)
_CHROMIUM_CANDIDATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('chromium', ('chromium', 'chromium-browser')),
    ('chrome', ('google-chrome', 'google-chrome-stable', 'chrome')),
    ('edge', ('microsoft-edge', 'microsoft-edge-stable', 'msedge')),
    ('brave', ('brave-browser', 'brave')),
)

_AUTH_NAMES = frozenset(
    {
        'LOGIN_INFO',
        'SAPISID',
        '__Secure-1PSAPISID',
        '__Secure-3PSAPISID',
    }
)


class YouTubeSignInError(RuntimeError):
    """Sign-in window failed or timed out."""


def display_available() -> bool:
    """True when a headed browser can open on this host."""

    if os.name == 'nt' or sys.platform == 'darwin':
        return True
    if os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY'):
        return True
    # Windows desktop packaged builds sometimes run without DISPLAY vars.
    return False


def _which(names: tuple[str, ...]) -> Optional[Path]:
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def find_signin_browser() -> Optional[dict[str, str]]:
    """Pick a local browser binary suitable for interactive sign-in.

    Prefers Firefox (cookie DB is straightforward). Falls back to
    Chromium-family browsers.
    """

    firefox = _which(_FIREFOX_BINARIES)
    if firefox is not None:
        return {
            'family': 'firefox',
            'yt_dlp_name': 'firefox',
            'binary': str(firefox),
        }
    for yt_name, binaries in _CHROMIUM_CANDIDATES:
        binary = _which(binaries)
        if binary is not None:
            return {
                'family': 'chromium',
                'yt_dlp_name': yt_name,
                'binary': str(binary),
            }
    return None


def signin_status() -> dict[str, Any]:
    browser = find_signin_browser()
    available = bool(browser) and display_available()
    return {
        'available': available,
        'browser': (browser or {}).get('yt_dlp_name'),
        'display': display_available(),
    }


def _write_firefox_user_js(profile: Path) -> None:
    profile.mkdir(parents=True, exist_ok=True)
    (profile / 'user.js').write_text(
        '\n'.join(
            [
                'user_pref("browser.shell.checkDefaultBrowser", false);',
                'user_pref("datareporting.policy.dataSubmissionEnabled", false);',
                'user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);',
                'user_pref("browser.startup.homepage_override.mstone", "ignore");',
                'user_pref("browser.aboutwelcome.enabled", false);',
                'user_pref("browser.tabs.warnOnClose", false);',
                '',
            ]
        ),
        encoding='utf-8',
    )


def _firefox_auth_present(profile: Path) -> bool:
    db_path = profile / 'cookies.sqlite'
    if not db_path.is_file():
        return False
    tmp_dir = tempfile.mkdtemp(prefix='downtify-ff-cookies-')
    try:
        copy = Path(tmp_dir) / 'cookies.sqlite'
        shutil.copy2(db_path, copy)
        # Firefox WAL companions — best-effort.
        for suffix in ('-wal', '-shm'):
            side = Path(str(db_path) + suffix)
            if side.is_file():
                with contextlib.suppress(OSError):
                    shutil.copy2(side, Path(str(copy) + suffix))
        conn = sqlite3.connect(str(copy))
        try:
            rows = conn.execute(
                'SELECT name, host FROM moz_cookies '
                'WHERE name IN (?, ?, ?, ?)',
                tuple(_AUTH_NAMES),
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    names = {str(name) for name, _host in rows}
    hosts = {str(host).lstrip('.').lower() for _name, host in rows}
    if 'LOGIN_INFO' not in names:
        return False
    if not any(
        host == 'youtube.com' or host.endswith('.youtube.com') for host in hosts
    ):
        # LOGIN_INFO sometimes lands on .youtube.com only after full load.
        if not any('google' in host for host in hosts):
            return False
    return bool(names & _AUTH_NAMES)


def _terminate(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    with contextlib.suppress(OSError):
        if os.name == 'nt':
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            if os.name == 'nt':
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)


def _launch_firefox(binary: str, profile: Path) -> subprocess.Popen[bytes]:
    _write_firefox_user_js(profile)
    cmd = [
        binary,
        '-no-remote',
        '-profile',
        str(profile),
        '--new-instance',
        'https://www.youtube.com/',
    ]
    kwargs: dict[str, Any] = {
        'stdout': subprocess.DEVNULL,
        'stderr': subprocess.DEVNULL,
    }
    if os.name != 'nt':
        kwargs['start_new_session'] = True
    else:
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    return subprocess.Popen(cmd, **kwargs)


def _launch_chromium(binary: str, user_data: Path) -> subprocess.Popen[bytes]:
    user_data.mkdir(parents=True, exist_ok=True)
    cmd = [
        binary,
        f'--user-data-dir={user_data}',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-features=TranslateUI',
        'https://www.youtube.com/',
    ]
    kwargs: dict[str, Any] = {
        'stdout': subprocess.DEVNULL,
        'stderr': subprocess.DEVNULL,
    }
    if os.name != 'nt':
        kwargs['start_new_session'] = True
    else:
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    return subprocess.Popen(cmd, **kwargs)


def _jar_to_netscape_bytes(jar: YoutubeDLCookieJar) -> bytes:
    fd, raw = tempfile.mkstemp(prefix='downtify-signin-', suffix='.txt')
    os.close(fd)
    path = Path(raw)
    try:
        jar.save(str(path))
        return path.read_bytes()
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


def _extract_profile_cookies(yt_dlp_name: str, profile: Path) -> bytes:
    try:
        jar = extract_cookies_from_browser(yt_dlp_name, profile=str(profile))
    except Exception as exc:
        raise YouTubeSignInError(
            f'Could not read cookies from the sign-in window ({exc}).'
        ) from exc
    try:
        return filter_netscape_cookies(_jar_to_netscape_bytes(jar))
    except InvalidCookiesFile as exc:
        raise YouTubeSignInError(str(exc)) from exc


def interactive_youtube_signin(
    *,
    timeout_seconds: float = 600,
    poll_seconds: float = 2.0,
) -> bytes:
    """Open a real browser, wait for YouTube login, return a filtered jar.

    Raises :class:`YouTubeSignInError` on timeout, cancel, or missing browser.
    """

    if not display_available():
        raise YouTubeSignInError(
            'No graphical display on this host. Run scripts/youtube_signin.py '
            'on a PC with Firefox (or Chrome), or use cookie sync from a '
            'signed-in browser profile.'
        )
    browser = find_signin_browser()
    if browser is None:
        raise YouTubeSignInError(
            'No Firefox or Chromium browser found on PATH. Install Firefox '
            'to use Sign in with YouTube.'
        )

    if not _SIGNIN_LOCK.acquire(blocking=False):
        raise YouTubeSignInError(
            'A YouTube sign-in window is already open. Finish or close it first.'
        )

    profile_root = Path(
        tempfile.mkdtemp(prefix='downtify-yt-signin-')
    )
    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        family = browser['family']
        yt_name = browser['yt_dlp_name']
        binary = browser['binary']
        logger.info(
            'Opening YouTube sign-in window via {} ({})', yt_name, binary
        )
        if family == 'firefox':
            profile = profile_root / 'profile'
            proc = _launch_firefox(binary, profile)
            extract_root = profile

            def firefox_ready() -> bool:
                return _firefox_auth_present(profile)

            ready = firefox_ready
        else:
            # Chromium: user-data-dir is the search root for Cookies.
            proc = _launch_chromium(binary, profile_root)
            extract_root = profile_root

            def chromium_ready() -> bool:
                # Chromium encrypts cookies; poll via yt-dlp extract attempts.
                try:
                    content = _extract_profile_cookies(yt_name, extract_root)
                except Exception:
                    return False
                text = content.decode('utf-8', errors='ignore')
                return 'LOGIN_INFO' in text and 'youtube.com' in text

            ready = chromium_ready

        deadline = time.time() + max(30.0, float(timeout_seconds))
        while time.time() < deadline:
            if proc.poll() is not None:
                raise YouTubeSignInError(
                    'The sign-in browser closed before YouTube login finished.'
                )
            if ready():
                break
            time.sleep(max(0.5, float(poll_seconds)))
        else:
            raise YouTubeSignInError(
                'Timed out waiting for YouTube sign-in. Keep the window open, '
                'sign in fully, then try again.'
            )

        _terminate(proc)
        proc = None
        # Let the browser flush cookies to disk.
        time.sleep(1.0)
        content = _extract_profile_cookies(yt_name, extract_root)
        logger.info('Captured YouTube cookies from interactive sign-in')
        return content
    finally:
        if proc is not None:
            _terminate(proc)
        shutil.rmtree(profile_root, ignore_errors=True)
        _SIGNIN_LOCK.release()
