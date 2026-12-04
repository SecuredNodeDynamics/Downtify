"""Interactive YouTube sign-in via a real browser window.

Google blocks OAuth and embedded WebViews for yt-dlp-style clients. The
honest flows are:

1. **Isolated profile** (deb Firefox / Chromium) — a dedicated window with a
   temp profile, then we read that jar.
2. **Default profile** (Ubuntu Snap Firefox) — Snap cannot run a reliable
   second instance, so we open youtube.com in the user’s normal Firefox and
   read that profile once they are signed in.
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
from typing import Any, Callable, Optional

from loguru import logger
from yt_dlp.cookies import YoutubeDLCookieJar, extract_cookies_from_browser

from .cookies import (
    InvalidCookiesFile,
    filter_netscape_cookies,
    import_cookies_from_browser,
)

_SIGNIN_LOCK = threading.Lock()

_FIREFOX_BINARIES = (
    'firefox',
    'firefox-esr',
    'firefox-bin',
    'org.mozilla.firefox',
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
    return False


def _which(names: tuple[str, ...]) -> Optional[Path]:
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _is_snap_firefox(binary: Path | str) -> bool:
    path = Path(binary)
    try:
        text = path.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        text = ''
    resolved = str(path.resolve()) if path.exists() else str(path)
    return (
        'snap' in resolved
        or '/snap/bin/firefox' in text
        or 'require the firefox snap' in text
        or resolved.endswith('/snap/bin/firefox')
    )


def find_signin_browser() -> Optional[dict[str, str]]:
    """Pick a local browser suitable for interactive sign-in.

    Prefers Chromium-family when present (reliable second window). Snap
    Firefox is last because it cannot host an isolated profile window.
    """

    for yt_name, binaries in _CHROMIUM_CANDIDATES:
        binary = _which(binaries)
        if binary is not None:
            return {
                'family': 'chromium',
                'yt_dlp_name': yt_name,
                'binary': str(binary),
                'mode': 'isolated',
            }

    firefox = _which(_FIREFOX_BINARIES)
    if firefox is not None:
        snap = _is_snap_firefox(firefox)
        return {
            'family': 'firefox',
            'yt_dlp_name': 'firefox',
            'binary': str(firefox),
            'mode': 'default_profile' if snap else 'isolated',
        }
    return None


def signin_status() -> dict[str, Any]:
    browser = find_signin_browser()
    available = bool(browser) and display_available()
    return {
        'available': available,
        'browser': (browser or {}).get('yt_dlp_name'),
        'display': display_available(),
        'mode': (browser or {}).get('mode'),
    }


def _signin_workdir() -> Path:
    """Temp dir under $HOME so Snap/AppArmor browsers can read it."""

    base = Path.home() / '.cache' / 'downtify'
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix='yt-signin-', dir=str(base)))


def _cleanup_stale_signin_dirs() -> None:
    base = Path.home() / '.cache' / 'downtify'
    if not base.is_dir():
        return
    for path in base.glob('yt-signin-*'):
        shutil.rmtree(path, ignore_errors=True)


def _write_firefox_user_js(profile: Path) -> None:
    profile.mkdir(parents=True, exist_ok=True)
    if not (profile / 'prefs.js').is_file():
        (profile / 'prefs.js').write_text('', encoding='utf-8')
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
        if not any('google' in host for host in hosts):
            return False
    return bool(names & _AUTH_NAMES)


def _default_firefox_profiles() -> list[Path]:
    roots = [
        Path.home() / '.mozilla' / 'firefox',
        Path.home() / 'snap' / 'firefox' / 'common' / '.mozilla' / 'firefox',
    ]
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if not child.is_dir():
                continue
            if (child / 'cookies.sqlite').is_file() or child.name.endswith('.default'):
                found.append(child)
            elif '.default' in child.name or child.name.endswith('-release'):
                found.append(child)
    return found


def _default_firefox_signed_in() -> bool:
    return any(_firefox_auth_present(profile) for profile in _default_firefox_profiles())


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


def _launch_firefox_isolated(binary: str, profile: Path) -> subprocess.Popen[bytes]:
    _write_firefox_user_js(profile)
    for name in ('lock', '.parentlock', 'parent.lock'):
        with contextlib.suppress(OSError):
            (profile / name).unlink()
    cmd = [
        binary,
        '-no-remote',
        '-profile',
        str(profile),
        'https://www.youtube.com/',
    ]
    env = os.environ.copy()
    env['MOZ_NO_REMOTE'] = '1'
    kwargs: dict[str, Any] = {
        'stdout': subprocess.DEVNULL,
        'stderr': subprocess.DEVNULL,
        'env': env,
    }
    if os.name != 'nt':
        kwargs['start_new_session'] = True
    else:
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    return subprocess.Popen(cmd, **kwargs)


def _open_youtube_in_default_firefox(binary: str) -> None:
    # Do not use -no-remote / second profile — Snap Firefox rejects that.
    with contextlib.suppress(OSError):
        subprocess.Popen(
            [binary, '--new-tab', 'https://www.youtube.com/'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=(os.name != 'nt'),
        )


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


def _extract_default_browser_cookies(yt_dlp_name: str) -> bytes:
    try:
        return import_cookies_from_browser(yt_dlp_name)
    except InvalidCookiesFile as exc:
        raise YouTubeSignInError(str(exc)) from exc


def _wait_until(
    ready: Callable[[], bool],
    *,
    timeout_seconds: float,
    poll_seconds: float,
    proc: Optional[subprocess.Popen[bytes]] = None,
) -> None:
    deadline = time.time() + max(30.0, float(timeout_seconds))
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise YouTubeSignInError(
                'The sign-in browser closed before YouTube login finished.'
            )
        if ready():
            return
        time.sleep(max(0.5, float(poll_seconds)))
    raise YouTubeSignInError(
        'Timed out waiting for YouTube sign-in. Keep Firefox open, sign in '
        'at youtube.com, then run the command again.'
    )


def _signin_isolated(
    browser: dict[str, str],
    *,
    timeout_seconds: float,
    poll_seconds: float,
) -> bytes:
    _cleanup_stale_signin_dirs()
    profile_root = _signin_workdir()
    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        family = browser['family']
        yt_name = browser['yt_dlp_name']
        binary = browser['binary']
        logger.info(
            'Opening isolated YouTube sign-in via {} ({}) in {}',
            yt_name,
            binary,
            profile_root,
        )
        if family == 'firefox':
            profile = profile_root / 'profile'
            proc = _launch_firefox_isolated(binary, profile)
            extract_root = profile

            def ready() -> bool:
                return _firefox_auth_present(profile)
        else:
            proc = _launch_chromium(binary, profile_root)
            extract_root = profile_root

            def ready() -> bool:
                try:
                    content = _extract_profile_cookies(yt_name, extract_root)
                except Exception:
                    return False
                text = content.decode('utf-8', errors='ignore')
                return 'LOGIN_INFO' in text and 'youtube.com' in text

        _wait_until(
            ready,
            timeout_seconds=timeout_seconds,
            poll_seconds=poll_seconds,
            proc=proc,
        )
        _terminate(proc)
        proc = None
        time.sleep(1.0)
        return _extract_profile_cookies(yt_name, extract_root)
    finally:
        if proc is not None:
            _terminate(proc)
        shutil.rmtree(profile_root, ignore_errors=True)


def _signin_default_firefox(
    browser: dict[str, str],
    *,
    timeout_seconds: float,
    poll_seconds: float,
) -> bytes:
    """Snap Firefox path: use the user’s normal profile (no second instance)."""

    yt_name = browser['yt_dlp_name']
    binary = browser['binary']
    logger.info(
        'Snap Firefox detected — opening YouTube in your normal Firefox profile'
    )
    print(
        'Ubuntu Snap Firefox cannot open a separate Downtify login window.\n'
        'Opening youtube.com in your normal Firefox — sign in there.\n'
        'This script will capture the session automatically.',
        flush=True,
    )

    if _default_firefox_signed_in():
        # Already signed in: capture immediately.
        return _extract_default_browser_cookies(yt_name)

    _open_youtube_in_default_firefox(binary)
    _wait_until(
        _default_firefox_signed_in,
        timeout_seconds=timeout_seconds,
        poll_seconds=poll_seconds,
        proc=None,
    )
    time.sleep(1.0)
    return _extract_default_browser_cookies(yt_name)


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
            'A YouTube sign-in is already in progress. Finish it first.'
        )

    try:
        if browser.get('mode') == 'default_profile':
            content = _signin_default_firefox(
                browser,
                timeout_seconds=timeout_seconds,
                poll_seconds=poll_seconds,
            )
        else:
            content = _signin_isolated(
                browser,
                timeout_seconds=timeout_seconds,
                poll_seconds=poll_seconds,
            )
        logger.info('Captured YouTube cookies from interactive sign-in')
        return content
    finally:
        _SIGNIN_LOCK.release()
