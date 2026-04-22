"""Send iMessage/SMS via AppleScript without shell interpolation of user content."""
from __future__ import annotations

import subprocess
from typing import Literal


class SendError(RuntimeError):
    pass


Service = Literal["iMessage", "SMS"]


# osascript is invoked with argv — recipient / body / service are passed as
# separate arguments (not concatenated into a shell string), so no quoting /
# escaping is required and shell injection is impossible.
APPLESCRIPT = r'''
on run argv
    set theRecipient to item 1 of argv
    set theBody to item 2 of argv
    set theService to item 3 of argv
    tell application "Messages"
        if theService is "SMS" then
            set svc to 1st service whose service type = SMS
        else
            set svc to 1st service whose service type = iMessage
        end if
        set theBuddy to buddy theRecipient of svc
        send theBody to theBuddy
    end tell
    return "sent"
end run
'''


def send_imessage(recipient: str, body: str, service: Service = "iMessage") -> dict:
    if not recipient or not recipient.strip():
        raise SendError("recipient is required")
    if body is None:
        raise SendError("body is required")
    if service not in ("iMessage", "SMS"):
        raise SendError("service must be 'iMessage' or 'SMS'")

    try:
        result = subprocess.run(
            ["osascript", "-e", APPLESCRIPT, recipient, body, service],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except FileNotFoundError as exc:
        raise SendError("osascript not found — is this macOS?") from exc
    except subprocess.TimeoutExpired as exc:
        raise SendError("osascript timed out after 20s") from exc

    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        hint = ""
        lower = stderr.lower()
        if "not authorized" in lower or "1743" in stderr or "-1743" in stderr:
            hint = (
                " — grant automation permission at: System Settings → Privacy & "
                "Security → Automation → your terminal/Claude → enable 'Messages'."
            )
        raise SendError(f"send failed (exit {result.returncode}): {stderr}{hint}")

    return {
        "status": "sent",
        "recipient": recipient,
        "service": service,
        "body_preview": body[:120],
    }
