"""Read-only access to ~/Library/Messages/chat.db."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .handles import apple_ts_to_iso, iso_to_apple_ns, normalize_handle

DB_PATH = Path.home() / "Library" / "Messages" / "chat.db"


class ChatDBError(RuntimeError):
    pass


def _open() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise ChatDBError(
            f"chat.db not found at {DB_PATH}. Is Messages.app set up and signed in?"
        )
    try:
        uri = f"file:{DB_PATH}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    except sqlite3.OperationalError as exc:
        raise ChatDBError(
            "Failed to open chat.db read-only. This usually means Full Disk Access "
            "is not granted to your terminal / Claude client. "
            "Grant it at: System Settings → Privacy & Security → Full Disk Access → "
            "enable your terminal or Claude.app."
        ) from exc
    conn.row_factory = sqlite3.Row
    return conn


def _extract_text(row: sqlite3.Row) -> str | None:
    """Return message.text, falling back to a best-effort read of attributedBody.

    attributedBody is an NSKeyedArchive blob. We do not parse it fully; we scan
    for the literal NSString payload that most text messages embed so that reply
    messages / richer content on newer macOS still show something useful.
    """
    text = row["text"]
    if text:
        return text
    blob: bytes | None = row["attributedBody"] if "attributedBody" in row.keys() else None
    if not blob:
        return None
    # typedstream layout after the NSString class tag:
    #   ... NSString <class-ref bytes> '+' <length-prefix> <utf-8 bytes>
    # The '+' (0x2b) byte is typedstream's variable-length-field marker.
    idx = blob.find(b"NSString")
    if idx == -1:
        return None
    plus = blob.find(b"+", idx)
    if plus == -1 or plus + 1 >= len(blob):
        return None
    cursor = plus + 1
    length_byte = blob[cursor]
    cursor += 1
    if length_byte == 0x81 and cursor + 2 <= len(blob):
        length = int.from_bytes(blob[cursor : cursor + 2], "little")
        cursor += 2
    elif length_byte == 0x82 and cursor + 4 <= len(blob):
        length = int.from_bytes(blob[cursor : cursor + 4], "little")
        cursor += 4
    elif length_byte < 0x80:
        length = length_byte
    else:
        return None
    try:
        return blob[cursor : cursor + length].decode("utf-8", errors="replace")
    except Exception:
        return None


def list_recent_chats(limit: int = 20) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 200))
    with _open() as conn:
        rows = conn.execute(
            """
            SELECT c.ROWID AS chat_id,
                   c.display_name,
                   c.chat_identifier,
                   (
                     SELECT GROUP_CONCAT(h.id, ', ')
                     FROM chat_handle_join chj
                     JOIN handle h ON h.ROWID = chj.handle_id
                     WHERE chj.chat_id = c.ROWID
                   ) AS participants,
                   (
                     SELECT MAX(m.date)
                     FROM chat_message_join cmj
                     JOIN message m ON m.ROWID = cmj.message_id
                     WHERE cmj.chat_id = c.ROWID
                   ) AS last_date,
                   (
                     SELECT COUNT(*)
                     FROM chat_message_join cmj
                     JOIN message m ON m.ROWID = cmj.message_id
                     WHERE cmj.chat_id = c.ROWID
                       AND m.is_read = 0
                       AND m.is_from_me = 0
                   ) AS unread_count
            FROM chat c
            WHERE EXISTS (
                SELECT 1 FROM chat_message_join cmj WHERE cmj.chat_id = c.ROWID
            )
            ORDER BY last_date DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        results: list[dict[str, Any]] = []
        for r in rows:
            msg_row = conn.execute(
                """
                SELECT m.text, m.attributedBody
                FROM chat_message_join cmj
                JOIN message m ON m.ROWID = cmj.message_id
                WHERE cmj.chat_id = ?
                ORDER BY m.date DESC
                LIMIT 1
                """,
                (r["chat_id"],),
            ).fetchone()
            preview = _extract_text(msg_row) if msg_row else None
            if preview:
                preview = preview[:120]
            display = r["display_name"] or r["chat_identifier"] or ""
            results.append(
                {
                    "chat_id": r["chat_id"],
                    "display_name": display,
                    "participants": (r["participants"] or "").split(", ") if r["participants"] else [],
                    "last_message_date": apple_ts_to_iso(r["last_date"]),
                    "last_message_preview": preview,
                    "unread_count": r["unread_count"] or 0,
                }
            )
        return results


def _attachments_for(conn: sqlite3.Connection, message_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.transfer_name AS filename, a.mime_type, a.total_bytes
        FROM message_attachment_join maj
        JOIN attachment a ON a.ROWID = maj.attachment_id
        WHERE maj.message_id = ?
        """,
        (message_id,),
    ).fetchall()
    return [
        {"filename": r["filename"], "mime_type": r["mime_type"], "total_bytes": r["total_bytes"]}
        for r in rows
    ]


def get_chat_messages(
    chat_id: int | None = None,
    handle: str | None = None,
    limit: int = 50,
    since: str | None = None,
) -> list[dict[str, Any]]:
    if chat_id is None and not handle:
        raise ValueError("Provide chat_id or handle.")
    limit = max(1, min(int(limit), 500))
    with _open() as conn:
        params: list[Any] = []
        where: list[str] = []
        if chat_id is not None:
            join = "JOIN chat_message_join cmj ON cmj.message_id = m.ROWID"
            where.append("cmj.chat_id = ?")
            params.append(int(chat_id))
        else:
            join = "JOIN handle h ON h.ROWID = m.handle_id"
            where.append("LOWER(h.id) = LOWER(?)")
            params.append(normalize_handle(handle or ""))
        if since:
            where.append("m.date >= ?")
            params.append(iso_to_apple_ns(since))
        sql = f"""
            SELECT m.ROWID AS message_id, m.date, m.is_from_me, m.text, m.attributedBody,
                   m.handle_id,
                   (SELECT h2.id FROM handle h2 WHERE h2.ROWID = m.handle_id) AS sender_handle,
                   (SELECT m.cache_has_attachments) AS has_attach
            FROM message m
            {join}
            WHERE {' AND '.join(where)}
            ORDER BY m.date DESC
            LIMIT ?
        """
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            attachments = _attachments_for(conn, r["message_id"]) if r["has_attach"] else []
            out.append(
                {
                    "message_id": r["message_id"],
                    "date": apple_ts_to_iso(r["date"]),
                    "is_from_me": bool(r["is_from_me"]),
                    # `sender` used to be None on outgoing messages, which reads
                    # as "unknown" and invited callers to fall back to the
                    # thread's handle — i.e. attribute Cam's own words to the
                    # other person. Say it explicitly instead.
                    "direction": "outgoing" if r["is_from_me"] else "incoming",
                    "sender": "me" if r["is_from_me"] else r["sender_handle"],
                    "sender_label": "Cam (me)" if r["is_from_me"] else (r["sender_handle"] or "them"),
                    "counterparty": r["sender_handle"],
                    "body": _extract_text(r),
                    "attachments": attachments,
                }
            )
        out.reverse()  # return oldest-first for readability
        return out


def search_imessages(
    query: str,
    since: str | None = None,
    until: str | None = None,
    from_contact: str | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    if not query or not query.strip():
        raise ValueError("query cannot be empty")
    limit = max(1, min(int(limit), 200))
    with _open() as conn:
        # Search m.text (case-insensitive) OR the raw bytes of m.attributedBody
        # (case-sensitive — newer macOS stores text only in the NSKeyedArchive
        # blob, so the LIKE-on-text path would miss those rows).
        where = [
            "(m.text LIKE ? COLLATE NOCASE "
            "OR instr(m.attributedBody, CAST(? AS BLOB)) > 0)"
        ]
        params: list[Any] = [f"%{query}%", query.encode("utf-8")]
        if since:
            where.append("m.date >= ?")
            params.append(iso_to_apple_ns(since))
        if until:
            where.append("m.date <= ?")
            params.append(iso_to_apple_ns(until))
        join_handle = ""
        if from_contact:
            join_handle = "JOIN handle h ON h.ROWID = m.handle_id"
            where.append("LOWER(h.id) = LOWER(?)")
            params.append(normalize_handle(from_contact))
        sql = f"""
            SELECT m.ROWID AS message_id, m.date, m.is_from_me, m.text, m.attributedBody,
                   (SELECT h2.id FROM handle h2 WHERE h2.ROWID = m.handle_id) AS sender_handle,
                   (
                     SELECT cmj.chat_id FROM chat_message_join cmj
                     WHERE cmj.message_id = m.ROWID LIMIT 1
                   ) AS chat_id,
                   (
                     SELECT COALESCE(NULLIF(c.display_name, ''), c.chat_identifier)
                     FROM chat_message_join cmj
                     JOIN chat c ON c.ROWID = cmj.chat_id
                     WHERE cmj.message_id = m.ROWID LIMIT 1
                   ) AS chat_name
            FROM message m
            {join_handle}
            WHERE {' AND '.join(where)}
            ORDER BY m.date DESC
            LIMIT ?
        """
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "message_id": r["message_id"],
                "chat_id": r["chat_id"],
                "date": apple_ts_to_iso(r["date"]),
                "is_from_me": bool(r["is_from_me"]),
                # See get_chat_messages — never hand back a null sender for
                # Cam's own messages.
                "direction": "outgoing" if r["is_from_me"] else "incoming",
                "sender": "me" if r["is_from_me"] else r["sender_handle"],
                "sender_label": "Cam (me)" if r["is_from_me"] else (r["sender_handle"] or "them"),
                "counterparty": r["sender_handle"],
                "body": _extract_text(r),
                "chat_name": r["chat_name"],
            }
            for r in rows
        ]


def get_my_info() -> dict[str, Any]:
    with _open() as conn:
        handles = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT destination_caller_id FROM message WHERE destination_caller_id IS NOT NULL AND destination_caller_id != ''"
            ).fetchall()
        ]
        login_rows = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT account_login FROM chat WHERE account_login IS NOT NULL AND account_login != ''"
            ).fetchall()
        ]
        for h in login_rows:
            h_clean = h.replace("E:", "").replace("P:", "")
            if h_clean and h_clean not in handles:
                handles.append(h_clean)
        total = conn.execute("SELECT COUNT(*) FROM message").fetchone()[0]
        earliest = conn.execute("SELECT MIN(date) FROM message WHERE date > 0").fetchone()[0]
        return {
            "my_handles": handles,
            "db_path": str(DB_PATH),
            "messages_count": total,
            "earliest_date": apple_ts_to_iso(earliest),
        }
