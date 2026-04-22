"""MCP stdio server exposing iMessage read/send tools."""
from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from . import db, send

mcp = FastMCP("imessage")


@mcp.tool()
def send_imessage(recipient: str, body: str, service: str = "iMessage") -> dict[str, Any]:
    """Send an iMessage/SMS via Messages.app.

    Args:
        recipient: phone (+15551234567), Apple ID email, or an existing buddy name.
        body: message text.
        service: "iMessage" (default) or "SMS".
    """
    if service not in ("iMessage", "SMS"):
        raise ValueError("service must be 'iMessage' or 'SMS'")
    return send.send_imessage(recipient=recipient, body=body, service=service)  # type: ignore[arg-type]


@mcp.tool()
def list_recent_chats(limit: int = 20) -> list[dict[str, Any]]:
    """List recent chats, newest-first, with previews and unread counts."""
    return db.list_recent_chats(limit=limit)


@mcp.tool()
def get_chat_messages(
    chat_id: int | None = None,
    handle: str | None = None,
    limit: int = 50,
    since: str | None = None,
) -> list[dict[str, Any]]:
    """Return messages for a chat. Provide chat_id or handle (phone/email).

    `since` is an ISO8601 datetime. Attachments are metadata only.
    """
    return db.get_chat_messages(chat_id=chat_id, handle=handle, limit=limit, since=since)


@mcp.tool()
def search_imessages(
    query: str,
    since: str | None = None,
    until: str | None = None,
    from_contact: str | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Case-insensitive LIKE search over message bodies. Dates are ISO8601."""
    return db.search_imessages(
        query=query, since=since, until=until, from_contact=from_contact, limit=limit
    )


@mcp.tool()
def get_my_info() -> dict[str, Any]:
    """Return self-handles and chat.db metadata for sanity checks."""
    return db.get_my_info()


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
