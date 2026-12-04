#!/usr/bin/env python3
"""Push YouTube cookies from a local browser to a Downtify server.

Run this on a PC that stays signed into YouTube (not inside the Docker
container). Schedule it with cron or Task Scheduler so Docker admins never
hand-export cookies.txt.

Examples:

  export DOWNTIFY_URL=https://downtify.example.com
  export DOWNTIFY_ADMIN_USER=admin
  export DOWNTIFY_ADMIN_PASSWORD='…'
  python scripts/cookie_sync.py --browser firefox --once

  python scripts/cookie_sync.py --url http://192.168.1.10:30321 \\
    --username admin --password secret --browser firefox --interval-minutes 60
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from downtify.cookie_sync_lib import (  # noqa: E402
    CookieSyncError,
    sync_once,
)
from downtify.cookies import SUPPORTED_BROWSERS  # noqa: E402


def _env(name: str, default: str = '') -> str:
    return os.getenv(name, default).strip()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            'Sync YouTube cookies from a local browser into Downtify '
            '(for Docker / headless servers).'
        )
    )
    parser.add_argument(
        '--url',
        default=_env('DOWNTIFY_URL'),
        help='Downtify base URL (or DOWNTIFY_URL)',
    )
    parser.add_argument(
        '--username',
        default=_env('DOWNTIFY_ADMIN_USER'),
        help='Admin username (or DOWNTIFY_ADMIN_USER)',
    )
    parser.add_argument(
        '--password',
        default=_env('DOWNTIFY_ADMIN_PASSWORD'),
        help='Admin password (or DOWNTIFY_ADMIN_PASSWORD)',
    )
    parser.add_argument(
        '--browser',
        default=_env('DOWNTIFY_COOKIES_BROWSER', 'firefox'),
        choices=SUPPORTED_BROWSERS,
        help='Browser profile to read (default: firefox)',
    )
    parser.add_argument(
        '--once',
        action='store_true',
        help='Run a single sync and exit (default for cron)',
    )
    parser.add_argument(
        '--interval-minutes',
        type=int,
        default=int(_env('DOWNTIFY_COOKIE_SYNC_MINUTES', '60') or '60'),
        help='Loop interval when not using --once (default: 60)',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    once = args.once or args.interval_minutes <= 0
    interval = max(5, int(args.interval_minutes))

    def run() -> None:
        status = sync_once(
            base_url=args.url,
            username=args.username,
            password=args.password,
            browser=args.browser,
        )
        health = (status or {}).get('health') or {}
        state = health.get('state') or 'unknown'
        print(
            f'Cookie sync ok — configured={status.get("configured")} '
            f'health={state}'
        )
        if state == 'signed_out':
            print(
                'Warning: Downtify still reports Signed out. Sign in to '
                'YouTube in that browser (dedicated profile), wait a minute, '
                'and sync again.',
                file=sys.stderr,
            )

    try:
        if once:
            run()
            return 0
        print(f'Cookie sync loop every {interval} minutes (Ctrl+C to stop)')
        while True:
            try:
                run()
            except CookieSyncError as exc:
                print(f'Cookie sync failed: {exc}', file=sys.stderr)
            time.sleep(interval * 60)
    except CookieSyncError as exc:
        print(f'Cookie sync failed: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('Stopped.')
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
