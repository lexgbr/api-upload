from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .services import stream_csv_upload


@dataclass
class Job:
    id: str
    type: str
    status: str = "pending"
    message: str = ""
    error: Optional[str] = None
    created_at: float = field(default_factory=lambda: time.time())
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    total_rows: int = 0
    processed_rows: int = 0
    ok_rows: int = 0
    err_rows: int = 0
    dry_run: bool = False
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "status": self.status,
            "message": self.message,
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "total_rows": self.total_rows,
            "processed_rows": self.processed_rows,
            "ok_rows": self.ok_rows,
            "err_rows": self.err_rows,
            "dry_run": self.dry_run,
            "details": self.details,
        }


class JobManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.Lock()

    def _store(self, job: Job) -> None:
        with self._lock:
            self._jobs[job.id] = job

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def start_csv_job(self, *, file_bytes: bytes, dry_run: bool, filename: Optional[str]) -> Job:
        job_id = uuid.uuid4().hex
        job = Job(id=job_id, type="csv", dry_run=dry_run, message="Queued CSV upload")
        self._store(job)

        thread = threading.Thread(
            target=self._run_csv_job,
            args=(job, file_bytes, dry_run, filename),
            daemon=True,
        )
        thread.start()
        return job

    def _run_csv_job(self, job: Job, file_bytes: bytes, dry_run: bool, filename: Optional[str]) -> None:
        job.status = "running"
        job.started_at = time.time()
        job.message = "Processing CSV"
        self._store(job)

        try:
            for event in stream_csv_upload(file_bytes, dry_run=dry_run, filename=filename):
                event_type = event.get("type")

                if event_type == "start":
                    job.message = event.get("message", "Processing CSV")
                    job.total_rows = event.get("total_rows", job.total_rows)
                    self._store(job)

                elif event_type == "request":
                    job.message = event.get("message", "Sending request")
                    self._store(job)

                elif event_type == "result":
                    job.processed_rows += 1
                    status = (event.get("status") or "").upper()
                    if status == "OK":
                        job.ok_rows += 1
                    elif status == "ERR":
                        job.err_rows += 1
                    job.message = f"Row {event.get('row')} processed ({status or 'UNKNOWN'})"
                    self._store(job)

                elif event_type == "summary":
                    job.details["summary"] = event.get("summary")
                    job.details["totals"] = event.get("totals")
                    job.details["updated_count"] = event.get("updated_count")
                    job.details["last_entry"] = event.get("last_entry")
                    job.message = "Upload completed"
                    self._store(job)

                elif event_type == "error":
                    job.status = "failed"
                    job.error = event.get("message")
                    job.details["details"] = event.get("details")
                    job.message = job.error or "Upload failed"
                    job.finished_at = time.time()
                    self._store(job)
                    return

        except Exception as exc:  # pragma: no cover - safety net
            job.status = "failed"
            job.error = str(exc)
            job.message = f"Unexpected error: {exc}"
            job.finished_at = time.time()
            self._store(job)
            return

        job.status = "completed"
        job.finished_at = time.time()
        self._store(job)


job_manager = JobManager()

__all__ = ["job_manager", "JobManager"]
