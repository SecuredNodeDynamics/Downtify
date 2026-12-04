"""Downtify entry point.

Boots the FastAPI app that powers the web UI. The previous incarnation
relied on the Spotify Web API (via ``spotdl`` + ``spotipy``); since that
path now requires a Spotify Premium account, this version resolves
metadata directly from the public ``open.spotify.com/embed`` endpoints
and pulls the audio from YouTube via ``yt-dlp``.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import logging
import mimetypes
import os
import sys
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from load_dotenv import load_dotenv
from loguru import logger
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn import Config, Server

from downtify import __version__, api, desktop, library_index
from downtify.cookie_refresh import bind_store, cookie_refresh_loop
from downtify.cookies import CookiesStore
from downtify.downloader import Downloader, set_cookies_store
from downtify.history import DownloadHistoryDB
from downtify.monitor import PlaylistMonitorDB, monitor_loop
from downtify.versioning import read_runtime_version, runtime_version_path

load_dotenv()


class _InterceptHandler(logging.Handler):
    """Redirect all stdlib logging records into loguru."""

    @staticmethod
    def emit(record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame, depth = sys._getframe(6), 6
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back  # type: ignore[assignment]
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(
            level, record.getMessage()
        )


def _setup_logging(level: str) -> None:
    logger.remove()
    logger.add(
        sys.stderr,
        format=(
            '<green>{time:YYYY-MM-DD HH:mm:ss}</green> | '
            '<level>{level: <8}</level> | '
            '<cyan>{name}</cyan> - '
            '<level>{message}</level>'
        ),
        level=level.upper(),
        colorize=None,
    )
    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)
    if desktop.is_desktop():
        log_file = (
            Path(os.getenv('DATABASE_DIR', str(desktop.user_data_dir())))
            / 'downtify.log'
        )
        logger.add(
            str(log_file),
            rotation='10 MB',
            retention=5,
            level=level.upper(),
        )
    # Explicitly override uvicorn's loggers before it starts — uvicorn will
    # still write to these logger names, and we want them flowing through
    # loguru rather than being printed raw by uvicorn's default handler.
    for _name in ('uvicorn', 'uvicorn.error', 'uvicorn.access', 'fastapi'):
        _log = logging.getLogger(_name)
        _log.handlers = [_InterceptHandler()]
        _log.propagate = False


DEFAULT_PORT = int(os.getenv('DOWNTIFY_PORT', os.getenv('PORT', '8000')))


def _runtime_dirs() -> tuple[Path, Path, str, Path]:
    desktop.apply_defaults()
    download_dir = Path(os.getenv('DOWNLOAD_DIR', '/downloads'))
    database_dir = Path(os.getenv('DATABASE_DIR', '/data'))
    web_gui = os.getenv('WEB_GUI_LOCATION', 'frontend/dist')
    version_file = runtime_version_path(database_dir / 'app-version')
    return download_dir, database_dir, web_gui, version_file


class SPAStaticFiles(StaticFiles):
    """Serve ``index.html`` for unknown paths so SPA routing works."""

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except Exception:
            return await super().get_response('index.html', scope)


def _is_api_document_navigation(request: Request) -> bool:
    path = request.url.path
    if not (path == '/list' or path.startswith('/api/')):
        return False
    if request.method.upper() != 'GET':
        return False

    fetch_dest = request.headers.get('sec-fetch-dest', '').lower()
    if fetch_dest == 'document':
        return True

    accept = request.headers.get('accept', '').lower()
    requested_with = request.headers.get('x-requested-with', '').lower()
    return 'text/html' in accept and requested_with != 'xmlhttprequest'


def _fix_mime_types() -> None:
    mimetypes.add_type('application/javascript', '.js')
    mimetypes.add_type('application/javascript', '.mjs')
    mimetypes.add_type('text/css', '.css')


def build_app() -> FastAPI:
    DOWNLOAD_DIR, DATABASE_DIR, WEB_GUI_LOCATION, VERSION_FILE = (
        _runtime_dirs()
    )
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    DATABASE_DIR.mkdir(parents=True, exist_ok=True)
    runtime_version = read_runtime_version(__version__, VERSION_FILE)

    class MediaAwareGZipMiddleware(GZipMiddleware):
        """Gzip JSON/HTML only — never compress audio/covers (breaks Range)."""

        _SKIP_PREFIXES = (
            '/downloads',
            '/cover',
            '/api/library/cover',
            '/api/library/artist-cover',
            '/api/image-proxy',
            '/api/preview',
        )

        def __init__(self, app: ASGIApp, **kwargs) -> None:
            super().__init__(app, **kwargs)

        async def __call__(
            self, scope: Scope, receive: Receive, send: Send
        ) -> None:
            if scope['type'] == 'http':
                path = scope.get('path') or ''
                if any(path.startswith(prefix) for prefix in self._SKIP_PREFIXES):
                    await self.app(scope, receive, send)
                    return
            await super().__call__(scope, receive, send)

    app = FastAPI(
        title='Downtify',
        description=(
            'Download your Spotify playlists and songs along with album '
            'art and metadata in a self-hosted way via Docker.'
        ),
        version=runtime_version,
    )
    app.add_middleware(MediaAwareGZipMiddleware, minimum_size=500)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=['*'],
        allow_credentials=True,
        allow_methods=['*'],
        allow_headers=['*'],
    )

    @app.middleware('http')
    async def _redirect_api_document_navigations(request, call_next):
        if _is_api_document_navigation(request):
            return RedirectResponse('/', status_code=303)
        return await call_next(request)

    @app.middleware('http')
    async def _enforce_auth(request, call_next):
        return await api.enforce_auth_middleware(request, call_next)

    settings_path = DATABASE_DIR / 'settings.json'
    api.state.settings_path = settings_path
    api.state.settings = api._load_settings(settings_path)
    api.state.default_download_dir = DOWNLOAD_DIR
    api.state.history_db = DownloadHistoryDB(
        DATABASE_DIR / 'download_history.db'
    )
    api.state.identity_db = api.LibraryIdentityDB(
        DATABASE_DIR / 'library_identity.db'
    )

    api.state.version = runtime_version
    # On the Android APK, skip probing settings.json media paths here.
    # Path.is_dir() on a leftover NAS/SD path can block before uvicorn binds,
    # which leaves the WebView on the boot overlay forever.
    if api._embedded_runtime():
        active_download_dir = Path(DOWNLOAD_DIR)
        active_download_dir.mkdir(parents=True, exist_ok=True)
    else:
        active_download_dir = api._effective_download_dir(DOWNLOAD_DIR)
        active_download_dir.mkdir(parents=True, exist_ok=True)
    api.state.settings['duplicate_match_mode'] = (
        api.normalize_duplicate_match_mode(
            api.state.settings.get('duplicate_match_mode')
        )
    )
    cookies_store = CookiesStore(DATABASE_DIR / 'cookies.txt')
    api.state.cookies_store = cookies_store
    set_cookies_store(cookies_store)
    bind_store(cookies_store)
    api.state.downloader = Downloader(
        active_download_dir,
        audio_format=api.state.settings['format'],
        audio_bitrate=api.state.settings.get('bitrate', '320'),
        output_template=api.state.settings['output'].replace(
            '.{output-ext}', ''
        ),
        lyrics_providers=api._effective_lyrics_providers(api.state.settings),
        organize_by_artist=bool(
            api.state.settings.get('organize_by_artist', False)
        ),
        organize_by_album=bool(
            api.state.settings.get('organize_by_album', False)
        ),
        enhance_metadata=bool(
            api.state.settings.get('enhance_metadata', True)
        ),
        download_artist_images=bool(
            api.state.settings.get('download_artist_images', True)
        ),
        artist_folder_policy=str(
            api.state.settings.get('artist_folder_policy')
            or 'artwork_available'
        ),
        discogs_token=str(api.state.settings.get('discogs_token') or ''),
        duplicate_match_mode=api.state.settings.get('duplicate_match_mode'),
        identity_db=api.state.identity_db,
        cookies_store=cookies_store,
    )
    api.state.auth_db = api.AuthDB(DATABASE_DIR / 'downtify_auth.db')
    app.include_router(api.router)

    def _on_library_changed() -> None:
        api.invalidate_local_artist_inventory_cache()
        api.schedule_library_files_cache_refresh(force=True)
        api.schedule_library_genre_refresh()

    library_index.register_library_changed_callback(_on_library_changed)

    @app.on_event('startup')
    async def _startup() -> None:
        loop = asyncio.get_running_loop()
        api.state.loop = loop
        parallel = max(
            1, int(api.state.settings.get('max_parallel_downloads', 3))
        )
        api.state.download_semaphore = asyncio.Semaphore(parallel)
        # Keep downloads off FastAPI's default thread pool so Health/UI
        # requests stay responsive while yt-dlp is busy.
        if api.state.download_executor is None:
            from concurrent.futures import ThreadPoolExecutor

            api.state.download_executor = ThreadPoolExecutor(
                max_workers=max(4, parallel + 2),
                thread_name_prefix='downtify-dl',
            )
        # Library walks / cover decode / metadata scans share this pool so
        # they cannot starve short API work or audio FileResponses.
        if api.state.io_executor is None:
            from concurrent.futures import ThreadPoolExecutor

            cpu = os.cpu_count() or 2
            io_workers = max(2, min(4, cpu))
            api.state.io_executor = ThreadPoolExecutor(
                max_workers=io_workers,
                thread_name_prefix='downtify-io',
            )
        if api.state.cover_semaphore is None:
            api.state.cover_semaphore = asyncio.Semaphore(3)
        db_path = DATABASE_DIR / 'downtify_monitor.db'
        api.state.monitor_db = PlaylistMonitorDB(db_path)
        asyncio.create_task(
            monitor_loop(
                db=api.state.monitor_db,
                get_downloader=lambda: api.state.downloader,
                broadcast=api.state.connections.broadcast,
                loop=loop,
                settings=api.state.settings,
                get_history_db=lambda: api.state.history_db,
                history_changed=api._broadcast_history_changed,
                get_download_executor=lambda: api.state.download_executor,
                get_download_semaphore=lambda: api.state.download_semaphore,
            )
        )
        if api.state.cookies_store is not None:
            asyncio.create_task(cookie_refresh_loop(api.state.cookies_store))

        async def _delayed_startup_task(
            delay: float, task: Callable[[], Any]
        ) -> None:
            await asyncio.sleep(delay)
            result = task()
            if inspect.isawaitable(result):
                await result

        asyncio.create_task(
            _delayed_startup_task(0.5, api.apply_download_dir_after_startup)
        )
        asyncio.create_task(
            _delayed_startup_task(2.0, api.reconcile_history_on_startup)
        )
        asyncio.create_task(
            _delayed_startup_task(4.0, api.warm_library_files_cache)
        )
        asyncio.create_task(
            _delayed_startup_task(8.0, api.backfill_monitor_images_on_startup)
        )
        asyncio.create_task(
            _delayed_startup_task(12.0, api.start_genre_warmup)
        )

        if desktop.should_open_browser():

            async def _open_browser() -> None:
                await asyncio.sleep(0.8)
                desktop.open_app_in_browser(
                    os.getenv('HOST', '127.0.0.1'),
                    int(os.getenv('DOWNTIFY_PORT', str(DEFAULT_PORT))),
                )

            asyncio.create_task(_open_browser())

    @app.get('/list')
    def list_downloads() -> list[str]:
        base = api._active_download_dir().resolve()
        root_key = str(base)
        cache = api.state.library_files_cache
        cached_items = cache.get('items') or []
        # Require a non-empty cache for this root. An empty list with a matching
        # root used to short-circuit forever while a background build was still
        # pending or after a cancelled refresh.
        if cache.get('root') == root_key and cached_items:
            return [
                str(item.get('file') or '')
                for item in cached_items
                if str(item.get('file') or '')
            ]

        # This legacy fallback is used by Player and Library when metadata is
        # unavailable. Never recursively walk a potentially remote directory
        # on the request thread; the cache refresh runs off-thread instead.
        api.schedule_library_files_cache_refresh(force=True)
        return []

    @app.delete('/delete')
    def delete_download(file: str) -> dict:
        # Resolve and confine to the active download directory.
        base = api._active_download_dir().resolve()
        try:
            full = (base / file).resolve()
            full.relative_to(base)
        except (ValueError, RuntimeError):
            return {'deleted': False, 'error': 'Invalid path'}
        if not full.is_file():
            return {'deleted': False, 'error': 'File not found'}
        try:
            full.unlink()
        except Exception as exc:
            return {'deleted': False, 'error': str(exc)}
        library_index.notify_library_changed()
        return {'deleted': True}

    @app.get('/cover')
    async def get_cover(file: str, size: int = 0):
        return await api.cover_response_async(
            api._active_download_dir(), file, size
        )

    @app.get('/cover/{file_path:path}')
    async def get_cover_path(file_path: str, size: int = 0):
        return await api.cover_response_async(
            api._active_download_dir(), file_path, size
        )

    @app.get('/downloads/{file_path:path}')
    async def get_download(file_path: str):
        base = api._active_download_dir().resolve()
        try:
            full = (base / file_path).resolve()
            full.relative_to(base)
        except (ValueError, RuntimeError):
            raise HTTPException(status_code=400, detail='Invalid path')
        if not full.is_file():
            raise HTTPException(status_code=404, detail='File not found')
        return FileResponse(full)

    @app.on_event('shutdown')
    async def _shutdown() -> None:
        for executor in (
            api.state.download_executor,
            api.state.io_executor,
        ):
            if executor is not None:
                executor.shutdown(wait=False, cancel_futures=True)
        api.state.download_executor = None
        api.state.io_executor = None
        api.state.cover_semaphore = None

    # The embedded mobile build serves the UI from the app's own bundled
    # assets and only needs the API, so the SPA mount is skipped when the
    # web assets are unavailable (or explicitly disabled).
    serve_spa = os.getenv('DOWNTIFY_SERVE_SPA', '1').strip().lower() not in {
        '0',
        'false',
        'no',
    }
    if serve_spa and Path(WEB_GUI_LOCATION).is_dir():
        app.mount(
            '/',
            SPAStaticFiles(directory=WEB_GUI_LOCATION, html=True),
            name='static',
        )
    return app


def _parse_args() -> argparse.Namespace:
    desktop.apply_defaults()
    parser = argparse.ArgumentParser(prog='downtify')
    # The legacy entrypoint passed ``web`` as the subcommand plus a few
    # spotdl-only flags. We accept and ignore the unsupported ones so
    # existing Docker images keep starting cleanly.
    parser.add_argument('mode', nargs='?', default='web')
    parser.add_argument('--host', default=os.getenv('HOST', '0.0.0.0'))
    parser.add_argument(
        '--port',
        type=int,
        default=int(os.getenv('DOWNTIFY_PORT', os.getenv('PORT', '8000'))),
    )
    parser.add_argument('--log-level', default='info')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--keep-alive', action='store_true')
    parser.add_argument('--keep-sessions', action='store_true')
    parser.add_argument('--web-use-output-dir', action='store_true')
    args, _ = parser.parse_known_args()
    return args


def main() -> None:
    args = _parse_args()
    if args.no_browser:
        os.environ['DOWNTIFY_NO_BROWSER'] = '1'
    os.environ['HOST'] = args.host
    os.environ.setdefault('DOWNTIFY_PORT', str(args.port))
    _setup_logging(args.log_level)
    if desktop.is_desktop() and desktop.port_in_use(args.host, args.port):
        if desktop.is_our_server(args.host, args.port):
            logger.info(
                'Downtify is already running on http://{}:{}',
                desktop.display_host(args.host),
                args.port,
            )
            desktop.open_app_in_browser(args.host, args.port)
            return
        args.port = desktop.choose_free_port(args.host, args.port)
        logger.warning(
            'Port {} is in use; starting on {} instead',
            os.environ.get('DOWNTIFY_PORT'),
            args.port,
        )
    os.environ['DOWNTIFY_PORT'] = str(args.port)

    _fix_mime_types()
    app = build_app()

    loop = (
        asyncio.new_event_loop()
        if sys.platform != 'win32'
        else asyncio.ProactorEventLoop()  # type: ignore[attr-defined]
    )
    config = Config(
        app=app,
        host=args.host,
        port=args.port,
        loop=loop,  # type: ignore[arg-type]
        log_level=args.log_level.lower(),
        log_config=None,
        workers=1,
    )
    server = Server(config)

    logger.info(
        'Starting Downtify {} on http://{}:{}',
        api.state.version,
        args.host,
        args.port,
    )
    logger.info('Application log level (Loguru): {}', args.log_level.upper())
    loop.run_until_complete(server.serve())


if __name__ == '__main__':
    import multiprocessing

    multiprocessing.freeze_support()
    main()
