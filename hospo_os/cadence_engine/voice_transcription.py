from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from uuid import uuid4

TRANSCRIPTION_STATUS_PENDING = "pending"
TRANSCRIPTION_STATUS_COMPLETED = "completed"
TRANSCRIPTION_STATUS_FAILED = "failed"
TRANSCRIPTION_STATUS_UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class TranscriptionJob:
    job_id: str
    gs_uri: str
    status: str
    transcript: str | None
    error: str | None
    submitted_at: datetime
    completed_at: datetime | None = None


class TranscriptionService:
    def submit(
        self,
        gs_uri: str,
        *,
        timeout_seconds: int | None = None,
    ) -> TranscriptionJob:
        raise NotImplementedError

    def get(self, job_id: str) -> TranscriptionJob | None:
        raise NotImplementedError


class InMemoryTranscriptionService(TranscriptionService):
    def __init__(self) -> None:
        self._jobs: dict[str, TranscriptionJob] = {}

    def submit(
        self,
        gs_uri: str,
        *,
        timeout_seconds: int | None = None,
    ) -> TranscriptionJob:
        job_id = f"stt-{uuid4().hex}"
        job = TranscriptionJob(
            job_id=job_id,
            gs_uri=gs_uri,
            status=TRANSCRIPTION_STATUS_PENDING,
            transcript=None,
            error=None,
            submitted_at=datetime.now(timezone.utc),
            completed_at=None,
        )
        self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> TranscriptionJob | None:
        return self._jobs.get(job_id)

    def complete_job(self, job_id: str, transcript: str) -> TranscriptionJob:
        job = self._jobs[job_id]
        updated = replace(
            job,
            status=TRANSCRIPTION_STATUS_COMPLETED,
            transcript=transcript,
            error=None,
            completed_at=datetime.now(timezone.utc),
        )
        self._jobs[job_id] = updated
        return updated

    def fail_job(self, job_id: str, error: str) -> TranscriptionJob:
        job = self._jobs[job_id]
        updated = replace(
            job,
            status=TRANSCRIPTION_STATUS_FAILED,
            transcript=None,
            error=error,
            completed_at=datetime.now(timezone.utc),
        )
        self._jobs[job_id] = updated
        return updated

    def list_jobs(self) -> list[TranscriptionJob]:
        return list(self._jobs.values())
