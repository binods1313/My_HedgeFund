"""Regression: the Telegram poll loop must actually deliver messages.

The earlier asyncio-based starter created its poll task inside
``asyncio.run(...)``; the loop closed right after startup and silently
cancelled the task, so the engine never read Telegram replies. This proves
the synchronous poller (poll_updates_sync) delivers a message to the handler.
"""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

from engine.notifications import telegram_service as svc


class FakeBot:
    def __init__(self, updates):
        self._updates = list(updates)

    def get_updates(self, offset=0, timeout=10):
        out = self._updates
        self._updates = []
        return out


def test_poll_updates_sync_delivers_message():
    received = []

    def handler(text, chat_id):
        received.append((text, chat_id))

    bot = FakeBot([
        {"message": {"from": {"id": 12345}, "text": "YES abc123"}},
    ])
    svc._bot = bot

    stop = asyncio.Event()

    def run():
        svc.poll_updates_sync(stop, handler)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    # give it a moment to fetch + deliver
    deadline = time.time() + 3
    while not received and time.time() < deadline:
        time.sleep(0.05)
    stop.set()
    t.join(timeout=2)

    assert received == [("YES abc123", 12345)]


def test_poll_updates_sync_respects_stop():
    called = []
    stop = asyncio.Event()
    stop.set()  # pre-set → loop must exit immediately without fetching

    def handler(text, chat_id):
        called.append(text)

    # A bot that would hang if polled; stop must prevent the call.
    class HangingBot:
        def get_updates(self, offset=0, timeout=10):
            called.append("POLLED")
            return []

    svc._bot = HangingBot()
    svc.poll_updates_sync(stop, handler)
    assert called == []
