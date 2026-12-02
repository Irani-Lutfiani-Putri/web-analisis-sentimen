"""Text preprocessing and comment listing for the signed-in owner."""
import csv
import io
from pathlib import Path

from flask import (
    Blueprint, Response, abort, current_app, jsonify, redirect, render_template,
    request, url_for,
)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.extensions import db, limiter
from app.models import Comment, Dataset
from app.services.comment_query import (
    ALL_ROWS, PAGE_SIZE, PREPROCESS_FILTER_KEYS, filter_options, label_counts, normalize_filter,
    owned_dataset, paginate, pending_review_count,
)
from app.services.preprocessing_service import (
    DatasetBusyError, PreprocessingError, is_processing, process_dataset, transform_stages,
)
from app.services import job_service

bp = Blueprint('preprocessing', __name__)


def _labeling_context(dataset, **extra):
    """Summary shared by the standalone labeling page and its error paths."""
    total_comments, counts, pending = 0, {}, 0
    if dataset:
        total_comments = db.session.scalar(
            db.select(db.func.count(Comment.id)).filter(Comment.dataset_id == dataset.id)
        )
        counts = label_counts(dataset.id)
        pending = pending_review_count(dataset.id)
    context = {
        'dataset': dataset, 'total_comments': total_comments, 'label_counts': counts,
        'pending_review': pending,
        'labels_url': url_for('labels.index', dataset_id=dataset.id) if dataset else None,
    }
    context.update(extra)
    return context


def _active_dataset():
    datasets = db.session.execute(db.select(Dataset).filter_by(user_id=current_user.id)
                                  .order_by(Dataset.id.desc()).limit(20)).scalars().all()
    requested_id = request.args.get('dataset_id', type=int)
    return next((d for d in datasets if d.id == requested_id), None) or (datasets[0] if datasets else None)


def _index_context(dataset, q, label, page_arg, per_page=None, **extra):
    """Everything the preprocessing template needs; shared by index and error paths.

    ``per_page=ALL_ROWS`` returns every visible row in a single page.
    """
    effective = PAGE_SIZE if per_page is None else per_page
    comments, total_filtered, page, total_pages = [], 0, 1, 1
    comparisons = []
    datasets = db.session.execute(db.select(Dataset).filter_by(user_id=current_user.id)
                                  .order_by(Dataset.id.desc()).limit(20)).scalars().all()
    all_rows = 0
    if dataset:
        all_rows = db.session.scalar(
            db.select(db.func.count(Comment.id)).filter(Comment.dataset_id == dataset.id)
        )
        comments, total_filtered, page, total_pages = paginate(
            dataset.id, q, label, page_arg, include_review=True,
            per_page=effective,
        )
        for c in comments:
            if c.cleaned_text is None:
                continue
            stages = transform_stages(c.comment_text, stem=False)
            comparisons.append({
                'original': c.comment_text,
                'cleaning': stages['cleaning'],
                'case_folding': stages['case_folding'],
                'tokenizing': stages['tokenizing'],
                'normalization': stages['normalization'],
                'stopword': stages['stopword'],
                # The stored row is the final stemming result shown in the table.
                'stemming': c.cleaned_text,
                'label': c.manual_label or 'Perlu label',
            })

    summary = _labeling_context(dataset)
    safe_comments = [
        {'id': c.id, 'text': c.comment_text, 'label': c.manual_label}
        for c in comments
    ]
    context = {
        'dataset': dataset, 'comments': safe_comments, 'comparisons': comparisons,
        'total_comments': summary['total_comments'], 'label_counts': summary['label_counts'],
        'datasets': datasets, 'q': q, 'label': label, 'page': page,
        'total_pages': total_pages, 'total_filtered': total_filtered,
        'page_size': PAGE_SIZE, 'all_rows': all_rows,
        'filter_options': filter_options(PREPROCESS_FILTER_KEYS),
        'pending_review': summary['pending_review'], 'labels_url': summary['labels_url'],
    }
    context.update(extra)
    return context


@bp.get('/preprocessing')
@login_required
def index():
    dataset = _active_dataset()
    q = (request.args.get('q') or '').strip()[:100]
    label = normalize_filter(request.args.get('label') or 'semua', PREPROCESS_FILTER_KEYS)
    raw_per_page = request.args.get('per_page', type=int)
    per_page = 5 if raw_per_page is None else raw_per_page
    # 0 means "show every row"; any other value is clamped to a sane page size.
    if per_page <= 0:
        per_page = ALL_ROWS
    else:
        per_page = min(per_page, 200)
    context = _index_context(dataset, q, label, request.args.get('page', type=int),
                             per_page=per_page)
    context['per_page'] = per_page
    context['showing_all'] = per_page == ALL_ROWS
    context['job_id'] = request.args.get('job')
    duplicates_skipped = request.args.get('duplicates', type=int)
    if duplicates_skipped and duplicates_skipped > 0:
        context['notice'] = (
            f'{duplicates_skipped} baris duplikat dilewati saat impor: teks yang sama '
            '(tidak peka huruf besar-kecil) hanya diimpor satu kali.'
        )
    return render_template('preprocessing/index.html', **context)


@bp.post('/preprocessing/run')
@limiter.limit("10 per minute")
@login_required
def run_preprocessing():
    dataset = owned_dataset(request.form.get('dataset_id', type=int))
    if is_processing(dataset.id):
        context = _index_context(dataset, '', 'semua', None)
        context['error'] = 'Preprocessing dataset ini sedang berjalan. Tunggu sampai selesai.'
        return render_template('preprocessing/index.html', **context), 409
    job_id = job_service.create_job('preprocessing', dataset.id)
    dataset_id = dataset.id

    def work():
        return {'comments': process_dataset(dataset_id, progress=job_service.progress_callback(job_id))}

    job_service.run_in_background(current_app._get_current_object(), job_id, work,
                                  user_errors=(PreprocessingError, DatasetBusyError))
    return redirect(url_for('preprocessing.index', dataset_id=dataset_id, job=job_id))


@bp.get('/preprocessing/jobs/<job_id>')
@login_required
def job_status(job_id):
    job = job_service.get_job(job_id)
    if not job:
        abort(404)
    owned_dataset(job['dataset_id'])
    return jsonify({key: job.get(key) for key in ('id', 'kind', 'status', 'done', 'total', 'message')})


@bp.get('/preprocessing/download')
@login_required
def download_processed():
    """Download preprocessed comments (6 stages + label) as a UTF-8 CSV."""
    dataset_id = request.args.get('dataset_id', type=int)
    if not dataset_id:
        abort(404)
    dataset = owned_dataset(dataset_id)
    comments = db.session.execute(
        db.select(Comment)
        .filter(Comment.dataset_id == dataset.id, Comment.cleaned_text.isnot(None))
        .order_by(Comment.row_number, Comment.id)
    ).scalars().all()
    if not comments:
        return redirect(url_for('preprocessing.index', dataset_id=dataset.id))
    buffer = io.StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow([
        'baris', 'komentar_asli', 'cleaning', 'case_folding',
        'tokenizing', 'normalisasi_kata', 'stopword_removal',
        'stemming', 'label',
    ])
    for c in comments:
        stages = transform_stages(c.comment_text, stem=False)
        writer.writerow([
            c.row_number,
            c.comment_text,
            stages['cleaning'],
            stages['case_folding'],
            stages['tokenizing'],
            stages['normalization'],
            stages['stopword'],
            c.cleaned_text,
            c.sentiment_label or '',
        ])
    raw_stem = Path(dataset.original_filename or 'dataset').stem or 'dataset'
    safe_stem = secure_filename(raw_stem) or 'dataset'
    return Response(
        buffer.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="preprocessing_{safe_stem}.csv"'},
    )
