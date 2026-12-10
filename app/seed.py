"""Load the fictional company directory and give the sales rep a realistic week of busy blocks."""
import json
from datetime import timedelta

from sqlalchemy import func, select

from . import config
from . import db
from .db import Base, CalendarEvent, Company, SessionLocal, init_db
from .tools import local_slot

# weekday -> (start, end, title), UK time
BUSY = {0: ("09:00", "12:00", "Team planning"), 1: ("14:00", "15:30", "Pipeline review"),
        2: ("10:00", "11:00", "1:1 with ops lead"), 3: ("13:00", "17:00", "Customer workshop"),
        4: ("09:00", "10:30", "Weekly report")}


def seed(reset: bool = False):
    if reset:
        Base.metadata.drop_all(db.engine)
    init_db()
    with SessionLocal() as s:
        if not s.scalar(select(func.count()).select_from(Company)):
            for c in json.loads((config.DATA / "companies.json").read_text()):
                s.add(Company(**c))
        # Top up the recurring busy blocks for the next three weeks (runs on every start).
        busy_days = {config.as_utc(e.start).astimezone(config.CALENDAR_TZ).date()
                     for e in s.scalars(select(CalendarEvent).where(CalendarEvent.attendee_email.is_(None)))}
        today = config.now().astimezone(config.CALENDAR_TZ).date()
        for i in range(22):
            day = today + timedelta(days=i)
            if day.weekday() in BUSY and day not in busy_days:
                st, en, title = BUSY[day.weekday()]
                s.add(CalendarEvent(title=title, start=local_slot(day, st), end=local_slot(day, en)))
        s.commit()


if __name__ == "__main__":
    import sys
    seed(reset="--reset" in sys.argv)
    print("seeded")
