"""The daily job: update prices, save forecasts, grade old predictions.

    python -m backend.daily      run it now

While the site is running it does this by itself after the market closes. If your computer
was off, it catches up the next time the site starts. It never runs a debate, so it is free.
"""

import logging
import sys
from datetime import date, datetime, time, timedelta, timezone
from threading import Event, Lock, Thread

from sqlalchemy import func, insert, select, update

from backend import db, download, grading
from backend.config import SETTINGS, read_stock_list
from backend.providers import NEW_YORK

CLOSE_IS_FINAL = time(18, 0)  # New York time, the same rule as in providers.py
RETRY_AFTER = timedelta(hours=1)
CHECK_EVERY_SECONDS = 10 * 60

log = logging.getLogger("uvicorn.error")
_running = Lock()


def newest_close(now: datetime) -> date:
    """The last weekday whose closing price should be final. Doesn't know about holidays."""
    day = now.date() if now.time() >= CLOSE_IS_FINAL else now.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def is_due(engine, now: datetime | None = None) -> bool:
    """True if we're missing the newest prices or a finished run, and haven't just tried.

    On a market holiday this means one small check every hour, which is harmless.
    """
    now = now or datetime.now(NEW_YORK)
    j, p = db.job_runs.c, db.prices.c
    with engine.connect() as connection:
        last = connection.execute(select(j.started_at, j.ok).order_by(j.id.desc()).limit(1)).first()
        newest = connection.execute(select(func.max(p.date)).where(
            p.ticker == SETTINGS["prices"]["benchmark"])).scalar()
    if last is None:
        return True
    started = last.started_at if last.started_at.tzinfo else last.started_at.replace(tzinfo=timezone.utc)
    if now - started < RETRY_AFTER:
        return False
    return not last.ok or newest is None or newest < newest_close(now)


def run(engine) -> bool:
    """Do the job once. Returns True if everything worked."""
    if not _running.acquire(blocking=False):
        return False  # already running
    try:
        with engine.begin() as connection:
            run_id = connection.execute(insert(db.job_runs)).inserted_primary_key[0]
        ok, notes = True, []
        try:
            if not download.download_all(engine, read_stock_list()):
                ok = False
                notes.append("some prices could not be updated")
            # Forecasts and grades only use prices that did arrive, so they run anyway.
            notes.append(f"{grading.save_forecasts(engine)} forecasts saved")
            graded, problems = grading.grade_due(engine)
            notes += [f"{graded} predictions graded", *problems]
        except Exception as error:
            log.exception("The daily job failed")
            ok = False
            notes.append(f"stopped by an error: {type(error).__name__}")
        summary = "; ".join(notes)
        with engine.begin() as connection:
            connection.execute(update(db.job_runs).where(db.job_runs.c.id == run_id).values(
                finished_at=db.now_utc(), ok=ok, summary=summary[:2000]))
        print(f"\nDaily job {'finished' if ok else 'had problems'}: {summary}")
        return ok
    finally:
        _running.release()


def last_run(engine) -> dict | None:
    j = db.job_runs
    with engine.connect() as connection:
        row = connection.execute(select(j).where(j.c.finished_at.isnot(None))
                                 .order_by(j.c.id.desc()).limit(1)).mappings().first()
    if not row:
        return None
    finished = row["finished_at"].replace(tzinfo=row["finished_at"].tzinfo or timezone.utc)
    return {"finished_at": finished.isoformat(), "ok": row["ok"]}


def start_in_background(engine) -> Event:
    """Check every few minutes whether the job is due. Set the returned event to stop."""
    stop = Event()

    def loop():
        while True:
            try:
                if is_due(engine):
                    run(engine)
            except Exception:  # keep checking, whatever happens
                log.exception("The daily job could not run")
            if stop.wait(CHECK_EVERY_SECONDS):
                return

    Thread(target=loop, daemon=True).start()
    return stop


def main() -> None:
    sys.exit(0 if run(db.connect()) else 1)


if __name__ == "__main__":
    main()
