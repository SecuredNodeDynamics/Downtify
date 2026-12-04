"""Managed storage for the YouTube ``cookies.txt`` used by yt-dlp.

Cookies are what get age-restricted tracks and bot-challenged downloads
working. An uploaded ``cookies.txt`` lives inside the ``/data`` volume so
it survives container updates. ``DOWNTIFY_COOKIES_FILE`` still wins when
set; if that path is writable the UI can replace the jar without unsetting
the env var. Desktop hosts can also import cookies from a local browser
profile via yt-dlp.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from http.cookiejar import Cookie
from pathlib import Path
from typing import Any, Optional

from loguru import logger
from yt_dlp.cookies import YoutubeDLCookieJar, extract_cookies_from_browser

#: Environment variable that pins a cookie file, bypassing this store.
ENV_VAR = 'DOWNTIFY_COOKIES_FILE'

#: Cookie jars are a few KB at most; anything larger isn't a cookies.txt.
MAX_COOKIES_BYTES = 2 * 1024 * 1024

#: Netscape cookie lines have exactly these 7 tab-separated fields.
_NETSCAPE_FIELD_COUNT = 7

_USEFUL_DOMAINS = ('youtube.com', 'google.com', 'youtu.be')

#: Browsers the import endpoint accepts (yt-dlp names).
SUPPORTED_BROWSERS = ('chrome', 'chromium', 'firefox', 'edge', 'brave', 'opera')

#: Home-relative cookie DB paths used to probe import availability.
_BROWSER_COOKIE_HINTS: dict[str, tuple[str, ...]] = {
    'chrome': (
        '.config/google-chrome/Default/Cookies',
        'Library/Application Support/Google/Chrome/Default/Cookies',
        'AppData/Local/Google/Chrome/User Data/Default/Network/Cookies',
        'AppData/Local/Google/Chrome/User Data/Default/Cookies',
    ),
    'chromium': (
        '.config/chromium/Default/Cookies',
        'Library/Application Support/Chromium/Default/Cookies',
    ),
    'firefox': (
        '.mozilla/firefox',
        'Library/Application Support/Firefox/Profiles',
        'AppData/Roaming/Mozilla/Firefox/Profiles',
    ),
    'edge': (
        '.config/microsoft-edge/Default/Cookies',
        'Library/Application Support/Microsoft Edge/Default/Cookies',
        'AppData/Local/Microsoft/Edge/User Data/Default/Network/Cookies',
        'AppData/Local/Microsoft/Edge/User Data/Default/Cookies',
    ),
    'brave': (
        '.config/BraveSoftware/Brave-Browser/Default/Cookies',
        'Library/Application Support/BraveSoftware/Brave-Browser/Default/Cookies',
        'AppData/Local/BraveSoftware/Brave-Browser/User Data/Default/Network/Cookies',
    ),
    'opera': (
        '.config/opera/Cookies',
        'Library/Application Support/com.operasoftware.Opera/Cookies',
        'AppData/Roaming/Opera Software/Opera Stable/Cookies',
    ),
}

#: ``health`` before any check ran (or after the jar was removed).
UNKNOWN_HEALTH: dict[str, Any] = {
    'state': 'unknown',
    'checked_at': None,
    'message': None,
    'refreshed_at': None,
    'bot_check_at': None,
}


#: One cookie's identity in a jar: ``(domain, path, name)``.
CookieKey = tuple[str, str, str]

#: Serializes every write of a shared cookies.txt in this process, so two
#: downloads finishing together can't interleave their merges.
_WRITE_LOCK = threading.Lock()


class InvalidCookiesFile(ValueError):
    """Raised when an upload isn't a usable Netscape cookies.txt."""


def _cookie_lines(text: str) -> list[list[str]]:
    """Split *text* into its Netscape cookie records.

    Comments and blank lines are dropped. ``#HttpOnly_`` is a real
    prefix browsers' export extensions write on otherwise normal
    records, so it's unwrapped rather than treated as a comment.
    """

    records: list[list[str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith('#HttpOnly_'):
            line = line[len('#HttpOnly_') :]
        elif line.startswith('#'):
            continue
        fields = line.split('\t')
        if len(fields) == _NETSCAPE_FIELD_COUNT:
            records.append(fields)
    return records


def cookie_domain_allowed(domain: str) -> bool:
    """True when *domain* belongs to YouTube or Google session cookies."""

    host = (domain or '').lstrip('.').lower()
    if not host:
        return False
    return any(
        host == useful or host.endswith('.' + useful)
        for useful in _USEFUL_DOMAINS
    )


def filter_netscape_cookies(content: bytes) -> bytes:
    """Keep only YouTube / Google cookies from a Netscape jar.

    Full-browser exports (shopping sites, etc.) confuse keep-alive and
    bloat the store; yt-dlp only needs the Google session for YouTube.
    """

    if not content.strip():
        raise InvalidCookiesFile('The file is empty.')
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise InvalidCookiesFile(
            'The file is not UTF-8 text. Export it as a Netscape '
            'cookies.txt, not as a binary or spreadsheet file.'
        ) from exc

    kept: list[str] = [
        '# Netscape HTTP Cookie File',
        '# Filtered to youtube.com / google.com by Downtify',
        '',
    ]
    useful = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        working = line
        httponly = False
        if working.startswith('#HttpOnly_'):
            httponly = True
            working = working[len('#HttpOnly_') :]
        elif working.startswith('#'):
            continue
        fields = working.split('\t')
        if len(fields) != _NETSCAPE_FIELD_COUNT:
            continue
        if not cookie_domain_allowed(fields[0]):
            continue
        useful += 1
        kept.append(('#HttpOnly_' if httponly else '') + working)

    if useful == 0:
        raise InvalidCookiesFile(
            'No youtube.com or google.com cookies found. Sign in to '
            'YouTube in the browser (or export from a youtube.com tab) '
            'and try again.'
        )
    return ('\n'.join(kept) + '\n').encode('utf-8')


def validate_cookies(content: bytes) -> list[str]:
    """Validate an uploaded cookie jar, returning non-fatal warnings.

    Raises :class:`InvalidCookiesFile` when the upload can't work at all
    — that's far kinder than accepting it and letting every download
    fail later with an opaque yt-dlp error.
    """

    if not content.strip():
        raise InvalidCookiesFile('The file is empty.')
    if len(content) > MAX_COOKIES_BYTES:
        raise InvalidCookiesFile(
            f'The file is larger than '
            f'{MAX_COOKIES_BYTES // (1024 * 1024)} MB, so it is not a '
            f'cookies.txt.'
        )
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise InvalidCookiesFile(
            'The file is not UTF-8 text. Export it as a Netscape '
            'cookies.txt, not as a binary or spreadsheet file.'
        ) from exc

    records = _cookie_lines(text)
    if not records:
        raise InvalidCookiesFile(
            'No cookies found. The file must be in Netscape format — one '
            'cookie per line, fields separated by tabs. Use a browser '
            'extension such as "Get cookies.txt LOCALLY" to export it.'
        )

    domains = {fields[0].lstrip('.').lower() for fields in records}
    if not any(cookie_domain_allowed(domain) for domain in domains):
        raise InvalidCookiesFile(
            'No youtube.com or google.com cookies found. Sign in to '
            'YouTube in the browser (or export from a youtube.com tab) '
            'and try again.'
        )
    # Reserved for soft advisories (e.g. mostly-expired jars). Domain
    # filtering is hard-fail above + in filter_netscape_cookies.
    return []


def load_jar(path: Path | str) -> dict[CookieKey, Cookie]:
    """Every cookie in the Netscape file at *path*, keyed by identity.

    An unreadable or malformed file reads as empty: callers use this to
    diff and merge, never to decide whether cookies are configured.
    """

    jar = YoutubeDLCookieJar(str(path))
    try:
        jar.load()
    except (OSError, ValueError) as exc:
        logger.debug('Could not read cookie jar {}: {}', path, exc)
        return {}
    return {(c.domain, c.path, c.name): c for c in jar}


def changed_cookies(
    before: dict[CookieKey, Cookie], after: dict[CookieKey, Cookie]
) -> list[Cookie]:
    """Cookies of *after* that are new or carry a new value or expiry.

    Cookies missing from *after* are deliberately not reported: a merge
    only ever adds or refreshes, so a client that dropped a cookie can't
    take it away from the shared file.
    """

    changed: list[Cookie] = []
    for key, cookie in after.items():
        old = before.get(key)
        if (
            old is None
            or old.value != cookie.value
            or old.expires != cookie.expires
        ):
            changed.append(cookie)
    return changed


def merge_into(path: Path | str, cookies: list[Cookie]) -> int:
    """Write *cookies* into the shared jar at *path*, keeping the rest.

    YouTube and Google rotate their session cookies (``__Secure-*PSIDTS``,
    ``SIDCC`` and friends) as they're used; a jar that never learns the
    new values is eventually refused ("cookies are no longer valid").
    Only the changed cookies are applied, on top of the file as it is
    *now*, so a slow download can't roll back a newer value another one
    already saved. Returns how many cookies were written; 0 when the
    file is gone or can't be written (a read-only bind mount stays
    exactly as it was).
    """

    target = Path(path)
    if not cookies or not target.is_file():
        return 0
    with _WRITE_LOCK:
        jar = YoutubeDLCookieJar(str(target))
        try:
            jar.load()
        except (OSError, ValueError) as exc:
            logger.debug(
                'Cookie merge skipped, {} unreadable: {}', target, exc
            )
            return 0
        for cookie in cookies:
            jar.set_cookie(cookie)
        if not _save_jar(jar, target):
            return 0
    logger.debug('Saved {} refreshed cookie(s) to {}', len(cookies), target)
    return len(cookies)


def _save_jar(jar: YoutubeDLCookieJar, target: Path) -> bool:
    """Write *jar* over *target*: atomically when the folder allows it,
    in place when *target* is a single-file bind mount (renaming over a
    mount point fails with ``EBUSY``). Callers hold ``_WRITE_LOCK``."""

    tmp_path = target.with_name(f'{target.name}.merge.tmp')
    try:
        jar.save(str(tmp_path))
        with contextlib.suppress(OSError):
            tmp_path.chmod(0o600)
        tmp_path.replace(target)
        return True
    except OSError:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
    try:
        jar.save(str(target))
        return True
    except OSError as exc:
        logger.debug('Cookie merge skipped, {} not writable: {}', target, exc)
        return False


@contextlib.contextmanager
def private_cookiefile(ydl_opts: dict[str, Any]) -> Iterator[None]:
    """Point ``cookiefile`` at a per-run copy of the cookie jar.

    yt-dlp rewrites ``cookiefile`` on exit (truncate then write), so
    parallel downloads sharing one cookies.txt clobber it and a
    concurrent reader hits a half-written file ("does not look like a
    Netscape format cookies file"). The copy keeps that write off the
    shared path; once yt-dlp is done, the cookies YouTube rotated during
    the run are merged back (:func:`merge_into`) so the shared jar stays
    signed in instead of going stale after a few hours.
    """

    shared = ydl_opts.get('cookiefile')
    if not shared or not os.path.isfile(shared):
        yield
        return
    fd, tmp = tempfile.mkstemp(prefix='cookies-', suffix='.txt')
    os.close(fd)
    before: dict[CookieKey, Cookie] = {}
    try:
        # Under the write lock: an in-place save (see _save_jar) must
        # not be copied half-written.
        with _WRITE_LOCK:
            shutil.copyfile(shared, tmp)
        before = load_jar(tmp)
        ydl_opts['cookiefile'] = tmp
        yield
    finally:
        ydl_opts['cookiefile'] = shared
        try:
            merge_into(shared, changed_cookies(before, load_jar(tmp)))
        except Exception:
            logger.opt(exception=True).debug('Cookie merge-back failed')
        with contextlib.suppress(OSError):
            os.remove(tmp)


def _home_dir() -> Path:
    return Path.home()


def _firefox_profile_has_cookies(root: Path) -> bool:
    if not root.is_dir():
        return False
    try:
        for child in root.iterdir():
            if not child.is_dir():
                continue
            if (child / 'cookies.sqlite').is_file():
                return True
    except OSError:
        return False
    return False


def detect_importable_browsers() -> list[str]:
    """Browsers whose cookie stores appear reachable on this host."""

    home = _home_dir()
    found: list[str] = []
    for name in SUPPORTED_BROWSERS:
        hints = _BROWSER_COOKIE_HINTS.get(name) or ()
        for hint in hints:
            candidate = home / hint
            if name == 'firefox':
                if _firefox_profile_has_cookies(candidate):
                    found.append(name)
                    break
            elif candidate.is_file():
                found.append(name)
                break
    return found


def browser_import_status() -> dict[str, Any]:
    browsers = detect_importable_browsers()
    return {
        'available': bool(browsers),
        'browsers': browsers,
    }


def import_cookies_from_browser(browser: str) -> bytes:
    """Extract a Netscape ``cookies.txt`` from a local browser profile.

    Raises :class:`InvalidCookiesFile` when the browser name is unknown or
    yt-dlp cannot read a usable jar (typical on Docker / headless hosts).
    """

    name = (browser or '').strip().lower()
    if name not in SUPPORTED_BROWSERS:
        raise InvalidCookiesFile(
            f'Unsupported browser {browser!r}. Choose one of: '
            + ', '.join(SUPPORTED_BROWSERS)
        )
    try:
        jar = extract_cookies_from_browser(name)
    except Exception as exc:
        logger.opt(exception=True).warning(
            'Browser cookie import failed for {}', name
        )
        raise InvalidCookiesFile(
            f'Could not read cookies from {name}. Sign in to YouTube in '
            f'that browser on this computer, then try again. '
            f'({exc})'
        ) from exc

    tmp_path: Optional[Path] = None
    try:
        fd, raw = tempfile.mkstemp(prefix='downtify-cookies-', suffix='.txt')
        os.close(fd)
        tmp_path = Path(raw)
        jar.save(str(tmp_path))
        content = tmp_path.read_bytes()
    except Exception as exc:
        raise InvalidCookiesFile(
            f'Could not export cookies from {name}: {exc}'
        ) from exc
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink()

    # Drop unrelated browser cookies; validate after filtering.
    return filter_netscape_cookies(content)


class CookiesStore:
    """The uploaded ``cookies.txt``, plus the env var that overrides it."""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        #: Last result of the keep-alive check
        #: (:mod:`downtify.cookie_refresh`), surfaced as ``health`` by
        #: :meth:`status`.
        self.health: dict[str, Any] = dict(UNKNOWN_HEALTH)

    @property
    def path(self) -> Path:
        return self._path

    @staticmethod
    def env_override() -> str:
        """``DOWNTIFY_COOKIES_FILE``, or ``''`` when unset."""
        return os.getenv(ENV_VAR, '').strip()

    def is_locked(self) -> bool:
        """Whether the env var owns cookie configuration."""
        return bool(self.env_override())

    def write_path(self) -> Path:
        """Where uploads / browser imports should be written."""

        env_path = self.env_override()
        if env_path:
            return Path(env_path)
        return self._path

    def is_replaceable(self) -> bool:
        """Whether the active cookie path can be overwritten from the UI."""

        target = self.write_path()
        try:
            if target.is_file():
                return os.access(target, os.W_OK)
            parent = target.parent
            if not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)
            return parent.is_dir() and os.access(parent, os.W_OK)
        except OSError:
            return False

    def active_path(self) -> Optional[Path]:
        """The cookie file yt-dlp should use, if any.

        The environment variable wins so an existing deployment's bind
        mount keeps working exactly as before.
        """
        env_path = self.env_override()
        if env_path:
            return Path(env_path)
        return self._path if self._path.is_file() else None

    def status(self) -> dict[str, Any]:
        """Shape consumed by ``GET /api/cookies`` and the settings UI."""
        from .youtube_signin import signin_status

        return {
            **self._file_status(),
            'health': dict(self.health),
            'browser_import': browser_import_status(),
            'youtube_signin': signin_status(),
        }

    def _file_status(self) -> dict[str, Any]:
        replaceable = self.is_replaceable()
        env_path = self.env_override()
        if env_path:
            path = Path(env_path)
            updated_at = None
            size = None
            if path.is_file():
                stat = path.stat()
                size = stat.st_size
                updated_at = datetime.fromtimestamp(
                    stat.st_mtime, tz=timezone.utc
                ).isoformat()
            return {
                'configured': path.is_file(),
                'source': 'env',
                'locked': True,
                'replaceable': replaceable,
                'path': env_path,
                'size': size,
                'updated_at': updated_at,
            }
        if self._path.is_file():
            stat = self._path.stat()
            return {
                'configured': True,
                'source': 'upload',
                'locked': False,
                'replaceable': replaceable,
                'path': str(self._path),
                'size': stat.st_size,
                'updated_at': datetime.fromtimestamp(
                    stat.st_mtime, tz=timezone.utc
                ).isoformat(),
            }
        return {
            'configured': False,
            'source': None,
            'locked': False,
            'replaceable': replaceable,
            'path': None,
            'size': None,
            'updated_at': None,
        }

    def save(self, content: bytes) -> list[str]:
        """Validate and persist *content*, replacing any previous file.

        When ``DOWNTIFY_COOKIES_FILE`` is set, writes to that path (if
        replaceable). Returns the non-fatal warnings from
        :func:`validate_cookies`.
        """

        warnings = validate_cookies(content)
        # Prefer a YouTube/Google-only jar even when the upload was a
        # full-browser export (common with cookie extensions).
        content = filter_netscape_cookies(content)
        target = self.write_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Write-then-replace so a failed write can't leave a truncated
        # jar behind that would break every subsequent download.
        tmp_path = target.with_name(f'{target.name}.tmp')
        tmp_path.write_bytes(content)
        # Session tokens: keep it out of reach of other users on the host.
        # Best-effort — filesystems without POSIX permissions (a Windows
        # bind mount, most notably) must not fail the upload itself.
        with contextlib.suppress(OSError):
            tmp_path.chmod(0o600)
        tmp_path.replace(target)
        self.health = dict(UNKNOWN_HEALTH)
        logger.info('Stored uploaded cookies file at {}', target)
        return warnings

    def delete(self) -> bool:
        """Remove the uploaded file. ``False`` when there was none.

        Env-locked jars are never deleted through this method — the
        deployment owns that path.
        """
        if self.is_locked():
            return False
        if not self._path.is_file():
            return False
        self._path.unlink()
        self.health = dict(UNKNOWN_HEALTH)
        logger.info('Removed uploaded cookies file at {}', self._path)
        return True
