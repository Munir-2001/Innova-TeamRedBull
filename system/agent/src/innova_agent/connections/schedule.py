"""When the ERP export is due: `innova-agent connections export --if-due`, called every few
minutes by cron / launchd on the data machine, asks this and runs the export at most once per slot.

Slots (Europe/Rome): each full hour inside the hourly window, and the daily time. A slot is due
once its time has passed and no run started at or after it.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from innova_agent.connections.erp import Schedule

ROME = ZoneInfo("Europe/Rome")


def last_slot(schedule: Schedule, now: datetime) -> datetime | None:
    """The latest slot at or before `now` (today or yesterday), in Rome time; None when the
    schedule is off or has no slot."""
    if not schedule.enabled:
        return None
    local = now.astimezone(ROME)
    candidates: list[datetime] = []
    for day in (local.date(), local.date() - timedelta(days=1)):
        if schedule.daily_at is not None:
            candidates.append(datetime.combine(day, schedule.daily_at, ROME))
        if schedule.hourly_from is not None and schedule.hourly_to is not None:
            hour = schedule.hourly_from.hour + (1 if schedule.hourly_from.minute else 0)
            while hour <= schedule.hourly_to.hour:
                slot = datetime.combine(day, datetime.min.time(), ROME).replace(hour=hour)
                if slot.time() <= schedule.hourly_to:
                    candidates.append(slot)
                hour += 1
    past = [c for c in candidates if c <= local]
    return max(past) if past else None


def is_due(schedule: Schedule, now: datetime, last_started: datetime | None) -> bool:
    slot = last_slot(schedule, now)
    if slot is None:
        return False
    return last_started is None or last_started < slot
