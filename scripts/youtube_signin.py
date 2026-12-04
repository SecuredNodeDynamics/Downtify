#!/usr/bin/env python3
"""Open a real YouTube sign-in window and push cookies to Downtify.

Use this on a home PC (with Firefox or Chromium) when Downtify runs in
Docker without a display. Family profiles never run this — admin only.

Examples:

  export DOWNTIFY_URL=https://downtify.example.com
  export DOWNTIFY_ADMIN_USER=admin
  export DOWNTIFY_ADMIN_PASSWORD='…'
  python scripts/youtube_signin.py

  python scripts/youtube_signin.py --url http://192.168.1.10:30321 \\
    --username admin --password secret
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from downtify.cookie_sync_lib import (  # noqa: E402
    CookieSyncError,
    login,
    upload_cookies,
)
from downtify.youtube_signin import (  # noqa: E402
    YouTubeSignInError,
    interactive_youtube_signin,
)


def _env(name: str, default: str = '') -> str:
    return os.getenv(name, default).strip()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            'Sign in to YouTube in a real browser window and upload the '
            'session to Downtify.'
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
        '--timeout-seconds',
        type=int,
        default=600,
        help='How long to wait for sign-in (default: 600)',
    )
    parser.add_argument(
        '--local-only',
        action='store_true',
        help='Only capture cookies; print path guidance (no upload)',
    )
    return parser


def _save_local(content: bytes) -> Path:
    out = Path('youtube-cookies.txt')
    out.write_bytes(content)
    return out.resolve()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    content: bytes | None = None
    try:
        print('Opening YouTube sign-in window…', flush=True)
        content = interactive_youtube_signin(
            timeout_seconds=float(args.timeout_seconds)
        )
        if args.local_only:
            path = _save_local(content)
            print(f'Saved {path}', flush=True)
            return 0
        token = login(args.url, args.username, args.password)
        status = upload_cookies(args.url, token, content)
        health = (status.get('health') or {}).get('state') or 'unknown'
        print(f'Uploaded YouTube session. Health: {health}', flush=True)
        return 0
    except YouTubeSignInError as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1
    except CookieSyncError as exc:
        print(f'Error: {exc}', file=sys.stderr)
        if content:
            path = _save_local(content)
            print(
                f'\nSaved cookies locally to {path}\n'
                'Open Downtify Settings → YouTube connection → Replace and '
                'upload that file (your browser can pass Cloudflare).',
                flush=True,
            )
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
