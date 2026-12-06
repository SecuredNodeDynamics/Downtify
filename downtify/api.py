"""FastAPI router exposed by Downtify.

The endpoints intentionally mirror the surface that the previous
``spotdl``-powered backend exposed so the existing Vue frontend keeps
working without changes:

* ``GET  /api/version``
* ``GET  /api/songs/search``
* ``GET  /api/song/url`` and ``GET /api/url`` (alias)
* ``POST /api/download/url`` (optional JSON body: resolved Spotify row so
  ``track_number`` / ``album_track_total`` survive re-fetch by URL)
* ``POST /api/playlist/m3u``
* ``GET  /api/settings``
* ``POST /api/settings/update``
* ``GET  /api/cookies`` / ``POST`` / ``DELETE`` / ``POST /api/cookies/check``
* ``WS   /api/ws``
* ``GET  /api/check_update``
* ``POST /api/update``
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar
from urllib.parse import quote, urlencode

import requests
from fastapi import (
    APIRouter,
    Body,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse
from loguru import logger

from . import (
    __version__,
    artist_art,
    artist_image_options,
    artist_image_sources,
    audio_caps,
    cookie_refresh,
    m3u,
    metadata_repair,
    providers,
    spotify,
)
from .auth import (
    COOKIE_NAME,
    AuthDB,
    is_admin_api_path,
    is_public_api_path,
    token_from_request,
)
from .cookies import (
    MAX_COOKIES_BYTES,
    CookiesStore,
    InvalidCookiesFile,
    browser_import_status,
    import_cookies_from_browser,
)
from .cover_art import (
    clear_cover_cache,
    cover_response_for_file,
    peek_cover_response_for_file,
)
from .cover_art import resize_image_bytes as cover_art_resize
from .downloader import (
    Downloader,
    normalize_duplicate_match_mode,
    preview_audio_for_song,
)
from .duplicate_scan import delete_library_files, find_duplicate_groups
from .genres import GenreWarmupCancelled
from .history import DownloadHistoryDB
from .image_proxy import fetch_remote_image, is_allowed_image_url
from .library_identity import (
    LibraryIdentityDB,
    song_identity_ids,
    song_meta_keys,
)
from .library_index import (
    clear_fast_library_entry_cache,
    list_library_files_fast,
    media_in_library,
    media_item_key,
    notify_library_changed,
    warm_library_genres,
)
from .monitor import (
    DEFAULT_MONITOR_INTERVAL_MINUTES,
    MonitoredPlaylist,
    PlaylistMonitorDB,
    check_playlist,
)
from .versioning import parse_version

DEFAULT_SETTINGS: dict[str, Any] = {
    'audio_providers': ['youtube-music'],
    'lyrics_providers': ['lrclib'],
    'download_lyrics': True,
    'format': 'mp3',
    'bitrate': '320',
    'output': '{artists} - {title}.{output-ext}',
    'generate_m3u': True,
    'max_parallel_downloads': 1,
    'organize_by_artist': False,
    'organize_by_album': False,
    'duplicate_match_mode': 'album',
    'enhance_metadata': True,
    'download_artist_images': True,
    'server_media_location': '',
    'jellyfin_url': '',
    'jellyfin_api_key': '',
    'jellyfin_music_library': '',
    'enable_jellyfin_tools': True,
    'artist_folder_policy': 'artwork_available',
    'discogs_token': '',
    'monitor_artist_initial_search': True,
}

FAMILY_HIDDEN_SETTING_KEYS = (
    'jellyfin_url',
    'jellyfin_api_key',
    'jellyfin_music_library',
    'discogs_token',
)

DOWNLOAD_PROGRESS_MIN_INTERVAL = 0.25
DOWNLOAD_PROGRESS_MIN_DELTA = 1.0
MAX_PENDING_DOWNLOAD_JOBS = 2000

AUDIO_EXTENSIONS = {'.mp3', '.m4a', '.flac', '.ogg', '.wav', '.aac', '.opus'}
GITHUB_REPO = 'SecuredNodeDynamics/Downtify'
GITHUB_API_BASE = f'https://api.github.com/repos/{GITHUB_REPO}'
GITHUB_RELEASES_URL = f'https://github.com/{GITHUB_REPO}/releases'
_UPDATE_CACHE: dict[str, Any] = {}
_UPDATE_CACHE_AT = 0.0
_UPDATE_CACHE_TTL_SECONDS = 3600
_RELEASE_TAG_RE = re.compile(r'/releases/tag/([^/?#]+)/?$', re.I)
_SIMILAR_ARTISTS_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_SIMILAR_ARTISTS_CACHE_TTL_SECONDS = 86400


def _effective_lyrics_providers(settings: dict[str, Any]) -> list[str]:
    if not settings.get('download_lyrics', True):
        return []
    return [
        p
        for p in (settings.get('lyrics_providers') or [])
        if isinstance(p, str) and p
    ]


def _normalized_jellyfin_library_name(value: Any) -> str:
    normalized = unicodedata.normalize('NFKC', str(value or ''))
    normalized = ''.join(
        char
        for char in normalized
        if unicodedata.category(char) not in {'Cc', 'Cf'}
    )
    return re.sub(r'\s+', ' ', normalized).strip().casefold()


def _jellyfin_auth_headers(api_key: str) -> dict[str, str]:
    """Build Jellyfin request auth headers.

    Jellyfin 10.11+ can disable legacy ``X-Emby-Token`` /
    ``X-MediaBrowser-Token`` headers, and Jellyfin 12 removes them. Use the
    modern ``Authorization: MediaBrowser …`` scheme so freshly created API
    keys authenticate instead of returning a misleading 401.
    """
    token = str(api_key or '').strip()
    # Values in the MediaBrowser scheme are URL-encoded and quoted.
    fields = {
        'Client': 'Downtify',
        'Device': 'Server',
        'DeviceId': 'downtify-server',
        'Version': str(__version__),
        'Token': token,
    }
    scheme = ', '.join(
        f'{key}="{quote(value, safe="")}"' for key, value in fields.items()
    )
    return {'Authorization': f'MediaBrowser {scheme}'}


def _jellyfin_base_url(value: str) -> str:
    url = value.rstrip('/')
    if url and not url.startswith(('http://', 'https://')):
        url = 'http://' + url
    return url


def _configured_jellyfin() -> tuple[str, dict[str, str]]:
    jellyfin_url = str(state.settings.get('jellyfin_url') or '').strip()
    jellyfin_api_key = str(
        state.settings.get('jellyfin_api_key') or ''
    ).strip()
    if not jellyfin_url or not jellyfin_api_key:
        raise HTTPException(
            status_code=400,
            detail='Jellyfin URL and API key are required',
        )
    return _jellyfin_base_url(jellyfin_url), _jellyfin_auth_headers(
        jellyfin_api_key
    )


def _matching_jellyfin_library(
    url: str,
    headers: dict[str, str],
) -> dict[str, Any] | None:
    configured = _normalized_jellyfin_library_name(
        state.settings.get('jellyfin_music_library')
    )
    libraries: list[dict[str, Any]] = []

    try:
        response = requests.get(
            f'{url}/Library/VirtualFolders',
            headers=headers,
            timeout=10,
        )
        response.raise_for_status()
        libraries = _libraries_from_virtual_folders(response.json())
    except Exception:
        logger.opt(exception=True).warning(
            'Could not fetch Jellyfin virtual folders for matching'
        )

    if not libraries:
        response = requests.get(
            f'{url}/Items',
            headers=headers,
            params={'Recursive': False},
            timeout=10,
        )
        response.raise_for_status()
        libraries = _libraries_from_items(response.json())

    if configured:
        for library in libraries:
            names = {
                _normalized_jellyfin_library_name(library.get('name')),
                _normalized_jellyfin_library_name(library.get('id')),
            }
            if configured in names:
                return library
    return libraries[0] if libraries else None


def _dedupe_jellyfin_libraries(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    libraries = []
    seen_names = set()
    for library in candidates:
        name_key = _normalized_jellyfin_library_name(library.get('name'))
        if not name_key or name_key in seen_names:
            if name_key:
                logger.info(
                    'Skipping duplicate Jellyfin library candidate: '
                    f'{library.get("name")} (id: {library.get("id")})'
                )
            continue
        seen_names.add(name_key)
        libraries.append(library)
    return libraries


def _prefer_music_libraries(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    music = [
        library
        for library in candidates
        if str(library.get('collection_type') or '').casefold() == 'music'
    ]
    return music or candidates


def _jellyfin_virtual_playlist_view(name: Any) -> bool:
    normalized = _normalized_jellyfin_library_name(name)
    if not normalized:
        return False
    if normalized in {'music playlists', 'playlists'}:
        return True
    return normalized.endswith(' playlists')


def _filter_selectable_jellyfin_libraries(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    filtered = [
        library
        for library in candidates
        if not _jellyfin_virtual_playlist_view(library.get('name'))
    ]
    located_music = [
        library
        for library in filtered
        if str(library.get('collection_type') or '').casefold() == 'music'
        and library.get('locations')
    ]
    if not located_music:
        return filtered

    located_names = {
        _normalized_jellyfin_library_name(library.get('name'))
        for library in located_music
    }
    trimmed: list[dict[str, Any]] = []
    for library in filtered:
        if (
            str(library.get('collection_type') or '').casefold() == 'music'
            and not library.get('locations')
            and _normalized_jellyfin_library_name(library.get('name'))
            in located_names
        ):
            logger.info(
                'Skipping Jellyfin music view without locations: '
                f'{library.get("name")} (id: {library.get("id")})'
            )
            continue
        trimmed.append(library)
    return trimmed


def _libraries_from_virtual_folders(data: Any) -> list[dict[str, Any]]:
    items = data if isinstance(data, list) else data.get('Items', [])
    candidates = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get('Name') or '')
        if _jellyfin_virtual_playlist_view(name):
            logger.info(f'Skipping Jellyfin playlist view: {name}')
            continue
        item_id = item.get('ItemId') or item.get('Id') or name
        collection_type = (
            item.get('CollectionType') or item.get('collectionType') or ''
        )
        locations = item.get('Locations') or []
        if not isinstance(locations, list):
            locations = []
        logger.info(
            f'Virtual folder: {name} - CollectionType: {collection_type} '
            f'- ItemId: {item_id}'
        )
        candidates.append({
            'id': item_id,
            'name': name,
            'type': 'VirtualFolder',
            'collection_type': collection_type,
            'locations': locations,
        })
    return _dedupe_jellyfin_libraries(
        _filter_selectable_jellyfin_libraries(
            _prefer_music_libraries(candidates)
        )
    )


def _libraries_from_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = []
    seen_ids = set()

    for item in data.get('Items', []):
        name = str(item.get('Name') or '')
        item_id = item.get('Id')
        item_type = item.get('Type', '')
        is_folder = item.get('IsFolder', False)

        logger.info(f'Item: {name} - Type: {item_type}, IsFolder: {is_folder}')

        is_library_folder = is_folder and item_type in {
            'Folder',
            'CollectionFolder',
        }
        if is_library_folder and item_id not in seen_ids:
            seen_ids.add(item_id)
            locations = item.get('Path') or item.get('Locations') or []
            if isinstance(locations, str):
                locations = [locations]
            elif not isinstance(locations, list):
                locations = []
            candidates.append({
                'id': item_id,
                'name': name,
                'type': item_type,
                'collection_type': item.get('CollectionType', ''),
                'locations': locations,
            })

    return _dedupe_jellyfin_libraries(
        _filter_selectable_jellyfin_libraries(
            _prefer_music_libraries(candidates)
        )
    )


class ConnectionManager:
    """Tracks the active WebSocket clients keyed by ``client_id``."""

    def __init__(self) -> None:
        self._clients: dict[str, WebSocket] = {}

    async def connect(self, client_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._clients[client_id] = ws

    def disconnect(self, client_id: str) -> None:
        self._clients.pop(client_id, None)

    async def send(self, client_id: str, message: dict[str, Any]) -> None:
        ws = self._clients.get(client_id)
        if ws is None:
            return
        try:
            await ws.send_text(json.dumps(message))
        except Exception:
            self._clients.pop(client_id, None)

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead: list[str] = []
        for client_id, ws in list(self._clients.items()):
            try:
                await ws.send_text(json.dumps(message))
            except Exception:
                dead.append(client_id)
        for client_id in dead:
            self._clients.pop(client_id, None)


class AppState:
    version: str = '0.0.0'
    downloader: Optional[Downloader] = None
    default_download_dir: Path = Path('/downloads')
    connections: ConnectionManager = ConnectionManager()
    settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
    settings_path: Optional[Path] = None
    loop: Optional[asyncio.AbstractEventLoop] = None
    monitor_db: Optional[PlaylistMonitorDB] = None
    auth_db: Optional[AuthDB] = None
    history_db: Optional[DownloadHistoryDB] = None
    identity_db: Optional[LibraryIdentityDB] = None
    cookies_store: Optional[CookiesStore] = None
    history_reconcile_at: float = 0.0
    download_jobs: dict[str, dict[str, Any]] = {}
    active_download_keys: set[str] = set()
    active_download_keys_lock: threading.Lock = threading.Lock()
    download_semaphore: Optional[asyncio.Semaphore] = None
    # Dedicated pool so yt-dlp / MusicBrainz work cannot starve FastAPI's
    # default executor (Health, Settings, and page loads share that pool).
    download_executor: Optional[ThreadPoolExecutor] = None
    # Separate pool for library walks, cover decode, and metadata scans so
    # those jobs cannot starve short API work or audio FileResponses.
    io_executor: Optional[ThreadPoolExecutor] = None
    # Cap concurrent cover generation (cache misses) so Library scroll cannot
    # monopolize the IO pool while the player starts a track.
    cover_semaphore: Optional[asyncio.Semaphore] = None
    metadata_scan: dict[str, Any] = {
        'status': 'idle',
        'limit': 100,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': 0,
        'items': [],
        'clean': [],
        'completed': [],
        'error': '',
        'errors': [],
        'next_offset': 0,
        'complete': False,
    }
    metadata_scan_task: Optional[asyncio.Task] = None
    artist_image_scan: dict[str, Any] = {
        'status': 'idle',
        'limit': 50,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': 0,
        'items': [],
        'clean': [],
        'failed': [],
        'completed': [],
        'error': '',
        'next_offset': 0,
        'complete': False,
    }
    artist_image_scan_task: Optional[asyncio.Task] = None
    album_image_scan: dict[str, Any] = {
        'status': 'idle',
        'limit': 50,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': 0,
        'items': [],
        'clean': [],
        'completed': [],
        'error': '',
        'errors': [],
        'next_offset': 0,
        'complete': False,
    }
    album_image_scan_task: Optional[asyncio.Task] = None
    artist_tag_scan: dict[str, Any] = {
        'status': 'idle',
        'limit': 100,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': 0,
        'items': [],
        'clean': [],
        'completed': [],
        'error': '',
        'errors': [],
        'next_offset': 0,
        'complete': False,
    }
    artist_tag_scan_task: Optional[asyncio.Task] = None
    duplicate_scan: dict[str, Any] = {
        'status': 'idle',
        'phase': '',
        'scanned': 0,
        'total': 0,
        'groups': [],
        'duplicate_tracks': 0,
        'match_mode': 'album',
        'error': '',
    }
    duplicate_scan_task: Optional[asyncio.Task] = None
    duplicate_scan_lock: threading.Lock = threading.Lock()
    duplicate_scan_deleted: set[str] = set()
    genre_warmup: dict[str, Any] = {
        'status': 'idle',
        'phase': '',
        'current': 0,
        'total': 0,
        'albums_warmed': 0,
        'tagged_tracks': 0,
        'total_tracks': 0,
        'started_at': '',
        'updated_at': '',
        'error': '',
    }
    genre_warmup_task: Optional[asyncio.Task] = None
    genre_warmup_debounce_task: Optional[asyncio.Task] = None
    genre_warmup_cancel: Optional[threading.Event] = None
    genre_warmup_needs_flush: bool = False
    genre_warmup_rerun: bool = False
    library_files_cache: dict[str, Any] = {
        'root': '',
        'items': [],
        'size_bytes': 0,
        'built_at': 0.0,
        'building': False,
    }
    library_files_dirty: bool = False
    library_files_refresh_future: Any = None
    library_genre_refresh_at: float = 0.0
    library_stats_cache: dict[str, Any] = {
        'root': '',
        'stats': None,
        'built_at': 0.0,
    }
    health_cache: dict[str, Any] = {
        'payload': None,
        'built_at': 0.0,
        'key': None,
    }
    _health_rebuild_lock: threading.Lock = threading.Lock()
    local_artist_inventory_cache: dict[str, Any] = {
        'root': '',
        'data': None,
        'built_at': 0.0,
    }
    repair_log: list[dict[str, Any]] = []


state = AppState()
router = APIRouter()
_auth_user_var: contextvars.ContextVar[Optional[dict[str, Any]]] = (
    contextvars.ContextVar('downtify_auth_user', default=None)
)

_T = TypeVar('_T')


async def run_in_io(func: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
    """Run blocking IO/CPU work on the dedicated IO executor.

    Falls back to ``asyncio.to_thread`` when the executor is not ready yet
    (tests / early startup).
    """

    call: Callable[[], _T]
    if args or kwargs:
        call = partial(func, *args, **kwargs)
    else:
        call = func  # type: ignore[assignment]
    executor = state.io_executor
    if executor is None:
        return await asyncio.to_thread(call)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(executor, call)


async def cover_response_async(
    root: Path, file: str, size: int = 0
) -> Response:
    """Serve a cover with cache-first + limited concurrent decode."""

    cached = peek_cover_response_for_file(root, file, size)
    if cached is not None:
        return cached

    sem = state.cover_semaphore
    if sem is None:
        return await run_in_io(cover_response_for_file, root, file, size)

    async with sem:
        cached = peek_cover_response_for_file(root, file, size)
        if cached is not None:
            return cached
        return await run_in_io(cover_response_for_file, root, file, size)


def _request_token(request: Request) -> str:
    return token_from_request(dict(request.headers), request.cookies)


def _forwarded_https(request: Request) -> bool:
    proto = request.headers.get('x-forwarded-proto', '').split(',')[0].strip()
    return request.url.scheme == 'https' or proto.lower() == 'https'


def _set_session_cookie(
    response: Response, request: Request, token: str
) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=60 * 60 * 24 * 30,
        httponly=True,
        samesite='lax',
        secure=_forwarded_https(request),
        path='/',
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path='/')


def _current_user(request: Optional[Request]) -> Optional[dict[str, Any]]:
    if request is not None:
        user = getattr(request.state, 'user', None)
        if isinstance(user, dict):
            return user
    user = _auth_user_var.get()
    return user if isinstance(user, dict) else None


def _require_user(request: Request) -> dict[str, Any]:
    user = _current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail='Not authenticated')
    return user


def _require_admin(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    if not user.get('is_admin'):
        raise HTTPException(status_code=403, detail='Admin only')
    return user


def _settings_for_request(request: Optional[Request] = None) -> dict[str, Any]:
    settings = dict(state.settings)
    db = state.auth_db
    if db is None or not db.has_users():
        return settings
    user = _current_user(request)
    if user and user.get('is_admin'):
        return settings
    for key in FAMILY_HIDDEN_SETTING_KEYS:
        if key in settings:
            settings[key] = ''
    settings['enable_jellyfin_tools'] = False
    return settings


def _monitor_user_id(request: Optional[Request] = None) -> int:
    user = _current_user(request)
    if user:
        return int(user['id'])
    return 0


def _auth_status_payload(
    request: Optional[Request] = None,
) -> dict[str, Any]:
    db = state.auth_db
    has_users = bool(db and db.has_users())
    user = _current_user(request)
    token = _request_token(request) if request is not None else ''
    if has_users and user is None and db is not None and token:
        user = db.user_for_token(token)
        if request is not None:
            request.state.user = user
    profiles = db.list_profiles() if db is not None and has_users else []
    return {
        'auth_required': has_users,
        'setup_required': not has_users,
        'authenticated': user is not None,
        'user': user,
        'profiles': profiles,
    }


async def enforce_auth_middleware(request: Request, call_next):
    user: Optional[dict[str, Any]] = None
    if request.method != 'OPTIONS' and request.url.path.startswith('/api/'):
        db = state.auth_db
        token = _request_token(request)
        if db is not None and token:
            # Prefer the in-memory session cache so Library/API polling does not
            # schedule a thread-pool task for every request.
            cached_user = db.peek_cached_user(token)
            if cached_user is AuthDB.CACHE_MISS:
                user = await asyncio.to_thread(db.user_for_token, token)
            else:
                user = cached_user
        has_users: Optional[bool] = None
        if db is not None:
            has_users = db.peek_has_users()
            if has_users is None:
                has_users = await asyncio.to_thread(db.has_users)
        if (
            not is_public_api_path(request.url.path)
            and db is not None
            and has_users
            and user is None
        ):
            return JSONResponse(
                {'detail': 'Not authenticated'}, status_code=401
            )
        if (
            is_admin_api_path(request.url.path)
            and db is not None
            and has_users
            and not (user and user.get('is_admin'))
        ):
            return JSONResponse({'detail': 'Admin only'}, status_code=403)
    request.state.user = user
    user_token = _auth_user_var.set(user)
    try:
        return await call_next(request)
    finally:
        _auth_user_var.reset(user_token)


def _issue_session(
    response: Response, request: Request, user: dict[str, Any]
) -> dict[str, Any]:
    if state.auth_db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    token = state.auth_db.create_session(int(user['id']))
    _set_session_cookie(response, request, token)
    request.state.user = user
    return {
        'token': token,
        'user': user,
        'auth_required': True,
        'setup_required': False,
        'authenticated': True,
        'profiles': state.auth_db.list_profiles(),
    }


def _monitor_sync_item(playlist: MonitoredPlaylist) -> dict[str, Any]:
    return {
        'spotify_id': playlist.spotify_id,
        'name': playlist.name,
        'url': playlist.url,
        'kind': playlist.kind,
        'interval_minutes': playlist.interval_minutes,
        'enabled': playlist.enabled,
        'image_url': playlist.image_url,
    }


def _profile_bundle(user: dict[str, Any]) -> dict[str, Any]:
    monitors: list[dict[str, Any]] = []
    if state.monitor_db is not None:
        monitors = [
            _monitor_sync_item(item)
            for item in state.monitor_db.list_playlists(int(user['id']))
        ]
    return {
        'profile_key': str(user.get('profile_key') or ''),
        'username': user['username'],
        'display_name': user.get('display_name') or user['username'],
        'monitors': monitors,
        'groups': [],
    }


def _history_item_for_ws(history_id: Optional[int]) -> dict[str, Any]:
    if history_id is None or state.history_db is None:
        return {}
    item = state.history_db.get(history_id)
    return {'history_item': item} if item is not None else {}


async def _broadcast_history_changed(history_id: Optional[int] = None) -> None:
    payload: dict[str, Any] = {'event': 'history_changed'}
    payload.update(_history_item_for_ws(history_id))
    await state.connections.broadcast(payload)


def _reconcile_download_history_sync(
    interrupt_after: timedelta = timedelta(hours=1),
) -> dict[str, int]:
    if state.downloader is None or state.history_db is None:
        return {'done': 0, 'skipped': 0, 'interrupted': 0}
    stem_index = state.downloader.build_audio_stem_index()
    return state.history_db.reconcile_in_progress(
        resolve_filename=lambda song: state.downloader.duplicate_filename_for(
            song, stem_index=stem_index
        ),
        interrupt_after=interrupt_after,
    )


async def _maybe_reconcile_download_history(
    interrupt_after: timedelta = timedelta(hours=1),
) -> dict[str, int]:
    now = time.monotonic()
    if now - state.history_reconcile_at < 60:
        return {'done': 0, 'skipped': 0, 'interrupted': 0}
    state.history_reconcile_at = now
    stats = await asyncio.to_thread(
        _reconcile_download_history_sync, interrupt_after
    )
    if any(stats.values()):
        await _broadcast_history_changed(None)
    return stats


async def reconcile_history_on_startup() -> None:
    await asyncio.sleep(2)
    stats = await asyncio.to_thread(_reconcile_download_history_sync)
    if any(stats.values()):
        await _broadcast_history_changed(None)
        logger.info('Reconciled download history on startup: {}', stats)


def _drop_queue_job(song_id: str) -> None:
    state.download_jobs.pop(song_id, None)


def _load_settings(path: Path) -> dict[str, Any]:
    """Load saved settings from *path*, merging with DEFAULT_SETTINGS as base."""
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(saved, dict):
            merged = dict(DEFAULT_SETTINGS)
            for k, v in saved.items():
                if k in DEFAULT_SETTINGS:
                    merged[k] = v
            merged['duplicate_match_mode'] = normalize_duplicate_match_mode(
                merged.get('duplicate_match_mode')
            )
            return merged
    except Exception:
        pass
    return dict(DEFAULT_SETTINGS)


def _save_settings(path: Path, settings: dict[str, Any]) -> None:
    try:
        path.write_text(json.dumps(settings, indent=2), encoding='utf-8')
    except Exception as exc:
        logger.warning('Could not persist settings: {}', exc)


def _server_media_location() -> str:
    return str(state.settings.get('server_media_location') or '').strip()


def _compose_host_media_location() -> str:
    return os.getenv('DOWNTIFY_MEDIA_SAVE_LOCATION', '').strip()


def _path_within_root(path: Path, root: Path) -> Optional[Path]:
    try:
        return path.relative_to(root)
    except ValueError:
        return None


def _container_media_path_for(saved: str, container_root: Path) -> Path:
    requested = Path(saved).expanduser()
    if requested.exists():
        return requested

    roots = [
        _compose_host_media_location(),
        _mount_source_for(container_root),
    ]
    for root_value in roots:
        if not root_value:
            continue
        root = Path(root_value).expanduser()
        relative = _path_within_root(requested, root)
        if relative is not None:
            return container_root / relative

    return requested


def _embedded_runtime() -> bool:
    return os.getenv('DOWNTIFY_EMBEDDED', '').strip().lower() in {
        '1',
        'true',
        'yes',
    }


def _usable_embedded_media_path(saved: str) -> bool:
    """Reject leftover Docker/NAS paths that are not on this Android device."""

    path = Path(saved).expanduser()
    try:
        if path.is_dir():
            return True
    except OSError:
        return False
    return False


def _persist_active_download_dir(target: Path) -> None:
    data_dir = os.getenv('DATABASE_DIR', '').strip()
    if not data_dir:
        return
    marker = Path(data_dir) / 'active_download_dir.txt'
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(target.resolve()), encoding='utf-8')
    except OSError:
        pass


def _effective_download_dir(fallback: Path | str | None = None) -> Path:
    saved = _server_media_location()
    if (
        saved
        and _embedded_runtime()
        and not _usable_embedded_media_path(saved)
    ):
        saved = ''
    if saved:
        container_root = state.default_download_dir
        return _container_media_path_for(saved, container_root)
    if fallback is not None:
        return Path(fallback)
    container_root = state.default_download_dir
    return container_root


def apply_download_dir_after_startup() -> None:
    try:
        _apply_download_dir_from_settings()
    except Exception:
        logger.opt(exception=True).warning(
            'Could not apply download directory after startup'
        )


def _apply_download_dir_from_settings() -> Path:
    target = _effective_download_dir(
        state.downloader.download_dir
        if state.downloader
        else state.default_download_dir
    )
    target.mkdir(parents=True, exist_ok=True)
    if state.downloader is not None:
        state.downloader.download_dir = target
    _persist_active_download_dir(target)
    return target


def _active_download_dir() -> Path:
    """Return the active media root without re-probing mounts on every request.

    Settings changes and startup still call ``_apply_download_dir_from_settings``
    (mkdir / marker write). Hot paths like ``/downloads`` and ``/cover`` must
    not ``exists()``/``is_dir()`` a dead NAS path on each hit.
    """

    try:
        if state.downloader is not None and state.downloader.download_dir:
            return Path(state.downloader.download_dir)
        if state.default_download_dir:
            return Path(state.default_download_dir)
        return _apply_download_dir_from_settings()
    except Exception as exc:
        logger.warning('Could not prepare download directory: {}', exc)
        raise HTTPException(
            status_code=400,
            detail=f'Could not access server media location: {exc}',
        ) from exc


def _download_playlist_subdir(playlist_name: str) -> Optional[str]:
    subdir = m3u.sanitize_playlist_name(playlist_name)
    if not subdir:
        return None
    download_root_name = _active_download_dir().name
    if subdir.casefold() == download_root_name.casefold():
        logger.info(
            'Skipping redundant playlist subfolder {!r} because the active '
            'download root is already named {!r}',
            subdir,
            download_root_name,
        )
        return None
    return subdir


def _directory_summary(
    path: Path,
    external_path: Optional[str] = None,
) -> dict[str, Any]:
    exists = path.exists()
    file_count = 0
    audio_count = 0
    total_bytes = 0
    if exists:
        try:
            for item in path.rglob('*'):
                if not item.is_file():
                    continue
                file_count += 1
                try:
                    total_bytes += item.stat().st_size
                except OSError:
                    pass
                if item.suffix.lower() in AUDIO_EXTENSIONS:
                    audio_count += 1
        except Exception:
            pass

    try:
        usage = shutil.disk_usage(path if exists else path.parent)
        disk = {
            'total_bytes': usage.total,
            'used_bytes': usage.used,
            'free_bytes': usage.free,
            'percent_used': round((usage.used / usage.total) * 100, 1)
            if usage.total
            else 0,
        }
    except Exception:
        disk = {
            'total_bytes': 0,
            'used_bytes': 0,
            'free_bytes': 0,
            'percent_used': 0,
        }

    return {
        'path': str(path),
        'external_path': external_path,
        'exists': exists,
        'file_count': file_count,
        'audio_count': audio_count,
        'size_bytes': total_bytes,
        'disk': disk,
    }


def _decode_mountinfo_path(value: str) -> str:
    return (
        value
        .replace('\\040', ' ')
        .replace('\\011', '\t')
        .replace('\\012', '\n')
        .replace('\\134', '\\')
    )


def _mount_source_for(
    path: Path,
    mountinfo_path: Path = Path('/proc/self/mountinfo'),
) -> Optional[str]:
    target = str(path.resolve())
    try:
        lines = mountinfo_path.read_text(encoding='utf-8').splitlines()
    except Exception:
        return None

    best: Optional[str] = None
    best_len = -1
    for line in lines:
        fields = line.split()
        if len(fields) < 5:
            continue
        mount_point = _decode_mountinfo_path(fields[4])
        if mount_point != target:
            continue
        root = _decode_mountinfo_path(fields[3])
        if root in {'/', target}:
            continue
        if len(mount_point) > best_len:
            best = root
            best_len = len(mount_point)
    return best


def _external_download_path(download_dir: Path) -> Optional[str]:
    saved = _server_media_location()
    if saved:
        return saved
    configured = _compose_host_media_location()
    if configured:
        return configured
    return _mount_source_for(download_dir)


def _download_directory_summary(
    download_dir: Path,
    *,
    allow_walk: bool = True,
) -> dict[str, Any]:
    external_path = _external_download_path(download_dir)
    storage_dir = download_dir
    files_cache = state.library_files_cache
    try:
        root_key = str(storage_dir.resolve())
    except OSError:
        root_key = ''
    if (
        files_cache.get('root') == root_key
        and files_cache.get('items') is not None
    ):
        # Size comes from the warm library cache (per-item size_bytes or a
        # precomputed total). Health passes allow_walk=False so we never fall
        # back to an expensive recursive walk here.
        summary = _directory_summary_from_library_items(
            storage_dir,
            list(files_cache['items']),
            external_path=external_path,
            include_size=True,
            allow_walk=allow_walk,
        )
        cached_size = files_cache.get('size_bytes')
        if cached_size is not None:
            try:
                summary['size_bytes'] = max(0, int(cached_size))
            except (TypeError, ValueError):
                pass
    else:
        # Health must stay responsive even when a mounted library is slow or
        # unavailable.  A full recursive walk belongs to an explicit library
        # scan, not an HTTP status request.
        summary = (
            _directory_summary(storage_dir, external_path=external_path)
            if allow_walk
            else _directory_summary_from_library_items(
                storage_dir,
                [],
                external_path=external_path,
                include_size=False,
                allow_walk=False,
            )
        )
    summary['container_path'] = str(download_dir)
    summary['storage_path'] = str(storage_dir)
    summary['storage_path_matches_display'] = (
        external_path is None or str(storage_dir) == external_path
    )
    return summary


def _library_items_size_bytes(root: Path, items: list[dict[str, Any]]) -> int:
    total = 0
    for item in items:
        stored = item.get('size_bytes')
        if stored not in {None, ''}:
            try:
                total += max(0, int(stored))
                continue
            except (TypeError, ValueError):
                pass
        relative = str(item.get('file') or '').strip()
        if not relative:
            continue
        try:
            total += (root / relative).stat().st_size
        except OSError:
            continue
    return total


def _directory_summary_from_library_items(
    path: Path,
    items: list[dict[str, Any]],
    external_path: Optional[str] = None,
    *,
    include_size: bool = True,
    allow_walk: bool = True,
) -> dict[str, Any]:
    exists = path.exists()
    try:
        usage = shutil.disk_usage(path if exists else path.parent)
        disk = {
            'total_bytes': usage.total,
            'used_bytes': usage.used,
            'free_bytes': usage.free,
            'percent_used': round((usage.used / usage.total) * 100, 1)
            if usage.total
            else 0,
        }
    except Exception:
        disk = {
            'total_bytes': 0,
            'used_bytes': 0,
            'free_bytes': 0,
            'percent_used': 0,
        }
    audio_count = len(items)
    size_bytes = _library_items_size_bytes(path, items) if include_size else 0
    if (
        include_size
        and allow_walk
        and size_bytes <= 0
        and audio_count > 0
        and exists
    ):
        walked = _directory_summary(path, external_path=external_path)
        size_bytes = int(walked.get('size_bytes') or 0)
    return {
        'path': str(path),
        'external_path': external_path,
        'exists': exists,
        'file_count': audio_count,
        'audio_count': audio_count,
        'size_bytes': size_bytes,
        'disk': disk,
    }


def _yt_dlp_tool_info() -> dict[str, Any]:
    # Imported lazily so the health check doesn't force yt-dlp's heavy import
    # at startup (notably slow on the embedded Android build).
    try:
        import yt_dlp

        return {
            'available': True,
            'path': None,
            'version': getattr(yt_dlp.version, '__version__', None),
        }
    except Exception:
        return {'available': False, 'path': None, 'version': None}


def _command_version(command: str, args: list[str]) -> dict[str, Any]:
    path = shutil.which(command)
    if not path:
        return {'available': False, 'path': None, 'version': None}
    return _tool_version(path, args)


def _tool_version(path: str, args: list[str]) -> dict[str, Any]:
    try:
        result = subprocess.run(
            [path, *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        output = (result.stdout or result.stderr or '').splitlines()
        version = output[0].strip() if output else None
    except Exception:
        version = None
    return {'available': True, 'path': path, 'version': version}


def _ffmpeg_tool_info() -> dict[str, Any]:
    path = audio_caps.ffmpeg_binary()
    if not path:
        return {'available': False, 'path': None, 'version': None}
    return _tool_version(path, ['-version'])


def _active_download_dir_or_default() -> Path:
    try:
        if state.downloader is not None:
            return _active_download_dir()
    except Exception as exc:
        logger.warning('Using fallback download directory: {}', exc)
        if state.downloader is not None:
            try:
                return Path(state.downloader.download_dir)
            except Exception:
                pass
    return state.default_download_dir


def _queue_summary() -> dict[str, Any]:
    queue_counts: dict[str, int] = {}
    for job in state.download_jobs.values():
        status = str(job.get('status') or 'unknown')
        queue_counts[status] = queue_counts.get(status, 0) + 1
    active_queue_total = sum(
        count
        for status, count in queue_counts.items()
        if status in {'queued', 'downloading'}
    )
    return {
        'total': active_queue_total,
        'all_total': len(state.download_jobs),
        'counts': queue_counts,
    }


def _library_stats_for_items(items: list[dict[str, Any]]) -> dict[str, Any]:
    artists: set[str] = set()
    albums: set[tuple[str, str]] = set()
    genres: set[str] = set()
    for item in items:
        for artist in item.get('artists') or [item.get('artist')]:
            name = str(artist or '').strip()
            if name:
                artists.add(name.casefold())
        album = str(item.get('album') or '').strip()
        album_artist = str(item.get('artist') or '').strip()
        if album:
            albums.add((album_artist.casefold(), album.casefold()))
        genre = str(
            item.get('browse_genre') or item.get('genre') or ''
        ).strip()
        if genre:
            genres.add(genre.casefold())
    return {
        'tracks': len(items),
        'artists': len(artists),
        'albums': len(albums),
        'genres': len(genres),
    }


def _library_stats(download_dir: Path) -> dict[str, Any]:
    root_key = str(download_dir.resolve())
    cache = state.library_stats_cache
    if cache.get('root') == root_key and cache.get('stats') is not None:
        return dict(cache['stats'])

    files_cache = state.library_files_cache
    if files_cache.get('root') == root_key and files_cache.get('items'):
        stats = _library_stats_for_items(list(files_cache['items']))
    # Do not make navigation or the dashboard wait for a mounted library
    # to be enumerated. The background cache builder will populate these
    # counts and notify connected clients when it has finished.
    elif state.loop is not None:
        schedule_library_files_cache_refresh(force=True)
        stats = _library_stats_for_items([])
    else:
        # Keep direct calls (including command-line/test use) useful when
        # the application's event loop has not started yet.
        stats = _library_stats_for_items(
            list_library_files_fast(download_dir)
        )

    state.library_stats_cache = {
        'root': root_key,
        'stats': stats,
        'built_at': time.monotonic(),
    }
    return dict(stats)


def _build_health_payload() -> dict[str, Any]:
    download_dir = _active_download_dir_or_default()
    database_dir = (
        state.settings_path.parent
        if state.settings_path is not None
        else Path('/data')
    )
    history = state.history_db.list(limit=5) if state.history_db else []
    completed_24h = (
        state.history_db.count_completed_since(
            datetime.now(timezone.utc) - timedelta(hours=24)
        )
        if state.history_db
        else 0
    )
    queue = _queue_summary()

    failed_recent = sum(1 for item in history if item.get('status') == 'error')

    return {
        'status': 'ok' if failed_recent == 0 else 'attention',
        'version': state.version,
        'python': sys.version.split()[0],
        'tools': {
            'ffmpeg': _ffmpeg_tool_info(),
            'yt_dlp': _yt_dlp_tool_info(),
        },
        'downloads': _download_directory_summary(
            download_dir,
            allow_walk=False,
        ),
        'data': _directory_summary(database_dir),
        'settings': {
            'format': state.settings.get('format'),
            'bitrate': state.settings.get('bitrate'),
            'max_parallel_downloads': state.settings.get(
                'max_parallel_downloads'
            ),
            'generate_m3u': state.settings.get('generate_m3u'),
            'download_lyrics': state.settings.get('download_lyrics'),
            'organize_by_artist': state.settings.get('organize_by_artist'),
            'organize_by_album': state.settings.get('organize_by_album'),
            'duplicate_match_mode': state.settings.get(
                'duplicate_match_mode'
            ),
            'enhance_metadata': state.settings.get('enhance_metadata'),
        },
        'queue': queue,
        'history': {
            'recent': history,
            'recent_failures': failed_recent,
            'completed_24h': completed_24h,
        },
    }


def _health_cache_key() -> tuple[str, ...]:
    download_dir = _active_download_dir_or_default()
    database_dir = (
        state.settings_path.parent
        if state.settings_path is not None
        else Path('/data')
    )
    return (
        str(download_dir),
        str(database_dir),
        state.version,
        _server_media_location(),
        _compose_host_media_location(),
    )


def _store_health_payload(payload: dict[str, Any], key: tuple[str, ...]) -> None:
    state.health_cache = {
        'payload': payload,
        'built_at': time.monotonic(),
        'key': key,
    }


def _schedule_health_rebuild(key: tuple[str, ...]) -> None:
    """Refresh health off the request path so page loads never wait on it."""

    if not state._health_rebuild_lock.acquire(blocking=False):
        return

    def _rebuild() -> None:
        try:
            payload = _build_health_payload()
            _store_health_payload(payload, key)
        except Exception:
            logger.opt(exception=True).warning('Health cache rebuild failed')
        finally:
            state._health_rebuild_lock.release()

    threading.Thread(
        target=_rebuild, name='downtify-health-rebuild', daemon=True
    ).start()


def _cached_health_payload(max_age_seconds: float = 45.0) -> dict[str, Any]:
    now = time.monotonic()
    cache = state.health_cache
    payload = cache.get('payload')
    key = _health_cache_key()
    if payload is not None and cache.get('key') == key:
        age = now - float(cache.get('built_at') or 0)
        if age >= max_age_seconds:
            # Serve stale immediately; rebuild in the background so a busy
            # download queue cannot make /api/health time out.
            _schedule_health_rebuild(key)
        return dict(payload)

    # Cold cache: build once under the lock so concurrent Health tabs do not
    # stampede SQLite / disk summary work.
    with state._health_rebuild_lock:
        cache = state.health_cache
        payload = cache.get('payload')
        if payload is not None and cache.get('key') == key:
            return dict(payload)
        payload = _build_health_payload()
        _store_health_payload(payload, key)
        return dict(payload)


def _clean_version(value: Any) -> Optional[str]:
    version = str(value or '').strip().lstrip('vV')
    return version if parse_version(version) is not None else None


def _is_newer_version(candidate: str, current: str) -> bool:
    candidate_parsed = parse_version(candidate)
    current_parsed = parse_version(current)
    if candidate_parsed is None or current_parsed is None:
        return False
    return candidate_parsed > current_parsed


def _github_token() -> str:
    return (
        os.getenv('GITHUB_TOKEN', '').strip()
        or os.getenv('GH_TOKEN', '').strip()
    )


def _github_headers() -> dict[str, str]:
    headers = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': f'Downtify/{state.version}',
    }
    token = _github_token()
    if token:
        headers['Authorization'] = f'Bearer {token}'
    return headers


def _update_cache_path() -> Path:
    return (
        Path(os.getenv('DOWNTIFY_DATA_DIR', '/data'))
        / 'update_check_cache.json'
    )


def _update_cache_age_seconds(payload: dict[str, Any], path: Path) -> float:
    cached_at = payload.get('cached_at')
    if isinstance(cached_at, (int, float)):
        return max(0.0, time.time() - float(cached_at))
    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except OSError:
        return float('inf')


def _load_update_cache_from_disk() -> dict[str, Any]:
    path = _update_cache_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(payload, dict) or not payload.get('latest_version'):
            return {}
        if (
            _update_cache_age_seconds(payload, path)
            >= _UPDATE_CACHE_TTL_SECONDS
        ):
            return {}
        return payload
    except Exception:
        logger.opt(exception=True).debug(
            'Could not read update cache from {}',
            path,
        )
    return {}


def _save_update_cache_to_disk(payload: dict[str, Any]) -> None:
    if not payload.get('latest_version'):
        return
    path = _update_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        to_save = dict(payload)
        to_save['cached_at'] = time.time()
        path.write_text(json.dumps(to_save, indent=2), encoding='utf-8')
    except Exception:
        logger.opt(exception=True).debug(
            'Could not write update cache to {}',
            path,
        )


def _invalidate_update_cache() -> None:
    global _UPDATE_CACHE_AT

    _UPDATE_CACHE.clear()
    _UPDATE_CACHE_AT = 0.0
    path = _update_cache_path()
    try:
        path.unlink(missing_ok=True)
    except Exception:
        logger.opt(exception=True).debug(
            'Could not remove update cache at {}',
            path,
        )


def _read_cached_update_result() -> dict[str, Any]:
    global _UPDATE_CACHE_AT

    now = time.monotonic()
    if (
        _UPDATE_CACHE.get('latest_version')
        and now - _UPDATE_CACHE_AT < _UPDATE_CACHE_TTL_SECONDS
    ):
        return dict(_UPDATE_CACHE)

    cached = _load_update_cache_from_disk()
    if cached:
        _UPDATE_CACHE.clear()
        _UPDATE_CACHE.update(cached)
        _UPDATE_CACHE_AT = now
        return dict(cached)
    return {}


def _cache_update_result(result: dict[str, Any]) -> dict[str, Any]:
    global _UPDATE_CACHE_AT

    if result.get('latest_version'):
        _UPDATE_CACHE.clear()
        _UPDATE_CACHE.update(result)
        _UPDATE_CACHE_AT = time.monotonic()
        _save_update_cache_to_disk(result)
    return result


def _latest_version_from_release_redirect(timeout: int = 8) -> dict[str, Any]:
    try:
        response = requests.get(
            f'{GITHUB_RELEASES_URL}/latest',
            headers={'User-Agent': f'Downtify/{state.version}'},
            timeout=timeout,
            allow_redirects=False,
        )
        if response.status_code not in {301, 302, 303, 307, 308}:
            return {}
        location = str(response.headers.get('Location') or '').strip()
        match = _RELEASE_TAG_RE.search(location)
        if not match:
            return {}
        tag = match.group(1).strip()
        version = _clean_version(tag)
        if not version:
            return {}
        return {
            'latest_version': version,
            'release_url': location,
            'source': 'redirect',
            'name': tag,
            'published_at': None,
            'error': '',
        }
    except Exception as exc:
        logger.warning('Could not resolve latest release redirect: {}', exc)
        return {}


def _latest_release_from_github_api(timeout: int = 8) -> dict[str, Any]:
    try:
        response = requests.get(
            f'{GITHUB_API_BASE}/releases/latest',
            headers=_github_headers(),
            timeout=timeout,
        )
        if response.status_code != 404:
            response.raise_for_status()
            payload = response.json()
            version = _clean_version(payload.get('tag_name'))
            if version:
                return {
                    'latest_version': version,
                    'release_url': payload.get('html_url')
                    or GITHUB_RELEASES_URL,
                    'source': 'release',
                    'name': payload.get('name') or payload.get('tag_name'),
                    'published_at': payload.get('published_at'),
                    'error': '',
                }
    except Exception as exc:
        logger.warning('Could not check latest GitHub release: {}', exc)
    return {}


def _latest_tag_from_github_api(timeout: int = 8) -> dict[str, Any]:
    try:
        response = requests.get(
            f'{GITHUB_API_BASE}/tags',
            headers=_github_headers(),
            timeout=timeout,
        )
        response.raise_for_status()
        tags = response.json()
        versions = [
            version
            for tag in tags
            if isinstance(tag, dict)
            and (version := _clean_version(tag.get('name')))
        ]
        if versions:
            latest = max(
                versions, key=lambda item: parse_version(item) or (0, 0, 0)
            )
            return {
                'latest_version': latest,
                'release_url': f'{GITHUB_RELEASES_URL}/tag/v{latest}',
                'source': 'tag',
                'name': f'v{latest}',
                'published_at': None,
                'error': '',
            }
    except Exception as exc:
        logger.warning('Could not check latest GitHub tag: {}', exc)
        return {'error': str(exc)}
    return {}


def _latest_github_version(
    timeout: int = 8, *, refresh: bool = False
) -> dict[str, Any]:
    if refresh:
        _invalidate_update_cache()
    else:
        cached = _read_cached_update_result()
        if cached:
            return cached

    errors: list[str] = []
    for fetcher in (
        _latest_release_from_github_api,
        _latest_version_from_release_redirect,
        _latest_tag_from_github_api,
    ):
        result = fetcher(timeout)
        if result.get('latest_version'):
            return _cache_update_result(result)
        if result.get('error'):
            errors.append(str(result['error']))

    return {
        'latest_version': None,
        'release_url': GITHUB_RELEASES_URL,
        'source': 'github',
        'name': None,
        'published_at': None,
        'error': errors[-1] if errors else 'No valid releases or tags found',
    }


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _is_docker_runtime() -> bool:
    return (
        Path('/.dockerenv').exists()
        or bool(os.getenv('DOWNTIFY_CONTAINER'))
        or os.getenv('container') in {'docker', 'podman'}
    )


def _run_update_command(
    args: list[str], cwd: Path
) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _run_docker_command(
    args: list[str], timeout: int = 120
) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _docker_image_with_tag(image: str, tag: str) -> str:
    tag = str(tag or '').strip()
    if not tag:
        return image
    reference = image.split('@', 1)[0]
    if ':' in reference.rsplit('/', 1)[-1]:
        reference = reference.rsplit(':', 1)[0]
    return f'{reference}:{tag}'


def _docker_container_spec(docker: str, container: str) -> dict[str, Any]:
    result = _run_docker_command([docker, 'inspect', container], timeout=15)
    if result.returncode != 0:
        output = (result.stdout or result.stderr or '').strip()
        raise RuntimeError(
            output or f'Could not inspect Docker container {container}'
        )
    payload = json.loads(result.stdout or '[]')
    if not payload:
        raise RuntimeError(f'Could not inspect Docker container {container}')
    spec = payload[0]
    if not isinstance(spec, dict):
        raise RuntimeError(f'Could not inspect Docker container {container}')
    return spec


def _docker_bind_destination(bind: str) -> str:
    """Return the container path from a ``host:container[:mode]`` bind."""

    text = str(bind or '')
    # Windows drive binds look like C:\path:/container — keep last two parts.
    parts = text.rsplit(':', 2)
    if len(parts) >= 2 and parts[-1] in {'ro', 'rw', 'z', 'Z'}:
        return parts[-2]
    if len(parts) >= 2:
        return parts[-1]
    return ''


def _docker_mount_flags(mount: dict[str, Any]) -> list[str]:
    """Build ``docker create --mount`` flags for compose-style Mounts.

    Compose long-syntax binds (e.g. host Music -> ``/Music``) often appear only
    under ``HostConfig.Mounts``, not ``HostConfig.Binds``. Recreating from Binds
    alone drops those volumes and empties the library after self-update.
    """

    mount_type = str(mount.get('Type') or '').strip().lower()
    target = str(mount.get('Target') or mount.get('Destination') or '').strip()
    source = str(mount.get('Source') or '').strip()
    if not mount_type or not target or not source:
        return []

    parts = [f'type={mount_type}', f'source={source}', f'target={target}']
    if mount.get('ReadOnly') is True:
        parts.append('readonly')
    bind_options = mount.get('BindOptions') or {}
    propagation = str(bind_options.get('Propagation') or '').strip()
    if propagation:
        parts.append(f'bind-propagation={propagation}')
    return ['--mount', ','.join(parts)]


def _docker_build_create_command(
    docker: str,
    spec: dict[str, Any],
    *,
    name: str,
    image: str,
) -> list[str]:
    host_config = spec.get('HostConfig') or {}
    config = spec.get('Config') or {}

    command = [docker, 'create', '--name', name]

    restart = host_config.get('RestartPolicy') or {}
    restart_name = str(restart.get('Name') or 'no')
    if restart_name and restart_name != 'no':
        command.extend(['--restart', restart_name])

    covered_targets: set[str] = set()
    for bind in host_config.get('Binds') or []:
        command.extend(['-v', str(bind)])
        destination = _docker_bind_destination(str(bind))
        if destination:
            covered_targets.add(destination)

    # Prefer HostConfig.Mounts (create-time), then inspect Mounts (runtime).
    mounts = list(host_config.get('Mounts') or [])
    if not mounts:
        mounts = [
            mount
            for mount in (spec.get('Mounts') or [])
            if isinstance(mount, dict)
        ]
    for mount in mounts:
        if not isinstance(mount, dict):
            continue
        target = str(
            mount.get('Target') or mount.get('Destination') or ''
        ).strip()
        if not target or target in covered_targets:
            continue
        flags = _docker_mount_flags(mount)
        if not flags:
            continue
        command.extend(flags)
        covered_targets.add(target)

    for container_port, bindings in (
        host_config.get('PortBindings') or {}
    ).items():
        container_port_num = str(container_port).split('/', 1)[0]
        for binding in bindings or []:
            host_port = str((binding or {}).get('HostPort') or '').strip()
            if not host_port:
                continue
            host_ip = str((binding or {}).get('HostIp') or '').strip()
            publish = f'{host_port}:{container_port_num}'
            if host_ip:
                publish = f'{host_ip}:{publish}'
            command.extend(['-p', publish])

    network_mode = str(host_config.get('NetworkMode') or '').strip()
    if network_mode and network_mode not in {'default', 'bridge'}:
        if network_mode.startswith('container:'):
            command.extend(['--network', network_mode])
        else:
            command.extend(['--network', network_mode])

    for env in config.get('Env') or []:
        command.extend(['-e', str(env)])

    for key, value in (config.get('Labels') or {}).items():
        command.extend(['--label', f'{key}={value}'])

    command.append(image)
    return command


def _shell_join(command: list[str]) -> str:
    return ' '.join(shlex.quote(part) for part in command)


def _docker_start_recreate_helper(
    docker: str,
    container: str,
    image: str,
    *,
    helper_name: str,
) -> subprocess.CompletedProcess:
    spec = _docker_container_spec(docker, container)
    temp_name = (
        f'{container}-update-{int(datetime.now(timezone.utc).timestamp())}'
    )
    create_command = _docker_build_create_command(
        'docker',
        spec,
        name=temp_name,
        image=image,
    )
    script = ' && '.join([
        _shell_join(['docker', 'stop', '-t', '15', container]),
        _shell_join(create_command),
        f'{_shell_join(["docker", "rm", container])} || true',
        _shell_join(['docker', 'rename', temp_name, container]),
        _shell_join(['docker', 'start', container]),
    ])
    helper_image = (
        os.getenv(
            'DOWNTIFY_SELF_UPDATE_RECREATE_IMAGE',
            'docker:29-cli',
        ).strip()
        or 'docker:29-cli'
    )
    return _run_docker_command(
        [
            docker,
            'run',
            '-d',
            '--name',
            helper_name,
            '--rm',
            '-v',
            '/var/run/docker.sock:/var/run/docker.sock',
            helper_image,
            'sh',
            '-c',
            script,
        ],
        timeout=30,
    )


def _docker_self_update_container() -> str:
    return (
        os.getenv('DOWNTIFY_SELF_UPDATE_CONTAINER', '').strip()
        or os.getenv('HOSTNAME', '').strip()
        or 'downtify'
    )


def _docker_self_update_image() -> str:
    return os.getenv(
        'DOWNTIFY_SELF_UPDATE_IMAGE',
        'containrrr/watchtower:latest',
    ).strip()


def _docker_self_update_api_version() -> str:
    return os.getenv('DOWNTIFY_DOCKER_API_VERSION', '1.44').strip() or '1.44'


def _docker_image_uses_mutable_tag(image: str) -> bool:
    reference = image.rsplit('@', 1)[0]
    final_segment = reference.rsplit('/', 1)[-1]
    if ':' not in final_segment:
        return True
    return final_segment.rsplit(':', 1)[-1] == 'latest'


def _docker_container_image(docker: str, container: str) -> str:
    configured = os.getenv('DOWNTIFY_SELF_UPDATE_TARGET_IMAGE', '').strip()
    if configured:
        return configured

    result = _run_docker_command(
        [docker, 'inspect', '--format', '{{.Config.Image}}', container],
        timeout=15,
    )
    if result.returncode != 0:
        output = (result.stdout or result.stderr or '').strip()
        raise RuntimeError(
            output or f'Could not inspect Docker container {container}'
        )
    return result.stdout.strip()


def _start_docker_self_update(
    latest_version: str | None = None,
) -> dict[str, Any]:
    docker = shutil.which('docker')
    socket_path = Path('/var/run/docker.sock')
    container = _docker_self_update_container()
    helper_name = (
        f'downtify-self-update-{int(datetime.now(timezone.utc).timestamp())}'
    )
    image = _docker_self_update_image()
    docker_api_version = _docker_self_update_api_version()
    target_image = os.getenv('DOWNTIFY_SELF_UPDATE_TARGET_IMAGE', '').strip()
    commands = [
        f'docker pull {target_image or "<current Downtify image>"}',
        'docker run --rm -v /var/run/docker.sock:/var/run/docker.sock '
        f'-e DOCKER_API_VERSION={docker_api_version} {image} '
        f'--run-once --cleanup --include-restarting {container}',
    ]
    if not docker or not socket_path.exists():
        return {
            'success': False,
            'updated': False,
            'mode': 'docker',
            'requires_restart': True,
            'requires_manual': True,
            'message': (
                'Docker self-update needs the host Docker socket mounted at '
                '/var/run/docker.sock and the Docker CLI available in the '
                'Downtify container.'
            ),
            'commands': commands,
        }

    try:
        target_image = _docker_container_image(docker, container)
    except RuntimeError as exc:
        return {
            'success': False,
            'updated': False,
            'mode': 'docker',
            'requires_restart': True,
            'requires_manual': True,
            'message': 'Could not inspect the running Downtify container.',
            'commands': commands,
            'pull_output': str(exc),
        }

    commands = [
        f'docker pull {target_image}',
        'docker run --rm -v /var/run/docker.sock:/var/run/docker.sock '
        f'-e DOCKER_API_VERSION={docker_api_version} {image} '
        f'--run-once --cleanup --include-restarting {container}',
    ]

    if not _docker_image_uses_mutable_tag(target_image):
        version_tag = str(latest_version or '').strip()
        if not version_tag:
            return {
                'success': False,
                'updated': False,
                'mode': 'docker',
                'requires_restart': True,
                'requires_manual': True,
                'message': (
                    f'The running container is pinned to {target_image}. '
                    'Automatic updates require the latest image tag.'
                ),
                'commands': [
                    'Set the Downtify image to '
                    'ghcr.io/securednodedynamics/downtify:latest in Compose',
                    'docker compose pull downtify',
                    'docker compose up -d --force-recreate downtify',
                ],
            }
        target_image = _docker_image_with_tag(target_image, version_tag)
        commands = [
            f'docker pull {target_image}',
            (
                'Recreate the Downtify container with the pulled image while '
                'preserving mounts, ports, and environment.'
            ),
        ]

        pull = _run_docker_command([docker, 'pull', target_image], timeout=300)
        pull_output = (pull.stdout or pull.stderr or '').strip()
        if pull.returncode != 0:
            return {
                'success': False,
                'updated': False,
                'mode': 'docker',
                'requires_restart': True,
                'requires_manual': True,
                'message': (
                    f'Could not pull Downtify Docker image {target_image}.'
                ),
                'commands': commands,
                'pull_output': pull_output,
            }

        recreate = _docker_start_recreate_helper(
            docker,
            container,
            target_image,
            helper_name=helper_name,
        )
        output = (recreate.stdout or recreate.stderr or '').strip()
        if recreate.returncode != 0:
            return {
                'success': False,
                'updated': False,
                'mode': 'docker',
                'requires_restart': True,
                'requires_manual': True,
                'message': 'Could not start Docker recreate helper.',
                'commands': commands,
                'pull_output': '\n'.join(
                    part for part in [pull_output, output] if part
                ),
            }

        helper_message = (
            f'Docker recreate helper {output or helper_name} started for '
            f'{container}. Downtify will restart on {target_image}.'
        )
        logger.warning(helper_message)
        terminal_output = '\n'.join(
            part
            for part in [
                f'$ docker pull {target_image}',
                pull_output,
                helper_message,
            ]
            if part
        )
        return {
            'success': True,
            'updated': True,
            'mode': 'docker',
            'requires_restart': False,
            'requires_manual': False,
            'restart_scheduled': True,
            'message': (
                f'Docker image {target_image} pulled. Downtify is recreating '
                'the container and will restart shortly.'
            ),
            'helper_container': output,
            'target_image': target_image,
            'pull_output': pull_output,
            'terminal_output': terminal_output,
        }

    pull = _run_docker_command([docker, 'pull', target_image], timeout=300)
    pull_output = (pull.stdout or pull.stderr or '').strip()
    if pull.returncode != 0:
        return {
            'success': False,
            'updated': False,
            'mode': 'docker',
            'requires_restart': True,
            'requires_manual': True,
            'message': 'Could not pull the latest Downtify Docker image.',
            'commands': commands,
            'pull_output': pull_output,
        }

    command = [
        docker,
        'run',
        '-d',
        '--name',
        helper_name,
        '-v',
        '/var/run/docker.sock:/var/run/docker.sock',
        '-e',
        f'DOCKER_API_VERSION={docker_api_version}',
        image,
        '--run-once',
        '--cleanup',
        '--include-restarting',
        container,
    ]
    result = _run_docker_command(command, timeout=30)
    output = (result.stdout or result.stderr or '').strip()
    if result.returncode != 0:
        return {
            'success': False,
            'updated': False,
            'mode': 'docker',
            'requires_restart': True,
            'requires_manual': True,
            'message': 'Could not start Docker self-update helper.',
            'commands': commands,
            'pull_output': '\n'.join(
                part for part in [pull_output, output] if part
            ),
        }

    helper_message = (
        f'Docker self-update helper {output or helper_name} started for '
        f'{container}. Downtify container restart/recreate is scheduled.'
    )
    logger.warning(helper_message)
    terminal_output = '\n'.join(
        part
        for part in [
            f'$ docker pull {target_image}',
            pull_output,
            (
                '$ docker run --rm -v /var/run/docker.sock:/var/run/docker.sock '
                f'-e DOCKER_API_VERSION={docker_api_version} {image} '
                f'--run-once --cleanup --include-restarting {container}'
            ),
            helper_message,
        ]
        if part
    )

    return {
        'success': True,
        'updated': True,
        'mode': 'docker',
        'requires_restart': False,
        'requires_manual': False,
        'restart_scheduled': True,
        'message': (
            'Latest Docker image pulled. Downtify is recreating the container '
            'and will restart shortly.'
        ),
        'helper_container': output,
        'target_image': target_image,
        'pull_output': pull_output,
        'terminal_output': terminal_output,
    }


@router.get('/api/auth/status')
async def auth_status(request: Request) -> dict[str, Any]:
    return _auth_status_payload(request)


@router.post('/api/auth/setup')
async def auth_setup(request: Request, response: Response) -> dict[str, Any]:
    db = state.auth_db
    if db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    if await asyncio.to_thread(db.has_users):
        raise HTTPException(status_code=409, detail='Accounts already exist')
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    try:
        user = await asyncio.to_thread(
            db.create_user,
            str(payload.get('username') or ''),
            password=str(payload.get('password') or ''),
            pin=str(payload.get('pin') or ''),
            display_name=str(payload.get('display_name') or ''),
            is_admin=True,
            profile_key=str(payload.get('profile_key') or ''),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if state.monitor_db is not None:
        await asyncio.to_thread(
            state.monitor_db.assign_unowned, int(user['id'])
        )
    return _issue_session(response, request, user)


@router.post('/api/auth/login')
async def auth_login(request: Request, response: Response) -> dict[str, Any]:
    db = state.auth_db
    if db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    user = await asyncio.to_thread(
        db.authenticate,
        str(payload.get('username') or ''),
        password=str(payload.get('password') or ''),
        pin=str(payload.get('pin') or ''),
    )
    if user is None:
        raise HTTPException(
            status_code=401, detail='Invalid username, password, or PIN'
        )
    incoming_key = str(payload.get('profile_key') or '')
    if incoming_key and not user.get('profile_key'):
        adopted = await asyncio.to_thread(
            db.adopt_profile_key, int(user['id']), incoming_key
        )
        if adopted:
            user = adopted
    return _issue_session(response, request, user)


@router.post('/api/auth/logout')
async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
    token = _request_token(request)
    if state.auth_db is not None and token:
        await asyncio.to_thread(state.auth_db.delete_session, token)
    _clear_session_cookie(response)
    request.state.user = None
    return {'ok': True, **_auth_status_payload(request)}


@router.get('/api/auth/me')
async def auth_me(request: Request) -> dict[str, Any]:
    return {'user': _require_user(request)}


@router.post('/api/auth/me')
async def auth_update_me(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    if state.auth_db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    try:
        updated = await asyncio.to_thread(
            state.auth_db.set_credentials,
            int(user['id']),
            password=payload.get('password'),
            pin=payload.get('pin'),
            display_name=payload.get('display_name'),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail='User not found')
    return {'user': updated}


@router.post('/api/auth/users')
async def auth_create_user(request: Request) -> dict[str, Any]:
    _require_admin(request)
    if state.auth_db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    try:
        created = await asyncio.to_thread(
            state.auth_db.create_user,
            str(payload.get('username') or ''),
            password=str(payload.get('password') or ''),
            pin=str(payload.get('pin') or ''),
            display_name=str(payload.get('display_name') or ''),
            is_admin=bool(payload.get('is_admin')),
            profile_key=str(payload.get('profile_key') or ''),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {'user': created, 'profiles': state.auth_db.list_profiles()}


@router.post('/api/auth/users/{user_id}')
async def auth_update_user(user_id: int, request: Request) -> dict[str, Any]:
    admin = _require_admin(request)
    if int(admin['id']) == int(user_id):
        raise HTTPException(
            status_code=400,
            detail='Use your own account settings to change your login',
        )
    if state.auth_db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    target = await asyncio.to_thread(state.auth_db.get_user, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail='User not found')
    if target.get('is_admin'):
        raise HTTPException(
            status_code=400, detail='Cannot reset another admin login'
        )
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    password = payload.get('password') if 'password' in payload else None
    pin = payload.get('pin') if 'pin' in payload else None
    display_name = (
        payload.get('display_name') if 'display_name' in payload else None
    )
    if password is None and pin is None and display_name is None:
        raise HTTPException(
            status_code=400, detail='Enter a new password or PIN'
        )
    try:
        updated = await asyncio.to_thread(
            state.auth_db.set_credentials,
            int(user_id),
            password=password,
            pin=pin,
            display_name=display_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail='User not found')
    await asyncio.to_thread(state.auth_db.delete_user_sessions, int(user_id))
    return {'user': updated, 'profiles': state.auth_db.list_profiles()}


@router.delete('/api/auth/users/{user_id}')
async def auth_delete_user(user_id: int, request: Request) -> dict[str, Any]:
    admin = _require_admin(request)
    if int(admin['id']) == int(user_id):
        raise HTTPException(
            status_code=400, detail='Cannot delete your own account'
        )
    if state.auth_db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    try:
        deleted = await asyncio.to_thread(state.auth_db.delete_user, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail='User not found')
    if state.monitor_db is not None:
        await asyncio.to_thread(
            state.monitor_db.delete_playlists_for_user, user_id
        )
    return {'ok': True, 'profiles': state.auth_db.list_profiles()}


@router.get('/api/auth/profile')
async def export_auth_profile(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    return _profile_bundle(user)


@router.post('/api/auth/profile/sync')
async def sync_auth_profile(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    if state.auth_db is None:
        raise HTTPException(status_code=500, detail='Auth database not ready')
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    incoming_key = str(payload.get('profile_key') or '')
    if incoming_key and not user.get('profile_key'):
        adopted = await asyncio.to_thread(
            state.auth_db.adopt_profile_key, int(user['id']), incoming_key
        )
        if adopted:
            user = adopted
            request.state.user = adopted
    created = 0
    updated = 0
    skipped = 0
    items = payload.get('monitors')
    if not isinstance(items, list):
        items = []
    db = state.monitor_db
    for raw in items:
        if not isinstance(raw, dict):
            skipped += 1
            continue
        kind = str(raw.get('kind') or 'playlist').strip().lower()
        if kind not in {'playlist', 'artist'}:
            skipped += 1
            continue
        spotify_id = str(raw.get('spotify_id') or '').strip()
        if not spotify_id:
            skipped += 1
            continue
        name = str(raw.get('name') or '').strip() or spotify_id
        url = str(raw.get('url') or '').strip() or (
            f'https://open.spotify.com/{kind}/{spotify_id}'
        )
        interval_minutes = _clamp_monitor_interval(
            raw.get('interval_minutes', DEFAULT_MONITOR_INTERVAL_MINUTES)
        )
        image_url = str(raw.get('image_url') or '').strip()
        enabled = bool(raw.get('enabled', True))
        if db is None:
            skipped += 1
            continue
        action, _item = await asyncio.to_thread(
            db.upsert_synced_item,
            int(user['id']),
            spotify_id=spotify_id,
            name=name,
            url=url,
            kind=kind,
            interval_minutes=interval_minutes,
            enabled=enabled,
            image_url=image_url,
        )
        if action == 'created':
            created += 1
        elif action == 'updated':
            updated += 1
        else:
            skipped += 1
    refreshed = state.auth_db.get_user(int(user['id'])) or user
    return {
        'created': created,
        'updated': updated,
        'skipped': skipped,
        'profile': _profile_bundle(refreshed),
        'user': refreshed,
    }


@router.get('/api/version')
def get_version() -> str:
    return state.version


@router.get('/api/capabilities')
def get_capabilities() -> dict[str, Any]:
    """Report what the current host can do, so the UI offers only working
    choices (e.g. MP3/FLAC are only listed when ffmpeg can encode them)."""

    return {
        'ffmpeg': audio_caps.ffmpeg_available(),
        'audio_formats': audio_caps.available_audio_formats(),
        'cookies_browser_import': browser_import_status(),
    }


@router.get('/api/check_update')
def check_update(refresh: bool = Query(False)) -> dict[str, Any]:
    latest = _latest_github_version(refresh=refresh)
    latest_version = latest.get('latest_version')
    update_available = bool(
        latest_version and _is_newer_version(latest_version, state.version)
    )
    return {
        'current_version': state.version,
        'latest_version': latest_version,
        'update_available': update_available,
        'release_url': latest.get('release_url') or GITHUB_RELEASES_URL,
        'source': latest.get('source'),
        'name': latest.get('name'),
        'published_at': latest.get('published_at'),
        'error': latest.get('error') or '',
    }


@router.post('/api/update')
def update_app() -> dict[str, Any]:
    status = check_update()
    if not status.get('update_available'):
        return {
            **status,
            'success': True,
            'updated': False,
            'mode': 'noop',
            'requires_restart': False,
            'requires_manual': False,
            'message': 'Downtify is already up to date.',
        }

    if _is_docker_runtime():
        return {
            **status,
            **_start_docker_self_update(status.get('latest_version')),
        }

    root = _project_root()
    if not (root / '.git').exists():
        return {
            **status,
            'success': False,
            'updated': False,
            'mode': 'source',
            'requires_restart': True,
            'requires_manual': True,
            'message': (
                'This installation is not a Git checkout, so Downtify cannot '
                'update it automatically.'
            ),
        }

    git = shutil.which('git')
    if not git:
        raise HTTPException(status_code=500, detail='git is not installed')

    try:
        remote = _run_update_command(
            [git, 'remote', 'get-url', 'origin'], root
        )
        fetch = _run_update_command([git, 'fetch', '--tags', 'origin'], root)
        pull = _run_update_command([git, 'pull', '--ff-only'], root)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=504, detail='Update command timed out'
        ) from exc

    if remote.returncode != 0 or fetch.returncode != 0 or pull.returncode != 0:
        return {
            **status,
            'success': False,
            'updated': False,
            'mode': 'source',
            'requires_restart': True,
            'requires_manual': True,
            'message': 'Automatic update failed. Check the command output.',
            'remote': (remote.stdout or remote.stderr or '').strip(),
            'fetch_output': (fetch.stdout or fetch.stderr or '').strip(),
            'pull_output': (pull.stdout or pull.stderr or '').strip(),
        }

    return {
        **status,
        'success': True,
        'updated': True,
        'mode': 'source',
        'requires_restart': True,
        'requires_manual': False,
        'message': 'Update downloaded. Restart Downtify to run the new version.',
        'remote': remote.stdout.strip(),
        'fetch_output': (fetch.stdout or fetch.stderr or '').strip(),
        'pull_output': (pull.stdout or pull.stderr or '').strip(),
    }


@router.get('/api/health')
def get_health() -> dict[str, Any]:
    return _cached_health_payload()


@router.get('/api/summary')
def get_summary() -> dict[str, Any]:
    download_dir = _active_download_dir_or_default()
    health = _cached_health_payload()
    return {
        'status': health.get('status'),
        'version': state.version,
        'counts': {
            'library': _library_stats(download_dir),
            'queue': _queue_summary(),
            'completed_24h': health.get('history', {}).get('completed_24h', 0),
        },
        'storage': {
            'downloads': health.get('downloads', {}),
            'data': health.get('data', {}),
        },
        'tools': health.get('tools', {}),
    }


@router.get('/api/library/stats')
def get_library_stats() -> dict[str, Any]:
    return _library_stats(_active_download_dir_or_default())


@router.get('/api/library/files/status')
def get_library_files_status() -> dict[str, Any]:
    cache = state.library_files_cache
    items = cache.get('items') or []
    return {
        'building': bool(cache.get('building')),
        'dirty': bool(state.library_files_dirty),
        'count': len(items),
        'built_at': float(cache.get('built_at') or 0.0),
        'root': str(cache.get('root') or ''),
    }


@router.get('/api/library/files')
def get_library_files(
    refresh: bool = Query(False),
) -> list[dict[str, Any]]:
    download_dir = _active_download_dir_or_default()
    root_key = str(download_dir.resolve())
    cache = state.library_files_cache
    cached_items = cache.get('items') or []
    use_cache = (
        not refresh
        and not state.library_files_dirty
        and cache.get('root') == root_key
        and bool(cached_items)
    )
    if use_cache:
        return list(cached_items)
    if not refresh and cache.get('building') and cached_items:
        return list(cached_items)

    if refresh:
        clear_fast_library_entry_cache()

    # A filesystem walk can block indefinitely on an unavailable NAS mount.
    # Once the app loop is available, always run it in the background and let
    # the websocket event refresh the visible listing when it completes.
    if state.loop is not None:
        schedule_library_files_cache_refresh(force=refresh)
        return list(cached_items)

    try:
        # ``refresh`` cleared the per-file entry cache above.  The fast walker
        # still walks every audio file, so newly added server files are picked
        # up immediately without blocking the UI on the slower metadata scan.
        items = list_library_files_fast(download_dir)
    except Exception:
        logger.opt(exception=True).warning('Library files listing failed')
        return list(cached_items)

    state.library_files_cache = {
        'root': root_key,
        'items': items,
        'size_bytes': _library_items_size_bytes(download_dir, items),
        'built_at': time.monotonic(),
        'building': bool(cache.get('building')),
    }
    if refresh:
        state.library_files_dirty = False
        state.library_stats_cache = {
            'root': '',
            'stats': None,
            'built_at': 0.0,
        }
        state.health_cache = {
            'payload': None,
            'built_at': 0.0,
            'key': None,
        }
    else:
        schedule_library_files_cache_refresh()
    return items


def _best_thumbnail_url(thumbnails: Any) -> str:
    options = thumbnails if isinstance(thumbnails, list) else []
    ranked = sorted(
        (item for item in options if isinstance(item, dict)),
        key=lambda item: (
            int(item.get('width') or 0) * int(item.get('height') or 0)
        ),
        reverse=True,
    )
    return next(
        (
            str(item.get('url') or '').strip()
            for item in ranked
            if item.get('url')
        ),
        '',
    )


def _spotify_similar_artists(
    artist_name: str, limit: int
) -> list[dict[str, str]]:
    items = artist_image_options._spotify_artist_items(
        artist_name,
        limit=min(12, limit + 2),
    )
    target = artist_name.casefold()
    artists: list[dict[str, str]] = []
    for item in items:
        name = str(item.get('name') or '').strip()
        if not name or name.casefold() == target:
            continue
        image_url = artist_image_options._best_spotify_image_url(item)
        artists.append({
            'name': name,
            'browse_id': str(item.get('id') or '').strip(),
            'image_url': image_url,
            'source': 'spotify',
        })
    return artists[:limit]


def _youtube_similar_artists(
    artist_name: str, limit: int
) -> list[dict[str, str]]:
    cache_key = artist_name.casefold()
    matches = providers._ytm().search(artist_name, filter='artists', limit=5)
    exact = next(
        (
            item
            for item in matches
            if str(item.get('artist') or '').strip().casefold() == cache_key
        ),
        None,
    )
    match = exact or next(iter(matches), None)
    browse_id = str((match or {}).get('browseId') or '').strip()
    if not browse_id:
        return []

    payload = providers._ytm().get_artist(browse_id)
    results = (payload.get('related') or {}).get('results') or []
    artists: list[dict[str, str]] = []
    for item in results:
        artist = str(item.get('artist') or item.get('title') or '').strip()
        if not artist or artist.casefold() == cache_key:
            continue
        image_url = _best_thumbnail_url(item.get('thumbnails'))
        artists.append({
            'name': artist,
            'browse_id': str(item.get('browseId') or '').strip(),
            'image_url': image_url,
            'source': 'youtube_music',
        })
    return artists[:limit]


def _merge_similar_artists(
    sources: list[list[dict[str, str]]],
    limit: int,
) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    depth = max((len(items) for items in sources), default=0)
    for index in range(depth):
        for items in sources:
            if index >= len(items):
                continue
            item = items[index]
            key = str(item.get('name') or '').strip().casefold()
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= limit:
                return merged
    return merged


def _similar_artists_for_name(
    artist_name: str, limit: int = 8
) -> list[dict[str, str]]:
    name = str(artist_name or '').strip()
    if not name:
        return []

    cache_key = name.casefold()
    cached = _SIMILAR_ARTISTS_CACHE.get(cache_key)
    if (
        cached
        and time.monotonic() - cached[0] < _SIMILAR_ARTISTS_CACHE_TTL_SECONDS
    ):
        return cached[1][:limit]

    spotify_artists: list[dict[str, str]] = []
    youtube_artists: list[dict[str, str]] = []
    try:
        spotify_artists = _spotify_similar_artists(name, limit)
    except Exception:
        logger.opt(exception=True).debug(
            'Spotify similar artist lookup failed'
        )
    try:
        youtube_artists = _youtube_similar_artists(name, limit)
    except Exception:
        logger.opt(exception=True).debug(
            'YouTube Music similar artist lookup failed'
        )

    artists = _merge_similar_artists(
        [spotify_artists, youtube_artists],
        limit,
    )
    _SIMILAR_ARTISTS_CACHE[cache_key] = (time.monotonic(), artists)
    return artists


@router.get('/api/library/similar-artists')
def get_similar_artists(
    artist: str = Query(''),
    limit: int = Query(8, ge=1, le=12),
) -> dict[str, Any]:
    artist_name = str(artist or '').strip()
    if not artist_name:
        raise HTTPException(status_code=400, detail='artist is required')
    try:
        return {
            'artist': artist_name,
            'artists': _similar_artists_for_name(artist_name, limit),
        }
    except Exception:
        logger.opt(exception=True).warning(
            'Similar artist lookup failed for {!r}', artist_name
        )
        return {'artist': artist_name, 'artists': []}


_LRC_TIMESTAMP_RE = re.compile(
    r'\[(?P<minutes>\d{1,3}):(?P<seconds>\d{2})(?:\.(?P<fraction>\d{1,3}))?\]'
)


def _parse_lrc_lines(text: str) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        timestamps = list(_LRC_TIMESTAMP_RE.finditer(raw_line))
        if not timestamps:
            continue
        lyric = _LRC_TIMESTAMP_RE.sub('', raw_line).strip()
        if not lyric:
            continue
        for match in timestamps:
            minutes = int(match.group('minutes') or 0)
            seconds = int(match.group('seconds') or 0)
            fraction = match.group('fraction') or ''
            fraction_seconds = float(f'0.{fraction}') if fraction else 0.0
            lines.append({
                'time': round(minutes * 60 + seconds + fraction_seconds, 3),
                'text': lyric,
            })
    lines.sort(key=lambda item: item['time'])
    return lines


@router.get('/api/library/lyrics')
def get_library_lyrics(file: str = Query('')) -> dict[str, Any]:
    file_name = str(file or '').strip()
    if not file_name:
        raise HTTPException(status_code=400, detail='file is required')

    download_dir = (
        _active_download_dir()
        if state.downloader is not None
        else state.default_download_dir
    )
    base = download_dir.resolve()
    try:
        audio_path = (base / file_name).resolve()
        audio_path.relative_to(base)
    except (ValueError, RuntimeError):
        raise HTTPException(status_code=400, detail='Invalid path')

    lyrics_path = audio_path.with_suffix('.lrc')
    if not audio_path.is_file() or not lyrics_path.is_file():
        return {'available': False, 'synced': False, 'lines': [], 'plain': ''}

    try:
        text = lyrics_path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        text = lyrics_path.read_text(encoding='utf-8', errors='replace')
    except Exception as exc:
        logger.opt(exception=True).debug(
            'Lyrics read failed for {}', lyrics_path
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    lines = _parse_lrc_lines(text)
    return {
        'available': bool(lines or text.strip()),
        'synced': bool(lines),
        'lines': lines,
        'plain': '' if lines else text.strip(),
    }


@router.post('/api/library/owned')
def check_library_owned(payload: dict[str, Any]) -> dict[str, Any]:
    items = (
        payload.get('items') if isinstance(payload.get('items'), list) else []
    )
    download_dir = (
        _active_download_dir()
        if state.downloader is not None
        else state.default_download_dir
    )
    root_key = str(download_dir.resolve())
    cache = state.library_files_cache
    if cache.get('root') == root_key and cache.get('items'):
        library_items = list(cache['items'])
    else:
        library_items = list_library_files_fast(download_dir)

    owned: dict[str, bool] = {}
    stem_index = None
    if state.downloader is not None and items:
        stem_index = state.downloader.build_audio_stem_index()
    for item in items:
        if not isinstance(item, dict):
            continue
        key = media_item_key(item)
        if not key:
            continue
        owned[key] = media_in_library(
            item,
            downloader=state.downloader,
            library_items=library_items,
            stem_index=stem_index,
        )
    return {'owned': owned}


def _library_files_index_path() -> Path:
    data_dir = (
        state.settings_path.parent
        if state.settings_path is not None
        else Path(os.getenv('DOWNTIFY_DATA_DIR', os.getenv('DATABASE_DIR', '/data')))
    )
    return data_dir / 'library_files_index.json'


def _load_persisted_library_files_index(
    root_key: str,
) -> Optional[list[dict[str, Any]]]:
    path = _library_files_index_path()
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    if str(payload.get('root') or '') != root_key:
        return None
    items = payload.get('items')
    if not isinstance(items, list):
        return None
    return [item for item in items if isinstance(item, dict)]


def _persist_library_files_index(
    root_key: str,
    items: list[dict[str, Any]],
) -> None:
    path = _library_files_index_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(
            json.dumps(
                {'root': root_key, 'items': items, 'version': 1},
                separators=(',', ':'),
            ),
            encoding='utf-8',
        )
        tmp.replace(path)
    except Exception:
        logger.opt(exception=True).debug(
            'Could not persist library files index'
        )


def invalidate_library_files_cache() -> None:
    clear_fast_library_entry_cache()
    state.library_files_cache = {
        'root': '',
        'items': [],
        'size_bytes': 0,
        'built_at': 0.0,
        'building': False,
    }
    state.library_stats_cache = {
        'root': '',
        'stats': None,
        'built_at': 0.0,
    }
    state.health_cache = {
        'payload': None,
        'built_at': 0.0,
        'key': None,
    }


def schedule_library_files_cache_refresh(*, force: bool = False) -> None:
    if force:
        state.library_files_dirty = True
    loop = state.loop
    if loop is None:
        return
    cache = state.library_files_cache
    if cache.get('building'):
        # A refresh is already running; keep dirty so it re-runs when done.
        return
    if not force and cache.get('items') and not state.library_files_dirty:
        return

    async def _debounced() -> None:
        try:
            if force:
                await asyncio.sleep(1.2)
        except asyncio.CancelledError:
            return
        if state.library_files_cache.get('building'):
            state.library_files_dirty = True
            return
        state.library_files_dirty = False
        await _refresh_library_files_cache()
        if state.library_files_dirty:
            schedule_library_files_cache_refresh(force=True)

    prev = state.library_files_refresh_future
    # Only cancel a pending debounce sleep — never an in-flight walk.
    # Cancelling mid-refresh on Python 3.11+ leaves ``building`` stuck True
    # because ``CancelledError`` is a ``BaseException``.
    if prev is not None and not prev.done() and not cache.get('building'):
        prev.cancel()
    state.library_files_refresh_future = asyncio.run_coroutine_threadsafe(
        _debounced(), loop
    )


async def _refresh_library_files_cache() -> None:
    download_dir = _active_download_dir_or_default()
    root_key = str(download_dir.resolve())
    state.library_files_cache = {
        **state.library_files_cache,
        'building': True,
    }
    started = time.monotonic()
    logger.info('Library files cache refresh started for {}', root_key)
    try:
        # Prefer the fast path for the browsable library cache. A full
        # mutagen pass over a large NFS music tree saturates IO and makes the
        # UI look frozen even when the walk runs off-thread.
        items = await run_in_io(list_library_files_fast, download_dir)
        size_bytes = _library_items_size_bytes(download_dir, items)
        state.library_files_cache = {
            'root': root_key,
            'items': items,
            'size_bytes': size_bytes,
            'built_at': time.monotonic(),
            'building': False,
        }
        state.library_stats_cache = {
            'root': root_key,
            'stats': _library_stats_for_items(items),
            'built_at': time.monotonic(),
        }
        # Library size on Health comes from this cache; drop the stale payload.
        state.health_cache = {
            'payload': None,
            'built_at': 0.0,
            'key': None,
        }
        await run_in_io(_persist_library_files_index, root_key, items)
        logger.info(
            'Library files cache ready: {} tracks in {:.1f}s',
            len(items),
            time.monotonic() - started,
        )
        try:
            await state.connections.broadcast({'event': 'library_files_ready'})
        except Exception:
            pass
    except asyncio.CancelledError:
        state.library_files_cache = {
            **state.library_files_cache,
            'building': False,
        }
        state.library_files_dirty = True
        raise
    except Exception:
        logger.opt(exception=True).warning(
            'Library files cache refresh failed'
        )
        state.library_files_cache = {
            **state.library_files_cache,
            'building': False,
        }


def schedule_library_genre_refresh() -> None:
    loop = state.loop
    if loop is None:
        return
    asyncio.run_coroutine_threadsafe(
        start_genre_warmup(debounce=8.0), loop
    )


async def warm_library_files_cache() -> None:
    download_dir = _active_download_dir_or_default()
    root_key = str(download_dir.resolve())
    if state.library_files_cache.get(
        'root'
    ) == root_key and state.library_files_cache.get('items'):
        return
    # Serve the last persisted index immediately so the UI is usable while the
    # NFS walk refreshes in the background.
    persisted = await run_in_io(
        _load_persisted_library_files_index, root_key
    )
    if persisted:
        state.library_files_cache = {
            'root': root_key,
            'items': persisted,
            'size_bytes': _library_items_size_bytes(download_dir, persisted),
            'built_at': time.monotonic(),
            'building': True,
        }
        state.library_stats_cache = {
            'root': root_key,
            'stats': _library_stats_for_items(persisted),
            'built_at': time.monotonic(),
        }
        logger.info(
            'Loaded persisted library index ({} tracks); refreshing',
            len(persisted),
        )
        try:
            await state.connections.broadcast({'event': 'library_files_ready'})
        except Exception:
            pass
    await _refresh_library_files_cache()


async def _run_genre_warmup() -> None:
    download_dir = (
        _active_download_dir()
        if state.downloader is not None
        else state.default_download_dir
    )
    started_at = datetime.now(timezone.utc).isoformat()
    cancel_event = threading.Event()
    state.genre_warmup_cancel = cancel_event
    state.genre_warmup_needs_flush = False
    state.genre_warmup = {
        **state.genre_warmup,
        'status': 'running',
        'phase': 'library',
        'current': 0,
        'total': 0,
        'started_at': started_at,
        'updated_at': started_at,
        'error': '',
    }

    def progress(update: dict[str, Any]) -> None:
        if cancel_event.is_set():
            raise GenreWarmupCancelled()
        current = int(update.get('current') or 0)
        state.genre_warmup = {
            **state.genre_warmup,
            'status': 'running',
            'updated_at': datetime.now(timezone.utc).isoformat(),
            **update,
        }
        if current and current % 5 == 0:
            state.genre_warmup_needs_flush = True

    async def _live_flush() -> None:
        try:
            while True:
                await asyncio.sleep(5)
                if not state.genre_warmup_needs_flush:
                    continue
                state.genre_warmup_needs_flush = False
                invalidate_library_files_cache()
                await _refresh_library_files_cache()
        except asyncio.CancelledError:
            return

    flush_task = asyncio.create_task(_live_flush())
    cancelled = False
    try:
        result = await run_in_io(
            warm_library_genres,
            download_dir,
            progress_cb=progress,
            cancel_event=cancel_event,
        )
        state.genre_warmup = {
            **state.genre_warmup,
            'status': 'complete',
            'phase': 'done',
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'error': '',
            **result,
        }
    except GenreWarmupCancelled:
        cancelled = True
        state.genre_warmup_rerun = False
        state.genre_warmup = {
            **state.genre_warmup,
            'status': 'cancelled',
            'phase': 'done',
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'error': '',
        }
    except Exception as exc:
        logger.opt(exception=True).warning('Genre warmup failed')
        state.genre_warmup = {
            **state.genre_warmup,
            'status': 'error',
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'error': str(exc),
        }
    finally:
        flush_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await flush_task
        state.genre_warmup_cancel = None
        invalidate_library_files_cache()
        await _refresh_library_files_cache()
        if state.genre_warmup_rerun and not cancelled:
            state.genre_warmup_rerun = False
            state.genre_warmup_task = asyncio.create_task(_run_genre_warmup())


def _cancel_genre_warmup_debounce() -> None:
    task = state.genre_warmup_debounce_task
    if task is None or task.done():
        return
    task.cancel()


async def start_genre_warmup(*, debounce: float = 0.0) -> None:
    _cancel_genre_warmup_debounce()
    if debounce > 0:

        async def _delayed() -> None:
            await asyncio.sleep(debounce)
            await start_genre_warmup()

        state.genre_warmup_debounce_task = asyncio.create_task(_delayed())
        return
    task = state.genre_warmup_task
    if task is not None and not task.done():
        state.genre_warmup_rerun = True
        return
    state.genre_warmup_rerun = False
    started_at = datetime.now(timezone.utc).isoformat()
    state.genre_warmup = {
        **state.genre_warmup,
        'status': 'running',
        'phase': 'library',
        'current': 0,
        'total': 0,
        'started_at': started_at,
        'updated_at': started_at,
        'error': '',
    }
    state.genre_warmup_task = asyncio.create_task(_run_genre_warmup())


@router.get('/api/library/genres/status')
def library_genres_status() -> dict[str, Any]:
    return dict(state.genre_warmup)


@router.post('/api/library/genres/refresh')
async def refresh_library_genres() -> dict[str, Any]:
    await start_genre_warmup()
    return dict(state.genre_warmup)


@router.post('/api/library/genres/cancel')
async def cancel_library_genres() -> dict[str, Any]:
    state.genre_warmup_rerun = False
    _cancel_genre_warmup_debounce()
    cancel_event = state.genre_warmup_cancel
    if cancel_event is not None:
        cancel_event.set()
    if state.genre_warmup.get('status') == 'running':
        state.genre_warmup = {
            **state.genre_warmup,
            'status': 'cancelled',
            'updated_at': datetime.now(timezone.utc).isoformat(),
        }
    return dict(state.genre_warmup)


@router.get('/api/songs/search')
def search_endpoint(query: str = Query('')) -> list[dict[str, Any]]:
    return providers.search_media(query, limit=80)


@router.post('/api/songs/album-track-counts')
def album_track_counts_endpoint(payload: dict[str, Any]) -> dict[str, Any]:
    browse_ids = (
        payload.get('browse_ids')
        if isinstance(payload.get('browse_ids'), list)
        else []
    )
    return {'counts': providers.album_track_counts(browse_ids)}


@router.get('/api/artist')
def artist_page_endpoint(
    browse_id: str = Query(''),
    q: str = Query(''),
) -> dict[str, Any]:
    page = providers.artist_page(browse_id=browse_id, query=q)
    if not page:
        raise HTTPException(status_code=404, detail='Artist not found')
    return page


@router.get('/api/image-proxy')
def image_proxy(url: str = Query('')) -> Response:
    """Proxy album-art CDN URLs for mobile WebViews that block hotlinked images."""

    target = str(url or '').strip()
    if not is_allowed_image_url(target):
        raise HTTPException(status_code=400, detail='Invalid image URL')
    try:
        data, mime = fetch_remote_image(target)
    except Exception as exc:
        logger.opt(exception=True).debug('Image proxy failed for {!r}', target)
        raise HTTPException(
            status_code=502, detail='Image fetch failed'
        ) from exc
    return Response(
        content=data,
        media_type=mime,
        headers={
            'Cache-Control': 'public, max-age=86400',
            'Access-Control-Allow-Origin': '*',
        },
    )


@router.get('/api/library/artist-cover')
async def library_artist_cover(
    folder: str = Query(...), size: int = 0
) -> Response:
    return await run_in_io(_artist_folder_image_response, folder, size)


@router.get('/api/library/cover')
async def library_cover(file: str = Query(''), size: int = 0) -> Response:
    download_dir = (
        _active_download_dir()
        if state.downloader is not None
        else state.default_download_dir
    )
    return await cover_response_async(download_dir, file, size)


def _metadata_scan_status() -> dict[str, Any]:
    return dict(state.metadata_scan)


def _artist_folder_policy() -> str:
    policy = str(state.settings.get('artist_folder_policy') or '').strip()
    if policy in {'artwork_available', 'primary_only', 'existing_only'}:
        return policy
    return 'artwork_available'


def _scan_resume_start(
    previous: dict[str, Any],
    reset: bool,
    root: Path,
) -> tuple[int, bool]:
    root_key = str(root.resolve())
    previous_root = str(previous.get('root') or '')
    if reset or previous_root != root_key:
        return 0, False
    total = int(previous.get('total') or 0)
    start = int(previous.get('next_offset') or 0)
    if total > 0 and start >= total:
        return 0, False
    return start, start > 0


def _add_repair_log(
    kind: str,
    status: str,
    target: str,
    detail: str = '',
    result: dict[str, Any] | None = None,
) -> None:
    state.repair_log.insert(
        0,
        {
            'kind': kind,
            'status': status,
            'target': target,
            'detail': detail,
            'result': result or {},
            'created_at': datetime.now(timezone.utc).isoformat(),
        },
    )
    del state.repair_log[100:]


def _merge_items_by(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    key_field: str,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in [*existing, *incoming]:
        key = str(item.get(key_field) or '')
        if not key:
            continue
        if key not in merged:
            order.append(key)
        merged[key] = item
    return [merged[key] for key in order]


def _completed_metadata_files() -> set[str]:
    return {
        str(item.get('file') or '')
        for item in state.metadata_scan.get('completed') or []
        if item.get('file')
    }


def _exclude_completed_metadata_items(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    completed = _completed_metadata_files()
    if not completed:
        return items
    return [
        item for item in items if str(item.get('file') or '') not in completed
    ]


def _album_image_scan_status() -> dict[str, Any]:
    status = dict(state.album_image_scan)
    status['items'] = list(status.get('items') or [])[:500]
    status['clean'] = list(status.get('clean') or [])[:200]
    return status


def _completed_album_image_files() -> set[str]:
    return {
        str(item.get('file') or '')
        for item in state.album_image_scan.get('completed') or []
        if item.get('file')
    }


def _exclude_completed_album_image_items(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    completed = _completed_album_image_files()
    if not completed:
        return items
    return [
        item for item in items if str(item.get('file') or '') not in completed
    ]


def _artist_tag_scan_status() -> dict[str, Any]:
    return dict(state.artist_tag_scan)


def _completed_artist_tag_files() -> set[str]:
    return {
        str(item.get('file') or '')
        for item in state.artist_tag_scan.get('completed') or []
        if item.get('file')
    }


def _exclude_completed_artist_tag_items(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    completed = _completed_artist_tag_files()
    if not completed:
        return items
    return [
        item for item in items if str(item.get('file') or '') not in completed
    ]


def _merge_artist_image_items(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    order: list[tuple[str, str, str]] = []
    for item in [*existing, *incoming]:
        key = _artist_image_item_key(item)
        if not any(key):
            continue
        if key not in merged:
            order.append(key)
        merged[key] = item
    return [merged[key] for key in order]


def _artist_image_item_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(item.get('artist_id') or ''),
        str(item.get('artist') or ''),
        str(item.get('folder') or ''),
    )


def _completed_artist_image_keys() -> set[tuple[str, str, str]]:
    keys: set[tuple[str, str, str]] = set()
    for item in state.artist_image_scan.get('completed') or []:
        keys.update(_completed_artist_image_keys_for_result(item))
    return keys


def _completed_artist_image_keys_for_result(
    item: dict[str, Any],
) -> set[tuple[str, str, str]]:
    artist = str(item.get('artist') or '')
    artist_id = str(item.get('artist_id') or '')
    keys: set[tuple[str, str, str]] = set()
    for saved in item.get('saved') or []:
        folder = str(saved).split('/', 1)[0]
        keys.add((artist_id, artist, folder))
    for verified in item.get('verified') or []:
        folder = str(verified).split('/', 1)[0]
        keys.add((artist_id, artist, folder))
    return keys


def _exclude_completed_artist_images(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    completed = _completed_artist_image_keys()
    if not completed:
        return items
    return [
        item for item in items if _artist_image_item_key(item) not in completed
    ]


async def _run_metadata_scan(
    limit: int, start: int, scan_all: bool = False
) -> None:
    if state.downloader is None:
        state.metadata_scan = {
            **state.metadata_scan,
            'status': 'error',
            'error': 'Downloader not ready',
        }
        return

    def progress(update: dict[str, Any]) -> None:
        items = _merge_items_by(
            list(state.metadata_scan.get('items') or []),
            list(update.get('items') or []),
            'file',
        )
        items = _exclude_completed_metadata_items(items)
        clean = _merge_items_by(
            list(state.metadata_scan.get('clean') or []),
            list(update.get('clean') or []),
            'file',
        )
        state.metadata_scan = {
            **state.metadata_scan,
            **update,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'status': 'scanning',
            'limit': limit,
        }

    try:
        download_dir = _active_download_dir()
        result = await run_in_io(
            metadata_repair.scan_library,
            download_dir,
            1_000_000 if scan_all else limit,
            start,
            progress,
        )
        items = _merge_items_by(
            list(state.metadata_scan.get('items') or []),
            list(result.get('items') or []),
            'file',
        )
        items = _exclude_completed_metadata_items(items)
        clean = _merge_items_by(
            list(state.metadata_scan.get('clean') or []),
            list(result.get('clean') or []),
            'file',
        )
        state.metadata_scan = {
            **state.metadata_scan,
            **result,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'limit': limit,
            'status': 'done',
            'error': '',
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.exception('Metadata scan failed')
        state.metadata_scan = {
            **state.metadata_scan,
            'status': 'error',
            'error': str(exc),
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }


def _duplicate_scan_status() -> dict[str, Any]:
    with state.duplicate_scan_lock:
        snapshot = dict(state.duplicate_scan)
        snapshot['groups'] = list(snapshot.get('groups') or [])
    return snapshot


def _set_duplicate_scan(**updates: Any) -> None:
    with state.duplicate_scan_lock:
        next_state = {**state.duplicate_scan, **updates}
        if 'groups' in updates:
            next_state['groups'] = list(updates['groups'] or [])
        state.duplicate_scan = next_state


def _prune_duplicate_groups(
    groups: list[dict[str, Any]],
    deleted: set[str],
) -> tuple[list[dict[str, Any]], int]:
    if not deleted:
        return list(groups), sum(
            max(0, len(group.get('copies') or []) - 1) for group in groups
        )
    next_groups: list[dict[str, Any]] = []
    extra = 0
    for group in groups:
        copies = [
            copy
            for copy in list(group.get('copies') or [])
            if str(copy.get('file') or '') not in deleted
        ]
        if len(copies) < 2:
            continue
        next_groups.append({**group, 'copies': copies})
        extra += len(copies) - 1
    return next_groups, extra


def _on_duplicate_scan_progress(snapshot: dict[str, Any]) -> None:
    with state.duplicate_scan_lock:
        deleted = set(state.duplicate_scan_deleted)
    groups, extra = _prune_duplicate_groups(
        list(snapshot.get('groups') or []), deleted
    )
    _set_duplicate_scan(
        status=str(snapshot.get('status') or 'scanning'),
        phase=str(snapshot.get('phase') or ''),
        scanned=int(snapshot.get('scanned') or 0),
        total=int(snapshot.get('total') or 0),
        groups=groups,
        duplicate_tracks=extra
        if deleted
        else int(snapshot.get('duplicate_tracks') or 0),
        match_mode=str(snapshot.get('match_mode') or 'album'),
        error=str(snapshot.get('error') or ''),
    )


async def _run_duplicate_scan(download_dir: Path, match_mode: str) -> None:
    try:
        result = await run_in_io(
            find_duplicate_groups,
            download_dir,
            match_mode=match_mode,
            identity_db=state.identity_db,
            # Cached identities + path metadata; full mutagen rebuild hangs
            # large / NFS libraries in "Indexing…" with no progress.
            rebuild_identity=False,
            on_progress=_on_duplicate_scan_progress,
        )
        with state.duplicate_scan_lock:
            deleted = set(state.duplicate_scan_deleted)
        groups, extra = _prune_duplicate_groups(
            list(result.get('groups') or []), deleted
        )
        _set_duplicate_scan(
            status='done',
            phase='done',
            scanned=int(result.get('scanned') or 0),
            total=int(result.get('total') or result.get('scanned') or 0),
            groups=groups,
            duplicate_tracks=extra
            if deleted
            else int(result.get('duplicate_tracks') or 0),
            match_mode=str(result.get('match_mode') or match_mode),
            error='',
            finished_at=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as exc:
        logger.exception('Duplicate scan failed')
        _set_duplicate_scan(
            status='error',
            phase='error',
            error=str(exc),
            finished_at=datetime.now(timezone.utc).isoformat(),
        )


@router.post('/api/metadata/duplicates/scan')
async def start_duplicate_scan() -> dict[str, Any]:
    download_dir = _active_download_dir_or_default()
    mode = normalize_duplicate_match_mode(
        state.settings.get('duplicate_match_mode')
    )
    task = state.duplicate_scan_task
    if task is not None and not task.done():
        return _duplicate_scan_status()

    with state.duplicate_scan_lock:
        state.duplicate_scan_deleted = set()
    _set_duplicate_scan(
        status='scanning',
        phase='indexing',
        scanned=0,
        total=0,
        groups=[],
        duplicate_tracks=0,
        match_mode=mode,
        error='',
        started_at=datetime.now(timezone.utc).isoformat(),
        finished_at='',
    )
    state.duplicate_scan_task = asyncio.create_task(
        _run_duplicate_scan(download_dir, mode)
    )
    return _duplicate_scan_status()


@router.get('/api/metadata/duplicates/status')
def duplicate_scan_status() -> dict[str, Any]:
    return _duplicate_scan_status()


@router.get('/api/metadata/duplicates')
def scan_duplicate_tracks() -> dict[str, Any]:
    """Compatibility sync scan (tests / older clients). Prefer /scan + /status."""
    download_dir = _active_download_dir_or_default()
    mode = normalize_duplicate_match_mode(
        state.settings.get('duplicate_match_mode')
    )
    return find_duplicate_groups(
        download_dir,
        match_mode=mode,
        identity_db=state.identity_db,
        rebuild_identity=False,
    )


@router.post('/api/metadata/duplicates/delete')
async def delete_duplicate_tracks(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    files = payload.get('files') if isinstance(payload, dict) else None
    if not isinstance(files, list) or not files:
        raise HTTPException(status_code=400, detail='files is required')
    download_dir = _active_download_dir_or_default()
    result = delete_library_files(
        download_dir,
        [str(item) for item in files],
        identity_db=state.identity_db,
    )
    if result['deleted']:
        deleted_set = {str(item) for item in result['deleted']}
        with state.duplicate_scan_lock:
            state.duplicate_scan_deleted.update(deleted_set)
            groups, extra = _prune_duplicate_groups(
                list(state.duplicate_scan.get('groups') or []),
                state.duplicate_scan_deleted,
            )
            state.duplicate_scan = {
                **state.duplicate_scan,
                'groups': groups,
                'duplicate_tracks': extra,
            }
        invalidate_library_files_cache()
        notify_library_changed()
        schedule_library_files_cache_refresh(force=True)
    return {**result, **_duplicate_scan_status()}


@router.post('/api/metadata/scan')
async def start_metadata_scan(request: Request) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    try:
        limit = max(1, min(500, int(payload.get('limit', 100))))
    except (TypeError, ValueError):
        limit = 100
    reset = bool(payload.get('reset', False))
    scan_all = bool(payload.get('all', False))

    task = state.metadata_scan_task
    if task is not None and not task.done():
        return _metadata_scan_status()

    previous = state.metadata_scan
    start, continuing = _scan_resume_start(previous, reset, download_dir)
    previous_items = (
        _exclude_completed_metadata_items(previous.get('items') or [])
        if continuing
        else []
    )
    previous_clean = (previous.get('clean') or []) if continuing else []

    state.metadata_scan = {
        'status': 'scanning',
        'limit': limit,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': len(previous_items),
        'items': previous_items,
        'clean': previous_clean,
        'completed': previous.get('completed') or [],
        'error': '',
        'errors': [],
        'root': str(download_dir.resolve()),
        'next_offset': start,
        'complete': False,
        'started_at': datetime.now(timezone.utc).isoformat(),
    }
    state.metadata_scan_task = asyncio.create_task(
        _run_metadata_scan(limit, start, scan_all)
    )
    return _metadata_scan_status()


@router.get('/api/metadata/scan/status')
def metadata_scan_status() -> dict[str, Any]:
    return _metadata_scan_status()


async def _run_album_image_scan(
    limit: int, start: int, scan_all: bool = False
) -> None:
    clean_status_limit = 200

    def progress(update: dict[str, Any]) -> None:
        items = _merge_items_by(
            list(state.album_image_scan.get('items') or []),
            list(update.get('items') or []),
            'file',
        )
        items = _exclude_completed_album_image_items(items)
        clean = _merge_items_by(
            list(state.album_image_scan.get('clean') or []),
            list(update.get('clean') or []),
            'file',
        )[-clean_status_limit:]
        state.album_image_scan = {
            **state.album_image_scan,
            **update,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'status': 'scanning',
            'limit': limit,
        }

    try:
        download_dir = _active_download_dir()
        result = await run_in_io(
            metadata_repair.scan_album_images,
            download_dir,
            1_000_000 if scan_all else limit,
            start,
            progress,
        )
        items = _merge_items_by(
            list(state.album_image_scan.get('items') or []),
            list(result.get('items') or []),
            'file',
        )
        items = _exclude_completed_album_image_items(items)
        clean = _merge_items_by(
            list(state.album_image_scan.get('clean') or []),
            list(result.get('clean') or []),
            'file',
        )[-clean_status_limit:]
        state.album_image_scan = {
            **state.album_image_scan,
            **result,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'limit': limit,
            'status': 'done',
            'error': '',
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.exception('Album image scan failed')
        state.album_image_scan = {
            **state.album_image_scan,
            'status': 'error',
            'error': str(exc),
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }


@router.post('/api/metadata/album-images/scan')
async def start_album_image_scan(request: Request) -> dict[str, Any]:
    download_dir = _active_download_dir()
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    try:
        limit = max(1, min(500, int(payload.get('limit', 50))))
    except (TypeError, ValueError):
        limit = 50
    reset = bool(payload.get('reset', False))
    scan_all = bool(payload.get('all', False))

    task = state.album_image_scan_task
    if task is not None and not task.done():
        return _album_image_scan_status()

    previous = state.album_image_scan
    start, continuing = _scan_resume_start(previous, reset, download_dir)
    previous_items = (
        _exclude_completed_album_image_items(previous.get('items') or [])
        if continuing
        else []
    )
    previous_clean = (previous.get('clean') or []) if continuing else []

    state.album_image_scan = {
        'status': 'scanning',
        'limit': limit,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': len(previous_items),
        'items': previous_items,
        'clean': previous_clean,
        'completed': previous.get('completed') or [],
        'error': '',
        'errors': [],
        'root': str(download_dir.resolve()),
        'next_offset': start,
        'complete': False,
    }
    state.album_image_scan_task = asyncio.create_task(
        _run_album_image_scan(limit, start, scan_all)
    )
    return _album_image_scan_status()


@router.get('/api/metadata/album-images/status')
def album_image_scan_status() -> dict[str, Any]:
    return _album_image_scan_status()


@router.get('/api/metadata/album-images/options')
def album_image_options(
    file: str = Query(''),
    album: str = Query(''),
    artist: str = Query(''),
) -> dict[str, Any]:
    relative_file = str(file or '').strip()
    if not relative_file:
        raise HTTPException(status_code=400, detail='file is required')
    download_dir = _active_download_dir()
    try:
        item = metadata_repair._album_image_scan_item(  # noqa: SLF001
            download_dir.resolve(),
            metadata_repair.safe_library_path(download_dir, relative_file),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail='File not found') from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    candidate = item.get('candidate') or {}
    cover_url = str(candidate.get('cover_url') or '').strip()
    options = []
    current = item.get('current') or {}
    album_override = str(album or '').strip()
    artist_override = str(artist or '').strip()
    album = str(
        album_override
        or candidate.get('album_name')
        or current.get('album_name')
        or ''
    ).strip()
    artists = candidate.get('artists') or current.get('artists') or []
    artist = (
        artist_override
        or ', '.join(str(value) for value in artists if value)
        or str(current.get('artist') or '')
    )
    seen_urls: set[str] = set()
    if cover_url:
        seen_urls.add(cover_url)
        options.append({
            'id': 'metadata-candidate',
            'label': album or 'Album cover',
            'subtitle': artist,
            'source': 'Music metadata',
            'preview_url': cover_url,
            'image_url': cover_url,
            'candidate': candidate,
        })
    if album or artist:
        search_results: list[dict[str, Any]] = []
        search_queries = [
            f'{artist} {album}'.strip(),
            album,
            f'{album} {artist}'.strip(),
        ]
        seen_queries: set[str] = set()
        for query in search_queries:
            query_key = query.casefold()
            if not query or query_key in seen_queries:
                continue
            seen_queries.add(query_key)
            try:
                search_results.extend(providers.search_media(query, limit=12))
            except Exception:
                continue
        for index, result in enumerate(search_results):
            result_cover = str(result.get('cover_url') or '').strip()
            if not result_cover or result_cover in seen_urls:
                continue
            seen_urls.add(result_cover)
            result_album = str(
                result.get('album_name') or result.get('name') or album
            )
            result_artists = result.get('artists') or []
            result_artist = ', '.join(
                str(value) for value in result_artists if value
            ) or str(result.get('artist') or artist)
            options.append({
                'id': f'search-{index}',
                'label': result_album or album or 'Album cover',
                'subtitle': result_artist,
                'source': result.get('source') or 'Search result',
                'preview_url': result_cover,
                'image_url': result_cover,
                'candidate': {
                    **candidate,
                    **result,
                    'album_name': album or result.get('album_name') or '',
                    'cover_url': result_cover,
                },
            })
            if len(options) >= 9:
                break
    return {
        'file': relative_file,
        'current': item.get('current'),
        'candidate': candidate or None,
        'options': options,
    }


async def _run_artist_tag_scan(
    limit: int, start: int, scan_all: bool = False
) -> None:
    if state.downloader is None:
        state.artist_tag_scan = {
            **state.artist_tag_scan,
            'status': 'error',
            'error': 'Downloader not ready',
        }
        return

    def progress(update: dict[str, Any]) -> None:
        items = _merge_items_by(
            list(state.artist_tag_scan.get('items') or []),
            list(update.get('items') or []),
            'file',
        )
        items = _exclude_completed_artist_tag_items(items)
        clean = _merge_items_by(
            list(state.artist_tag_scan.get('clean') or []),
            list(update.get('clean') or []),
            'file',
        )
        state.artist_tag_scan = {
            **state.artist_tag_scan,
            **update,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'status': 'scanning',
            'limit': limit,
        }

    try:
        download_dir = _active_download_dir()
        result = await run_in_io(
            metadata_repair.scan_grouped_artists,
            download_dir,
            1_000_000 if scan_all else limit,
            start,
            progress,
        )
        items = _merge_items_by(
            list(state.artist_tag_scan.get('items') or []),
            list(result.get('items') or []),
            'file',
        )
        items = _exclude_completed_artist_tag_items(items)
        clean = _merge_items_by(
            list(state.artist_tag_scan.get('clean') or []),
            list(result.get('clean') or []),
            'file',
        )
        state.artist_tag_scan = {
            **state.artist_tag_scan,
            **result,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'limit': limit,
            'status': 'done',
            'error': '',
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.exception('Artist tag scan failed')
        state.artist_tag_scan = {
            **state.artist_tag_scan,
            'status': 'error',
            'error': str(exc),
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }


@router.post('/api/metadata/artist-tags/scan')
async def start_artist_tag_scan(request: Request) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    try:
        limit = max(1, min(500, int(payload.get('limit', 100))))
    except (TypeError, ValueError):
        limit = 100
    reset = bool(payload.get('reset', False))
    scan_all = bool(payload.get('all', False))

    task = state.artist_tag_scan_task
    if task is not None and not task.done():
        return _artist_tag_scan_status()

    previous = state.artist_tag_scan
    start, continuing = _scan_resume_start(previous, reset, download_dir)
    previous_items = (
        _exclude_completed_artist_tag_items(previous.get('items') or [])
        if continuing
        else []
    )
    previous_clean = (previous.get('clean') or []) if continuing else []

    state.artist_tag_scan = {
        'status': 'scanning',
        'limit': limit,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': len(previous_items),
        'items': previous_items,
        'clean': previous_clean,
        'completed': previous.get('completed') or [],
        'error': '',
        'errors': [],
        'root': str(download_dir.resolve()),
        'next_offset': start,
        'complete': False,
        'started_at': datetime.now(timezone.utc).isoformat(),
    }
    state.artist_tag_scan_task = asyncio.create_task(
        _run_artist_tag_scan(limit, start, scan_all)
    )
    return _artist_tag_scan_status()


@router.get('/api/metadata/artist-tags/status')
def artist_tag_scan_status() -> dict[str, Any]:
    return _artist_tag_scan_status()


async def _run_artist_image_scan(
    limit: int,
    start: int,
    scan_all: bool = False,
) -> None:
    if state.downloader is None:
        state.artist_image_scan = {
            **state.artist_image_scan,
            'status': 'error',
            'error': 'Downloader not ready',
        }
        return

    def progress(update: dict[str, Any]) -> None:
        if 'items' in update:
            update = {
                **update,
                'items': _with_artist_image_preview(update['items']),
            }
        if 'clean' in update:
            update = {
                **update,
                'clean': _with_clean_artist_image_preview(update['clean']),
            }
        items = _merge_artist_image_items(
            list(state.artist_image_scan.get('items') or []),
            list(update.get('items') or []),
        )
        items = _exclude_completed_artist_images(items)
        clean = _merge_items_by(
            list(state.artist_image_scan.get('clean') or []),
            list(update.get('clean') or []),
            'file',
        )
        state.artist_image_scan = {
            **state.artist_image_scan,
            **update,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'status': 'scanning',
            'limit': limit,
        }

    try:
        download_dir = _active_download_dir()
        result = await run_in_io(
            metadata_repair.scan_artist_images,
            download_dir,
            1_000_000 if scan_all else limit,
            start,
            progress,
            _artist_folder_policy(),
        )
        result_items = _with_artist_image_preview(result.get('items') or [])
        items = _merge_artist_image_items(
            list(state.artist_image_scan.get('items') or []),
            result_items,
        )
        items = _exclude_completed_artist_images(items)
        clean = _merge_items_by(
            list(state.artist_image_scan.get('clean') or []),
            _with_clean_artist_image_preview(result.get('clean') or []),
            'file',
        )
        state.artist_image_scan = {
            **state.artist_image_scan,
            **result,
            'items': items,
            'clean': clean,
            'matched': len(items),
            'limit': limit,
            'status': 'done',
            'error': '',
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.exception('Artist image scan failed')
        state.artist_image_scan = {
            **state.artist_image_scan,
            'status': 'error',
            'error': str(exc),
            'finished_at': datetime.now(timezone.utc).isoformat(),
        }


@router.post('/api/metadata/artist-images/scan')
async def scan_artist_images(request: Request) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    try:
        limit = max(1, min(200, int(payload.get('limit', 50))))
    except (TypeError, ValueError):
        limit = 50
    reset = bool(payload.get('reset', False))
    scan_all = bool(payload.get('all', False))
    task = state.artist_image_scan_task
    if task is not None and not task.done():
        return dict(state.artist_image_scan)
    previous = state.artist_image_scan
    start, continuing = _scan_resume_start(previous, reset, download_dir)
    previous_items = (
        _exclude_completed_artist_images(previous.get('items') or [])
        if continuing
        else []
    )
    previous_clean = (previous.get('clean') or []) if continuing else []
    state.artist_image_scan = {
        'status': 'scanning',
        'limit': limit,
        'scanned': 0,
        'batch_scanned': 0,
        'total': 0,
        'matched': len(previous_items),
        'items': previous_items,
        'clean': previous_clean,
        'failed': previous.get('failed') or [],
        'completed': previous.get('completed') or [],
        'error': '',
        'root': str(download_dir.resolve()),
        'next_offset': start,
        'complete': False,
        'started_at': datetime.now(timezone.utc).isoformat(),
    }
    state.artist_image_scan_task = asyncio.create_task(
        _run_artist_image_scan(limit, start, scan_all)
    )
    return dict(state.artist_image_scan)


@router.get('/api/metadata/artist-images/status')
def artist_image_scan_status() -> dict[str, Any]:
    return dict(state.artist_image_scan)


def _artist_image_preview_url(item: dict[str, Any]) -> str:
    file = str(item.get('file') or '')
    artist_id = str(item.get('artist_id') or '')
    artist = str(item.get('artist') or '')
    return (
        '/api/metadata/artist-images/preview?'
        f'file={quote(file)}&artist_id={quote(artist_id)}&artist={quote(artist)}'
    )


def _artist_folder_preview_url(folder: str) -> str:
    return f'/api/metadata/artist-images/folder-preview?folder={quote(folder)}'


def _artist_candidate_preview_url(
    artist_name: str,
    *,
    file: str = '',
    folder: str = '',
    jellyfin_artist_id: str = '',
) -> str:
    params = {'artist': artist_name}
    if file:
        params['file'] = file
    if folder:
        params['folder'] = folder
    if jellyfin_artist_id:
        params['jellyfin_artist_id'] = jellyfin_artist_id
    return '/api/metadata/artist-images/candidate-preview?' + urlencode(params)


def _jellyfin_artist_preview_url(
    artist_name: str,
    *,
    jellyfin_artist_id: str,
) -> str:
    params = {
        'artist': artist_name,
        'jellyfin_artist_id': jellyfin_artist_id,
    }
    return '/api/metadata/artist-images/jellyfin-preview?' + urlencode(params)


def _musicbrainz_artist_preview_url(mbid: str) -> str:
    return '/api/metadata/artist-images/musicbrainz-preview?' + urlencode({
        'mbid': mbid
    })


_ALLOWED_REMOTE_IMAGE_HOST_SUFFIXES = (
    '.scdn.co',
    'spotifycdn.com',
    'mzstatic.com',
    'discogs.com',
    'dzcdn.net',
    'wikimedia.org',
    'wikipedia.org',
    'googleusercontent.com',
    'ggpht.com',
    'ytimg.com',
    'coverartarchive.org',
    'archive.org',
)


def _is_allowed_remote_image_url(url: str) -> bool:
    parsed = requests.utils.urlparse(str(url or '').strip())
    if parsed.scheme not in {'http', 'https'}:
        return False
    host = str(parsed.netloc or '').casefold()
    if not host:
        return False
    return any(
        host == suffix.lstrip('.') or host.endswith(suffix)
        for suffix in _ALLOWED_REMOTE_IMAGE_HOST_SUFFIXES
    )


def _remote_image_preview_url(url: str) -> str:
    return '/api/metadata/artist-images/remote-preview?' + urlencode({
        'url': url
    })


def _artist_image_option_preview_url(option: dict[str, Any]) -> str:
    image_url = str(option.get('image_url') or '').strip()
    if image_url:
        return _remote_image_preview_url(image_url)
    jellyfin_artist_id = str(option.get('jellyfin_artist_id') or '').strip()
    if jellyfin_artist_id:
        return _jellyfin_artist_preview_url(
            str(option.get('label') or ''),
            jellyfin_artist_id=jellyfin_artist_id,
        )
    mbid = str(option.get('mbid') or '').strip()
    if not mbid and str(option.get('id') or '').startswith('musicbrainz:'):
        mbid = str(option.get('id') or '').split(':', 1)[1].split(':', 1)[0]
    if mbid:
        return _musicbrainz_artist_preview_url(mbid)
    return ''


def _resolve_manual_artist_image_bytes(
    artist: dict[str, str],
    *,
    image_url: str = '',
    selected_option_id: str = '',
    discogs_token: str = '',
) -> tuple[bytes | None, str]:
    selected_option_id = str(selected_option_id or '').strip()
    if selected_option_id:
        data, source = artist_image_sources.resolve_artist_image_by_option_id(
            selected_option_id,
            artist['name'],
            discogs_token=discogs_token,
        )
        if data:
            return data, source

    image_url = str(image_url or '').strip()
    if image_url:
        if not _is_allowed_remote_image_url(image_url):
            raise HTTPException(
                status_code=400,
                detail='Selected image URL is not allowed',
            )
        data = artist_art.download_image_url(image_url)
        return (data, 'Selected image') if data else (None, '')

    jellyfin_artist_id = str(artist.get('jellyfin_artist_id') or '').strip()
    if jellyfin_artist_id:
        data = _fetch_jellyfin_artist_image_bytes(
            artist['name'],
            artist_id=jellyfin_artist_id,
        )
        return (data, 'Jellyfin') if data else (None, '')

    mbid = ''
    if selected_option_id.startswith('musicbrainz:'):
        mbid = selected_option_id.split(':', 1)[1].split(':', 1)[0].strip()
    if mbid:
        data = artist_art.artist_image_bytes(mbid)
        return (data, 'MusicBrainz') if data else (None, '')

    return None, ''


def _with_artist_image_preview(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            **item,
            'preview_url': item.get('preview_url')
            or _artist_image_preview_url(item),
        }
        for item in items
    ]


def _with_clean_artist_image_preview(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            **item,
            'preview_url': item.get('preview_url')
            or (
                _artist_folder_preview_url(str(item.get('folder')))
                if item.get('folder')
                else _artist_image_preview_url(item)
            ),
        }
        for item in items
    ]


def _artist_folder_image_response(folder: str, size: int = 0) -> Response:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir().resolve()
    try:
        target = (download_dir / folder).resolve()
        target.relative_to(download_dir)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail='Invalid folder') from exc
    if not target.is_dir():
        raise HTTPException(status_code=404, detail='Artist folder not found')
    image_paths = artist_art.artist_image_paths(target)
    if not image_paths:
        raise HTTPException(status_code=404, detail='Artist image not found')
    image = image_paths[0]
    try:
        data = image.read_bytes()
    except OSError as exc:
        raise HTTPException(
            status_code=404, detail='Artist image not found'
        ) from exc
    media_type = artist_art.media_type_for_image(data)
    size = max(0, int(size or 0))
    if size > 0:
        resized = cover_art_resize(data, size)
        if resized is not None:
            data = resized
            media_type = 'image/jpeg'
    return Response(
        content=data,
        media_type=media_type,
        headers={
            'Cache-Control': 'public, max-age=86400',
            'Access-Control-Allow-Origin': '*',
            'Cross-Origin-Resource-Policy': 'cross-origin',
            'ETag': f'"{int(image.stat().st_mtime)}"',
        },
    )


@router.get('/api/metadata/artist-images/folder-preview')
def artist_folder_image_preview(
    folder: str = Query(...), size: int = 0
) -> Response:
    return _artist_folder_image_response(folder, size)


@router.get('/api/metadata/artist-images/preview')
def artist_image_preview(
    file: str = Query(...),
    artist_id: str = Query(...),
    artist: str = Query(...),
) -> Response:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        path = metadata_repair.safe_library_path(
            download_dir,
            file,
        )
        data, _source = artist_art.artist_or_fallback_image(
            artist_id,
            path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail='File not found') from exc
    except Exception as exc:
        logger.exception('Artist image preview failed for {}', file)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if not data:
        raise HTTPException(status_code=404, detail='Preview not available')
    return Response(
        content=data,
        media_type=artist_art.media_type_for_image(data),
        headers={'Cache-Control': 'no-store'},
    )


@router.get('/api/metadata/artist-images/remote-preview')
def artist_remote_image_preview(url: str = Query(...)) -> Response:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    if not _is_allowed_remote_image_url(url):
        raise HTTPException(status_code=400, detail='Image URL is not allowed')
    data = artist_art.download_image_url(url)
    if not data:
        raise HTTPException(status_code=404, detail='Preview not available')
    return Response(
        content=data,
        media_type=artist_art.media_type_for_image(data),
        headers={'Cache-Control': 'no-store'},
    )


@router.get('/api/metadata/artist-images/jellyfin-preview')
def artist_jellyfin_image_preview(
    artist: str = Query(...),
    jellyfin_artist_id: str = Query(...),
) -> Response:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    artist_name = str(artist or '').strip()
    artist_id = str(jellyfin_artist_id or '').strip()
    if not artist_name or not artist_id:
        raise HTTPException(
            status_code=400,
            detail='artist and jellyfin_artist_id are required',
        )
    data = _fetch_jellyfin_artist_image_bytes(
        artist_name,
        artist_id=artist_id,
    )
    if not data:
        raise HTTPException(status_code=404, detail='Preview not available')
    return Response(
        content=data,
        media_type=artist_art.media_type_for_image(data),
        headers={'Cache-Control': 'no-store'},
    )


@router.get('/api/metadata/artist-images/musicbrainz-preview')
def artist_musicbrainz_image_preview(mbid: str = Query(...)) -> Response:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    mbid = str(mbid or '').strip()
    if not mbid:
        raise HTTPException(status_code=400, detail='mbid is required')
    data = artist_art.artist_image_bytes(mbid)
    if not data:
        raise HTTPException(status_code=404, detail='Preview not available')
    return Response(
        content=data,
        media_type=artist_art.media_type_for_image(data),
        headers={'Cache-Control': 'no-store'},
    )


@router.get('/api/metadata/artist-images/options')
def artist_image_options_list(
    artist: str = Query(...),
    file: str = Query(''),
    folder: str = Query(''),
    jellyfin_artist_id: str = Query(''),
) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    artist_name = str(artist or '').strip()
    if not artist_name:
        raise HTTPException(status_code=400, detail='artist is required')

    download_dir = _active_download_dir()
    file, folder = _resolve_artist_image_repair_paths(
        download_dir,
        artist_name,
        str(file or '').strip(),
        str(folder or '').strip(),
    )
    discogs_token = str(state.settings.get('discogs_token') or '').strip()
    options = artist_image_options.collect_artist_image_options(
        artist_name,
        discogs_token=discogs_token,
        jellyfin_artist_id=str(jellyfin_artist_id or '').strip(),
        jellyfin_label=artist_name,
    )
    payload_options: list[dict[str, Any]] = []
    for option in options:
        payload_options.append({
            **option,
            'preview_url': _artist_image_option_preview_url(option),
        })
    return {
        'artist': artist_name,
        'file': file,
        'folder': folder,
        'options': payload_options,
    }


@router.get('/api/metadata/artist-images/candidate-preview')
def artist_candidate_image_preview(
    artist: str = Query(...),
    file: str = Query(''),
    folder: str = Query(''),
    jellyfin_artist_id: str = Query(''),
) -> Response:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    artist_name = str(artist or '').strip()
    if not artist_name:
        raise HTTPException(status_code=400, detail='artist is required')

    download_dir = _active_download_dir()
    file, folder = _resolve_artist_image_repair_paths(
        download_dir,
        artist_name,
        str(file or '').strip(),
        str(folder or '').strip(),
    )
    path: Path | None = None
    if file:
        try:
            path = metadata_repair.safe_library_path(download_dir, file)
        except (ValueError, FileNotFoundError):
            path = None

    artist_info = {
        'id': '',
        'name': artist_name,
        'jellyfin_artist_id': str(jellyfin_artist_id or '').strip(),
    }
    if artist_info['jellyfin_artist_id']:
        image = _fetch_jellyfin_artist_image_bytes(
            artist_name,
            artist_id=artist_info['jellyfin_artist_id'],
        )
        if image:
            return Response(
                content=image,
                media_type=artist_art.media_type_for_image(image),
                headers={'Cache-Control': 'no-store'},
            )

    fetchers = _artist_image_fetchers()
    data, _source = metadata_repair.fetch_artist_image_bytes(
        path,
        artist_info,
        image_fetchers=fetchers,
    )
    if not data:
        raise HTTPException(status_code=404, detail='Preview not available')
    return Response(
        content=data,
        media_type=artist_art.media_type_for_image(data),
        headers={'Cache-Control': 'no-store'},
    )


@router.post('/api/metadata/artist-images/apply')
async def apply_artist_image(request: Request) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail='Invalid JSON') from exc
    file = str(payload.get('file') or '').strip()
    artist = {
        'id': str(payload.get('artist_id') or '').strip(),
        'name': str(payload.get('artist') or '').strip(),
        'jellyfin_artist_id': str(
            payload.get('jellyfin_artist_id') or ''
        ).strip(),
    }
    folder = str(payload.get('folder') or '').strip()
    image_url = str(payload.get('image_url') or '').strip()
    selected_option_id = str(payload.get('selected_option_id') or '').strip()
    if not artist['name']:
        raise HTTPException(status_code=400, detail='artist is required')
    file, folder = _resolve_artist_image_repair_paths(
        download_dir,
        artist['name'],
        file,
        folder,
    )
    if not file and not folder:
        raise HTTPException(
            status_code=400,
            detail='file or folder is required',
        )
    try:
        if image_url or selected_option_id:
            discogs_token = str(
                state.settings.get('discogs_token') or ''
            ).strip()
            image_data, _source = _resolve_manual_artist_image_bytes(
                artist,
                image_url=image_url,
                selected_option_id=selected_option_id,
                discogs_token=discogs_token,
            )
            if not image_data:
                raise ValueError(
                    'No artist image found from Jellyfin or online sources'
                )
            result = metadata_repair.repair_artist_image_bytes(
                download_dir,
                file,
                artist,
                image_data,
                target_folder=folder,
            )
        else:
            result = metadata_repair.repair_artist_image(
                download_dir,
                file,
                artist,
                artist_folder_policy=_artist_folder_policy(),
                target_folder=folder,
                image_fetchers=_artist_image_fetchers(),
            )
        image_path = next(
            (
                download_dir / relative
                for relative in (
                    result.get('verified') or result.get('saved') or []
                )
                if relative
            ),
            None,
        )
        if image_path is not None and image_path.is_file():
            sync = _sync_artist_image_to_jellyfin(
                artist['name'],
                image_path.read_bytes(),
                artist_id=artist.get('jellyfin_artist_id') or '',
            )
            result['jellyfin_sync'] = sync
        completed = list(state.artist_image_scan.get('completed') or [])
        completed.append(result)
        result_keys = _completed_artist_image_keys()
        result_keys.update(_completed_artist_image_keys_for_result(result))
        items = [
            item
            for item in state.artist_image_scan.get('items') or []
            if _artist_image_item_key(item) not in result_keys
        ]
        state.artist_image_scan = {
            **state.artist_image_scan,
            'items': items,
            'matched': len(items),
            'completed': completed,
        }
        detail = ', '.join(result.get('verified') or result.get('saved') or [])
        _add_repair_log(
            'artist_image',
            'success',
            result.get('artist') or file,
            detail,
            result=result,
        )
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail='File not found') from exc
    except ValueError as exc:
        _add_repair_log('artist_image', 'failed', artist['name'], str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception('Artist image repair failed for {}', file)
        _add_repair_log('artist_image', 'failed', artist['name'], str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post('/api/metadata/apply')
async def apply_metadata(request: Request) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail='Invalid JSON') from exc
    file = str(payload.get('file') or '').strip()
    if not file:
        raise HTTPException(status_code=400, detail='file is required')
    candidate = payload.get('candidate')
    if candidate is not None and not isinstance(candidate, dict):
        raise HTTPException(
            status_code=400, detail='candidate must be an object'
        )
    try:
        result = metadata_repair.repair_file(
            download_dir,
            file,
            candidate=candidate,
            artist_folder_policy=_artist_folder_policy(),
        )
        completed = list(state.metadata_scan.get('completed') or [])
        completed.append(result)
        items = [
            item
            for item in state.metadata_scan.get('items') or []
            if str(item.get('file') or '') != result.get('file')
        ]
        state.metadata_scan = {
            **state.metadata_scan,
            'items': items,
            'matched': len(items),
            'completed': completed,
        }
        _add_repair_log('metadata', 'success', file, result=result)
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail='File not found') from exc
    except ValueError as exc:
        _add_repair_log('metadata', 'failed', file, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception('Metadata repair failed for {}', file)
        _add_repair_log('metadata', 'failed', file, str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post('/api/metadata/album-images/apply')
async def apply_album_image(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    file = str(payload.get('file') or '').strip()
    files = [
        str(item).strip()
        for item in (payload.get('files') or [])
        if str(item).strip()
    ]
    candidate = payload.get('candidate')
    if not file:
        raise HTTPException(status_code=400, detail='File is required')
    target_files = list(dict.fromkeys([file, *files]))

    def repair_targets() -> list[dict[str, Any]]:
        return [
            metadata_repair.repair_album_image(
                _active_download_dir(),
                target_file,
                candidate if isinstance(candidate, dict) else None,
            )
            for target_file in target_files
        ]

    try:
        results = await run_in_io(repair_targets)
        result = results[0]
        clear_cover_cache()
        invalidate_library_files_cache()
        notify_library_changed()
        completed = list(state.album_image_scan.get('completed') or [])
        completed = [*results, *completed]
        target_set = set(target_files)
        items = [
            item
            for item in state.album_image_scan.get('items') or []
            if item.get('file') not in target_set
        ]
        state.album_image_scan = {
            **state.album_image_scan,
            'items': items,
            'matched': len(items),
            'completed': completed,
        }
        _add_repair_log('album_image', 'success', file, result=result)
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception('Album image repair failed for {}', file)
        _add_repair_log('album_image', 'failed', file, str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post('/api/metadata/artist-tags/apply')
async def apply_artist_tags(request: Request) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail='Invalid JSON') from exc
    file = str(payload.get('file') or '').strip()
    if not file:
        raise HTTPException(status_code=400, detail='file is required')
    artists = payload.get('artists')
    if artists is not None and not isinstance(artists, list):
        raise HTTPException(status_code=400, detail='artists must be a list')
    try:
        result = metadata_repair.repair_grouped_artists(
            download_dir,
            file,
            artists=artists,
        )
        completed = list(state.artist_tag_scan.get('completed') or [])
        completed.append(result)
        items = [
            item
            for item in state.artist_tag_scan.get('items') or []
            if str(item.get('file') or '') not in {file, result.get('file')}
        ]
        state.artist_tag_scan = {
            **state.artist_tag_scan,
            'items': items,
            'matched': len(items),
            'completed': completed,
        }
        _add_repair_log('artist_tags', 'success', file, result=result)
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail='File not found') from exc
    except ValueError as exc:
        _add_repair_log('artist_tags', 'failed', file, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception('Artist tag repair failed for {}', file)
        _add_repair_log('artist_tags', 'failed', file, str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get('/api/metadata/repair-log')
def metadata_repair_log(limit: int = Query(50)) -> list[dict[str, Any]]:
    return state.repair_log[: max(1, min(100, limit))]


@router.get('/api/album/youtube')
def youtube_album_endpoint(
    browse_id: str = Query(...),
) -> list[dict[str, Any]]:
    tracks = providers.album_tracks_from_browse_id(browse_id)
    if not tracks:
        raise HTTPException(
            status_code=404, detail='No tracks found for this album'
        )
    return tracks


@router.get('/api/song/url')
def song_url_endpoint(url: str = Query(...)):
    return _resolve_url(url)


@router.get('/api/url')
def url_endpoint(url: str = Query(...)):
    return _resolve_url(url)


@router.get('/api/preview')
def preview_endpoint(url: str = Query(...)) -> dict[str, Any]:
    parsed = spotify.parse_spotify_url(url)
    if parsed is None:
        raise HTTPException(status_code=400, detail='Invalid Spotify URL')
    kind, _sid = parsed
    resolved = _resolve_url(url)
    tracks = resolved if isinstance(resolved, list) else [resolved]
    return {'type': kind, 'tracks': tracks}


@router.post('/api/preview/youtube')
def youtube_preview_endpoint(
    song: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    video_id, match = providers.find_match(song)
    if not video_id:
        raise HTTPException(
            status_code=404,
            detail='No YouTube Music preview fallback found',
        )
    preview = providers._result_to_song(match or {'videoId': video_id}) or {
        'song_id': video_id,
        'source': 'youtube',
        'url': f'https://music.youtube.com/watch?v={video_id}',
    }
    return {
        'video_id': video_id,
        'embed_url': f'https://www.youtube.com/embed/{video_id}',
        'track': preview,
    }


@router.post('/api/preview/audio')
def audio_preview_endpoint(song: dict[str, Any] = Body(...)) -> dict[str, Any]:
    try:
        return preview_audio_for_song(song)
    except Exception as exc:
        logger.exception('Failed to resolve preview audio for {}', song)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _resolve_url(url: str):
    parsed = spotify.parse_spotify_url(url)
    if parsed is None:
        raise HTTPException(status_code=400, detail='Invalid Spotify URL')
    kind, sid = parsed
    try:
        if kind == 'track':
            return spotify.track_from_id(sid)
        if kind == 'album':
            return spotify.album_tracks_from_id(sid)
        if kind == 'playlist':
            return spotify.playlist_tracks_from_id(sid)
        if kind == 'artist':
            return spotify.artist_tracks_from_id(sid)
    except Exception as exc:
        logger.exception('Failed to resolve Spotify URL {}', url)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    raise HTTPException(
        status_code=400, detail=f'Unsupported entity type: {kind}'
    )


def _merge_client_track_hints(
    base: dict[str, Any],
    hints: Optional[dict[str, Any]],
) -> None:
    """Copy tagging fields from the client-resolved Spotify row.

    ``POST /api/download/url`` re-fetches metadata from the URL only, which loses
    ``track_number`` for rows that came from an album/playlist browse.
    """

    if not isinstance(hints, dict) or not hints:
        return
    tn = hints.get('track_number')
    if tn is not None:
        try:
            iv = int(tn)
        except (TypeError, ValueError):
            pass
        else:
            if iv > 0:
                base['track_number'] = iv
    tt = hints.get('album_track_total')
    if tt is not None:
        try:
            tv = int(tt)
        except (TypeError, ValueError):
            pass
        else:
            if tv > 0:
                base['album_track_total'] = tv
    rd = hints.get('release_date')
    if isinstance(rd, str) and rd.strip():
        base['release_date'] = rd.strip()
    yr = hints.get('year')
    if isinstance(yr, str) and yr.strip():
        base['year'] = yr.strip()

    def _fill(key: str) -> None:
        if str(base.get(key) or '').strip():
            return
        value = hints.get(key)
        if isinstance(value, str) and value.strip():
            base[key] = value.strip()
        elif isinstance(value, list) and value:
            base[key] = value

    for field in ('name', 'title', 'album_name', 'cover_url', 'artist'):
        _fill(field)
    if not (base.get('artists') or []):
        hinted = hints.get('artists')
        if isinstance(hinted, list) and hinted:
            base['artists'] = hinted
        elif isinstance(hinted, str) and hinted.strip():
            base['artists'] = [hinted.strip()]


def _song_for_download(url: str) -> dict[str, Any]:
    parsed = spotify.parse_spotify_url(url)
    if parsed is not None:
        kind, sid = parsed
        if kind == 'track':
            return spotify.track_from_id(sid)
        raise HTTPException(
            status_code=400,
            detail='Only Spotify track URLs are supported here',
        )
    if 'youtube.com' in url or 'youtu.be' in url or 'music.youtube' in url:
        match = re.search(r'(?:v=|youtu\.be/)([A-Za-z0-9_-]{6,})', url)
        if not match:
            raise HTTPException(status_code=400, detail='Invalid YouTube URL')
        return providers.song_from_video_id(match.group(1))
    raise HTTPException(status_code=400, detail='Unsupported URL')


def _register_job(
    song: dict[str, Any],
    status: str = 'queued',
    history_id: Optional[int] = None,
) -> str:
    song_id = str(song.get('song_id') or song.get('url') or id(song))
    state.download_jobs[song_id] = {
        'song': song,
        'status': status,
        'progress': 0,
        'message': '',
        'filename': None,
        'history_id': history_id,
    }
    return song_id


def _pending_download_job_count() -> int:
    return sum(
        1
        for job in state.download_jobs.values()
        if job.get('status') in {'queued', 'downloading'}
    )


def _ensure_download_queue_capacity(additional: int) -> None:
    count = max(0, int(additional or 0))
    if count <= 0:
        return
    pending = _pending_download_job_count()
    remaining = MAX_PENDING_DOWNLOAD_JOBS - pending
    if count > remaining:
        raise HTTPException(
            status_code=429,
            detail=(
                f'Download queue is full. {pending} pending, '
                f'{remaining} slots available.'
            ),
        )


def _duplicate_claim_keys(song: dict[str, Any]) -> list[str]:
    mode = normalize_duplicate_match_mode(
        (state.downloader.duplicate_match_mode if state.downloader else None)
        or state.settings.get('duplicate_match_mode')
    )
    keys: list[str] = []
    spotify_id, youtube_id, mb_id = song_identity_ids(song)
    if spotify_id:
        keys.append(f'spotify:{spotify_id}')
    if youtube_id:
        keys.append(f'youtube:{youtube_id}')
    if mb_id:
        keys.append(f'mb:{mb_id}')
    artist_key, title_key, album_key = song_meta_keys(song)
    if artist_key and title_key:
        if mode == 'album' and album_key:
            keys.append(f'meta:{artist_key}:{title_key}:{album_key}')
        else:
            keys.append(f'meta:{artist_key}:{title_key}')
    # Preserve order while dropping empties/duplicates.
    seen: set[str] = set()
    ordered: list[str] = []
    for key in keys:
        if key and key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def _claim_download_identity(song: dict[str, Any]) -> tuple[list[str], bool]:
    """Reserve in-flight identity keys. Returns ``(keys, already_claimed)``."""

    keys = _duplicate_claim_keys(song)
    if not keys:
        return [], False
    with state.active_download_keys_lock:
        if any(key in state.active_download_keys for key in keys):
            return keys, True
        state.active_download_keys.update(keys)
    return keys, False


def _release_download_identity(keys: list[str]) -> None:
    if not keys:
        return
    with state.active_download_keys_lock:
        for key in keys:
            state.active_download_keys.discard(key)


async def _run_download(
    song: dict[str, Any],
    song_id: str,
    subdir: Optional[str] = None,
    history_id: Optional[int] = None,
    skip_duplicates: bool = True,
    stem_index: Optional[dict[str, list[Path]]] = None,
) -> Optional[str]:
    """Run a single download to completion, updating jobs state and broadcasting WS events."""

    if state.downloader is None:
        raise RuntimeError('Downloader not ready')
    _active_download_dir()

    loop = state.loop or asyncio.get_running_loop()
    job = state.download_jobs.get(song_id)
    if job is None:
        song_id = _register_job(song, status='downloading')
        job = state.download_jobs[song_id]
    else:
        job['status'] = 'downloading'

    if history_id is None:
        history_id = job.get('history_id')
    if history_id is None and state.history_db is not None:
        history_id = state.history_db.create(song, status='downloading')
        job['history_id'] = history_id
    if history_id is not None and state.history_db is not None:
        state.history_db.mark_running(history_id)

    claimed_keys: list[str] = []
    try:
        if skip_duplicates:
            existing = await asyncio.to_thread(
                lambda: state.downloader.duplicate_filename_for(
                    song, subdir=subdir, stem_index=stem_index
                )
            )
            if existing:
                job['status'] = 'done'
                job['filename'] = existing
                job['progress'] = 100
                job['message'] = 'Already downloaded'
                if history_id is not None and state.history_db is not None:
                    state.history_db.mark_skipped(history_id, existing)
                await _broadcast_history_changed(history_id)
                await state.connections.broadcast({
                    'song': song,
                    'progress': 100,
                    'message': 'Already downloaded',
                    'status': 'done',
                    'filename': existing,
                    **_history_item_for_ws(history_id),
                })
                _drop_queue_job(song_id)
                return existing

            claimed_keys, already_claimed = _claim_download_identity(song)
            if already_claimed:
                job['status'] = 'done'
                job['progress'] = 100
                job['message'] = 'Already downloading'
                if history_id is not None and state.history_db is not None:
                    state.history_db.mark_skipped(history_id, '')
                await _broadcast_history_changed(history_id)
                await state.connections.broadcast({
                    'song': song,
                    'progress': 100,
                    'message': 'Already downloading',
                    'status': 'done',
                    **_history_item_for_ws(history_id),
                })
                _drop_queue_job(song_id)
                return None

        await state.connections.broadcast({
            'song': song,
            'progress': 0,
            'message': '',
            'status': 'downloading',
        })

        last_progress_broadcast = {'at': 0.0, 'pct': -1.0, 'message': ''}

        def progress(pct: float, message: str) -> None:
            j = state.download_jobs.get(song_id)
            if j:
                j['progress'] = pct
                j['message'] = message
            now = time.monotonic()
            previous_pct = float(last_progress_broadcast['pct'])
            progress_delta = abs(float(pct) - previous_pct)
            message_changed = message != last_progress_broadcast['message']
            enough_time = (
                now - float(last_progress_broadcast['at'])
                >= DOWNLOAD_PROGRESS_MIN_INTERVAL
            )
            important_progress = pct >= 100 or progress_delta >= 10
            if (
                not important_progress
                and progress_delta < DOWNLOAD_PROGRESS_MIN_DELTA
                and not (message_changed and enough_time)
                and not enough_time
            ):
                return
            last_progress_broadcast.update({
                'at': now,
                'pct': pct,
                'message': message,
            })
            asyncio.run_coroutine_threadsafe(
                state.connections.broadcast({
                    'song': song,
                    'progress': pct,
                    'message': message,
                    'status': 'downloading',
                }),
                loop,
            )

        sem = state.download_semaphore
        try:
            async with sem if sem is not None else contextlib.nullcontext():
                filename = await loop.run_in_executor(
                    state.download_executor,
                    lambda: state.downloader.download(
                        song, progress, subdir=subdir
                    ),
                )
        except Exception as exc:
            logger.exception('Download failed for {}', song_id)
            job['status'] = 'error'
            job['message'] = f'Error: {exc}'
            if history_id is not None and state.history_db is not None:
                state.history_db.mark_error(history_id, str(exc))
            await _broadcast_history_changed(history_id)
            await state.connections.broadcast({
                'song': song,
                'progress': 0,
                'message': f'Error: {exc}',
                'status': 'error',
                **_history_item_for_ws(history_id),
            })
            _drop_queue_job(song_id)
            raise

        job['status'] = 'done'
        job['filename'] = filename
        job['progress'] = 100
        if history_id is not None and state.history_db is not None:
            state.history_db.mark_done(history_id, filename)
        notify_library_changed()
        await _broadcast_history_changed(history_id)
        await state.connections.broadcast({
            'song': song,
            'progress': 100,
            'message': 'Done',
            'status': 'done',
            'filename': filename,
            **_history_item_for_ws(history_id),
        })
        _drop_queue_job(song_id)
        return filename
    finally:
        _release_download_identity(claimed_keys)


@router.post('/api/download/url')
async def download_endpoint(
    url: str = Query(...),
    client_id: str = Query(''),
    client_hints: Optional[dict[str, Any]] = Body(None),
):
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')

    song = _song_for_download(url)
    tn_before = song.get('track_number')
    yr_before = song.get('year') or song.get('release_date')
    _merge_client_track_hints(song, client_hints)
    logger.debug(
        'download/url: url={} body={} tn_before={!r} tn_after={!r} '
        'date_before={!r} date_after_year={!r} date_after_rd={!r}',
        url[:140],
        'json' if isinstance(client_hints, dict) else 'none',
        tn_before,
        song.get('track_number'),
        yr_before,
        song.get('year'),
        song.get('release_date'),
    )
    _ensure_download_queue_capacity(1)
    song_id = _register_job(song, status='downloading')
    history_id = (
        state.history_db.create(song, status='downloading', source_url=url)
        if state.history_db is not None
        else None
    )
    if history_id is not None:
        state.download_jobs[song_id]['history_id'] = history_id
        await _broadcast_history_changed(history_id)

    try:
        filename = await _run_download(song, song_id, history_id=history_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return filename


async def _process_batch(
    songs: list[dict[str, Any]],
    job_ids: list[str],
    history_ids: list[Optional[int]],
    playlist_url: str,
    generate_m3u: bool,
) -> None:
    # Resolve the playlist name up-front so all tracks land in a single,
    # per-playlist sub-folder. Loose batches (e.g. albums or unrelated
    # tracks) keep the legacy flat layout under download_dir.
    playlist_subdir: Optional[str] = None
    playlist_name: Optional[str] = None
    parsed = spotify.parse_spotify_url(playlist_url) if playlist_url else None
    if parsed is not None and parsed[0] == 'playlist':
        try:
            playlist_name, _ = await asyncio.to_thread(
                spotify.playlist_info_and_tracks, parsed[1]
            )
            playlist_subdir = _download_playlist_subdir(playlist_name)
        except Exception:
            logger.exception(
                'Failed to resolve playlist name for {}', playlist_url
            )

    stem_index = None
    if state.downloader is not None:
        stem_index = await asyncio.to_thread(
            state.downloader.build_audio_stem_index
        )

    async def _bounded(
        song: dict[str, Any],
        song_id: str,
        history_id: Optional[int],
    ) -> dict[str, Any]:
        try:
            filename = await _run_download(
                song,
                song_id,
                subdir=playlist_subdir,
                history_id=history_id,
                stem_index=stem_index,
            )
        except Exception:
            filename = None
        return {'song': song, 'filename': filename}

    results = await asyncio.gather(
        *[
            _bounded(s, sid, hid)
            for s, sid, hid in zip(songs, job_ids, history_ids)
        ],
        return_exceptions=False,
    )

    if not (generate_m3u and playlist_subdir and playlist_name):
        return

    entries: list[dict[str, Any]] = []
    for r in results:
        if not r or not r.get('filename'):
            continue
        s = r['song']
        entries.append({
            'filename': r['filename'],
            'title': s.get('name') or '',
            'artist': ', '.join(s.get('artists') or []),
            'duration': s.get('duration') or 0,
        })
    if not entries:
        return

    # When organize_by_artist is on, songs land in per-artist folders instead
    # of the playlist subfolder, so the M3U must go to the legacy Playlists/
    # directory (playlist_subdir=None) where relative paths still resolve.
    organize = bool(state.downloader and state.downloader.organize_by_artist)
    try:
        download_dir = _active_download_dir()
        await asyncio.to_thread(
            m3u.write_m3u,
            download_dir,
            playlist_name,
            entries,
            playlist_subdir=None if organize else playlist_subdir,
        )
    except Exception:
        logger.exception('Failed to write M3U for {}', playlist_url)


@router.post('/api/download/batch')
async def download_batch_endpoint(request: Request) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')

    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail='Invalid JSON') from exc

    songs = payload.get('songs') or []
    if not isinstance(songs, list) or not songs:
        raise HTTPException(
            status_code=400, detail='songs must be a non-empty list'
        )
    valid_input_count = sum(1 for song in songs if isinstance(song, dict))
    _ensure_download_queue_capacity(valid_input_count)
    playlist_url = str(payload.get('playlist_url') or '')
    generate_m3u = bool(payload.get('generate_m3u', True))

    valid_songs: list[dict[str, Any]] = []
    job_ids: list[str] = []
    history_ids: list[Optional[int]] = []
    for song in songs:
        if not isinstance(song, dict):
            continue
        history_id = (
            state.history_db.create(song, status='queued')
            if state.history_db is not None
            else None
        )
        song_id = _register_job(song, status='queued', history_id=history_id)
        valid_songs.append(song)
        job_ids.append(song_id)
        history_ids.append(history_id)
        await state.connections.broadcast({
            'song': song,
            'progress': 0,
            'message': '',
            'status': 'queued',
            **_history_item_for_ws(history_id),
        })

    if valid_songs:
        await _broadcast_history_changed(
            history_ids[-1] if history_ids else None
        )

    if not valid_songs:
        raise HTTPException(status_code=400, detail='No valid songs in batch')

    task = asyncio.create_task(
        _process_batch(
            valid_songs, job_ids, history_ids, playlist_url, generate_m3u
        )
    )

    def _log_batch_failure(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.opt(exception=exc).error('Batch processing crashed')

    task.add_done_callback(_log_batch_failure)
    return {'job_ids': job_ids, 'count': len(job_ids)}


@router.get('/api/queue')
def get_queue() -> list[dict[str, Any]]:
    return [
        job
        for job in state.download_jobs.values()
        if job.get('status') in {'queued', 'downloading'}
    ]


@router.delete('/api/queue')
def clear_queue() -> dict:
    state.download_jobs.clear()
    return {'cleared': True}


@router.delete('/api/queue/item')
def remove_queue_item(song_id: str = Query(...)) -> dict:
    if song_id in state.download_jobs:
        del state.download_jobs[song_id]
        return {'removed': True}
    return {'removed': False}


@router.get('/api/history')
async def list_history(
    limit: int = Query(500),
    include_active: bool = Query(False),
    reconcile: bool = Query(True),
) -> list[dict[str, Any]]:
    if state.history_db is None:
        return []
    if reconcile:
        await _maybe_reconcile_download_history()
    return state.history_db.list(
        limit=limit,
        terminal_only=not include_active,
    )


@router.post('/api/history/reconcile')
async def reconcile_history(
    interrupt_minutes: int = Query(15, ge=0, le=24 * 60),
) -> dict[str, Any]:
    stats = await asyncio.to_thread(
        _reconcile_download_history_sync,
        timedelta(minutes=interrupt_minutes),
    )
    if any(stats.values()):
        await _broadcast_history_changed(None)
    return stats


@router.delete('/api/history')
async def clear_history() -> dict:
    if state.history_db is not None:
        state.history_db.clear()
    await _broadcast_history_changed(None)
    return {'cleared': True}


@router.delete('/api/history/{history_id}')
async def delete_history_item(history_id: int) -> dict[str, Any]:
    if state.history_db is None:
        raise HTTPException(status_code=500, detail='History not ready')
    deleted = state.history_db.delete(history_id)
    if not deleted:
        raise HTTPException(status_code=404, detail='History item not found')
    await _broadcast_history_changed(None)
    return {'deleted': True, 'id': history_id}


@router.post('/api/history/{history_id}/delete')
async def delete_history_item_post(history_id: int) -> dict[str, Any]:
    """Delete history through clients that cannot reliably send DELETE."""
    return await delete_history_item(history_id)


@router.post('/api/history/{history_id}/retry')
async def retry_history_item(history_id: int) -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    if state.history_db is None:
        raise HTTPException(status_code=500, detail='History not ready')

    item = state.history_db.get(history_id)
    if item is None:
        raise HTTPException(status_code=404, detail='History item not found')

    song = item.get('song')
    if not isinstance(song, dict) or not song:
        raise HTTPException(status_code=400, detail='History item has no song')

    song_id = _register_job(song, status='queued', history_id=history_id)
    state.history_db.mark_running(history_id)
    await state.connections.broadcast({
        'song': song,
        'progress': 0,
        'message': 'Queued',
        'status': 'queued',
        **_history_item_for_ws(history_id),
    })
    await _broadcast_history_changed(history_id)

    async def _retry() -> None:
        try:
            await _run_download(song, song_id, history_id=history_id)
        except Exception:
            pass

    task = asyncio.create_task(_retry())

    def _log_retry_failure(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.opt(exception=exc).error('History retry crashed')

    task.add_done_callback(_log_retry_failure)
    return {'job_id': song_id, 'history_id': history_id}


@router.post('/api/playlist/m3u')
async def write_playlist_m3u_endpoint(request: Request) -> dict[str, Any]:
    """Write an M3U for the playlist after the per-track downloads.

    The frontend POSTs ``{playlist_url, tracks: [{filename, title,
    artist, duration}, ...]}``. The playlist name is resolved
    server-side via :func:`spotify.playlist_info_and_tracks` so the
    existing ``/api/song/url`` shape stays untouched.
    """

    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail='Invalid JSON') from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail='Invalid payload')

    playlist_url = str(payload.get('playlist_url') or '').strip()
    if not playlist_url:
        raise HTTPException(status_code=400, detail='Missing playlist_url')
    parsed = spotify.parse_spotify_url(playlist_url)
    if parsed is None or parsed[0] != 'playlist':
        raise HTTPException(
            status_code=400, detail='Not a Spotify playlist URL'
        )

    tracks = payload.get('tracks') or []
    if not isinstance(tracks, list):
        raise HTTPException(status_code=400, detail='tracks must be a list')

    try:
        playlist_name, _ = await asyncio.to_thread(
            spotify.playlist_info_and_tracks, parsed[1]
        )
    except Exception as exc:
        logger.exception('Failed to resolve playlist {}', playlist_url)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    entries = [t for t in tracks if isinstance(t, dict)]
    playlist_subdir = _download_playlist_subdir(playlist_name)
    organize = bool(state.downloader and state.downloader.organize_by_artist)
    download_dir = _active_download_dir()
    target, kept = m3u.write_m3u(
        download_dir,
        playlist_name,
        entries,
        playlist_subdir=None if organize else playlist_subdir,
    )
    if target is None:
        raise HTTPException(
            status_code=400, detail='No tracks resolved to a file on disk'
        )
    return {'path': str(target), 'count': kept}


def _require_cookies_store() -> CookiesStore:
    if state.cookies_store is None:
        raise HTTPException(
            status_code=503, detail='Cookie storage is not ready yet'
        )
    return state.cookies_store


def _cookies_write_forbidden(store: CookiesStore) -> Optional[str]:
    """Return an error detail when the UI must not replace the jar."""

    if store.is_locked() and not store.is_replaceable():
        return (
            'Cookies are configured through DOWNTIFY_COOKIES_FILE and that '
            'path is not writable. Mount it without :ro, or unset the '
            'variable to manage cookies in /data instead.'
        )
    return None


@router.get('/api/cookies')
def get_cookies_endpoint(request: Request) -> dict[str, Any]:
    """Current cookie configuration, for the settings UI.

    ``locked`` means ``DOWNTIFY_COOKIES_FILE`` is set. ``replaceable`` means
    the UI may still overwrite that path when it is writable. Delete stays
    blocked while locked.
    """
    _require_admin(request)
    return _require_cookies_store().status()


@router.post('/api/cookies')
async def upload_cookies_endpoint(request: Request) -> dict[str, Any]:
    """Store an uploaded Netscape ``cookies.txt``, replacing any previous one.

    The body is the raw file rather than a multipart form so Downtify
    doesn't need ``python-multipart`` just for this — a cookies.txt is
    plain text and never large.
    """
    _require_admin(request)
    store = _require_cookies_store()
    forbidden = _cookies_write_forbidden(store)
    if forbidden:
        raise HTTPException(status_code=409, detail=forbidden)
    content = await request.body()
    if len(content) > MAX_COOKIES_BYTES:
        raise HTTPException(status_code=413, detail='File is too large')
    try:
        warnings = await asyncio.to_thread(store.save, content)
    except InvalidCookiesFile as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception('Failed to store uploaded cookies file')
        raise HTTPException(
            status_code=500, detail=f'Could not save the file: {exc}'
        ) from exc
    # Tell the settings page right away whether the new jar is signed in,
    # instead of waiting for the next keep-alive run.
    asyncio.create_task(
        asyncio.to_thread(cookie_refresh.refresh_cookies, store)
    )
    return {**store.status(), 'warnings': warnings}


@router.post('/api/cookies/import-browser')
async def import_cookies_browser_endpoint(request: Request) -> dict[str, Any]:
    """Pull cookies from a browser profile on this host into the store."""

    _require_admin(request)
    store = _require_cookies_store()
    forbidden = _cookies_write_forbidden(store)
    if forbidden:
        raise HTTPException(status_code=409, detail=forbidden)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    browser = str((payload or {}).get('browser') or '').strip().lower()
    if not browser:
        raise HTTPException(
            status_code=400, detail='Choose a browser to import from'
        )
    try:
        content = await asyncio.to_thread(
            import_cookies_from_browser, browser
        )
        warnings = await asyncio.to_thread(store.save, content)
    except InvalidCookiesFile as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception('Failed to store browser-imported cookies')
        raise HTTPException(
            status_code=500, detail=f'Could not save the file: {exc}'
        ) from exc
    asyncio.create_task(
        asyncio.to_thread(cookie_refresh.refresh_cookies, store)
    )
    return {**store.status(), 'warnings': warnings}


@router.post('/api/cookies/youtube-signin')
async def youtube_signin_endpoint(request: Request) -> dict[str, Any]:
    """Open a real browser window for YouTube login and store the session.

    This is not OAuth and not an embedded fake popup — it launches Firefox
    or Chromium with a temporary profile, waits for a real youtube.com
    login, then saves the jar. Requires a graphical display on this host.
    """

    _require_admin(request)
    store = _require_cookies_store()
    forbidden = _cookies_write_forbidden(store)
    if forbidden:
        raise HTTPException(status_code=409, detail=forbidden)

    from .youtube_signin import YouTubeSignInError, interactive_youtube_signin

    try:
        content = await asyncio.to_thread(
            interactive_youtube_signin, timeout_seconds=600
        )
        warnings = await asyncio.to_thread(store.save, content)
    except YouTubeSignInError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except InvalidCookiesFile as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception('Failed to store YouTube sign-in cookies')
        raise HTTPException(
            status_code=500, detail=f'Could not save the file: {exc}'
        ) from exc
    asyncio.create_task(
        asyncio.to_thread(cookie_refresh.refresh_cookies, store)
    )
    return {**store.status(), 'warnings': warnings}


@router.post('/api/cookies/check')
async def check_cookies_endpoint(request: Request) -> dict[str, Any]:
    """Run the cookie keep-alive now and report whether YouTube still
    sees a signed-in account (``health`` in the answer)."""
    _require_admin(request)
    store = _require_cookies_store()
    await asyncio.to_thread(cookie_refresh.refresh_cookies, store)
    return store.status()


@router.delete('/api/cookies')
async def delete_cookies_endpoint(request: Request) -> dict[str, Any]:
    _require_admin(request)
    store = _require_cookies_store()
    if store.is_locked():
        raise HTTPException(
            status_code=409,
            detail=(
                'Cookies are configured through the DOWNTIFY_COOKIES_FILE '
                'environment variable. Unset it to manage the file here.'
            ),
        )
    try:
        deleted = await asyncio.to_thread(store.delete)
    except OSError as exc:
        logger.exception('Failed to delete stored cookies file')
        raise HTTPException(
            status_code=500, detail=f'Could not delete the file: {exc}'
        ) from exc
    return {**store.status(), 'deleted': deleted}


@router.get('/api/settings')
def get_settings_endpoint(
    request: Request, client_id: str = Query('')
) -> dict[str, Any]:
    return _settings_for_request(request)


@router.post('/api/settings/update')
async def update_settings_endpoint(
    request: Request, client_id: str = Query('')
) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key in DEFAULT_SETTINGS:
                state.settings[key] = value
        if state.downloader is not None:
            fmt = payload.get('format')
            if isinstance(fmt, str) and fmt:
                state.downloader.audio_format = fmt
            bitrate = payload.get('bitrate')
            if isinstance(bitrate, str) and bitrate:
                state.downloader.audio_bitrate = bitrate
            output = payload.get('output')
            if isinstance(output, str) and output:
                state.downloader.output_template = output.replace(
                    '.{output-ext}', ''
                )
            if 'lyrics_providers' in payload or 'download_lyrics' in payload:
                state.downloader.lyrics_providers = (
                    _effective_lyrics_providers(state.settings)
                )
            if 'organize_by_artist' in payload:
                state.downloader.organize_by_artist = bool(
                    payload['organize_by_artist']
                )
            if 'organize_by_album' in payload:
                state.downloader.organize_by_album = bool(
                    payload['organize_by_album']
                )
            if 'duplicate_match_mode' in payload:
                mode = normalize_duplicate_match_mode(
                    payload.get('duplicate_match_mode')
                )
                state.settings['duplicate_match_mode'] = mode
                state.downloader.duplicate_match_mode = mode
            if 'enhance_metadata' in payload:
                state.downloader.enhance_metadata = bool(
                    payload['enhance_metadata']
                )
            if 'download_artist_images' in payload:
                state.downloader.download_artist_images = bool(
                    payload['download_artist_images']
                )
            if 'artist_folder_policy' in payload:
                state.downloader.artist_folder_policy = _artist_folder_policy()
            if 'discogs_token' in payload:
                state.downloader.discogs_token = str(
                    payload.get('discogs_token') or ''
                )
            if 'server_media_location' in payload:
                _apply_download_dir_from_settings()
        if 'max_parallel_downloads' in payload:
            try:
                count = max(1, int(payload['max_parallel_downloads']))
                state.download_semaphore = asyncio.Semaphore(count)
            except (TypeError, ValueError):
                pass
    if state.settings_path is not None:
        _save_settings(state.settings_path, state.settings)
    return _settings_for_request(request)


@router.get('/api/jellyfin/debug')
def jellyfin_debug(
    jellyfin_url: str = Query(''),
    jellyfin_api_key: str = Query(''),
) -> dict[str, Any]:
    """Debug endpoint to see raw Jellyfin response."""
    if not jellyfin_url or not jellyfin_api_key:
        raise HTTPException(
            status_code=400,
            detail='Jellyfin URL and API key are required',
        )

    try:
        url = jellyfin_url.rstrip('/')
        headers = _jellyfin_auth_headers(jellyfin_api_key)

        virtual_response = requests.get(
            f'{url}/Library/VirtualFolders',
            headers=headers,
            timeout=10,
        )
        virtual_response.raise_for_status()
        virtual_data = virtual_response.json()

        items_response = requests.get(
            f'{url}/Items',
            headers=headers,
            params={'Recursive': False},
            timeout=10,
        )
        items_response.raise_for_status()
        items_data = items_response.json()

        return {
            'virtual_folders_raw_response': virtual_data,
            'virtual_folders_count': len(virtual_data)
            if isinstance(virtual_data, list)
            else len(virtual_data.get('Items', [])),
            'virtual_folders': _libraries_from_virtual_folders(virtual_data),
            'items_raw_response': items_data,
            'items_count': len(items_data.get('Items', [])),
            'items': [
                {
                    'name': item.get('Name'),
                    'id': item.get('Id'),
                    'collectionType': item.get('CollectionType'),
                    'type': item.get('Type'),
                }
                for item in items_data.get('Items', [])
            ],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get('/api/jellyfin/libraries')
def jellyfin_libraries_endpoint(
    jellyfin_url: str = Query(''),
    jellyfin_api_key: str = Query(''),
) -> dict[str, Any]:
    """Fetch available music libraries from Jellyfin server."""
    if not jellyfin_url or not jellyfin_api_key:
        raise HTTPException(
            status_code=400,
            detail='Jellyfin URL and API key are required',
        )

    try:
        # Normalize URL (remove trailing slash and handle http/https)
        url = jellyfin_url.rstrip('/')

        # Ensure we have a valid URL
        if not url.startswith(('http://', 'https://')):
            url = 'http://' + url

        headers = _jellyfin_auth_headers(jellyfin_api_key)
        logger.info(
            f'Fetching Jellyfin virtual folders from {url}/Library/VirtualFolders'
        )

        try:
            response = requests.get(
                f'{url}/Library/VirtualFolders',
                headers=headers,
                timeout=10,
            )
            response.raise_for_status()
            data = response.json()
            libraries = _libraries_from_virtual_folders(data)
            logger.info(f'Jellyfin virtual folder count: {len(libraries)}')
            return {
                'success': True,
                'source': 'virtual_folders',
                'libraries': libraries,
            }
        except requests.exceptions.HTTPError as e:
            status_code = getattr(e.response, 'status_code', 'unknown')
            logger.warning(
                f'Jellyfin virtual folders request failed with '
                f'{status_code}; falling back to /Items'
            )

        logger.info(f'Fetching Jellyfin libraries from {url}/Items')
        response = requests.get(
            f'{url}/Items',
            headers=headers,
            params={'Recursive': False},
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
        logger.info(
            f'Jellyfin response items count: {len(data.get("Items", []))}'
        )

        return {
            'success': True,
            'source': 'items',
            'libraries': _libraries_from_items(data),
        }
    except requests.exceptions.Timeout:
        raise HTTPException(
            status_code=504,
            detail='Jellyfin server timeout - server took too long to respond',
        )
    except requests.exceptions.ConnectionError as e:
        logger.error(f'Connection error to Jellyfin: {e}')
        raise HTTPException(
            status_code=503,
            detail=f'Cannot connect to Jellyfin server at {jellyfin_url}. Check that the URL is correct and the server is running.',
        )
    except requests.exceptions.HTTPError as e:
        # Never forward Jellyfin's 401 to clients — axios treats any 401 with
        # a Downtify Authorization header as a signed-out session.
        if e.response is not None and e.response.status_code in (401, 403):
            raise HTTPException(
                status_code=400,
                detail=(
                    'Jellyfin rejected the API key (unauthorized). '
                    'Confirm the URL reaches Jellyfin directly and that the '
                    'key was copied fully from Dashboard → API Keys.'
                ),
            )
        status = (
            e.response.status_code
            if e.response is not None
            else 502
        )
        reason = e.response.reason if e.response is not None else str(e)
        raise HTTPException(
            status_code=status if 400 <= status < 600 else 502,
            detail=f'Jellyfin error: {reason}',
        )
    except Exception as e:
        logger.error(f'Error fetching Jellyfin libraries: {e}')
        raise HTTPException(
            status_code=500,
            detail=f'Failed to fetch Jellyfin libraries: {str(e)}',
        )


def _artist_compare_key(value: Any) -> str:
    normalized = unicodedata.normalize('NFKC', str(value or ''))
    normalized = ''.join(
        char
        for char in normalized
        if unicodedata.category(char) not in {'Cc', 'Cf'}
    )
    return re.sub(r'\s+', ' ', normalized).strip().casefold()


def _named_items(
    names: dict[str, str],
    folders: dict[str, str] | None = None,
    folder_images: dict[str, bool] | None = None,
    files: dict[str, str] | None = None,
    *,
    propose_folder_from_name: bool = False,
    jellyfin_ids: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key, name in sorted(
        names.items(),
        key=lambda item: item[1].casefold(),
    ):
        folder = (folders or {}).get(key)
        if not folder and propose_folder_from_name:
            folder = name
        jellyfin_artist_id = str((jellyfin_ids or {}).get(key) or '').strip()
        item: dict[str, Any] = {
            'name': name,
            'has_image': bool((folder_images or {}).get(key)),
            'missing_image': not bool((folder_images or {}).get(key)),
        }
        if jellyfin_artist_id:
            item['jellyfin_artist_id'] = jellyfin_artist_id
        if folder:
            item['folder'] = folder
            if (folder_images or {}).get(key):
                item['preview_url'] = _artist_folder_preview_url(folder)
        file = (files or {}).get(key)
        if file:
            item['file'] = file
        if not item.get('preview_url'):
            if jellyfin_artist_id:
                item['preview_url'] = _jellyfin_artist_preview_url(
                    name,
                    jellyfin_artist_id=jellyfin_artist_id,
                )
            else:
                item['preview_url'] = _artist_candidate_preview_url(
                    name,
                    file=file or '',
                    folder=folder or '',
                )
        items.append(item)
    return items


def _track_artists_for_inventory(
    path: Path,
    song: dict[str, Any] | None,
) -> list[str]:
    artist_names: list[str] = []
    if isinstance(song, dict):
        artist_names.extend(
            metadata_repair.expand_artist_names(song.get('artists') or [])
        )
        for artist in song.get('musicbrainz_artist_ids') or []:
            if isinstance(artist, dict):
                name = str(artist.get('name') or '').strip()
                if name:
                    artist_names.append(name)
    if not artist_names and ' - ' in path.stem:
        artist_names.append(path.stem.split(' - ', 1)[0].strip())
    return metadata_repair.expand_artist_names(artist_names)


def _local_artist_inventory(root: Path) -> dict[str, dict[str, Any]]:
    root_key = str(root.resolve())
    now = time.monotonic()
    cache = state.local_artist_inventory_cache
    cached = cache.get('data')
    if (
        isinstance(cached, dict)
        and cache.get('root') == root_key
        and now - float(cache.get('built_at') or 0.0) < 300
    ):
        return cached
    data = _build_local_artist_inventory(root)
    cache['root'] = root_key
    cache['data'] = data
    cache['built_at'] = now
    return data


def invalidate_local_artist_inventory_cache() -> None:
    state.local_artist_inventory_cache['data'] = None
    state.local_artist_inventory_cache['built_at'] = 0.0


def _build_local_artist_inventory(root: Path) -> dict[str, dict[str, Any]]:
    folders: dict[str, str] = {}
    folder_images: dict[str, bool] = {}
    folder_files: dict[str, str] = {}
    tag_artists: dict[str, str] = {}
    tag_files: dict[str, str] = {}

    if root.exists():
        for item in root.iterdir():
            if item.is_dir():
                key = _artist_compare_key(item.name)
                if key:
                    folders.setdefault(key, item.name)
                    folder_images[key] = artist_art.has_artist_image(item)
        for path in root.rglob('*'):
            if (
                not path.is_file()
                or path.suffix.lower() not in AUDIO_EXTENSIONS
            ):
                continue
            try:
                relative_path = path.relative_to(root)
            except ValueError:
                relative_path = Path(path.name)
            if len(relative_path.parts) > 1:
                folder_key = _artist_compare_key(relative_path.parts[0])
                if folder_key in folders:
                    folder_files.setdefault(
                        folder_key, relative_path.as_posix()
                    )
            try:
                song = metadata_repair._song_from_file(path)
            except Exception:
                song = None

            for artist in _track_artists_for_inventory(path, song):
                key = _artist_compare_key(artist)
                if key:
                    tag_artists.setdefault(key, str(artist))
                    try:
                        tag_files.setdefault(
                            key, path.relative_to(root).as_posix()
                        )
                    except ValueError:
                        tag_files.setdefault(key, path.name)

    return {
        'folders': folders,
        'folder_images': folder_images,
        'folder_files': folder_files,
        'tags': tag_artists,
        'tag_files': tag_files,
    }


def _artist_names_from_jellyfin_items(
    items: list[dict[str, Any]],
) -> dict[str, str]:
    artists: dict[str, str] = {}
    for item in items:
        names: list[Any] = []
        names.extend(item.get('Artists') or [])
        names.extend(item.get('AlbumArtists') or [])
        for artist_item in item.get('ArtistItems') or []:
            if isinstance(artist_item, dict):
                names.append(artist_item.get('Name'))
        for name in names:
            key = _artist_compare_key(name)
            if key:
                artists.setdefault(key, str(name).strip())
    return artists


def _jellyfin_artist_inventory(
    url: str,
    headers: dict[str, str],
    library: dict[str, Any] | None,
) -> tuple[dict[str, str], dict[str, str]]:
    params: dict[str, Any] = {'Recursive': True}
    if library and library.get('id'):
        params['ParentId'] = library['id']

    artists: dict[str, str] = {}
    artist_ids: dict[str, str] = {}

    def _store_item(item: dict[str, Any]) -> None:
        name = item.get('Name')
        key = _artist_compare_key(name)
        artist_id = str(item.get('Id') or '').strip()
        if key:
            artists.setdefault(key, str(name).strip())
            if artist_id:
                artist_ids.setdefault(key, artist_id)

    try:
        response = requests.get(
            f'{url}/Artists',
            headers=headers,
            params=params,
            timeout=20,
        )
        response.raise_for_status()
        for item in response.json().get('Items', []):
            _store_item(item)
    except Exception:
        logger.opt(exception=True).warning(
            'Could not fetch Jellyfin /Artists; falling back to audio items'
        )

    if artists:
        return artists, artist_ids

    item_params = {
        **params,
        'IncludeItemTypes': 'Audio',
        'Fields': 'Artists,AlbumArtists,ArtistItems',
    }
    response = requests.get(
        f'{url}/Items',
        headers=headers,
        params=item_params,
        timeout=30,
    )
    response.raise_for_status()
    for item in response.json().get('Items', []):
        for nested in item.get('ArtistItems') or []:
            if isinstance(nested, dict):
                _store_item(nested)
    return artists, artist_ids


def _jellyfin_artist_id_for_name(
    url: str,
    headers: dict[str, str],
    artist_name: str,
) -> str:
    response = requests.get(
        f'{url}/Artists',
        headers=headers,
        params={'SearchTerm': artist_name, 'Limit': 10},
        timeout=20,
    )
    response.raise_for_status()
    target_key = _artist_compare_key(artist_name)
    for item in response.json().get('Items', []):
        if _artist_compare_key(item.get('Name')) == target_key:
            return str(item.get('Id') or '').strip()
    return ''


def _resolve_artist_image_repair_paths(
    download_dir: Path,
    artist_name: str,
    file: str,
    folder: str,
) -> tuple[str, str]:
    key = _artist_compare_key(artist_name)
    local = _local_artist_inventory(download_dir)
    if not file:
        file = (
            local.get('tag_files', {}).get(key)
            or local.get('folder_files', {}).get(key)
            or ''
        )
    if not folder:
        folder = local.get('folders', {}).get(key) or artist_name
    return file, folder


def _fetch_jellyfin_artist_image_bytes(
    artist_name: str,
    *,
    artist_id: str = '',
) -> bytes | None:
    try:
        url, headers = _configured_jellyfin()
    except HTTPException:
        return None

    resolved_id = str(artist_id or '').strip() or _jellyfin_artist_id_for_name(
        url,
        headers,
        artist_name,
    )
    if not resolved_id:
        return None

    response = requests.get(
        f'{url}/Items/{resolved_id}/Images/Primary',
        headers=headers,
        params={'MaxWidth': 2000},
        timeout=20,
    )
    if response.status_code == 404:
        return None
    try:
        response.raise_for_status()
    except requests.exceptions.HTTPError:
        return None
    content_type = response.headers.get('content-type', '')
    if content_type and not content_type.casefold().startswith('image/'):
        return None
    return response.content or None


def _jellyfin_artist_image_fetcher(
    artist_name: str,
    artist: dict[str, str],
) -> tuple[bytes | None, str]:
    image = _fetch_jellyfin_artist_image_bytes(
        artist_name,
        artist_id=str(artist.get('jellyfin_artist_id') or '').strip(),
    )
    if image:
        return image, 'Jellyfin'
    return None, ''


def _artist_image_fetchers() -> list[metadata_repair.ArtistImageFetcher]:
    fetchers: list[metadata_repair.ArtistImageFetcher] = []
    try:
        _configured_jellyfin()
    except HTTPException:
        pass
    else:
        fetchers.append(_jellyfin_artist_image_fetcher)

    discogs_token = str(state.settings.get('discogs_token') or '').strip()
    fetchers.append(
        artist_image_sources.online_artist_image_fetcher(discogs_token)
    )
    return fetchers


def _sync_artist_image_to_jellyfin(
    artist_name: str,
    image_data: bytes,
    *,
    artist_id: str = '',
) -> dict[str, Any]:
    if not image_data:
        return {'synced': False, 'reason': 'empty_image'}
    try:
        url, headers = _configured_jellyfin()
    except HTTPException as exc:
        return {'synced': False, 'reason': str(exc.detail)}

    resolved_id = str(artist_id or '').strip() or _jellyfin_artist_id_for_name(
        url,
        headers,
        artist_name,
    )
    if not resolved_id:
        return {'synced': False, 'reason': 'artist_not_found'}

    response = requests.post(
        f'{url}/Items/{resolved_id}/Images/Primary',
        headers={
            **headers,
            'Content-Type': artist_art.media_type_for_image(image_data),
        },
        params={'Replace': 'true'},
        data=base64.b64encode(image_data),
        timeout=30,
    )
    try:
        response.raise_for_status()
    except requests.exceptions.HTTPError as exc:
        detail = response.text.strip() or str(exc)
        logger.warning(
            'Jellyfin artist image upload failed for {}: {}',
            artist_name,
            detail,
        )
        return {'synced': False, 'reason': detail, 'artist_id': resolved_id}
    return {'synced': True, 'artist_id': resolved_id}


def _refresh_local_folder_image_flags(
    root: Path,
    jellyfin_artists: dict[str, str],
    folders: dict[str, str],
    folder_images: dict[str, bool],
) -> None:
    for key, name in jellyfin_artists.items():
        if folder_images.get(key):
            continue
        folder_name = folders.get(key) or name
        if not folder_name:
            continue
        folder_path = root / folder_name
        if folder_path.is_dir() and artist_art.has_artist_image(folder_path):
            folders.setdefault(key, folder_name)
            folder_images[key] = True


def _build_jellyfin_reconcile_payload(
    library: dict[str, Any] | None,
    jellyfin_artists: dict[str, str],
    local: dict[str, dict[str, Any]],
    *,
    root: Path | None = None,
    jellyfin_artist_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    folders = dict(local['folders'])
    folder_images = dict(local.get('folder_images', {}))
    folder_files = local.get('folder_files', {})
    tags = local['tags']
    tag_files = local.get('tag_files', {})
    repair_files = {**folder_files, **tag_files}

    if root is not None:
        _refresh_local_folder_image_flags(
            root,
            jellyfin_artists,
            folders,
            folder_images,
        )

    jellyfin_keys = set(jellyfin_artists)
    folder_keys = set(folders)
    tag_keys = set(tags)
    matched_keys = jellyfin_keys & folder_keys
    missing_image_keys = {
        key for key in jellyfin_keys if not folder_images.get(key)
    }
    return {
        'success': True,
        'library': library or {},
        'counts': {
            'jellyfin': len(jellyfin_keys),
            'folders': len(folder_keys),
            'tags': len(tag_keys),
            'jellyfin_only': len(jellyfin_keys - folder_keys),
            'folder_only': len(folder_keys - jellyfin_keys),
            'tag_only': len(tag_keys - jellyfin_keys),
            'matched': len(matched_keys),
            'local_images': sum(
                1 for key in jellyfin_keys if folder_images.get(key)
            ),
            'missing_local_images': len(missing_image_keys),
        },
        'jellyfin_only': _named_items(
            {
                key: jellyfin_artists[key]
                for key in jellyfin_keys - folder_keys
            },
            files=tag_files,
            propose_folder_from_name=True,
            jellyfin_ids=jellyfin_artist_ids,
        ),
        'folder_only': _named_items(
            {key: folders[key] for key in folder_keys - jellyfin_keys},
            folders,
            folder_images,
            repair_files,
        ),
        'tag_only': _named_items(
            {key: tags[key] for key in tag_keys - jellyfin_keys},
            folders=tags,
            files=repair_files,
            propose_folder_from_name=True,
        ),
        'matched': _named_items(
            {key: folders[key] for key in matched_keys},
            folders,
            folder_images,
            repair_files,
            jellyfin_ids=jellyfin_artist_ids,
        ),
        'missing_images': _named_items(
            {key: jellyfin_artists[key] for key in missing_image_keys},
            folders,
            folder_images,
            repair_files,
            propose_folder_from_name=True,
            jellyfin_ids=jellyfin_artist_ids,
        ),
    }


@router.get('/api/jellyfin/artists/reconcile')
def reconcile_jellyfin_artists() -> dict[str, Any]:
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')
    download_dir = _active_download_dir()
    try:
        url, headers = _configured_jellyfin()
        library = _matching_jellyfin_library(url, headers)
        jellyfin_artists, jellyfin_artist_ids = _jellyfin_artist_inventory(
            url,
            headers,
            library,
        )
        local = _local_artist_inventory(download_dir)
        return _build_jellyfin_reconcile_payload(
            library,
            jellyfin_artists,
            local,
            root=download_dir,
            jellyfin_artist_ids=jellyfin_artist_ids,
        )
    except HTTPException:
        raise
    except requests.exceptions.Timeout as exc:
        raise HTTPException(
            status_code=504, detail='Jellyfin server timeout'
        ) from exc
    except requests.exceptions.ConnectionError as exc:
        raise HTTPException(
            status_code=503, detail='Cannot connect to Jellyfin'
        ) from exc
    except requests.exceptions.HTTPError as exc:
        status_code = (
            exc.response.status_code if exc.response is not None else 502
        )
        raise HTTPException(
            status_code=status_code, detail='Jellyfin request failed'
        ) from exc
    except Exception as exc:
        logger.exception('Jellyfin artist reconciliation failed')
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post('/api/jellyfin/refresh')
def refresh_jellyfin_library() -> dict[str, Any]:
    try:
        url, headers = _configured_jellyfin()
        library = _matching_jellyfin_library(url, headers)
        if library and library.get('id'):
            response = requests.post(
                f'{url}/Items/{library["id"]}/Refresh',
                headers=headers,
                params={
                    'Recursive': True,
                    'MetadataRefreshMode': 'Default',
                    'ImageRefreshMode': 'FullRefresh',
                    'ReplaceAllMetadata': False,
                    'ReplaceAllImages': False,
                },
                timeout=20,
            )
            response.raise_for_status()
            return {
                'success': True,
                'source': 'library',
                'library': library,
            }

        response = requests.post(
            f'{url}/Library/Refresh',
            headers=headers,
            timeout=20,
        )
        response.raise_for_status()
        return {'success': True, 'source': 'global', 'library': library or {}}
    except HTTPException:
        raise
    except requests.exceptions.Timeout as exc:
        raise HTTPException(
            status_code=504, detail='Jellyfin server timeout'
        ) from exc
    except requests.exceptions.ConnectionError as exc:
        raise HTTPException(
            status_code=503, detail='Cannot connect to Jellyfin'
        ) from exc
    except requests.exceptions.HTTPError as exc:
        status_code = (
            exc.response.status_code if exc.response is not None else 502
        )
        raise HTTPException(
            status_code=status_code, detail='Jellyfin refresh failed'
        ) from exc
    except Exception as exc:
        logger.exception('Jellyfin library refresh failed')
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.websocket('/api/ws')
async def websocket_endpoint(
    ws: WebSocket,
    client_id: str = Query(...),
    token: str = Query(''),
) -> None:
    db = state.auth_db
    if db is not None and await asyncio.to_thread(db.has_users):
        user = await asyncio.to_thread(db.user_for_token, token)
        if user is None:
            with contextlib.suppress(Exception):
                await ws.close(code=4401)
            return
    await state.connections.connect(client_id, ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        state.connections.disconnect(client_id)
    except Exception:
        state.connections.disconnect(client_id)


# ---------------------------------------------------------------------------
# Playlist monitoring endpoints
# ---------------------------------------------------------------------------


def _require_monitor_db() -> PlaylistMonitorDB:
    if state.monitor_db is None:
        raise HTTPException(
            status_code=500, detail='Monitor database not ready'
        )
    return state.monitor_db


def _current_user_is_admin(request: Optional[Request] = None) -> bool:
    user = _current_user(request)
    return bool(user and user.get('is_admin'))


def _owned_monitor(
    playlist: Optional[MonitoredPlaylist],
    request: Optional[Request],
    *,
    allow_admin: bool = True,
) -> MonitoredPlaylist:
    if playlist is None:
        raise HTTPException(status_code=404, detail='Monitored item not found')
    user_id = _monitor_user_id(request)
    if (
        user_id > 0
        and int(playlist.user_id or 0) != user_id
        and not (allow_admin and _current_user_is_admin(request))
    ):
        raise HTTPException(status_code=404, detail='Monitored item not found')
    return playlist


def _monitor_owner_lookup() -> dict[int, dict[str, Any]]:
    db = state.auth_db
    if db is None:
        return {}
    try:
        return {
            int(profile['id']): profile
            for profile in db.list_profiles()
            if profile.get('id') is not None
        }
    except Exception:
        return {}


def _clamp_monitor_interval(value: Any) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        minutes = DEFAULT_MONITOR_INTERVAL_MINUTES
    return max(1, min(minutes, 60 * 24 * 30))


_MONITOR_IMAGE_CACHE: dict[str, str] = {}


def _monitor_item_image_url(kind: str, spotify_id: str) -> str:
    cache_key = f'{kind}:{spotify_id}'
    if cache_key in _MONITOR_IMAGE_CACHE:
        return _MONITOR_IMAGE_CACHE[cache_key]
    image_url = ''
    try:
        image_url = spotify.embed_image_url(kind, spotify_id)
    except Exception:
        logger.opt(exception=True).debug(
            'Monitor cover lookup failed for {} {}',
            kind,
            spotify_id,
        )
    _MONITOR_IMAGE_CACHE[cache_key] = image_url
    return image_url


def _monitor_playlist_dict(
    playlist: MonitoredPlaylist,
    *,
    fetch_image: bool = False,
    owners: Optional[dict[int, dict[str, Any]]] = None,
) -> dict[str, Any]:
    data = playlist.to_dict()
    if owners is not None:
        owner = owners.get(int(playlist.user_id or 0)) or {}
        data['owner_id'] = int(playlist.user_id or 0)
        data['owner_name'] = str(
            owner.get('display_name')
            or owner.get('username')
            or ''
        ).strip()
    if data.get('image_url'):
        return data
    cache_key = f'{playlist.kind}:{playlist.spotify_id}'
    image_url = _MONITOR_IMAGE_CACHE.get(cache_key, '')
    if image_url:
        data['image_url'] = image_url
        return data
    if not fetch_image:
        return data
    if not image_url:
        image_url = _monitor_item_image_url(playlist.kind, playlist.spotify_id)
    data['image_url'] = image_url
    return data


async def _apply_monitor_playlist_update(
    playlist_id: int,
    payload: dict[str, Any],
    request: Optional[Request] = None,
) -> dict[str, Any]:
    db = _require_monitor_db()
    playlist = await asyncio.to_thread(db.get_playlist, playlist_id)
    _owned_monitor(playlist, request)
    kwargs: dict[str, Any] = {}
    if 'interval_minutes' in payload:
        kwargs['interval_minutes'] = _clamp_monitor_interval(
            payload['interval_minutes']
        )
    if 'enabled' in payload:
        kwargs['enabled'] = bool(payload['enabled'])

    updated = await asyncio.to_thread(
        db.update_playlist, playlist_id, **kwargs
    )
    if updated is None:
        raise HTTPException(status_code=404, detail='Monitored item not found')
    owners = (
        _monitor_owner_lookup() if _current_user_is_admin(request) else None
    )
    return _monitor_playlist_dict(updated, fetch_image=False, owners=owners)


@router.get('/api/monitor/playlists')
async def list_monitor_playlists(
    request: Request,
    all_users: bool = Query(False),
) -> list[dict[str, Any]]:
    db = _require_monitor_db()
    user_id = _monitor_user_id(request)
    include_all = bool(all_users) and _current_user_is_admin(request)
    owners = _monitor_owner_lookup() if include_all else None
    playlists = (
        db.list_playlists()
        if include_all
        else db.list_playlists(user_id)
    )
    return [
        _monitor_playlist_dict(playlist, fetch_image=False, owners=owners)
        for playlist in playlists
    ]


@router.get('/api/monitor/artists/lookup')
async def lookup_monitor_artists(
    artist: str = Query(...),
    limit: int = Query(5, ge=1, le=10),
) -> dict[str, Any]:
    artist_name = str(artist or '').strip()
    if not artist_name:
        raise HTTPException(status_code=400, detail='artist is required')
    matches = await asyncio.to_thread(
        artist_image_options.list_spotify_artist_matches,
        artist_name,
        limit=limit,
    )
    return {'artist': artist_name, 'matches': matches}


def _best_spotify_search_image(item: dict[str, Any]) -> str:
    images = [
        image
        for image in item.get('images') or []
        if isinstance(image, dict) and str(image.get('url') or '').strip()
    ]
    if not images:
        return ''
    best = max(images, key=lambda image: int(image.get('width') or 0))
    return str(best.get('url') or '').strip()


def _spotify_monitor_search(
    query: str,
    *,
    kind: str,
    limit: int,
) -> list[dict[str, Any]]:
    if artist_image_sources._spotify_search_blocked():
        return []
    token = artist_image_sources._spotify_access_token()
    if not token:
        return []
    response = requests.get(
        'https://api.spotify.com/v1/search',
        headers={
            'Authorization': f'Bearer {token}',
            'User-Agent': artist_image_sources._SPOTIFY_UA,
        },
        params={'q': query, 'type': kind, 'limit': limit},
        timeout=10,
    )
    if response.status_code in {401, 403, 429}:
        artist_image_sources._mark_spotify_search_rate_limited(response)
        return []
    response.raise_for_status()

    payload_key = 'artists' if kind == 'artist' else 'playlists'
    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in response.json().get(payload_key, {}).get('items') or []:
        if not isinstance(item, dict):
            continue
        spotify_id = str(item.get('id') or '').strip()
        name = str(item.get('name') or '').strip()
        if not spotify_id or not name or spotify_id in seen_ids:
            continue
        seen_ids.add(spotify_id)
        subtitle = ''
        if kind == 'playlist':
            owner = (
                item.get('owner')
                if isinstance(item.get('owner'), dict)
                else {}
            )
            subtitle = str(owner.get('display_name') or '').strip()
        else:
            followers = item.get('followers')
            if isinstance(followers, dict):
                total = int(followers.get('total') or 0)
                if total > 0:
                    subtitle = f'{total:,} followers'
        results.append({
            'spotify_id': spotify_id,
            'name': name,
            'kind': kind,
            'url': f'https://open.spotify.com/{kind}/{spotify_id}',
            'image_url': _best_spotify_search_image(item),
            'subtitle': subtitle,
        })
    return results


@router.get('/api/monitor/search')
async def search_monitor_targets(
    q: str = Query(..., min_length=2),
    kind: str = Query('artist'),
    limit: int = Query(6, ge=1, le=10),
) -> dict[str, Any]:
    query = str(q or '').strip()
    target_kind = str(kind or '').strip().lower()
    if target_kind not in {'artist', 'playlist'}:
        raise HTTPException(
            status_code=400, detail='kind must be artist or playlist'
        )

    try:
        if target_kind == 'artist':
            matches = await asyncio.to_thread(
                artist_image_options.list_spotify_artist_matches,
                query,
                limit=limit,
            )
            results = [
                {
                    'spotify_id': str(item.get('spotify_id') or '').strip(),
                    'name': str(item.get('name') or '').strip(),
                    'kind': 'artist',
                    'url': str(item.get('url') or '').strip(),
                    'image_url': str(item.get('image_url') or '').strip(),
                    'subtitle': 'Spotify artist',
                }
                for item in matches
                if str(item.get('spotify_id') or '').strip()
            ]
        else:
            results = await asyncio.to_thread(
                _spotify_monitor_search,
                query,
                kind='playlist',
                limit=limit,
            )
    except Exception as exc:
        logger.exception(
            'Monitor {} search failed for {!r}', target_kind, query
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {'query': query, 'kind': target_kind, 'results': results}


@router.post('/api/monitor/playlists')
async def add_monitor_playlist(request: Request) -> dict[str, Any]:
    db = _require_monitor_db()
    try:
        payload = await request.json()
    except Exception:
        payload = {}

    url = payload.get('url', '')
    interval_minutes = _clamp_monitor_interval(
        payload.get('interval_minutes', DEFAULT_MONITOR_INTERVAL_MINUTES)
    )
    requested_kind = payload.get('kind')

    parsed = spotify.parse_spotify_url(url)
    if parsed is None:
        raise HTTPException(
            status_code=400,
            detail='A valid Spotify playlist or artist URL is required',
        )

    kind, spotify_id = parsed
    if kind not in {'playlist', 'artist'}:
        raise HTTPException(
            status_code=400,
            detail='Only Spotify playlist and artist URLs are supported',
        )
    if requested_kind and requested_kind != kind:
        raise HTTPException(
            status_code=400,
            detail=f'URL is a Spotify {kind}, not a {requested_kind}',
        )

    existing = await asyncio.to_thread(
        db.get_by_spotify_id, spotify_id, kind, _monitor_user_id(request)
    )
    if existing is not None:
        label = 'artist' if kind == 'artist' else 'playlist'
        raise HTTPException(
            status_code=409,
            detail=f'This {label} is already being monitored',
        )

    try:
        if kind == 'artist':
            name, _tracks = await asyncio.to_thread(
                spotify.artist_info_and_tracks, spotify_id
            )
        else:
            name, _tracks = await asyncio.to_thread(
                spotify.playlist_info_and_tracks, spotify_id
            )
    except Exception as exc:
        logger.exception('Failed to resolve {} {}', kind, spotify_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if kind == 'artist':
        target_key = re.sub(r'[^a-z0-9]+', '', str(name or '').strip().lower())
        if target_key:
            playlists = await asyncio.to_thread(
                db.list_playlists, _monitor_user_id(request)
            )
            for playlist in playlists:
                if playlist.kind != 'artist':
                    continue
                existing_key = re.sub(
                    r'[^a-z0-9]+',
                    '',
                    str(playlist.name or '').strip().lower(),
                )
                if existing_key == target_key:
                    raise HTTPException(
                        status_code=409,
                        detail='This artist is already being monitored',
                    )

    image_url = ''
    try:
        image_url = await asyncio.to_thread(
            spotify.embed_image_url, kind, spotify_id
        )
    except Exception:
        logger.opt(exception=True).debug(
            'Monitor cover lookup failed while adding {} {}',
            kind,
            spotify_id,
        )

    playlist = await asyncio.to_thread(
        db.add_playlist,
        spotify_id,
        name,
        url,
        interval_minutes,
        kind,
        image_url,
        _monitor_user_id(request),
    )

    # Kick off the first download pass immediately so the user does not have
    # to wait up to a full monitor sweep interval for the initial backfill.
    should_run_initial_check = kind != 'artist' or bool(
        state.settings.get('monitor_artist_initial_search', True)
    )
    if state.downloader is not None and should_run_initial_check:
        loop = state.loop or asyncio.get_running_loop()

        async def _initial_check(pl=playlist) -> None:
            try:
                await check_playlist(
                    pl,
                    db,
                    state.downloader,  # type: ignore[arg-type]
                    state.connections.broadcast,
                    loop,
                    state.settings,
                    history_db=state.history_db,
                    history_changed=_broadcast_history_changed,
                    download_executor=state.download_executor,
                    download_semaphore=state.download_semaphore,
                )
            except Exception:
                logger.exception(
                    'Initial check failed for monitored item {}', pl.id
                )

        asyncio.create_task(_initial_check())

    return _monitor_playlist_dict(playlist, fetch_image=False)


async def backfill_monitor_images_on_startup() -> None:
    await asyncio.sleep(3)
    db = state.monitor_db
    if db is None:
        return
    for playlist in db.list_playlists():
        if playlist.image_url:
            continue
        try:
            image_url = await asyncio.to_thread(
                spotify.embed_image_url,
                playlist.kind,
                playlist.spotify_id,
            )
        except Exception:
            logger.opt(exception=True).debug(
                'Monitor cover backfill failed for {} {}',
                playlist.kind,
                playlist.spotify_id,
            )
            continue
        if not image_url:
            continue
        await asyncio.to_thread(
            db.update_playlist,
            playlist.id,
            image_url=image_url,
        )
        cache_key = f'{playlist.kind}:{playlist.spotify_id}'
        _MONITOR_IMAGE_CACHE[cache_key] = image_url


@router.post('/api/monitor/playlists/bulk')
async def bulk_update_monitor_playlists(request: Request) -> dict[str, Any]:
    """Pause, resume, or change the check interval for many monitors at once."""

    try:
        payload = await request.json()
    except Exception:
        payload = {}
    raw_ids = payload.get('ids')
    if not isinstance(raw_ids, list) or not raw_ids:
        raise HTTPException(status_code=400, detail='ids must be a non-empty list')

    ids: list[int] = []
    seen: set[int] = set()
    for raw in raw_ids:
        try:
            playlist_id = int(raw)
        except (TypeError, ValueError):
            continue
        if playlist_id in seen:
            continue
        seen.add(playlist_id)
        ids.append(playlist_id)
    if not ids:
        raise HTTPException(status_code=400, detail='ids must be a non-empty list')

    updates: dict[str, Any] = {}
    if 'enabled' in payload:
        updates['enabled'] = bool(payload['enabled'])
    if 'interval_minutes' in payload:
        updates['interval_minutes'] = _clamp_monitor_interval(
            payload['interval_minutes']
        )
    if not updates:
        raise HTTPException(
            status_code=400,
            detail='Provide enabled and/or interval_minutes',
        )

    updated: list[dict[str, Any]] = []
    skipped = 0
    for playlist_id in ids:
        try:
            item = await _apply_monitor_playlist_update(
                playlist_id, updates, request
            )
        except HTTPException as exc:
            if exc.status_code == 404:
                skipped += 1
                continue
            raise
        updated.append(item)
    return {
        'updated': updated,
        'updated_count': len(updated),
        'skipped': skipped,
    }


@router.patch('/api/monitor/playlists/{playlist_id}')
async def update_monitor_playlist(
    playlist_id: int, request: Request
) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    return await _apply_monitor_playlist_update(playlist_id, payload, request)


@router.post('/api/monitor/playlists/{playlist_id}/update')
async def update_monitor_playlist_post(
    playlist_id: int, request: Request
) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    return await _apply_monitor_playlist_update(playlist_id, payload, request)


@router.delete('/api/monitor/playlists/{playlist_id}')
async def delete_monitor_playlist(
    playlist_id: int, request: Request
) -> dict[str, Any]:
    db = _require_monitor_db()
    playlist = await asyncio.to_thread(db.get_playlist, playlist_id)
    _owned_monitor(playlist, request)
    deleted = await asyncio.to_thread(db.delete_playlist, playlist_id)
    if not deleted:
        raise HTTPException(status_code=404, detail='Monitored item not found')
    return {'deleted': True, 'id': playlist_id}


@router.post('/api/monitor/playlists/{playlist_id}/check')
async def manual_check_playlist(
    playlist_id: int, request: Request
) -> dict[str, Any]:
    db = _require_monitor_db()
    playlist = await asyncio.to_thread(db.get_playlist, playlist_id)
    playlist = _owned_monitor(playlist, request)
    if state.downloader is None:
        raise HTTPException(status_code=500, detail='Downloader not ready')

    loop = state.loop or asyncio.get_running_loop()
    try:
        downloaded = await check_playlist(
            playlist,
            db,
            state.downloader,
            state.connections.broadcast,
            loop,
            state.settings,
            history_db=state.history_db,
            history_changed=_broadcast_history_changed,
            download_executor=state.download_executor,
            download_semaphore=state.download_semaphore,
        )
    except Exception as exc:
        logger.exception('Manual check failed for playlist {}', playlist_id)
        raise HTTPException(
            status_code=502,
            detail=f'Monitor check failed: {exc}',
        ) from exc

    updated = await asyncio.to_thread(db.get_playlist, playlist_id)
    if updated is None:
        raise HTTPException(status_code=404, detail='Monitored item not found')

    logger.info(
        'Manual check: downloaded {} new track(s) from "{}"',
        downloaded,
        updated.name,
    )
    result = _monitor_playlist_dict(updated, fetch_image=False)
    result['status'] = 'completed'
    result['downloaded'] = downloaded
    return result
