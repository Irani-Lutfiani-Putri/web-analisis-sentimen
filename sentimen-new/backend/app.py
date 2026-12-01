import csv
import hmac
import io
import os

from flask import Flask, Response, abort, g, request
from sqlalchemy import select
from werkzeug.exceptions import HTTPException

from .db import Comment, Dataset, Job, Prediction, Run, Store
from .inputs import MAX_BYTES, InputError, csv_rows, parse_label, video_id

ACTIVE = ('queued', 'running')


def comments(db, dataset_id):
    return list(db.scalars(select(Comment).where(Comment.dataset_id == dataset_id).order_by(Comment.id)))


def dataset_info(row):
    return {key: getattr(row, key) for key in (
        'id', 'name', 'source', 'status', 'created_at', 'video_id', 'fetched_at', 'rejected')}


def dataset_summary(rows, rejected):
    return {'total': len(rows), 'accepted': len(rows), 'rejected': rejected,
            'eligible': sum(bool(r.cleaned) and not r.excluded for r in rows),
            'excluded': sum(bool(r.excluded) for r in rows),
            'empty': sum(r.reason == 'empty' for r in rows),
            'duplicates': sum(r.reason == 'duplicate' for r in rows),
            'needs_review': sum(r.needs_review and not r.excluded for r in rows),
            'labeled': sum(bool(r.label) and not r.excluded for r in rows)}


def run_info(row):
    return {'id': row.id, 'kind': row.kind, 'created_at': row.created_at,
            'dataset_id': row.dataset_id, 'dataset_name': row.result['dataset_name'],
            'model_id': row.id if row.artifact else row.result.get('model_id')}


def job_info(row):
    return {'id': row.id, 'job_id': row.id, 'status': row.status, 'error': row.error,
            'run_id': row.run_id, 'dataset_id': row.dataset_id, 'kind': row.kind}


def json_body():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise InputError('Kirim objek JSON yang valid.')
    return value


def name_or(value, fallback):
    if not isinstance(value, str) or len(value.strip()) > 200:
        raise InputError('Nama dataset harus berupa teks, maksimum 200 karakter.')
    return value.strip() or fallback[:200]


def no_active_job(dataset_id):
    if g.db.scalar(select(Job.id).where(Job.dataset_id == dataset_id, Job.status.in_(ACTIVE)).limit(1)):
        abort(409, 'Masih ada pekerjaan aktif untuk dataset ini.')


def create_app(data_dir=None, internal_token=None):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = MAX_BYTES + 256 * 1024
    store = Store(data_dir)
    app.extensions['store'] = store
    token = internal_token if internal_token is not None else os.getenv('INTERNAL_TOKEN', '')

    @app.before_request
    def authorize():
        supplied = request.headers.get('X-Internal-Token', '')
        if not token or not hmac.compare_digest(supplied.encode(), token.encode()):
            abort(401, 'Token internal tidak valid.')
        g.owner = request.headers.get('X-Owner-ID', '').strip()
        if not g.owner or len(g.owner) > 128:
            abort(400, 'X-Owner-ID tidak valid.')
        g.db = store.session()
        if request.method == 'POST':
            # Serialize write-side precondition checks with SQLite writers.
            g.db.connection().exec_driver_sql('BEGIN IMMEDIATE')

    @app.teardown_request
    def close(_):
        db = g.pop('db', None)
        if db is not None:
            db.close()

    @app.errorhandler(InputError)
    def invalid(exc):
        return {'error': str(exc)}, 400

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return {'error': exc.description if exc.code != 500 else 'Kesalahan internal.'}, exc.code

    def owned(table, id):
        row = g.db.scalar(select(table).where(table.id == id, table.owner == g.owner))
        if row is None:
            abort(404, 'Data tidak ditemukan.')
        return row

    def enqueue(dataset, kind, params=None):
        row = Job(owner=g.owner, dataset_id=dataset.id, kind=kind, params=params or {})
        g.db.add(row)
        g.db.flush()
        return job_info(row)

    @app.get('/api/datasets')
    def datasets():
        rows = g.db.scalars(select(Dataset).where(Dataset.owner == g.owner).order_by(Dataset.id.desc()))
        return {'datasets': [dataset_info(r) for r in rows]}

    @app.post('/api/datasets')
    def upload_csv():
        file = request.files.get('file')
        text_key = request.form.get('text_column', 'text').strip()
        label_key = request.form.get('label_column', '').strip()
        if not text_key or text_key == label_key:
            raise InputError('Kolom teks dan label harus berbeda.')
        rows, rejected = [], 0
        for index, row in csv_rows(file, [text_key] + ([label_key] if label_key else [])):
            label = parse_label(row[label_key], index) if label_key else None
            if not row[text_key].strip():
                rejected += 1
            else:
                rows.append((row[text_key], label))
        if not rows:
            raise InputError('Tidak ada teks yang dapat diimpor.')
        dataset = Dataset(owner=g.owner, name=name_or(request.form.get('name', ''), file.filename or 'Dataset CSV'),
                          source='csv', status='uploaded', rejected=rejected)
        g.db.add(dataset)
        g.db.flush()
        g.db.add_all(Comment(dataset_id=dataset.id, text=text, label=label) for text, label in rows)
        result = {'id': dataset.id, 'accepted': len(rows), 'rejected': rejected}
        g.db.commit()
        return result, 201

    @app.post('/api/datasets/youtube')
    def youtube():
        body = json_body()
        video = video_id(body.get('video'))
        limit = body.get('limit', 100)
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise InputError('Batas komentar harus bilangan bulat 1–5000.')
        if not os.getenv('YOUTUBE_API_KEY'):
            raise InputError('Atur YOUTUBE_API_KEY untuk menggunakan fitur YouTube.')
        row = Dataset(owner=g.owner, name=name_or(body.get('name', ''), f'YouTube {video}'),
                      source='youtube', status='queued', video_id=video)
        g.db.add(row)
        g.db.flush()
        result = {'id': row.id, 'job_id': enqueue(row, 'youtube', {'limit': limit})['id']}
        g.db.commit()
        return result, 202

    @app.get('/api/datasets/<int:id>')
    def dataset_detail(id):
        dataset = owned(Dataset, id)
        rows = comments(g.db, id)
        job = g.db.scalar(select(Job).where(Job.dataset_id == id).order_by(Job.id.desc()).limit(1))
        keys = ('id', 'text', 'cleaned', 'label', 'excluded', 'reason', 'needs_review', 'youtube_id')
        return {**dataset_info(dataset), 'comments': [{k: getattr(r, k) for k in keys} for r in rows],
                'latest_job': job_info(job) if job else None, 'summary': dataset_summary(rows, dataset.rejected)}

    @app.post('/api/datasets/<int:id>/review')
    def review(id):
        owned(Dataset, id)
        no_active_job(id)
        body = json_body()
        changes = {}
        for key, excluded in [('exclude', True), ('include', False)]:
            ids = body.get(key, [])
            if not isinstance(ids, list) or any(type(i) is not int or i < 1 for i in ids):
                raise InputError('Gunakan daftar ID komentar untuk include/exclude.')
            for comment_id in set(ids):
                if comment_id in changes:
                    raise InputError('ID yang sama ada pada include dan exclude.')
                changes[comment_id] = excluded
        rows = {r.id: r for r in comments(g.db, id)}
        if not changes.keys() <= rows.keys():
            abort(404, 'Komentar tidak ditemukan dalam dataset.')
        for key, excluded in changes.items():
            rows[key].manual_excluded = excluded
        g.db.commit()
        return {'updated': len(changes)}

    @app.get('/api/datasets/<int:id>/annotations')
    def export_annotations(id):
        owned(Dataset, id)
        output = io.StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(['id', 'text', 'cleaned', 'label'])
        def spreadsheet_safe(text):
            stripped = text.lstrip()
            return "'" + text if stripped.startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')) else text
        for row in comments(g.db, id):
            if not row.excluded:
                writer.writerow([row.id, spreadsheet_safe(row.text), row.cleaned or '', row.label or ''])
        return Response(output.getvalue(), mimetype='text/csv', headers={
            'Content-Disposition': f'attachment; filename="annotations-{id}.csv"'})

    @app.post('/api/datasets/<int:id>/annotations')
    def import_annotations(id):
        owned(Dataset, id)
        no_active_job(id)
        existing = {r.id: r for r in comments(g.db, id)}
        seen = set()
        updated = 0
        for index, row in csv_rows(request.files.get('file'), ['id', 'label']):
            raw_id = row['id'].strip()
            if not raw_id.isascii() or not raw_id.isdecimal() or len(raw_id) > 19:
                raise InputError(f'ID komentar tidak valid pada baris data {index}.')
            comment_id = int(raw_id)
            if comment_id in seen or comment_id not in existing:
                raise InputError(f'ID komentar duplikat atau tidak dikenal pada baris data {index}.')
            seen.add(comment_id)
            label = parse_label(row['label'], index)
            if label is not None:
                existing[comment_id].label = label
                updated += 1
        if not updated:
            raise InputError('Tidak ada label anotator yang diisi.')
        g.db.commit()
        return {'updated': updated}

    @app.post('/api/datasets/<int:id>/<any(preprocess,train,predict):kind>')
    def submit_job(id, kind):
        dataset = owned(Dataset, id)
        body = json_body()
        no_active_job(id)
        if dataset.status not in ('uploaded', 'preprocessed'):
            abort(409, 'Dataset belum tersedia untuk analisis.')
        if kind != 'preprocess' and dataset.status != 'preprocessed':
            abort(409, 'Jalankan preprocessing terlebih dahulu.')
        params = {}
        if kind == 'predict':
            model_id = body.get('model_id')
            if isinstance(model_id, str) and model_id.isascii() and model_id.isdecimal() and len(model_id) <= 19:
                model_id = int(model_id)
            if type(model_id) is not int or not 0 < model_id < 2**63:
                raise InputError('Pilih ID model yang valid.')
            if not owned(Run, model_id).artifact:
                abort(404, 'Model tidak ditemukan.')
            params['model_id'] = model_id
        result = enqueue(dataset, kind, params)
        g.db.commit()
        return result, 202

    @app.get('/api/jobs/<int:id>')
    def get_job(id):
        return job_info(owned(Job, id))

    @app.get('/api/runs')
    def runs():
        rows = g.db.scalars(select(Run).where(Run.owner == g.owner).order_by(Run.id.desc()))
        return {'runs': [run_info(r) for r in rows]}

    @app.get('/api/runs/<int:id>')
    def run_detail(id):
        row = owned(Run, id)
        predictions = g.db.scalars(select(Prediction).where(Prediction.run_id == id).order_by(Prediction.id))
        return {**row.result, **run_info(row), 'predictions': [
            {'text': p.text, 'actual': p.actual, 'predicted': p.predicted} for p in predictions]}

    return app
