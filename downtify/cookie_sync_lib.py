"""Helpers for the set-and-forget YouTube cookie sync agent.

The agent runs on a PC with a logged-in browser, extracts YouTube/Google
cookies, and uploads them to a Downtify server (typically Docker) so
admins never hand-export ``cookies.txt``.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from downtify.cookies import (
    SUPPORTED_BROWSERS,
    filter_netscape_cookies,
    import_cookies_from_browser,
)

# Cloudflare / WAF often block Python-urllib's default User-Agent.
_BROWSER_UA = (
    'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0'
)
_DEFAULT_HEADERS = {
    'User-Agent': _BROWSER_UA,
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'en-US,en;q=0.9',
}


class CookieSyncError(RuntimeError):
    """Plain-language failure for the sync CLI."""


def normalize_base_url(url: str) -> str:
    raw = (url or '').strip().rstrip('/')
    if not raw:
        raise CookieSyncError(
            'Downtify URL is required (e.g. https://downtify.example.com).'
        )
    parsed = urlparse(raw)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        raise CookieSyncError(
            f'Invalid Downtify URL {url!r}. Use http:// or https://…'
        )
    return raw


def _request_json(
    method: str,
    url: str,
    *,
    token: Optional[str] = None,
    body: Optional[dict[str, Any]] = None,
    timeout: float = 60,
) -> dict[str, Any]:
    data = None
    headers = dict(_DEFAULT_HEADERS)
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    if token:
        headers['Authorization'] = f'Bearer {token}'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return {}
            return json.loads(raw.decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raise CookieSyncError(_http_error_message(method, url, exc)) from exc
    except urllib.error.URLError as exc:
        raise CookieSyncError(
            f'Could not reach Downtify at {url}: {exc.reason}'
        ) from exc


def _http_error_message(
    method: str, url: str, exc: urllib.error.HTTPError
) -> str:
    body = ''
    try:
        raw = exc.read()
        body = raw.decode('utf-8', errors='replace')
    except Exception:
        body = ''
    detail = ''
    try:
        payload = json.loads(body) if body else {}
        detail = str(payload.get('detail') or payload or '')
    except Exception:
        detail = (exc.reason or str(exc) or '').strip()
    text = f'{method} {url} failed ({exc.code}): {detail or body[:200]}'
    lowered = (detail + body).lower()
    if exc.code in {403, 503} and (
        'browser' in lowered
        or 'cloudflare' in lowered
        or 'attention required' in lowered
        or 'cf-ray' in lowered
    ):
        text += (
            ' Your reverse proxy/WAF (often Cloudflare Bot Fight) is blocking '
            'this script. Allow the client, disable Bot Fight for /api/*, or '
            'run with --local-only and upload the jar via Settings → Replace.'
        )
    return text


def _request_bytes(
    method: str,
    url: str,
    *,
    token: str,
    body: bytes,
    content_type: str,
    timeout: float = 60,
) -> dict[str, Any]:
    headers = dict(_DEFAULT_HEADERS)
    headers['Authorization'] = f'Bearer {token}'
    headers['Content-Type'] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return {}
            return json.loads(raw.decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raise CookieSyncError(_http_error_message(method, url, exc)) from exc
    except urllib.error.URLError as exc:
        raise CookieSyncError(
            f'Could not reach Downtify at {url}: {exc.reason}'
        ) from exc


def login(base_url: str, username: str, password: str) -> str:
    """Return a session token for an admin account."""

    base = normalize_base_url(base_url)
    user = (username or '').strip()
    if not user or not password:
        raise CookieSyncError(
            'Admin username and password are required '
            '(DOWNTIFY_ADMIN_USER / DOWNTIFY_ADMIN_PASSWORD).'
        )
    payload = _request_json(
        'POST',
        urljoin(base + '/', 'api/auth/login'),
        body={'username': user, 'password': password},
    )
    token = str(payload.get('token') or '').strip()
    if not token:
        raise CookieSyncError(
            'Login succeeded but Downtify returned no session token.'
        )
    profile = payload.get('user') or {}
    if not profile.get('is_admin'):
        raise CookieSyncError(
            'That account is not an admin. Cookie sync requires an admin user.'
        )
    return token


def extract_browser_cookies(browser: str) -> bytes:
    """Netscape bytes for YouTube/Google cookies from a local browser."""

    name = (browser or '').strip().lower()
    if name not in SUPPORTED_BROWSERS:
        raise CookieSyncError(
            f'Unsupported browser {browser!r}. Choose one of: '
            + ', '.join(SUPPORTED_BROWSERS)
        )
    try:
        return import_cookies_from_browser(name)
    except Exception as exc:
        raise CookieSyncError(str(exc)) from exc


def upload_cookies(base_url: str, token: str, content: bytes) -> dict[str, Any]:
    """POST a Netscape jar to ``/api/cookies``."""

    base = normalize_base_url(base_url)
    filtered = filter_netscape_cookies(content)
    return _request_bytes(
        'POST',
        urljoin(base + '/', 'api/cookies'),
        token=token,
        body=filtered,
        content_type='text/plain',
    )


def sync_once(
    *,
    base_url: str,
    username: str,
    password: str,
    browser: str,
) -> dict[str, Any]:
    """Login, extract, upload — return the cookies status payload."""

    token = login(base_url, username, password)
    content = extract_browser_cookies(browser)
    return upload_cookies(base_url, token, content)
