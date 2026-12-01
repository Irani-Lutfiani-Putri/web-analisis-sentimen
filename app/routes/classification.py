"""Pilih model SVM tersimpan, jalankan prediksi komentar, tampilkan hasilnya."""
from flask import Blueprint, current_app, render_template, request
from flask_login import current_user, login_required

from app.extensions import db, limiter
from app.models import Dataset, Prediction
from app.services.prediction_service import PredictionError, predict_batch, predict_single
from app.services.training_service import (
    CLASSES, TrainingError, candidate_models, get_model_run, load_run,
)

bp = Blueprint('classification', __name__)

PAGE_SIZE = 10


def _run_label(run, datasets):
    dataset = datasets.get(run.dataset_id)
    name = dataset.original_filename if dataset else f'Dataset #{run.dataset_id}'
    state = 'Selesai dievaluasi' if run.status == 'completed' else 'Terlatih'
    return f'Model #{run.id} - {name} ({run.split_ratio}, {state})'


def _context(**extra):
    models = candidate_models(current_user.id)
    datasets = {
        dataset.id: dataset for dataset in db.session.execute(
            db.select(Dataset).filter(Dataset.id.in_([run.dataset_id for run in models]))
        ).scalars().all()
    } if models else {}
    requested = extra.pop('selected_model_id', None) or request.args.get('model_id', type=int)
    selected = next((run for run in models if run.id == requested), None)
    if selected is None and models:
        selected = models[0]
    context = {
        'models': models,
        'model_options': [{'id': run.id, 'text': _run_label(run, datasets)} for run in models],
        'selected_model': selected,
        'selected_model_id': selected.id if selected else None,
        'classes': CLASSES,
    }
    context.update(extra)
    return context


@bp.get('/classification')
@login_required
def index():
    return render_template('classification/index.html', **_context())


@bp.post('/classification/predict')
@limiter.limit("30 per minute")
@login_required
def predict():
    model_id = request.form.get('model_id', type=int)
    text = request.form.get('comment', '')
    values = {'comment': text}
    try:
        run = get_model_run(model_id, current_user.id)
        model, vectorizer = load_run(run, current_app.config['MODEL_FOLDER'])
        label = predict_single(text, model, vectorizer)
    except (TrainingError, PredictionError) as exc:
        return render_template('classification/index.html', **_context(
            selected_model_id=model_id, form_values=values, error=str(exc),
        )), 400
    db.session.add(Prediction(user_id=current_user.id, model_run_id=run.id,
                              input_text=text, predicted_label=label))
    db.session.commit()
    return render_template('classification/index.html', **_context(
        selected_model_id=run.id, single_text=text, single_label=label,
    ))


@bp.post('/classification/batch')
@limiter.limit("10 per minute")
@login_required
def batch_predict():
    model_id = request.form.get('model_id', type=int)
    comment_column = request.form.get('comment_column', '')
    file = request.files.get('file')
    values = {'comment_column': comment_column}
    if not file or not file.filename or not file.filename.lower().endswith('.csv'):
        return render_template('classification/index.html', **_context(
            selected_model_id=model_id, form_values=values,
            field_errors={'batch_file': 'Pilih berkas CSV valid.'},
        )), 400
    try:
        run = get_model_run(model_id, current_user.id)
        model, vectorizer = load_run(run, current_app.config['MODEL_FOLDER'])
        result = predict_batch(file.stream, comment_column, model, vectorizer)
    except PredictionError as exc:
        field = 'comment_column' if exc.field == 'comment_column' else 'batch_file'
        return render_template('classification/index.html', **_context(
            selected_model_id=model_id, form_values=values, field_errors={field: str(exc)},
        )), 400
    except TrainingError as exc:
        return render_template('classification/index.html', **_context(
            selected_model_id=model_id, form_values=values, error=str(exc),
        )), 400
    for row in result['rows']:
        db.session.add(Prediction(user_id=current_user.id, model_run_id=run.id,
                                  input_text=row['text'], predicted_label=row['predicted_label'],
                                  row_number=row['row_number']))
    db.session.commit()
    page = 1
    rows = result['rows']
    total_pages = max(1, -(-len(rows) // PAGE_SIZE))
    return render_template('classification/index.html', **_context(
        selected_model_id=run.id, batch_result=result, batch_rows=rows[:PAGE_SIZE],
        batch_total_rows=len(rows), batch_rejected=result['rejected'],
        page=page, total_pages=total_pages,
    ))
