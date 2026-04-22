"""Smoke tests for the read-only chat.db wrapper.

These hit the real ~/Library/Messages/chat.db. They require Full Disk Access to
be granted to whatever process runs the tests.
"""
from __future__ import annotations

import sqlite3

import pytest

from imessage_mcp import db
from imessage_mcp.handles import apple_ts_to_iso, iso_to_apple_ns


def test_db_opens_read_only():
    conn = db._open()
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("CREATE TABLE __mcp_probe (x INT)")
    finally:
        conn.close()


def test_list_recent_chats_returns_rows():
    rows = db.list_recent_chats(limit=3)
    assert isinstance(rows, list)
    assert len(rows) > 0
    first = rows[0]
    assert "chat_id" in first
    assert "last_message_date" in first


def test_my_info_sanity():
    info = db.get_my_info()
    assert info["messages_count"] > 0
    assert info["db_path"].endswith("chat.db")


def test_epoch_roundtrip():
    iso = "2026-01-01T00:00:00+00:00"
    ns = iso_to_apple_ns(iso)
    back = apple_ts_to_iso(ns)
    assert back is not None
    assert back.startswith("2026-01-01")
