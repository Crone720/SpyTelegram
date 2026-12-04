"""Telegram user online status formatting helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

@dataclass(frozen=True)
class FormattedStatus:
    code: str
    text: str
    is_online: bool
    last_online_ts: str | None = None

def _plural_ru(n: int, form1: str, form2: str, form5: str) -> str:
    """Return Russian plural form for integer n."""
    n = abs(n) % 100
    n1 = n % 10
    if 10 < n < 20:
        return form5
    if 1 < n1 < 5:
        return form2
    if n1 == 1:
        return form1
    return form5

def format_relative_offline(last_online: datetime, now: datetime | None = None) -> str:
    """Format offline timestamp into human-readable Russian relative time."""
    if last_online.tzinfo is not None:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
    else:
        current = now or datetime.now()
        if current.tzinfo is not None:
            current = current.replace(tzinfo=None)

    diff_seconds = max(0, int((current - last_online).total_seconds()))

    if diff_seconds < 60:
        return "Был только что"

    minutes = diff_seconds // 60
    if minutes < 60:
        word = _plural_ru(minutes, "минуту", "минуты", "минут")
        return f"Был {minutes} {word} назад"

    hours = minutes // 60
    if hours < 24:
        word = _plural_ru(hours, "час", "часа", "часов")
        return f"Был {hours} {word} назад"

    days = hours // 24
    word = _plural_ru(days, "день", "дня", "дней")
    return f"Был {days} {word} назад ({last_online.strftime('%d.%m.%Y %H:%M:%S')})"

def format_user_status(user: Any, now: datetime | None = None) -> FormattedStatus:
    """Convert a Pyrogram User object into a normalized FormattedStatus."""
    status = getattr(user, "status", None)
    status_name = getattr(status, "name", str(status or "")).upper()

    if status_name == "ONLINE":
        return FormattedStatus(code="online", text="В сети", is_online=True)

    if status_name == "RECENTLY":
        return FormattedStatus(code="recently", text="Был недавно", is_online=False)

    if status_name == "OFFLINE":
        last_online = getattr(user, "last_online_date", None)
        if isinstance(last_online, datetime):
            text = format_relative_offline(last_online, now=now)
            return FormattedStatus(
                code="offline",
                text=text,
                is_online=False,
                last_online_ts=last_online.strftime("%Y-%m-%d %H:%M:%S"),
            )
        return FormattedStatus(code="offline", text="Не в сети", is_online=False)

    if status_name == "LAST_WEEK":
        return FormattedStatus(
            code="last_week", text="Был на прошлой неделе", is_online=False
        )

    if status_name == "LAST_MONTH":
        return FormattedStatus(
            code="last_month", text="Был в прошлом месяце", is_online=False
        )

    if status_name == "LONG_AGO":
        return FormattedStatus(code="long_ago", text="Был давно", is_online=False)

    return FormattedStatus(code="unknown", text="Статус скрыт", is_online=False)

def should_notify_online(
    notifications_enabled: bool,
    current_is_online: bool,
    previous_log: dict[str, Any] | None,
) -> bool:
    """Return True if a Windows online notification should be sent.

    Rules:
    - Notifications must be enabled.
    - User must currently be online.
    - Either this is the first log (previous_log is None), OR the previous log
      was NOT online. If the user was already online in the previous log, do not
      send a duplicate notification.
    """
    if not notifications_enabled or not current_is_online:
        return False
    if previous_log is None:
        return True
    return not bool(previous_log.get("is_online"))
