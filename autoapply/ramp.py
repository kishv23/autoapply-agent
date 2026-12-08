"""Warm-up ramp: how many applications are allowed today, per channel."""
from datetime import date

from . import db
from .settings import CONFIG, now

R = CONFIG["ramp"]


def day_number(today: date | None = None) -> int:
    today = today or now().date()
    start = R["start_date"]
    if isinstance(start, str):
        start = date.fromisoformat(start)
    return max(1, (today - start).days + 1)


def daily_target(today: date | None = None) -> int:
    t = R["daily_targets"]
    return t[min(day_number(today) - 1, len(t) - 1)]


def approval_required(today: date | None = None) -> bool:
    return day_number(today) <= R.get("approval_days", 0)


def in_working_hours() -> bool:
    start, end = R["working_hours"]
    return start <= now().hour < end


def remaining_today(channel: str | None = None) -> int:
    left = daily_target() - db.applied_today()
    if channel:
        cap = R["channel_caps"].get(channel, R["channel_caps"].get("other", 10))
        left = min(left, cap - db.applied_today(channel))
    return max(0, left)


def slots_this_tick(ticks_per_hour: int = 12) -> int:
    """Spread the day's target evenly across the remaining working hours."""
    if not in_working_hours():
        return 0
    left = remaining_today()
    hours_left = max(1, R["working_hours"][1] - now().hour)
    ticks_left = hours_left * ticks_per_hour
    return max(1 if left else 0, -(-left // ticks_left))  # ceil
