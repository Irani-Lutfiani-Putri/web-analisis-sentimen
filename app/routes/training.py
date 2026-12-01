"""Halaman Training Model: pipeline Split, TF-IDF, Training SVM, dan Evaluasi."""
import csv
import io
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from flask import (
    Blueprint, Response, abort, current_app, redirect, render_template, request,
    url_for,
)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.extensions import db, limiter
from app.models import Comment, Dataset
from app.services.dataset_service import DatasetError, parse_csv
from app.services.preprocessing_service import DatasetBusyError, PreprocessingError
from app.services.training_service import (
    CLASSES, DEFAULT_SVM_MODEL, RATIOS, SVM_MODELS, TEST_SOURCES, TRAIN_SOURCES,
    DEFAULT_TEST_SOURCE, DEFAULT_TRAIN_SOURCE, TrainingError, active_run,
    create_split, dataset_eligibility, evaluation_rows_page, prepare_dataset,
    preprocessing_export_rows, run_evaluation, run_tfidf, run_training,
    svm_model_summary, tfidf_matrix_page, tfidf_terms_page,
)

bp = Blueprint('training', __name__)


def _sources(values=None):
    """Read the two label-source selects, falling back to the defaults."""
    data = values or request.form
    test_source = data.get('test_source') or DEFAULT_TEST_SOURCE
    train_source = data.get('train_source') or DEFAULT_TRAIN_SOURCE
    return (test_source if test_source in TEST_SOURCES else DEFAULT_TEST_SOURCE,
            train_source if train_source in TRAIN_SOURCES else DEFAULT_TRAIN_SOURCE)


def _test_dataset_id(values=None):
    """Optional annotator dataset selected for evaluation."""
    data = values or request.form
    value = data.get('test_dataset_id')
    try:
        return int(value) if value else None
    except (TypeError, ValueError):
        return None


def _index_context(**extra):
    pages = extra.pop('pages', {'tfidf': 1, 'eval': 1, 'train': 1, 'test': 1})
    matrix_stage = 'train' if pages.get('train_stage', 'train') == 'train' else 'test'
    test_source, train_source = _sources(pages.get('form_values'))
    datasets = db.session.execute(
        db.select(Dataset).filter_by(user_id=current_user.id).order_by(Dataset.id.desc())
    ).scalars().all()
    selected_dataset = None
    if datasets:
        requested_id = extra.get('selected_dataset_id') or request.args.get('dataset_id', type=int)
        selected_dataset = next((dataset for dataset in datasets if dataset.id == requested_id), datasets[0])
    run = active_run(selected_dataset.id, current_user.id) if selected_dataset else None
    eligibility = dataset_eligibility(selected_dataset.id) if selected_dataset else None
    test_datasets = db.session.execute(
        db.select(Dataset)
        .filter_by(user_id=current_user.id, dataset_type='test')
        .order_by(Dataset.id.desc())
    ).scalars().all()
    selected_test_dataset = _test_dataset_id(extra.get('form_values'))
    if selected_test_dataset is None and test_datasets:
        selected_test_dataset = test_datasets[0].id
    split_done = bool(run and run.split_at)
    tfidf_done = bool(run and run.tfidf_at)
    trained_done = bool(run and run.trained_at)
    evaluated_done = bool(run and run.evaluated_at)
    tfidf_page = tfidf_terms_page(run, current_app.config['MODEL_FOLDER'], pages['tfidf']) if tfidf_done else None
    matrix_page = (
        tfidf_matrix_page(run, current_app.config['MODEL_FOLDER'], pages[matrix_stage], matrix_stage)
        if tfidf_done else None
    )
    svm_summary = svm_model_summary(run, current_app.config['MODEL_FOLDER']) if trained_done else None
    eval_page = evaluation_rows_page(run, pages['eval']) if evaluated_done else None
    context = {
        'datasets': datasets,
        'selected_dataset': selected_dataset,
        'active_run': run,
        'eligibility': eligibility,
        'classes': CLASSES,
        'result_classes': run.split_config.get('classes', CLASSES) if run and run.split_config else CLASSES,
        'ratios': list(RATIOS.keys()),
        'selected_ratio': run.split_ratio if run else '80:20',
        'svm_models': [
            {'key': key, 'label': spec['label'], 'description': spec['description']}
            for key, spec in SVM_MODELS.items()
        ],
        'selected_svm_model': (
            request.form.get('svm_model')
            or ((run.svm_config or {}).get('model_key') if run else None)
            or DEFAULT_SVM_MODEL
        ),
        'test_sources': TEST_SOURCES,
        'train_sources': TRAIN_SOURCES,
        'selected_test_source': test_source,
        'selected_train_source': train_source,
        'test_datasets': test_datasets,
        'selected_test_dataset_id': selected_test_dataset,
        'has_separate_test': bool(test_datasets),
        'run_test_source': (run.split_config or {}).get('test_source') if run else None,
        'run_train_source': (run.split_config or {}).get('train_source') if run else None,
        'run_evaluation_kind': (run.split_config or {}).get('evaluation_kind') if run else None,
        'split_done': split_done,
        'tfidf_done': tfidf_done,
        'trained_done': trained_done,
        'evaluated_done': evaluated_done,
        'tfidf_page': tfidf_page,
        'matrix_page': matrix_page,
        'matrix_stage': matrix_stage,
        'matrix_href': pages[matrix_stage],
        'svm_summary': svm_summary,
        'eval_page': eval_page,
        'tfidf_href': pages['tfidf'],
        'eval_href': pages['eval'],
        'can_split': bool(eligibility and eligibility['ready']),
        'tfidf_ready': split_done and not tfidf_done,
        'train_ready': tfidf_done and not trained_done,
        'eval_ready': trained_done and not evaluated_done,
    }
    context.update(extra)
    return context


def _stage_dataset(dataset_id):
    """Owned dataset, preprocessed on demand so Training can start from a fresh upload."""
    dataset = db.session.get(Dataset, dataset_id) if dataset_id else None
    if not dataset or dataset.user_id != current_user.id:
        abort(404)
    try:
        return prepare_dataset(dataset.id, current_user.id)
    except (TrainingError, DatasetBusyError, PreprocessingError) as exc:
        return _stage_error(dataset, str(exc))


def _missing_dataset():
    return render_template(
        'training/index.html',
        **_index_context(field_errors={'dataset_id': 'Dataset hasil preprocessing tidak tersedia.'}),
    ), 400


def _stage_error(dataset, message):
    return render_template(
        'training/index.html',
        **_index_context(selected_dataset_id=dataset.id, error=message),
    ), 400


@bp.get('/training')
@login_required
def index():
    page = max(1, request.args.get('page', type=int) or 1)
    pages = {
        name: max(1, request.args.get(f'{name}_page', type=int) or 1)
        for name in ('tfidf', 'eval', 'train', 'test')
    }
    pages['train_stage'] = 'test' if request.args.get('matrix') == 'test' else 'train'
    return render_template(
        'training/index.html',
        **_index_context(pages=pages, page=page),
    )


@bp.get('/training/download')
@login_required
def download_preprocessed():
    """Download the preprocessed comments so an annotator can label them offline."""
    dataset_id = request.args.get('dataset_id', type=int)
    dataset = db.session.get(Dataset, dataset_id) if dataset_id else None
    if not dataset or dataset.user_id != current_user.id:
        abort(404)
    try:
        prepare_dataset(dataset.id, current_user.id)
        rows = preprocessing_export_rows(dataset.id, current_user.id)
    except TrainingError as exc:
        return _stage_error(dataset, str(exc))
    buffer = io.StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow(['baris', 'komentar', 'teks_preprocessing', 'label'])
    for row_number, text, cleaned, label in rows:
        writer.writerow([row_number, text, cleaned, label])
    stem = Path(dataset.original_filename or 'dataset').stem or 'dataset'
    return Response(
        buffer.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="preprocessing_{stem}.csv"'},
    )


def _import_labelled_csv():
    """Parse an uploaded annotator CSV into a new dataset; returns (dataset, error)."""
    values = {'comment_column': request.form.get('comment_column', ''),
              'label_column': request.form.get('label_column', '')}
    file = request.files.get('file')
    if not file or not file.filename or not file.filename.lower().endswith('.csv'):
        return None, (values, 'file', 'Pilih berkas CSV valid.')
    original = secure_filename(file.filename)
    if not original:
        return None, (values, 'file', 'Nama berkas tidak valid.')
    try:
        rows, summary = parse_csv(file.stream, request.form.get('comment_column', ''),
                                  request.form.get('label_column') or None)
    except DatasetError as exc:
        field = {'comment_column': 'comment_column', 'label_column': 'label_column'}.get(exc.field, 'file')
        return None, (values, field, str(exc))
    if any(not label for _number, _text, label in rows):
        return None, (values, 'file',
                      'Setiap baris wajib memiliki label Positif/Negatif/Netral untuk training.')
    folder = Path(current_app.config['UPLOAD_FOLDER']).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    stored = f'{uuid4().hex}.csv'
    path = folder / stored
    file.stream.seek(0)
    path.write_bytes(file.stream.read())
    dataset = Dataset(user_id=current_user.id, original_filename=original, stored_filename=stored,
                      file_path=str(path), row_count=summary['accepted'],
                      comment_column=request.form['comment_column'],
                      label_column=request.form.get('label_column') or None,
                      dataset_type='train', status='validated')
    db.session.add(dataset)
    db.session.flush()
    labelled_at = datetime.now(timezone.utc)
    for number, text, label in rows:
        db.session.add(Comment(
            dataset_id=dataset.id, row_number=number, comment_text=text,
            manual_label=label, sentiment_label=label, label_source='manual',
            labeled_by=current_user.id, labeled_at=labelled_at))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        path.unlink(missing_ok=True)
        current_app.logger.exception('Labelled dataset import failed')
        return None, (values, 'file', 'Import gagal; periksa database.')
    return dataset, None


def _train_from_dataset(dataset, ratio, model_key=None):
    """Preprocess an imported annotator CSV and complete the whole pipeline in one run."""
    prepare_dataset(dataset.id, current_user.id)
    eligibility = dataset_eligibility(dataset.id)
    if not eligibility['ready']:
        raise TrainingError(eligibility['message'])
    run = create_split(dataset.id, current_user.id, ratio,
                       test_source=DEFAULT_TEST_SOURCE, train_source=DEFAULT_TRAIN_SOURCE,
                       test_dataset_id=None)
    try:
        run_tfidf(run, current_app.config['MODEL_FOLDER'])
        run_training(run, current_app.config['MODEL_FOLDER'], model_key=model_key)
        run_evaluation(run, current_app.config['MODEL_FOLDER'])
    except Exception:
        db.session.rollback()
        raise
    return run


@bp.post('/training/upload-labels')
@limiter.limit("10 per minute")
@login_required
def upload_labels():
    ratio = request.form.get('split_ratio', '80:20')
    if ratio not in RATIOS:
        ratio = '80:20'
    svm_model = request.form.get('svm_model') or DEFAULT_SVM_MODEL
    dataset, failure = _import_labelled_csv()
    if failure:
        values, field, message = failure
        return render_template(
            'training/index.html',
            **_index_context(form_values=values, field_errors={field: message},
                             upload_values=values),
        ), 400
    try:
        run = _train_from_dataset(dataset, ratio, model_key=svm_model)
    except (TrainingError, DatasetBusyError, PreprocessingError) as exc:
        return render_template(
            'training/index.html',
            **_index_context(selected_dataset_id=dataset.id, error=str(exc)),
        ), 400
    return redirect(url_for('results.index', dataset_id=run.dataset_id))


@bp.post('/training/split')
@limiter.limit("10 per minute")
@login_required
def split_data():
    dataset_id = request.form.get('dataset_id', type=int)
    if not dataset_id:
        return _missing_dataset()
    dataset = _stage_dataset(dataset_id)
    test_source, train_source = _sources()
    try:
        create_split(dataset.id, current_user.id, request.form.get('split_ratio', '70:30'),
                     test_source=test_source, train_source=train_source,
                     test_dataset_id=_test_dataset_id())
    except TrainingError as exc:
        return _stage_error(dataset, str(exc))
    return redirect(url_for('training.index', dataset_id=dataset.id))


@bp.post('/training/tfidf')
@limiter.limit("10 per minute")
@login_required
def tfidf():
    dataset_id = request.form.get('dataset_id', type=int)
    if not dataset_id:
        return _missing_dataset()
    dataset = _stage_dataset(dataset_id)
    run = active_run(dataset.id, current_user.id)
    if not run:
        return _stage_error(dataset, 'Split Data belum dijalankan.')
    if run.tfidf_at:
        return _stage_error(dataset, 'TF-IDF sudah dijalankan untuk pipeline ini.')
    try:
        run_tfidf(run, current_app.config['MODEL_FOLDER'])
    except TrainingError as exc:
        return _stage_error(dataset, str(exc))
    return redirect(url_for('training.index', dataset_id=dataset.id))


@bp.post('/training/train')
@limiter.limit("10 per minute")
@login_required
def train():
    dataset_id = request.form.get('dataset_id', type=int)
    if not dataset_id:
        return _missing_dataset()
    dataset = _stage_dataset(dataset_id)
    run = active_run(dataset.id, current_user.id)
    if not run or not run.tfidf_at:
        return _stage_error(dataset, 'TF-IDF belum dijalankan.')
    if run.trained_at:
        return _stage_error(dataset, 'Training sudah dijalankan untuk pipeline ini.')
    svm_model = request.form.get('svm_model') or DEFAULT_SVM_MODEL
    try:
        run_training(run, current_app.config['MODEL_FOLDER'], model_key=svm_model)
    except TrainingError as exc:
        return _stage_error(dataset, str(exc))
    return redirect(url_for('training.index', dataset_id=dataset.id))


@bp.post('/training/evaluate')
@limiter.limit("10 per minute")
@login_required
def evaluate():
    dataset_id = request.form.get('dataset_id', type=int)
    if not dataset_id:
        return _missing_dataset()
    dataset = _stage_dataset(dataset_id)
    run = active_run(dataset.id, current_user.id)
    if not run or not run.trained_at:
        return _stage_error(dataset, 'Training SVM belum dijalankan.')
    if run.evaluated_at:
        return _stage_error(dataset, 'Evaluasi sudah dijalankan untuk pipeline ini.')
    try:
        run_evaluation(run, current_app.config['MODEL_FOLDER'])
    except TrainingError as exc:
        return _stage_error(dataset, str(exc))
    return redirect(url_for('training.index', dataset_id=dataset.id))
