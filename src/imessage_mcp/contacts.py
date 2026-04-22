"""Resolve iMessage handles ↔ contact names via macOS AddressBook SQLite.

The resolver is three-tier:
  1. JSON cache at ~/mcp-servers/imessage-mcp/data/contacts.json (fastest)
  2. AddressBook SQLite (fast, indexed by last-4 digits)
  3. Fail / return None

Lookups in either direction (handle→name, name→handle) hit the cache first and
fall back to AddressBook. Unseen hits are written back to the cache.
"""
from __future__ import annotations

import glob
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT / "data"
CACHE_PATH = DATA_DIR / "contacts.json"

ADDRESSBOOK_GLOB = str(
    Path.home()
    / "Library"
    / "Application Support"
    / "AddressBook"
    / "Sources"
    / "*"
    / "AddressBook-v22.abcddb"
)

_lock = threading.Lock()
_cache: dict[str, dict[str, Any]] | None = None


def _digits(raw: str) -> str:
    return "".join(c for c in raw if c.isdigit())


def _load_cache() -> dict[str, dict[str, Any]]:
    global _cache
    if _cache is None:
        DATA_DIR.mkdir(exist_ok=True)
        if CACHE_PATH.exists():
            try:
                _cache = json.loads(CACHE_PATH.read_text())
            except Exception:
                _cache = {}
        else:
            _cache = {}
    return _cache


def _save_cache() -> None:
    if _cache is None:
        return
    DATA_DIR.mkdir(exist_ok=True)
    CACHE_PATH.write_text(json.dumps(_cache, indent=2, ensure_ascii=False))


def _address_book_conns() -> list[sqlite3.Connection]:
    conns: list[sqlite3.Connection] = []
    for path in glob.glob(ADDRESSBOOK_GLOB):
        try:
            c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            if c.execute("SELECT COUNT(*) FROM ZABCDRECORD").fetchone()[0] > 0:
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


def _ab_lookup_by_handle(handle: str) -> str | None:
    h = handle.strip()
    conns = _address_book_conns()
    try:
        if "@" in h:
            needle = h.lower()
            for c in conns:
                row = c.execute(
                    """
                    SELECT r.ZFIRSTNAME, r.ZLASTNAME, r.ZORGANIZATION
                    FROM ZABCDRECORD r
                    JOIN ZABCDEMAILADDRESS e ON e.ZOWNER = r.Z_PK
                    WHERE LOWER(e.ZADDRESSNORMALIZED)=? OR LOWER(e.ZADDRESS)=?
                    LIMIT 1
                    """,
                    (needle, needle),
                ).fetchone()
                if row:
                    name = _full_name(*row)
                    if name:
                        return name
            return None
        digits = _digits(h)
        if not digits:
            return None
        last4 = digits[-4:]
        target_10 = digits[-10:]
        for c in conns:
            rows = c.execute(
                """
                SELECT r.ZFIRSTNAME, r.ZLASTNAME, r.ZORGANIZATION, p.ZFULLNUMBER
                FROM ZABCDRECORD r
                JOIN ZABCDPHONENUMBER p ON p.ZOWNER=r.Z_PK
                WHERE p.ZLASTFOURDIGITS=?
                """,
                (last4,),
            ).fetchall()
            for first, last, org, full in rows:
                if _digits(full or "").endswith(target_10):
                    name = _full_name(first, last, org)
                    if name:
                        return name
        return None
    finally:
        for c in conns:
            c.close()


def _ab_lookup_by_name(name: str) -> list[dict[str, Any]]:
    needle = name.strip().lower()
    if not needle:
        return []
    tokens = [t for t in needle.split() if t]
    conns = _address_book_conns()
    out: list[dict[str, Any]] = []
    try:
        for c in conns:
            # Build a WHERE clause that AND's every token against first or last name.
            clauses = []
            params: list[Any] = []
            for t in tokens:
                clauses.append("(LOWER(r.ZFIRSTNAME) LIKE ? OR LOWER(r.ZLASTNAME) LIKE ? OR LOWER(r.ZORGANIZATION) LIKE ?)")
                pat = f"%{t}%"
                params.extend([pat, pat, pat])
            sql = f"""
                SELECT r.Z_PK, r.ZFIRSTNAME, r.ZLASTNAME, r.ZORGANIZATION
                FROM ZABCDRECORD r
                WHERE {' AND '.join(clauses)}
                LIMIT 10
            """
            rows = c.execute(sql, params).fetchall()
            for pk, first, last, org in rows:
                full = _full_name(first, last, org)
                if not full:
                    continue
                phones = [
                    row[0]
                    for row in c.execute(
                        "SELECT ZFULLNUMBER FROM ZABCDPHONENUMBER WHERE ZOWNER=?",
                        (pk,),
                    ).fetchall()
                    if row[0]
                ]
                emails = [
                    row[0]
                    for row in c.execute(
                        "SELECT ZADDRESS FROM ZABCDEMAILADDRESS WHERE ZOWNER=?",
                        (pk,),
                    ).fetchall()
                    if row[0]
                ]
                out.append({"name": full, "phones": phones, "emails": emails})
        return out
    finally:
        for c in conns:
            c.close()


def _normalize_phone_to_handle(formatted: str) -> str:
    digits = _digits(formatted)
    if not digits:
        return ""
    if not formatted.startswith("+"):
        # NANP default
        if len(digits) == 10:
            digits = "1" + digits
        return "+" + digits
    return "+" + digits


def resolve_handle(handle: str) -> dict[str, Any]:
    """Resolve an iMessage handle (phone/email) to a contact name."""
    with _lock:
        cache = _load_cache()
        entry = cache.get(handle)
        if entry and entry.get("name"):
            return {"handle": handle, "name": entry["name"], "source": entry.get("source", "cache")}
        name = _ab_lookup_by_handle(handle)
        if name:
            cache.setdefault(handle, {})
            cache[handle].update({"handle": handle, "name": name, "source": "addressbook.sqlite"})
            _save_cache()
            return {"handle": handle, "name": name, "source": "addressbook.sqlite"}
        return {"handle": handle, "name": None, "source": None}


def resolve_name(name: str) -> list[dict[str, Any]]:
    """Resolve a contact name to iMessage handles (phones normalized to E.164)."""
    with _lock:
        cache = _load_cache()
        needle = name.strip().lower()
        cache_hits = [
            {"handle": h, "name": e.get("name"), "source": "cache"}
            for h, e in cache.items()
            if e.get("name") and needle in e["name"].lower()
        ]
        ab_hits = _ab_lookup_by_name(name)
        # Flatten AB hits into one entry per phone/email.
        ab_flat: list[dict[str, Any]] = []
        for hit in ab_hits:
            for p in hit.get("phones", []):
                normalized = _normalize_phone_to_handle(p)
                if normalized:
                    ab_flat.append({"handle": normalized, "name": hit["name"], "source": "addressbook.sqlite"})
            for e in hit.get("emails", []):
                if e:
                    ab_flat.append({"handle": e.lower(), "name": hit["name"], "source": "addressbook.sqlite"})

        # Merge by handle, preferring cache source attribution.
        seen: dict[str, dict[str, Any]] = {}
        for item in cache_hits + ab_flat:
            seen.setdefault(item["handle"], item)

        # Write any new AB-only entries back to cache (no stats) so future sessions skip the AB lookup.
        dirty = False
        for item in ab_flat:
            h = item["handle"]
            if h not in cache or not cache[h].get("name"):
                cache.setdefault(h, {})
                cache[h].update({"handle": h, "name": item["name"], "source": "addressbook.sqlite"})
                dirty = True
        if dirty:
            _save_cache()

        return list(seen.values())
