"""
Parses the free-text "when" field of /host-tryout.

Accepted formats (case-insensitive, all times UTC):
  "now"                     -> start immediately
  "in 30m" / "30m" / "45min"-> relative minutes
  "in 2h" / "2h"            -> relative hours
  "1h30m"                   -> combined relative
  "2024-06-15 18:00"        -> absolute date + time (UTC)
  "18:00"                   -> today at that UTC time (tomorrow if already past)

Returns (is_now: bool, when: datetime | None, error: str | None).
is_now=True means "host it now" — when is ignored.
If error is not None, the other two values are meaningless.
"""

import re
from datetime import datetime, timedelta, timezone

_REL_RE = re.compile(
    r"^(in\s+)?(?:(?P<days>\d+)\s*d(?:ays?)?)?\s*"
    r"(?:(?P<hours>\d+)\s*h(?:ours?|rs?)?)?\s*"
    r"(?:(?P<minutes>\d+)\s*m(?:in(?:ute)?s?)?)?\s*$",
    re.IGNORECASE,
)
_ABS_FULL_RE = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})[ T](?P<time>\d{1,2}:\d{2})$")
_TIME_ONLY_RE = re.compile(r"^(?P<time>\d{1,2}:\d{2})$")


def parse_when(raw: str) -> tuple[bool, datetime | None, str | None]:
    text = raw.strip().lower()
    if not text:
        return False, None, "Please enter when to host the tryout, or type `now`."

    if text == "now":
        return True, None, None

    m = _ABS_FULL_RE.match(text)
    if m:
        try:
            dt = datetime.strptime(f"{m['date']} {m['time']}", "%Y-%m-%d %H:%M")
            dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return False, None, "That date/time doesn't look valid. Use `YYYY-MM-DD HH:MM` (UTC)."
        if dt <= datetime.now(timezone.utc):
            return False, None, "That time is already in the past (times are UTC)."
        return False, dt, None

    m = _TIME_ONLY_RE.match(text)
    if m:
        now = datetime.now(timezone.utc)
        try:
            hh, mm = m["time"].split(":")
            dt = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        except ValueError:
            return False, None, "That time doesn't look valid. Use `HH:MM` (UTC, 24h)."
        if dt <= now:
            dt += timedelta(days=1)
        return False, dt, None

    m = _REL_RE.match(text)
    if m and any(m.group(g) for g in ("days", "hours", "minutes")):
        delta = timedelta(
            days=int(m["days"] or 0),
            hours=int(m["hours"] or 0),
            minutes=int(m["minutes"] or 0),
        )
        if delta.total_seconds() <= 0:
            return False, None, "That duration comes out to zero — give a real amount of time."
        return False, datetime.now(timezone.utc) + delta, None

    return False, None, (
        "Couldn't parse that. Try `now`, `in 30m`, `in 2h`, `1h30m`, `HH:MM` (UTC), "
        "or `YYYY-MM-DD HH:MM` (UTC)."
    )
