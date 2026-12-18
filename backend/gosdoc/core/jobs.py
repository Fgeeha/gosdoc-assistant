"""Общие шаги фоновой задачи: взять в работу и отметить сбой."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from gosdoc.core.db import Job


def start_job(sessions: sessionmaker[Session], job_id: int) -> bool:
    """False — задачи нет или её уже взяли."""
    with sessions.begin() as db:
        job = db.get(Job, job_id)
        if job is None or job.status != "queued":
            return False
        job.status, job.started_at = "running", datetime.now(UTC)
    return True


def fail_job(sessions: sessionmaker[Session], job_id: int, message: str) -> None:
    with sessions.begin() as db:
        job = db.get(Job, job_id)
        if job is not None:
            job.status, job.error, job.finished_at = "failed", message, datetime.now(UTC)
