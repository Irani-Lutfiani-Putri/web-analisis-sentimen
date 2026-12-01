import fcntl
import logging
import os
import tempfile
import time
from pathlib import Path

import joblib
from sqlalchemy import select, update

from .app import comments
from .db import Comment, Dataset, Job, Prediction, Run, now
from .inputs import InputError, fetch_youtube
from .ml import VERSION, distribution, preprocess, train

LOG = logging.getLogger(__name__)


def preprocess_rows(rows):
    seen = set()
    for row in rows:
        row.cleaned, row.needs_review = preprocess(row.text)
        row.reason = None
        if not row.cleaned:
            row.reason = 'empty'
        elif not row.manual_excluded:
            if row.cleaned in seen:
                row.reason = 'duplicate'
            seen.add(row.cleaned)


def save_model(store, job_id, model):
    directory = store.directory / 'models'
    directory.mkdir(mode=0o700, exist_ok=True)
    artifact = f'{job_id}.joblib'
    fd, tmp = tempfile.mkstemp(dir=directory)
    os.close(fd)
    try:
        joblib.dump(model, tmp, compress=3)
        os.replace(tmp, directory / artifact)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return artifact


def run_job(store, db, job, dataset):
    if job.kind == 'youtube':
        rows = fetch_youtube(dataset.video_id, job.params['limit'], os.getenv('YOUTUBE_API_KEY'))
        if not rows:
            raise InputError('Tidak ada komentar utama yang dapat diimpor.')
        db.add_all(Comment(dataset_id=dataset.id, youtube_id=id, text=text) for id, text in rows)
        dataset.status, dataset.fetched_at = 'uploaded', now()
        return

    rows = comments(db, dataset.id)
    if job.kind == 'preprocess':
        preprocess_rows(rows)
        dataset.status = 'preprocessed'
        return

    eligible = [row for row in rows if row.cleaned and not row.excluded]
    artifact = None
    if job.kind == 'train':
        model, result, predictions = train([row for row in eligible if row.label])
        artifact = save_model(store, job.id, model)
    elif job.kind == 'predict':
        source = db.scalar(select(Run).where(Run.id == job.params['model_id'], Run.owner == job.owner))
        if source is None or not source.artifact:
            raise InputError('Model tidak ditemukan.')
        if source.result['preprocessing_version'] != VERSION:
            raise InputError('Versi preprocessing model sudah tidak kompatibel. Latih ulang model.')
        if not eligible:
            raise InputError('Tidak ada komentar yang layak diprediksi.')
        model = joblib.load(store.directory / 'models' / source.artifact)
        labels = model.predict([row.cleaned for row in eligible]).tolist()
        predictions = [(row, None, label) for row, label in zip(eligible, labels)]
        result = {'metrics': None, 'distribution': distribution(labels), 'tfidf': [],
                  'preprocessing_version': VERSION, 'model_id': source.id}
    else:
        raise RuntimeError('Unknown job kind')
    result['dataset_name'] = dataset.name
    run = Run(owner=job.owner, dataset_id=dataset.id, kind=job.kind, artifact=artifact, result=result)
    db.add(run)
    db.flush()
    db.add_all(Prediction(run_id=run.id, text=row.text, actual=actual, predicted=label)
               for row, actual, label in predictions)
    job.run_id = run.id


def work_once(store):
    with store.session.begin() as db:
        candidate = select(Job.id).where(Job.status == 'queued').order_by(Job.id).limit(1).scalar_subquery()
        id = db.execute(update(Job).where(Job.id == candidate, Job.status == 'queued')
                        .values(status='running').returning(Job.id)).scalar_one_or_none()
    if id is None:
        return False
    try:
        with store.session.begin() as db:
            job = db.get(Job, id)
            dataset = db.get(Dataset, job.dataset_id)
            if dataset is None or dataset.owner != job.owner:
                raise InputError('Dataset tidak ditemukan.')
            run_job(store, db, job, dataset)
            job.status = 'completed'
    except Exception as exc:
        message = str(exc) if isinstance(exc, InputError) else 'Pekerjaan gagal. Periksa log worker dan coba lagi.'
        if not isinstance(exc, InputError):
            LOG.exception('Job %s failed', id)
        with store.session.begin() as db:
            job = db.get(Job, id)
            job.status, job.error = 'failed', message
            if job.kind == 'youtube':
                db.get(Dataset, job.dataset_id).status = 'failed'
        (store.directory / 'models' / f'{id}.joblib').unlink(missing_ok=True)
    return True


def run_worker(store, once=False):
    # Only one launcher worker per DATA_DIR; the lock is released on process exit.
    with (store.directory / 'worker.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Worker sudah berjalan untuk DATA_DIR ini.') from None
        with store.session.begin() as db:
            db.execute(update(Job).where(Job.status == 'running').values(status='queued'))
        while True:
            worked = work_once(store)
            if once:
                return
            if not worked:
                time.sleep(.75)
