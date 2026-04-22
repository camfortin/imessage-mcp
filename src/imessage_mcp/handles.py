"""Apple-epoch conversions and handle normalization."""
from __future__ import annotations

from datetime import datetime, timezone

APPLE_EPOCH_OFFSET = 978307200  # seconds from unix epoch to 2001-01-01 UTC


def apple_ts_to_iso(apple_ts: int | None) -> str | None:
    """Convert Apple Core Data timestamp to ISO8601 UTC string.

    Newer macOS stores date as nanoseconds since 2001-01-01 UTC.
    Older rows stored plain seconds. Heuristic: values > 1e11 are nanoseconds.
    """
    if apple_ts is None or apple_ts == 0:
        return None
    if apple_ts > 10**11:
        unix_ts = apple_ts / 1_000_000_000 + APPLE_EPOCH_OFFSET
    else:
        unix_ts = apple_ts + APPLE_EPOCH_OFFSET
    return datetime.fromtimestamp(unix_ts, tz=timezone.utc).isoformat()


def iso_to_apple_ns(iso_str: str) -> int:
    """Convert an ISO8601 string to Apple nanoseconds-since-2001-01-01."""
    dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    unix_ts = dt.timestamp()
    return int((unix_ts - APPLE_EPOCH_OFFSET) * 1_000_000_000)


def normalize_handle(value: str) -> str:
    """Trim whitespace. Keep + for phones, lowercase emails."""
    v = value.strip()
    if "@" in v:
        return v.lower()
    return v
