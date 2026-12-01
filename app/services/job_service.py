"""Shared progress registry for long-running dataset jobs.

Jobs live as JSON files under ``storage/jobs``. Gunicorn runs multiple worker
processes, so an in-memory registry would lose a job as soon as the status poll
landed on another worker. The shared storage directory is also what production
keeps across releases.

A worker restart still kills the background thread, but the last status stays
readable until the job file is pruned.
"""
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

MAX_JOBS = 200
_JOB_ID = re.compile(r"^[0-9a-f]{32}$")
_JOB_DIR = Path(__file__).resolve().parents[2] / "storage" / "jobs"


def _job_dir():
    _JOB_DIR.mkdir(parents=True, exist_ok=True)
    return _JOB_DIR


def _path(job_id):
    if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
        raise ValueError("invalid job id")
    return _job_dir() / f"{job_id}.json"


def _write(job):
    directory = _job_dir()
    fd, temporary = tempfile.mkstemp(
        prefix=f"{job['id']}-", suffix=".tmp", dir=str(directory)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(job, handle, ensure_ascii=False)
        os.replace(temporary, _path(job["id"]))
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _prune():
    def modified(path):
        try:
            return path.stat().st_mtime
        except OSError:
            return 0

    files = sorted(_job_dir().glob("*.json"), key=modified)
    overflow = len(files) - MAX_JOBS
    if overflow <= 0:
        return

    # Prune finished jobs first; running jobs are only removed if the registry
    # is still over the limit after that.
    for path in files:
        if overflow <= 0:
            break
        try:
            status = json.loads(path.read_text(encoding="utf-8")).get("status")
        except (OSError, ValueError):
            status = None
        if status in {"queued", "running"}:
            continue
        path.unlink(missing_ok=True)
        overflow -= 1

    for path in files:
        if overflow <= 0:
            break
        if path.exists():
            path.unlink(missing_ok=True)
            overflow -= 1


def create_job(kind, dataset_id):
    job_id = uuid4().hex
    _write({
        "id": job_id,
        "kind": kind,
        "dataset_id": dataset_id,
        "status": "queued",
        "done": 0,
        "total": 0,
        "message": "Menunggu antrean",
        "started": time.time(),
    })
    _prune()
    return job_id


def update_job(job_id, **fields):
    job = get_job(job_id)
    if job:
        job.update(fields)
        _write(job)


def get_job(job_id):
    try:
        path = _path(job_id)
    except ValueError:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return None


def delete_job(job_id):
    try:
        _path(job_id).unlink(missing_ok=True)
    except ValueError:
        pass


def progress_callback(job_id):
    def report(done, total):
        update_job(job_id, done=done, total=total, status="running",
                   message=f"Memproses {done} dari {total}")
    return report


def run_in_background(app, job_id, work, user_errors=()):
    """Run work() with its own app context; failures are recorded, not raised.

    ``user_errors`` lists exception types whose message is safe to show to the
    user (for example a dataset that is not labeled yet). Other failures only
    leave a traceback in the server log.
    """
    def runner():
        with app.app_context():
            update_job(job_id, status="running", message="Mulai memproses")
            try:
                result = work()
                update_job(job_id, status="completed", message="Selesai", result=result)
            except user_errors as exc:
                app.logger.warning("Background job stopped: %s (%s)", job_id, exc)
                update_job(job_id, status="failed", message=str(exc))
            except Exception:
                app.logger.exception("Background job failed: %s", job_id)
                update_job(job_id, status="failed", message="Gagal memproses, periksa log server")

    thread = threading.Thread(target=runner, daemon=True, name=f"job-{job_id[:8]}")
    thread.start()
    return thread
