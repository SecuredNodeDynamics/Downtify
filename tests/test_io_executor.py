"""Dedicated IO executor helpers for covers / library work."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from downtify import api


@pytest.mark.asyncio
async def test_run_in_io_uses_dedicated_executor() -> None:
    previous = api.state.io_executor
    api.state.io_executor = ThreadPoolExecutor(
        max_workers=1, thread_name_prefix='test-io'
    )
    try:
        marker = {'thread': ''}

        def work() -> str:
            import threading

            marker['thread'] = threading.current_thread().name
            return 'ok'

        result = await api.run_in_io(work)
        assert result == 'ok'
        assert marker['thread'].startswith('test-io')
    finally:
        api.state.io_executor.shutdown(wait=False, cancel_futures=True)
        api.state.io_executor = previous


@pytest.mark.asyncio
async def test_cover_response_async_serves_cache_without_semaphore_block(
    tmp_path,
) -> None:
    from io import BytesIO

    from mutagen.id3 import APIC, ID3
    from PIL import Image

    from downtify.cover_art import clear_cover_cache, cover_response_for_file

    clear_cover_cache()
    path = tmp_path / 'Song.mp3'
    path.write_bytes(b'audio')
    img = Image.new('RGB', (320, 320), (1, 2, 3))
    out = BytesIO()
    img.save(out, format='JPEG')
    tags = ID3()
    tags.add(
        APIC(
            encoding=3,
            mime='image/jpeg',
            type=3,
            desc='cover',
            data=out.getvalue(),
        )
    )
    tags.save(path)

    cover_response_for_file(tmp_path, 'Song.mp3', size=160)

    previous_sem = api.state.cover_semaphore
    # A zero-capacity semaphore would hang if cache misses took the lock.
    api.state.cover_semaphore = asyncio.Semaphore(0)
    try:
        response = await asyncio.wait_for(
            api.cover_response_async(tmp_path, 'Song.mp3', size=160),
            timeout=1.0,
        )
        assert response.body
    finally:
        api.state.cover_semaphore = previous_sem
        clear_cover_cache()
