"""Emit an upsert plan for top iMessage contacts against existing Rally contacts.

Outputs JSON lines to stdout describing operations needed. Does NOT write to Rally.
Feed the output to an agent/tool that actually calls the Rally MCP.
"""
from __future__ import annotations

import json
import pathlib

CACHE = pathlib.Path(__file__).resolve().parent.parent / "data" / "contacts.json"
# The rally contacts dump is stashed in a tool-result file; pass path via CLI.
import sys

if len(sys.argv) < 2:
    print("usage: rally_upsert_plan.py <rally_contacts_json>", file=sys.stderr)
    sys.exit(2)

rally_dump = json.loads(pathlib.Path(sys.argv[1]).read_text())
rally_items = rally_dump.get("items", [])


def digits(raw: str) -> str:
    d = "".join(c for c in raw if c.isdigit())
    if len(d) == 10:
        d = "1" + d
    return d


phone_to_contact: dict[str, dict] = {}
for c in rally_items:
    d = digits(c.get("phone") or "")
    if d and d not in phone_to_contact:
        phone_to_contact[d] = c

imsg = json.loads(CACHE.read_text())

# A handle is eligible for upsert if:
# 1) It's a phone (skip emails and self)
# 2) A name was resolved
# 3) Not the user's own phone (+19737139058)
SELF_HANDLES = {"+19737139058", "cam.fortin@icloud.com"}

updates = []  # {contact_id, handle, name, count, existing_labels}
creates = []  # {handle, name, count}

for handle, info in imsg.items():
    if handle in SELF_HANDLES:
        continue
    if "@" in handle:
        continue
    name = info.get("name")
    if not name:
        continue
    d = digits(handle)
    if d in phone_to_contact:
        c = phone_to_contact[d]
        labels = list(c.get("labels") or [])
        if "imessage-vip" not in labels:
            labels.append("imessage-vip")
            updates.append(
                {
                    "op": "update",
                    "contact_id": c["id"],
                    "labels": labels,
                    "handle": handle,
                    "name": name,
                    "count": info.get("count"),
                }
            )
    else:
        creates.append(
            {
                "op": "create",
                "handle": handle,
                "name": name,
                "count": info.get("count"),
                "labels": ["imessage-vip"],
            }
        )

print(json.dumps({"updates": updates, "creates": creates}, indent=2))
