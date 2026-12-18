"""When the Due popup opens by itself: the `open_popup` token (see glue.Rich).

The bar opens the popup whenever the token changes, so the token encodes the
events that should open it: an obligation becoming due (once each), every
30 minutes while one is overdue, and a resume after the machine slept (a gap
between refreshes). Snoozed obligations and a live meeting stand it down.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypedDict

NAG_SECONDS = 1800.0
# The chip refreshes every 30 s; a gap this long means suspend or a locked session.
RESUME_GAP = 300.0


class NagItem(TypedDict):
    uid: str
    stage: str
    snoozed_until: float


def open_token(items: Iterable[NagItem], now: float, last_refresh: float | None, live: bool) -> str:
    if live:
        return ""
    active = [i for i in items if i["snoozed_until"] <= now]
    due = sorted(i["uid"] for i in active if i["stage"] == "due")
    overdue = any(i["stage"] == "overdue" for i in active)
    parts: list[str] = []
    if due:
        parts.append("due:" + ",".join(due))
    if overdue:
        parts.append(f"nag:{int(now // NAG_SECONDS)}")
    if parts and last_refresh is not None and now - last_refresh > RESUME_GAP:
        parts.append(f"resume:{int(now)}")
    return "|".join(parts)
