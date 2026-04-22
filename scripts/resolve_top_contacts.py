"""One-off: pull top iMessage handles, resolve via macOS AddressBook SQLite.

Run: .venv/bin/python scripts/resolve_top_contacts.py [--limit 60]

Writes: data/contacts.json with {handle: {name, source, count, inbound, outbound, ...}}

AppleScript iteration over every Contact times out on big address books. Instead
we read the AddressBook SQLite directly (read-only), which uses the existing
ZLASTFOURDIGITS index for fast phone lookups.
"""
from __future__ import annotations

import argparse
import glob
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
OUT = DATA_DIR / "contacts.json"

CHAT_DB = Path.home() / "Library" / "Messages" / "chat.db"
ADDRESSBOOK_GLOB = str(
    Path.home()
    / "Library"
    / "Application Support"
    / "AddressBook"
    / "Sources"
    / "*"
    / "AddressBook-v22.abcddb"
)


def normalize_phone(raw: str) -> str:
    out = []
    for c in raw:
        if c.isdigit() or c == "+":
            out.append(c)
    s = "".join(out)
    # Strip a leading "+1" so we match against formatted numbers like "(704) 501-7240"
    return s


def phone_digits(raw: str) -> str:
    return "".join(c for c in raw if c.isdigit())


def top_handles(limit: int) -> list[dict]:
    conn = sqlite3.connect(f"file:{CHAT_DB}?mode=ro", uri=True)
    rows = conn.execute(
        """
        SELECT h.id, COUNT(*), MAX(m.date),
               SUM(CASE WHEN m.is_from_me=0 THEN 1 ELSE 0 END) AS inbound,
               SUM(CASE WHEN m.is_from_me=1 THEN 1 ELSE 0 END) AS outbound
        FROM message m
        JOIN handle h ON h.ROWID = m.handle_id
        WHERE h.id IS NOT NULL AND h.id != ''
        GROUP BY h.id
        ORDER BY COUNT(*) DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    conn.close()
    return [
        {
            "handle": r[0],
            "count": r[1],
            "last_date_apple": r[2],
            "inbound": r[3],
            "outbound": r[4],
        }
        for r in rows
    ]


def open_address_books() -> list[sqlite3.Connection]:
    conns: list[sqlite3.Connection] = []
    for path in glob.glob(ADDRESSBOOK_GLOB):
        try:
            c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            # Only attach sources that actually have records
            n = c.execute("SELECT COUNT(*) FROM ZABCDRECORD").fetchone()[0]
            if n > 0:
                conns.append(c)
            else:
                c.close()
        except sqlite3.OperationalError:
            pass
    return conns


def _full_name(first, last, org) -> str | None:
    parts = [p for p in (first, last) if p]
    if parts:
        return " ".join(parts)
    return org or None


def resolve_handle(conns: list[sqlite3.Connection], handle: str) -> str | None:
    h = handle.strip()
    if "@" in h:
        needle = h.lower()
        for c in conns:
            row = c.execute(
                """
                SELECT r.ZFIRSTNAME, r.ZLASTNAME, r.ZORGANIZATION
                FROM ZABCDRECORD r
                JOIN ZABCDEMAILADDRESS e ON e.ZOWNER = r.Z_PK
                WHERE LOWER(e.ZADDRESSNORMALIZED) = ? OR LOWER(e.ZADDRESS) = ?
                LIMIT 1
                """,
                (needle, needle),
            ).fetchone()
            if row:
                name = _full_name(*row)
                if name:
                    return name
        return None

    # Phone: use last-4 index, then compare digit-normalized forms.
    digits = phone_digits(h)
    if not digits:
        return None
    last4 = digits[-4:]
    target_10 = digits[-10:]  # most lookups are 10-digit NANP
    for c in conns:
        rows = c.execute(
            """
            SELECT r.ZFIRSTNAME, r.ZLASTNAME, r.ZORGANIZATION, p.ZFULLNUMBER
            FROM ZABCDRECORD r
            JOIN ZABCDPHONENUMBER p ON p.ZOWNER = r.Z_PK
            WHERE p.ZLASTFOURDIGITS = ?
            """,
            (last4,),
        ).fetchall()
        for first, last, org, full in rows:
            cand = phone_digits(full or "")
            if cand.endswith(target_10):
                name = _full_name(first, last, org)
                if name:
                    return name
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=60)
    args = ap.parse_args()

    handles = top_handles(args.limit)
    print(f"Pulled top {len(handles)} handles from chat.db")

    conns = open_address_books()
    print(f"Opened {len(conns)} AddressBook SQLite source(s)")

    existing = {}
    if OUT.exists():
        existing = json.loads(OUT.read_text())

    resolved_count = 0
    unresolved: list[str] = []
    out: dict[str, dict] = dict(existing)
    for h in handles:
        handle = h["handle"]
        name = resolve_handle(conns, handle)
        if name:
            resolved_count += 1
        else:
            unresolved.append(handle)
        out[handle] = {
            "handle": handle,
            "name": name,
            "source": "addressbook.sqlite" if name else None,
            "count": h["count"],
            "inbound": h["inbound"],
            "outbound": h["outbound"],
            "last_date_apple": h["last_date_apple"],
        }

    for c in conns:
        c.close()

    OUT.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"\nWrote {OUT} ({len(out)} entries total)")
    print(f"  resolved: {resolved_count} / {len(handles)}")
    print(f"  unresolved: {len(unresolved)}")
    if unresolved:
        print("\nUnresolved handles (not in Contacts):")
        for u in unresolved:
            print(f"  {u} — count={out[u]['count']}")


if __name__ == "__main__":
    main()
